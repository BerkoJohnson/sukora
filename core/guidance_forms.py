"""Forms for guidance referrals and cases."""

from django import forms
from django.utils import timezone

from core.models import GuidanceReferral

_CONTROL = {"class": "student-form-control"}
# Tailwind does not read Python files, so min-h-28 is also named in
# templates/core/guidance/refer.html.
_AREA = {"class": "student-form-control min-h-28"}


class ReferralForm(forms.ModelForm):
    class Meta:
        model = GuidanceReferral
        fields = ("topic", "details")
        labels = {
            "topic": "What is it about?",
            "details": "What have you noticed?",
        }
        help_texts = {
            "details": "Only you and the Counsellor can read this.",
        }
        widgets = {
            "topic": forms.Select(attrs=_CONTROL),
            "details": forms.Textarea(attrs=_AREA),
        }


class NoteForm(forms.Form):
    text = forms.CharField(
        label="Private note",
        help_text="Saved notes cannot be changed. To correct one, add another.",
        widget=forms.Textarea(attrs=_AREA),
    )
    follow_up_on = forms.DateField(
        label="Next follow-up",
        required=False,
        help_text="Leave empty if none is planned.",
        widget=forms.DateInput(
            format="%Y-%m-%d", attrs={"type": "date", **_CONTROL}
        ),
    )

    def clean_follow_up_on(self):
        day = self.cleaned_data["follow_up_on"]
        if day and day < timezone.localdate():
            raise forms.ValidationError("Choose today or a later date.")
        return day


class CloseCaseForm(forms.Form):
    note = forms.CharField(
        label="Private closing note",
        required=False,
        widget=forms.Textarea(attrs=_AREA),
    )
    outcome = forms.CharField(
        label="Outcome to share",
        required=False,
        max_length=500,
        help_text="Optional. Everyone who referred this student can read it.",
        widget=forms.Textarea(attrs=_AREA),
    )
