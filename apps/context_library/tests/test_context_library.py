from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.brands.models import Brand
from apps.context_library.ingest import ingest_source
from apps.context_library.models import (
    ContextChunk,
    ContextLibrary,
    ContextRole,
    ContextSource,
    SourceStatus,
)
from apps.context_library.services import ContextPack, select_for_pack
from apps.context_library.tasks import ingest_source_task, reap_stuck_sources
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
    assert client.get(detail_url).status_code == 200

    add_url = reverse("context_library_add_sources", args=[lib.pk])
    add_res = client.get(add_url)
    assert add_res.status_code == 200
    assert b"context_library/SourceUploader" in add_res.content
    assert b'"csrfToken"' in add_res.content
    assert b'"accept"' in add_res.content
    assert b".pdf" in add_res.content

    upload_url = reverse("context_source_upload", args=[lib.pk])
    assert client.post(upload_url).status_code == 400

    # Upload infers title from filename and queues ingestion
    ing_res = client.post(
        upload_url,
        {
            "file": SimpleUploadedFile(
                "No-Bullshit-Strategy.md",
                b"# Differentiation\n\nBe different from category defaults, not just louder.",
            ),
        },
    )
    assert ing_res.status_code == 201
    assert lib.sources.count() == 1
    src = lib.sources.first()
    assert src.title == "No Bullshit Strategy"
    assert src.status == SourceStatus.READY
    assert src.last_indexed_at is not None
    detail_res = client.get(reverse("context_source_detail", args=[lib.pk, src.pk]))
    assert detail_res.status_code == 200
    assert b"Differentiation" in detail_res.content
    assert b"Be different from category defaults" in detail_res.content

    # Re-index / retry transitions cleanly
    retry_res = client.post(reverse("context_source_retry", args=[lib.pk, src.pk]))
    assert retry_res.status_code == 302
    src.refresh_from_db()
    assert src.status == SourceStatus.READY

    # Delete removes source and its chunks
    del_res = client.post(reverse("context_source_delete", args=[lib.pk, src.pk]))
    assert del_res.status_code == 302
    assert not ContextSource.objects.filter(pk=src.pk).exists()

    # Delete library removes library and redirects to index
    lib_del_res = client.post(reverse("context_library_delete", args=[lib.pk]))
    assert lib_del_res.status_code == 302
    assert not ContextLibrary.objects.filter(pk=lib.pk).exists()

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

    def boom(_src, **_kw):
        raise RuntimeError("corrupt stream")

    monkeypatch.setattr("apps.context_library.tasks.ingest_source", boom)
    assert ingest_source_task(str(src.pk)) == 0
    src.refresh_from_db()
    assert src.status == SourceStatus.FAILED
    assert src.error_message == "Ingestion failed. Check logs or retry."
    assert "corrupt stream" not in src.error_message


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


@pytest.mark.django_db
def test_ingest_atomic_claim_and_reap_stuck_sources(ctx_env):
    lib = ContextLibrary.objects.create(
        organization=ctx_env["org"], name="Queue Lib", role=ContextRole.CONTENT
    )
    already_running = ContextSource.objects.create(
        library=lib,
        title="Running",
        body="Body",
        status=SourceStatus.PROCESSING,
        processing_started_at=timezone.now() - timedelta(minutes=20),
    )
    recent = ContextSource.objects.create(
        library=lib,
        title="Recent",
        body="Body",
        status=SourceStatus.PROCESSING,
        processing_started_at=timezone.now() - timedelta(minutes=2),
    )
    exhausted = ContextSource.objects.create(
        library=lib,
        title="Exhausted",
        body="Body",
        status=SourceStatus.FAILED,
        attempts=3,
    )

    # Atomic claim rejects already-PROCESSING and attempt-exhausted rows.
    assert ingest_source_task(str(already_running.pk)) == 0
    assert ingest_source_task(str(exhausted.pk)) == 0

    # Reaper marks stale PROCESSING row FAILED, leaves recent row untouched.
    assert reap_stuck_sources(minutes=15) == 1
    already_running.refresh_from_db()
    recent.refresh_from_db()
    assert already_running.status == SourceStatus.FAILED
    assert already_running.error_message == "timed out"
    assert recent.status == SourceStatus.PROCESSING


