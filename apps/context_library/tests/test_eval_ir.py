"""Deterministic IR evaluation & regression suite for ContextLibrary."""

from datetime import timedelta

from django.db import connection
from django.urls import reverse
from django.utils import timezone
import pytest

from apps.context_library.models import (
    ChunkTopic,
    ContextChunk,
    ContextLibrary,
    ContextRole,
    ContextSource,
    ContextTopic,
    RetrievalLog,
)
from apps.context_library.services import (
    _expand_neighbors,
    _paradedb_candidates,
    _rm3_expand_terms,
    _topic_boost_ids,
    retrieve,
    select_for_pack,
)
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


@pytest.mark.django_db
def test_rm3_expansion_and_stem_topic_boost():
    org = Organization.objects.create(name="RM3 Org")
    lib = ContextLibrary.objects.create(organization=org, name="Playbook", role=ContextRole.CONTENT)
    src = ContextSource.objects.create(library=lib, title="Guide")
    chunk = ContextChunk.objects.create(
        organization=org,
        library=lib,
        source=src,
        role=ContextRole.CONTENT,
        chunk_index=0,
        heading="Hook Timing",
        content="Opening loops boost carousel completion rates and carousel bookmark saves.",
        char_count=65,
        signal_score=1.2,
    )
    topic = ContextTopic.objects.create(
        library=lib, label="retain", keywords=["retain", "loops"]
    )
    ChunkTopic.objects.create(chunk=chunk, topic=topic, score=1.5)

    # Inflected query "retaining" matches topic keyword "retain" via 4-char stem prefix.
    assert chunk.pk in _topic_boost_ids(org, ["retaining"])

    chunk2 = ContextChunk.objects.create(
        organization=org,
        library=lib,
        source=src,
        role=ContextRole.CONTENT,
        chunk_index=1,
        heading="Slide Pacing",
        content="Strong carousel structure keeps readers swiping.",
        char_count=48,
        signal_score=1.1,
    )

    # RM3 extracts frequent non-query corpus terms across top hits.
    extra = _rm3_expand_terms([chunk, chunk2], ["loops"])
    assert "carousel" in extra


@pytest.mark.django_db
def test_ir_benchmark_mrr_and_recall():
    if connection.vendor != "postgresql":
        pytest.skip("Requires ParadeDB PostgreSQL")

    org = Organization.objects.create(name="Bench Org")
    synth = ContextLibrary.objects.create(organization=org, name="Voice", role=ContextRole.SYNTHESIZER)
    content = ContextLibrary.objects.create(organization=org, name="Facts", role=ContextRole.CONTENT)
    s_voice = ContextSource.objects.create(library=synth, title="Tone Manual")
    s_prod = ContextSource.objects.create(library=content, title="Product Spec")
    s_noise = ContextSource.objects.create(library=content, title="Misc Notes")

    def add(lib, src, role, idx, heading, text):
        return ContextChunk.objects.create(
            organization=org,
            library=lib,
            source=src,
            role=role,
            chunk_index=idx,
            heading=heading,
            content=text,
            char_count=len(text),
            signal_score=1.2,
        )

    c_hook = add(
        synth, s_voice, ContextRole.SYNTHESIZER, 0,
        "Opening Hook Formula",
        "Start slide one with a bold contrarian claim and an unresolved curiosity gap.",
    )
    c_cta = add(
        synth, s_voice, ContextRole.SYNTHESIZER, 1,
        "Closing CTA Rules",
        "End every carousel with one saveable checklist and a single direct action.",
    )
    c_pricing = add(
        content, s_prod, ContextRole.CONTENT, 0,
        "Enterprise Pricing Tiers",
        "Annual workspace plans include unlimited seats and dedicated S3 artifact buckets.",
    )
    c_latency = add(
        content, s_prod, ContextRole.CONTENT, 1,
        "ParadeDB Search Latency",
        "Partitioned BM25 indexes keep p95 retrieval under 15ms per organization.",
    )
    add(content, s_noise, ContextRole.CONTENT, 0, "Team Lunch", "Friday pizza order at noon.")
    add(content, s_noise, ContextRole.CONTENT, 1, "Office WiFi", "Guest network rotates monthly.")

    cases = [
        ("contrarian hook slide", "synthesizer", {c_hook.pk}),
        ("saveable checklist cta", "synthesizer", {c_cta.pk}),
        ("enterprise pricing seats", "content", {c_pricing.pk}),
        ("paradedb bm25 latency", "content", {c_latency.pk}),
    ]

    rr_sum = 0.0
    hits_found = 0
    for query, role_attr, expected in cases:
        pack = retrieve(query, organization=org, expand_neighbors=False, caller="eval.bench")
        ranked = [c.pk for c in getattr(pack, role_attr)[:6]]
        rank = next((i + 1 for i, pk in enumerate(ranked) if pk in expected), None)
        if rank is not None:
            rr_sum += 1.0 / rank
            hits_found += 1

    mrr = rr_sum / len(cases)
    recall_at_6 = hits_found / len(cases)
    assert mrr >= 0.75, f"MRR too low: {mrr}"
    assert recall_at_6 >= 0.8, f"Recall@6 too low: {recall_at_6}"


