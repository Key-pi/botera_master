"""The App API for the Telegram Mini App (and later the store apps).

A thin adapter: it authenticates, resolves the actor, calls owner services and
selectors, and maps their errors. Business rules stay in the services
(``ARCHITECTURE_DECISIONS.md`` > Channel Parity).
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from ninja import NinjaAPI
from ninja.errors import AuthenticationError, Throttled
from ninja.errors import ValidationError as RequestValidationError
from ninja.throttling import AnonRateThrottle

from apps.app_api.actors import ROLE_CLIENT, ROLE_MASTER, session_roles, staff_access
from apps.app_api.auth import AppSessionAuth, login_with_telegram_init_data
from apps.app_api.errors import AppApiError, error_body
from apps.app_api.schemas import ErrorOut, MeOut, TelegramLoginIn, TelegramLoginOut
from apps.app_api.sessions import SESSION_TTL, AppSession
from apps.appointments.client_booking import missing_booking_profile_fields
from apps.bot.selectors import mini_app_settings_for_partner
from apps.catalog.models import DEFAULT_CURRENCY
from apps.clients.selectors import client_profile_for_telegram_identity
from apps.schedule.selectors import partner_has_several_masters

api = NinjaAPI(
    title="BoteraMaster App API",
    version="1",
    description="JSON API for the Telegram Mini App. Errors: {code, message, fields}.",
    urls_namespace="app_api",
    auth=AppSessionAuth(),
    docs_url="/docs" if settings.DEBUG else None,
    openapi_url="/openapi.json" if settings.DEBUG else None,
)

ERROR_RESPONSES = {400: ErrorOut, 401: ErrorOut, 403: ErrorOut, 404: ErrorOut}


@api.exception_handler(AppApiError)
def _app_api_error(request, exc: AppApiError):
    return api.create_response(
        request,
        error_body(code=exc.code, message=exc.message),
        status=exc.status,
    )


@api.exception_handler(DjangoValidationError)
def _domain_validation_error(request, exc: DjangoValidationError):
    fields = exc.message_dict if hasattr(exc, "error_dict") else {}
    return api.create_response(
        request,
        error_body(code="validation_error", message="; ".join(exc.messages), fields=fields),
        status=400,
    )


@api.exception_handler(RequestValidationError)
def _request_validation_error(request, exc: RequestValidationError):
    return api.create_response(
        request,
        error_body(code="invalid_request", message="The request body is not valid."),
        status=400,
    )


@api.exception_handler(AuthenticationError)
def _authentication_error(request, exc):
    return api.create_response(
        request,
        error_body(code="not_authenticated", message="Sign in again from the bot."),
        status=401,
    )


@api.exception_handler(Throttled)
def _throttled(request, exc):
    return api.create_response(
        request,
        error_body(code="too_many_requests", message="Too many attempts; try again later."),
        status=429,
    )


@api.exception_handler(PermissionDenied)
def _permission_denied(request, exc):
    return api.create_response(request, error_body(code="forbidden"), status=403)


@api.exception_handler(Http404)
def _not_found(request, exc):
    # Objects of another partner are reported as missing, never as forbidden.
    return api.create_response(request, error_body(code="not_found"), status=404)


LOGIN_RATE = "30/min"


@api.post(
    "/auth/telegram",
    auth=None,
    throttle=[AnonRateThrottle(LOGIN_RATE)],
    response={200: TelegramLoginOut, **ERROR_RESPONSES, 429: ErrorOut},
    summary="Start a session from Telegram Mini App initData (30 per minute per IP)",
)
def telegram_login(request, payload: TelegramLoginIn):
    login = login_with_telegram_init_data(
        telegram_bot_id=payload.bot_id,
        init_data=payload.init_data,
    )
    return {
        **me_payload(login.session, roles=login.roles),
        "token": login.token,
        "expires_in": int(SESSION_TTL.total_seconds()),
    }


@api.get("/me", response={200: MeOut, **ERROR_RESPONSES}, summary="Who is signed in")
def me(request):
    session: AppSession = request.auth
    return me_payload(session, roles=session_roles(session))


def me_payload(session: AppSession, *, roles: list[str] | None = None) -> dict:
    roles = session_roles(session) if roles is None else roles
    partner = session.partner
    profile = (
        client_profile_for_telegram_identity(
            partner=partner,
            telegram_identity=session.telegram_identity,
        )
        if ROLE_CLIENT in roles
        else None
    )
    app_settings = mini_app_settings_for_partner(partner)
    client = None
    if profile is not None:
        client = {
            "display_name": profile.display_name,
            "language": profile.language,
            "has_phone": bool(profile.phone),
            "missing_booking_fields": list(
                missing_booking_profile_fields(partner=partner, client_profile=profile)
            ),
            "marketing_opt_out": profile.marketing_opt_out,
        }
    return {
        "roles": roles,
        "language": profile.language if profile is not None else partner.default_language,
        "partner": {
            "name": partner.name,
            "timezone": partner.timezone,
            "language": partner.default_language,
            "currency": DEFAULT_CURRENCY,
            "has_several_masters": partner_has_several_masters(partner),
        },
        "client": client,
        "text_overrides": app_settings.text_overrides or {},
        "accent_color": app_settings.accent_color,
        "tint_background": app_settings.tint_background,
        "staff": staff_payload(session) if ROLE_MASTER in roles else None,
    }


def staff_payload(session: AppSession) -> dict:
    """The staff member's role and rights; the app hides what the role does not allow."""

    from apps.team.permissions import PERMISSIONS, SCOPE_ALL
    from apps.team.selectors import visible_calendars

    access = staff_access(session)
    permissions = {
        permission.code: scope
        for permission in PERMISSIONS
        if (scope := (SCOPE_ALL if access.is_owner else access.scope(permission.code)))
    }
    calendars = visible_calendars(
        partner=session.partner, access=access, codes=("bookings.view", "schedule.hours")
    )
    own_id = access.own_resource_id
    return {
        "is_owner": access.is_owner,
        "role_name": "" if access.is_owner else access.member.role.name,
        "permissions": permissions,
        "own_master_id": str(own_id) if own_id else None,
        "masters": [
            {"id": str(item.id), "name": item.name, "is_own": item.id == own_id}
            for item in calendars
        ],
    }


