"""Django's own error pages for paths no URL matched: under /api/ in the API's error
format, so a client never has to parse HTML; elsewhere (the admin) Django's page."""

from django.http import JsonResponse
from django.views.defaults import page_not_found
from rest_framework.exceptions import NotFound

API_PREFIX = "/api/"


def not_found(request, exception):
    """handler404. Only used with DEBUG off: in dev Django shows its debug page."""
    if request.path.startswith(API_PREFIX):
        # The same body a view's own Http404 gets from the exception handler.
        error = {"code": NotFound.default_code, "message": str(NotFound.default_detail)}
        return JsonResponse({"error": error}, status=404)
    return page_not_found(request, exception)
