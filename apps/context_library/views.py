"""ContextLibrary views: manage Synthesizer (How) & Content (What) libraries."""

from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import connection
from django.db.models import Count, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST
from django_q.tasks import async_task
from paradedb import Boost, MatchAny, ParadeDB, Score, Snippet

from apps.orgs.rbac import current_session

from .forms import ContextLibraryForm
from .ingest import rebuild_library_topics
from .models import ContextChunk, ContextLibrary, ContextRole, ContextSource, SourceStatus

MAX_UPLOAD_FILES = 10
MAX_UPLOAD_BYTES = 100 * 1024 * 1024


def _organization(request):
    session = current_session(request)
    return session.organization if session else None


def _library(request, pk):
    org = _organization(request)
    if org is None:
        raise Http404("No organization.")
    return get_object_or_404(
        ContextLibrary.objects.for_org(org).select_related("brand", "campaign"),
        pk=pk,
    )


@login_required
def library_index(request):
    org = _organization(request)
    if org is None:
        return render(
            request,
            "context_library/index.html",
            {"libraries": ContextLibrary.objects.none()},
        )

    role = request.GET.get("role", "").strip()
    q = request.GET.get("q", "").strip()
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

    search_hits = []
    if q and connection.vendor == "postgresql":
        qs = ContextChunk.objects.filter(organization_id=org.pk)
        if role in ContextRole.values:
            qs = qs.filter(role=role)
        search_hits = list(
            qs.filter(
                Q(content=ParadeDB(MatchAny(q)))
                | Q(heading=ParadeDB(Boost(MatchAny(q), 2.0)))
            )
            .annotate(score=Score(), snippet=Snippet("content"))
            .select_related("library", "source")
            .order_by("-score")[:15]
        )

    return render(
        request,
        "context_library/index.html",
        {
            "libraries": libraries,
            "roles": ContextRole.choices,
            "active_role": role,
            "query": q,
            "search_hits": search_hits,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def library_new(request):
    org = _organization(request)
    if org is None:
        messages.info(request, "Create an organization first.")
        return redirect("orgs")
    form = ContextLibraryForm(request.POST or None, organization=org)
    if request.method == "POST" and form.is_valid():
        lib = form.save()
        messages.success(request, f"Created library '{lib.name}'.")
        return redirect("context_library_detail", pk=lib.pk)
    return render(request, "context_library/new.html", {"form": form})


@login_required
def library_detail(request, pk):
    library = _library(request, pk)
    return render(
        request,
        "context_library/detail.html",
        {
            "library": library,
            "sources": library.sources.all(),
            "topics": library.topics.all(),
        },
    )


@login_required
def library_add_sources(request, pk):
    library = _library(request, pk)
    upload_config = {
        "libraryUrl": reverse("context_library_detail", args=[library.pk]),
        "uploadUrl": reverse("context_source_upload", args=[library.pk]),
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
    library = _library(request, pk)
    uploaded = request.FILES.get("file")
    if uploaded is None:
        return JsonResponse({"error": "No file provided."}, status=400)
    if uploaded.size > MAX_UPLOAD_BYTES:
        return JsonResponse({"error": "File exceeds 100 MB limit."}, status=400)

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
    library = _library(request, pk)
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
    library = _library(request, pk)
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
    library = _library(request, pk)
    source = get_object_or_404(ContextSource, pk=source_pk, library=library)
    source.status = SourceStatus.PENDING
    source.error_message = ""
    source.save(update_fields=["status", "error_message", "updated_at"])
    async_task("apps.context_library.tasks.ingest_source_task", str(source.pk))
    messages.info(request, f"Re-queued '{source.title}' for ingestion.")
    return redirect("context_library_detail", pk=library.pk)


@login_required
@require_http_methods(["POST"])
def source_delete(request, pk, source_pk):
    library = _library(request, pk)
    source = get_object_or_404(ContextSource, pk=source_pk, library=library)
    if source.file:
        source.file.delete(save=False)
    source.delete()
    rebuild_library_topics(library)
    messages.success(request, f"Removed '{source.title}'.")
    return redirect("context_library_detail", pk=library.pk)
