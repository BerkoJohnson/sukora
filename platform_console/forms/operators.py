from django import forms
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm
from django.contrib.auth.validators import UnicodeUsernameValidator

from platform_console.forms.support import TEXT_CONTROL_CLASS
from tenancy.services.operators import ROLE_CHOICES


class StyledFormMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = TEXT_CONTROL_CLASS


class OperatorEditForm(StyledFormMixin, forms.Form):
    email = forms.EmailField(max_length=254, label="Email")
    role = forms.ChoiceField(choices=ROLE_CHOICES)


class OperatorCreateForm(StyledFormMixin, forms.Form):
    full_name = forms.CharField(max_length=150, required=False, label="Full name")
    username = forms.CharField(max_length=150, validators=[UnicodeUsernameValidator()])
    email = forms.EmailField(
        max_length=254,
        label="Email",
        help_text="The link to choose a password goes here.",
    )
    role = forms.ChoiceField(choices=ROLE_CHOICES, initial="platform_support")


class ForgotPasswordForm(forms.Form):
    identity = forms.CharField(max_length=254, label="Username or email")


class ConsolePasswordChangeForm(StyledFormMixin, PasswordChangeForm):
    pass


class ConsoleSetPasswordForm(SetPasswordForm):
    pass
