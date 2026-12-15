# BoteraMaster Schema Draft

Status: approved data map, reconciled with the implemented Django models on
2026-11-14. The file keeps its historical name; the models and migrations in
`apps/*/models.py` are authoritative for exact field names and constraints.
Last updated: 2026-12-15.

This document captures the data shape and the business rules attached to it. Field names below
match the implemented models unless a section explicitly says otherwise. When code and this map
disagree, treat it as a defect in one of them and resolve it explicitly instead of silently
following either side.

## General Rules

- Production database target is PostgreSQL.
- Use UTC datetimes for stored timestamps and partner timezone only for display, scheduling rules, and local-time settings.
- Store money in minor units: `500.00 UAH` is stored as `50000`.
- Partner-owned business records carry `partner_id` directly unless there is a strong reason not to.
- Partner data isolation is a first-class invariant: a partner sees only records in their own area.
- Business history is preferred over destructive edits. Inactive/archived records stay visible in old appointments/history.
- Retention cleanup uses `retain_until` only for high-volume/low-value operational records, not core business history.
- Sensitive data must use shared masking/redaction helpers in logs and diagnostics.

## Partners, Accounts, Bot

### Partner

Represents the platform tenant. In user-facing client text this is usually "master"; internally and in platform/admin docs this is `partner`.

Key fields:
- `name`
- `status`: setup_required, active, suspended, archived
- `timezone`
- `default_language`: default `uk`, selectable `uk`, `ru`, `en`
- `created_at`, `updated_at`

Notes:
- `suspended` is platform-controlled.
- Partner can still access admin in limited mode when suspended to view/fix/pay.
- partner-level `paused` is not required in MVP; voluntary bot stop is represented by `BotInstance.status=paused`.

### Account

Admin/auth user account for platform and partner admin. Implemented as `accounts.User`
(`AbstractUser`, no extra fields) plus `accounts.PartnerMembership`.

Key fields:
- auth identity fields
- `is_superuser` for platform operators
- partner membership relation for owner access

### PartnerMembership

Links one admin account to one partner area.

Key fields:
- `user`
- `partner`
- `role`: `owner` (the only MVP role)
- `is_active`

Rules:
- unique `user + partner`.
- owner admin permissions come from one reviewed Django group
  (`apps/accounts/permissions.py`), synchronized by `sync_partner_owner_access`.

MVP partner role:
- one partner role: owner/master. The owner keeps the web admin; the salon's other people are
  team members with roles (`team.TeamMember`, below), not memberships.

### BookingResource

The resource whose calendar cannot have overlapping confirmed appointments.

Since salons phase 1 (2026-12-11, `SALONS_PLAN.md`, migration `schedule.0006`) a booking resource is a
master's calendar. Every partner has the default one (the salon's first master, named after the
partner); the owner adds more on the Masters page (`schedule.services.create_master`,
`update_master`; audit events `schedule.master_created`, `schedule.master_updated`). The default
master stays active, and a master with requested or confirmed bookings ahead cannot be switched
off.

Key fields:
- `partner`
- `name`
- `description`: up to 500 characters, shown to clients next to the name
- `type`
- `is_default`
- `is_active`
- `sort_order`: the salon's master order (0-9999)
- `advisory_lock_key`

Important invariant:
- confirmed appointments must not overlap for the same booking resource.

Notes:
- `advisory_lock_key` is an internal immutable integer key used only for PostgreSQL advisory locks.
- it must be unique across booking resources.
- it should not be shown or edited in partner UI.

### MasterService

Salons phase 1 (migration `schedule.0006`): a master's terms for one catalog service. Rows are
exceptions: a master without a row performs the service at the catalog price and duration, so new
masters and new services need no setup.

| Field | Notes |
| --- | --- |
| `partner` | the salon |
| `booking_resource` | the master, cascade |
| `service` | `catalog.Service`, cascade |
| `is_offered` | default true; false: the master does not perform it |
| `price_amount` | own price in kopecks, empty: the catalog price |
| `duration_minutes` | own duration, 1 to 1,440 minutes, empty: the catalog duration |

Unique per (`booking_resource`, `service`). Written only by `schedule.services.set_master_service_terms`
(audit event `schedule.master_services_updated`, which records the changed service ids); read by
`schedule.selectors.master_service_terms` and `masters_for_services`.

### Role (`team`)

Salons phase 3 (2026-12-11, migration `team.0001`): a named set of rights the owner gives to team
members. The rights catalog is code (`apps/team/permissions.py`): `bookings.view`,
`bookings.requests`, `bookings.manage`, `bookings.message`, `schedule.hours`, `clients.view`,
`finance.penalties`, `finance.reports` (each granted for the member's `own` calendar or `all`
masters), and `salon.services`, `salon.masters`, `salon.broadcasts`, `salon.settings` (all or
nothing). An action right brings `bookings.view` at the same scope.

| Field | Notes |
| --- | --- |
| `partner` | the salon |
| `name` | up to 64 characters, unique per salon (case-insensitive in the service) |
| `preset` | `administrator` or `master` for the roles every salon starts with (unique per salon), empty for own roles |
| `permissions` | JSON `{code: "own" \| "all"}`, normalized by `team.permissions.normalize_grants` |
| `sort_order` | list order |

Presets are created by `team.services.ensure_preset_roles` (Administrator: every bookings right,
hours, clients and penalties for all masters; Master: bookings rights, hours and clients for the own
calendar) and stay editable; they cannot be deleted, nor can a role with members. Written by
`create_role`, `update_role`, `delete_role` (audit `team.role_*`).

### TeamMember (`team`)

A person who works for the salon in the bot and the Mini App (user decision 2026-12-11: roles,
not fixed rights).

