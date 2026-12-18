import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.brands.models import Brand
from apps.context_library.ingest import classify_chunk_type, ingest_source
from apps.context_library.models import (
    ChunkType,
    ContextChunk,
    ContextLibrary,
    ContextRole,
    ContextSource,
    ContextTopic,
    SourceStatus,
)
from apps.context_library.services import ContextPack, select_for_pack
from apps.context_library.tasks import ingest_source_task
from apps.orgs.models import Membership, Organization, Role
from apps.orgs.rbac import assign_user
from apps.users.models import User


@pytest.fixture
def ctx_env(db, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    user = User.objects.create_user(username="kbuser", email="kb@example.com", password="pw")
    other_user = User.objects.create_user(username="kbother", email="kbo@example.com", password="pw")
    org = Organization.objects.create(name="KB Org")
    other_org = Organization.objects.create(name="KB Other")
    role, _ = Role.objects.get_or_create(name="owner")
    assign_user(Membership.objects.create(organization=org, user=user), role)
    assign_user(Membership.objects.create(organization=other_org, user=other_user), role)
    brand = Brand.objects.create(organization=org, name="Acme")
    other_brand = Brand.objects.create(organization=other_org, name="OtherBrand")
    return {
        "user": user,
        "org": org,
        "other_org": other_org,
        "brand": brand,
        "other_brand": other_brand,
    }


@pytest.mark.django_db
def test_context_library_cross_org_rejected(ctx_env):
    lib = ContextLibrary(
        organization=ctx_env["org"],
        name="Bad",
        role=ContextRole.SYNTHESIZER,
        brand=ctx_env["other_brand"],
    )
    with pytest.raises(ValidationError):
        lib.full_clean()


@pytest.mark.django_db
def test_xberg_ingest_creates_chunks_and_topics(ctx_env):
    lib = ContextLibrary.objects.create(
        organization=ctx_env["org"],
        name="Copywriting Playbook",
        role=ContextRole.SYNTHESIZER,
        brand=ctx_env["brand"],
    )
    src = ContextSource.objects.create(
        library=lib,
        title="Hook Rules",
        body=(
            "# First Three Seconds\n\n"
            "Open a curiosity loop in the first seven words. Never start with a bare title.\n\n"
            "# Payoff Slide\n\n"
            "End with one saveable checklist and a single clear call to action."
        ),
    )
    count = ingest_source(src)
    assert count >= 1
    assert ContextChunk.objects.filter(source=src).count() == count
    assert ContextTopic.objects.filter(library=lib).exists()

    # File upload via xberg
    file_src = ContextSource.objects.create(
        library=lib,
        title="Notes",
        file=SimpleUploadedFile("notes.txt", b"Pricing clarity increases retention and saves."),
    )
    assert ingest_source(file_src) >= 1


@pytest.mark.django_db
def test_context_pack_diversity_and_prompt_blocks(ctx_env):
    synth_lib = ContextLibrary.objects.create(
        organization=ctx_env["org"], name="Voice", role=ContextRole.SYNTHESIZER
    )
    content_lib = ContextLibrary.objects.create(
        organization=ctx_env["org"], name="Product", role=ContextRole.CONTENT
    )
    s1 = ContextSource.objects.create(library=synth_lib, title="Tone")
    s2 = ContextSource.objects.create(library=content_lib, title="Specs")

    c1 = ContextChunk.objects.create(
        organization=ctx_env["org"], library=synth_lib, source=s1, role=ContextRole.SYNTHESIZER,
        chunk_index=0, heading="Voice", content="Speak directly with concrete numbers.", char_count=37, signal_score=1.5
    )
    c2 = ContextChunk.objects.create(
        organization=ctx_env["org"], library=synth_lib, source=s1, role=ContextRole.SYNTHESIZER,
        chunk_index=1, heading="Voice", content="Avoid buzzwords and hollow triads.", char_count=34, signal_score=1.2
    )
    c3 = ContextChunk.objects.create(
        organization=ctx_env["org"], library=content_lib, source=s2, role=ContextRole.CONTENT,
        chunk_index=0, heading="Specs", content="ParadeDB indexes BM25 inside Postgres.", char_count=38, signal_score=1.4
    )

    chosen, total = select_for_pack([c1, c2], max_per_source=1, max_chars=500, limit=5)
    assert chosen == [c1]
    assert total == 37

    pack = ContextPack(synthesizer=[c1], content=[c3], total_chars=75)
    rendered = pack.as_prompt_blocks()
    assert "HOW (Synthesizer" in rendered
    assert "WHAT (Content" in rendered
    assert "ParadeDB indexes BM25" in rendered


@pytest.mark.django_db
def test_context_library_views_and_tenancy(client, ctx_env):
    client.force_login(ctx_env["user"])
    res = client.post(
        reverse("context_library_new"),
        {
            "name": "Brand Strategy",
            "role": ContextRole.SYNTHESIZER,
            "brand": str(ctx_env["brand"].pk),
            "description": "How we position.",
        },
    )
    assert res.status_code == 302
    lib = ContextLibrary.objects.get(name="Brand Strategy")

    detail_url = reverse("context_library_detail", args=[lib.pk])
    # Blank title infers from uploaded filename, and user can rename later
    ing_res = client.post(
        detail_url,
        {
            "file": SimpleUploadedFile(
                "No-Bullshit-Strategy.md",
                b"# Differentiation\n\nBe different from category defaults, not just louder.",
            ),
        },
    )
    assert ing_res.status_code == 302
    assert lib.sources.count() == 1
    src = lib.sources.first()
    assert src.title == "No Bullshit Strategy"

    rename_res = client.post(
        reverse("context_source_rename", args=[lib.pk, src.pk]),
        {"title": "Positioning Playbook"},
    )
    assert rename_res.status_code == 302
    src.refresh_from_db()
    assert src.title == "Positioning Playbook"
    assert src.status == SourceStatus.READY
    assert src.last_indexed_at is not None

    # Re-index / retry transitions cleanly
    retry_res = client.post(reverse("context_source_retry", args=[lib.pk, src.pk]))
    assert retry_res.status_code == 302
    src.refresh_from_db()
    assert src.status == SourceStatus.READY

    # Delete rebuilds topics so no stale topics remain
    del_res = client.post(reverse("context_source_delete", args=[lib.pk, src.pk]))
    assert del_res.status_code == 302
    assert not ContextTopic.objects.filter(library=lib).exists()

    # Cross-org library returns 404
    other_lib = ContextLibrary.objects.create(
        organization=ctx_env["other_org"], name="Secret", role=ContextRole.CONTENT
    )
    assert client.get(reverse("context_library_detail", args=[other_lib.pk])).status_code == 404


@pytest.mark.django_db
def test_context_source_fsm_failure_records_error(ctx_env, monkeypatch):
    lib = ContextLibrary.objects.create(
        organization=ctx_env["org"], name="Faulty", role=ContextRole.CONTENT
    )
    src = ContextSource.objects.create(library=lib, title="Bad File", body="hello")

    def boom(_src):
        raise RuntimeError("corrupt stream")

    monkeypatch.setattr("apps.context_library.tasks.ingest_source", boom)
    assert ingest_source_task(str(src.pk)) == 0
    src.refresh_from_db()
    assert src.status == SourceStatus.FAILED
    assert "corrupt stream" in src.error_message


def test_classify_chunk_type():
    assert classify_chunk_type("How to structure a carousel:\n1. Hook\n2. Payoff") == ChunkType.FRAMEWORK
    assert classify_chunk_type('Founder said: "Retention beats raw reach every single week."') == ChunkType.QUOTE
    assert classify_chunk_type("Carousel saves rose 42% after switching to 4:5 format.") == ChunkType.STAT
    assert classify_chunk_type("Keep sentences short and direct.") == ChunkType.GENERAL


@pytest.mark.django_db
def test_rake_keyphrases_and_small_chunks(ctx_env):
    lib = ContextLibrary.objects.create(
        organization=ctx_env["org"], name="RAKE Test", role=ContextRole.CONTENT
    )
    long_section = " ".join(["Carousel retention hooks drive organic reach."] * 40)
    src = ContextSource.objects.create(
        library=lib,
        title="Hooks",
        body=f"# Organic Reach\n\n{long_section}",
    )
    count = ingest_source(src)
    assert count >= 2
    assert all(c.char_count <= 950 for c in src.chunks.all())
    assert all(c.heading == "Organic Reach" for c in src.chunks.all())
    labels = list(lib.topics.values_list("label", flat=True))
    assert any(" " in label for label in labels)
