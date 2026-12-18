"""ContextLibrary views: manage Synthesizer (How) & Content (What) libraries."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import connection
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods
from django_q.tasks import async_task
from paradedb import Boost, MatchAny, ParadeDB, Score, Snippet

from apps.orgs.rbac import current_session

from .forms import ContextLibraryForm, ContextSourceForm
from .ingest import rebuild_library_topics
from .models import ContextChunk, ContextLibrary, ContextRole, ContextSource, SourceStatus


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
@require_http_methods(["GET", "POST"])
def library_detail(request, pk):
    library = _library(request, pk)
    form = ContextSourceForm(
        request.POST or None,
        request.FILES or None,
        library=library,
    )
    if request.method == "POST" and form.is_valid():
        source = form.save()
        source.refresh_from_db()
        if source.status == SourceStatus.READY:
            messages.success(
                request, f"Ingested '{source.title}' ({source.chunk_count} chunks)."
            )
        elif source.status == SourceStatus.FAILED:
            messages.error(request, f"Failed to ingest '{source.title}': {source.error_message}")
        else:
            messages.info(request, f"Queued '{source.title}' for ingestion.")
        return redirect("context_library_detail", pk=library.pk)

    return render(
        request,
        "context_library/detail.html",
        {
            "library": library,
            "sources": library.sources.all(),
            "topics": library.topics.all(),
            "chunks": library.chunks.select_related("source")[:24],
            "form": form,
        },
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
