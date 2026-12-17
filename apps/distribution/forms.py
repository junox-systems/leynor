from django import forms

from apps.brands.models import Brand
from apps.campaigns.models import Campaign
from apps.creation.models import Carousel

from .models import ChannelAccount, Publication


class ChannelAccountForm(forms.ModelForm):
    access_token = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Stored encrypted using APP_SECRETS_KEY.",
    )

    class Meta:
        model = ChannelAccount
        fields = ["platform", "label", "handle", "brand", "external_account_id", "access_token"]

    def __init__(self, *args, organization=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        if organization is not None:
            self.instance.organization = organization
            self.fields["brand"].queryset = Brand.objects.filter(organization=organization)
        else:
            self.fields["brand"].queryset = Brand.objects.none()
        self.fields["brand"].required = False

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.organization = self.organization
        if commit:
            obj.full_clean()
            obj.save()
        return obj


class PublicationScheduleForm(forms.ModelForm):
    scheduled_for = forms.DateTimeField(
        required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
    )

    class Meta:
        model = Publication
        fields = ["campaign", "carousel", "account", "scheduled_for"]

    def __init__(self, *args, organization=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        if organization is not None:
            self.fields["campaign"].queryset = Campaign.objects.filter(
                project__organization=organization
            )
            self.fields["carousel"].queryset = Carousel.objects.for_org(organization)
            self.fields["account"].queryset = ChannelAccount.objects.for_org(organization).filter(
                is_active=True
            )
        else:
            self.fields["campaign"].queryset = Campaign.objects.none()
            self.fields["carousel"].queryset = Carousel.objects.none()
            self.fields["account"].queryset = ChannelAccount.objects.none()
        self.fields["carousel"].required = False

    def save(self, commit=True):
        obj = super().save(commit=False)
        if commit:
            obj.full_clean()
            obj.save()
        return obj
