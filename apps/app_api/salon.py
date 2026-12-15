"""The owner's Salon tab in the Mini App: masters and their services, the catalog.

Every write calls the same services as the web admin (`schedule.services`, `catalog.services`,
`team.services`), and those check the team rights (`salon.masters`, `salon.services`; the team
itself stays the owner's), so the admin, the bot and the Mini App never disagree.
"""

from __future__ import annotations

from django.db.models import Count, Q
from django.http import Http404
from django.utils import timezone
from ninja import Header, Router, Status

from apps.app_api.actors import staff_access
from apps.app_api.common import uuid_or_404
from apps.app_api.errors import AppApiError
from apps.app_api.idempotency import run_idempotent
from apps.app_api.master import master_actor
from apps.app_api.salon_schemas import (
    MasterServicesIn,
    MasterServiceTermOut,
    SalonCatalogOut,
    SalonCategoryIn,
    SalonCategoryOut,
    SalonInviteOut,
    SalonMasterIn,
    SalonMasterOut,
    SalonMasterUpdateIn,
    SalonServiceIn,
    SalonServiceOut,
)
from apps.app_api.schemas import ErrorOut
from apps.appointments.models import Appointment
from apps.catalog.models import Service, ServiceCategory
from apps.catalog.selectors import categories_for_partner, services_for_partner
from apps.catalog.services import (
    create_service,
    create_service_category,
    update_service,
    update_service_category,
)
from apps.schedule.models import BookingResource
from apps.schedule.selectors import master_for_partner, master_service_rows
from apps.schedule.services import (
    MasterServiceTermsInput,
    create_master,
    set_master_service_terms,
    update_master,
)
from apps.team.models import TeamMember
from apps.team.permissions import PRESET_MASTER
from apps.team.services import add_team_member, create_team_invite, ensure_preset_roles

router = Router(tags=["salon"])
ERRORS = {400: ErrorOut, 401: ErrorOut, 403: ErrorOut, 404: ErrorOut}


def _require(request, code: str):
    """The staff member's access if their role grants ``code`` (salon rights are salon-wide)."""

    access = staff_access(request.auth)
    if not access.can_all(code):
        raise AppApiError(status=403, code="forbidden", message="This role does not allow that.")
    return access


# Masters ----------------------------------------------------------------------------


@router.get("/masters", response={200: list[SalonMasterOut], **ERRORS}, summary="The masters")
def masters(request):
    _require(request, "salon.masters")
    partner = request.auth.partner
    calendars = list(
        BookingResource.objects.filter(partner=partner)
        .annotate(
            upcoming=Count(
                "appointments",
                filter=Q(
                    appointments__status__in=(
                        Appointment.Status.REQUESTED,
                        Appointment.Status.CONFIRMED,
                    ),
                    appointments__end_at__gt=timezone.now(),
                ),
            )
        )
        .order_by("-is_active", "sort_order", "name")
    )
    members = {
        member.booking_resource_id: member
        for member in TeamMember.objects.select_related("role").filter(
            partner=partner, is_active=True, booking_resource__isnull=False
        )
    }
    return [_master_out(item, members.get(item.id), item.upcoming) for item in calendars]


@router.post(
    "/masters",
    response={201: SalonMasterOut, 200: SalonMasterOut, **ERRORS},
    summary="Add a master (send the Idempotency-Key header)",
)
def add_master(
    request,
    payload: SalonMasterIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    actor = master_actor(request)
    partner = request.auth.partner
    _require(request, "salon.masters")

    def handler():
        master = create_master(
            actor=actor, partner=partner, name=payload.name, description=payload.description
        )
        return 201, _master_out(master, None, 0)

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request, scope="salon-master", payload=payload.dict(), handler=handler
    )
    return Status(status, body)


@router.put(
    "/masters/{master_id}",
    response={200: SalonMasterOut, **ERRORS},
    summary="Rename, describe, reorder, or switch a master on or off",
)
def change_master(request, master_id: str, payload: SalonMasterUpdateIn):
    actor = master_actor(request)
    _require(request, "salon.masters")
    master = _master(request, master_id)
    updated = update_master(
        actor=actor,
        master=master,
        name=payload.name,
        description=payload.description,
        sort_order=payload.sort_order,
        is_active=payload.is_active,
    )
    return _master_out(updated, _member_for(updated), _upcoming(updated))


