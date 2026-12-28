"""ContextLibrary views: manage Synthesizer (How) & Content (What) libraries."""

import codecs
from functools import lru_cache
from pathlib import Path
import zipfile

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Sum
from django.db.models.functions import Coalesce
from django.http import Http404, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST
from django_q.tasks import async_task
from magika import Magika

from apps.orgs import rbac

from .forms import ContextLibraryForm
from .models import ContextLibrary, ContextRole, ContextSource, SourceStatus

MAX_UPLOAD_FILES = 10
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
MAX_ZIP_UNCOMPRESSED_BYTES = 250 * 1024 * 1024
MAX_ZIP_ENTRIES = 10_000
ALLOWED_UPLOAD_EXTENSIONS = frozenset({".pdf", ".epub", ".docx", ".md", ".markdown", ".txt"})
_MAGIKA_BINARY_LABELS = {
    ".pdf": frozenset({"pdf"}),
    ".docx": frozenset({"docx", "zip"}),
    ".epub": frozenset({"epub", "zip"}),
}
_MAGIKA_TEXT_DENY_LABELS = frozenset(
    {"html", "svg", "xml", "xhtml", "javascript", "typescript", "php", "asp", "jsp"}
)


@lru_cache(maxsize=1)
def _magika() -> Magika:
    return Magika()


def _validate_uploaded_file(uploaded, ext: str) -> str | None:
    """Validate deterministic structure first, then Magika content type."""
    try:
        uploaded.seek(0)
        if ext == ".pdf":
            if uploaded.read(5) != b"%PDF-":
                return "Invalid PDF file."
        elif ext in {".docx", ".epub"}:
            try:
                with zipfile.ZipFile(uploaded) as zf:
                    infos = zf.infolist()
                    if len(infos) > MAX_ZIP_ENTRIES:
                        return "Archive has too many entries."
                    if sum(i.file_size for i in infos) > MAX_ZIP_UNCOMPRESSED_BYTES:
                        return "Archive uncompressed size exceeds limit."
                    names = set(zf.namelist())
                    if ext == ".docx" and "word/document.xml" not in names:
                        return "Invalid DOCX file."
                    if ext == ".epub" and "META-INF/container.xml" not in names and "mimetype" not in names:
                        return "Invalid EPUB file."
            except (zipfile.BadZipFile, OSError):
                return f"Invalid {ext.lstrip('.').upper()} archive."
        else:
            decoder = codecs.getincrementaldecoder("utf-8")()
            while chunk := uploaded.read(1024 * 1024):
                if b"\x00" in chunk:
                    return "Text file contains binary NUL bytes."
                try:
                    decoder.decode(chunk, False)
                except UnicodeDecodeError:
                    return "Text file must be valid UTF-8."
            try:
                decoder.decode(b"", True)
            except UnicodeDecodeError:
                return "Text file must be valid UTF-8."

        stream = getattr(uploaded, "file", uploaded)
        stream.seek(0)
        result = _magika().identify_stream(stream)
        if not result.ok:
            return f"File content (unknown) does not match {ext} extension."
        if ext in _MAGIKA_BINARY_LABELS:
            if result.output.label not in _MAGIKA_BINARY_LABELS[ext]:
                return f"File content ({result.output.label}) does not match {ext} extension."
        elif not result.output.is_text or result.output.label in _MAGIKA_TEXT_DENY_LABELS:
            return f"File content ({result.output.label}) does not match {ext} extension."
    finally:
        uploaded.seek(0)
    return None


def _organization(request):
    session = rbac.current_session(request)
    return session.organization if session else None


def _require_perm(request, perm, org):
    if not rbac.check_access(request, perm, org):
        raise PermissionDenied


def _library(request, pk, *, perm="orgs.view_organization"):
    org = _organization(request)
    if org is None:
        raise Http404("No organization.")
    library = get_object_or_404(
        ContextLibrary.objects.for_org(org).select_related("brand", "campaign"),
        pk=pk,
    )
    _require_perm(request, perm, library.organization)
    return library