| Field | Notes |
| --- | --- |
| `partner` | the salon |
| `name` | up to 120 characters |
| `role` | `team.Role`, protect |
| `booking_resource` | own calendar (a master), optional; one active member per calendar |
| `user` | one-to-one platform user without admin access (`is_staff` false, unusable password), created with the member; the actor in the audit trail |
| `telegram_identity` | set when the member opens the invitation; unique per salon |
| `linked_at` | when Telegram was linked |
| `invite_nonce_fingerprint`, `invite_expires_at` | the one current invitation (7 days, single use); cleared on use or when the member is switched off |
| `is_active` | switched-off members have no access |

Rights are checked by `team.access.team_access_for_user` / `ensure_team_permission` (the owner has
every right; a member's role applies at once; a suspended salon is read-only). Written by
`add_team_member`, `update_team_member`, `disconnect_team_member_telegram`, `create_team_invite`,
`accept_team_invite` (audit `team.member_*`, `team.invite_created`). The owner's own Telegram
contact (`PartnerTelegramContact`) cannot join as a member.

### BotInstance

Telegram bot owned by a partner.

Key fields:
- `partner`: one-to-one, so MVP has exactly one bot per partner
- `status`: active, paused, suspended, error
- `delivery_mode`: `polling` (the only MVP mode)
- `encrypted_token`
- `token_key_id`
- `token_fingerprint`
- `token_masked`
- `telegram_bot_id`
- `telegram_username`
- `last_error_code`
- `last_error_message_masked`
- `last_checked_at`: last explicit Telegram `getMe` connection check
- `last_started_at`: set when the runner starts polling this bot
- `last_activity_at`: last incoming update, written by `BotActivityMiddleware` at most once a
  minute

Rules:
- raw token is visible only at input/replacement time and runtime decrypt.
- after save, UI shows status and masked token only.
- `token_fingerprint` is a keyed non-reversible HMAC/fingerprint for duplicate-token detection.
- `token_key_id` identifies which configured encryption key encrypted the token, so future key rotation is possible.
- launch requires a successful connection check (`last_checked_at`, bot id, and username set,
  no `last_error_code`).
- partner can switch active/paused.
- superuser controls suspended.
- invalid token blocks saving when possible. A failed connection check, or Telegram rejecting
  the token when the polling runner starts, moves the bot to error. A token revoked while polling
  runs is caught by the runner's 5-minute `getMe` watchdog, which moves only that bot to error
  (`bot_runner.token_validation_failed` with `while_running=true`).
- `token_fingerprint` is unique when set, so one token cannot serve two partners.

### Bot Settings (conceptual group, no single model)

"Bot settings" is a product concept, not a table. The partner edits all of it in the
tenant-scoped **Bot** workspace (`/partner/bot/`, tabs Instance, Settings, Content,
Notifications, Booking, Penalties, Menus, Mini App), but persistence and validation belong to the owning
modules:

| Setting group | Model | Owning module |
| --- | --- | --- |
| default language, timezone | `Partner` | `partners` |
| confirmation mode, slot step, horizon, near-fit, cancellation deadline, required phone | `PartnerScheduleSettings` | `schedule` |
| quiet hours, morning digest, stale-request interval | `PartnerNotificationSettings` | `notifications` |
| client and master reminder offsets | `ReminderRule` | `notifications` |
| penalty enablement, amounts, late-arrival threshold | `PartnerPenaltySettings` | `finance` |
| bot texts and button labels | `PartnerTemplateOverride` | `bot` |
| Telegram Mini App on or off for clients and for the master, entry points, chat menu button, app texts | `PartnerMiniAppSettings` | `bot` |
| client and master menu buttons, order, rows | `PartnerBotMenu` | `bot` |

There is no `master_reminder_enabled` / `master_reminder_offset_minutes` field. The master
reminder is a `ReminderRule` with `target=master` (default 45 minutes, min 5 minutes, max 7 days);
disabling it means deactivating that rule.

Notes:
- client reminder offsets are separate rules, default 24h and 2h before appointment, min 15
  minutes, max 30 days.
- max 5 client reminder rules per partner.
- invalid saved settings use safe defaults plus warnings when possible.

### PartnerMiniAppSettings

Added 2026-12-11 (migration `bot.0014`). One row per partner, created when an owner first saves
the Bot workspace Mini App tab; a partner without a row reads as both switches off
(`bot.selectors.mini_app_settings_for_partner` writes nothing).

| Field | Notes |
| --- | --- |
| `partner` | one-to-one, cascade |
| `client_app_enabled` | default false; clients get Mini App buttons and the client role in the App API |
| `master_app_enabled` | default false; the linked master gets Mini App buttons and the master role |
| `button_after_booking`, `button_on_client_notifications`, `button_on_master_requests` | default true; where the bot offers the app besides the menus (migration `bot.0015`) |
| `chat_menu_button` | default false; the bot's chat menu button opens the app (it is the bot's default for every chat, so only while `client_app_enabled` is on) |
| `menu_button_synced_state`, `menu_button_synced_at`, `menu_button_error` | what was last set through `setChatMenuButton` (`url\|label`, empty for Telegram's default), when, and the last error: an error class name or `no_bot_token` |
| `text_overrides` | JSON `{language: {key: text}}` over `frontend/src/i18n/<language>.json`; keys and placeholders checked by `bot.mini_app_texts` |
| `accent_color` | `#rrggbb` (lower case) or empty for the accent of the user's Telegram theme (migration `bot.0016`) |
| `tint_background` | default false; a light tint of `accent_color` on the page background; always false without a color |

The bot sends a button only when the platform setting `MINI_APP_URL` is set as well.
Switches change through `bot.services.update_mini_app_settings` (audit event
`bot.mini_app_settings_updated`), texts through `bot.services.update_mini_app_texts` (audit
event `bot.mini_app_texts_updated`, which records the changed keys only). A text shown in
Telegram's confirmation popup (`cancel.confirm`, `cancel.penalty`, `mcard.ask.*`,
`schedule.ask.*`) is limited to 200 characters, others to 500. Colors change through
`bot.services.update_mini_app_look` (audit event `bot.mini_app_look_updated`). The chat menu button is synced
after the transaction commits (`request_bot_menu_button_sync`) and by the
`sync_bot_menu_buttons` command that `init` runs.

