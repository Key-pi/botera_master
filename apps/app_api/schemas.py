"""Request and response bodies of the App API (they also shape the OpenAPI schema)."""

from __future__ import annotations

from ninja import Field, Schema


class ErrorOut(Schema):
    code: str
    message: str
    fields: dict = Field(default_factory=dict)


class TelegramLoginIn(Schema):
    bot_id: int = Field(gt=0, description="Telegram id of the partner bot the Mini App runs in.")
    init_data: str = Field(min_length=1, max_length=4096, description="Telegram.WebApp.initData")


class PartnerOut(Schema):
    name: str
    timezone: str
    language: str
    currency: str
    has_several_masters: bool = Field(
        default=False, description="A salon: clients choose a master when booking"
    )


class ClientOut(Schema):
    display_name: str
    language: str
    has_phone: bool
    missing_booking_fields: list[str]
    marketing_opt_out: bool = Field(
        default=False, description="No broadcasts; service messages still arrive"
    )


class StaffMasterOut(Schema):
    id: str
    name: str
    is_own: bool = Field(description="The signed-in team member's own calendar")


class StaffOut(Schema):
    is_owner: bool
    role_name: str = Field(description="The team role's name; empty for the owner")
    permissions: dict[str, str] = Field(
        description='Rights as {code: "own" | "all"} (apps/team/permissions.py); the owner has all'
    )
    own_master_id: str | None = None
    masters: list[StaffMasterOut] = Field(
        description="Calendars this person may open (bookings or working hours)"
    )


class MeOut(Schema):
    roles: list[str]
    language: str
    partner: PartnerOut
    client: ClientOut | None = None
    text_overrides: dict[str, dict[str, str]] = Field(
        default_factory=dict,
        description="The partner's own wording by language, over the app's built-in texts",
    )
    accent_color: str = Field(
        default="",
        description="The partner's main color (#rrggbb); empty: the Telegram theme's accent",
    )
    tint_background: bool = Field(
        default=False,
        description="Give the page background a light tint of the main color",
    )
    staff: StaffOut | None = Field(
        default=None, description="With the master role: who this is in the team and their rights"
    )


class TelegramLoginOut(MeOut):
    token: str
    expires_in: int = Field(description="Seconds until the token expires.")


class ServiceOut(Schema):
    id: str
    name: str
    description: str
    price_amount: int
    currency: str
    duration_minutes: int


class CategoryOut(Schema):
    id: str
    name: str
    services: list[ServiceOut]


class MasterOut(Schema):
    id: str
    name: str
    description: str


class CatalogOut(Schema):
    categories: list[CategoryOut]
    masters: list[MasterOut] = Field(
        default_factory=list, description="Working masters; more than one means a salon"
    )
    booking_flow: str = Field(
        default="service_first", description="service_first or master_first (salons)"
    )
    offer_any_master: bool = True


class BookingMasterOut(Schema):
    id: str
    name: str
    description: str
    service_total_amount: int
    duration_minutes: int
    currency: str


class BookingMastersOut(Schema):
    masters: list[BookingMasterOut]
    offer_any_master: bool


class ServiceSelectionIn(Schema):
    service_ids: list[str] = Field(min_length=1, max_length=20)
    master_id: str | None = Field(default=None, description="The chosen master (salons)")


class SummaryLineOut(Schema):
    service_id: str
    category_name: str
    name: str
    price_amount: int
    currency: str
    duration_minutes: int


class BookingSummaryOut(Schema):
    lines: list[SummaryLineOut]
    duration_minutes: int
    service_total_amount: int
    currency: str
    missing_profile_fields: list[str]


class DateOptionOut(Schema):
    date: str = Field(description="Partner-local date, YYYY-MM-DD")
    slot_count: int
    first_slot_at: str
    has_near_fit: bool


class DatesOut(Schema):
    horizon_start: str
    horizon_days: int
    dates: list[DateOptionOut]


class SlotOptionOut(Schema):
    start_at: str
    end_at: str
    is_near_fit: bool
    master_id: str | None = Field(default=None, description="The master of this slot (salons)")
    master_name: str = ""


class SlotsOut(Schema):
    date: str
    slots: list[SlotOptionOut]


class BookingIn(Schema):
    service_ids: list[str] = Field(min_length=1, max_length=20)
    start_at: str = Field(description="ISO 8601 with offset, one of the offered slots")
    comment: str = Field(default="", max_length=1000)
    master_id: str | None = Field(
        default=None, description="The slot's master (salons); empty: the salon's first master"
    )


class AppointmentLineOut(Schema):
    name: str
    price_amount: int
    duration_minutes: int


class AppointmentOut(Schema):
    id: str
    status: str
    start_at: str
    end_at: str
    lines: list[AppointmentLineOut]
    service_total_amount: int
    penalties_total_amount: int
    total_amount: int
    currency: str
    comment: str
    client_visible_reason: str
    master_name: str = ""


class ProposalOptionOut(Schema):
    id: int
    start_at: str
    end_at: str
    is_near_fit: bool
    lines: list[AppointmentLineOut]
    service_total_amount: int
    total_amount: int = Field(description="With the appointment's current debts")
    currency: str
    comment: str | None = Field(description="New comment, or null when it does not change")


class ProposalOut(Schema):
    id: str
    type: str
    expires_at: str
    message: str
    reason: str
    options: list[ProposalOptionOut]


class ClientActionsOut(Schema):
    can_cancel: bool
    can_reschedule: bool


class AppointmentDetailOut(AppointmentOut):
    actions: ClientActionsOut
    master_proposal: ProposalOut | None = None
    own_request: ProposalOut | None = None


class BookingResultOut(Schema):
    appointment: AppointmentDetailOut
    requires_master_confirmation: bool
    is_near_fit: bool


class AppointmentPageOut(Schema):
    items: list[AppointmentOut]
    page: int
    total_pages: int
    total_items: int


class CancellationPolicyOut(Schema):
    allowed: bool
    reason_code: str
    requires_penalty_confirmation: bool
    penalty_amount: int
    currency: str
    deadline_hours: int


class CancelIn(Schema):
    accept_late_penalty: bool = False


class CancelOut(Schema):
    appointment: AppointmentDetailOut
    penalty_amount: int = 0


class StartAtIn(Schema):
    start_at: str


class RescheduleOut(Schema):
    appointment: AppointmentDetailOut
    requires_master_confirmation: bool


class AcceptOptionIn(Schema):
    option_id: int


class ProfileIn(Schema):
    name: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=64)
    language: str | None = Field(default=None, max_length=8)
    marketing_opt_out: bool | None = None


class ClientDebtOut(Schema):
    id: str
    reason: str = Field(description="late_cancel, no_show or late_arrival")
    status: str = Field(description="unpaid or applied_to_appointment")
    amount: int
    currency: str
    created_at: str
    late_by_minutes: int | None = None


class ClientDebtTotalOut(Schema):
    amount: int
    currency: str


class ClientDebtsOut(Schema):
    items: list[ClientDebtOut]
    totals: list[ClientDebtTotalOut]


class ClientMessageOut(Schema):
    id: str
    direction: str = Field(description="client_to_master (you) or master_to_client")
    text: str
    created_at: str


class ClientConversationOut(Schema):
    messages: list[ClientMessageOut]


class ClientMessageIn(Schema):
    text: str = Field(min_length=1, max_length=3500)
