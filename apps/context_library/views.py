"""ContextLibrary views: manage Synthesizer (How) & Content (What) libraries."""

from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.http import Http404, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST
from django_q.tasks import async_task

from apps.orgs import rbac

from .forms import ContextLibraryForm
from .models import ContextLibrary, ContextRole, ContextSource, SourceStatus

MAX_UPLOAD_FILES = 10
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
ALLOWED_UPLOAD_EXTENSIONS = frozenset({".pdf", ".epub", ".docx", ".md", ".markdown", ".txt"})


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
            source_count=Count("sources", distinct=True),
            chunk_count=Count("chunks", distinct=True),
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
    if Path(uploaded.name).suffix.lower() not in ALLOWED_UPLOAD_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_UPLOAD_EXTENSIONS))
        return JsonResponse(
            {"error": f"Unsupported file type. Allowed: {allowed}."},
            status=400,
        )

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
    return render(
        request,
        "context_library/source_detail.html",
        {"library": library, "source": source},
    )


@login_required
@require_http_methods(["POST"])
def library_delete(request, pk):
    library = _library(request, pk, perm="orgs.delete_organization")
    for src in library.sources.exclude(file=""):
        if src.file:
            src.file.delete(save=False)
    name = library.name
    library.delete()
    messages.success(request, f"Deleted library '{name}'.")
    return redirect("context_library")


@login_required
@require_http_methods(["POST"])
def source_rename(request, pk, source_pk):
    library = _library(request, pk, perm="orgs.change_organization")
    source = get_object_or_404(ContextSource, pk=source_pk, library=library)
    title = request.POST.get("title", "").strip()[:160]
    if title:
        source.title = title
        source.save(update_fields=["title", "updated_at"])
        messages.success(request, f"Renamed source to '{source.title}'.")
    return redirect("context_library_detail", pk=library.pk)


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
    if source.file:
        source.file.delete(save=False)
    source.delete()
    messages.success(request, f"Removed '{source.title}'.")
    return redirect("context_library_detail", pk=library.pk)