### PartnerBotMenu

Added 2026-12-11 (migration `bot.0015`). One row per partner once an owner saves the Menus tab.

| Field | Notes |
| --- | --- |
| `partner` | one-to-one, cascade |
| `client_items`, `master_items` | ordered JSON lists of `{"item": <code>, "inline": <bool>}`; `inline` puts the button in the row of the one before (at most 3 in a row); an empty list means the built-in menu (`bot.menus.DEFAULT_MENUS`). Codes: client `open_app`, `book`, `my_appointments`, `history`, `edit_profile`, `contact_master`, `marketing`, `penalties`, `language`; master `open_app`, `requests`, `today`, `tomorrow`, `upcoming`, `language` |

Changes go through `bot.services.update_bot_menus` (audit event `bot.menus_updated`), which
refuses unknown or repeated buttons and a menu with nothing but the app button; the Menus tab
also refuses a menu with every button hidden (restoring the built-in menus is its own action).
Button labels are content keys `menu.client.<code>` and `menu.master.<code>` (`bot.menus.menu_label`);
the app button keeps `profile.open_app` and `master.open_app`.

### PartnerTelegramContact

Partner-scoped Telegram recipient for master-facing delivery.

Key fields:
- `partner`
- `telegram_identity`
- `user`: optional linked admin account
- `role`: `owner_master` (default) or `admin_recipient`
- `is_primary`
- `is_active`
- `linked_at`
- `last_delivery_failure_code`
- `last_delivery_failure_at`

Rules:
- bot token validation identifies the bot only, not the master's personal Telegram account.
- contact binding is created through a signed deep link opened in the partner's own bot.
- a normal client `/start` or arbitrary callback payload must not create or grant a master contact binding.
- MVP UI may expose one primary owner/master contact, but the schema should not prevent extra recipients later.
- master-facing notifications, stale requested reminders, morning digest, failed-delivery notices, and client-master messages target this contact.
- unique `partner + telegram_identity`; at most one active primary contact per partner.

### PartnerTelegramContactLink

Single-use signed deep-link nonce that binds a Telegram account to `PartnerTelegramContact`.

Key fields:
- `partner`
- `user`: the admin account that requested the link
- `nonce_fingerprint`: keyed fingerprint of the nonce, unique; the raw nonce is never stored
- `expires_at`: 24 hours after creation
- `consumed_at`

### SystemTemplate

Platform-defined localized bot/admin text template.

Key fields:
- `key`
- `language`: uk, ru, en
- `body`
- `content_type`: `message` or `button`
- `editable`: whether partner override is allowed
- `is_required`
- `placeholder_allowlist`
- `sample_context`

Rules:
- every runtime key must have system defaults for uk, ru, en.
- Ukrainian is emergency fallback.
- the code registry `apps/bot/content.py` is the source of truth; `sync_system_templates`
  copies it into this table at every Compose start.
- common navigation and system/service errors are system-only localized. Shared navigation
  labels (`common.*`) and system errors (`error.*`) are system-only registry keys, read with
  `common_label` / `system_text`; labels used by a single screen stay as uk/ru/en dicts inside
  the adapter. The registry has 185 keys, 97 of them editable.
- unique per (`key`, `language`).

### PartnerTemplateOverride

Partner-provided localized override for editable templates.

Key fields:
- `partner`
- `key`
- `language`
- `body`
- `is_active`
- `last_validated_at`

Rules:
- unique `partner + key + language`.
- empty/missing override falls back to system default for that language.
- changing uk does not affect ru/en.
- validation blocks unknown placeholders and render errors.
- admin should support "reset to default" per key/language.

## Clients

### TelegramIdentity

Global technical identity for one Telegram user across BoteraMaster partner bots.

Key fields:
- `telegram_user_id`
- `username`
- `first_name`
- `last_name`
- `is_premium`
- `language_code`
- `last_seen_at`

Notes:
- this is not partner-specific client data.
- the same Telegram user can be a client of many partners.
- bot blocking/reachability is not stored here. It is partner-bot scoped and belongs on `ClientProfile`.

### ClientProfile

Partner-scoped profile of a person as a client of one partner.

Key fields:
- `partner`
- `telegram_identity`, nullable for manual clients
- `name`
- `phone`
- `language`
- `private_master_note`
- `extra_client_text`
- `marketing_opt_out`: default false
- `bot_unreachable`: default false
- `last_delivery_failure_code`
- `last_delivery_failure_at`
- `created_at`, `updated_at`

Rules:
- one Telegram identity may have separate ClientProfile records under different partners.
- phone/name/language/notes/history/penalties are partner-scoped and must not mix.
- marketing opt-out blocks marketing broadcasts only, not service notifications or manual master messages.
- `bot_unreachable` is set only for terminal Telegram delivery errors for this partner bot.
- when the client writes to the partner bot again, `bot_unreachable` resets to false.
- manual clients without Telegram identity show "no Telegram connection", not "bot blocked".
- a manual profile with the same phone as a Telegram profile of the same partner is suggested for
  merging, never merged automatically. `merge_manual_client_into_telegram_client` moves its
  appointments, penalties, notifications, conversation messages, and broadcast recipients to the
  Telegram profile, fills the Telegram profile's empty name/phone and appends notes, then deletes
  the manual profile (audited as `client.profiles_merged`).

Suggested constraints:
- unique `partner + telegram_identity` where telegram_identity is not null.
- indexes on `partner`, `phone`, `telegram_identity`.

## Catalog

### ServiceCategory

Partner-created category for services.

Key fields:
- `partner`
- `name`
- `description`
- `sort_order`
- `is_active`

Rules:
- partner manually sorts categories.
- inactive category hides its services from booking flow, but old appointment history remains visible.

### Service

Partner-created service. There is no platform-provided service catalog.

