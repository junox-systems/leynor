"""Deterministic IR evaluation & regression suite for ContextLibrary."""

from datetime import timedelta

from django.db import connection
from django.urls import reverse
from django.utils import timezone
import pytest

from apps.context_library.models import (
    ContextChunk,
    ContextLibrary,
    ContextRole,
    ContextSource,
    RetrievalLog,
)
from apps.context_library.services import _expand_neighbors, retrieve, select_for_pack
from apps.context_library.tasks import prune_retrieval_logs
from apps.orgs.models import Membership, Organization, Role
from apps.orgs.rbac import assign_user
from apps.users.models import User


@pytest.mark.django_db
def test_jaccard_mmr_penalizes_cross_source_duplicates():
    org = Organization.objects.create(name="Eval Org")
    lib = ContextLibrary.objects.create(organization=org, name="Lib", role=ContextRole.CONTENT)
    s1 = ContextSource.objects.create(library=lib, title="Doc A")
    s2 = ContextSource.objects.create(library=lib, title="Doc B")
    s3 = ContextSource.objects.create(library=lib, title="Doc C")

    c1 = ContextChunk.objects.create(
        organization=org, library=lib, source=s1, role=ContextRole.CONTENT,
        chunk_index=0, content="Carousel retention improves when slide one opens a curiosity loop.",
        char_count=66, signal_score=1.5,
    )
    c1.bm25 = 5.0
    c2_dup = ContextChunk.objects.create(
        organization=org, library=lib, source=s2, role=ContextRole.CONTENT,
        chunk_index=0, content="Carousel retention improves when slide one opens a curiosity loop!",
        char_count=66, signal_score=1.4,
    )
    c2_dup.bm25 = 4.8
    c3_unique = ContextChunk.objects.create(
        organization=org, library=lib, source=s3, role=ContextRole.CONTENT,
        chunk_index=0, content="Ending with one saveable checklist drives 3x more bookmark shares.",
        char_count=66, signal_score=1.3,
    )
    c3_unique.bm25 = 4.2

    chosen, _ = select_for_pack(
        [c1, c2_dup, c3_unique], max_per_source=2, max_chars=500, limit=2, mmr_lambda=0.6
    )
    assert [c.pk for c in chosen] == [c1.pk, c3_unique.pk]


@pytest.mark.django_db
def test_neighbor_expansion_attaches_adjacent_chunks():
    org = Organization.objects.create(name="NB Org")
    lib = ContextLibrary.objects.create(organization=org, name="Lib", role=ContextRole.CONTENT)
    src = ContextSource.objects.create(library=lib, title="Book")

    c0 = ContextChunk.objects.create(
        organization=org, library=lib, source=src, role=ContextRole.CONTENT,
        chunk_index=0, content="Intro paragraph.", char_count=16, signal_score=1.0,
    )
    c1 = ContextChunk.objects.create(
        organization=org, library=lib, source=src, role=ContextRole.CONTENT,
        chunk_index=1, content="Core claim here.", char_count=16, signal_score=1.5,
    )
    c2 = ContextChunk.objects.create(
        organization=org, library=lib, source=src, role=ContextRole.CONTENT,
        chunk_index=2, content="Supporting proof.", char_count=17, signal_score=1.0,
    )

    merged, total = _expand_neighbors([c1], max_chars=200, used_chars=16)
    assert [c.pk for c in merged] == [c0.pk, c1.pk, c2.pk]
    assert total == 49


@pytest.mark.django_db
def test_retrieve_logs_and_prunes_and_respects_limit_18(monkeypatch):
    org = Organization.objects.create(name="Log Org")
    synth = ContextLibrary.objects.create(organization=org, name="How", role=ContextRole.SYNTHESIZER)
    content = ContextLibrary.objects.create(organization=org, name="What", role=ContextRole.CONTENT)
    s_how = ContextSource.objects.create(library=synth, title="Voice")
    s_what = ContextSource.objects.create(library=content, title="Facts")

    for i in range(10):
        ContextChunk.objects.create(
            organization=org, library=synth, source=s_how, role=ContextRole.SYNTHESIZER,
            chunk_index=i, content=f"Voice rule {i} about concise hooks.", char_count=34, signal_score=1.2,
        )
        ContextChunk.objects.create(
            organization=org, library=content, source=s_what, role=ContextRole.CONTENT,
            chunk_index=i,
            content=f"Stat {i}: saves increased {10 + i}%.", char_count=34, signal_score=1.2,
        )

    # Use real ParadeDB BM25 on PostgreSQL; only stub on SQLite fallback
    if connection.vendor != "postgresql":
        monkeypatch.setattr(
            "apps.context_library.services._paradedb_candidates",
            lambda qs, terms, *, limit: list(qs.order_by("chunk_index")[:limit]),
        )

    pack = retrieve(
        "hooks saves",
        organization=org,
        max_per_source=10,
        expand_neighbors=False,
        caller="eval.test",
    )
    assert len(pack.synthesizer) == 9
    assert len(pack.content) == 9

    log = RetrievalLog.objects.get(organization=org, caller="eval.test")
    assert len(log.returned_chunk_ids) == 18

    old_log = RetrievalLog.objects.create(organization=org, query="old")
    RetrievalLog.objects.filter(pk=old_log.pk).update(
        created_at=timezone.now() - timedelta(days=181)
    )
    assert prune_retrieval_logs(days=180) == 1
    assert RetrievalLog.objects.filter(pk=log.pk).exists()


@pytest.mark.django_db
def test_paradedb_heading_boost_stemmer_and_search_view(client):
    if connection.vendor != "postgresql":
        pytest.skip("Requires ParadeDB PostgreSQL")

    user = User.objects.create_user(username="iruser", email="ir@example.com", password="pw")
    org = Organization.objects.create(name="ParadeDB Org")
    role, _ = Role.objects.get_or_create(name="owner")
    assign_user(Membership.objects.create(organization=org, user=user), role)

    lib = ContextLibrary.objects.create(organization=org, name="Playbook", role=ContextRole.CONTENT)
    src = ContextSource.objects.create(library=lib, title="Retention Guide")

    c_body = ContextChunk.objects.create(
        organization=org,
        library=lib,
        source=src,
        role=ContextRole.CONTENT,
        chunk_index=0,
        heading="General Notes",
        content="General notes mentioning distribution briefly.",
        char_count=48,
        signal_score=1.0,
    )
    c_heading = ContextChunk.objects.create(
        organization=org,
        library=lib,
        source=src,
        role=ContextRole.CONTENT,
        chunk_index=1,
        heading="Carousel Retention Hooks",
        content="Retaining readers on slide two requires an open loop.",
        char_count=53,
        signal_score=1.0,
    )

    pack = retrieve(
        "carousel retention",
        organization=org,
        expand_neighbors=False,
        caller="eval.paradedb",
    )
    assert pack.content
    assert pack.content[0].pk == c_heading.pk
    assert c_body.pk != pack.content[0].pk

    client.force_login(user)
    res = client.get(reverse("context_library"), {"q": "retention"})
    assert res.status_code == 200
    assert b"Retention Guide" in res.content
