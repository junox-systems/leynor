# apps/api/views.py

from http import HTTPStatus
import logging

import msgspec

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.paginator import Paginator
from dmr import Controller
from dmr.components import Body, Path, Query
from dmr.errors import ErrorModel
from dmr.metadata import ResponseSpec
from dmr.plugins.msgspec import MsgspecSerializer
from dmr.response import APIError
from dmr.security.django_session import DjangoSessionSyncAuth
from pydantic import ValidationError as PydanticValidationError

from apps.brands.models import Brand
from apps.campaigns.models import Campaign
from apps.context_library.models import ContextLibrary, ContextSource
from apps.context_library.services import (
    SourceValidationError,
    add_file_source,
    add_text_source,
    create_library,
    delete_library,
    delete_source,
    list_libraries,
    list_sources,
    retrieve,
    retry_source,
)
from apps.creation.models import Carousel
from apps.creation.schemas import CarouselDoc
from apps.dashboard.panels import activity_payload
from apps.instagram.models import Reel, ReelPitch
from apps.instagram.panels import pitch_payload, route_payload
from apps.orgs import rbac
from apps.orgs.rbac import current_session
from apps.users.models import User
from apps.workflows import services as workflow_services
from apps.workflows.models import Workflow, WorkflowRun

from .auth import OrgApiKeySyncAuth
from .schemas.context_library import (
    ChunkPageSchema,
    ChunkQueryParams,
    ChunkSchema,
    LibraryCreateBody,
    LibraryPathParams,
    LibraryQueryParams,
    LibrarySchema,
    RetrieveBody,
    RetrieveResultSchema,
    SourcePathParams,
    SourceQueryParams,
    SourceSchema,
    StatusSchema,
    TextSourceCreateBody,
)
from .schemas.creation import (
    CarouselDocPatchBody,
    CarouselDocSavedSchema,
    CarouselPathParams,
)
from .schemas.dashboard import ActivityEntrySchema
from .schemas.reel import PitchPathParams, ReelPathParams, RunStatusSchema
from .schemas.user import UserPathParams, UserSchema
from .schemas.workflows import (
    BlockSchema,
    StepResumeBody,
    StepRunSchema,
    WorkflowChatBody,
    WorkflowChatResponseSchema,
    WorkflowRunPathParams,
    WorkflowRunProgressSchema,
    WorkflowRunSchema,
    WorkflowRunStartBody,
    WorkflowSaveBody,
    WorkflowSchema,
    WorkflowSlugPathParams,
    WorkflowStepPathParams,
)

logger = logging.getLogger(__name__)


class UserListController(Controller[MsgspecSerializer]):
    """List all users. Staff only — it exposes every user's email."""

    auth = [DjangoSessionSyncAuth()]
    responses = [ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN)]

    def get(self) -> list[UserSchema]:
        if not self.request.user.is_staff:
            raise APIError(
                self.format_error("Forbidden"),
                status_code=HTTPStatus.FORBIDDEN,
            )
        users = User.objects.all()
        return [
            UserSchema(
                id=u.id,
                username=u.username,
                email=u.email,
                first_name=u.first_name,
                last_name=u.last_name,
            )
            for u in users
        ]


class UserDetailController(Controller[MsgspecSerializer]):
    """Retrieve a single user by ID. Own record only, unless staff."""

    auth = [DjangoSessionSyncAuth()]
    responses = [ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND)]

    def get(self, parsed_path: Path[UserPathParams]) -> UserSchema:
        user_id = parsed_path.user_id
        try:
            # 404, not 403, for someone else's ID: don't confirm it exists.
            if user_id != self.request.user.id and not self.request.user.is_staff:
                raise User.DoesNotExist
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            raise APIError(
                self.format_error("User not found"),
                status_code=HTTPStatus.NOT_FOUND,
            )
        return UserSchema(
            id=user.id,
            username=user.username,
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
        )


class DashboardActivityController(Controller[MsgspecSerializer]):
    """Refresh the dashboard activity feed for the current user."""

    auth = [DjangoSessionSyncAuth()]

    def get(self) -> list[ActivityEntrySchema]:
        payload = activity_payload(self.request.user)
        return [ActivityEntrySchema(**entry) for entry in payload["entries"]]