@pytest.mark.django_db
def test_both_role_library_serves_synthesizer_and_content():
    if connection.vendor != "postgresql":
        pytest.skip("Requires ParadeDB PostgreSQL")

    org = Organization.objects.create(name="Both Org")
    both_lib = ContextLibrary.objects.create(
        organization=org, name="Playbook + Facts", role=ContextRole.BOTH
    )
    src = ContextSource.objects.create(library=both_lib, title="Mixed Guide")
    c0 = ContextChunk.objects.create(
        organization=org,
        library=both_lib,
        source=src,
        role=ContextRole.BOTH,
        chunk_index=0,
        heading="Overview",
        content="Carousel benchmarks show saves double when slide two teaches a framework.",
        char_count=73,
        signal_score=1.3,
    )
    c1 = ContextChunk.objects.create(
        organization=org,
        library=both_lib,
        source=src,
        role=ContextRole.BOTH,
        chunk_index=1,
        heading="Details",
        content="Each framework slide uses short sentences and benchmarks.",
        char_count=57,
        signal_score=1.2,
    )

    pack = retrieve(
        "benchmarks",
        organization=org,
        limit=2,
        expand_neighbors=False,
        caller="eval.both",
    )
    synth_ids = {c.pk for c in pack.synthesizer}
    content_ids = {c.pk for c in pack.content}
    assert len(synth_ids) == 1
    assert len(content_ids) == 1
    assert synth_ids | content_ids == {c0.pk, c1.pk}


@pytest.mark.django_db
def test_rm3_downweight_on_match_all_miss():
    if connection.vendor != "postgresql":
        pytest.skip("Requires ParadeDB PostgreSQL")

    org = Organization.objects.create(name="RM3 Weight Org")
    lib = ContextLibrary.objects.create(organization=org, name="Facts", role=ContextRole.CONTENT)
    src = ContextSource.objects.create(library=lib, title="Guide")
    c_direct = ContextChunk.objects.create(
        organization=org,
        library=lib,
        source=src,
        role=ContextRole.CONTENT,
        chunk_index=0,
        heading="Overview",
        content="Carousel benchmarks show saves double on slide two.",
        char_count=51,
        signal_score=1.2,
    )
    ContextChunk.objects.create(
        organization=org,
        library=lib,
        source=src,
        role=ContextRole.CONTENT,
        chunk_index=1,
        heading="Notes",
        content="Carousel formatting uses clean typography.",
        char_count=42,
        signal_score=1.2,
    )

    # "nonexistent" forces MatchAll -> 0 hits -> RM3 MatchAny with original term boosted 1.0 vs extra 0.4.
    pack = retrieve(
        "benchmarks nonexistent",
        organization=org,
        expand_neighbors=False,
        caller="eval.rm3",
    )
    assert pack.content
    assert pack.content[0].pk == c_direct.pk


@pytest.mark.django_db
def test_rm3_skips_prf_when_guard_trips(monkeypatch):
    org = Organization.objects.create(name="Guard Org")
    lib = ContextLibrary.objects.create(organization=org, name="Facts", role=ContextRole.CONTENT)
    src = ContextSource.objects.create(library=lib, title="Guide")
    low_hit = ContextChunk.objects.create(
        organization=org,
        library=lib,
        source=src,
        role=ContextRole.CONTENT,
        chunk_index=0,
        heading="Weak",
        content="Weak tangential hit.",
        char_count=20,
        signal_score=1.0,
    )
    low_hit.bm25 = 0.0

    class _FakeQS:
        def __init__(self, rows):
            self._rows = rows

        def filter(self, *_a, **_kw):
            return self

        def annotate(self, **_kw):
            return self

        def order_by(self, *_a):
            return self._rows

    # First filter (MatchAll) returns []; second (MatchAny) returns [low_hit] with bm25=0.0.
    calls = {"n": 0}

    class _SeqQS:
        def filter(self, *_a, **_kw):
            calls["n"] += 1
            return _FakeQS([] if calls["n"] == 1 else [low_hit])

    prf_called = []
    monkeypatch.setattr(
        "apps.context_library.services._rm3_expand_terms",
        lambda *a, **kw: prf_called.append(True) or ["extra"],
    )

    hits = _paradedb_candidates(_SeqQS(), ["weak", "missing"], limit=5)
    assert hits == [low_hit]
    assert prf_called == []