Key fields:
- `partner`
- `category`
- `name`
- `description`
- `price_amount`
- `currency`: MVP UAH
- `duration_minutes`
- `sort_order`
- `is_active`

Rules:
- price may be `0.00`; a service lasts at most 24 hours (`MAX_SERVICE_DURATION_MINUTES`).
- inactive service is hidden from new client booking, but old appointments remain visible.
- partner manually sorts services.

## Schedule

### PartnerScheduleSettings

Partner-owned schedule behavior settings.

Implemented fields:
- `partner`
- `confirmation_mode`: blank/setup-required, auto, manual
- `slot_step_minutes`: allowed 5, 10, 15, 20, 30, 60; default 15
- `booking_horizon_days`: min 1, max 365; default 30
- `near_fit_tolerance_minutes`: min 0, max 30; default 10
- `cancellation_deadline_hours`: min 0, max 168; default 6
- `require_phone_for_booking`: default false
- `booking_flow`: `service_first` (default) or `master_first`; salons, edited in Bot > Booking
- `offer_any_master`: default true; salons, edited in Bot > Booking

Rules:
- `confirmation_mode` completes the booking confirmation setup step only when set to auto or manual.
- when `require_phone_for_booking` is enabled, client booking cannot be created until the partner-scoped client profile has a phone.
- schedule settings may be shown in a Bot settings UI later, but persistence and validation belong to the schedule module.

### AvailabilityWindow

Concrete available time interval for a booking resource.

Key fields:
- `partner`
- `booking_resource`
- `start_at`
- `end_at`
- `source_template`
- `created_by`

Rules:
- clients see slots only inside concrete availability windows.
- templates do not create bookable slots until applied.
- overlapping or adjacent availability windows are allowed; slot generation/calendar display can merge them logically.
- normal partner UI cannot create new windows in the past.
- one availability window max length: 24 hours.
- only `start_at`/`end_at` of a window that has not started can change (through
  `update_availability_window`); a started window cannot be edited or deleted. `partner`,
  `booking_resource`, and `source_template` never change after creation.

Suggested constraints/indexes:
- check `start_at < end_at`.
- index `partner + start_at`.
- index `partner + end_at`.
- index `booking_resource + start_at`.

### BlockedTime

Concrete unavailable interval for a booking resource.

Key fields:
- `partner`
- `booking_resource`
- `start_at`
- `end_at`
- `reason`, optional
- `created_by`

Rules:
- can exist inside or outside availability.
- blocks generated client slots.
- normal partner UI cannot create new blocked time in the past.
- one blocked interval max length: 31 days.

Suggested constraints/indexes:
- check `start_at < end_at`.
- index `partner + start_at`.
- index `partner + end_at`.
- index `booking_resource + start_at`.

### ScheduleConflictAcknowledgement

Persistent partner decision to keep one confirmed appointment unchanged for the
currently observed schedule conflict.

Implemented fields:
- `partner`
- `appointment`, one-to-one
- `fingerprint`, SHA-256 of the conflict-relevant appointment and schedule facts
- `acknowledged_by`, nullable when the actor is later removed
- timestamps

Rules:
- the conflict itself remains a computed read model; only the partner decision is persisted.
- a matching fingerprint hides the conflict from active review, calendar warning markers, and dashboard conflict counts.
- if conflict-relevant appointment, resource, availability, blocked-time, or near-fit facts change, the old fingerprint no longer matches and the conflict returns to active review.
- the partner can explicitly reopen a matching decision by deleting the acknowledgement through the owner service.
- acknowledgement writes and deletes are partner-scoped, transactional, and audit logged.

### AvailabilityTemplate

Reusable partner-defined template for applying availability windows.

Key fields:
- `partner`
- `name`
- `is_active`
- `sort_order`

### AvailabilityTemplateWindow

Weekly rule inside a template.

Key fields:
- `template`
- `weekday`
- `start_time`
- `end_time`

Rules:
- MVP template rules are weekly only, not date-specific.
- check `start_time < end_time`.
- no overnight rules in MVP. Overnight availability must be split into two rules.

## Appointments

### Appointment

Business record for a client visit/request.

Key fields:
- `partner`
- `booking_resource`
- `client_profile`
- `start_at`
- `end_at`
- `status`: requested, confirmed, cancelled_by_client, cancelled_by_master, completed, no_show
- `source`: `client_bot`, `partner_admin`, `proposal`
- `confirmation_mode_snapshot`
- `is_near_fit`
- `client_comment`
- `private_master_note`: max 2,000 characters through the owner service
- `client_visible_reason`
- `service_total_amount`
- `penalties_total_amount`
- `total_amount`
- `currency`: MVP UAH
- `created_by`
- status timestamps: `requested_at`, `confirmed_at`, `cancelled_at`, `completed_at`,
  `no_show_at`, `status_changed_at`
- correction trail: `last_correction_reason`, `last_correction_at`, `last_correction_by`

Rules:
- requested records do not block a booking resource.
- confirmed records block the booking resource.
- final statuses do not block slots.
- service price and duration are snapshotted at booking time.
- changing future confirmed time/services/price/duration requires client confirmation unless client has no Telegram connection.
- completed/no_show/cancelled can be corrected by master with required correction reason;
  completed and no_show are offered and accepted only once the appointment has started.
- client-visible texts (client comment, proposal message and reason, client-visible reason) are
  at most 1,000 characters (`MAX_CLIENT_VISIBLE_TEXT_LENGTH`), because they go into Telegram
  messages; the limit applies when the text is set or changed.
- accepting a proposal keeps the appointment's current `penalties_total_amount`; applied debts
  belong to finance.
- old reminders are not automatically restored by correction unless explicitly rescheduled by service logic.

Concurrency invariant:
- no overlapping confirmed appointments for the same booking resource.
- MVP protection uses transactional service check plus PostgreSQL advisory lock keyed by booking resource.
- no Telegram/network I/O inside the lock transaction.

Suggested indexes:
- `partner + status + start_at`
- `booking_resource + status + start_at`
- `client_profile + start_at`

