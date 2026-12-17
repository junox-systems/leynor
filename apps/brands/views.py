"""Brand pages. Every view is scoped to the session's organization."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from apps.brands.forms import AudienceForm, BrandFontForm, BrandForm
from apps.brands.models import Brand, BrandFont
from apps.orgs.rbac import current_session


def _organization(request):
    session = current_session(request)
    return session.organization if session else None


def _brand(request, pk):
    org = _organization(request)
    if org is None:
        raise Http404("No organization.")
    return get_object_or_404(Brand, pk=pk, organization=org)


@login_required
def brand_list(request):
    org = _organization(request)
    brands = (
        org.brands.prefetch_related("projects", "audiences")
        if org
        else Brand.objects.none()
    )
    return render(request, "brands/list.html", {"brands": brands})


@login_required
@require_http_methods(["GET", "POST"])
def brand_new(request):
    org = _organization(request)
    if org is None:
        messages.info(request, "A brand belongs to an organization. Create one first.")
        return redirect("orgs")
    form = BrandForm(request.POST or None, organization=org)
    if request.method == "POST" and form.is_valid():
        brand = form.save()
        messages.success(request, f"{brand.name} added.")
        return redirect("brands")
    return render(request, "brands/new.html", {"form": form})


@login_required
@require_http_methods(["GET", "POST"])
def brand_detail(request, pk):
    """One brand and the audiences it speaks to. The add form posts here."""
    brand = _brand(request, pk)
    is_font_post = request.method == "POST" and request.POST.get("action") == "font"
    form = AudienceForm(
        request.POST if (request.method == "POST" and not is_font_post) else None,
        brand=brand,
    )
    font_form = BrandFontForm(
        request.POST if is_font_post else None,
        request.FILES if is_font_post else None,
        organization=brand.organization,
        brand=brand,
    )
    if request.method == "POST":
        if is_font_post and font_form.is_valid():
            font = font_form.save()
            messages.success(request, f"Font {font.name} uploaded.")
            return redirect("brand_detail", pk=brand.pk)
        if not is_font_post and form.is_valid():
            audience = form.save()
            messages.success(request, f"{audience.name} added to {brand.name}.")
            return redirect("brand_detail", pk=brand.pk)
    return render(
        request,
        "brands/detail.html",
        {
            "brand": brand,
            "audiences": brand.audiences.all(),
            "fonts": brand.fonts.all(),
            "form": form,
            "font_form": font_form,
        },
    )


@login_required
@require_http_methods(["POST"])
def brand_font_delete(request, pk, font_pk):
    brand = _brand(request, pk)
    font = get_object_or_404(BrandFont, pk=font_pk, brand=brand)
    font.file.delete(save=False)
    font.delete()
    messages.success(request, f"Font {font.name} removed.")
    return redirect("brand_detail", pk=brand.pk)
