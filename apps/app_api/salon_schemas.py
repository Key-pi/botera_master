"""Schemas of the owner's Salon tab in the Mini App (`/api/app/v1/salon/...`)."""

from __future__ import annotations

from ninja import Field, Schema

from apps.app_api.master_schemas import ActivityOut


class SalonMemberOut(Schema):
    name: str
    role_name: str
    joined: bool = Field(description="The member linked their Telegram through the invitation")


class SalonMasterOut(Schema):
    id: str
    name: str
    description: str
    sort_order: int
    is_active: bool
    is_default: bool = Field(description="The salon's first calendar; it stays active")
    upcoming_count: int = Field(description="Requested or confirmed bookings ahead")
    member: SalonMemberOut | None = None


class SalonMasterIn(Schema):
    name: str = Field(max_length=255)
    description: str = Field(default="", max_length=500)


class SalonMasterUpdateIn(Schema):
    name: str = Field(max_length=255)
    description: str = Field(default="", max_length=500)
    sort_order: int = Field(ge=0)
    is_active: bool


class MasterServiceTermOut(Schema):
    service_id: str
    name: str
    category_name: str
    service_active: bool
    catalog_price_amount: int
    catalog_duration_minutes: int
    currency: str
    is_offered: bool
    price_amount: int | None = Field(default=None, description="Own price; null: the catalog's")
    duration_minutes: int | None = Field(default=None, description="Own duration; null: catalog")


class MasterServiceTermIn(Schema):
    service_id: str
    is_offered: bool
    price_amount: int | None = Field(default=None, ge=0)
    duration_minutes: int | None = Field(default=None, gt=0)


class MasterServicesIn(Schema):
    terms: list[MasterServiceTermIn] = Field(max_length=500)


class SalonInviteOut(Schema):
    url: str
    expires_at: str
    member_name: str


class SalonCategoryOut(Schema):
    id: str
    name: str
    sort_order: int
    is_active: bool


class SalonCategoryIn(Schema):
    name: str = Field(max_length=255)
    sort_order: int = Field(default=0, ge=0)
    is_active: bool = True


class SalonServiceOut(Schema):
    id: str
    category_id: str
    category_name: str
    name: str
    description: str
    price_amount: int
    currency: str
    duration_minutes: int
    sort_order: int
    is_active: bool


class SalonServiceIn(Schema):
    category_id: str
    name: str = Field(max_length=255)
    description: str = Field(default="", max_length=2000)
    price_amount: int = Field(ge=0)
    duration_minutes: int = Field(gt=0)
    sort_order: int = Field(default=0, ge=0)
    is_active: bool = True


class SalonCatalogOut(Schema):
    categories: list[SalonCategoryOut]
    services: list[SalonServiceOut]


class SalonClientRowOut(Schema):
    id: str
    name: str
    phone: str
    has_telegram: bool
    completed_visits: int
    upcoming_count: int
    next_appointment_at: str | None = None
    outstanding_penalties: int


class SalonClientPageOut(Schema):
    items: list[SalonClientRowOut]
    page: int
    has_next: bool
    can_add: bool = Field(description="The role sees every client card, so it may add a client")


class SalonClientIn(Schema):
    name: str = Field(default="", max_length=255)
    phone: str = Field(default="", max_length=32)
    private_note: str = Field(default="", max_length=4000)


class SalonClientUpdateIn(SalonClientIn):
    language: str = Field(max_length=8)


class MoneyOut(Schema):
    amount: int
    currency: str


class SalonClientBookingOut(Schema):
    id: str
    start_at: str
    status: str
    master_name: str
    service_names: list[str]
    total_amount: int
    currency: str


class SalonClientPenaltyOut(Schema):
    id: str
    reason: str
    status: str
    amount: int
    currency: str
    created_at: str
    note: str
    appointment_id: str | None = None
    can_settle: bool = Field(description="Mark paid or waive (unpaid or added to a booking)")


class SalonClientOut(Schema):
    id: str
    name: str
    phone: str
    telegram_username: str
    has_telegram: bool
    reachable: bool
    language: str
    private_note: str
    client_text: str = Field(description="What the client wrote about themselves in the bot")
    completed_visits: int
    upcoming_count: int
    total_spent: list[MoneyOut]
    outstanding: list[MoneyOut]
    bookings: list[SalonClientBookingOut]
    penalties: list[SalonClientPenaltyOut]
    can_see_penalties: bool
    activity: list[ActivityOut] = Field(
        default_factory=list, description="Recent history of the client card, newest first"
    )


class WaiveIn(Schema):
    note: str = Field(default="", max_length=1000, description="Replaces the penalty note")


class FinanceTotalsOut(Schema):
    actual_service_revenue_amount: int
    actual_penalty_revenue_amount: int
    actual_revenue_amount: int
    expected_service_revenue_amount: int
    expected_penalty_revenue_amount: int
    expected_revenue_amount: int
    expense_amount: int
    net_actual_amount: int


class FinanceMasterOut(Schema):
    master_id: str
    master_name: str
    completed_count: int
    actual_service_revenue_amount: int
    no_show_count: int
    expected_count: int
    expected_service_revenue_amount: int


class ExpenseOut(Schema):
    id: str
    date: str
    amount: int
    currency: str
    description: str


class SalonFinanceOut(Schema):
    period: str
    date: str
    start_date: str
    end_date: str
    previous_date: str
    next_date: str
    currency: str
    totals: FinanceTotalsOut | None = Field(
        default=None, description="Salon-wide totals; null when the role sees its own master only"
    )
    masters: list[FinanceMasterOut]
    expenses: list[ExpenseOut]
    can_edit_expenses: bool


class ExpenseIn(Schema):
    date: str = Field(description="YYYY-MM-DD, partner-local")
    amount: int = Field(gt=0)
    description: str = Field(max_length=255)


class BookingSettingsIO(Schema):
    confirmation_mode: str = Field(description="auto or manual")
    slot_step_minutes: int
    booking_horizon_days: int
    near_fit_tolerance_minutes: int
    cancellation_deadline_hours: int
    require_phone_for_booking: bool
    booking_flow: str = Field(description="service_first or master_first (salons)")
    offer_any_master: bool


class NotificationSettingsIO(Schema):
    quiet_hours_enabled: bool
    quiet_hours_start: str = Field(description="HH:MM, partner-local")
    quiet_hours_end: str
    morning_digest_enabled: bool
    morning_digest_time: str
    stale_requested_minutes: int


class ReminderSettingsIO(Schema):
    client_offsets_minutes: list[int] = Field(max_length=5)
    master_offset_minutes: int | None = None


class PenaltySettingsIO(Schema):
    penalties_enabled: bool
    late_cancel_penalty_amount: int = Field(ge=0)
    no_show_penalty_amount: int = Field(ge=0)
    late_arrival_threshold_minutes: int = Field(ge=1)
    late_arrival_penalty_amount: int = Field(ge=0)


class SettingsLimitsOut(Schema):
    slot_steps: list[int]
    max_booking_horizon_days: int
    max_near_fit_tolerance_minutes: int
    max_cancellation_deadline_hours: int
    max_client_reminders: int


class SalonSettingsOut(Schema):
    booking: BookingSettingsIO
    notifications: NotificationSettingsIO
    reminders: ReminderSettingsIO
    penalties: PenaltySettingsIO
    currency: str
    is_salon: bool
    limits: SettingsLimitsOut
