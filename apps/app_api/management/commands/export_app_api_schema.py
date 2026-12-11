from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from apps.app_api.api import openapi_schema


class Command(BaseCommand):
    help = "Print the App API OpenAPI schema as JSON (for generating the frontend client)."

    def handle(self, *args, **options) -> None:
        self.stdout.write(json.dumps(openapi_schema(), indent=2, sort_keys=True))