def _organization(controller):
    session = current_session(controller.request)
    return session.organization if session else None


class ReelRouteController(Controller[MsgspecSerializer]):
    """Poll a reel's route while its steps run. Another tenant's reel is a 404."""

    auth = [DjangoSessionSyncAuth()]
    responses = [ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND)]

    def get(self, parsed_path: Path[ReelPathParams]) -> RunStatusSchema:
        reel = (
            Reel.objects.prefetch_related("gates")
            .filter(
                pk=parsed_path.reel_id,
                campaign__project__organization=_organization(self),
            )
            .first()
        )
        if reel is None:
            raise APIError(
                self.format_error("Reel not found"), status_code=HTTPStatus.NOT_FOUND
            )
        return msgspec.convert(route_payload(reel), RunStatusSchema)


class ReelPitchController(Controller[MsgspecSerializer]):
    """Poll a pitch while its three concepts are written."""

    auth = [DjangoSessionSyncAuth()]
    responses = [ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND)]

    def get(self, parsed_path: Path[PitchPathParams]) -> RunStatusSchema:
        pitch = ReelPitch.objects.filter(
            pk=parsed_path.pitch_id,
            campaign__project__organization=_organization(self),
        ).first()
        if pitch is None:
            raise APIError(
                self.format_error("Pitch not found"), status_code=HTTPStatus.NOT_FOUND
            )
        return msgspec.convert(pitch_payload(pitch), RunStatusSchema)


