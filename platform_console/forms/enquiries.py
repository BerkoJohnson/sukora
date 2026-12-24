from django import forms

from platform_console.forms.support import TEXT_CONTROL_CLASS
from tenancy.services.enquiries import NOTE_MAX_LENGTH
from website.models import DemoRequestStatus


class EnquiryStatusForm(forms.Form):
    status = forms.ChoiceField(
        choices=DemoRequestStatus.choices,
        widget=forms.Select(attrs={"class": TEXT_CONTROL_CLASS}),
    )


class EnquiryNoteForm(forms.Form):
    note = forms.CharField(
        label="Add a note",
        max_length=NOTE_MAX_LENGTH,
        widget=forms.Textarea(
            attrs={"rows": 3, "class": f"{TEXT_CONTROL_CLASS} py-2"}
        ),
        error_messages={"required": "Write a note first."},
    )
