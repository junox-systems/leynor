from django import forms

from apps.brands.models import Audience, Brand
from apps.campaigns.models import Campaign

from .models import Evidence, Hypothesis, StrategyBrief


class EvidenceForm(forms.ModelForm):
    source_url = forms.URLField(required=False, assume_scheme="https")

    class Meta:
        model = Evidence
        fields = ["kind", "title", "summary", "brand", "campaign", "source_url"]

    def __init__(self, *args, organization=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        if organization is not None and not self.instance.organization_id:
            self.instance.organization = organization
        if organization is not None:
            self.fields["brand"].queryset = Brand.objects.filter(
                organization=organization
            )
            self.fields["campaign"].queryset = Campaign.objects.filter(
                project__organization=organization
            )
        else:
            self.fields["brand"].queryset = Brand.objects.none()
            self.fields["campaign"].queryset = Campaign.objects.none()
        self.fields["brand"].required = False
        self.fields["campaign"].required = False

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.organization = self.organization
        if commit:
            obj.full_clean()
            obj.save()
        return obj


class StrategyBriefForm(forms.ModelForm):
    pillars_text = forms.CharField(
        label="Messaging pillars",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="One pillar per line (2–4 recommended).",
    )

    class Meta:
        model = StrategyBrief
        fields = ["awareness_stage", "sophistication_stage", "diagnosis", "positioning"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pillars:
            self.fields["pillars_text"].initial = "\n".join(self.instance.pillars)

    def save(self, commit=True):
        obj = super().save(commit=False)
        raw = self.cleaned_data.get("pillars_text", "")
        obj.pillars = [line.strip() for line in raw.splitlines() if line.strip()][:6]
        if commit:
            obj.save()
        return obj


class HypothesisForm(forms.ModelForm):
    class Meta:
        model = Hypothesis
        fields = ["statement", "audience", "evidence", "status"]
        widgets = {"statement": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, campaign=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.campaign = campaign
        if campaign is not None:
            org = campaign.organization
            self.fields["evidence"].queryset = Evidence.objects.for_org(org)
            brand = getattr(campaign.project, "brand", None)
            self.fields["audience"].queryset = (
                Audience.objects.filter(brand=brand)
                if brand
                else Audience.objects.none()
            )
        else:
            self.fields["evidence"].queryset = Evidence.objects.none()
            self.fields["audience"].queryset = Audience.objects.none()
        self.fields["audience"].required = False
        self.fields["evidence"].required = False

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.campaign = self.campaign
        if commit:
            obj.save()
            self.save_m2m()
        return obj
