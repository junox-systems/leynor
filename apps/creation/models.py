"""Layer 2 (Creation): abstract Deliverable base and format-specific models."""

from auditlog.registry import auditlog
from django.db import models

from apps.campaigns.models import Goal
from apps.core.models import BaseModel


class DeliverableStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    REVIEW = "review", "In review"
    APPROVED = "approved", "Approved"
    PUBLISHED = "published", "Published"


class CarouselFormula(models.TextChoices):
    LISTICLE = "listicle", "Listicle"
    BEFORE_AFTER = "before_after", "Before / After"
    MYTH_BUSTER = "myth_buster", "Myth-Buster"
    FRAMEWORK = "framework", "Steal-This Framework"


class DeliverableQuerySet(models.QuerySet):
    def for_org(self, org):
        if org is None:
            return self.none()
        return self.filter(campaign__project__organization=org)


class Deliverable(BaseModel):
    """Abstract base for any creative output belonging to a Campaign."""

    campaign = models.ForeignKey(
        "campaigns.Campaign", on_delete=models.CASCADE, related_name="+"
    )
    hypothesis = models.ForeignKey(
        "intelligence.Hypothesis",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    title = models.CharField(max_length=120)
    prompt = models.TextField(
        blank=True,
        help_text="Operator creative direction and context.",
    )
    goal = models.CharField(
        max_length=8,
        choices=Goal.choices,
        blank=True,
        help_text="Primary outcome: saves, shares, or follows.",
    )
    channels = models.JSONField(
        default=list,
        blank=True,
        help_text="Target platforms, e.g. ['instagram', 'linkedin'].",
    )
    status = models.CharField(
        max_length=16,
        choices=DeliverableStatus.choices,
        default=DeliverableStatus.DRAFT,
    )

    class Meta(BaseModel.Meta):
        abstract = True

    def __str__(self):
        return self.title

    @property
    def organization(self):
        return self.campaign.organization


class Carousel(Deliverable):
    """Multi-slide carousel deliverable for Instagram and LinkedIn."""

    formula = models.CharField(
        max_length=20,
        choices=CarouselFormula.choices,
        default=CarouselFormula.FRAMEWORK,
    )
    doc = models.JSONField(default=dict, blank=True)
    caption = models.TextField(blank=True)
    hashtags = models.JSONField(default=list, blank=True)

    objects = DeliverableQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        ordering = ["-created_at"]


auditlog.register(Carousel)