### AppointmentServiceItem

Snapshotted service line inside an appointment. Used even when the appointment has one service.

Key fields:
- `appointment`
- `service`, nullable for one-off/manual service
- `category_name_snapshot`
- `service_name_snapshot`
- `description_snapshot`
- `price_amount`
- `currency`
- `duration_minutes`
- `is_custom`
- `is_overridden`
- `sort_order`

Rules:
- manual one-off services do not automatically enter partner catalog.
- manual price/duration override is visible to client as changed by master.
- service order is not business-critical, but `sort_order` keeps stable display.
- a line costs at most 21,474,836.47 (`MAX_APPOINTMENT_AMOUNT` in kopecks, the PostgreSQL
  integer limit) and lasts at most 24 hours; the sum of the lines has the same money limit. For a
  catalog line the per-line limits apply only to values that differ from the catalog.

### AppointmentProposal

Unified proposal entity for reschedule/alternative/change flows.

Types:
- `reschedule_confirmed`
- `requested_alternatives`
- `appointment_change`

Statuses:
- `pending`
- `accepted`
- `declined`
- `expired`
- `cancelled`
- `superseded`

Key fields:
- `partner`
- `appointment`
- `type`
- `status`
- `created_by`
- `expires_at`: default 48 hours for relevant flows
- `message`
- `reason`
- `responded_at`
- `selected_option`

Rules:
- if a new pending proposal is created for the same appointment, older pending proposal becomes superseded.
- if proposal expires, both sides are notified when relevant.
- requested alternatives expire by automatically cancelling the requested appointment.
- a pending `requested_alternatives` proposal suppresses queued initial/stale master request notices; declining or cancelling it resumes the stale sequence with a new idempotency key.
- if the client selects a different available time instead of an offered option, the proposal becomes `superseded`; auto-confirm may confirm the same appointment under the booking-resource lock, while manual-confirm/near-fit keeps it `requested` and creates a revision-specific master request notification.

### AppointmentProposalOption

One selectable option inside a proposal.

Key fields:
- `proposal`
- `start_at`
- `end_at`
- `total_duration_minutes`
- `service_total_amount`
- `penalties_total_amount`
- `total_amount`
- `currency`
- `is_near_fit`: whether this option extends past availability within configured tolerance
- `sort_order`
- `selected_at`
- `changes_client_comment` and `client_comment`: an `appointment_change` option that replaces the
  client-visible comment (an empty `client_comment` with the flag set removes it)

Rules:
- time-only proposals may omit option item rows and reuse current appointment service items conceptually.
- an `appointment_change` option leaves `start_at`/`end_at` empty when the time stays; unchanged
  booked lines are copied as their original snapshots.
- if option changes services/price/duration, store proposed item snapshots in `AppointmentProposalOptionItem`.

Suggested constraints:
- check `start_at < end_at` when start/end are present.

### AppointmentProposalOptionItem

Snapshotted proposed service line for proposal options that change services/price/duration.

Key fields:
- `option`
- `service`, nullable
- `category_name_snapshot`
- `service_name_snapshot`
- `description_snapshot`
- `price_amount`
- `currency`
- `duration_minutes`
- `is_custom`
- `is_overridden`
- `sort_order`

## Penalties and Finance

### PartnerPenaltySettings

Partner-owned penalty configuration, one row per partner.

Key fields:
- `partner`: one-to-one
- `penalties_enabled`: default false
- `late_cancel_penalty_amount`: default `5000` minor units (50.00 UAH)
- `no_show_penalty_amount`: default `5000` minor units (50.00 UAH)
- `late_arrival_threshold_minutes`: default 15
- `late_arrival_penalty_amount`: default `2000` minor units (20.00 UAH)
- `currency`: MVP UAH

Rules:
- created by partner onboarding; edited through the Bot > Penalties workspace or the
  service-backed admin form, which accept and show major units.

### Penalty

Partner-scoped penalty attached to a client.

Reasons:
- late_cancel
- no_show
- late_arrival

Statuses:
- unpaid
- applied_to_appointment
- paid
- waived

Key fields:
- `partner`
- `client_profile`
- `source_appointment`
- `reason`
- `status`
- `amount`
- `currency`: MVP UAH
- `late_by_minutes`: structured lateness value for a late-arrival penalty; null for other reasons
- `note`
- `created_by`
- `paid_at`
- `waived_at`

Rules:
- partner may waive/forgive manually.
- one `source_appointment` may produce at most one penalty per `reason`.
- source-appointment penalty creation locks the appointment and rechecks existing debt inside the service transaction so repeated submissions do not create duplicates.
- a late-arrival penalty may be created only after the source appointment's planned start time.
- penalties are shown separately in reports as one line group.
- client can see active unpaid penalties if penalties are enabled.
- client can write master about penalties through generic contact master flow.

### PenaltyApplication

Historical link showing that a penalty amount was applied to an appointment total.

Key fields:
- `penalty`
- `appointment`
- `amount_snapshot`
- `currency`
- `status`: active, released, settled
- `created_at`
- `released_at`
- `settled_at`

Rules:
- master chooses which unpaid penalties to apply to an appointment in admin; the Telegram
  workspace applies all applicable debts at once after a confirmation. Both take the choices
  from `finance.selectors.debts_applicable_to_appointment`.
- applying penalty increases appointment total.
- if the appointment is cancelled before payment/settlement, the application is released and the penalty returns to unpaid.
- marking penalty paid is a separate master action.
- when the applied penalty is paid through the appointment, the application becomes settled.

### Expense

Manual partner expense for finance reports.

Key fields:
- `partner`
- `date`
- `amount`
- `currency`: MVP UAH
- `description`
- `created_by`

Rules:
- no expense categories in MVP.
- visible only to partner/admin, never to client.

## Notifications and Delivery

### PartnerNotificationSettings

Partner-owned notification behavior, one row per partner.