@login_required
def library_index(request):
    org = _organization(request)
    if org is None:
        return render(
            request,
            "context_library/index.html",
            {"libraries": ContextLibrary.objects.none(), "can_manage": False},
        )
    _require_perm(request, "orgs.view_organization", org)

    role = request.GET.get("role", "").strip()
    libraries = (
        ContextLibrary.objects.for_org(org)
        .select_related("brand", "campaign")
        .annotate(
            source_count=Count("sources"),
            chunk_count=Coalesce(Sum("sources__chunk_count"), 0),
        )
    )
    if role in ContextRole.values:
        libraries = libraries.filter(role=role)

    return render(
        request,
        "context_library/index.html",
        {
            "libraries": libraries,
            "roles": ContextRole.choices,
            "active_role": role,
            "can_manage": rbac.check_access(request, "orgs.change_organization", org),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def library_new(request):
    org = _organization(request)
    if org is None:
        messages.info(request, "Create an organization first.")
        return redirect("orgs")
    _require_perm(request, "orgs.change_organization", org)
    form = ContextLibraryForm(request.POST or None, organization=org)
    if request.method == "POST" and form.is_valid():
        lib = form.save()
        messages.success(request, f"Created library '{lib.name}'.")
        return redirect("context_library_detail", pk=lib.pk)
    return render(request, "context_library/new.html", {"form": form})


@login_required
def library_detail(request, pk):
    library = _library(request, pk)
    org = library.organization
    return render(
        request,
        "context_library/detail.html",
        {
            "library": library,
            "sources": library.sources.all(),
            "can_manage": rbac.check_access(request, "orgs.change_organization", org),
            "can_delete": rbac.check_access(request, "orgs.delete_organization", org),
        },
    )


@login_required
def library_add_sources(request, pk):
    library = _library(request, pk, perm="orgs.change_organization")
    upload_config = {
        "libraryUrl": reverse("context_library_detail", args=[library.pk]),
        "uploadUrl": reverse("context_source_upload", args=[library.pk]),
        "csrfToken": get_token(request),
        "accept": ",".join(sorted(ALLOWED_UPLOAD_EXTENSIONS)),
        "maxFiles": MAX_UPLOAD_FILES,
        "maxBytes": MAX_UPLOAD_BYTES,
    }
    return render(
        request,
        "context_library/add_sources.html",
        {"library": library, "upload_config": upload_config},
    )


@login_required
@require_POST
def source_upload(request, pk):
    org = _organization(request)
    if org is None:
        raise Http404("No organization.")
    library = get_object_or_404(
        ContextLibrary.objects.for_org(org).select_related("brand", "campaign"),
        pk=pk,
    )
    if not rbac.check_access(request, "orgs.change_organization", library.organization):
        return JsonResponse({"error": "Permission denied."}, status=403)
    uploaded = request.FILES.get("file")
    if uploaded is None:
        return JsonResponse({"error": "No file provided."}, status=400)
    if uploaded.size == 0:
        return JsonResponse({"error": "File is empty."}, status=400)
    if uploaded.size > MAX_UPLOAD_BYTES:
        return JsonResponse({"error": "File exceeds 100 MB limit."}, status=400)
    ext = Path(uploaded.name).suffix.lower()
    if ext not in ALLOWED_UPLOAD_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_UPLOAD_EXTENSIONS))
        return JsonResponse(
            {"error": f"Unsupported file type. Allowed: {allowed}."},
            status=400,
        )
    if err := _validate_uploaded_file(uploaded, ext):
        return JsonResponse({"error": err}, status=400)

    stem = Path(uploaded.name).stem.replace("-", " ").replace("_", " ").strip()
    title = stem[:160] or "Untitled source"
    source = ContextSource.objects.create(
        library=library,
        title=title,
        file=uploaded,
        status=SourceStatus.PENDING,
    )
    async_task("apps.context_library.tasks.ingest_source_task", str(source.pk))
    return JsonResponse(
        {"id": str(source.pk), "title": source.title, "status": source.status},
        status=201,
    )


@login_required
def source_detail(request, pk, source_pk):
    library = _library(request, pk)
    source = get_object_or_404(ContextSource, pk=source_pk, library=library)
    paginator = Paginator(source.chunks.all(), 50)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(
        request,
        "context_library/source_detail.html",
        {
            "library": library,
            "source": source,
            "chunks": page_obj,
            "page_obj": page_obj,
            "can_manage": rbac.check_access(
                request, "orgs.change_organization", library.organization
            ),
        },
    )


@login_required
@require_http_methods(["POST"])
def library_delete(request, pk):
    library = _library(request, pk, perm="orgs.delete_organization")
    files = [(src.file.storage, src.file.name) for src in library.sources.exclude(file="") if src.file]
    name = library.name
    with transaction.atomic():
        library.delete()
        transaction.on_commit(lambda: [storage.delete(key) for storage, key in files])
    messages.success(request, f"Deleted library '{name}'.")
    return redirect("context_library")


@login_required
@require_http_methods(["POST"])
def source_retry(request, pk, source_pk):
    library = _library(request, pk, perm="orgs.change_organization")
    source = get_object_or_404(ContextSource, pk=source_pk, library=library)
    if source.status == SourceStatus.PROCESSING:
        messages.info(request, f"'{source.title}' is already processing.")
        return redirect("context_library_detail", pk=library.pk)
    source.status = SourceStatus.PENDING
    source.error_message = ""
    source.attempts = 0
    source.processing_started_at = None
    source.save(
        update_fields=[
            "status",
            "error_message",
            "attempts",
            "processing_started_at",
            "updated_at",
        ]
    )
    async_task("apps.context_library.tasks.ingest_source_task", str(source.pk))
    messages.info(request, f"Re-queued '{source.title}' for ingestion.")
    return redirect("context_library_detail", pk=library.pk)


@login_required
@require_http_methods(["POST"])
def source_delete(request, pk, source_pk):
    library = _library(request, pk, perm="orgs.change_organization")
    source = get_object_or_404(ContextSource, pk=source_pk, library=library)
    file_ref = (source.file.storage, source.file.name) if source.file else None
    with transaction.atomic():
        source.delete()
        if file_ref is not None:
            storage, key = file_ref
            transaction.on_commit(lambda: storage.delete(key))
    messages.success(request, f"Removed '{source.title}'.")
    return redirect("context_library_detail", pk=library.pk)
