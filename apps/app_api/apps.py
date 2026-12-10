from django.apps import AppConfig


class AppApiConfig(AppConfig):
    """JSON API for the Telegram Mini App; an adapter with no models of its own."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.app_api"
    label = "app_api"
    verbose_name = "App API"
