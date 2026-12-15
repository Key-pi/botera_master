"""Request and response bodies of the master endpoints (calendar, appointments, schedule)."""

from __future__ import annotations

from ninja import Field, Schema

from apps.app_api.schemas import AppointmentLineOut, ProposalOut

# Summary and calendar ------------------------------------------------------------


class MasterSummaryOut(Schema):
    today: str = Field(description="Partner-local date, YYYY-MM-DD")
    today_count: int
    tomorrow_count: int
    request_count: int
    conflict_count: int = Field(description="Upcoming schedule conflicts not kept as they are")
    failed_notification_count: int
    message_count: int = Field(
        default=0, description="Client messages of the last 3 days to clients the role may answer"
    )


class CalendarEntryOut(Schema):
    kind: str = Field(description="availability, blocked, or appointment")
    id: str
    start_at: str
    end_at: str
    continues_before: bool = Field(description="Started on an earlier day")
    continues_after: bool = Field(description="Ends on a later day")
    editable: bool = Field(description="A window or blocked time that has not started yet")
    status: str = Field(default="", description="Appointment status")
    client_name: str = ""
    service_names: list[str] = Field(default_factory=list)
    has_conflict: bool = False
    reason: str = Field(default="", description="Blocked-time reason")


class CalendarDayOut(Schema):
    date: str
    is_today: bool
    entries: list[CalendarEntryOut]


class CalendarOut(Schema):
    view: str
    focus_date: str
    period_start: str
    period_end: str
    previous_date: str
    next_date: str
    today_date: str
    master_id: str = Field(default="", description="The calendar shown (a salon master)")
    master_name: str = ""
    can_edit_hours: bool = Field(
        default=True, description="The signed-in person may change this calendar's working hours"
    )
    days: list[CalendarDayOut]


# Appointments --------------------------------------------------------------------


class MasterAppointmentOut(Schema):
    id: str
    status: str
    start_at: str
    end_at: str
    client_name: str
    service_names: list[str]
    total_amount: int
    currency: str
    is_near_fit: bool
    master_id: str = Field(default="", description="The salon master of the booking")
    master_name: str = ""


class MasterAppointmentPageOut(Schema):
    items: list[MasterAppointmentOut]
    page: int
    total_pages: int
    total_items: int


class MasterClientOut(Schema):
    name: str
    phone: str
    telegram_username: str
    has_telegram: bool
    reachable: bool = Field(description="The bot can message this client")


class EditableLineOut(AppointmentLineOut):
    service_id: str | None = Field(description="Catalog service, or null for a custom line")
    description: str


class PenaltyOfferOut(Schema):
    reason: str = Field(description="no_show, late_arrival, or late_cancel")
    amount: int
    currency: str
    threshold_minutes: int | None = Field(
        default=None,
        description="Late arrival: minutes late from which the penalty applies",
    )


class PenaltyOut(Schema):
    id: str
    reason: str
    status: str
    amount: int
    currency: str


class MasterActionsOut(Schema):
    status_targets: list[str]
    correction_targets: list[str]
    can_propose_time: bool
    can_propose_changes: bool
    can_change_directly: bool
    can_edit_private_note: bool
    can_move_master: bool = Field(
        default=False, description="Salon: the booking can go to another master (move-masters)"
    )
    penalty_offers: list[PenaltyOfferOut]
    applied_penalty_amount: int = Field(description="Active debts added to this appointment")
    applicable_debts: list[PenaltyOut]
    debts_fingerprint: str = Field(description="Send back with POST debts")
    outdated_penalties: list[PenaltyOut] = Field(
        description="Penalties the corrected status no longer supports; can be waived",
    )


class ActivityOut(Schema):
    at: str
    title: str = Field(description="What happened, in the Mini App language")
    actor: str = Field(description="Who did it: a name, Client, or System")
    reason: str = ""


class FailedNotificationOut(Schema):
    id: str
    type: str
    title: str = Field(description="The kind of message, in the Mini App language")
    reason: str = Field(
        description="blocked, deactivated, chat_not_found, rate_limited, temporary, "
        "bot_error or telegram_error"
    )
    failed_at: str
    client_id: str | None = None
    client_name: str = ""
    appointment_id: str | None = None
    appointment_start_at: str | None = None
    can_resend: bool


class FailedNotificationsOut(Schema):
    items: list[FailedNotificationOut]


class MasterAppointmentDetailOut(Schema):
    id: str
    status: str
    start_at: str
    end_at: str
    is_near_fit: bool
    master_id: str = Field(default="", description="The salon master of the booking")
    master_name: str = ""
    client: MasterClientOut
    lines: list[EditableLineOut]
    service_total_amount: int
    penalties_total_amount: int
    total_amount: int
    currency: str
    comment: str
    private_note: str
    client_visible_reason: str
    actions: MasterActionsOut
    master_proposal: ProposalOut | None = None
    client_request: ProposalOut | None = None
    failed_notifications: list[FailedNotificationOut] = Field(
        default_factory=list, description="Messages to the client that did not arrive"
    )
    activity: list[ActivityOut] = Field(
        default_factory=list, description="Recent history of the booking, newest first"
    )


class MoveMasterOptionOut(Schema):
    id: str
    name: str


class MoveMastersOut(Schema):
    masters: list[MoveMasterOptionOut]
    blocked: str = Field(
        default="",
        description="Why nobody is offered: not_movable, pending_proposal or no_free_master",
    )


