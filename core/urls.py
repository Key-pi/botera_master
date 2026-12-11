from django.contrib import admin
from django.http import HttpRequest, HttpResponse
from django.urls import include, path
from django.utils.translation import gettext_lazy as _
from django.views.generic import RedirectView

from apps.app_api.api import api as app_api

admin.site.site_header = _("BoteraMaster administration")
admin.site.site_title = _("BoteraMaster admin")
admin.site.index_title = _("Partner operations")


def healthcheck(_: HttpRequest) -> HttpResponse:
    """Lightweight process liveness endpoint for Compose and Caddy."""

    return HttpResponse("ok", content_type="text/plain")


urlpatterns = [
    path("health/", healthcheck, name="healthcheck"),
    path("i18n/", include("django.conf.urls.i18n")),
    path("admin/", admin.site.urls),
    path("api/app/v1/", app_api.urls),
    path("partner/bot/", include("apps.bot.urls")),
    path("partner/calendar/", include("apps.schedule.urls")),
    path("partner/finance/", include("apps.finance.urls")),
    path("partner/team/", include("apps.team.urls")),
    path("partner/", include("apps.partners.urls")),
    path("", RedirectView.as_view(pattern_name="partners:dashboard", permanent=False)),
]