# Python versions word some HTTP reasons differently (422 is "Unprocessable Entity" before
# 3.13), so the exported schema uses fixed texts and does not depend on the interpreter.
RESPONSE_DESCRIPTIONS = {
    "200": "OK",
    "201": "Created",
    "400": "Bad Request",
    "401": "Unauthorized",
    "403": "Forbidden",
    "404": "Not Found",
    "409": "Conflict",
    "422": "Unprocessable Content",
    "429": "Too Many Requests",
}


def openapi_schema() -> dict:
    """The OpenAPI schema as exported for the frontend client (stable across Pythons)."""

    import json

    schema = json.loads(json.dumps(api.get_openapi_schema()))
    for path in schema.get("paths", {}).values():
        for operation in path.values():
            for code, response in operation.get("responses", {}).items():
                if code in RESPONSE_DESCRIPTIONS:
                    response["description"] = RESPONSE_DESCRIPTIONS[code]
    return schema


# Routers are added after the handlers above so their modules can import this one.
from apps.app_api.client import router as client_router  # noqa: E402
from apps.app_api.master import router as master_router  # noqa: E402
from apps.app_api.master_schedule import router as schedule_router  # noqa: E402
from apps.app_api.salon import router as salon_router  # noqa: E402

master_router.add_router("/schedule", schedule_router)
api.add_router("/client", client_router)
api.add_router("/master", master_router)
api.add_router("/salon", salon_router)
