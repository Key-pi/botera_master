from datetime import timedelta

import pytest
from django.contrib.messages import get_messages
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.selectors import platform_health_snapshot
from apps.bot.models import BotInstance
from apps.bot.selectors import partner_delivery_allowed
from apps.broadcasts.models import BroadcastCampaign, BroadcastRecipient
from apps.broadcasts.selectors import due_broadcast_recipients
from apps.catalog.models import ServiceCategory
from apps.catalog.services import create_service_category
from apps.clients.services import (
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from apps.messaging.models import ConversationMessage
from apps.messaging.selectors import queued_conversation_messages
from apps.notifications.models import ScheduledNotification
from apps.notifications.selectors import due_notifications
from apps.notifications.services import DeliveryResult, dispatch_notification
from apps.partners.models import Partner
from apps.partners.services import create_partner_with_owner


@pytest.fixture
def hold_context():
    superuser = User.objects.create_superuser(username="hold-root", password="secret")
    created = create_partner_with_owner(
        actor=superuser,
        partner_name="Hold Partner",
        owner_username="hold-owner",
        owner_password="secret",
    )
    Partner.objects.filter(id=created.partner.id).update(status=Partner.Status.ACTIVE)
    bot = BotInstance.objects.create(partner=created.partner, status=BotInstance.Status.ACTIVE)
    created.partner.refresh_from_db()
    client_profile = resolve_client_profile_for_telegram_identity(
        partner=created.partner,
        telegram_identity=upsert_telegram_identity(telegram_user_id=771001, username="held"),
    )
    now = timezone.now()
    notification = ScheduledNotification.objects.create(
        partner=created.partner,
        type=ScheduledNotification.Type.MASTER_MORNING_DIGEST,
        due_at=now - timedelta(minutes=1),
        idempotency_key="hold:digest",
    )
    campaign = BroadcastCampaign.objects.create(
        partner=created.partner,
        text="Hello",
        status=BroadcastCampaign.Status.SENDING,
        queued_count=1,
    )
    recipient = BroadcastRecipient.objects.create(
        partner=created.partner,
        campaign=campaign,
        client_profile=client_profile,
        next_attempt_at=now - timedelta(seconds=1),
    )
    message = ConversationMessage.objects.create(
        partner=created.partner,
        client_profile=client_profile,
        direction=ConversationMessage.Direction.CLIENT_TO_MASTER,
        text="Question",
    )
    return {
        "superuser": superuser,
        "created": created,
        "bot": bot,
        "notification": notification,
        "recipient": recipient,
        "message": message,
    }


def _queued_ids(context):
    return (
        set(due_notifications().values_list("id", flat=True)),
        set(due_broadcast_recipients().values_list("id", flat=True)),
        set(queued_conversation_messages().values_list("id", flat=True)),
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("partner_status", "bot_status"),
    [
        (Partner.Status.ACTIVE, BotInstance.Status.PAUSED),
        (Partner.Status.ACTIVE, BotInstance.Status.ERROR),
        (Partner.Status.ACTIVE, BotInstance.Status.SUSPENDED),
        (Partner.Status.SUSPENDED, BotInstance.Status.ACTIVE),
        (Partner.Status.ARCHIVED, BotInstance.Status.ACTIVE),
    ],
)
def test_stopped_partner_or_bot_holds_all_outbound_delivery(
    hold_context,
    partner_status,
    bot_status,
):
    context = hold_context
    partner = context["created"].partner
    Partner.objects.filter(id=partner.id).update(status=partner_status)
    BotInstance.objects.filter(id=context["bot"].id).update(status=bot_status)

    assert _queued_ids(context) == (set(), set(), set())
    assert partner_delivery_allowed(partner) is False

    Partner.objects.filter(id=partner.id).update(status=Partner.Status.ACTIVE)
    BotInstance.objects.filter(id=context["bot"].id).update(status=BotInstance.Status.ACTIVE)

    assert _queued_ids(context) == (
        {context["notification"].id},
        {context["recipient"].id},
        {context["message"].id},
    )
    assert partner_delivery_allowed(partner) is True
    context["notification"].refresh_from_db()
    assert context["notification"].status == ScheduledNotification.Status.QUEUED


@pytest.mark.django_db
def test_held_work_does_not_raise_platform_lag_or_stall_alarms(hold_context):
    context = hold_context
    now = timezone.now()
    ScheduledNotification.objects.filter(id=context["notification"].id).update(
        due_at=now - timedelta(hours=2),
    )
    BroadcastCampaign.objects.filter(id=context["recipient"].campaign_id).update(
        updated_at=now - timedelta(hours=2),
    )
    BotInstance.objects.filter(id=context["bot"].id).update(status=BotInstance.Status.PAUSED)

    checks = {check.key: check for check in platform_health_snapshot(now=now).checks}

    assert checks["notification_lag"].summary == "No overdue queued notifications."
    assert checks["broadcast_progress"].summary == "No active broadcasts."


@pytest.mark.django_db
def test_morning_digest_held_past_its_day_is_skipped(hold_context):
    notification = hold_context["notification"]
    ScheduledNotification.objects.filter(id=notification.id).update(
        due_at=timezone.now() - timedelta(hours=13),
    )
    notification.refresh_from_db()

    status = dispatch_notification(
        notification=notification,
        deliver=lambda _notification: pytest.fail("an old digest must not be delivered"),
    )

    assert status == ScheduledNotification.Status.SKIPPED


@pytest.mark.django_db
def test_digest_delayed_a_little_is_still_delivered(hold_context):
    status = dispatch_notification(
        notification=hold_context["notification"],
        deliver=lambda _notification: DeliveryResult(success=True),
    )

    assert status == ScheduledNotification.Status.SENT


@pytest.fixture
def suspended_owner_context(client):
    superuser = User.objects.create_superuser(username="suspend-root", password="secret")
    created = create_partner_with_owner(
        actor=superuser,
        partner_name="Suspended Studio",
        owner_username="suspended-owner",
        owner_password="secret",
    )
    category = create_service_category(actor=created.owner, partner=created.partner, name="Nails")
    Partner.objects.filter(id=created.partner.id).update(status=Partner.Status.SUSPENDED)
    created.partner.refresh_from_db()
    created.owner.refresh_from_db()
    client.force_login(created.owner)
    return {"client": client, "superuser": superuser, "created": created, "category": category}


@pytest.mark.django_db
def test_suspended_partner_owner_services_refuse_writes(suspended_owner_context):
    created = suspended_owner_context["created"]

    with pytest.raises(PermissionDenied):
        create_service_category(actor=created.owner, partner=created.partner, name="Brows")

    category = create_service_category(
        actor=suspended_owner_context["superuser"],
        partner=created.partner,
        name="Brows",
    )
    assert category.partner_id == created.partner.id


@pytest.mark.django_db
def test_suspended_partner_owner_admin_is_view_only(suspended_owner_context):
    client = suspended_owner_context["client"]
    category = suspended_owner_context["category"]
    change_url = reverse("admin:catalog_servicecategory_change", args=[category.id])

    changelist = client.get(reverse("admin:catalog_servicecategory_changelist"))
    change_view = client.get(change_url)
    add_view = client.get(reverse("admin:catalog_servicecategory_add"))
    post = client.post(change_url, {"name": "Renamed", "sort_order": 0, "is_active": "on"})

    assert changelist.status_code == 200
    assert "This partner is suspended by the platform" in changelist.content.decode()
    assert change_view.status_code == 200
    assert change_view.context["has_change_permission"] is False
    assert add_view.status_code == 403
    assert post.status_code == 403
    category.refresh_from_db()
    assert category.name == "Nails"


@pytest.mark.django_db
def test_suspended_partner_owner_web_surfaces_refuse_posts(suspended_owner_context):
    client = suspended_owner_context["client"]
    partner = suspended_owner_context["created"].partner
    categories_before = ServiceCategory.objects.filter(partner=partner).count()

    calendar = client.post(
        f"{reverse('schedule:calendar')}?partner={partner.id}",
        {"form_action": "quick_create"},
    )
    workspace = client.post(
        f"{reverse('bot:workspace')}?partner={partner.id}&tab=settings",
        {"action": "save_partner_settings"},
    )

    assert calendar.status_code == 302
    assert workspace.status_code == 302
    texts = [str(message) for message in get_messages(calendar.wsgi_request)]
    assert any("suspended" in text for text in texts)
    assert ServiceCategory.objects.filter(partner=partner).count() == categories_before


@pytest.mark.django_db
def test_active_partner_owner_keeps_write_permissions(suspended_owner_context):
    created = suspended_owner_context["created"]
    Partner.objects.filter(id=created.partner.id).update(status=Partner.Status.ACTIVE)
    created.partner.refresh_from_db()
    owner = User.objects.get(id=created.owner.id)

    assert owner.has_perm("catalog.change_servicecategory") is True
    create_service_category(actor=owner, partner=created.partner, name="Lashes")
