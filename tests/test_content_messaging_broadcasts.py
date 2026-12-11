from datetime import timedelta
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import AuditEvent
from apps.bot.content import SYSTEM_TEMPLATE_DEFINITION_BY_KEY, SYSTEM_TEMPLATE_DEFINITIONS
from apps.bot.models import PartnerTemplateOverride, SystemTemplate
from apps.bot.services import (
    render_content_template,
    reset_partner_template_override,
    seed_system_templates,
    set_partner_template_override,
)
from apps.broadcasts.models import BroadcastCampaign, BroadcastRecipient
from apps.broadcasts.services import (
    BroadcastDeliveryResult,
    create_broadcast_campaign,
    dispatch_broadcast_recipient,
    queue_broadcast_campaign,
)
from apps.clients.services import (
    create_manual_client_profile,
    mark_client_unreachable,
    resolve_client_profile_for_telegram_identity,
    set_marketing_opt_out,
    upsert_telegram_identity,
)
from apps.messaging.models import ConversationMessage
from apps.messaging.services import (
    MAX_CONVERSATION_MESSAGE_LENGTH,
    create_master_reply_to_client,
    dispatch_conversation_message,
)
from apps.notifications.models import DeliveryAttempt
from apps.notifications.services import DeliveryResult
from apps.partners.services import create_partner_with_owner


@pytest.fixture
def content_context():
    superuser = User.objects.create_superuser(username="root", password="secret")
    created = create_partner_with_owner(
        actor=superuser,
        partner_name="Content Partner",
        owner_username="content-owner",
        owner_password="secret",
    )
    return created


@pytest.fixture
def communication_context(content_context):
    created = content_context
    active_identity = upsert_telegram_identity(telegram_user_id=1001, username="active")
    opted_identity = upsert_telegram_identity(telegram_user_id=1002, username="opted")
    blocked_identity = upsert_telegram_identity(telegram_user_id=1003, username="blocked")
    active_client = resolve_client_profile_for_telegram_identity(
        partner=created.partner,
        telegram_identity=active_identity,
    )
    opted_client = resolve_client_profile_for_telegram_identity(
        partner=created.partner,
        telegram_identity=opted_identity,
    )
    blocked_client = resolve_client_profile_for_telegram_identity(
        partner=created.partner,
        telegram_identity=blocked_identity,
    )
    manual_client = create_manual_client_profile(
        actor=created.owner,
        partner=created.partner,
        name="Manual",
        phone="+380501111111",
    )
    set_marketing_opt_out(client_profile=opted_client, opt_out=True)
    mark_client_unreachable(client_profile=blocked_client, failure_code="bot_blocked")
    return {
        "partner": created.partner,
        "owner": created.owner,
        "active_client": active_client,
        "opted_client": opted_client,
        "blocked_client": blocked_client,
        "manual_client": manual_client,
    }


