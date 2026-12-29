from django import forms

from apps.brands.models import Brand
from apps.campaigns.models import Campaign

from .models import ContextLibrary, normalize_tags


class ContextLibraryForm(forms.ModelForm):
    tags = forms.CharField(
        required=False,
        help_text="Optional comma-separated tags (e.g. voice, hooks, product).",
        widget=forms.TextInput(attrs={"placeholder": "voice, hooks, product"}),
    )

    class Meta:
        model = ContextLibrary
        fields = ["name", "brand", "campaign", "description"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, organization=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        if self.instance and self.instance.pk and self.instance.tags:
            self.fields["tags"].initial = ", ".join(self.instance.tags)
        if organization is not None:
            self.instance.organization = organization
            self.fields["brand"].queryset = Brand.objects.filter(organization=organization)
            self.fields["campaign"].queryset = Campaign.objects.filter(
                project__organization=organization
            )
        else:
            self.fields["brand"].queryset = Brand.objects.none()
            self.fields["campaign"].queryset = Campaign.objects.none()
        self.fields["brand"].required = False
        self.fields["brand"].empty_label = "Optional — all brands (org-wide)"
        self.fields["brand"].help_text = "Leave blank to apply across every brand."
        self.fields["campaign"].required = False
        self.fields["campaign"].empty_label = "Optional — all campaigns"
        self.fields["campaign"].help_text = "Leave blank to apply across every campaign."

    def clean_tags(self):
        return normalize_tags(self.cleaned_data.get("tags", ""))

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.organization = self.organization
        obj.tags = self.cleaned_data.get("tags", [])
        if commit:
            obj.full_clean()
            obj.save()
        return obj