Key fields:
- `partner`: one-to-one
- `quiet_hours_enabled`: default true
- `quiet_hours_start_local`: default 22:00
- `quiet_hours_end_local`: default 08:00
- `morning_digest_enabled`: default true
- `morning_digest_time_local`: default 08:00
- `stale_requested_base_interval_minutes`: min 10 minutes, max 72 hours; default 180

Rules:
- repeated stale-request reminders halve the interval down to a 5-minute floor.
- partner owners change it only through the Bot > Notifications workspace; the Django admin
  surface is read-only for them.

### ReminderRule

Partner-configured reminder offset.

Key fields:
- `partner`
- `target`: client/master
- `offset_minutes`
- `is_active`

Rules:
- client reminders default to 24h and 2h.
- master reminder default is 45 minutes and can be disabled.
- client reminders are created only for confirmed appointments.
- unique per (`partner`, `target`, `offset_minutes`).

### ScheduledNotification

Durable record for service notification/reminder jobs.

Key fields:
- `partner`
- `appointment`
- `appointment_proposal`
- `client_profile`
- `penalty`: required only for client penalty lifecycle notifications
- `reminder_rule`: set for reminder types
- `source_notification`: set only for a `failed_delivery_to_master` marker and points to the
  exhausted client reminder or client appointment proposal it represents
- `team_member` (salons phase 3, migration `notifications.0016`): empty for the owner's master
  notification and for client notifications; set on a salon team member's copy
  (`team.routing`). A copy has the owner's idempotency key plus `:team:<member id>`, is re-checked
  against the member's role at delivery (skipped if it no longer applies), does not continue the
  stale-request series, and a failed copy is not `failed_visible_to_partner`. A reminder before
  a booking whose calendar has a joined master is that master's row instead of the owner's
- `conversation_message` (migration `notifications.0018`, nullable, cascade): set only on a
  `master_client_message` row, a team member's copy of a client's message
- `type`: see the type list below
- `due_at`
- `status`: queued, sending, sent, failed, skipped, cancelled, stale (`sending` is the short
  claimed-by-worker state)
- `idempotency_key`: unique
- `attempt_count`, `max_attempts` (default 3: total sends, including the first one)
- `stale_sequence`: position in the repeated stale-request series
- `last_failure_code`
- `last_failure_message_masked`
- `failed_visible_to_partner`
- `sent_at`
- `retain_until`: the later of creation time and `due_at`, plus 90 days. Cleanup deletes a row
  only after that time and only once it is final (sent, failed, skipped, cancelled, stale);
  queued and sending rows are never deleted

Implemented types:
- client: `client_appointment_created`, `client_booking_request_confirmed`,
  `client_booking_request_declined`, `client_appointment_cancelled_by_master`,
  `client_appointment_completed`, `client_appointment_no_show`, `client_appointment_restored`,
  `client_appointment_corrected_to_cancelled_by_client`, `client_penalty_created`,
  `client_penalty_applied`,
  `client_penalty_paid`, `client_penalty_waived`, `client_appointment_reminder`,
  `client_schedule_conflict_reschedule_request`, `client_appointment_proposal`,
  `client_appointment_proposal_accepted`, `client_appointment_proposal_declined`,
  `client_appointment_proposal_expired`, `client_appointment_master_changed`
- master: `master_booking_request`, `master_client_booked_appointment`,
  `master_appointment_reminder`, `master_client_cancelled_appointment`,
  `master_client_requested_reschedule`, `master_client_accepted_proposal`,
  `master_client_declined_proposal`, `master_appointment_proposal_expired`,
  `master_morning_digest`, `stale_requested`, `failed_delivery_to_master`,
  `master_penalty_created`, `master_penalty_paid`, `master_penalty_waived`,
  `master_appointment_assigned`, `master_client_message`
- salons phase 4 (migration `notifications.0017`, choices only): a booking moved to another
  master queues `client_appointment_master_changed` for a reachable client and
  `master_appointment_assigned` for the new calendar's joined team member (never the owner; the
  row always has `team_member`). Both keys end with the new calendar id
  (`appointment:<id>:<start>:client:master_changed:<calendar id>`,
  `...:master:assigned:<calendar id>`) and turn stale if the booking moves again, is no longer
  requested or confirmed, or has started. Queued `master_appointment_reminder` rows of the
  booking are re-pointed to the new calendar's joined member (or the owner).
- client messages to team members (migration `notifications.0018`): when a client writes, the
  owner gets the `ConversationMessage` itself as before, and every joined team member whose
  `bookings.message` covers that client (`all`, or `own` with a booking of the client on their
  calendar; `team.routing.message_recipients`) gets a `master_client_message` row with
  `team_member`, `client_profile` and `conversation_message`, key
  `conversation:<message id>:member:<member id>`, due at once (no quiet hours, like the
  message itself), re-checked at delivery.

Rules:
- booking-request lifecycle uses explicit durable types for the initial master request and the
  client confirmation/decline result; these are not inferred from reminder records.
- penalty `created`, `paid`, and `waived` events use explicit durable client and master notification
  types; obsolete queued events become stale when the current penalty status no longer matches.
  `client_penalty_applied` references both the penalty and the appointment it was applied to and
  becomes stale when that application is no longer active. Every penalty notice type requires
  `penalty` (`notifications_penalty_notice_has_penalty`).
- bulk schedule-conflict reschedule requests use an explicit client notification type. Its
  idempotency key includes the conflict fingerprint, so the same conflict facts produce at most
  one request and a changed/resolved conflict makes a queued request stale.
- actionable master request and stale-request messages may carry the same compact confirm/decline
  callback controls, while appointment state remains authoritative.
- if appointment is moved/cancelled/completed/no_show, old pending reminders become cancelled/stale.
- reminder idempotency keys are stable for one appointment time. When the same time is
  confirmed again (a restored appointment, or a move back to an earlier time), a stale or
  cancelled reminder row for that time is queued again with a fresh due time and attempt count;
  a reminder already sent for that time is not repeated.
