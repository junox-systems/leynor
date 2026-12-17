from django import forms

from apps.intelligence.models import Hypothesis

from .models import Carousel

CHANNEL_CHOICES = [
    ("instagram", "Instagram"),
    ("linkedin", "LinkedIn"),
]


class CarouselCreateForm(forms.ModelForm):
    channels = forms.MultipleChoiceField(
        choices=CHANNEL_CHOICES,
        initial=["instagram", "linkedin"],
        widget=forms.CheckboxSelectMultiple,
        required=True,
    )

    class Meta:
        model = Carousel
        fields = ["title", "formula", "goal", "hypothesis", "prompt", "channels"]
        widgets = {"prompt": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, campaign=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.campaign = campaign
        if campaign is not None:
            self.fields["hypothesis"].queryset = Hypothesis.objects.filter(
                campaign=campaign
            )
        else:
            self.fields["hypothesis"].queryset = Hypothesis.objects.none()
        self.fields["hypothesis"].required = False

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.campaign = self.campaign
        obj.channels = list(self.cleaned_data["channels"])
        if commit:
            obj.save()
        return obj