class CarouselDocController(Controller[MsgspecSerializer]):
    """Save Carousel Studio edits (doc, title, caption, hashtags) via authenticated PATCH."""

    auth = [DjangoSessionSyncAuth()]
    responses = [
        ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.UNPROCESSABLE_ENTITY),
    ]

    def patch(
        self,
        parsed_path: Path[CarouselPathParams],
        parsed_body: Body[CarouselDocPatchBody],
    ) -> CarouselDocSavedSchema:
        carousel = Carousel.objects.for_org(_organization(self)).filter(
            pk=parsed_path.carousel_id
        ).first()
        if carousel is None:
            raise APIError(
                self.format_error("Carousel not found"),
                status_code=HTTPStatus.NOT_FOUND,
            )
        try:
            validated_doc = CarouselDoc.model_validate(parsed_body.doc).model_dump()
        except PydanticValidationError as exc:
            raise APIError(
                self.format_error(str(exc)),
                status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        carousel.title = parsed_body.title.strip()[:120] or carousel.title
        carousel.doc = validated_doc
        carousel.caption = parsed_body.caption
        carousel.hashtags = parsed_body.hashtags[:10]
        carousel.save(
            update_fields=["title", "doc", "caption", "hashtags", "updated_at"]
        )
        return CarouselDocSavedSchema(
            status="saved", updated_at=carousel.updated_at.isoformat()
        )


CONTEXT_AUTH = [OrgApiKeySyncAuth(), DjangoSessionSyncAuth()]


def _require_org_perm(controller, perm: str, obj=None):
    org = _organization(controller)
    target = org if obj is None else obj
    if org is None or target is None or not rbac.check_access(controller.request, perm, target):
        raise APIError(
            controller.format_error("Forbidden"),
            status_code=HTTPStatus.FORBIDDEN,
        )
    return org


def _get_library(controller, library_id, *, perm: str = "orgs.view_organization") -> ContextLibrary:
    org = _organization(controller)
    if org is None:
        raise APIError(
            controller.format_error("Library not found"),
            status_code=HTTPStatus.NOT_FOUND,
        )
    library = (
        list_libraries(org)
        .filter(pk=library_id)
        .first()
    )
    if library is None:
        raise APIError(
            controller.format_error("Library not found"),
            status_code=HTTPStatus.NOT_FOUND,
        )
    _require_org_perm(controller, perm, library.organization)
    return library


def _get_source(controller, library_id, source_id, *, perm: str = "orgs.view_organization") -> ContextSource:
    library = _get_library(controller, library_id, perm=perm)
    source = ContextSource.objects.filter(pk=source_id, library=library).first()
    if source is None:
        raise APIError(
            controller.format_error("Source not found"),
            status_code=HTTPStatus.NOT_FOUND,
        )
    return source


def _library_schema(lib: ContextLibrary) -> LibrarySchema:
    return LibrarySchema(
        id=lib.pk,
        name=lib.name,
        tags=list(lib.tags or ()),
        description=lib.description,
        brand_id=lib.brand_id,
        campaign_id=lib.campaign_id,
        source_count=getattr(lib, "source_count", lib.sources.count()),
        chunk_count=getattr(lib, "chunk_count", 0),
        created_at=lib.created_at.isoformat(),
        updated_at=lib.updated_at.isoformat(),
    )


def _source_schema(src: ContextSource) -> SourceSchema:
    return SourceSchema(
        id=src.pk,
        library_id=src.library_id,
        title=src.title,
        tags=list(src.tags or ()),
        status=src.status,
        chunk_count=src.chunk_count,
        attempts=src.attempts,
        error_message=src.error_message,
        last_indexed_at=src.last_indexed_at.isoformat() if src.last_indexed_at else None,
        created_at=src.created_at.isoformat(),
    )


def _chunk_schema(chunk) -> ChunkSchema:
    return ChunkSchema(
        id=chunk.pk,
        source_id=chunk.source_id,
        chunk_index=chunk.chunk_index,
        heading=chunk.heading,
        content=chunk.content,
        char_count=chunk.char_count,
        signal_score=chunk.signal_score,
    )


class ContextLibraryListController(Controller[MsgspecSerializer]):
    """List or create ContextLibraries for the caller's organization."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.UNPROCESSABLE_ENTITY),
    ]

    def get(self, parsed_query: Query[LibraryQueryParams]) -> list[LibrarySchema]:
        org = _require_org_perm(self, "orgs.view_organization")
        return [_library_schema(lib) for lib in list_libraries(org, tag=parsed_query.tag)]

    def post(self, parsed_body: Body[LibraryCreateBody]) -> LibrarySchema:
        org = _require_org_perm(self, "orgs.change_organization")
        brand = (
            Brand.objects.filter(pk=parsed_body.brand_id, organization=org).first()
            if parsed_body.brand_id
            else None
        )
        if parsed_body.brand_id and brand is None:
            raise APIError(
                self.format_error("Brand not found in organization"),
                status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        campaign = (
            Campaign.objects.filter(
                pk=parsed_body.campaign_id, project__organization=org
            ).first()
            if parsed_body.campaign_id
            else None
        )
        if parsed_body.campaign_id and campaign is None:
            raise APIError(
                self.format_error("Campaign not found in organization"),
                status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        try:
            lib = create_library(
                org,
                name=parsed_body.name,
                tags=parsed_body.tags,
                brand=brand,
                campaign=campaign,
                description=parsed_body.description,
            )
        except DjangoValidationError as exc:
            raise APIError(
                self.format_error(str(exc)),
                status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        return self.to_response(_library_schema(lib), status_code=HTTPStatus.CREATED)


class ContextLibraryDetailController(Controller[MsgspecSerializer]):
    """Retrieve or delete a single ContextLibrary."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND),
    ]

    def get(self, parsed_path: Path[LibraryPathParams]) -> LibrarySchema:
        return _library_schema(_get_library(self, parsed_path.library_id))

    def delete(self, parsed_path: Path[LibraryPathParams]) -> StatusSchema:
        lib = _get_library(self, parsed_path.library_id, perm="orgs.delete_organization")
        delete_library(lib)
        return StatusSchema(status="deleted")