- a final-status correction to `confirmed` (restore) queues `client_appointment_restored`, and a
  correction to `cancelled_by_client` queues `client_appointment_corrected_to_cancelled_by_client`.
  Corrections to other final statuses reuse the normal status notice. Each correction notice is
  idempotent per status change and becomes stale if the status changes again before delivery.
- if quiet hours delay makes a reminder useless because appointment already passed, skip it.
- failed reminder becomes visible to master only after configured retry exhaustion: 3 sends in
  total, waiting 1 minute after the first failure and 5 minutes after the second.
- the final outcome of a client or master appointment reminder (`sent` or `failed`) is recorded
  as a partner-visible `reminder.sent` / `reminder.failed` audit event in the same transaction.
- each failed-reminder marker references exactly one still-failed source reminder; the source
  remains authoritative for retry state, failure code, appointment, and client context.
- if the source reminder is sent, skipped, cancelled, or otherwise stops being partner-visible,
  a queued marker becomes stale instead of delivering an obsolete alert.
- manual retry is allowed from master UI/bot actions.

### DeliveryAttempt

Low-level delivery attempt record for diagnostics/statistics.

Key fields:
- `partner`
- `notification`
- `broadcast_recipient`
- `conversation_message`
- `channel`: telegram
- `status`: sent, failed, skipped
- `failure_code`
- `failure_message_masked`
- `message_preview_masked`
- `attempted_at`
- `retain_until`: 90 days

Rules:
- raw Telegram payload must not be stored without filtering/masking.
- default operational retention is 3 months unless a stricter group default is chosen.
- exactly one delivery source should be set for a row: notification, broadcast recipient, or conversation message.

## Broadcasts

### BroadcastCampaign

Partner-created marketing broadcast.

Key fields:
- `partner`
- `status`: draft, scheduled, queued, sending, completed, cancelled, failed_partial
- `text`
- `photo`
- `buttons`: list of `{type, label[, url]}` with type `book`, `my_appointments`, or
  `external_link`; an empty `label` means "render `broadcast.default_cta_<type>` in each
  recipient's language"
- `filters`
- `scheduled_at`
- counters: queued/sent/failed/skipped
- `created_by`
- `started_at`
- `finished_at`

Rules:
- recipients are only clients who have not opted out of marketing and are not currently unreachable.
- can send now or later.
- delivery is paced per bot, no faster than about 1 message / 0.5 seconds / bot.
- Telegram 429 produces backoff, not full campaign failure.

### BroadcastRecipient

Per-client delivery state for one broadcast.

Key fields:
- `partner`
- `campaign`
- `client_profile`: unique per campaign
- `status`: queued, sending, sent, failed, skipped (`sending` is the short claimed-by-worker state)
- `attempt_count`, `max_attempts` (default 3)
- `next_attempt_at`
- `sent_at`
- `failure_code`
- `failure_message_masked`
- `retain_until`: 90 days

Rules:
- if client opts out or blocks bot after campaign creation but before delivery, mark skipped.
- failed recipient manual retry is post-MVP.
- retain recipient records for a limited period, default 3 months unless adjusted.

### BroadcastTemplate

Reusable partner-authored broadcast draft.

Key fields:
- `partner`
- `name`
- `text`
- `photo`
- `buttons`
- `created_by`

Rules:
- partner writes templates manually.
- templates are optional convenience, not system content defaults.

## Messaging

### ConversationMessage

Client-master message routed through the partner bot.

Key fields:
- `partner`
- `client_profile`
- `direction`: client_to_master, master_to_client
- `text`: max 3,500 characters through the messaging service
- `delivery_status`: queued, sending, sent, failed, skipped
- `failure_code`
- `failure_message_masked`
- `created_by`: admin account for admin-originated master messages
- `created_at`
- `delivered_at`

Rules:
- MVP messages are not tied to a specific appointment.
- master replies through bot; client receives from master bot.
- if client blocked bot, master sees delivery failed and client becomes unreachable for this partner bot.
- raw message text is business data but must not be written to technical logs.

## Audit, Diagnostics, Health

### AuditEvent

Business-friendly activity event.

Key fields:
- `partner`: required; platform-wide/system events go to `PlatformDiagnostic` instead
- `actor`: nullable for system-originated events
- `event_type`
- `target_type`
- `target_id`
- `message`
- `payload_masked`
- `reason`
- `retain_until`
- `created_at`

Rules:
- partner-visible audit includes only partner-area events.
- superuser can see platform-wide audit/system logs.
- partner-visible audit retention: 6 months.
- technical sensitive fields must be masked/redacted.
- required reason in MVP: correction after final appointment status.

Events to cover in MVP:
- appointment create/change/cancel/status changes
- penalties
- expenses
- broadcasts
- reminders/delivery failures
- bot token/settings changes
- correction after final status

### PlatformDiagnostic

Technical/system diagnostic event for superuser/developer.

Key fields:
- `partner`: nullable
- `component`: see `DIAGNOSTICS_TAXONOMY.md`
- `severity`: info, warning, error, critical
- `code`
- `message`: masked by `record_platform_diagnostic` before persistence
- `metadata`: redacted by `record_platform_diagnostic` before persistence; deduplicated repeats
  add `occurrences` and `last_seen_at`
- `queue`, `worker`
- `target_type`, `target_id`
- `resolved_at`
- `retain_until`: 90 days
- `created_at`

Rules:
- written through `apps.audit.emitters` for bot runner, Telegram delivery, job, notification,
  broadcast, health, scheduler, security, content, and cleanup events; the emitted codes are in
  `DIAGNOSTICS_TAXONOMY.md` > Implementation Status. Superusers resolve and reopen them in admin.
- raw token, phone, private notes, message text, raw Telegram payloads must not be stored unmasked.
- default retention: 3 months.

### WorkerHeartbeat

Current health state for operational components.

