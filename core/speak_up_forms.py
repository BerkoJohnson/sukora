"""Forms for the speak-up box (D48)."""

from django import forms

from core.models import Campus, SpeakUpReport

DETAILS_LIMIT = 3000


class SpeakUpForm(forms.Form):
    """What a student fills in. It asks for nothing that says who they are."""

    category = forms.ChoiceField(
        label="What is it about?", choices=SpeakUpReport.Category.choices
    )
    details = forms.CharField(
        label="Tell us what happened",
        help_text=(
            "Say where and when if you can. Write your name only if you want "
            "someone to come to you."
        ),
        max_length=DETAILS_LIMIT,
        widget=forms.Textarea(attrs={"rows": 7}),
    )
    campus = forms.ModelChoiceField(
        label="Which campus?",
        queryset=Campus.objects.none(),
        required=False,
        empty_label="I would rather not say",
    )
    about_headmaster = forms.BooleanField(
        label="This is about the Headmaster",
        help_text="Then only the Counsellor will read it.",
        required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        campuses = Campus.objects.filter(is_active=True)
        if campuses.count() > 1:
            self.fields["campus"].queryset = campuses
        else:
            del self.fields["campus"]


class SpeakUpNoteForm(forms.Form):
    text = forms.CharField(
        label="What was done",
        max_length=DETAILS_LIMIT,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "class": (
                    "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 "
                    "text-sm text-slate-800"
                ),
            }
        ),
    )
    status = forms.ChoiceField(
        label="Where it stands",
        choices=SpeakUpReport.Status.choices,
        initial=SpeakUpReport.Status.IN_HAND,
    )
