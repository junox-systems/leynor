"""Intelligence views. Every query is scoped to the session's organization."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from apps.campaigns.models import Campaign
from apps.orgs.rbac import current_session

from .forms import EvidenceForm, HypothesisForm, StrategyBriefForm
from .models import Evidence, Hypothesis, HypothesisStatus, StrategyBrief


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


@login_required
@require_http_methods(["GET", "POST"])
def intelligence_index(request):
    org = _organization(request)
    if org is None:
        return render(
            request,
            "intelligence/index.html",
            {"evidence_list": Evidence.objects.none(), "form": None},
        )
    form = EvidenceForm(request.POST or None, organization=org)
    if request.method == "POST" and form.is_valid():
        ev = form.save()
        messages.success(request, f"Recorded evidence: {ev.title}")
        return redirect("intelligence")
    evidence_list = Evidence.objects.for_org(org).select_related("brand", "campaign")
    return render(
        request,
        "intelligence/index.html",
        {"evidence_list": evidence_list, "form": form},
    )


@login_required
@require_http_methods(["GET", "POST"])
def campaign_strategy(request, campaign_pk):
    campaign = _campaign(request, campaign_pk)
    brief, _ = StrategyBrief.objects.get_or_create(campaign=campaign)
    brief_form = StrategyBriefForm(
        request.POST if request.POST.get("action") == "brief" else None,
        instance=brief,
    )
    hyp_form = HypothesisForm(
        request.POST if request.POST.get("action") == "hypothesis" else None,
        campaign=campaign,
    )
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "brief" and brief_form.is_valid():
            brief_form.save()
            messages.success(request, "Strategy brief saved.")
            return redirect("campaign_strategy", campaign_pk=campaign.pk)
        if action == "hypothesis" and hyp_form.is_valid():
            hyp_form.save()
            messages.success(request, "Hypothesis added.")
            return redirect("campaign_strategy", campaign_pk=campaign.pk)
    hypotheses = campaign.hypotheses.select_related("audience").prefetch_related("evidence")
    return render(
        request,
        "intelligence/strategy.html",
        {
            "campaign": campaign,
            "brief": brief,
            "brief_form": brief_form,
            "hyp_form": hyp_form,
            "hypotheses": hypotheses,
        },
    )


@login_required
@require_http_methods(["POST"])
def hypothesis_status(request, pk):
    org = _organization(request)
    if org is None:
        raise Http404("No organization.")
    hyp = get_object_or_404(Hypothesis.objects.for_org(org), pk=pk)
    new_status = request.POST.get("status", "")
    if new_status in HypothesisStatus.values:
        hyp.status = new_status
        hyp.outcome_note = request.POST.get("outcome_note", hyp.outcome_note).strip()
        hyp.save(update_fields=["status", "outcome_note", "updated_at"])
        messages.success(request, f"Hypothesis marked {hyp.get_status_display()}.")
    return redirect("campaign_strategy", campaign_pk=hyp.campaign_id)
