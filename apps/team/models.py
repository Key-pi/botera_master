from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from core.database.models import PartnerBoundModel


class Role(PartnerBoundModel):
    """A named set of permissions the owner gives to team members (``team.permissions``)."""

    name = models.CharField(_("name"), max_length=64)
    # "administrator" or "master" for the roles every salon starts with; empty for own roles.
    preset = models.CharField(_("preset"), max_length=32, blank=True, default="")
    # {permission code: "own" | "all"}; validated by ``team.permissions.normalize_grants``.
    permissions = models.JSONField(_("permissions"), default=dict, blank=True)
    sort_order = models.PositiveIntegerField(_("order"), default=0)

    class Meta:
        verbose_name = _("team role")
        verbose_name_plural = _("team roles")
        ordering = ["partner", "sort_order", "name"]
        constraints = [
            models.UniqueConstraint(fields=["partner", "name"], name="team_unique_role_name"),
            models.UniqueConstraint(
                fields=["partner", "preset"],
                condition=~Q(preset=""),
                name="team_unique_preset_role",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class TeamMember(PartnerBoundModel):
    """A person who works for the partner in the bot and the Mini App under a role.

    A member may have an own calendar (a master's ``BookingResource``) or none (a front desk).
    ``user`` is a platform user without admin access: the actor for the audit trail.
    The member joins through a signed invitation opened in the partner's bot.
    """

    name = models.CharField(_("name"), max_length=120)
    role = models.ForeignKey(
        Role, on_delete=models.PROTECT, related_name="members", verbose_name=_("role")
    )
    booking_resource = models.ForeignKey(
        "schedule.BookingResource",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="team_members",
        verbose_name=_("own calendar"),
    )
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="team_member",
        verbose_name=_("user"),
    )
    telegram_identity = models.ForeignKey(
        "clients.TelegramIdentity",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="team_memberships",
        verbose_name=_("Telegram identity"),
    )
    linked_at = models.DateTimeField(_("joined in Telegram at"), null=True, blank=True)
    invite_nonce_fingerprint = models.CharField(
        _("invitation fingerprint"), max_length=64, blank=True, default=""
    )
    invite_expires_at = models.DateTimeField(_("invitation expires at"), null=True, blank=True)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("team member")
        verbose_name_plural = _("team members")
        ordering = ["partner", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["booking_resource"],
                condition=Q(booking_resource__isnull=False, is_active=True),
                name="team_one_active_member_per_calendar",
            ),
            models.UniqueConstraint(
                fields=["partner", "telegram_identity"],
                condition=Q(telegram_identity__isnull=False),
                name="team_unique_member_telegram_identity",
            ),
        ]
        indexes = [
            models.Index(fields=["partner", "is_active"]),
            models.Index(fields=["invite_nonce_fingerprint"]),
        ]

    def __str__(self) -> str:
        return self.name
