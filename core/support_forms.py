from django import forms

from tenancy.models import SupportTicket


TEXT_CONTROL_CLASS = (
    "mt-2 min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3 "
    "text-sm text-slate-900 shadow-sm outline-none transition "
    "focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 "
    "dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100"
)


class TenantSupportTicketForm(forms.Form):
    subject = forms.CharField(max_length=200)
    category = forms.ChoiceField(choices=SupportTicket.Category.choices)
    priority = forms.ChoiceField(
        choices=SupportTicket.Priority.choices,
        initial=SupportTicket.Priority.NORMAL,
    )
    requester_name = forms.CharField(max_length=150)
    requester_email = forms.EmailField(required=False)
    requester_phone = forms.CharField(max_length=30, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = TEXT_CONTROL_CLASS


class TenantSupportMessageForm(forms.Form):
    body = forms.CharField(
        label="Reply",
        widget=forms.Textarea(attrs={"rows": 5}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["body"].widget.attrs["class"] = TEXT_CONTROL_CLASS
