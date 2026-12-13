"""Paths no URL matched: JSON in the API's error format under /api/, Django's page
elsewhere. The test client runs with DEBUG off, as production does."""

import pytest
from django.http import Http404
from rest_framework import status

from apps.accounts.exceptions import exception_handler


def body_of_a_views_own_404():
    return exception_handler(Http404(), {}).data


class TestUnknownApiPaths:
    @pytest.mark.parametrize("method", ["get", "post", "delete"])
    def test_answers_in_the_api_error_format(self, client, method):
        response = getattr(client, method)("/api/no-such-thing/")

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response["Content-Type"] == "application/json"
        assert response.json() == {"error": {"code": "not_found", "message": "Not found."}}

    def test_body_is_the_one_a_views_own_404_gets(self, client):
        response = client.get("/api/auth/no-such-thing/")

        assert response.json() == body_of_a_views_own_404()


class TestOtherPaths:
    @pytest.mark.parametrize("path", ["/no-such-page/", "/apiary/", "/admin-x/"])
    def test_keep_djangos_html_page(self, client, path):
        response = client.get(path)

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response["Content-Type"].startswith("text/html")
