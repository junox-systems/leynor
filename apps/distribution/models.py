"""Layer 3 (Distribution): ChannelAccounts, scheduled Publications, and MetricSnapshots."""

from auditlog.registry import auditlog
from django.core.exceptions import ValidationError
from django.db import models

from apps.ai.fields import EncryptedTextField
from apps.core.models import BaseModel


class Platform(models.TextChoices):
    INSTAGRAM = "instagram", "Instagram"
    LINKEDIN = "linkedin", "LinkedIn"


class PublicationStatus(models.TextChoices):
    SCHEDULED = "scheduled", "Scheduled"
    PUBLISHED = "published", "Published"
    FAILED = "failed", "Failed"


class ChannelAccountQuerySet(models.QuerySet):
    def for_org(self, org):
        if org is None:
            return self.none()
        return self.filter(organization=org)


class ChannelAccount(BaseModel):
    """One connected social channel account belonging to an organization (and optionally a brand)."""

    organization = models.ForeignKey(
        "orgs.Organization", on_delete=models.CASCADE, related_name="channel_accounts"
    )
    brand = models.ForeignKey(
        "brands.Brand",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="channel_accounts",
    )
    platform = models.CharField(max_length=20, choices=Platform.choices)
    label = models.CharField(max_length=120)
    handle = models.CharField(max_length=120, blank=True)
    external_account_id = models.CharField(max_length=120, blank=True)
    access_token = EncryptedTextField(blank=True)
    is_active = models.BooleanField(default=True)

    objects = ChannelAccountQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        ordering = ["platform", "label"]

    def __str__(self):
        return f"{self.get_platform_display()}: {self.label}"

    def clean(self):
        if self.brand_id and self.brand.organization_id != self.organization_id:
            raise ValidationError("Brand must belong to the same organization.")


class PublicationQuerySet(models.QuerySet):
    def for_org(self, org):
        if org is None:
            return self.none()
        return self.filter(account__organization=org)


class Publication(BaseModel):
    """One scheduled or published instance of a Deliverable on a ChannelAccount."""

    campaign = models.ForeignKey(
        "campaigns.Campaign", on_delete=models.CASCADE, related_name="publications"
    )
    account = models.ForeignKey(
        ChannelAccount, on_delete=models.CASCADE, related_name="publications"
    )
    carousel = models.ForeignKey(
        "creation.Carousel",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="publications",
    )
    status = models.CharField(
        max_length=16,
        choices=PublicationStatus.choices,
        default=PublicationStatus.SCHEDULED,
    )
    scheduled_for = models.DateTimeField(null=True, blank=True, db_index=True)
    published_at = models.DateTimeField(null=True, blank=True)
    external_id = models.CharField(max_length=200, blank=True)
    external_url = models.URLField(blank=True)
    error_message = models.TextField(blank=True)

    objects = PublicationQuerySet.as_manager()

    class Meta(BaseModel.Meta):
        ordering = ["scheduled_for", "-created_at"]

    def __str__(self):
        target = self.carousel.title if self.carousel_id else self.campaign.title
        return f"{target} → {self.account}"

    @property
    def organization(self):
        return self.account.organization

    def clean(self):
        if (
            self.campaign_id
            and self.account_id
            and self.campaign.project.organization_id != self.account.organization_id
        ):
            raise ValidationError("Campaign and channel account must share an organization.")
        if (
            self.carousel_id
            and self.campaign_id
            and self.carousel.campaign_id != self.campaign_id
        ):
            raise ValidationError("Carousel must belong to the same campaign.")


class MetricSnapshot(BaseModel):
    """Analytics hook for Distribution → Intelligence feedback (ingestion deferred)."""

    publication = models.ForeignKey(
        Publication, on_delete=models.CASCADE, related_name="metrics"
    )
    captured_at = models.DateTimeField(auto_now_add=True)
    impressions = models.PositiveIntegerField(default=0)
    reach = models.PositiveIntegerField(default=0)
    saves = models.PositiveIntegerField(default=0)
    shares = models.PositiveIntegerField(default=0)
    likes = models.PositiveIntegerField(default=0)
    comments = models.PositiveIntegerField(default=0)
    clicks = models.PositiveIntegerField(default=0)
    leads = models.PositiveIntegerField(default=0)
    conversions = models.PositiveIntegerField(default=0)
    revenue_attributed = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    raw = models.JSONField(default=dict, blank=True)

    class Meta(BaseModel.Meta):
        ordering = ["-captured_at"]

    @property
    def organization(self):
        return self.publication.organization


auditlog.register(ChannelAccount)
auditlog.register(Publication)
