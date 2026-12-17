"""Creation views: Deliverable creation, Carousel Studio, and AI strategy drafting."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from apps.campaigns.models import Campaign
from apps.orgs.rbac import current_session

from .forms import CarouselCreateForm
from .models import Carousel, DeliverableStatus
from .panels import carousel_studio_payload
from .schemas import default_carousel_doc
from .services import draft_carousel


def _organization(request):
    session = current_session(request)
    return session.organization if session else None


def _campaign(request, pk):
    org = _organization(request)
    if org is None:
        raise Http404("No organization.")
    return get_object_or_404(
        Campaign.objects.select_related("project", "project__brand", "audience"),
        pk=pk,
        project__organization=org,
    )


def _carousel(request, pk):
    org = _organization(request)
    if org is None:
        raise Http404("No organization.")
    return get_object_or_404(
        Carousel.objects.for_org(org).select_related(
            "campaign", "campaign__project", "campaign__project__brand", "hypothesis"
        ),
        pk=pk,
    )


@login_required
def deliverable_list(request):
    org = _organization(request)
    carousels = (
        Carousel.objects.for_org(org).select_related("campaign", "campaign__project")
        if org
        else Carousel.objects.none()
    )
    return render(request, "creation/list.html", {"carousels": carousels})


@login_required
@require_http_methods(["GET", "POST"])
def carousel_new(request, campaign_pk):
    campaign = _campaign(request, campaign_pk)
    form = CarouselCreateForm(request.POST or None, campaign=campaign)
    if request.method == "POST" and form.is_valid():
        carousel = form.save(commit=False)
        fmt = "4:5" if "instagram" in carousel.channels else "1:1"
        carousel.doc = default_carousel_doc(carousel.title, fmt=fmt)
        carousel.save()
        messages.success(request, f"Carousel '{carousel.title}' created.")
        return redirect("carousel_studio", pk=carousel.pk)
    return render(
        request,
        "creation/carousel_new.html",
        {"campaign": campaign, "form": form},
    )


@login_required
def carousel_studio(request, pk):
    carousel = _carousel(request, pk)
    payload = carousel_studio_payload(carousel)
    return render(
        request,
        "creation/carousel_studio.html",
        {
            "carousel": carousel,
            "studio_payload": payload,
            "statuses": DeliverableStatus.choices,
        },
    )


@login_required
@require_http_methods(["POST"])
def carousel_draft(request, pk):
    carousel = _carousel(request, pk)
    try:
        draft_carousel(carousel)
        messages.success(request, "Carousel strategy and slides drafted.")
    except Exception as exc:
        messages.error(request, f"AI draft failed: {exc}")
    return redirect("carousel_studio", pk=carousel.pk)


@login_required
@require_http_methods(["POST"])
def carousel_status(request, pk):
    carousel = _carousel(request, pk)
    status = request.POST.get("status", "")
    if status in DeliverableStatus.values:
        carousel.status = status
        carousel.save(update_fields=["status", "updated_at"])
        messages.success(request, f"Status set to {carousel.get_status_display()}.")
    return redirect("carousel_studio", pk=carousel.pk)
