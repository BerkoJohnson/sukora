from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q

from platform_console.decorators import PLATFORM_ROLES
from tenancy.models import HelpArticle, SupportTicket


TEXT_CONTROL_CLASS = (
    "mt-2 min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3 "
    "text-sm text-slate-900 shadow-sm outline-none transition "
    "focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 "
    "dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100"
)


class SupportTicketForm(forms.Form):
    tenant = forms.ModelChoiceField(queryset=None)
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
        from tenancy.models import Tenant

        super().__init__(*args, **kwargs)
        self.fields["tenant"].queryset = Tenant.objects.all().order_by("name")
        for field in self.fields.values():
            field.widget.attrs["class"] = TEXT_CONTROL_CLASS


class SupportTicketUpdateForm(forms.Form):
    status = forms.ChoiceField(choices=SupportTicket.Status.choices)
    priority = forms.ChoiceField(choices=SupportTicket.Priority.choices)
    assigned_to = forms.ModelChoiceField(
        queryset=get_user_model().objects.filter(
            Q(is_superuser=True) | Q(groups__name__in=PLATFORM_ROLES),
            is_active=True,
        )
        .distinct()
        .order_by("username"),
        required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = TEXT_CONTROL_CLASS


class SupportTicketMessageForm(forms.Form):
    body = forms.CharField(widget=forms.Textarea(attrs={"rows": 5}))
    is_internal = forms.BooleanField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["body"].widget.attrs["class"] = TEXT_CONTROL_CLASS
        self.fields["is_internal"].widget.attrs["class"] = (
            "h-4 w-4 rounded border-slate-300 text-violet-600"
        )


class SupportAccessTokenForm(forms.Form):
    tenant = forms.ModelChoiceField(queryset=None)
    ttl_hours = forms.IntegerField(min_value=1, max_value=168, initial=4)
    reason = forms.CharField(max_length=300)

    def __init__(self, *args, **kwargs):
        from tenancy.models import Tenant

        super().__init__(*args, **kwargs)
        self.fields["tenant"].queryset = Tenant.objects.all().order_by("name")
        for field in self.fields.values():
            field.widget.attrs["class"] = TEXT_CONTROL_CLASS


class HelpArticleForm(forms.ModelForm):
    class Meta:
        model = HelpArticle
        fields = ("title", "slug", "category", "summary", "body", "is_published")
        widgets = {"body": forms.Textarea(attrs={"rows": 12})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs["class"] = (
                    "h-4 w-4 rounded border-slate-300 text-violet-600"
                )
            else:
                field.widget.attrs["class"] = TEXT_CONTROL_CLASS
