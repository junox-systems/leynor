from datetime import UTC, datetime

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.brands.models import Brand
from apps.campaigns.models import Campaign
from apps.creation.models import Carousel
from apps.creation.schemas import default_carousel_doc
from apps.distribution.adapters import ChannelAdapter, PublishUnavailable, adapter_for
from apps.distribution.models import (
    ChannelAccount,
    MetricSnapshot,
    Platform,
    Publication,
    PublicationStatus,
)
from apps.orgs.models import Membership, Organization, Role
from apps.orgs.rbac import assign_user
from apps.projects.models import Project
from apps.users.models import User


@pytest.fixture
def dist_env(db):
    user = User.objects.create_user(username="duser", email="d@example.com", password="pw")
    other_user = User.objects.create_user(username="dother", email="do@example.com", password="pw")
    org = Organization.objects.create(name="Dist Org")
    other_org = Organization.objects.create(name="Dist Other")
    role, _ = Role.objects.get_or_create(name="owner")
    assign_user(Membership.objects.create(organization=org, user=user), role)
    assign_user(Membership.objects.create(organization=other_org, user=other_user), role)

    brand = Brand.objects.create(organization=org, name="Acme")
    project = Project.objects.create(organization=org, brand=brand, title="Q1")
    campaign = Campaign.objects.create(project=project, title="Spring Launch")
    carousel = Carousel.objects.create(
        campaign=campaign,
        title="Spring Carousel",
        channels=["instagram", "linkedin"],
        doc=default_carousel_doc("Spring Carousel"),
    )
    ig_acc = ChannelAccount.objects.create(
        organization=org,
        brand=brand,
        platform=Platform.INSTAGRAM,
        label="@acme_ig",
        external_account_id="ig_123",
        access_token="tok_ig",
    )
    li_acc = ChannelAccount.objects.create(
        organization=org,
        brand=brand,
        platform=Platform.LINKEDIN,
        label="Acme LinkedIn",
        external_account_id="urn:li:org:999",
        access_token="tok_li",
    )
    other_acc = ChannelAccount.objects.create(
        organization=other_org,
        platform=Platform.INSTAGRAM,
        label="@other",
        external_account_id="ig_999",
        access_token="tok_other",
    )
    return {
        "user": user,
        "org": org,
        "brand": brand,
        "campaign": campaign,
        "carousel": carousel,
        "ig_acc": ig_acc,
        "li_acc": li_acc,
        "other_acc": other_acc,
    }


@pytest.mark.django_db
def test_publication_cross_org_rejected(dist_env):
    pub = Publication(
        campaign=dist_env["campaign"],
        account=dist_env["other_acc"],
        carousel=dist_env["carousel"],
    )
    with pytest.raises(ValidationError):
        pub.full_clean()


@pytest.mark.django_db
def test_channel_adapters_uniform_contract(dist_env):
    def fake_transport(op, **kwargs):
        if op.endswith(".publish"):
            return {"id": "ext-1", "url": "https://example.com/p/1"}
        if op == "linkedin.metrics":
            return {"impressionCount": 500, "shareCount": 12, "clickCount": 8}
        return {"impressions": 500, "reach": 420, "saved": 35, "shares": 12}

    ig_pub = Publication.objects.create(
        campaign=dist_env["campaign"],
        account=dist_env["ig_acc"],
        carousel=dist_env["carousel"],
    )
    li_pub = Publication.objects.create(
        campaign=dist_env["campaign"],
        account=dist_env["li_acc"],
        carousel=dist_env["carousel"],
    )

    for platform, pub in (("instagram", ig_pub), ("linkedin", li_pub)):
        adapter = adapter_for(platform, transport=fake_transport)
        assert isinstance(adapter, ChannelAdapter)
        assert adapter.validate_account(pub.account)
        res = adapter.publish(pub, media_urls=["https://cdn.example.com/1.png"])
        assert res.external_id == "ext-1"
        pub.external_id = res.external_id
        metrics = adapter.fetch_metrics(pub)
        assert metrics.impressions == 500

    unconfigured = adapter_for("instagram")
    with pytest.raises(PublishUnavailable):
        unconfigured.publish(ig_pub, media_urls=["https://cdn.example.com/1.png"])


@pytest.mark.django_db
def test_calendar_filters_full_and_htmx(client, dist_env):
    client.force_login(dist_env["user"])
    Publication.objects.create(
        campaign=dist_env["campaign"],
        account=dist_env["ig_acc"],
        carousel=dist_env["carousel"],
        status=PublicationStatus.SCHEDULED,
        scheduled_for=datetime(2026, 12, 20, 10, 0, tzinfo=UTC),
    )
    Publication.objects.create(
        campaign=dist_env["campaign"],
        account=dist_env["li_acc"],
        carousel=dist_env["carousel"],
        status=PublicationStatus.PUBLISHED,
        scheduled_for=datetime(2026, 12, 21, 14, 0, tzinfo=UTC),
    )
    # Cross-org publication should never appear
    other_org = dist_env["other_acc"].organization
    other_proj = Project.objects.create(organization=other_org, title="Other P")
    other_camp = Campaign.objects.create(project=other_proj, title="Other Secret Camp")
    Publication.objects.create(
        campaign=other_camp,
        account=dist_env["other_acc"],
        scheduled_for=datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
    )

    url = reverse("distribution_calendar")
    res_full = client.get(url)
    assert res_full.status_code == 200
    assert b"@acme_ig" in res_full.content
    assert b"Acme LinkedIn" in res_full.content
    assert b"Other Secret Camp" not in res_full.content

    # Boosted navigation (HX-Request + HX-Boosted) must return full page, not partial
    res_boosted = client.get(url, HTTP_HX_REQUEST="true", HTTP_HX_BOOSTED="true")
    assert res_boosted.status_code == 200
    assert b"Schedule Calendar" in res_boosted.content

    res_htmx = client.get(
        url,
        {"platform": Platform.INSTAGRAM, "month": "2026-12"},
        HTTP_HX_REQUEST="true",
    )
    assert res_htmx.status_code == 200
    assert b"@acme_ig" in res_htmx.content
    assert b"Acme LinkedIn" not in res_htmx.content

    snap = MetricSnapshot.objects.create(
        publication=Publication.objects.filter(account=dist_env["ig_acc"]).first(),
        impressions=100,
        saves=10,
        leads=2,
    )
    assert snap.organization == dist_env["org"]