class ContextSourceListController(Controller[MsgspecSerializer]):
    """List sources or create a text/markdown source in a ContextLibrary."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(ErrorModel, status_code=HTTPStatus.BAD_REQUEST),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND),
    ]

    def get(
        self,
        parsed_path: Path[LibraryPathParams],
        parsed_query: Query[SourceQueryParams],
    ) -> list[SourceSchema]:
        lib = _get_library(self, parsed_path.library_id)
        return [_source_schema(s) for s in list_sources(lib, tag=parsed_query.tag)]

    def post(
        self,
        parsed_path: Path[LibraryPathParams],
        parsed_body: Body[TextSourceCreateBody],
    ) -> SourceSchema:
        lib = _get_library(self, parsed_path.library_id, perm="orgs.change_organization")
        try:
            src = add_text_source(
                lib,
                title=parsed_body.title,
                body=parsed_body.body,
                tags=parsed_body.tags,
            )
        except SourceValidationError as exc:
            raise APIError(self.format_error(str(exc)), status_code=HTTPStatus.BAD_REQUEST)
        return self.to_response(_source_schema(src), status_code=HTTPStatus.CREATED)


class ContextSourceUploadController(Controller[MsgspecSerializer]):
    """Multipart file upload into a ContextLibrary."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(ErrorModel, status_code=HTTPStatus.BAD_REQUEST),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND),
    ]

    def post(self, parsed_path: Path[LibraryPathParams]) -> SourceSchema:
        lib = _get_library(self, parsed_path.library_id, perm="orgs.change_organization")
        try:
            src = add_file_source(
                lib,
                self.request.FILES.get("file"),
                tags=self.request.POST.get("tags", ""),
            )
        except SourceValidationError as exc:
            raise APIError(self.format_error(str(exc)), status_code=HTTPStatus.BAD_REQUEST)
        return self.to_response(_source_schema(src), status_code=HTTPStatus.CREATED)


class ContextSourceDetailController(Controller[MsgspecSerializer]):
    """Retrieve or delete a ContextSource."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND),
    ]

    def get(self, parsed_path: Path[SourcePathParams]) -> SourceSchema:
        return _source_schema(
            _get_source(self, parsed_path.library_id, parsed_path.source_id)
        )

    def delete(self, parsed_path: Path[SourcePathParams]) -> StatusSchema:
        src = _get_source(
            self,
            parsed_path.library_id,
            parsed_path.source_id,
            perm="orgs.change_organization",
        )
        delete_source(src)
        return StatusSchema(status="deleted")


class ContextSourceRetryController(Controller[MsgspecSerializer]):
    """Re-queue a non-processing ContextSource for ingestion."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(SourceSchema, status_code=HTTPStatus.OK),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.CONFLICT),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND),
    ]

    def post(self, parsed_path: Path[SourcePathParams]) -> SourceSchema:
        src = _get_source(
            self,
            parsed_path.library_id,
            parsed_path.source_id,
            perm="orgs.change_organization",
        )
        if not retry_source(src):
            raise APIError(
                self.format_error("Source is already processing"),
                status_code=HTTPStatus.CONFLICT,
            )
        return self.to_response(_source_schema(src), status_code=HTTPStatus.OK)