@pytest.mark.django_db
def test_seed_schedules_idempotent():
    from django.apps import apps
    from django_q.models import Schedule

    from apps.context_library.apps import seed_schedules

    cfg = apps.get_app_config("context_library")
    seed_schedules(sender=cfg)
    seed_schedules(sender=cfg)
    names = set(
        Schedule.objects.filter(name__startswith="context_library.").values_list(
            "name", flat=True
        )
    )
    assert names == {
        "context_library.reap_stuck_sources",
        "context_library.prune_retrieval_logs",
    }
    reap = Schedule.objects.get(name="context_library.reap_stuck_sources")
    assert reap.func == "apps.context_library.tasks.reap_stuck_sources"
    assert reap.minutes == 5


@pytest.mark.django_db
def test_source_retry_resets_attempts_and_skips_processing(client, ctx_env, monkeypatch):
    client.force_login(ctx_env["user"])
    lib = ContextLibrary.objects.create(
        organization=ctx_env["org"], name="Retry Lib", role=ContextRole.CONTENT
    )
    exhausted = ContextSource.objects.create(
        library=lib,
        title="Exhausted",
        body="# Heading\n\nValid retryable content.",
        status=SourceStatus.FAILED,
        error_message="boom",
        attempts=3,
        processing_started_at=timezone.now(),
    )
    res = client.post(reverse("context_source_retry", args=[lib.pk, exhausted.pk]))
    assert res.status_code == 302
    exhausted.refresh_from_db()
    assert exhausted.status == SourceStatus.READY
    assert exhausted.error_message == ""
    assert exhausted.attempts == 1
    assert exhausted.chunk_count >= 1

    queued = []
    monkeypatch.setattr(
        "apps.context_library.services.async_task",
        lambda *args, **kwargs: queued.append(args),
    )
    running = ContextSource.objects.create(
        library=lib,
        title="Busy",
        body="Wait.",
        status=SourceStatus.PROCESSING,
        processing_started_at=timezone.now(),
    )
    res_busy = client.post(reverse("context_source_retry", args=[lib.pk, running.pk]))
    assert res_busy.status_code == 302
    assert queued == []
    running.refresh_from_db()
    assert running.status == SourceStatus.PROCESSING


@pytest.mark.django_db
def test_source_upload_validates_extension_and_empty_file(client, ctx_env):
    client.force_login(ctx_env["user"])
    lib = ContextLibrary.objects.create(
        organization=ctx_env["org"], name="Upload Lib", role=ContextRole.CONTENT
    )
    upload_url = reverse("context_source_upload", args=[lib.pk])

    bad_ext = client.post(
        upload_url,
        {"file": SimpleUploadedFile("payload.exe", b"MZ\x90\x00")},
    )
    assert bad_ext.status_code == 400
    assert "Unsupported file type" in bad_ext.json()["error"]

    empty = client.post(
        upload_url,
        {"file": SimpleUploadedFile("empty.md", b"")},
    )
    assert empty.status_code == 400
    assert "empty" in empty.json()["error"].lower()
    assert lib.sources.count() == 0


