from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db.models import Count, IntegerField, OuterRef, QuerySet, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.accounts.selectors import partner_ids_for_user
from apps.appointments.models import Appointment
from apps.clients.models import ClientProfile, TelegramIdentity
from apps.clients.phone import normalize_phone
from apps.finance.models import Penalty
from core.money import Money

if TYPE_CHECKING:
    from datetime import datetime

    from apps.accounts.models import User
    from apps.partners.models import Partner


@dataclass(frozen=True, slots=True)
class ClientOperationalSummary:
    """Computed client-card totals without duplicating business data."""

    completed_visit_count: int
    future_appointment_count: int
    total_spent: tuple[Money, ...]
    outstanding_penalty_count: int
    outstanding_penalty_totals: tuple[Money, ...]


def telegram_identity_by_user_id(telegram_user_id: int) -> TelegramIdentity | None:
    """Return a Telegram identity by Telegram's stable user id."""

    return TelegramIdentity.objects.filter(telegram_user_id=telegram_user_id).first()


def client_profiles_for_partner(partner: Partner) -> QuerySet[ClientProfile]:
    """Return all client profiles for one partner, including manual profiles."""

    return ClientProfile.objects.filter(partner=partner).select_related(
        "partner",
        "telegram_identity",
    )


def client_profiles_visible_to_user(user: User) -> QuerySet[ClientProfile]:
    """Return client profiles an admin actor can see through trusted memberships."""

    queryset = ClientProfile.objects.select_related("partner", "telegram_identity")
    if user.is_superuser:
        return queryset
    return queryset.filter(partner_id__in=partner_ids_for_user(user))


def with_client_operational_annotations(
    queryset: QuerySet[ClientProfile],
    *,
    now: datetime | None = None,
) -> QuerySet[ClientProfile]:
    """Annotate an already scoped client queryset for the operational list."""

    current_time = now or timezone.now()
    if timezone.is_naive(current_time):
        raise ValueError("Client operational reference time must be timezone-aware.")

    appointments = Appointment.objects.filter(
        partner_id=OuterRef("partner_id"),
        client_profile_id=OuterRef("pk"),
    )
    completed_appointments = appointments.filter(status=Appointment.Status.COMPLETED)
    future_appointments = appointments.filter(
        status__in=[Appointment.Status.REQUESTED, Appointment.Status.CONFIRMED],
        start_at__gte=current_time,
    )
    outstanding_penalties = Penalty.objects.filter(
        partner_id=OuterRef("partner_id"),
        client_profile_id=OuterRef("pk"),
        status__in=[Penalty.Status.UNPAID, Penalty.Status.APPLIED_TO_APPOINTMENT],
    )

    return queryset.annotate(
        ops_completed_visit_count=_count_subquery(completed_appointments),
        ops_future_appointment_count=_count_subquery(future_appointments),
        ops_next_appointment_at=Subquery(
            future_appointments.order_by("start_at").values("start_at")[:1]
        ),
        ops_outstanding_penalty_count=_count_subquery(outstanding_penalties),
    )


def client_profile_for_telegram_identity(
    *,
    partner: Partner,
    telegram_identity: TelegramIdentity,
) -> ClientProfile | None:
    """Return the partner profile for a shared Telegram identity if it exists."""

    return (
        ClientProfile.objects.filter(
            partner=partner,
            telegram_identity=telegram_identity,
        )
        .select_related("partner", "telegram_identity")
        .first()
    )


def manual_client_link_candidates(
    *,
    partner: Partner,
    phone: str,
    exclude_profile: ClientProfile | None = None,
) -> QuerySet[ClientProfile]:
    """Suggest manual clients with the same phone; never auto-merge them."""

    normalized_phone = normalize_phone(phone)
    if not normalized_phone:
        return ClientProfile.objects.none()

    queryset = client_profiles_for_partner(partner).filter(
        telegram_identity__isnull=True,
        phone=normalized_phone,
    )
    if exclude_profile is not None:
        queryset = queryset.exclude(id=exclude_profile.id)
    return queryset


