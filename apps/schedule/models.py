from __future__ import annotations

import secrets
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.database.models import PartnerBoundModel

ALLOWED_SLOT_STEPS = (5, 10, 15, 20, 30, 60)
DEFAULT_SLOT_STEP_MINUTES = 15
DEFAULT_BOOKING_HORIZON_DAYS = 30
DEFAULT_NEAR_FIT_TOLERANCE_MINUTES = 10
DEFAULT_CANCELLATION_DEADLINE_HOURS = 6
MAX_BOOKING_HORIZON_DAYS = 365
MAX_NEAR_FIT_TOLERANCE_MINUTES = 30
MAX_CANCELLATION_DEADLINE_HOURS = 168
MAX_AVAILABILITY_WINDOW_LENGTH = timedelta(hours=24)
MAX_BLOCKED_TIME_LENGTH = timedelta(days=31)
MAX_ADVISORY_LOCK_KEY = 2_147_483_647
MAX_MASTER_SERVICE_DURATION_MINUTES = 24 * 60


def generate_advisory_lock_key() -> int:
    """Generate a positive int32 key for PostgreSQL two-argument advisory locks."""

    return secrets.randbelow(MAX_ADVISORY_LOCK_KEY) + 1


class BookingResource(PartnerBoundModel):
    """Calendar resource whose confirmed appointments must not overlap."""

    class ResourceType(models.TextChoices):
        SOLO_MASTER = "solo_master", _("Solo master")

    name = models.CharField(_("name"), max_length=255)
    type = models.CharField(
        _("type"),
        max_length=32,
        choices=ResourceType.choices,
        default=ResourceType.SOLO_MASTER,
    )
    is_default = models.BooleanField(_("default"), default=False)
    is_active = models.BooleanField(_("active"), default=True)
    sort_order = models.PositiveIntegerField(_("sort order"), default=0)
    # Salons: a resource is a master's calendar; clients see the name and this line.
    description = models.CharField(_("description"), max_length=500, blank=True)
    advisory_lock_key = models.PositiveIntegerField(
        _("advisory lock key"),
        unique=True,
        editable=False,
        default=generate_advisory_lock_key,
    )

    class Meta:
        verbose_name = _("booking resource")
        verbose_name_plural = _("booking resources")
        ordering = ["partner__name", "sort_order", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["partner"],
                condition=models.Q(is_default=True),
                name="schedule_unique_default_booking_resource",
            ),
        ]
        indexes = [
            models.Index(fields=["partner", "is_active", "sort_order"]),
            models.Index(fields=["partner", "is_default"]),
        ]

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs) -> None:
        if not self._state.adding:
            original = type(self).objects.only("advisory_lock_key").get(pk=self.pk)
            if original.advisory_lock_key != self.advisory_lock_key:
                raise ValidationError({"advisory_lock_key": "Advisory lock key is immutable."})
        super().save(*args, **kwargs)