class ContextChunkListController(Controller[MsgspecSerializer]):
    """List paginated chunks for a ContextSource."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND),
    ]

    def get(
        self,
        parsed_path: Path[SourcePathParams],
        parsed_query: Query[ChunkQueryParams],
    ) -> ChunkPageSchema:
        src = _get_source(self, parsed_path.library_id, parsed_path.source_id)
        page_size = max(1, min(100, parsed_query.page_size))
        paginator = Paginator(src.chunks.all(), page_size)
        page_obj = paginator.get_page(parsed_query.page)
        return ChunkPageSchema(
            total=paginator.count,
            page=page_obj.number,
            page_size=page_size,
            items=[_chunk_schema(c) for c in page_obj],
        )


class ContextRetrieveController(Controller[MsgspecSerializer]):
    """Query ParadeDB BM25 retrieval for an organization's ContextPack."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(RetrieveResultSchema, status_code=HTTPStatus.OK),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.UNPROCESSABLE_ENTITY),
    ]

    def post(self, parsed_body: Body[RetrieveBody]) -> RetrieveResultSchema:
        org = _require_org_perm(self, "orgs.view_organization")
        brand = (
            Brand.objects.filter(pk=parsed_body.brand_id, organization=org).first()
            if parsed_body.brand_id
            else None
        )
        if parsed_body.brand_id and brand is None:
            raise APIError(
                self.format_error("Brand not found in organization"),
                status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        campaign = (
            Campaign.objects.filter(
                pk=parsed_body.campaign_id, project__organization=org
            ).first()
            if parsed_body.campaign_id
            else None
        )
        if parsed_body.campaign_id and campaign is None:
            raise APIError(
                self.format_error("Campaign not found in organization"),
                status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        pack = retrieve(
            parsed_body.query,
            organization=org,
            brand=brand,
            campaign=campaign,
            tags=parsed_body.tags,
            limit=max(1, min(50, parsed_body.limit)),
            max_chars=max(500, min(64000, parsed_body.max_chars)),
            expand_neighbors=parsed_body.expand_neighbors,
            caller=parsed_body.caller,
        )
        return self.to_response(
            RetrieveResultSchema(
                chunks=[_chunk_schema(c) for c in pack.chunks],
                total_chars=pack.total_chars,
                prompt_blocks=pack.as_prompt_blocks(),
            ),
            status_code=HTTPStatus.OK,
        )


def _workflow_schema(wf: Workflow) -> WorkflowSchema:
    return WorkflowSchema(**workflow_services.serialize_workflow(wf))


def _workflow_run_schema(run: WorkflowRun) -> WorkflowRunSchema:
    data = workflow_services.serialize_run(run)
    return WorkflowRunSchema(
        **{
            **data,
            "progress": WorkflowRunProgressSchema(**data["progress"]),
            "steps": [StepRunSchema(**s) for s in data["steps"]],
        }
    )


def _get_workflow_or_404(controller, slug: str, *, perm: str = "orgs.view_organization") -> Workflow:
    org = _require_org_perm(controller, perm)
    wf = Workflow.objects.filter(organization=org, slug=slug).first()
    if wf is None:
        raise APIError(
            controller.format_error("Workflow not found"),
            status_code=HTTPStatus.NOT_FOUND,
        )
    return wf


def _get_run_or_404(controller, run_id: str, *, perm: str = "orgs.view_organization") -> WorkflowRun:
    org = _require_org_perm(controller, perm)
    run = (
        WorkflowRun.objects.prefetch_related("steps")
        .filter(organization=org, id=run_id)
        .first()
    )
    if run is None:
        raise APIError(
            controller.format_error("Workflow run not found"),
            status_code=HTTPStatus.NOT_FOUND,
        )
    return run


class WorkflowBlockListController(Controller[MsgspecSerializer]):
    """List registered workflow Blocks and their schemas."""

    auth = CONTEXT_AUTH
    responses = [ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN)]

    def get(self) -> list[BlockSchema]:
        _require_org_perm(self, "orgs.view_organization")
        return [BlockSchema(**b) for b in workflow_services.list_blocks()]


class WorkflowListCreateController(Controller[MsgspecSerializer]):
    """List saved Workflows or save/update a Workflow definition."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.UNPROCESSABLE_ENTITY),
    ]

    def get(self) -> list[WorkflowSchema]:
        org = _require_org_perm(self, "orgs.view_organization")
        return [_workflow_schema(wf) for wf in Workflow.objects.filter(organization=org)]

    def post(self, parsed_body: Body[WorkflowSaveBody]) -> WorkflowSchema:
        org = _require_org_perm(self, "orgs.change_organization")
        user = self.request.user if self.request.user.is_authenticated else None
        try:
            wf = workflow_services.save_workflow(
                org,
                name=parsed_body.name,
                slug=parsed_body.slug,
                description=parsed_body.description,
                graph=parsed_body.graph,
                is_active=parsed_body.is_active,
                created_by=user,
            )
        except DjangoValidationError as exc:
            raise APIError(
                self.format_error(str(exc)),
                status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        return self.to_response(_workflow_schema(wf), status_code=HTTPStatus.CREATED)


class WorkflowDetailController(Controller[MsgspecSerializer]):
    """Get or delete a saved Workflow by slug."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND),
    ]

    def get(self, parsed_path: Path[WorkflowSlugPathParams]) -> WorkflowSchema:
        wf = _get_workflow_or_404(self, parsed_path.slug, perm="orgs.view_organization")
        return _workflow_schema(wf)

    def delete(self, parsed_path: Path[WorkflowSlugPathParams]) -> StatusSchema:
        wf = _get_workflow_or_404(self, parsed_path.slug, perm="orgs.delete_organization")
        workflow_services.delete_workflow(wf)
        return StatusSchema(status="deleted")


