from django import forms
from django.core.exceptions import ValidationError

from apps.brands.models import Brand
from apps.campaigns.models import Campaign

from .ingest import ingest_source
from .models import ContextLibrary, ContextSource


class ContextLibraryForm(forms.ModelForm):
    class Meta:
        model = ContextLibrary
        fields = ["name", "role", "brand", "campaign", "description"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, organization=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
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
        self.fields["campaign"].required = False

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.organization = self.organization
        if commit:
            obj.full_clean()
            obj.save()
        return obj


class ContextSourceForm(forms.ModelForm):
    source_url = forms.URLField(required=False, assume_scheme="https")

    class Meta:
        model = ContextSource
        fields = ["title", "body", "file", "source_url"]
        widgets = {"body": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, library=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.library = library

    def clean(self):
        cleaned = super().clean()
        if not (cleaned.get("body") or "").strip() and not cleaned.get("file"):
            raise ValidationError("Provide pasted text/markdown or upload a file.")
        return cleaned

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.library = self.library
        if commit:
            obj.save()
            ingest_source(obj)
        return obj
