from __future__ import annotations

from django.test import Client
import pytest


@pytest.mark.django_db
def test_swagger_ui_docs_endpoint_renders() -> None:
    """Ensure /api/v1/docs/ renders Swagger UI without TemplateDoesNotExist."""
    client = Client()
    response = client.get("/api/v1/docs/")

    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/html")
    body = response.content.decode("utf-8")
    assert "swagger-ui" in body
    assert "/api/v1/schema/" in body