@pytest.mark.django_db
def test_context_library_rbac_member_and_admin_denied_mutations(client, ctx_env):
    member = User.objects.create_user(
        username="kbmember", email="member@example.com", password="pw"
    )
    admin = User.objects.create_user(
        username="kbadmin", email="admin@example.com", password="pw"
    )
    member_role = Role.objects.get(name="member")
    admin_role = Role.objects.get(name="admin")
    assign_user(Membership.objects.create(organization=ctx_env["org"], user=member), member_role)
    assign_user(Membership.objects.create(organization=ctx_env["org"], user=admin), admin_role)

    lib = ContextLibrary.objects.create(
        organization=ctx_env["org"], name="Protected Lib", role=ContextRole.CONTENT
    )
    src = ContextSource.objects.create(
        library=lib, title="Doc", body="Read only.", status=SourceStatus.READY
    )

    client.force_login(member)
    # Read views allowed for member; mutation controls hidden.
    index_res = client.get(reverse("context_library"))
    assert index_res.status_code == 200
    assert b"New library" not in index_res.content
    detail_res = client.get(reverse("context_library_detail", args=[lib.pk]))
    assert detail_res.status_code == 200
    assert b"Add sources" not in detail_res.content
    assert b"Delete library" not in detail_res.content
    src_res = client.get(reverse("context_source_detail", args=[lib.pk, src.pk]))
    assert src_res.status_code == 200
    assert b"Re-index" not in src_res.content
    assert b"Remove" not in src_res.content

    # All mutations denied with 403 for member.
    assert client.get(reverse("context_library_new")).status_code == 403
    assert client.post(reverse("context_library_new"), {"name": "X", "role": "content"}).status_code == 403
    assert client.get(reverse("context_library_add_sources", args=[lib.pk])).status_code == 403
    upload_res = client.post(
        reverse("context_source_upload", args=[lib.pk]),
        {"file": SimpleUploadedFile("note.txt", b"hello world")},
    )
    assert upload_res.status_code == 403
    assert upload_res.json()["error"] == "Permission denied."
    assert client.post(reverse("context_source_retry", args=[lib.pk, src.pk])).status_code == 403
    assert client.post(reverse("context_source_delete", args=[lib.pk, src.pk])).status_code == 403
    assert client.post(reverse("context_library_delete", args=[lib.pk])).status_code == 403
    assert ContextLibrary.objects.filter(pk=lib.pk).exists()
    assert ContextSource.objects.filter(pk=src.pk).exists()

    # Admin without delete_organization / change_organization also denied 403 on delete.
    client.force_login(admin)
    assert client.post(reverse("context_library_delete", args=[lib.pk])).status_code == 403
    assert ContextLibrary.objects.filter(pk=lib.pk).exists()


@pytest.mark.django_db
def test_source_upload_magic_bytes_and_safe_path(client, ctx_env, monkeypatch):
    monkeypatch.setattr("apps.context_library.services.async_task", lambda *a, **kw: None)
    client.force_login(ctx_env["user"])
    lib = ContextLibrary.objects.create(
        organization=ctx_env["org"], name="Hardened", role=ContextRole.CONTENT
    )
    upload_url = reverse("context_source_upload", args=[lib.pk])

    fake_pdf = client.post(upload_url, {"file": SimpleUploadedFile("fake.pdf", b"not a pdf")})
    assert fake_pdf.status_code == 400
    assert "PDF" in fake_pdf.json()["error"]

    fake_docx = client.post(upload_url, {"file": SimpleUploadedFile("fake.docx", b"not a zip")})
    assert fake_docx.status_code == 400
    assert "DOCX" in fake_docx.json()["error"]

    binary_txt = client.post(upload_url, {"file": SimpleUploadedFile("bin.txt", b"abc\x00def")})
    assert binary_txt.status_code == 400
    assert "binary" in binary_txt.json()["error"].lower()

    html_as_md = client.post(
        upload_url,
        {"file": SimpleUploadedFile("trap.md", b"<!doctype html><html><script>alert(1)</script></html>")},
    )
    assert html_as_md.status_code == 400
    assert "does not match .md" in html_as_md.json()["error"]

    code_md = client.post(
        upload_url,
        {"file": SimpleUploadedFile("snippets.md", b"# Code Notes\n\n```python\nimport json\nprint(json.dumps({'ok': True}))\n```\n")},
    )
    assert code_md.status_code == 201
    code_src = ContextSource.objects.get(pk=code_md.json()["id"])
    if code_src.file:
        code_src.file.delete(save=False)

    ok = client.post(
        upload_url,
        {"file": SimpleUploadedFile("valid-note.md", b"# Hello\n\nClean UTF-8 body.")},
    )
    assert ok.status_code == 201
    src = ContextSource.objects.get(pk=ok.json()["id"])
    assert "valid-note" not in src.file.name
    assert src.file.name.startswith(f"context/{ctx_env['org'].pk}/")
    assert src.file.name.endswith(".md")
    if src.file:
        src.file.delete(save=False)


