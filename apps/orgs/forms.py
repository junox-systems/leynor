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
    EXPIRY_CHOICES = [
        ("30", "30 days"),
        ("90", "90 days"),
        ("365", "1 year"),
        ("", "Never"),
    ]
    name = forms.CharField(max_length=100)
    role = forms.ModelChoiceField(queryset=Role.objects.none(), empty_label=None)
    expires_in = forms.ChoiceField(choices=EXPIRY_CHOICES, required=False, initial="90")

    def __init__(self, *args, roles=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].queryset = (
            Role.objects.filter(pk__in=[r.pk for r in roles]).order_by("name")
            if roles is not None
            else Role.objects.none()
        )

    def clean_name(self):
        return self.cleaned_data["name"].strip()

    def clean_expires_in(self):
        val = self.cleaned_data.get("expires_in", "")
        return int(val) if val else None