class PartnerScheduleSettings(PartnerBoundModel):
    """Partner-controlled booking behavior owned by the schedule domain."""

    class ConfirmationMode(models.TextChoices):
        AUTO = "auto", _("Auto")
        MANUAL = "manual", _("Manual")

    class BookingFlow(models.TextChoices):
        SERVICE_FIRST = "service_first", _("Service, then master")
        MASTER_FIRST = "master_first", _("Master, then services")

    partner = models.OneToOneField(
        "partners.Partner",
        on_delete=models.CASCADE,
        related_name="schedule_settings",
        verbose_name=_("partner"),
    )
    confirmation_mode = models.CharField(
        _("confirmation mode"),
        max_length=16,
        choices=ConfirmationMode.choices,
        blank=True,
    )
    slot_step_minutes = models.PositiveIntegerField(
        _("slot step in minutes"), default=DEFAULT_SLOT_STEP_MINUTES
    )
    booking_horizon_days = models.PositiveIntegerField(
        _("booking horizon in days"), default=DEFAULT_BOOKING_HORIZON_DAYS
    )
    near_fit_tolerance_minutes = models.PositiveIntegerField(
        _("near-fit tolerance in minutes"),
        default=DEFAULT_NEAR_FIT_TOLERANCE_MINUTES,
    )
    cancellation_deadline_hours = models.PositiveIntegerField(
        _("cancellation deadline in hours"),
        default=DEFAULT_CANCELLATION_DEADLINE_HOURS,
    )
    require_phone_for_booking = models.BooleanField(_("require phone for booking"), default=False)
    # Salons (SALONS_PLAN.md): the order a client picks in, and whether "any free master" is
    # offered. Without a second active master the client never chooses a master.
    booking_flow = models.CharField(
        _("booking order"),
        max_length=16,
        choices=BookingFlow.choices,
        default=BookingFlow.SERVICE_FIRST,
    )
    offer_any_master = models.BooleanField(_("offer any free master"), default=True)

    class Meta:
        verbose_name = _("partner schedule settings")
        verbose_name_plural = _("partner schedule settings")
        indexes = [
            models.Index(fields=["partner", "confirmation_mode"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(slot_step_minutes__in=ALLOWED_SLOT_STEPS),
                name="schedule_settings_slot_step_allowed",
            ),
            models.CheckConstraint(
                condition=models.Q(booking_horizon_days__gte=1)
                & models.Q(booking_horizon_days__lte=MAX_BOOKING_HORIZON_DAYS),
                name="schedule_settings_booking_horizon_bounds",
            ),
            models.CheckConstraint(
                condition=models.Q(near_fit_tolerance_minutes__gte=0)
                & models.Q(near_fit_tolerance_minutes__lte=MAX_NEAR_FIT_TOLERANCE_MINUTES),
                name="schedule_settings_near_fit_bounds",
            ),
            models.CheckConstraint(
                condition=models.Q(cancellation_deadline_hours__gte=0)
                & models.Q(cancellation_deadline_hours__lte=MAX_CANCELLATION_DEADLINE_HOURS),
                name="schedule_settings_cancel_deadline_bounds",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.partner} schedule settings"


class MasterService(PartnerBoundModel):
    """A master's terms for one catalog service (salons, SALONS_PLAN.md).

    Rows are exceptions: a master with no row for a service performs it at the catalog price
    and duration. ``is_offered`` false means the master does not perform it; an empty price
    or duration means the catalog value.
    """

    booking_resource = models.ForeignKey(
        BookingResource,
        on_delete=models.CASCADE,
        related_name="service_terms",
        verbose_name=_("master"),
    )
    service = models.ForeignKey(
        "catalog.Service",
        on_delete=models.CASCADE,
        related_name="master_terms",
        verbose_name=_("service"),
    )
    is_offered = models.BooleanField(_("performs this service"), default=True)
    price_amount = models.PositiveIntegerField(_("own price"), null=True, blank=True)
    duration_minutes = models.PositiveIntegerField(
        _("own duration in minutes"), null=True, blank=True
    )

    class Meta:
        verbose_name = _("master service")
        verbose_name_plural = _("master services")
        ordering = ["booking_resource__sort_order", "service__sort_order"]
        constraints = [
            models.UniqueConstraint(
                fields=["booking_resource", "service"],
                name="schedule_unique_master_service",
            ),
            models.CheckConstraint(
                condition=models.Q(duration_minutes__isnull=True)
                | (
                    models.Q(duration_minutes__gte=1)
                    & models.Q(duration_minutes__lte=MAX_MASTER_SERVICE_DURATION_MINUTES)
                ),
                name="schedule_master_service_duration_bounds",
            ),
        ]
        indexes = [
            models.Index(fields=["partner", "service"]),
        ]

    def __str__(self) -> str:
        return f"{self.booking_resource} - {self.service}"


class AvailabilityTemplate(PartnerBoundModel):
    """Reusable weekly availability pattern that can be applied into real windows."""

    name = models.CharField(_("name"), max_length=255)
    is_active = models.BooleanField(_("active"), default=True)
    sort_order = models.PositiveIntegerField(_("sort order"), default=0)

    class Meta:
        verbose_name = _("availability template")
        verbose_name_plural = _("availability templates")
        ordering = ["partner__name", "sort_order", "name"]
        indexes = [
            models.Index(fields=["partner", "is_active", "sort_order"]),
        ]

    def __str__(self) -> str:
        return self.name


class AvailabilityTemplateWindow(models.Model):
    """Weekly local-time window inside an availability template."""

    template = models.ForeignKey(
        "schedule.AvailabilityTemplate",
        on_delete=models.CASCADE,
        related_name="windows",
        verbose_name=_("template"),
    )
    weekday = models.PositiveSmallIntegerField(_("weekday"))
    start_time = models.TimeField(_("start time"))
    end_time = models.TimeField(_("end time"))

    class Meta:
        verbose_name = _("availability template window")
        verbose_name_plural = _("availability template windows")
        ordering = ["template__sort_order", "weekday", "start_time"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(weekday__gte=0) & models.Q(weekday__lte=6),
                name="schedule_template_window_weekday_bounds",
            ),
            models.CheckConstraint(
                condition=models.Q(start_time__lt=models.F("end_time")),
                name="schedule_template_window_start_before_end",
            ),
        ]
        indexes = [
            models.Index(fields=["template", "weekday", "start_time"]),
        ]

    def __str__(self) -> str:
        return f"{self.template} {self.weekday} {self.start_time}-{self.end_time}"


class AvailabilityWindow(PartnerBoundModel):
    """Concrete UTC interval where clients may see generated booking slots."""

    booking_resource = models.ForeignKey(
        "schedule.BookingResource",
        on_delete=models.CASCADE,
        related_name="availability_windows",
        verbose_name=_("booking resource"),
    )
    start_at = models.DateTimeField(_("start at"))
    end_at = models.DateTimeField(_("end at"))
    source_template = models.ForeignKey(
        "schedule.AvailabilityTemplate",
        on_delete=models.SET_NULL,
        related_name="generated_windows",
        null=True,
        blank=True,
        verbose_name=_("source template"),
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="created_availability_windows",
        null=True,
        blank=True,
        verbose_name=_("created by"),
    )

    class Meta:
        verbose_name = _("availability window")
        verbose_name_plural = _("availability windows")
        ordering = ["start_at", "end_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(start_at__lt=models.F("end_at")),
                name="schedule_availability_start_before_end",
            ),
        ]
        indexes = [
            models.Index(fields=["partner", "start_at"]),
            models.Index(fields=["partner", "end_at"]),
            models.Index(fields=["booking_resource", "start_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.booking_resource} {self.start_at} - {self.end_at}"


class BlockedTime(PartnerBoundModel):
    """Concrete UTC interval that removes otherwise available booking slots."""

    booking_resource = models.ForeignKey(
        "schedule.BookingResource",
        on_delete=models.CASCADE,
        related_name="blocked_times",
        verbose_name=_("booking resource"),
    )
    start_at = models.DateTimeField(_("start at"))
    end_at = models.DateTimeField(_("end at"))
    reason = models.TextField(_("reason"), blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="created_blocked_times",
        null=True,
        blank=True,
        verbose_name=_("created by"),
    )

    class Meta:
        verbose_name = _("blocked time")
        verbose_name_plural = _("blocked times")
        ordering = ["start_at", "end_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(start_at__lt=models.F("end_at")),
                name="schedule_blocked_time_start_before_end",
            ),
        ]
        indexes = [
            models.Index(fields=["partner", "start_at"]),
            models.Index(fields=["partner", "end_at"]),
            models.Index(fields=["booking_resource", "start_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.booking_resource} blocked {self.start_at} - {self.end_at}"


class ScheduleConflictAcknowledgement(PartnerBoundModel):
    """Partner decision to keep one appointment for one conflict fingerprint."""

    appointment = models.OneToOneField(
        "appointments.Appointment",
        on_delete=models.CASCADE,
        related_name="schedule_conflict_acknowledgement",
        verbose_name=_("appointment"),
    )
    fingerprint = models.CharField(_("fingerprint"), max_length=64)
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="acknowledged_schedule_conflicts",
        null=True,
        blank=True,
        verbose_name=_("acknowledged by"),
    )

    class Meta:
        verbose_name = _("schedule conflict acknowledgement")
        verbose_name_plural = _("schedule conflict acknowledgements")
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["partner", "updated_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.appointment} kept as is"
