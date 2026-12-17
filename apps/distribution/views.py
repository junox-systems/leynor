"""Distribution views: ChannelAccounts, scheduling, and filterable Calendar tab."""

from collections import defaultdict

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from apps.brands.models import Brand
from apps.campaigns.models import Campaign
from apps.orgs.rbac import current_session

from .forms import ChannelAccountForm, PublicationScheduleForm
from .models import ChannelAccount, Platform, Publication, PublicationStatus


def _organization(request):
    session = current_session(request)
    return session.organization if session else None


@login_required
@require_http_methods(["GET", "POST"])
def distribution_index(request):
    org = _organization(request)
    if org is None:
        return render(
            request,
            "distribution/index.html",
            {"accounts": ChannelAccount.objects.none(), "publications": Publication.objects.none()},
        )
    is_schedule = request.method == "POST" and request.POST.get("action") == "schedule"
    account_form = ChannelAccountForm(
        request.POST if (request.method == "POST" and not is_schedule) else None,
        organization=org,
    )
    schedule_form = PublicationScheduleForm(
        request.POST if is_schedule else None,
        organization=org,
    )
    if request.method == "POST":
        if is_schedule and schedule_form.is_valid():
            pub = schedule_form.save()
            messages.success(request, f"Scheduled for {pub.account}.")
            return redirect("distribution")
        if not is_schedule and account_form.is_valid():
            acc = account_form.save()
            messages.success(request, f"Connected {acc}.")
            return redirect("distribution")

    accounts = ChannelAccount.objects.for_org(org).select_related("brand")
    publications = Publication.objects.for_org(org).select_related(
        "account", "campaign", "carousel"
    )[:25]
    return render(
        request,
        "distribution/index.html",
        {
            "accounts": accounts,
            "publications": publications,
            "account_form": account_form,
            "schedule_form": schedule_form,
        },
    )


@login_required
def distribution_calendar(request):
    org = _organization(request)
    platform = request.GET.get("platform", "").strip()
    brand_id = request.GET.get("brand", "").strip()
    campaign_id = request.GET.get("campaign", "").strip()
    status = request.GET.get("status", "").strip()
    month = request.GET.get("month", "").strip()  # YYYY-MM

    qs = Publication.objects.for_org(org).select_related(
        "account", "account__brand", "campaign", "carousel"
    )
    if platform in Platform.values:
        qs = qs.filter(account__platform=platform)
    if brand_id:
        qs = qs.filter(account__brand_id=brand_id)
    if campaign_id:
        qs = qs.filter(campaign_id=campaign_id)
    if status in PublicationStatus.values:
        qs = qs.filter(status=status)
    if month and len(month) == 7 and month[4] == "-":
        try:
            year_s, month_s = month.split("-")
            qs = qs.filter(
                scheduled_for__year=int(year_s),
                scheduled_for__month=int(month_s),
            )
        except ValueError:
            pass

    grouped = defaultdict(list)
    for pub in qs.order_by("scheduled_for", "created_at"):
        day_key = pub.scheduled_for.date().isoformat() if pub.scheduled_for else "Unscheduled"
        grouped[day_key].append(pub)

    ctx = {
        "grouped_days": dict(grouped),
        "platforms": Platform.choices,
        "statuses": PublicationStatus.choices,
        "brands": Brand.objects.filter(organization=org) if org else Brand.objects.none(),
        "campaigns": (
            Campaign.objects.filter(project__organization=org)
            if org
            else Campaign.objects.none()
        ),
        "filters": {
            "platform": platform,
            "brand": brand_id,
            "campaign": campaign_id,
            "status": status,
            "month": month,
        },
    }
    if (
        request.headers.get("HX-Request") == "true"
        and not request.headers.get("HX-Boosted")
    ):
        return render(request, "distribution/_calendar_grid.html", ctx)
    return render(request, "distribution/calendar.html", ctx)