@router.get(
    "/masters/{master_id}/services",
    response={200: list[MasterServiceTermOut], **ERRORS},
    summary="Every catalog service with whether and at what terms the master does it",
)
def master_services(request, master_id: str):
    _require(request, "salon.masters")
    master = _master(request, master_id)
    return _terms_out(request.auth.partner, master)


@router.put(
    "/masters/{master_id}/services",
    response={200: list[MasterServiceTermOut], **ERRORS},
    summary="Which services the master does, with an own price or duration",
)
def change_master_services(request, master_id: str, payload: MasterServicesIn):
    actor = master_actor(request)
    _require(request, "salon.masters")
    master = _master(request, master_id)
    set_master_service_terms(
        actor=actor,
        master=master,
        terms=[
            MasterServiceTermsInput(
                service_id=uuid_or_404(item.service_id),
                is_offered=item.is_offered,
                price_amount=item.price_amount,
                duration_minutes=item.duration_minutes,
            )
            for item in payload.terms
        ],
    )
    return _terms_out(request.auth.partner, master)


@router.post(
    "/masters/{master_id}/invite",
    response={200: SalonInviteOut, **ERRORS},
    summary="Owner: a Telegram link that lets this master join the team (new link each time)",
)
def invite_master(request, master_id: str):
    actor = master_actor(request)
    access = staff_access(request.auth)
    if not access.is_owner:
        # The team (who joins with which role) stays the owner's, as in the admin.
        raise AppApiError(status=403, code="forbidden", message="Only the owner invites the team.")
    partner = request.auth.partner
    master = _master(request, master_id)
    member = _member_for(master)
    if member is None:
        roles = {role.preset: role for role in ensure_preset_roles(partner=partner)}
        member = add_team_member(
            actor=actor,
            partner=partner,
            name=master.name[:120],
            role=roles[PRESET_MASTER],
            booking_resource=master,
        )
    invite = create_team_invite(actor=actor, member=member)
    return {
        "url": invite.url,
        "expires_at": invite.expires_at.isoformat(),
        "member_name": member.name,
    }


# Catalog ----------------------------------------------------------------------------


@router.get("/services", response={200: SalonCatalogOut, **ERRORS}, summary="Categories, services")
def catalog(request):
    _require(request, "salon.services")
    partner = request.auth.partner
    return {
        "categories": [
            _category_out(item)
            for item in categories_for_partner(partner).order_by("sort_order", "name")
        ],
        "services": [
            _service_out(item)
            for item in services_for_partner(partner).order_by(
                "category__sort_order", "category__name", "sort_order", "name"
            )
        ],
    }


@router.post(
    "/services",
    response={201: SalonServiceOut, 200: SalonServiceOut, **ERRORS},
    summary="Add a service (send the Idempotency-Key header)",
)
def add_service(
    request,
    payload: SalonServiceIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    actor = master_actor(request)
    partner = request.auth.partner
    _require(request, "salon.services")

    def handler():
        service = create_service(
            actor=actor,
            partner=partner,
            category=_category(request, payload.category_id),
            name=payload.name,
            description=payload.description,
            price_amount=payload.price_amount,
            duration_minutes=payload.duration_minutes,
            sort_order=payload.sort_order,
            is_active=payload.is_active,
        )
        return 201, _service_out(service)

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request, scope="salon-service", payload=payload.dict(), handler=handler
    )
    return Status(status, body)


@router.put(
    "/services/{service_id}",
    response={200: SalonServiceOut, **ERRORS},
    summary="Change a service (past bookings keep their own copy)",
)
def change_service(request, service_id: str, payload: SalonServiceIn):
    actor = master_actor(request)
    _require(request, "salon.services")
    service = Service.objects.filter(
        partner=request.auth.partner, id=uuid_or_404(service_id)
    ).first()
    if service is None:
        raise Http404
    updated = update_service(
        actor=actor,
        service=service,
        category=_category(request, payload.category_id),
        name=payload.name,
        description=payload.description,
        price_amount=payload.price_amount,
        duration_minutes=payload.duration_minutes,
        sort_order=payload.sort_order,
        is_active=payload.is_active,
    )
    return _service_out(Service.objects.select_related("category").get(pk=updated.pk))


