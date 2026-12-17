"""Uniform ChannelAdapter protocol and per-platform adapters for Layer 3."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, runtime_checkable

from django.utils import timezone


class PublishUnavailable(RuntimeError):
    """Raised when a channel account lacks credentials, media URLs, or API setup."""


@dataclass(frozen=True)
class PublishResult:
    external_id: str
    external_url: str
    published_at: datetime


@dataclass(frozen=True)
class MetricData:
    impressions: int = 0
    reach: int = 0
    saves: int = 0
    shares: int = 0
    likes: int = 0
    comments: int = 0
    clicks: int = 0
    leads: int = 0
    conversions: int = 0
    raw: dict = field(default_factory=dict)


@runtime_checkable
class ChannelAdapter(Protocol):
    platform: str

    def validate_account(self, account) -> bool: ...

    def publish(self, publication, media_urls: list[str] | tuple[str, ...] = ()) -> PublishResult: ...

    def fetch_metrics(self, publication) -> MetricData: ...


class InstagramAdapter:
    platform = "instagram"

    def __init__(self, *, transport=None):
        self.transport = transport

    def validate_account(self, account) -> bool:
        return bool(account.is_active and account.external_account_id and account.access_token)

    def publish(self, publication, media_urls: list[str] | tuple[str, ...] = ()) -> PublishResult:
        account = publication.account
        if not self.validate_account(account):
            raise PublishUnavailable("Instagram account is missing credentials or external ID.")
        if not media_urls:
            raise PublishUnavailable("Instagram carousel requires rendered slide image URLs.")
        if self.transport is None:
            raise PublishUnavailable("Instagram Graph API transport is not configured.")
        res = self.transport("instagram.publish", account=account, publication=publication, media_urls=list(media_urls))
        return PublishResult(
            external_id=str(res["id"]),
            external_url=res.get("url", ""),
            published_at=timezone.now(),
        )

    def fetch_metrics(self, publication) -> MetricData:
        if not publication.external_id or self.transport is None:
            return MetricData()
        res = self.transport("instagram.metrics", publication=publication)
        return MetricData(
            impressions=int(res.get("impressions", 0)),
            reach=int(res.get("reach", 0)),
            saves=int(res.get("saved", 0)),
            shares=int(res.get("shares", 0)),
            likes=int(res.get("likes", 0)),
            comments=int(res.get("comments", 0)),
            raw=res,
        )


class LinkedInAdapter:
    platform = "linkedin"

    def __init__(self, *, transport=None):
        self.transport = transport

    def validate_account(self, account) -> bool:
        return bool(account.is_active and account.external_account_id and account.access_token)

    def publish(self, publication, media_urls: list[str] | tuple[str, ...] = ()) -> PublishResult:
        account = publication.account
        if not self.validate_account(account):
            raise PublishUnavailable("LinkedIn account is missing credentials or organization URN.")
        if not media_urls:
            raise PublishUnavailable("LinkedIn carousel requires rendered slide assets.")
        if self.transport is None:
            raise PublishUnavailable("LinkedIn API transport is not configured.")
        res = self.transport("linkedin.publish", account=account, publication=publication, media_urls=list(media_urls))
        return PublishResult(
            external_id=str(res["id"]),
            external_url=res.get("url", ""),
            published_at=timezone.now(),
        )

    def fetch_metrics(self, publication) -> MetricData:
        if not publication.external_id or self.transport is None:
            return MetricData()
        res = self.transport("linkedin.metrics", publication=publication)
        return MetricData(
            impressions=int(res.get("impressionCount", 0)),
            shares=int(res.get("shareCount", 0)),
            likes=int(res.get("likeCount", 0)),
            comments=int(res.get("commentCount", 0)),
            clicks=int(res.get("clickCount", 0)),
            raw=res,
        )


ADAPTERS: dict[str, type[ChannelAdapter]] = {
    "instagram": InstagramAdapter,
    "linkedin": LinkedInAdapter,
}


def adapter_for(platform: str, *, transport=None) -> ChannelAdapter:
    cls = ADAPTERS.get(platform)
    if cls is None:
        raise PublishUnavailable(f"No adapter registered for platform '{platform}'.")
    return cls(transport=transport)