@pytest.mark.django_db
def test_content_template_override_validation_and_language_fallback(content_context):
    created = content_context
    seed_system_templates()

    assert SystemTemplate.objects.filter(key="start.welcome", language="uk").exists()
    required_field_template = SystemTemplate.objects.get(
        key="profile.missing_fields_prompt",
        language="en",
    )
    generic_error_template = SystemTemplate.objects.get(key="error.generic", language="en")
    final_confirm_template = SystemTemplate.objects.get(
        key="booking.final_confirm",
        language="en",
    )
    master_request_template = SystemTemplate.objects.get(
        key="master.booking_request",
        language="en",
    )
    master_action_template = SystemTemplate.objects.get(
        key="master.booking_request_confirmed",
        language="en",
    )
    master_auto_confirm_template = SystemTemplate.objects.get(
        key="master.client_booked_appointment",
        language="en",
    )
    completed_template = SystemTemplate.objects.get(
        key="appointment.completed",
        language="en",
    )
    no_show_template = SystemTemplate.objects.get(
        key="appointment.no_show",
        language="en",
    )
    marketing_preferences_template = SystemTemplate.objects.get(
        key="profile.marketing_preferences",
        language="en",
    )
    profile_edit_template = SystemTemplate.objects.get(
        key="profile.edit_data",
        language="en",
    )
    penalty_payment_template = SystemTemplate.objects.get(
        key="master.workspace_penalty_payment_confirm",
        language="en",
    )
    private_note_template = SystemTemplate.objects.get(
        key="master.workspace_private_note_prompt",
        language="en",
    )
    assert required_field_template.editable is True
    assert required_field_template.placeholder_allowlist == ["missing_fields"]
    assert generic_error_template.editable is False
    assert "comment" in final_confirm_template.placeholder_allowlist
    assert master_request_template.editable is True
    assert "fit_note" in master_request_template.placeholder_allowlist
    assert master_action_template.editable is False
    assert master_auto_confirm_template.editable is True
    assert "comment" in master_auto_confirm_template.placeholder_allowlist
    assert completed_template.editable is True
    assert no_show_template.editable is True
    assert marketing_preferences_template.editable is False
    assert marketing_preferences_template.placeholder_allowlist == ["marketing_status"]
    assert profile_edit_template.editable is False
    assert profile_edit_template.placeholder_allowlist == ["name", "phone", "extra_text"]
    assert penalty_payment_template.editable is False
    assert penalty_payment_template.placeholder_allowlist == [
        "client_name",
        "penalty_count",
        "penalty_amount",
        "currency",
    ]
    assert private_note_template.editable is False
    assert private_note_template.placeholder_allowlist == [
        "client_name",
        "current_note",
        "max_length",
    ]

    override = set_partner_template_override(
        actor=created.owner,
        partner=created.partner,
        key="start.welcome",
        language="uk",
        body="Привіт, {partner_name}!",
    )
    rendered_uk = render_content_template(
        partner=created.partner,
        key="start.welcome",
        language="uk",
        context={"partner_name": "Nails"},
    )
    rendered_en = render_content_template(
        partner=created.partner,
        key="start.welcome",
        language="en",
        context={"partner_name": "Nails"},
    )

    assert override.body == "Привіт, {partner_name}!"
    assert rendered_uk.body == "Привіт, Nails!"
    assert rendered_uk.source == "partner_override"
    assert rendered_en.body == "Welcome to Nails."
    assert rendered_en.source == "system_default"

    with pytest.raises(ValidationError):
        set_partner_template_override(
            actor=created.owner,
            partner=created.partner,
            key="start.welcome",
            language="uk",
            body="Bad {unknown}",
        )

    with pytest.raises(ValidationError):
        set_partner_template_override(
            actor=created.owner,
            partner=created.partner,
            key="error.slot_taken",
            language="uk",
            body="custom",
        )

    reset_partner_template_override(
        actor=created.owner,
        partner=created.partner,
        key="start.welcome",
        language="uk",
    )

    assert not PartnerTemplateOverride.objects.filter(id=override.id).exists()


@pytest.mark.django_db
def test_system_template_sync_command_is_idempotent_and_preserves_partner_overrides(
    content_context,
):
    created = content_context
    seed_system_templates()
    system_template = SystemTemplate.objects.get(key="start.welcome", language="uk")
    system_template.body = "Stale system default"
    system_template.save(update_fields=["body", "updated_at"])
    override = PartnerTemplateOverride.objects.create(
        partner=created.partner,
        key="start.welcome",
        language="uk",
        body="Партнерський текст {partner_name}",
        is_active=True,
    )
    output = StringIO()

    call_command("sync_system_templates", stdout=output)
    call_command("sync_system_templates", stdout=output)

    system_template.refresh_from_db()
    override.refresh_from_db()
    expected_count = sum(
        len(definition.translations) for definition in SYSTEM_TEMPLATE_DEFINITIONS
    )
    assert SystemTemplate.objects.count() == expected_count
    assert system_template.body == SYSTEM_TEMPLATE_DEFINITION_BY_KEY[
        "start.welcome"
    ].translations["uk"]
    assert override.body == "Партнерський текст {partner_name}"
    assert output.getvalue().count(
        f"Synchronized {expected_count} system template rows."
    ) == 2


@pytest.mark.django_db
def test_master_reply_terminal_failure_marks_client_unreachable(communication_context):
    context = communication_context
    message = create_master_reply_to_client(
        actor=context["owner"],
        client_profile=context["active_client"],
        text="Please contact me before the visit.",
    )

    def deliver(_message):
        return DeliveryResult(
            success=False,
            failure_code="bot_blocked",
            failure_message="Forbidden: bot was blocked by the user",
            terminal=True,
        )

    status = dispatch_conversation_message(message=message, deliver=deliver)
    message.refresh_from_db()
    context["active_client"].refresh_from_db()

    assert status == ConversationMessage.DeliveryStatus.FAILED
    assert message.delivery_status == ConversationMessage.DeliveryStatus.FAILED
    assert context["active_client"].bot_unreachable is True
    assert DeliveryAttempt.objects.filter(conversation_message=message).count() == 1
    audit = AuditEvent.objects.get(target_id=str(message.id))
    assert audit.event_type == "messaging.message_created"
    assert message.text not in audit.message
    assert message.text not in str(audit.payload_masked)