class MoveMasterIn(Schema):
    master_id: str
    reason: str = Field(default="", max_length=500, description="Activity log only")


class StatusIn(Schema):
    target: str
    reason: str = Field(default="", max_length=1000, description="Shown to the client")


class CorrectStatusIn(Schema):
    target: str
    reason: str = Field(min_length=1, max_length=500, description="Internal audit reason")
    client_message: str = Field(default="", max_length=1000)


class NoteIn(Schema):
    note: str = Field(default="", max_length=2000)


class ProposeTimesIn(Schema):
    start_ats: list[str] = Field(min_length=1, max_length=5)


class ChangeLineIn(Schema):
    service_id: str | None = None
    name: str = Field(default="", max_length=255, description="Required for a custom line")
    description: str = Field(default="", max_length=1000)
    price_amount: int = Field(ge=0)
    duration_minutes: int = Field(gt=0)


class ChangeIn(Schema):
    lines: list[ChangeLineIn] = Field(min_length=1, max_length=10)
    comment: str = Field(default="", max_length=1000)
    message: str = Field(
        default="",
        max_length=1000,
        description="Note to the client with a proposal, or the reason of a direct change",
    )


class ChangeOut(Schema):
    appointment: MasterAppointmentDetailOut
    proposed: bool = Field(description="True: the client must accept; false: saved directly")


class PenaltyIn(Schema):
    reason: str
    late_by_minutes: int | None = Field(default=None, gt=0, le=24 * 60)
    note: str = Field(default="", max_length=500)


class DebtsIn(Schema):
    fingerprint: str = Field(min_length=1, max_length=64)


class MasterServiceOut(Schema):
    id: str
    category_name: str
    name: str
    description: str
    price_amount: int
    currency: str
    duration_minutes: int


# Schedule ------------------------------------------------------------------------


class ScheduleIntervalIn(Schema):
    date: str = Field(description="Partner-local date, YYYY-MM-DD")
    start_time: str = Field(description="Partner-local time, HH:MM")
    end_time: str = Field(description="Partner-local time, HH:MM, after start_time")


class WindowUpdateIn(ScheduleIntervalIn):
    confirm_conflicts: bool = Field(
        default=False,
        description="Save although confirmed appointments end up outside availability",
    )


class BlockedTimeIn(ScheduleIntervalIn):
    reason: str = Field(default="", max_length=500)


class TemplateWindowOut(Schema):
    weekday: int = Field(description="0 is Monday")
    start_time: str
    end_time: str


class TemplateOut(Schema):
    id: str
    name: str
    windows: list[TemplateWindowOut]


class TemplateApplyIn(Schema):
    start_date: str
    end_date: str


class TemplateApplyOut(Schema):
    created_count: int


class CopyIn(Schema):
    scope: str = Field(description="day or week")
    source_date: str = Field(description="The day, or any day of the source week")
    target_date: str = Field(description="The day, or any day of the target week")


class CopyOut(Schema):
    availability_created: int
    blocked_created: int
    skipped_existing: int


class ConflictOut(Schema):
    appointment: MasterAppointmentOut
    reasons: list[str] = Field(description="outside_availability, blocked_time, inactive_resource")
    kept: bool = Field(description="The master chose to keep it as is")


class ConflictSelectionIn(Schema):
    appointment_ids: list[str] = Field(min_length=1, max_length=100)


class ConflictActionOut(Schema):
    count: int
    skipped_without_telegram_count: int = 0


# New booking by staff ---------------------------------------------------------------


class NewBookingServiceOut(Schema):
    id: str
    name: str
    category_name: str
    price_amount: int = Field(description="This master's price")
    duration_minutes: int = Field(description="This master's duration")
    currency: str


class NewBookingOptionsOut(Schema):
    masters: list[MoveMasterOptionOut] = Field(description="Calendars the role manages")
    master_id: str
    services: list[NewBookingServiceOut]
    can_pick_client: bool = Field(description="The role sees client cards to choose from")


class NewBookingIn(Schema):
    master_id: str
    date: str = Field(description="Partner-local date, YYYY-MM-DD")
    time: str = Field(description="Partner-local time, HH:MM")
    service_ids: list[str] = Field(min_length=1, max_length=20)
    client_id: str | None = None
    new_client_name: str = Field(default="", max_length=255)
    new_client_phone: str = Field(default="", max_length=32)
    client_comment: str = Field(default="", max_length=1000)
    private_note: str = Field(default="", max_length=4000)


# Conversations with clients -------------------------------------------------------


class ConversationMessageOut(Schema):
    id: str
    direction: str = Field(description="client_to_master or master_to_client")
    text: str
    created_at: str
    delivery_status: str
    author_name: str = Field(default="", description="Who on the team wrote it")


class ConversationThreadRowOut(Schema):
    client_id: str
    client_name: str
    last_text: str
    last_direction: str
    last_at: str


class ConversationPageOut(Schema):
    items: list[ConversationThreadRowOut]
    page: int
    has_next: bool


class ConversationOut(Schema):
    client_id: str
    client_name: str
    can_reply: bool = Field(description="The client has Telegram and the bot can reach them")
    messages: list[ConversationMessageOut]


class ConversationIn(Schema):
    text: str = Field(min_length=1, max_length=3500)