@pytest.mark.django_db
def test_ingest_strips_data_uri_and_source_detail_paginates(client, ctx_env):
    client.force_login(ctx_env["user"])
    lib = ContextLibrary.objects.create(
        organization=ctx_env["org"], name="Book Lib", role=ContextRole.CONTENT
    )
    src = ContextSource.objects.create(
        library=lib,
        title="SVG Book",
        body="# Chapter 1\n\n![](data:image/svg+xml;base64,PHN2Zy8+)\n\nReal readable text.",
    )
    ingest_source(src)
    assert "data:image" not in src.chunks.first().content

    # Seed 55 chunks and verify 50/page pagination.
    ContextChunk.objects.bulk_create(
        [
            ContextChunk(
                organization=ctx_env["org"],
                library=lib,
                source=src,
                role=ContextRole.CONTENT,
                chunk_index=i + 1,
                heading="Ch",
                content=f"Chunk {i + 1}",
                char_count=8,
                signal_score=1.0,
            )
            for i in range(55)
        ]
    )
    p1 = client.get(reverse("context_source_detail", args=[lib.pk, src.pk]))
    p2 = client.get(reverse("context_source_detail", args=[lib.pk, src.pk]) + "?page=2")
    assert p1.status_code == 200
    assert p2.status_code == 200
    assert len(p1.context["chunks"]) == 50
    assert len(p2.context["chunks"]) == 6


@pytest.mark.django_db
def test_reap_stuck_sources_default_exceeds_q_timeout(ctx_env):
    lib = ContextLibrary.objects.create(
        organization=ctx_env["org"], name="Reap Lib", role=ContextRole.CONTENT
    )
    still_running = ContextSource.objects.create(
        library=lib,
        title="20m",
        body="Body",
        status=SourceStatus.PROCESSING,
        processing_started_at=timezone.now() - timedelta(minutes=20),
    )
    truly_stuck = ContextSource.objects.create(
        library=lib,
        title="40m",
        body="Body",
        status=SourceStatus.PROCESSING,
        processing_started_at=timezone.now() - timedelta(minutes=40),
    )
    assert reap_stuck_sources() == 1
    still_running.refresh_from_db()
    truly_stuck.refresh_from_db()
    assert still_running.status == SourceStatus.PROCESSING
    assert truly_stuck.status == SourceStatus.FAILED


@pytest.mark.django_db
def test_ingest_source_stale_worker_guard_preserves_newer_chunks(ctx_env):
    lib = ContextLibrary.objects.create(
        organization=ctx_env["org"], name="Race Lib", role=ContextRole.CONTENT
    )
    t_old = timezone.now() - timedelta(minutes=40)
    t_new = timezone.now()
    src = ContextSource.objects.create(
        library=lib,
        title="Race Doc",
        body="# Fresh\n\nNew content.",
        status=SourceStatus.PROCESSING,
        processing_started_at=t_new,
    )
    ContextChunk.objects.create(
        organization=ctx_env["org"],
        library=lib,
        source=src,
        role=ContextRole.CONTENT,
        chunk_index=0,
        heading="Fresh",
        content="Kept chunk",
        char_count=10,
        signal_score=1.0,
    )
    assert ingest_source(src, expected_started_at=t_old) == 0
    assert list(src.chunks.values_list("content", flat=True)) == ["Kept chunk"]
