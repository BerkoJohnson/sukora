"""Let a pop-up form show its mistakes without losing what was typed.

``static/js/config_dialog_forms.js`` sends the form with ``X-Dialog-Form`` and
expects JSON back. Without that header (no JavaScript) the view redirects as
it always has.
"""

from functools import wraps

from django.contrib import messages
from django.http import HttpResponseRedirect, JsonResponse


def dialog_form(view):
    """Answer a pop-up form with its errors, or with the page to open next.

    The view needs no changes: it reports mistakes with ``messages.error`` and
    then redirects. Those messages go to the pop-up instead of the next page.
    """

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        if request.headers.get("X-Dialog-Form") != "1" or not isinstance(
            response, HttpResponseRedirect
        ):
            return response
        errors = _take_new_errors(request)
        if errors:
            return JsonResponse({"errors": errors}, status=422)
        return JsonResponse({"redirect": response.url})

    return wrapped


def _take_new_errors(request):
    """Remove and return the errors this request added, keeping other messages."""
    storage = messages.get_messages(request)
    # Iterating the storage would also use up messages from earlier pages.
    queued = getattr(storage, "_queued_messages", [])
    errors = [message for message in queued if message.level >= messages.ERROR]
    if errors:
        storage._queued_messages = [
            message for message in queued if message.level < messages.ERROR
        ]
    return list(dict.fromkeys(str(message) for message in errors))


def add_form_errors(request, form):
    """Report each form error once, naming the field it belongs to."""
    for field, errors in form.errors.items():
        name = "" if field == "__all__" else f"{field.replace('_', ' ').title()}: "
        for error in errors:
            messages.error(request, f"{name}{error}")
