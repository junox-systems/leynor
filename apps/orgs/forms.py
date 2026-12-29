from django import forms

from .models import Organization, Role


class OrganizationForm(forms.ModelForm):
    class Meta:
        model = Organization
        fields = ["name"]


class InviteForm(forms.Form):
    email = forms.EmailField()

    def clean_email(self):
        return self.cleaned_data["email"].lower().strip()


class ApiKeyForm(forms.Form):
    name = forms.CharField(max_length=100)
    role = forms.ModelChoiceField(queryset=Role.objects.none(), empty_label=None)

    def __init__(self, *args, roles=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].queryset = (
            Role.objects.filter(pk__in=[r.pk for r in roles]).order_by("name")
            if roles is not None
            else Role.objects.none()
        )

    def clean_name(self):
        return self.cleaned_data["name"].strip()