@pytest.mark.django_db
def test_conversation_message_rejects_text_over_telegram_safe_limit(communication_context):
    context = communication_context

    with pytest.raises(ValidationError, match="must not exceed"):
        create_master_reply_to_client(
            actor=context["owner"],
            client_profile=context["active_client"],
            text="x" * (MAX_CONVERSATION_MESSAGE_LENGTH + 1),
        )

    assert ConversationMessage.objects.count() == 0


@pytest.mark.django_db
def test_broadcast_queue_excludes_opted_out_unreachable_and_manual_clients(
    communication_context,
):
    context = communication_context
    campaign = create_broadcast_campaign(
        actor=context["owner"],
        partner=context["partner"],
        text="Promo for this week",
        buttons=[{"type": "book", "label": "Book"}],
    )

    queued = queue_broadcast_campaign(actor=context["owner"], campaign=campaign)

    recipients = list(BroadcastRecipient.objects.filter(campaign=queued))
    assert queued.status == BroadcastCampaign.Status.QUEUED
    assert len(recipients) == 1
    assert recipients[0].client_profile == context["active_client"]


@pytest.mark.django_db
def test_broadcast_dispatch_success_and_skip_after_opt_out(communication_context):
    context = communication_context
    first_campaign = queue_broadcast_campaign(
        actor=context["owner"],
        campaign=create_broadcast_campaign(
            actor=context["owner"],
            partner=context["partner"],
            text="Today only",
        ),
        now=timezone.now() - timedelta(minutes=1),
    )
    first_recipient = BroadcastRecipient.objects.get(campaign=first_campaign)

    def deliver_success(_recipient):
        return BroadcastDeliveryResult(success=True)

    sent_status = dispatch_broadcast_recipient(
        recipient=first_recipient,
        deliver=deliver_success,
    )
    first_campaign.refresh_from_db()
    first_recipient.refresh_from_db()

    assert sent_status == BroadcastRecipient.Status.SENT
    assert first_recipient.status == BroadcastRecipient.Status.SENT
    assert first_campaign.status == BroadcastCampaign.Status.COMPLETED
    assert first_campaign.sent_count == 1

    second_campaign = queue_broadcast_campaign(
        actor=context["owner"],
        campaign=create_broadcast_campaign(
            actor=context["owner"],
            partner=context["partner"],
            text="Later message",
        ),
    )
    second_recipient = BroadcastRecipient.objects.get(campaign=second_campaign)
    set_marketing_opt_out(client_profile=context["active_client"], opt_out=True)

    skipped_status = dispatch_broadcast_recipient(
        recipient=second_recipient,
        deliver=deliver_success,
    )
    second_campaign.refresh_from_db()
    second_recipient.refresh_from_db()

    assert skipped_status == BroadcastRecipient.Status.SKIPPED
    assert second_recipient.status == BroadcastRecipient.Status.SKIPPED
    assert second_campaign.status == BroadcastCampaign.Status.COMPLETED
    assert second_campaign.skipped_count == 1


@pytest.mark.django_db
def test_seed_drops_retired_system_templates_but_keeps_partner_overrides(content_context):
    created = content_context
    SystemTemplate.objects.create(
        key="messaging.contact_master_prompt",
        language="uk",
        body="retired",
        content_type="message",
        editable=True,
    )
    PartnerTemplateOverride.objects.create(
        partner=created.partner,
        key="messaging.contact_master_prompt",
        language="uk",
        body="partner text",
    )

    seed_system_templates()

    assert not SystemTemplate.objects.filter(key="messaging.contact_master_prompt").exists()
    assert PartnerTemplateOverride.objects.filter(
        partner=created.partner,
        key="messaging.contact_master_prompt",
    ).exists()
    assert SystemTemplate.objects.filter(key="common.back", language="ru").exists()


