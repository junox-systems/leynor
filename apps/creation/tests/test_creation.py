import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.brands.models import Audience, Brand, BrandFont
from apps.campaigns.models import Campaign, Goal
from apps.creation.models import Carousel, CarouselFormula, DeliverableStatus
from apps.creation.panels import carousel_studio_payload
from apps.creation.schemas import CarouselDraft, CarouselDraftSlide, default_carousel_doc
from apps.creation.services import draft_carousel
from apps.intelligence.models import AwarenessStage, Hypothesis, StrategyBrief
from apps.orgs.models import Membership, Organization, Role
from apps.orgs.rbac import assign_user
from apps.projects.models import Project
from apps.users.models import User


@pytest.fixture
def creation_env(db, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    user = User.objects.create_user(username="cuser", email="c@example.com", password="pw")
    other_user = User.objects.create_user(username="other", email="o@example.com", password="pw")
    org = Organization.objects.create(name="Studio Org")
    other_org = Organization.objects.create(name="Other Org")
    role, _ = Role.objects.get_or_create(name="owner")
    assign_user(Membership.objects.create(organization=org, user=user), role)
    assign_user(Membership.objects.create(organization=other_org, user=other_user), role)

    brand = Brand.objects.create(organization=org, name="Leynor Brand", tone="Direct")
    Audience.objects.create(
        brand=brand, name="Founders", wants="more leads", barrier="no time", primary=True
    )
    BrandFont.objects.create(
        organization=org,
        brand=brand,
        name="Display",
        family="Space Grotesk",
        file=SimpleUploadedFile("sg.woff2", b"wOF2data"),
    )
    project = Project.objects.create(organization=org, brand=brand, title="Q1")
    campaign = Campaign.objects.create(project=project, title="Carousel Push", goal="Grow saves")
    StrategyBrief.objects.create(
        campaign=campaign,
        awareness_stage=AwarenessStage.PROBLEM_AWARE,
        sophistication_stage=3,
        diagnosis="Too many generic tips",
        positioning="Real numbers only",
        pillars=["Proof", "Clarity"],
    )
    hyp = Hypothesis.objects.create(
        campaign=campaign,
        statement="If we publish framework carousels, saves increase.",
    )
    other_project = Project.objects.create(organization=other_org, title="Secret")
    other_campaign = Campaign.objects.create(project=other_project, title="Secret Camp")
    other_carousel = Carousel.objects.create(
        campaign=other_campaign,
        title="Hidden",
        doc=default_carousel_doc("Hidden"),
    )
    return {
        "user": user,
        "org": org,
        "campaign": campaign,
        "hypothesis": hyp,
        "other_carousel": other_carousel,
    }


@pytest.mark.django_db
def test_draft_carousel_uses_intelligence_and_updates_doc(monkeypatch, creation_env):
    carousel = Carousel.objects.create(
        campaign=creation_env["campaign"],
        hypothesis=creation_env["hypothesis"],
        title="5 Pricing Mistakes",
        formula=CarouselFormula.LISTICLE,
        goal=Goal.SAVES,
        channels=["instagram", "linkedin"],
        prompt="Focus on SaaS founder pricing.",
    )
    fake_draft = CarouselDraft(
        slides=[
            CarouselDraftSlide(
                role="hook",
                badge="STOP",
                heading="5 pricing mistakes costing you 40% MRR",
                body="Most miss #4.",
            ),
            CarouselDraftSlide(
                role="value",
                badge="01",
                heading="Charging per seat only",
                body="Cap usage instead.",
                list_items=["Anchor value", "Test yearly"],
            ),
            CarouselDraftSlide(
                role="payoff",
                badge="SAVE",
                heading="Review your tiers today",
                body="Save this checklist.",
            ),
        ],
        caption="Here is the exact pricing audit.",
        hashtags=["#saas", "#pricing"],
    )
    captured = {}

    def fake_structured(brief, *, output_type, model, instructions, model_settings=None):
        captured["brief"] = brief
        captured["model"] = model
        captured["model_settings"] = model_settings
        return fake_draft

    monkeypatch.setattr("apps.creation.services.structured", fake_structured)
    monkeypatch.setattr(
        "apps.creation.services.llm",
        lambda purpose, session=None: ("fake-model", {"temperature": 0.4}),
    )

    draft_carousel(carousel)
    carousel.refresh_from_db()

    assert captured["model"] == "fake-model"
    assert captured["model_settings"] == {"temperature": 0.4}

    assert "Too many generic tips" in captured["brief"]
    assert "If we publish framework carousels" in captured["brief"]
    assert len(carousel.doc["slides"]) == 3
    assert carousel.doc["format"] == "4:5"
    assert carousel.caption == "Here is the exact pricing audit."


@pytest.mark.django_db
def test_carousel_studio_payload_includes_brand_fonts(creation_env):
    carousel = Carousel.objects.create(
        campaign=creation_env["campaign"],
        title="Studio Test",
        channels=["linkedin"],
        doc=default_carousel_doc("Studio Test", fmt="1:1"),
    )
    payload = carousel_studio_payload(carousel)
    assert payload["doc"]["format"] == "1:1"
    assert len(payload["fonts"]) == 1
    assert payload["fonts"][0]["family"] == "Space Grotesk"
    assert payload["urls"]["save"].endswith(f"/creation/carousels/{carousel.pk}/")


@pytest.mark.django_db
def test_carousel_views_and_dmr_patch(client, creation_env):
    client.force_login(creation_env["user"])
    res = client.post(
        reverse("carousel_new", args=[creation_env["campaign"].pk]),
        {
            "title": "My Carousel",
            "formula": CarouselFormula.FRAMEWORK,
            "goal": Goal.SAVES,
            "channels": ["instagram", "linkedin"],
            "prompt": "Keep it sharp.",
        },
    )
    assert res.status_code == 302
    carousel = Carousel.objects.get(title="My Carousel")

    studio_res = client.get(reverse("carousel_studio", args=[carousel.pk]))
    assert studio_res.status_code == 200

    campaign_res = client.get(
        reverse("campaign_detail", args=[creation_env["campaign"].pk])
    )
    assert campaign_res.status_code == 200
    assert b"My Carousel" in campaign_res.content

    # Cross-org DMR PATCH returns 404
    other_url = reverse("api-carousel-doc", args=[creation_env["other_carousel"].pk])
    res_404 = client.patch(
        other_url,
        data=json.dumps({"title": "Hack", "doc": default_carousel_doc("Hack")}),
        content_type="application/json",
    )
    assert res_404.status_code == 404

    # Invalid doc returns 422
    own_url = reverse("api-carousel-doc", args=[carousel.pk])
    res_422 = client.patch(
        own_url,
        data=json.dumps({"title": "Bad", "doc": {"version": 1, "slides": []}}),
        content_type="application/json",
    )
    assert res_422.status_code == 422

    # Valid PATCH saves doc & caption
    updated_doc = default_carousel_doc("Updated Title", fmt="1:1")
    res_ok = client.patch(
        own_url,
        data=json.dumps(
            {
                "title": "Updated Title",
                "doc": updated_doc,
                "caption": "New caption",
                "hashtags": ["#b2b"],
            }
        ),
        content_type="application/json",
    )
    assert res_ok.status_code == 200
    carousel.refresh_from_db()
    assert carousel.title == "Updated Title"
    assert carousel.doc["format"] == "1:1"
    assert carousel.caption == "New caption"

    # Status update
    status_res = client.post(
        reverse("carousel_status", args=[carousel.pk]),
        {"status": DeliverableStatus.APPROVED},
    )
    assert status_res.status_code == 302
    carousel.refresh_from_db()
    assert carousel.status == DeliverableStatus.APPROVED