def telegram_client_matches_for_manual_client(
    client_profile: ClientProfile,
) -> QuerySet[ClientProfile]:
    """Suggest Telegram-connected clients with the same phone as a manual client."""

    normalized_phone = normalize_phone(client_profile.phone)
    if client_profile.telegram_identity_id is not None or not normalized_phone:
        return ClientProfile.objects.none()
    return client_profiles_for_partner(client_profile.partner).filter(
        telegram_identity__isnull=False,
        phone=normalized_phone,
    )


def telegram_clients_with_manual_phone_match(partner: Partner) -> QuerySet[ClientProfile]:
    """Return Telegram clients whose phone matches a manual client of the same partner."""

    manual_phones = ClientProfile.objects.filter(
        partner=partner,
        telegram_identity__isnull=True,
    ).exclude(phone="").values("phone")
    return (
        client_profiles_for_partner(partner)
        .filter(telegram_identity__isnull=False, phone__in=manual_phones)
        .exclude(phone="")
        .order_by("name", "id")
    )


def client_merge_suggestions(client_profile: ClientProfile) -> list[ClientProfile]:
    """Return phone-matched profiles that could be merged with this client.

    A Telegram client lists manual clients with its phone; a manual client lists
    Telegram clients with its phone. Merging always keeps the Telegram profile.
    """

    if client_profile.telegram_identity_id is not None:
        return list(
            manual_client_link_candidates(
                partner=client_profile.partner,
                phone=client_profile.phone,
                exclude_profile=client_profile,
            )
        )
    return list(telegram_client_matches_for_manual_client(client_profile))


def client_operational_summary(
    *,
    client_profile: ClientProfile,
    now: datetime | None = None,
) -> ClientOperationalSummary:
    """Return the compact business summary used by the partner client card."""

    current_time = now or timezone.now()
    appointments = Appointment.objects.filter(
        partner=client_profile.partner,
        client_profile=client_profile,
    )
    completed = appointments.filter(status=Appointment.Status.COMPLETED)
    future = appointments.filter(
        status__in=[Appointment.Status.REQUESTED, Appointment.Status.CONFIRMED],
        start_at__gte=current_time,
    )
    penalties = Penalty.objects.filter(
        partner=client_profile.partner,
        client_profile=client_profile,
    )
    outstanding_penalties = penalties.filter(
        status__in=[Penalty.Status.UNPAID, Penalty.Status.APPLIED_TO_APPOINTMENT]
    )

    spent_by_currency = _amounts_by_currency(
        completed,
        amount_field="service_total_amount",
    )
    for currency, amount in _amounts_by_currency(
        penalties.filter(status=Penalty.Status.PAID),
        amount_field="amount",
    ).items():
        spent_by_currency[currency] = spent_by_currency.get(currency, 0) + amount

    return ClientOperationalSummary(
        completed_visit_count=completed.count(),
        future_appointment_count=future.count(),
        total_spent=_money_tuple(spent_by_currency),
        outstanding_penalty_count=outstanding_penalties.count(),
        outstanding_penalty_totals=_money_tuple(
            _amounts_by_currency(outstanding_penalties, amount_field="amount")
        ),
    )


def _amounts_by_currency(queryset: QuerySet, *, amount_field: str) -> dict[str, int]:
    rows = queryset.values("currency").annotate(total=Sum(amount_field)).order_by("currency")
    return {row["currency"]: row["total"] or 0 for row in rows}


def _money_tuple(amounts_by_currency: dict[str, int]) -> tuple[Money, ...]:
    return tuple(
        Money(amount=amount, currency=currency)
        for currency, amount in sorted(amounts_by_currency.items())
    )


def _count_subquery(queryset: QuerySet) -> Coalesce:
    """Return a zero-safe correlated count for one outer client profile."""

    count_query = (
        queryset.order_by()
        .values("client_profile_id")
        .annotate(total=Count("pk"))
        .values("total")[:1]
    )
    return Coalesce(
        Subquery(count_query, output_field=IntegerField()),
        Value(0),
        output_field=IntegerField(),
    )
