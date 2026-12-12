"""The Mini App's typed client is generated from frontend/openapi.json; it must match the API."""

import json
from pathlib import Path

from apps.app_api.api import openapi_schema

SCHEMA_FILE = Path(__file__).resolve().parent.parent / "frontend" / "openapi.json"


def test_frontend_openapi_schema_is_current():
    committed = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))

    assert committed == openapi_schema(), (
        "Regenerate it: DJANGO_SETTINGS_MODULE=core.settings.test python manage.py "
        "export_app_api_schema > frontend/openapi.json && (cd frontend && npm run api:types)"
    )