def test_common_labels_come_from_system_only_registry_keys():
    from apps.bot.content import (
        COMMON_LABEL_KEYS,
        SYSTEM_TEMPLATE_DEFINITION_BY_KEY,
        common_label,
        system_text,
    )

    for key in COMMON_LABEL_KEYS.values():
        assert SYSTEM_TEMPLATE_DEFINITION_BY_KEY[key].editable is False
    assert common_label("back", "en") == "Back"
    assert common_label("cancel", "ru") == "Отменить"
    assert common_label("not-common", "uk") is None
    assert system_text("error.generic", "de").startswith("Щось пішло не так")
    with pytest.raises(ValueError):
        system_text("start.welcome", "uk")


def test_every_registry_key_is_rendered_by_the_bot():
    import pathlib

    from apps.bot.content import (
        COMMON_LABEL_KEYS,
        SYSTEM_TEMPLATE_DEFINITION_BY_KEY,
        SYSTEM_TEMPLATE_DEFINITIONS,
    )
    from apps.bot.menus import MENU_ITEMS

    root = pathlib.Path(__file__).resolve().parent.parent / "apps"
    code = "".join(
        path.read_text()
        for path in root.rglob("*.py")
        if "migrations" not in path.parts
        and not path.name == "content.py"
        and not (path.parent.name == "bot" and path.name == "views.py")
    )
    # Adapter label names reach common.* keys through COMMON_LABEL_KEYS, and menu buttons
    # reach menu.<menu>.<item> through menus.menu_label (the app button has its own keys).
    menu_keys = {
        f"menu.{menu}.{item}"
        for menu, items in MENU_ITEMS.items()
        for item in items
        if item != "open_app"
    }
    assert menu_keys <= set(SYSTEM_TEMPLATE_DEFINITION_BY_KEY)
    used_through_labels = set(COMMON_LABEL_KEYS.values()) | menu_keys
    unused = [
        definition.key
        for definition in SYSTEM_TEMPLATE_DEFINITIONS
        if f'"{definition.key}"' not in code and definition.key not in used_through_labels
    ]
    assert unused == [], f"registry keys never rendered: {unused}"


@pytest.mark.django_db
def test_broadcast_pacing_is_per_partner_bot(content_context):
    from datetime import timedelta

    from django.utils import timezone

    from apps.accounts.models import User
    from apps.bot.models import BotInstance
    from apps.broadcasts.models import BroadcastCampaign, BroadcastRecipient
    from apps.broadcasts.services import (
        BroadcastDeliveryResult,
        dispatch_due_broadcast_recipients,
    )
    from apps.clients.services import (
        resolve_client_profile_for_telegram_identity,
        upsert_telegram_identity,
    )
    from apps.partners.models import Partner
    from apps.partners.services import create_partner_with_owner

    first = content_context
    superuser = User.objects.filter(is_superuser=True).first() or User.objects.create_superuser(
        username="pacing-root",
        password="secret",
    )
    second = create_partner_with_owner(
        actor=superuser,
        partner_name="Second Pacing Partner",
        owner_username="second-pacing-owner",
        owner_password="secret",
    )
    now = timezone.now()
    for index, created in enumerate((first, second)):
        Partner.objects.filter(id=created.partner.id).update(status=Partner.Status.ACTIVE)
        BotInstance.objects.update_or_create(
            partner=created.partner,
            defaults={"status": BotInstance.Status.ACTIVE},
        )
        campaign = BroadcastCampaign.objects.create(
            partner=created.partner,
            text="Hello",
            status=BroadcastCampaign.Status.QUEUED,
            queued_count=2,
        )
        for client_index in range(2):
            profile = resolve_client_profile_for_telegram_identity(
                partner=created.partner,
                telegram_identity=upsert_telegram_identity(
                    telegram_user_id=990000 + index * 10 + client_index,
                    username=f"pace-{index}-{client_index}",
                ),
            )
            BroadcastRecipient.objects.create(
                partner=created.partner,
                campaign=campaign,
                client_profile=profile,
                next_attempt_at=now - timedelta(seconds=1),
            )
    delivered = []

    def deliver(recipient):
        delivered.append(recipient.partner_id)
        return BroadcastDeliveryResult(success=True)

    dispatch_due_broadcast_recipients(deliver=deliver, now=now)
    assert sorted(delivered) == sorted([first.partner.id, second.partner.id])

    dispatch_due_broadcast_recipients(deliver=deliver, now=now + timedelta(milliseconds=200))
    assert len(delivered) == 2

    dispatch_due_broadcast_recipients(deliver=deliver, now=now + timedelta(seconds=1))
    assert len(delivered) == 4
