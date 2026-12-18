from pathlib import Path

from django import forms
from django.core.exceptions import ValidationError
from django_q.tasks import async_task

from apps.brands.models import Brand
from apps.campaigns.models import Campaign

from .ingest import _extract_heading
from .models import ContextLibrary, ContextSource, SourceStatus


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
        self.fields["brand"].empty_label = "Optional — all brands (org-wide)"
        self.fields["brand"].help_text = "Leave blank to apply across every brand."
        self.fields["campaign"].required = False
        self.fields["campaign"].empty_label = "Optional — all campaigns"
        self.fields["campaign"].help_text = "Leave blank to apply across every campaign."

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.organization = self.organization
        if commit:
            obj.full_clean()
            obj.save()
        return obj


class ContextSourceForm(forms.ModelForm):
    title = forms.CharField(
        max_length=160,
        required=False,
        help_text="Optional. Leave blank to infer from the uploaded filename or first heading.",
    )

    class Meta:
        model = ContextSource
        fields = ["title", "body", "file"]
        widgets = {"body": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, library=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.library = library

    def clean(self):
        cleaned = super().clean()
        if not (cleaned.get("body") or "").strip() and not cleaned.get("file"):
            raise ValidationError("Provide pasted text/markdown or upload a file.")
        return cleaned

    def _infer_title(self, obj) -> str:
        if obj.file:
            stem = Path(obj.file.name).stem.replace("-", " ").replace("_", " ").strip()
            if stem:
                return stem[:160]
        heading = _extract_heading(obj.body or "")
        if heading:
            return heading[:160]
        return "Untitled source"

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.library = self.library
        obj.status = SourceStatus.PENDING
        obj.title = (self.cleaned_data.get("title") or "").strip() or self._infer_title(obj)
        if commit:
            obj.save()
            async_task("apps.context_library.tasks.ingest_source_task", str(obj.pk))
        return obj