class WorkflowChatController(Controller[MsgspecSerializer]):
    """AI Chat Workflow Creator: turn requirements into a validated WorkflowDraft."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(WorkflowChatResponseSchema, status_code=HTTPStatus.OK),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.UNPROCESSABLE_ENTITY),
    ]

    def post(self, parsed_body: Body[WorkflowChatBody]) -> WorkflowChatResponseSchema:
        _require_org_perm(self, "orgs.change_organization")
        msgs = [{"role": m.role, "content": m.content} for m in parsed_body.messages]
        try:
            draft = workflow_services.chat_draft_workflow(
                msgs,
                current_graph=parsed_body.current_graph,
            )
        except DjangoValidationError as exc:
            raise APIError(
                self.format_error(str(exc)),
                status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        except Exception:
            logger.exception("Workflow AI chat generation failed")
            raise APIError(
                self.format_error("Could not generate workflow draft."),
                status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        return self.to_response(
            WorkflowChatResponseSchema(
                reply=draft.reply,
                suggested_name=draft.suggested_name,
                suggested_description=draft.suggested_description,
                graph=draft.graph.model_dump() if draft.graph is not None else None,
            ),
            status_code=HTTPStatus.OK,
        )


class WorkflowRunStartController(Controller[MsgspecSerializer]):
    """Start a new WorkflowRun from a saved Workflow."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.UNPROCESSABLE_ENTITY),
    ]

    def post(
        self,
        parsed_path: Path[WorkflowSlugPathParams],
        parsed_body: Body[WorkflowRunStartBody],
    ) -> WorkflowRunSchema:
        wf = _get_workflow_or_404(self, parsed_path.slug, perm="orgs.change_organization")
        user = self.request.user if self.request.user.is_authenticated else None
        try:
            run = workflow_services.start_run(
                wf.organization,
                workflow=wf,
                inputs=parsed_body.inputs,
                title=parsed_body.title,
                idempotency_key=parsed_body.idempotency_key,
                created_by=user,
            )
        except DjangoValidationError as exc:
            raise APIError(
                self.format_error(str(exc)),
                status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        run.refresh_from_db()
        return self.to_response(_workflow_run_schema(run), status_code=HTTPStatus.CREATED)


class WorkflowRunDetailController(Controller[MsgspecSerializer]):
    """Poll status and step outputs of a WorkflowRun."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND),
    ]

    def get(self, parsed_path: Path[WorkflowRunPathParams]) -> WorkflowRunSchema:
        run = _get_run_or_404(self, parsed_path.run_id, perm="orgs.view_organization")
        return _workflow_run_schema(run)


class WorkflowStepResumeController(Controller[MsgspecSerializer]):
    """Approve or reject a waiting_human step."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(WorkflowRunSchema, status_code=HTTPStatus.OK),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.UNPROCESSABLE_ENTITY),
    ]

    def post(
        self,
        parsed_path: Path[WorkflowStepPathParams],
        parsed_body: Body[StepResumeBody],
    ) -> WorkflowRunSchema:
        run = _get_run_or_404(self, parsed_path.run_id, perm="orgs.change_organization")
        try:
            run = workflow_services.resume_step(
                run,
                parsed_path.step_key,
                approved=parsed_body.approved,
                note=parsed_body.note,
                payload=parsed_body.payload,
            )
        except DjangoValidationError as exc:
            raise APIError(
                self.format_error(str(exc)),
                status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        run.refresh_from_db()
        return self.to_response(_workflow_run_schema(run), status_code=HTTPStatus.OK)


class WorkflowRunCancelController(Controller[MsgspecSerializer]):
    """Cancel an in-flight WorkflowRun."""

    auth = CONTEXT_AUTH
    responses = [
        ResponseSpec(WorkflowRunSchema, status_code=HTTPStatus.OK),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.FORBIDDEN),
        ResponseSpec(ErrorModel, status_code=HTTPStatus.NOT_FOUND),
    ]

    def post(self, parsed_path: Path[WorkflowRunPathParams]) -> WorkflowRunSchema:
        run = _get_run_or_404(self, parsed_path.run_id, perm="orgs.change_organization")
        run = workflow_services.cancel_run(run)
        run.refresh_from_db()
        return self.to_response(_workflow_run_schema(run), status_code=HTTPStatus.OK)
