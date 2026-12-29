"""Tests for ContextLibrary DMR REST API + OrgApiKey Bearer authentication."""

from datetime import timedelta
import uuid

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.urls import reverse
from django.utils import timezone
import pytest

from apps.context_library.models import ContextLibrary, ContextSource, SourceStatus
from apps.orgs.models import ADMIN, MEMBER, OWNER, OrgApiKey, Organization, Role
from apps.users.models import User


@pytest.fixture
def api_env(db):
    user = User.objects.create_user(
        email="owner@example.com", username="owner", password="pw"
    )
    membership = Organization.create_with_owner("API Org", user)
    org = membership.organization
    other_user = User.objects.create_user(
        email="other@example.com", username="other", password="pw"
    )
    other_org = Organization.create_with_owner("Other API Org", other_user).organization

    _, owner_token = OrgApiKey.issue(
        organization=org, role=Role.objects.get(name=OWNER), name="owner-cli", created_by=user
    )
    _, admin_token = OrgApiKey.issue(
        organization=org, role=Role.objects.get(name=ADMIN), name="admin-cli", created_by=user
    )
    _, member_token = OrgApiKey.issue(
        organization=org, role=Role.objects.get(name=MEMBER), name="member-cli", created_by=user
    )
    _, other_token = OrgApiKey.issue(
        organization=other_org, role=Role.objects.get(name=OWNER), name="other-cli", created_by=other_user
    )
    return {
        "user": user,
        "org": org,
        "other_org": other_org,
        "owner_token": owner_token,
        "admin_token": admin_token,
        "member_token": member_token,
        "other_token": other_token,
    }


def _bearer(token: str) -> dict[str, str]:
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


@pytest.mark.django_db
def test_openapi_lists_context_routes_and_bearer_scheme(client):
    assert client.get(reverse("openapi")).status_code == 302
    staff = User.objects.create_user(
        email="ctx-docs-staff@example.com",
        username="ctxdocsstaff",
        password="pw",
        is_staff=True,
    )
    client.force_login(staff)
    res = client.get(reverse("openapi"))
    assert res.status_code == 200
    spec = res.json()
    assert "/api/v1/context/libraries/" in spec["paths"]
    assert "/api/v1/context/retrieve/" in spec["paths"]
    assert "org_bearer" in spec["components"]["securitySchemes"]


@pytest.mark.django_db
def test_bearer_key_lifecycle_revoked_and_expired(client, api_env):
    url = reverse("api-context-library-list")
    assert client.get(url).status_code == 401
    assert client.get(url, **_bearer("lyn_invalid")).status_code == 401

    key, raw = OrgApiKey.issue(
        organization=api_env["org"],
        role=Role.objects.get(name=MEMBER),
        name="temp",
        expires_at=timezone.now() - timedelta(minutes=1),
    )
    assert client.get(url, **_bearer(raw)).status_code == 401

    key.expires_at = None
    key.save(update_fields=["expires_at"])
    assert client.get(url, **_bearer(raw)).status_code == 200
    assert client.get(url, HTTP_AUTHORIZATION=f"bearer {raw}").status_code == 200

    key.revoke()
    assert client.get(url, **_bearer(raw)).status_code == 401


