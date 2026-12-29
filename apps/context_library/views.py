"""ContextLibrary HTML views: thin adapters over apps.context_library.services."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from apps.orgs import rbac

from .forms import ContextLibraryForm
from .models import ContextLibrary, ContextSource
from .services import (
    ALLOWED_UPLOAD_EXTENSIONS,
    MAX_UPLOAD_BYTES,
    MAX_UPLOAD_FILES,
    SourceValidationError,
    add_file_source,
    delete_library,
    delete_source,
    list_libraries,
    list_sources,
    retry_source,
)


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

    tag = request.GET.get("tag", "").strip()
    all_libs = list_libraries(org)
    libraries = list_libraries(org, tag=tag) if tag else all_libs
    all_tags = sorted({t for lib in all_libs for t in (lib.tags or ())})

    return render(
        request,
        "context_library/index.html",
        {
            "libraries": libraries,
            "all_tags": all_tags,
            "active_tag": tag,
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
    tag = request.GET.get("tag", "").strip()
    all_sources = library.sources.all()
    sources = list_sources(library, tag=tag) if tag else all_sources
    all_tags = sorted({t for src in all_sources for t in (src.tags or ())})
    return render(
        request,
        "context_library/detail.html",
        {
            "library": library,
            "sources": sources,
            "all_tags": all_tags,
            "active_tag": tag,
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
    try:
        source = add_file_source(
            library, request.FILES.get("file"), tags=request.POST.get("tags", "")
        )
    except SourceValidationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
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
    name = delete_library(library)
    messages.success(request, f"Deleted library '{name}'.")
    return redirect("context_library")


@login_required
@require_http_methods(["POST"])
def source_retry(request, pk, source_pk):
    library = _library(request, pk, perm="orgs.change_organization")
    source = get_object_or_404(ContextSource, pk=source_pk, library=library)
    if not retry_source(source):
        messages.info(request, f"'{source.title}' is already processing.")
    else:
        messages.info(request, f"Re-queued '{source.title}' for ingestion.")
    return redirect("context_library_detail", pk=library.pk)


@login_required
@require_http_methods(["POST"])
def source_delete(request, pk, source_pk):
    library = _library(request, pk, perm="orgs.change_organization")
    source = get_object_or_404(ContextSource, pk=source_pk, library=library)
    title = delete_source(source)
    messages.success(request, f"Removed '{title}'.")
    return redirect("context_library_detail", pk=library.pk)