@router.post(
    "/categories",
    response={201: SalonCategoryOut, 200: SalonCategoryOut, **ERRORS},
    summary="Add a category (send the Idempotency-Key header)",
)
def add_category(
    request,
    payload: SalonCategoryIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    actor = master_actor(request)
    partner = request.auth.partner
    _require(request, "salon.services")

    def handler():
        category = create_service_category(
            actor=actor,
            partner=partner,
            name=payload.name,
            sort_order=payload.sort_order,
            is_active=payload.is_active,
        )
        return 201, _category_out(category)

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request, scope="salon-category", payload=payload.dict(), handler=handler
    )
    return Status(status, body)


@router.put(
    "/categories/{category_id}",
    response={200: SalonCategoryOut, **ERRORS},
    summary="Rename, reorder, or hide a category",
)
def change_category(request, category_id: str, payload: SalonCategoryIn):
    actor = master_actor(request)
    _require(request, "salon.services")
    category = _category(request, category_id)
    updated = update_service_category(
        actor=actor,
        category=category,
        name=payload.name,
        description=category.description,
        sort_order=payload.sort_order,
        is_active=payload.is_active,
    )
    return _category_out(updated)


# Helpers ----------------------------------------------------------------------------


def _master(request, master_id: str) -> BookingResource:
    master = master_for_partner(partner=request.auth.partner, master_id=uuid_or_404(master_id))
    if master is None:
        raise Http404
    return master


def _category(request, category_id: str) -> ServiceCategory:
    category = ServiceCategory.objects.filter(
        partner=request.auth.partner, id=uuid_or_404(category_id)
    ).first()
    if category is None:
        raise Http404
    return category


def _member_for(master: BookingResource) -> TeamMember | None:
    return (
        TeamMember.objects.select_related("role")
        .filter(booking_resource=master, is_active=True)
        .first()
    )


def _upcoming(master: BookingResource) -> int:
    return Appointment.objects.filter(
        booking_resource=master,
        status__in=(Appointment.Status.REQUESTED, Appointment.Status.CONFIRMED),
        end_at__gt=timezone.now(),
    ).count()


def _master_out(master: BookingResource, member: TeamMember | None, upcoming: int) -> dict:
    return {
        "id": str(master.id),
        "name": master.name,
        "description": master.description,
        "sort_order": master.sort_order,
        "is_active": master.is_active,
        "is_default": master.is_default,
        "upcoming_count": upcoming,
        "member": (
            {
                "name": member.name,
                "role_name": member.role.name,
                "joined": member.telegram_identity_id is not None,
            }
            if member is not None
            else None
        ),
    }


def _terms_out(partner, master: BookingResource) -> list[dict]:
    return [
        {
            "service_id": str(service.id),
            "name": service.name,
            "category_name": service.category.name,
            "service_active": service.is_active and service.category.is_active,
            "catalog_price_amount": service.price_amount,
            "catalog_duration_minutes": service.duration_minutes,
            "currency": service.currency,
            "is_offered": row is None or row.is_offered,
            "price_amount": row.price_amount if row is not None else None,
            "duration_minutes": row.duration_minutes if row is not None else None,
        }
        for service, row in master_service_rows(partner=partner, master=master)
    ]


def _category_out(category: ServiceCategory) -> dict:
    return {
        "id": str(category.id),
        "name": category.name,
        "sort_order": category.sort_order,
        "is_active": category.is_active,
    }


def _service_out(service: Service) -> dict:
    return {
        "id": str(service.id),
        "category_id": str(service.category_id),
        "category_name": service.category.name,
        "name": service.name,
        "description": service.description,
        "price_amount": service.price_amount,
        "currency": service.currency,
        "duration_minutes": service.duration_minutes,
        "sort_order": service.sort_order,
        "is_active": service.is_active,
    }