@pytest.mark.django_db
def test_context_api_crud_upload_chunks_and_rbac(client, api_env):
    list_url = reverse("api-context-library-list")

    # Member and Admin can read, cannot mutate context libraries (need change_organization).
    assert client.get(list_url, **_bearer(api_env["member_token"])).status_code == 200
    for token in (api_env["member_token"], api_env["admin_token"]):
        assert (
            client.post(
                list_url,
                data={"name": "Nope", "tags": ["content"]},
                content_type="application/json",
                **_bearer(token),
            ).status_code
            == 403
        )

    # Owner can create library with tags, add tagged text + file sources, filter by tag, read chunks.
    create_res = client.post(
        list_url,
        data={"name": "CLI Docs", "tags": ["Docs", "CLI"], "description": "API docs"},
        content_type="application/json",
        **_bearer(api_env["owner_token"]),
    )
    assert create_res.status_code == 201
    assert create_res.json()["tags"] == ["docs", "cli"]
    lib_id = create_res.json()["id"]

    assert len(client.get(list_url + "?tag=cli", **_bearer(api_env["member_token"])).json()) == 1
    assert len(client.get(list_url + "?tag=missing", **_bearer(api_env["member_token"])).json()) == 0

    # Text source creation ingests inline in sync test Q_CLUSTER.
    sources_url = reverse("api-context-source-list", args=[lib_id])
    text_res = client.post(
        sources_url,
        data={
            "title": "Auth Guide",
            "body": "# Bearer Auth\n\nSend Authorization Bearer token.",
            "tags": ["auth"],
        },
        content_type="application/json",
        **_bearer(api_env["owner_token"]),
    )
    assert text_res.status_code == 201
    assert text_res.json()["tags"] == ["auth"]
    src_id = text_res.json()["id"]

    assert len(client.get(sources_url + "?tag=auth", **_bearer(api_env["member_token"])).json()) == 1
    assert len(client.get(sources_url + "?tag=other", **_bearer(api_env["member_token"])).json()) == 0

    # Chunks endpoint returns paginated chunks.
    chunks_res = client.get(
        reverse("api-context-chunk-list", args=[lib_id, src_id]),
        **_bearer(api_env["member_token"]),
    )
    assert chunks_res.status_code == 200
    assert chunks_res.json()["total"] >= 1
    assert "Bearer Auth" in chunks_res.json()["items"][0]["content"]

    # Multipart upload validates Magika + creates source.
    upload_url = reverse("api-context-source-upload", args=[lib_id])
    bad_upload = client.post(
        upload_url,
        {"file": SimpleUploadedFile("bad.md", b"<!doctype html><html><script>1</script></html>")},
        **_bearer(api_env["owner_token"]),
    )
    assert bad_upload.status_code == 400

    good_upload = client.post(
        upload_url,
        {"file": SimpleUploadedFile("notes.md", b"# Notes\n\nValid markdown body.")},
        **_bearer(api_env["owner_token"]),
    )
    assert good_upload.status_code == 201
    uploaded_src = ContextSource.objects.get(pk=good_upload.json()["id"])
    if uploaded_src.file:
        uploaded_src.file.delete(save=False)

    # Retry returns 409 when source is PROCESSING.
    ContextSource.objects.filter(pk=src_id).update(status=SourceStatus.PROCESSING)
    assert (
        client.post(
            reverse("api-context-source-retry", args=[lib_id, src_id]),
            **_bearer(api_env["owner_token"]),
        ).status_code
        == 409
    )

    # Cross-org isolation: other_org key gets 404.
    assert (
        client.get(
            reverse("api-context-library-detail", args=[lib_id]),
            **_bearer(api_env["other_token"]),
        ).status_code
        == 404
    )

    # Admin cannot delete library (403); owner can (200).
    detail_url = reverse("api-context-library-detail", args=[lib_id])
    assert client.delete(detail_url, **_bearer(api_env["admin_token"])).status_code == 403
    assert client.delete(detail_url, **_bearer(api_env["owner_token"])).status_code == 200
    assert not ContextLibrary.objects.filter(pk=lib_id).exists()


@pytest.mark.django_db
def test_context_api_retrieve_with_bearer_and_session(client, api_env):
    if connection.vendor != "postgresql":
        pytest.skip("Requires ParadeDB PostgreSQL")

    lib_res = client.post(
        reverse("api-context-library-list"),
        data={"name": "Playbook", "tags": ["voice"]},
        content_type="application/json",
        **_bearer(api_env["owner_token"]),
    )
    lib_id = lib_res.json()["id"]
    client.post(
        reverse("api-context-source-list", args=[lib_id]),
        data={
            "title": "Hooks",
            "body": "# Hooks\n\nOpen with a contrarian observation.",
            "tags": ["hooks"],
        },
        content_type="application/json",
        **_bearer(api_env["owner_token"]),
    )

    res = client.post(
        reverse("api-context-retrieve"),
        data={"query": "contrarian observation", "tags": ["hooks"]},
        content_type="application/json",
        **_bearer(api_env["member_token"]),
    )
    assert res.status_code == 200
    body = res.json()
    assert len(body["chunks"]) >= 1
    assert "contrarian" in body["prompt_blocks"].lower()

    miss = client.post(
        reverse("api-context-retrieve"),
        data={"query": "contrarian observation", "tags": ["nonexistent-tag"]},
        content_type="application/json",
        **_bearer(api_env["member_token"]),
    )
    assert miss.status_code == 200
    assert miss.json()["chunks"] == []

    # Unknown brand_id returns 422 rather than silently falling back to org-wide.
    bad_brand = client.post(
        reverse("api-context-retrieve"),
        data={"query": "contrarian observation", "brand_id": str(uuid.uuid4())},
        content_type="application/json",
        **_bearer(api_env["member_token"]),
    )
    assert bad_brand.status_code == 422

    # Session auth works on the same endpoint; explicit Bearer takes precedence over session.
    client.force_login(api_env["user"])
    sess_res = client.post(
        reverse("api-context-retrieve"),
        data={"query": "contrarian observation"},
        content_type="application/json",
    )
    assert sess_res.status_code == 200
    assert (
        client.post(
            reverse("api-context-retrieve"),
            data={"query": "contrarian observation"},
            content_type="application/json",
            **_bearer("lyn_invalid"),
        ).status_code
        == 401
    )
