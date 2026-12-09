"""One error format for the whole API: ``{"error": {"code", "message", "details"?}}``.

``code`` is stable and meant for programs, ``message`` is an English sentence for
people, and ``details`` (field errors) appears only with ``validation_error``.
Exceptions outside DRF are left alone, so a real bug is still a 500 from Django.
"""

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404
from rest_framework import exceptions
from rest_framework.settings import api_settings
from rest_framework.views import exception_handler as drf_exception_handler

# The code comes from the exception's class, never from a code a view passed in, so
# clients can rely on a fixed set. These differ from the class's default_code; the
# rest keep theirs (not_authenticated, permission_denied, not_found,
# method_not_allowed, throttled, ...). Checked in order: subclasses first.
_CODES = (
    (exceptions.ValidationError, "validation_error"),
    (exceptions.ParseError, "invalid_json"),
    # The only AuthenticationFailed raised so far is a failed login.
    (exceptions.AuthenticationFailed, "invalid_credentials"),
)

# Messages that replace the exception's own text, which echoes the request (the
# position of a JSON error, the client's Content-Type) instead of saying what to do.
_MESSAGES = {
    "validation_error": "Some fields are invalid.",
    "invalid_json": "The request body is not valid JSON.",
    "unsupported_media_type": "The request body must be JSON.",
}


def exception_handler(exc, context):
    # DRF builds the response: the status, WWW-Authenticate and Retry-After, the
    # rollback of the request's transaction, and Http404 / PermissionDenied of Django.
    response = drf_exception_handler(exc, context)
    if response is None:
        return None

    exc = _as_api_exception(exc)
    code = _code(exc)
    error = {"code": code, "message": _MESSAGES.get(code) or _message(exc)}
    if code == "validation_error":
        error["details"] = _field_errors(exc)
    response.data = {"error": error}
    return response


def _as_api_exception(exc):
    # The same conversion DRF's handler made, so the code matches the status.
    if isinstance(exc, Http404):
        return exceptions.NotFound()
    if isinstance(exc, DjangoPermissionDenied):
        return exceptions.PermissionDenied()
    return exc


def _code(exc):
    for exc_class, code in _CODES:
        if isinstance(exc, exc_class):
            return code
    return exc.default_code


def _message(exc):
    # A plain string detail is the sentence the view chose; a list or dict has no
    # single sentence, so the class default stands in.
    if isinstance(exc.detail, str):
        return str(exc.detail)
    return str(exc.default_detail)


def _field_errors(exc):
    """``{"field": [{"code", "message"}]}``; errors not about one field go under
    ``non_field_errors``, also when the view raised a bare list or string.

    A nested serializer keeps DRF's nesting: ``{"car": {"plate": [{...}]}}``.
    """
    details = exc.get_full_details()
    if not isinstance(details, dict):
        details = {api_settings.NON_FIELD_ERRORS_KEY: details}
    return details