Key fields:
- `component`
- `queue`
- `worker`
- `status`: ok, warning, critical
- `last_seen_at`
- `last_success_at`
- `last_error_at`
- `last_error_code`
- `metadata`

Rules:
- one row per `component + queue + worker`.
- this is current state, not a high-volume log.
- historical noisy records should go to diagnostics with retention.

## Integrations

### IntegrationEvent

Local outbox record for facts that other Botera products may consume later.

Key fields:
- `event_id`: UUID, unique idempotency key for consumers
- `event_type`
- `source_product`
- `source_business_id`: UUID, nullable
- `payload`: integration-safe, no raw sensitive values
- `status`: pending, sending, sent, retry, failed
- `attempts`: max 5
- `last_error_code`, `last_error_message_masked`
- `next_retry_at`: backoff 1 minute, 5 minutes, 15 minutes, then 1 hour
- `processed_at`
- `retain_until`: 90 days after a terminal outcome

Rules:
- domain services may record an event in the same transaction as the business change; delivery
  happens later in the `integrations.deliver_pending_events` task.
- the outbox never evaluates Partnership rules or owns partner-program state.
- recorded facts (through `record_integration_fact`, which derives `event_id` from the fact so a
  repeat never duplicates it): `appointment.created`, `appointment.confirmed`,
  `appointment.rescheduled`, `appointment.cancelled` (with `cancelled_by`), `appointment.completed`,
  `appointment.no_show` (status events carry `previous_status` and `correction`),
  `appointment.services_changed` (with `previous_total_amount`), `client.created` (with `source`
  manual/telegram), and `client.merged` (with `merged_client_profile_id`). `source_business_id`
  is the partner id.
  Payloads hold ids, times, statuses, sources, and money snapshots only; client names, phones,
  comments, and notes are never included.
- delivery is disabled by default (`INTEGRATION_EVENT_DELIVERY_ENABLED=false`) because no consumer
  product exists yet, so events stay `pending`. When enabled without an adapter, events fail
  closed with `integration_target_not_configured`.

## Retention Defaults

Core business records are retained while partner data is retained:
- partners
- accounts
- clients
- appointments
- appointment service items
- penalties
- penalty applications
- expenses
- client-master messages, unless later product/privacy rules change this

Cleanup-eligible operational records:
- delivery attempts: default 3 months
- broadcast recipients: default 3 months
- platform diagnostics/system logs: default 3 months
- integration events: default 3 months after a terminal outcome
- scheduled notifications: 3 months after the later of creation and due time, only once final
- partner-visible audit events: 6 months

Use `retain_until` on cleanup-eligible models so maintenance jobs can delete expired rows safely.
The explicit allowlist lives in `apps/audit/services.py` (`_cleanup_eligible_models`); queued or
sending scheduled notifications are excluded even after `retain_until`. Deleting a scheduled
notification also deletes its delivery attempts and any failed-delivery marker that points to it.

## Default Ordering

Models whose default ordering is newest first by `created_at` add `-id` as a tiebreaker
(`["-created_at", "-id"]`), so rows created within one clock tick still come back in a stable
order. A few models order by another field first: `DeliveryAttempt` (`-attempted_at`),
`Expense` (`-date`), `ScheduleConflictAcknowledgement` (`-updated_at`).

## Constraint and Index Summary

Hard checks:
- time intervals use `start_at < end_at`.
- template windows use `start_time < end_time`.
- no overnight template windows in MVP.
- money amounts should not be negative unless a later explicit feature requires credits/refunds.

Uniqueness:
- `TelegramIdentity.telegram_user_id` unique.
- `ClientProfile(partner, telegram_identity)` unique when telegram_identity is not null.
- `PartnerMembership(user, partner)`; `PartnerTelegramContact(partner, telegram_identity)` and
  one active primary contact per partner.
- `SystemTemplate(key, language)`; `PartnerTemplateOverride(partner, key, language)`.
- `ReminderRule(partner, target, offset_minutes)`; `BroadcastRecipient(campaign,
  client_profile)`; `WorkerHeartbeat(component, queue, worker)`.
- one default `BookingResource` per partner; `BookingResource.advisory_lock_key` unique.
- unique fields: `BotInstance.partner` and `token_fingerprint` (when set),
  `PartnerTelegramContactLink.nonce_fingerprint`, `PartnerScheduleSettings.partner`,
  `PartnerNotificationSettings.partner`, `PartnerPenaltySettings.partner`,
  `ScheduleConflictAcknowledgement.appointment`, `ScheduledNotification.idempotency_key`,
  `IntegrationEvent.event_id`, `PartnerMiniAppSettings.partner`, `PartnerBotMenu.partner`.

Performance-oriented indexes:
- partner-owned tables: `partner_id`.
- time-range tables: `partner_id + start_at`, `partner_id + end_at`.
- resource time-range tables: `booking_resource_id + start_at`.
- appointments: `partner_id + status + start_at`, `booking_resource_id + status + start_at`, `client_profile_id + start_at`.
- broadcasts: `campaign + status`, `partner + status`.
- notifications: `status + due_at`, `partner + status + due_at`.
- audit/diagnostics: `partner + created_at`, `component + created_at`, `retain_until`.

Confirmed overlap protection:
- implementation uses service-level transactional check plus PostgreSQL transaction-level advisory lock keyed by booking resource.
- recommended helper uses PostgreSQL two-key advisory locks: a fixed application namespace plus immutable `BookingResource.advisory_lock_key`.
- do not perform network I/O inside the transaction.

## Where Exact Details Live

The items this section used to leave open are now implemented:
- exact model/field names, checks, and partial unique constraints: `apps/*/models.py` and
  migrations.
- enum values: the `TextChoices` classes inside each model.
- operational command names/URLs: `RUNBOOK_DRAFT.md`.
- localized default copy for uk/ru/en: `apps/bot/content.py`.

Still open: a formal metadata schema per platform diagnostic code. The keys the emitters write
today are listed in `DIAGNOSTICS_TAXONOMY.md` > Implementation Status.
