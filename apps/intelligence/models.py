"""Layer 1 (Intelligence): evidence, market diagnosis/positioning, and testable hypotheses."""

from auditlog.registry import auditlog
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.core.models import BaseModel


class EvidenceKind(models.TextChoices):
    OBSERVATION = "observation", "Observation"
    COMPETITOR = "competitor", "Competitor"
    AUDIENCE_SIGNAL = "audience_signal", "Audience signal"
    PERFORMANCE = "performance", "Performance"


class AwarenessStage(models.TextChoices):
    UNAWARE = "unaware", "Unaware"
    PROBLEM_AWARE = "problem_aware", "Problem aware"
    SOLUTION_AWARE = "solution_aware", "Solution aware"
    PRODUCT_AWARE = "product_aware", "Product aware"
    MOST_AWARE = "most_aware", "Most aware"


class HypothesisStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    TESTING = "testing", "Testing"
    VALIDATED = "validated", "Validated"
    INVALIDATED = "invalidated", "Invalidated"


class EvidenceQuerySet(models.QuerySet):
    def for_org(self, org):
        if org is None:
            return self.none()
        return self.filter(organization=org)


class Evidence(BaseModel):
    """One observed fact, competitor note, audience signal, or performance learning."""

    organization = models.ForeignKey(
        "orgs.Organization", on_delete=models.CASCADE, related_name="evidence"
    )
    brand = models.ForeignKey(
        "brands.Brand",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="evidence",
    )
    campaign = models.ForeignKey(
        "campaigns.Campaign",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="evidence",
    )
    kind = models.CharField(
        max_length=24, choices=EvidenceKind.choices, default=EvidenceKind.OBSERVATION
    )
    title = models.CharField(max_length=160)
    summary = models.TextField()
    source_url = models.URLField(blank=True)

    objects = EvidenceQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    def clean(self):
        if self.brand_id and self.brand.organization_id != self.organization_id:
            raise ValidationError("Brand must belong to the same organization.")
        if (
            self.campaign_id
            and self.campaign.project.organization_id != self.organization_id
        ):
            raise ValidationError("Campaign must belong to the same organization.")


class StrategyBriefQuerySet(models.QuerySet):
    def for_org(self, org):
        if org is None:
            return self.none()
        return self.filter(campaign__project__organization=org)


class StrategyBrief(BaseModel):
    """Strategic diagnosis, positioning choice, and market awareness for a campaign."""

    campaign = models.OneToOneField(
        "campaigns.Campaign",
        on_delete=models.CASCADE,
        related_name="strategy_brief",
    )
    awareness_stage = models.CharField(
        max_length=20,
        choices=AwarenessStage.choices,
        default=AwarenessStage.PROBLEM_AWARE,
    )
    sophistication_stage = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(5)],
        help_text="Market sophistication from 1 (direct claim) to 5 (identity/story).",
    )
    diagnosis = models.TextField(
        blank=True,
        help_text="Core market tension and competitor gap.",
    )
    positioning = models.TextField(
        blank=True,
        help_text="Distinct angle this campaign chooses instead of generic claims.",
    )
    pillars = models.JSONField(
        default=list,
        blank=True,
        help_text="2-4 messaging pillars.",
    )

    objects = StrategyBriefQuerySet.as_manager()

    def __str__(self):
        return f"Strategy: {self.campaign.title}"

    @property
    def organization(self):
        return self.campaign.organization


class HypothesisQuerySet(models.QuerySet):
    def for_org(self, org):
        if org is None:
            return self.none()
        return self.filter(campaign__project__organization=org)


class Hypothesis(BaseModel):
    """A testable strategic bet grounded in Evidence and judged by Distribution."""

    campaign = models.ForeignKey(
        "campaigns.Campaign", on_delete=models.CASCADE, related_name="hypotheses"
    )
    audience = models.ForeignKey(
        "brands.Audience",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hypotheses",
    )
    statement = models.TextField(
        help_text="If we [action] for [audience], then [outcome] because [evidence]."
    )
    evidence = models.ManyToManyField(
        Evidence, blank=True, related_name="hypotheses"
    )
    status = models.CharField(
        max_length=16,
        choices=HypothesisStatus.choices,
        default=HypothesisStatus.DRAFT,
    )
    outcome_note = models.TextField(blank=True)

    objects = HypothesisQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        ordering = ["-created_at"]
        verbose_name_plural = "hypotheses"

    def __str__(self):
        return self.statement[:80]

    @property
    def organization(self):
        return self.campaign.organization


auditlog.register(Evidence)
auditlog.register(StrategyBrief)
auditlog.register(Hypothesis)
