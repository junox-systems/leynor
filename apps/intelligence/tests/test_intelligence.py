import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.brands.models import Brand
from apps.campaigns.models import Campaign
from apps.intelligence.models import (
    AwarenessStage,
    Evidence,
    EvidenceKind,
    Hypothesis,
    HypothesisStatus,
    StrategyBrief,
)
from apps.orgs.models import Membership, Organization, Role
from apps.orgs.rbac import assign_user
from apps.projects.models import Project
from apps.users.models import User


@pytest.fixture
def org_setup(db):
    user = User.objects.create_user(username="alice", email="a@example.com", password="pw")
    other_user = User.objects.create_user(username="bob", email="b@example.com", password="pw")
    org = Organization.objects.create(name="Org A")
    other_org = Organization.objects.create(name="Org B")
    role, _ = Role.objects.get_or_create(name="owner")
    m = Membership.objects.create(organization=org, user=user)
    assign_user(m, role)
    other_m = Membership.objects.create(organization=other_org, user=other_user)
    assign_user(other_m, role)
    brand = Brand.objects.create(organization=org, name="Acme")
    other_brand = Brand.objects.create(organization=other_org, name="Other")
    project = Project.objects.create(organization=org, brand=brand, title="P1")
    other_project = Project.objects.create(
        organization=other_org, brand=other_brand, title="P2"
    )
    campaign = Campaign.objects.create(project=project, title="Launch")
    other_campaign = Campaign.objects.create(project=other_project, title="Secret")
    return {
        "user": user,
        "other_user": other_user,
        "org": org,
        "other_org": other_org,
        "membership": m,
        "other_membership": other_m,
        "brand": brand,
        "other_brand": other_brand,
        "campaign": campaign,
        "other_campaign": other_campaign,
    }


@pytest.mark.django_db
def test_evidence_cross_org_rejected(org_setup):
    ev = Evidence(
        organization=org_setup["org"],
        brand=org_setup["other_brand"],
        kind=EvidenceKind.OBSERVATION,
        title="Cross org",
        summary="Should fail",
    )
    with pytest.raises(ValidationError):
        ev.full_clean()


@pytest.mark.django_db
def test_for_org_isolation(org_setup):
    ev_a = Evidence.objects.create(
        organization=org_setup["org"],
        brand=org_setup["brand"],
        title="Signal A",
        summary="Details A",
    )
    Evidence.objects.create(
        organization=org_setup["other_org"],
        brand=org_setup["other_brand"],
        title="Signal B",
        summary="Details B",
    )
    assert list(Evidence.objects.for_org(org_setup["org"])) == [ev_a]
    assert list(Evidence.objects.for_org(None)) == []


@pytest.mark.django_db
def test_strategy_brief_sophistication_bounds(org_setup):
    brief = StrategyBrief(
        campaign=org_setup["campaign"],
        awareness_stage=AwarenessStage.SOLUTION_AWARE,
        sophistication_stage=6,
    )
    with pytest.raises(ValidationError):
        brief.full_clean()


@pytest.mark.django_db
def test_intelligence_views_and_tenancy(client, org_setup):
    client.force_login(org_setup["user"])

    res = client.post(
        reverse("intelligence"),
        {
            "kind": EvidenceKind.AUDIENCE_SIGNAL,
            "title": "Comments ask for pricing",
            "summary": "14 replies on last carousel",
            "brand": str(org_setup["brand"].pk),
        },
    )
    assert res.status_code == 302, res.context["form"].errors
    assert Evidence.objects.for_org(org_setup["org"]).count() == 1

    # Cross-org campaign strategy returns 404
    res_404 = client.get(
        reverse("campaign_strategy", args=[org_setup["other_campaign"].pk])
    )
    assert res_404.status_code == 404

    # Own campaign strategy saves brief & hypothesis
    url = reverse("campaign_strategy", args=[org_setup["campaign"].pk])
    res_brief = client.post(
        url,
        {
            "action": "brief",
            "awareness_stage": AwarenessStage.PROBLEM_AWARE,
            "sophistication_stage": 3,
            "diagnosis": "Buyers distrust generic claims",
            "positioning": "Show concrete math",
            "pillars_text": "Proof\nTransparency",
        },
    )
    assert res_brief.status_code == 302
    brief = StrategyBrief.objects.get(campaign=org_setup["campaign"])
    assert brief.pillars == ["Proof", "Transparency"]

    res_hyp = client.post(
        url,
        {
            "action": "hypothesis",
            "statement": "If we share teardown carousels, saves will double.",
            "status": HypothesisStatus.TESTING,
        },
    )
    assert res_hyp.status_code == 302
    hyp = Hypothesis.objects.get(campaign=org_setup["campaign"])
    assert hyp.status == HypothesisStatus.TESTING
