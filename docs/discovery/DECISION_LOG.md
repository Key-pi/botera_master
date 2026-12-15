# Decision Log

Status: discovery approved on 2026-08-07; confirmed decisions appended through 2026-12-11.

## CONFIRMED

- 2026-11-09: Pilot Acceptance And Release Hardening started after explicit approval with `PILOT_ACCEPTANCE_APPROVED`. The milestone validates the existing MVP through traceable automated/manual acceptance evidence, clean Compose bootstrap, PostgreSQL behavior, restart/resume safety, production configuration, and backup/restore rehearsal; it does not implicitly approve new product features.
- 2026-11-11: Pilot Acceptance And Release Hardening completed. Host and PostgreSQL suites, isolated clean bootstrap, restart/resume health, production configuration, backup/restore rehearsal, owner desktop/mobile UI smoke, and focused live Telegram notification/penalty/broadcast delivery all passed. Remaining local-pilot limitations are recorded in `PILOT_ACCEPTANCE.md` and do not block the first pilot.
- 2026-11-14: A documentation/code consistency audit reconciled `docs/` with the implemented MVP. Requirements the code does not meet yet are tracked in `docs/spec/IMPLEMENTATION_PLAN.md` > Known Gaps After Pilot Acceptance, and the decisions they need are in `docs/discovery/OPEN_QUESTIONS.md` > Decisions Needed After Pilot Acceptance.
- 2026-11-14: With explicit user approval, the area-specific sections of `AGENTS.md` (bot runtime, Docker workflow, scheduling and appointments, background jobs and delivery, integration outbox details) moved to path-scoped `.claude/rules/*.md` files with unchanged authority. `AGENTS.md` keeps the cross-cutting rules and an Area rules table; the TableOS reuse lists are referenced from `IMPLEMENTATION_PLAN.md` > TableOS Reuse Policy.
- 2026-11-14: The repository carries a Claude Code project configuration: `CLAUDE.md` (imports `AGENTS.md`), `.claude/rules/`, skills `verify` and `docs-sync`, read-only subagents `tenant-security-reviewer` and `docs-auditor`, a PreToolUse hook that blocks raw Telegram bot tokens, and a PostToolUse ruff hook that uses the local `.venv`.
- 2026-11-14: `brag-output/` (generated launch-video media and its `node_modules`) is no longer tracked and is gitignored; the files remain only in earlier history. The empty top-level `bot/` package was removed, together with its entries in `pyproject.toml` and the Dockerfile; bot code lives in `apps/bot`.
- 2026-12-10: A second documentation/code audit closed several Known Gaps in code. When Telegram rejects a bot token as the polling runner starts, only that bot moves to `error` and a `bot_runner.token_validation_failed` platform diagnostic is written; the runner keeps polling the other partners' bots instead of exiting into a restart loop.
- 2026-12-10: Final client and master appointment reminder outcomes are recorded as partner-visible `reminder.sent` / `reminder.failed` Activity Log events, as `PRODUCT_REQUIREMENTS.md` > Audit Logs requires. The event stores appointment, status, and failure-code metadata, never message text.
- 2026-12-10: Failed reminder retries keep the implemented policy: 3 delivery attempts in total, waiting 1 minute after the first failure and 5 minutes after the second. This supersedes the 2026-08-10 wording "3 automatic attempts" with a "1 -> 5 -> 15 minute" backoff.
- 2026-12-10: Final `ScheduledNotification` rows (sent, failed, skipped, cancelled, stale) join the retention cleanup allowlist. `retain_until` counts 90 days from the later of creation and due time, and queued/sending rows are never deleted, so far-future reminders cannot expire before delivery.
- 2026-12-10: GNU gettext is approved as a Docker image dependency. The image build compiles the uk/ru admin translations, and the local Compose `init` service compiles them into the bind-mounted source tree; compiled `.mo` files stay out of git.
- 2026-12-10: Correction to the 2026-10-29 Compose entry: since that date the base Compose file publishes only `web` on loopback. PostgreSQL and Redis host ports are opt-in through `infrastructure/docker/compose.ports.yml`.
- 2026-12-10: Post-acceptance gap closure started after explicit user approval in chat. Scope: the six findings of the 2026-12-10 code audit and every item of `IMPLEMENTATION_PLAN.md` > Known Gaps After Pilot Acceptance. New migrations are approved for this work; no new dependencies. The user's answers to the open questions are recorded in the entries below and in `OPEN_QUESTIONS.md` > Resolved During Later Consistency Passes.
- 2026-12-10: Restoring a future appointment to `confirmed` through the final-status correction queues its reminders again (stale or cancelled reminder rows for the same time are re-queued; already-sent reminders are not repeated) and sends the client an editable `appointment.restored_by_master` notice. A correction to `cancelled_by_client` sends `appointment.corrected_to_cancelled_by_client`. The correction form keeps the required internal audit reason and adds an optional client-visible message that the notice shows as `{reason}`.
- 2026-12-10: Outbound delivery is held, not dropped, while a partner is not `active` or its bot is `paused`, `suspended`, or `error`: the notification, broadcast, and conversation workers select only records of active partners with active bots, so queued work waits and goes out after both are active again. A morning digest more than 12 hours late is skipped. Held work does not raise the platform notification-lag or broadcast-stall health checks.
- 2026-12-10: Every key in the bot content registry is now rendered by the bot, and a test enforces it. Master notices `master.penalty_created`, `master.penalty_paid`, and `master.penalty_waived` go to the primary master contact for every penalty lifecycle event, including the master's own actions; the client receives `penalty.applied_to_appointment` when a penalty is added to an appointment total. `/start` appends `start.profile_incomplete` when the partner requires a phone and the profile has none, and the booking phone gate uses `profile.missing_fields_prompt`. The duplicates `messaging.contact_master_prompt` and `broadcast.unsubscribe_confirmed` were removed; registry synchronization deletes `SystemTemplate` rows of retired keys and keeps partner overrides.
- 2026-12-10: A broadcast button label typed in the campaign is sent to every recipient unchanged; an empty label renders `broadcast.default_cta_*` in each recipient's language, including the partner's per-language override.
- 2026-12-10: Common navigation labels and system error texts now come from system-only registry keys through `apps.bot.content.system_text` and `common_label`, which read the code registry without a database query. An unexpected exception in a bot handler is logged by exception class only and answered with `error.generic` in the client's language instead of failing silently.
- 2026-12-10: Each Bot workspace tab shows its five most recent Activity Log entries (local change history). The workspace warns when stored booking, notification, reminder, or penalty values fail today's validation; an unset confirmation mode is a setup step, not a warning. The admin appointment card and the calendar panel get an **Edit private note** form that uses the existing private-note service (no client notice, no raw text in audit).
- 2026-12-10: Runner isolation is complete: any failure of one bot's polling other than a rejected token is recorded as `bot_runner.polling_failed` and retried with backoff (5 s doubling to 5 min) while the other bots keep polling. A per-bot token watchdog calls `getMe` every 5 minutes and stops only a bot whose token Telegram revoked (status `error`, diagnostic with `while_running=true`). The runner writes `BotInstance.last_started_at` when polling starts and `last_activity_at` on incoming updates at most once a minute.
- 2026-12-10: Platform diagnostics are emitted through `apps.audit.emitters` for runner lifecycle and skips, Telegram delivery failures, Celery task failures, exhausted and manual notification retries, broadcast backoff and failed campaigns, health problems and recovery, records stranded in `sending`, token decryption failures, content fallbacks, and cleanup failures. Repeats within an hour are aggregated into `metadata.occurrences`. Superusers can mark diagnostics resolved or reopen them in admin.
- 2026-12-10: Broadcast pacing is per partner bot: each 1-second Beat tick serves up to 20 bots with one recipient each, and `MIN_BROADCAST_SEND_INTERVAL_SECONDS` (0.5 s per bot) is enforced from the bot's latest broadcast delivery attempt.
- 2026-12-10: Default `-created_at` orderings use `-id` as a tiebreaker so rows created in one clock tick come back in a stable order. The test session compiles stale translation catalogs with `tests/po_compile.py` (GNU `msgfmt` defaults, verified against the existing compiled catalogs), so compiled `.mo` files stay out of git and a bare checkout passes the admin i18n tests.
- 2026-12-10: The integration outbox records business facts in the same transaction as the change: appointment created, confirmed, rescheduled, cancelled, completed, and no-show (including corrections), and new partner clients. `record_integration_fact` derives the event id from the fact, so a repeat never duplicates or breaks the source transaction. Payloads contain no names, phones, comments, or notes. Delivery stays disabled until a consumer product exists.
- 2026-12-10: Owners of a suspended partner get a view-only admin. A custom auth backend (`apps.accounts.backends.PartnerOwnerModelBackend`) withholds add/change/delete permissions, owner services refuse writes through `ensure_partner_access`, the calendar/conflict/Bot workspace POST handlers redirect with a message, and admin pages show a suspension banner. Superusers keep full access.
- 2026-12-10: Partner owners can edit (start/end) or delete a future availability window in admin through `update_availability_window` / `delete_availability_window`, audited as `schedule.availability_window_updated` / `schedule.availability_window_deleted`. A change that leaves confirmed appointments outside availability lists them and needs an explicit confirmation; the appointments are never moved and appear in the conflict list (user decision "warn, then conflicts"). Started windows are read-only. Partner, resource, and source template cannot be changed after creation.
- 2026-12-10: The calendar day and week views have a 30-minute time strip (06:00–23:00) for range selection with mouse, touch, pen, or keyboard (first and last cell). The selection opens the existing quick-create form with date, start, and end filled in, so validation and services stay the same for every way of creating an item.
- 2026-12-10: Any partner-visible failed notification can be queued again from admin (dashboard **Resend** button, notification admin action), audited as `notification.resend_requested`. Exhausted client appointment proposals now get the same master Telegram failure alert as reminders, with the separate editable text `master.proposal_delivery_failed`. The manual-retry result texts (`reminder.manual_retry_*`) now say "message" instead of "reminder" because they serve both cases.
- 2026-12-10: For a future requested or confirmed appointment of a client without a Telegram connection or with an unreachable bot, the master saves time, service, price, duration, and client-visible comment changes directly (`apps.appointments.direct_changes`), audited as `appointment.changed_directly` with an optional reason (user decision). Unchanged service lines keep their booked snapshot; overlaps with other confirmed appointments and pending proposals are refused. The outbox records `appointment.rescheduled` and the new `appointment.services_changed`.
- 2026-12-10: Manual-to-Telegram client linking is a merge that keeps the Telegram profile (user decision): the manual profile's appointments, penalties, notifications, messages, and notes move to it, empty name/phone values are filled, the manual profile is deleted, and the merge is audited (`client.profiles_merged`) and recorded in the outbox (`client.merged`). Suggestions are phone matches only, shown on both client cards and on the dashboard; nothing merges without the master's confirmation.
- 2026-12-10: Client-visible appointment change proposals (`appointment_change`) are created in admin (**Propose changes**: time, service lines with price/duration, comment, optional message) and in the master Telegram workspace (**Propose service changes**: catalog services, line price/duration, comment; the draft lives in Telegram FSM data) through `create_appointment_change_proposal` (user decision: both). Only future confirmed appointments of clients the bot can reach qualify; others use the direct change. `AppointmentProposalOption` gains `changes_client_comment` / `client_comment` (migration `appointments/0006`). Seven partner-editable keys cover the proposal, the client's answer, and expiry for both sides. Acceptance records `appointment.services_changed` in the outbox when lines change.
- 2026-12-10: Channel parity: every partner channel (admin, calendar, master Telegram workspace, and the planned Mini App) takes the available appointment actions from `apps.appointments.actions.appointment_actions`, and the owner services re-check the same rules. Admin, calendar, and bot no longer keep their own copies of these predicates.
- 2026-12-10: One rule for master time proposals in every channel (user decision): any future time that does not overlap another confirmed appointment, inside or outside availability, through `propose_appointment_times`. Previously admin accepted any time but showed the action for past or unreachable bookings, while the bot accepted only free slots. A confirmed booking must still be ahead; a request may get alternatives after its time passed.
- 2026-12-10: A master may create the configured late-cancellation penalty for an appointment cancelled after the deadline by either side, in admin and in the Telegram workspace (user decision); `create_late_cancel_penalty_for_appointment` accepts `cancelled_by_master`. One penalty per appointment and reason stays enforced in `create_penalty` under the appointment lock.
- 2026-12-10: The master's Telegram retry of a failed notification goes through `resend_failed_notification` like admin, so both write `notification.resend_requested`; Telegram I/O runs after the queue change commits.
- 2026-12-10: Audit and diagnostic masking keeps UUIDs and ISO-8601 timestamps intact; an all-digit UUID group was masked as a phone number before.
- 2026-12-10: Admin writes go only through owner services (user request: one logic for bot, admin, and Mini App). The raw bot content override admin now validates and audits through `validate_partner_template_override` / `set_partner_template_override` / `reset_partner_template_override`; the master contact admin uses the new `update_master_contact`, which moves the primary flag instead of hitting the one-primary constraint; notification settings and reminder rules are read-only in admin (Bot workspace only).
- 2026-12-10: Admin coverage additions: **Add client without Telegram** (`create_manual_client_profile`, owner `clients.add_clientprofile` permission) and a **Recent activity** block on appointment and client cards.
- 2026-12-10: A Telegram Mini App is planned for both masters and clients (user decision). It is a third channel next to the bot and admin and calls the same owner services and selectors; `ARCHITECTURE_DECISIONS.md` > Channel Parity maps each client and master operation to its service and records which channel offers it. Selectors added so the Mini App does not copy bot code: `appointments.selectors.partner_appointment_list` (master working lists), `live_master_proposal_for_client` and `master_proposal_option_for_client` (client proposal screens), and `client_booking.missing_booking_profile_fields` (required profile fields, also enforced by `confirm_client_booking`).
- 2026-12-10: Admin appointment card fixes found in a browser check: the withdraw and mark-paid buttons sit outside the change form (a nested form submitted the appointment form instead), amounts show in hryvnias instead of minor units, the confirmation mode shows its label, many card actions wrap instead of covering the title, appointment titles show partner-local time and the status label, and "Message client" is translated as "Написати клієнту" / "Написать клиенту".
- 2026-12-10: The master Telegram workspace gains the admin-only appointment operations (user request "дотянуть бота мастера"), all through the admin services and `appointment_actions`: accept or decline a client's reschedule request (also from the request notification), withdraw the master's pending proposal, change services, price, duration, and comment directly for a client the bot cannot reach (the change draft saves through `change_appointment_directly`), add the client's unpaid debts to an appointment (all at once, from `finance.selectors.debts_applicable_to_appointment`, which admin now uses too), and correct a final status with the required reason. Time changes for unreachable clients, manual appointments, client management, and settings stay in admin.
- 2026-12-10: Telegram Mini App direction (user decisions; plan in `docs/spec/MINI_APP_PLAN.md`). First version: client booking and My appointments, master calendar and schedule. Entry through `web_app` buttons in partner bot messages. The frontend must later ship to the App Store and Google Play: React + TypeScript + Vite now, Capacitor later, in a `frontend/` folder of this repository. JSON API with Django Ninja as a thin adapter over the owner services. After Telegram initData validation the API issues a signed stateless session token (no model); a stored session model comes with native login. Nothing is built yet.
- 2026-12-11: An independent code and documentation audit after the channel-parity work led to these fixes, all in the shared services and rules so every channel behaves the same: (1) Telegram buttons that answer or withdraw a proposal carry the proposal id, change-draft buttons carry a draft key, and the debt confirmation carries a digest of the listed debts; a stale button shows the current state instead of acting. (2) A final appointment can be corrected to completed or no-show only after it started, as for the ordinary transition (2026-11-05 rule). (3) Accepting a proposal keeps the appointment's current applied-penalty total. (4) A direct change is offered only while no proposal waits. (5) "Propose another time" on a request follows `appointment_allows_time_proposal` in the bot as in admin. (6) The incident-penalty creators re-check the appointment status under the row lock. (7) Shared limits: client-visible texts at most 1,000 characters, money within the PostgreSQL integer, a service or service line at most 24 hours. (8) A deactivated Telegram account is reported as `user_deactivated`, not as a block.
- 2026-12-11: After a final-status correction, an unsettled incident penalty that the new status no longer supports (no-show corrected to completed, a late cancellation corrected to completed, and so on) is offered for waiving in admin and in the Telegram workspace (user answer "да"). Nothing is waived automatically. One shared rule (`finance.selectors.penalties_no_longer_matching_status`) and one service (`finance.services.waive_penalty_no_longer_matching_status`, which re-checks under the appointment lock).
- 2026-12-11: Actual penalty revenue counts each penalty on the partner-local date it was marked paid, through an appointment or directly from the client card, and also when the appointment is cancelled later; the money was received. Before, only penalties settled on completed appointments counted, by the visit date, so money paid in advance for a visit that was later cancelled, and penalties paid directly, never appeared in actual revenue. The user asked Claude to choose. Expected revenue is unchanged (applied, unpaid penalties of future confirmed appointments).
- 2026-12-11: Mini App phase 2 (API foundation) built in the same branch at the user's request ("можешь продолжать"): `apps/app_api` on Django Ninja (dependency `django-ninja>=1.3,<2.0`, chosen by the user on 2026-12-10), `POST /api/app/v1/auth/telegram` and `GET /api/app/v1/me`, initData validated with the partner bot's token and at most 10 minutes old, a signed 12-hour session re-checked against the partner and bot on every request, a linked master gets the master role without a client profile. The session also carries a tag of the bot token fingerprint, so rotating a leaked token ends old sessions; Mini App login clears a client's unreachable marker only when `allows_write_to_pm` is true. No models or migrations. Rate limiting of login is left for the release phase.
- 2026-12-11: With explicit user approval ("да, поправь"), `AGENTS.md` > Project layout direction lists the `app_api` app, and the list of additional Claude Code guidance names `.claude/rules/app-api.md`.
- 2026-12-11: Mini App idempotency keys for create endpoints are stored in the shared Redis cache, not in a model (user followed Claude's recommendation). Phase 3 configures `CACHES` with the existing Redis.
- 2026-12-11: Mini App phase 3, client API (branch `feat/mini-app-client`): catalog, summary, dates and slots for the whole horizon, booking, my appointments, cancellation policy and cancel, reschedule, the master's proposals (accept, decline, another time), and profile name/phone/language, all through the client bot's services. Rules the bot kept in its adapter moved to shared code first: the search windows (`client_booking.booking_horizon`, `client_reschedule_horizon`, `booking_month_window`), the client's actions (`appointments.actions.client_appointment_actions`), and the client-scoped lookup (`appointments.selectors.client_appointment_by_id`); the bot now calls them. Django `CACHES` uses Redis (`CACHE_URL`, by default database 2 of the `REDIS_URL` server, apart from the Celery broker) for idempotency keys and the login rate limit (30 a minute per IP). Partners do not edit Mini App texts in this phase (the plan's default).
- 2026-12-11: Mini App phase 3, client screens in `frontend/` (React 19, TypeScript, Vite, TanStack Query, `openapi-fetch` with types generated from `frontend/openapi.json`; a pytest check keeps that file equal to the API schema). Telegram is reached only through `frontend/src/platform/`. Not yet: the master screens, the bot's buttons, and serving the app from Caddy.
- 2026-12-11: Mini App phase 4, master API and screens (same branch at the user's request, "можешь в этой же ветке"): summary, calendar by day, week, and month, the working lists, the appointment card with every action `appointment_actions` offers, time proposals, service and price changes, proposals and client requests, penalties, debts, corrections, and waivers, plus working hours, blocked time, weekly templates, copying, and schedule conflicts, all through the services the master bot and admin call. Shared code moved out of the bot first: the debt digest (`finance.selectors.penalties_fingerprint`) and the number of times a master may offer (`appointments.proposals.MAX_PROPOSED_TIMES`, 5, as the bot had); admin keeps its own option formset. New partner-scoped lookups `schedule.selectors.availability_window_for_partner`, `blocked_time_for_partner`, `availability_template_for_partner`. The admin calendar's form handling had no rule that needed to move (the past, range, and copy-target checks are in the services). As in the admin window form, a window change that would leave confirmed bookings outside availability needs an explicit confirmation (`409 confirm_conflicts`, then `confirm_conflicts`). An independent review found that the master role was granted to a linked contact whose user had been deactivated or whose owner membership was revoked (writes were refused by the services, reads were not); the App API now requires the same partner access as the bot workspace (`accounts.selectors.user_can_access_partner`) for the master role on every request. Dates the app sends must lie within ten years of today. Out of this phase, left in the bot and admin: messaging the client, resending notifications, manual appointments, editing templates, and penalty payment outside an appointment. No models or migrations.
- 2026-12-11: Two shared rules after the phase 4 review (user: "реши эти проблемы", "да" to one rule for all channels). (1) Applying an availability template and copying a day or a week add only the parts of each window that no availability window of the resource covers yet (`schedule.services.uncovered_availability_parts`); a fully covered window is skipped (copy counts it as existing), so hours opened by hand are never doubled. Template application now locks the booking resource like copying, and skips today's hours that already began instead of failing. Blocked time is still copied only when the identical interval with the same reason is missing. (2) An incident penalty that its appointment's corrected status no longer supports is not a debt of that same appointment: `finance.selectors.debts_applicable_to_appointment` leaves it out and `apply_penalties_to_appointment` refuses it (`penalty_is_outdated_for_appointment`). Admin, the bot, and the Mini App get both through the shared selector and service. A kept outdated penalty remains a debt for the client's other appointments.
- 2026-12-11: The Mini App is switched on per partner in admin, not by one platform switch (user: the system is meant to be flexible, so this should be configurable in admin; admin should let each partner configure the bot's behavior and the app flow as flexibly as possible). New model `bot.PartnerMiniAppSettings` (migration `bot.0014`) with separate switches for clients and for the master, both off by default, edited on the new Bot workspace tab Mini App through `bot.services.update_mini_app_settings`. The platform setting `MINI_APP_URL` (an `https://` address ending in `/`) says where the app is served; production sets it to `https://<BOTERA_DOMAIN>/app/`, and an empty value sends no buttons, because Telegram refuses `web_app` buttons without HTTPS. Mini App phase 5 (same branch): the bot adds a `web_app` button to the client menu and the booking confirmation (`profile.open_app`) and to the master workspace and request notifications (`master.open_app`), both partner-editable content; the button address carries the route in `?start=` (`a_<hex>`, `m_<hex>`, `cal`). The App API refuses a switched-off audience with `403 mini_app_disabled`, and login then creates no client profile. The Caddy image builds the frontend with Node and serves it at `/app/` (hashed assets cached for a year, the page revalidated). Not done: setting the bot's chat menu button to the app, and a pilot with a real partner.
- 2026-12-11: Everything the bot and the Mini App show is configurable per partner in admin (user: "я думал все что в боте и в мини апп переносить"). New model `bot.PartnerBotMenu` and more fields on `bot.PartnerMiniAppSettings` (migration `bot.0015`). Bot workspace > Menus: the client and master menus, each button shown or hidden, ordered, and optionally in the row of the button before (`apps.bot.menus`, `update_bot_menus`); the built-in menus remain the default. Bot workspace > Mini App: where the bot offers the app besides the menus (after a booking, on client booking notifications, on request notifications to the master), and whether the bot's chat menu button opens the app (`sync_bot_menu_button`, Telegram `setChatMenuButton` outside transactions, after saving, after a label change, and after a successful connection check; failures are recorded and shown, never block saving). Bot workspace > Mini App > Texts: any of the app's texts per language (`update_mini_app_texts`); the texts moved to `frontend/src/i18n/<language>.json`, which Django reads to list keys and check placeholders, and `/me` returns `text_overrides`. New bot content key `profile.menu_button`. While wiring this, the bot's `/start` reply was found reading the database on the event loop (it would fail once the Mini App is on); it now runs through `sync_to_async`.
- 2026-12-11: Fixes after an independent review of the Mini App switch and configuration work (user: "проверь свою работу"). (1) The chat menu button is set through Telegram only after the caller's transaction commits (`bot.services.request_bot_menu_button_sync`); the Django admin wraps every save in its own transaction, so a label override saved there used to call Telegram with rows locked. (2) The chat menu button is the bot's default for every chat, so it is set only while the app is on for clients; with only the master's app on, clients would have seen a button that refuses them. (3) `init` runs the new `sync_bot_menu_buttons` command (a failure only warns), so a changed `MINI_APP_URL` reaches every bot; the Settings tab resyncs after a partner language change. (4) Every menu button label is partner content (`menu.client.*`, `menu.master.*`, 13 new editable keys; registry 177 keys, 94 editable), as the earlier decision promised; the app button keeps `profile.open_app` and `master.open_app`. (5) The Menus tab refuses a menu with every button hidden instead of quietly restoring the built-in one. (6) Mini App texts shown in Telegram's confirmation popup are limited to 200 characters (Telegram refuses more than 256), and the app falls back to the browser dialog if the popup refuses. (7) Caddy answers a missing hashed asset with 404 instead of the app page under a year-long cache. A second independent review of these fixes and the design then led to: the menu-button sync reloads the partner (a language change on the Settings tab now relabels the button), stores any failure's class name instead of only Telegram errors, and uses a 10-second Telegram timeout; `sync_bot_menu_buttons` keeps going past a broken partner and stops after a time budget (default 60 seconds) so `init` cannot hold the stack; a menu with only the app button is refused as well (it vanishes whenever the app is off); in the app the bottom action bar no longer moves with the screen animation, the bookings list keeps its Upcoming/History choice when you come back, the selection mark takes the text color of the partner's color, and segmented choices are announced as radio buttons.
- 2026-12-11: Mini App design (user: "хочу что бы был современный дизайн"). The app takes the colors of the user's Telegram theme (light or dark, their accent) instead of a brand palette, so it reads as part of Telegram, and uses the platform's own font with tabular numerals, no web fonts. Its one strong element is time: the client's next visit and the booking card are a ticket with the time set large, the master's day is a timeline. Sections are tabs (client: Home, Bookings, Profile; master: Calendar, Requests, Bookings, Schedule); booking picks a date from a strip of free days and a time grouped by part of the day, and Telegram's back button steps back through the booking. 12 new app texts (tabs, the next-visit and day-part labels, a saved-phone hint) and shorter defaults for the side switch and the add-time buttons. Partner colors followed the same day (next entry).
- 2026-12-11: Partners color the Mini App in admin (user: "сделать бы возможность кастомизации цветов мини апп через админку, что б партнеры могли чуть в свои цвета мини апп приводить"). Bot workspace > Mini App > Colors sets one main color (`PartnerMiniAppSettings.accent_color`, `#rrggbb`, empty for the Telegram theme's accent) and a light tint of the page background (`tint_background`, only with a color), migration `bot.0016`, through `bot.services.update_mini_app_look` (audit event `bot.mini_app_look_updated`); `/me` returns both. Light or dark stays the user's Telegram theme so the app always fits Telegram; the app adjusts the partner's shade where needed (text on the color and colored text at least WCAG 4.5:1 for text, fills visible on the surface) and matches Telegram's header to a tinted page (Bot API 6.9+).
- 2026-12-11: The owner side moves into the Mini App plan (user: "да было бы круто", answering whether a salon owner or a solo master should manage the business from the Mini App and not only the web admin): masters, services, settings, clients, and finance. It is planned after the bot's master step, reuses the admin's services and permission checks, and its order and web-only parts are open questions.
- 2026-12-15: The last Channel Parity gaps of the Mini App are closed (user: "готово) можешь продолжать) слил в мастер" after Claude named them as the next step). A client sees unpaid penalties with a total in the profile (`GET /client/debts`, `finance.selectors.outstanding_penalties_for_client`, as the bot's "Debts") and switches broadcasts off or on there (`PATCH /client/profile` `marketing_opt_out`, `clients.services.set_marketing_opt_out`). Staff see messages to clients that did not arrive (`GET /master/failed-notifications`, and `failed_notifications` on the booking card) and send them again through `notifications.services.resend_failed_notification`; the booking card and the Salon client card show the recent history the admin cards show (`audit.presentation.appointment_activity_rows`, `client_activity_rows`, which the admin now uses too). Decided by Claude while building: a resend from the Mini App is left to the worker's next pass, as in the admin (the bot sends at once because it holds the bot connection); a team member lists failed messages only for bookings on the calendars it views, as the home count already did, and resends only where it has `bookings.message`; a repeated resend gets `409 notification_not_failed`; the history shows only bookings on the member's calendars and penalty lines only with the penalties right; titles come in the app language from the admin's translations; the home's failed count became a row that opens the list. Also: the Ukrainian admin wording "Пенальті" became "Штраф" in two strings, matching the rest of the interface.
- 2026-12-15: Conversations reach the right master and live in the Mini App (user: "да начинай" to "переписка с клиентами, чтобы сообщения шли нужному мастеру"). The owner keeps getting every client message; in addition each joined team member whose `bookings.message` covers the client (`all`, or `own` when the client has a booking on the member's calendar) gets a copy as a `master_client_message` notification (new nullable `ScheduledNotification.conversation_message`, migration `notifications.0018`), with the bot's reply button, re-checked at delivery. The Mini App gets a staff inbox and conversation (`/master/conversations`), a client thread (`/client/messages`), a home row for messages of the last 3 days and "Написати" on a client card. Decided by Claude while building: the owner is not dropped when a master gets the copy (the owner sees everything, as with other master notifications); copies are due at once like the message itself; the inbox keeps no read marks yet. Also: the staff API refuses a client session before any lookup on the Salon endpoints too, and the guard test now covers `/salon/`.
- 2026-12-15: Staff create bookings from the Mini App (user: "да начинай" to the proposed next step). Endpoints `GET /master/booking-options`, `/master/booking-slots`, `POST /master/appointments` call `appointments.services.create_manual_appointment_with_client`. Two rule changes in that service, so the admin and the Mini App agree: catalog lines take the salon master's own price and duration (as client bookings already did; a typed price or duration still wins and counts as an override against those terms), and a master who does not do a service cannot get it in a manual booking; and the new client made with a booking needs only the right to manage bookings on that calendar (`clients.services.create_client_for_new_booking`), since the client then has a booking there, while adding a client alone still needs client cards for every master. Decided by Claude while building: free times are offered as a hint and any time may be typed, as in the admin.
- 2026-12-15: Salon tab, part 4: booking and bot settings (`/api/app/v1/salon/settings`). `schedule.services.update_schedule_settings`, `notifications.services.update_partner_notification_settings`, `replace_partner_reminder_rules` and `finance.services.update_penalty_settings` now check `salon.settings` instead of owner-only access. Partner details (name, time zone, languages), the bot token, the bot's texts, broadcasts and imports stay in the web admin, as the user chose. Each settings card asks before saving (the requirement for critical settings).
- 2026-12-15: Salon tab, part 3: finance (`/api/app/v1/salon/finance`, `/salon/expenses`). `finance.services.create_expense`, `update_expense`, `delete_expense` now check `finance.reports` for every master instead of owner-only access. Decided by Claude while building: a role with `finance.reports` for its own calendar sees its own master row (visits, services income, no-shows, bookings ahead) but no salon totals, penalties or expenses; the by-master table shows only in a salon; without a date the report uses the salon's today.
- 2026-12-15: Salon tab, part 2: clients (`/api/app/v1/salon/clients`, `/salon/penalties/{id}/paid|waive`). `clients.services.update_client_profile` now checks `clients.view` on that client (`team.access.ensure_client_permission`: an `own` grant needs a booking on the member's calendar) and `create_manual_client_profile` `clients.view` for every master, instead of owner-only access; client merges stay the owner's in the admin. Decided by Claude while building: editing a client card uses the "Client cards" right (there is no separate edit right); a card the role may not see reads as not found; a role whose only Salon section is clients (the Master preset) gets a Clients tab rather than a Salon tab; a role that sees only some calendars gets the client's visits, spending, debts and penalties from those calendars, not salon-wide figures.
- 2026-12-15: The owner runs the salon from the Mini App (user: "Вкладка в том же приложении", sections "Мастера и услуги, Клиенты, Финансы, Настройки записи и бота", web-only "Токен, тексты, рассылки, импорт"). Part 1 built: a Salon tab ("Бізнес" for a solo master) with masters and the service catalog, API under `/api/app/v1/salon/` (`apps/app_api/salon.py`). So that the Mini App and the admin share one rule, `schedule.services.create_master`, `update_master`, `set_master_service_terms` now check the team right `salon.masters` and `catalog.services` (categories and services) the right `salon.services` through `team.access.ensure_team_permission` instead of owner-only `ensure_partner_access`; the owner passes as before, and the web admin stays the owner's. The team (members, roles) stays owner-only; from the Salon tab the owner can invite a master, which adds a team member with the preset Master role for that calendar once and then only renews the link. Decided by Claude while building: own price and duration fields stay folded until used; reordering masters writes each changed master's position through `update_master`.
- 2026-12-15: Moving a booking to another master is offered in the bot and the Mini App as well as the admin, with the booking's price and duration kept (user: "вариант А - как в админке. вообще наш код должен бы дергать сервисы - что бы не было расхождения поведения с мини апп, бота или админки", "да делать"). All three channels list masters through `appointments.master_moves.master_move_options` (services, the person's right to manage that calendar, free time) and move through `move_appointment_to_master`; the admin form now lists only free masters too. The bot asks in three steps (masters, confirmation, move; callbacks `mw:mv`, `mw:mvto`, `mw:mvgo`, the last two with base64url ids to fit Telegram's 64 bytes) with three new system texts (`master.workspace_move_choose`, `master.workspace_move_confirm`, `master.workspace_move_done`; registry 185 keys, 97 editable). The Mini App card shows the booking's master in a salon and a move panel.
- 2026-12-15: Salons phase 4, the owner's overview (user: "можешь приступать к фазе 4", "можешь продолжать по шагу 4"). Built: the Salon day admin page (`/partner/calendar/day/`, a column per active master with hours, blocked time and bookings); moving a booking to another master from its admin card (`appointments.master_moves`); a By master table in the finance report (`finance.selectors.finance_report_by_master`); the Mini App lists name each booking's master and take a `master` filter. Decided by Claude while building, open to change: a move keeps the time, services, price and duration (only the master changes), so no re-pricing or rescheduling happens in the same step; only a future requested or confirmed booking can move, and only to a master who does every service, works then (near-fit tolerance as elsewhere) and is free; a pending proposal must be cancelled first; the person needs the bookings manage right on both calendars. The client gets a new editable text `appointment.master_changed` (with the master line); the new master, when joined, gets `master.appointment_assigned` (editable); the owner gets no handover notice, since the owner or their staff made the move; the reminder before the booking follows the booking to the new master (registry 182 keys, 97 editable; notification types in migration `notifications.0017`). Finance by master splits only services (completed visits and upcoming confirmed bookings); penalties and expenses stay salon-wide. The move is admin only for now; the bot and the Mini App can call the same service later. Also: every audit event now has a translated activity title (team, masters, Mini App settings and others fell back to raw English), with a test that keeps it so.
- 2026-12-11: Salons phase 3, part 4: work notifications reach the team. The owner keeps every master notification (the user's choice: the master gets the request, the owner a copy); a joined member gets a copy when their role covers the booking for the matching right (requests, bookings, manage for moves, messaging for failed deliveries, penalties); reminders go to the booking's own master, and to the owner only for calendars without a joined master; digests are per person. Copies are rows with `ScheduledNotification.team_member` (migration `notifications.0016`), re-checked against the role at delivery, never continue the stale-request series, and their failures are not shown to the owner. Client conversations stay with the owner for now.
- 2026-12-11: Salons phase 3, part 3: the team works in the Mini App by role. A member who joined signs in with the master role and never becomes a client; `/me` returns the role, rights and openable calendars; lists, counts, cards, proposals and conflicts follow the role; the calendar and schedule writes take a `master` (own calendar by default) and a calendar opened with only the hours right shows no bookings. The app shows a strip of masters, which also gives the owner every master's calendar (before, the Mini App showed only the first master), and hides tabs and hour editing the role does not allow. The bot now offers members the app button.
- 2026-12-11: Salons phase 3, part 2: the team works in the bot by role. Staff are the owner's contact or an active member who joined (`bot.selectors.staff_contact_for_user`); lists and counts cover the calendars the role may see, a booking card offers only allowed actions, and the bot language (the salon's) needs the salon settings right. Rights are enforced in the services, not only in the bot: appointment status and request decisions, notes, proposals, direct changes, penalties, client messages, resending reminders, working hours and blocked time (shared templates need the right for every master), and conflict decisions check `team.access`; the owner passes every check as before. The master Mini App stays the owner's until part 3.
- 2026-12-11: Salon staff get roles with rights instead of fixed master rights (user: "а вообще я думаю лучше сделать права доступа", "что бы можно было назначать, кто что может, роли были"). Answers the same day: preset roles plus own roles; roles apply in the bot and the Mini App while the web admin stays the owner's; a person may have no own calendar (a front desk); rights for bookings and requests, working hours, clients and finance, and the salon. Earlier answers kept: a person joins by an invitation link; requests go to the booking's master with a copy to the owner. Built as phase 3 part 1: app `team` with `Role` (rights as `{code: own|all}`) and `TeamMember` (role, optional own calendar, a platform user without admin access, a linked Telegram account), migration `team.0001`; presets Administrator and Master; `team.access` checks (owner has everything, a member's role applies at once, a suspended salon is read-only); the Team admin pages; `/start team_…` in the bot (two system texts, registry 180 keys). This replaces the planned `BookingResource.user`, the `master` contact role and `requests_handled_by`.
- 2026-12-11: Salons phase 2, part 3 (done): messages name the master in a salon. One delivery hook ends every scheduled notification about a booking, to the client or the owner, with the master line, so partner-edited texts need no new placeholder and stay valid; the owner's morning digest names the master per line; the bot's booking lists, details, and "booked" message show it. The line is a new editable content key `appointment.master_line` (registry 178 keys, 95 editable) because salons name their masters differently (a barbershop says "барбер"). Solo masters' messages are unchanged.
- 2026-12-11: Salons phase 2, part 2: the Telegram bot gets the master step in both booking orders, matching the Mini App (user: "можешь продолжать"). The chosen master ("any" or a master) lives in the booking FSM state and is checked again on every tap; after a time is picked the concrete master travels as a fifth callback part (a 12-character id prefix, unique within one salon), so the confirmation, a typed comment or phone, and the booking use the master shown on the time. Changing services in service-first order forgets the master; a solo master's bot keeps the old flow and callbacks. Also fixed: the bot's "next page" of times built `bk:slots:<date>:<source>:<page>` while the handler reads `<date>:<page>:<source>`, so a client could not page past the first times of a day.
- 2026-12-11: One product for any business (user: "нужно что б через наше приложение мог и салон вести бизнес и соло мастер - любой"): every feature works for a solo master and for a salon, and a solo master sees no salon step while they have one working master. Salons phase 2, part 1: the booking engine and the App API take a master or "any free master"; a master's own terms are the line's standard terms (no "changed by the master" marker); "any master" offers each start time once with the first suitable master in the salon's order, preferring a normal fit over a near-fit; the Mini App has the master step in both booking orders; Bot > Booking sets the order and "any master". The client confirms the master shown on the slot, so a booking never silently moves to another master.
- 2026-12-11: Salons phase 1 (same branch): a master is a `BookingResource` with a short client-facing `description`; per-master service terms are `schedule.MasterService` rows that record only exceptions (a master performs every service at catalog terms until the owner unticks it or sets an own price or duration), so solo partners need no data migration and new masters or services need no setup; the model sits in `schedule` because it describes a calendar's capabilities. The salon's first master (the default resource) cannot be switched off, nor a master with requested or confirmed bookings ahead. The owner manages masters on a new admin page; the booking settings `booking_flow` and `offer_any_master` exist with defaults and get their admin fields and effect in phase 2.
- 2026-12-11: Salons (several masters under one partner) move from a future direction to an approved plan (user: "можешь приступать к салонам"; `docs/spec/SALONS_PLAN.md`). User answers: (1) the booking order is a salon setting, "service, then master" with an "any free master" choice or "master, then that master's services"; (2) one salon catalog, each service lists the masters who perform it, with an optional own price and duration per master; (3) masters other than the owner work only in the Telegram bot and the Mini App (own calendar, appointments, requests, working hours), the web admin is for the owner; (4) who confirms booking requests and who is notified is a salon setting. A solo master stays a salon with one master and sees no change.
- 2026-11-09: Application images reinstall and validate the operating-system timezone database explicitly. Partner writes normalize the legacy input alias `Europe/Kiev` to canonical IANA `Europe/Kyiv`, and a data migration updates existing partner rows for modern Debian images where the legacy alias is no longer shipped.
- 2026-11-06: The master Telegram appointment detail shows the combined applied-penalty amount and offers a separate confirmed action that atomically marks every still-active application on that appointment paid. Completing an appointment never implies payment; duplicate payment callbacks are idempotent, and existing per-penalty audit and client notification behavior remains authoritative.
- 2026-11-05: The client Telegram profile exposes partner-scoped marketing preferences. Unsubscribing changes only `ClientProfile.marketing_opt_out`; appointment notifications and manual master messages remain enabled, and the client can subscribe again from the same screen.
- 2026-11-05: The client Telegram profile exposes outstanding penalties separately from appointment history. The list includes unpaid and applied-but-unsettled debt, excludes paid/waived penalties, paginates at five rows, shows the full outstanding total, and offers the general contact-master action.
- 2026-11-05: A client may edit their partner-scoped name, phone, and `extra_client_text` from the Telegram profile. These narrow runtime services cannot edit `private_master_note`; explicit clear actions are available for optional fields, and the same Telegram identity's profiles under other partners remain unchanged.
- 2026-10-08: `IMPLEMENTATION_PLAN.md` is approved with `IMPLEMENTATION_PLAN_APPROVED`.
- 2026-10-08: BoteraMaster implementation direction starts from a clean Django project and treats TableOS as a reference implementation, not a codebase to copy wholesale.
- 2026-10-08: Even after implementation-plan approval, application code, migrations, AGENTS.md, and project skills remain gated by the next explicit implementation/project-rules approval step.
- 2026-10-08: BoteraMaster, BoteraMarket/TableOS, Partnership, and Discovery should remain separate products/projects; they may start on the same VPS/Compose stack but must not be merged into one product monolith.
- 2026-10-08: BoteraMaster should include a minimal integration/outbox layer early: it records domain facts as integration events and delivers them later, without blocking core booking/appointment flows on Partnership availability.
- 2026-10-08: BoteraMaster must not contain Partnership rule-engine logic; future partner-program panels in BoteraMaster/BoteraMarket should behave as clients of the separate Partnership project.
- 2026-10-11: Root `AGENTS.md` project rules are approved with `PROJECT_RULES_APPROVED`.
- 2026-10-12: Foundation milestone implementation started on branch `G-foundation-milestone-someNumber` after explicit user approval.
- 2026-10-12: Foundation skeleton is implemented with clean Django project structure, local Compose config, base helpers, security/masking helpers, minimal diagnostics and integration outbox contracts, and focused foundation tests.
- 2026-10-12: Tenant And Admin milestone implementation started after explicit user approval.
- 2026-10-12: Tenant/Admin foundation includes partner owner membership, superuser-created partner + owner account service, partner-scope selectors/admin filtering, setup-required checks, runtime eligibility guard tests, and a tenant-scoped dashboard placeholder.
- 2026-10-12: Bot Runtime milestone implementation started after explicit user approval.
- 2026-10-12: Bot Runtime foundation includes BotInstance, encrypted token storage, token fingerprint duplicate safety, masked token display, status guards, explicit Telegram connection check, runtime config loading, simple polling command skeleton, partner context middleware shell, and focused runtime tests.
- 2026-10-12: Identity And Catalog milestone implementation started after explicit user approval.
- 2026-10-12: Identity/Catalog foundation includes shared TelegramIdentity, partner-scoped ClientProfile with communication flags, manual client creation and explicit Telegram linking support, partner-defined service categories/services, catalog setup-step completion, admin CRUD, bot pagination primitives, and focused identity/catalog tests.
- 2026-10-12: Schedule milestone implementation started after explicit user approval.
- 2026-10-12: Schedule foundation includes default solo-master BookingResource with immutable advisory lock key, partner schedule settings, availability windows, blocked time, reusable weekly templates, template application into concrete windows, slot generation with horizon/step/near-fit rules, schedule setup-step completion, admin adapters, and focused schedule tests.
- 2026-10-12: Appointment Core milestone implementation started after explicit user approval.
- 2026-10-12: Appointment Core foundation includes appointment and service-item snapshot models, requested/confirmed/final status transitions, manual confirmed appointments with custom one-off services, resource-scoped confirmed-overlap checks, a PostgreSQL advisory lock helper/wrapper, basic appointment admin actions, and focused appointment core tests.
- 2026-10-12: Client Booking Flow milestone implementation started after explicit user approval.
- 2026-10-12: Client Booking Flow foundation includes bot-facing booking service primitives for category/service pages, multi-service summary, available dates and slots, final auto/manual/near-fit appointment creation with service/slot revalidation, requested cancellation by client, profile language updates, client history/future appointment pagination, and Telegram-safe entity pagination caps.
- 2026-10-12: Notifications milestone implementation started after explicit user approval.
- 2026-10-12: Notifications foundation includes partner notification settings, default reminder rules, scheduled notification and delivery attempt records, appointment lifecycle scheduling through `transaction.on_commit`, quiet-hours adjustment, stale requested reminder repeats, idempotent dispatch with retry/backoff handling, terminal failure marking of partner-scoped clients as unreachable, failed reminder visibility, placeholder Celery task entrypoints, admin adapters, and focused notification tests.
- 2026-10-13: Reschedule And Proposal milestone implementation started after explicit user approval.
- 2026-10-13: Reschedule/Proposal foundation includes structured `AppointmentProposal`, `AppointmentProposalOption`, and `AppointmentProposalOptionItem` records, pending proposal superseding, requested-alternative acceptance into confirmed appointments, confirmed reschedule/change acceptance with fresh overlap checks and booking-resource lock, proposal expiry handling, service snapshot replacement for accepted appointment changes, admin adapters, and focused proposal tests.
- 2026-10-13: Penalties And Finance milestone implementation started after explicit user approval.
- 2026-10-13: Penalties/Finance foundation includes partner penalty settings, cancellation deadline persistence, penalty and penalty-application lifecycle records, late-cancel/no-show/late-arrival penalty creation services, applying selected unpaid penalties to appointment totals, release/settle/pay/waive flows, automatic release of active applications on appointment cancellation, manual expenses, partner timezone-aware finance reports, admin adapters, and focused finance tests.
- 2026-10-13: Content, Messaging, and Broadcasts milestone implementation started after explicit user approval.
- 2026-10-13: Content/Messaging/Broadcasts foundation includes system and partner template records, code-owned multilingual content defaults, placeholder validation and defensive rendering fallback, partner override reset, client-master conversation message records and delivery state, shared delivery attempts for notifications/broadcasts/messages, broadcast campaign/template/recipient records, marketing recipient filtering, per-recipient dispatch state with retry/backoff and terminal-failure handling, admin adapters, Celery placeholder entrypoint, and focused content/messaging/broadcast tests.
- 2026-10-13: Audit, Diagnostics, and Cleanup milestone implementation started after explicit user approval.
- 2026-10-13: Audit/Diagnostics/Cleanup foundation includes partner-visible audit events with six-month retention, platform diagnostics with component/severity taxonomy fields and redacted metadata, current worker heartbeat records with MVP stale thresholds, superuser-only diagnostic selectors/admin, cleanup allowlist for expired retained operational records, maintenance Celery task entrypoints, runbook management commands, and focused audit/diagnostics/cleanup tests.
- 2026-10-13: Master-facing Telegram delivery should use an explicit partner-scoped owner/master Telegram contact binding. The binding is created by a signed deep link opened in the partner's own bot; the bot token itself does not reveal the owner's Telegram account. A normal client `/start` must not make someone a master contact. MVP UI can start with one primary contact, while the model should stay expandable to additional recipients later.
- 2026-11-05: An already linked master opens a tenant-scoped Telegram workspace on `/start` rather than entering the client profile flow. The first operational workspace includes pending requests, today/tomorrow/upcoming appointment lists, appointment details, existing safe request actions, and language selection; business settings remain admin-only.
- 2026-11-05: Confirmed appointment details in the master Telegram workspace provide explicit-confirmation actions for cancel, complete, and no-show through the existing appointment service. Complete/no-show appear only after start; final-status correction stays in admin (superseded on 2026-12-10: the workspace also corrects final statuses with a required reason). A no-show penalty is offered separately when enabled, and direct client messages are queued through durable bot messaging rather than sent inside the callback.
- 2026-11-05: A linked master may propose up to five replacement times for a future confirmed appointment from Telegram when the client is reachable through that partner bot. Proposal creation revalidates every option, leaves the original appointment confirmed at its old time, and delegates acceptance/conflict safety to the existing proposal service. Manual/unreachable clients do not expose this bot action.
- 2026-11-05: For a started confirmed or completed appointment, the master Telegram workspace exposes late-arrival recording only when partner penalties are enabled and no late-arrival penalty exists. One text input carries minutes plus an optional note and calls the existing finance service, preserving threshold validation, duplicate protection, audit, and durable client notification.
- 2026-11-06: A verified master may view, add, replace, and explicitly clear an appointment-specific private note from the Telegram workspace. The note is never client-visible, does not require client confirmation or notification, and audit records only presence and character-count metadata rather than raw note text.
- 2026-11-06: Client and master Telegram appointment details render snapshotted service prices and durations, explicitly mark partner overrides, and bound the service-lines block so unusually large multi-service appointments cannot exceed the Telegram message budget.
- 2026-11-06: The Compose startup gate synchronizes and validates the complete code-owned multilingual system-template registry after migrations. The operation is transactional and idempotent, preserves partner overrides, and blocks long-running services if registry synchronization fails.
- 2026-11-06: Full tests inside Compose use dedicated `core.settings.postgres_test` settings. They retain the Compose PostgreSQL database while fixing the test UI language to English and Celery to eager mode, avoiding environment-dependent failures from the normal Ukrainian local runtime settings.
- 2026-10-13: Pilot Wiring milestone implementation started after explicit approval with `PILOT_WIRING_APPROVED`.
- 2026-10-21: Pilot booking wiring collects an optional client-visible comment before final creation and supports a partner-controlled `require_phone_for_booking` gate. The gate is enforced by the client-booking domain service, while the Telegram FSM preserves the selected services, slot, and comment until a valid partner-scoped client phone is saved.
- 2026-10-22: Manual-confirmation booking requests schedule an immediate durable master notification with safe confirm/decline/propose callbacks in addition to stale-request reminders. The Telegram proposal flow lets the verified partner contact select up to five freshly generated alternatives, review them, and create one durable `requested_alternatives` proposal. Pending alternatives pause stale-request reminders; client decline or partner cancellation resumes the next reminder sequence. Final acceptance still rechecks overlap under the booking-resource advisory lock.
- 2026-10-22: A client who rejects the master's requested-appointment alternatives can browse current dates/slots and select another time. The selection supersedes the pending proposal and follows current partner confirmation settings: a normal auto-confirm slot is confirmed under the booking-resource lock, while manual-confirm or near-fit keeps the same appointment requested and emits a revision-specific actionable master request with the next stale reminder.
- 2026-10-22: A client-created auto-confirmed appointment queues one idempotent durable notification for the partner's primary master Telegram contact after the appointment transaction commits. Partner-created manual appointments and later confirmation of `requested` appointments do not create this separate "new confirmed booking" notice.
- 2026-10-22: Master cancellation of a confirmed appointment, completion, and no-show each queue an idempotent durable client notification after commit. Request rejection keeps its separate message, manual clients without Telegram do not receive delivery records, and final-status corrections stale the superseded notice before queuing the corrected status.
- 2026-10-22: Exhausted client appointment reminders now create one durable master-facing failure marker linked to the source notification. The linked master receives business-safe Retry, Message client, and View client actions; callbacks re-resolve the source inside trusted partner scope, explicit retries reuse its delivery history, and obsolete markers become stale without duplicate delivery.
- 2026-10-22: Internal broadcast buttons are wired to existing client flows: `book` starts a fresh partner-scoped booking selection, while `my_appointments` opens the client's future appointments. The router answers with a new message instead of editing the campaign message so the actions work for both text and photo broadcasts.
- 2026-10-24: The partner appointment changelist is an operational view with partner-local
  start/end times, service snapshots, major-unit totals, local-date presets, and filters for
  service, category, and penalty state. Related filter choices remain constrained to the actor's
  trusted appointment queryset.
- 2026-10-24: The partner client changelist now shows masked contact data, Telegram connection
  state, the next active appointment in partner time, completed visit count, and unpaid penalty
  count. Operational filters and correlated annotations remain scoped by trusted partner access,
  while the partner column is reserved for superusers.
- 2026-10-24: Pilot catalog administration uses service-backed category/service writes, accepts
  client-facing prices in major units while preserving integer minor-unit storage, and exposes
  compact partner-scoped lists with category counts and explicit booking visibility reasons.
  Partner owners do not see redundant partner columns or foreign filter choices; superusers retain
  cross-partner context. Catalog records are archived through active/inactive state instead of
  physical deletion in the partner admin.
- 2026-10-25: Partner bot operations use one tenant-scoped Bot workspace with the approved
  Instance, Settings, Content, Notifications, Booking, and Penalties tabs. Instance actions keep
  token handling, connection checks, launch/pause rules, and signed master-contact links in bot
  services; the other tabs initially compose owner-module summaries and safe edit destinations.
- 2026-10-25: Bot token replacement, status changes, connection checks, and master Telegram link
  creation emit business-safe audit events without storing or displaying the raw token or signed
  link nonce.
- 2026-10-25: The Bot Content workspace exposes only code-owned editable keys, keeps UK/RU/EN
  overrides independent, validates placeholders before preview/save, and supports an explicit
  per-language reset to the system fallback. Content audit events store key/language metadata but
  never the partner-authored message or button text.
- 2026-10-25: The Bot Notifications workspace owns partner-facing quiet hours, morning digest,
  stale-request timing, and appointment reminder configuration. Reminder edits atomically
  activate the desired client/master rules and deactivate superseded rows instead of deleting
  delivery history; already scheduled notification records keep their existing due time.
- 2026-10-28: The Bot Booking workspace owns partner-facing confirmation mode, slot step,
  booking horizon, near-fit tolerance, cancellation deadline, and required-phone configuration.
  Complete updates pass through the schedule owner service in one transaction and emit one
  business-safe audit event describing the resulting booking rules.
- 2026-10-28: The Bot Penalties workspace owns partner-facing penalty enablement, configured
  late-cancellation/no-show/late-arrival amounts, and the late-arrival threshold. The workspace
  accepts UAH major units, converts them to integer minor units at the form boundary, and delegates
  the complete transactional update and audit event to the finance owner service.
- 2026-10-28: The Bot Settings workspace lets the partner owner change only the default bot
  language and partner timezone. Partner lifecycle status remains read-only there and continues to
  be controlled by setup/launch/superuser suspension workflows. Both the workspace and Partner
  admin delegate mutable defaults to one tenant-checked, locked, audited partner owner service.
- 2026-10-29: Partner onboarding uses one composed setup snapshot shared by the owner setup guide,
  Bot launch checklist, dashboard, and superuser Partner record. The guide links each required and
  operational step to its tenant-scoped configuration surface; partner selection is always derived
  from trusted memberships, while the existing superuser-only add form atomically creates the
  partner, owner account, membership, and module defaults.
- 2026-10-29: The single-host pilot Compose file publishes web, PostgreSQL, and Redis host ports on
  loopback only by default. Inter-container traffic stays on the Compose network; PostgreSQL and
  Redis must not be exposed publicly, and final public web ingress remains a separate reviewed TLS
  reverse-proxy/application-server decision.
- 2026-10-29: Pilot PostgreSQL backups use custom-format `pg_dump` archives with an immediate
  `pg_restore --list` verification and off-host storage. Restore rehearsals target a disposable
  database; restoring the active database remains an explicit incident operation with services
  stopped and a fresh pre-restore backup, not a one-click repository script.
- 2026-10-29: Production ingress dependencies are approved with
  `PRODUCTION_INGRESS_DEPENDENCIES_APPROVED`. The single-host production overlay uses Gunicorn for
  Django and pinned Caddy 2.11.7 for automatic TLS/static delivery. Only Caddy publishes public
  ports; Django, PostgreSQL, and Redis stay internal, and production containers run immutable image
  code without the local source bind mount.
- 2026-10-29: Production Django settings fail fast on development/short secrets, wildcard hosts, or
  missing HTTPS CSRF origins. Caddy/Gunicorn request access logs remain disabled by default because
  partner admin query strings can contain sensitive business data.
- 2026-08-06: Discovery mode started with no application code, Django project, dependencies, models, migrations, final architecture, final AGENTS.md, or project skill allowed before explicit approval.
- 2026-08-06: BoteraMaster is initially explored as a Telegram-first CRM/scheduling assistant for masters and small service businesses.
- 2026-08-06: Initial product focus is beauty masters working by appointment.
- 2026-08-06: First MVP user is a solo beauty master without a team.
- 2026-08-06: TableOS is in scope as a reference project to study for partner setup, bot setup, configurable bot texts, and flexible bot behavior.
- 2026-08-06: In MVP, partner means a solo master.
- 2026-08-19: MVP partner onboarding is controlled by superuser.
- 2026-08-19: Superuser creates the partner and partner admin account, then gives login/password to the partner.
- 2026-08-19: Public/self-service partner registration is outside MVP.
- 2026-08-19: Partner must complete minimum setup before bot launch: bot token, language, timezone, at least one service category/service, at least one availability window, and booking confirmation mode.
- 2026-08-19: Other settings can start from defaults at launch.
- 2026-08-19: Setup should have a draft/setup-required state so the bot does not run for clients before required setup is complete.
- 2026-09-22: Partner admin should show an onboarding checklist/setup guide for minimum launch steps.
- 2026-09-22: While setup is incomplete, client booking/profile flows are unavailable; the bot may show a short system-only "being configured" message.
- 2026-09-22: After minimum setup is complete, the partner can launch the bot without final superuser approval.
- 2026-09-22: Superuser admin should show setup-required partners and missing setup steps.
- 2026-09-22: If an active partner later removes all services or availability windows, the bot remains active and shows suitable empty states.
- 2026-08-06: Each partner/master should have their own Telegram bot.
- 2026-08-06: Partners provide their Telegram bot token; BoteraMaster operates the bots through polling.
- 2026-08-19: Bot configuration should be split conceptually into Bot Instance and Bot Settings.
- 2026-08-19: Bot Instance represents technical Telegram connection/runtime state: token, operational status, runtime eligibility, last error, and health/activity.
- 2026-08-19: Bot Settings represent partner-controlled behavior/content: languages, texts, buttons, reminders, quiet hours, booking rules, required fields, cancellation rules, and penalties.
- 2026-08-19: Bot/settings configuration is admin-only in MVP, not controlled through the Telegram bot.
- 2026-08-19: Admin UX should expose one main `Bot` section with tabs: Instance, Settings, Content, Notifications, Booking, and Penalties.
- 2026-08-19: Partner should see bot health/status in admin, including operational status, last startup/runtime error when present, and last successful polling/activity timestamp when available.
- 2026-08-19: Partner can switch their own bot between `active` and `paused`; `suspended` is superuser-only.
- 2026-08-19: When status is `error`, partner can trigger an admin connection/configuration check to revalidate token/configuration and see the current error.
- 2026-08-19: In MVP, because runtime does not hot-reload, a successful check may still require runner restart/redeploy before live polling actually changes.
- 2026-08-19: Critical partner settings require warning/confirmation before saving.
- 2026-08-19: Critical setting warnings use normal confirmation modals; typed confirmations are not required in MVP.
- 2026-08-19: Settings screens may show short local change history, while full settings history remains in the partner-visible activity/audit log.
- 2026-08-06: Multiple bots for one partner may be considered only as a custom/paid extension.
- 2026-08-06: Client-facing language should use "master"; platform/back-office language can use "partner".
- 2026-08-06: Partner-scoped settings are partner-editable; global application settings are superuser/platform-admin-only.
- 2026-08-06: Mandatory bot settings include message texts, button labels, auto/manual confirmation, reminder/notification timings, and phone requirement.
- 2026-08-06: Internal documentation/code naming should use `partner` for the tenant boundary.
- 2026-08-06: The partner can self-manage their own bot token.
- 2026-08-10: Obviously invalid bot tokens should be blocked at save time. Tokens that pass save-time validation but fail Telegram/runtime startup should put the bot into `error`.
- 2026-08-06: MVP partner-side role is owner/master only; additional partner roles are deferred.
- 2026-08-06: Bot multilingual behavior is required in MVP: clients choose language in their personal area, and partners choose their own language in admin and bot personal area.
- 2026-08-06: Required client data for booking should be configurable per partner.
- 2026-08-06: Client personal area MVP includes a client card/profile, editable/displayed client data, visit count, and an additional free-text field.
- 2026-08-06: Partner can manage services, prices, schedule, blocked time, appointments, clients, bot texts, button labels, and reminder/notification behavior for their own bot.
- 2026-08-06: MVP languages are Ukrainian by default, with Russian and English available as choices.
- 2026-08-06: Client personal area MVP includes future appointments, appointment cancellation, and visit history.
- 2026-08-06: "Repeat previous service" is deferred beyond MVP.
- 2026-08-06: Default client fields should be minimal; partner-required additional fields are filled by the client only when needed.
- 2026-08-06: Client personal area MVP includes direct contact with the master.
- 2026-08-06: Client history should show full appointment/visit history, including completed, cancelled, and no-show records.
- 2026-08-06: Default client fields include name, phone, language, automatically captured Telegram identity, Telegram username if available, Telegram Premium status if available, and booking comment. Date of birth is not required in MVP by default.
- 2026-08-06: Partner defines cancellation restrictions, such as "not later than N hours before appointment".
- 2026-08-06: Partner may configure a late-cancellation penalty, such as adding 20 UAH to the next visit.
- 2026-08-06: Client-to-master contact in MVP should happen through bot-mediated messages.
- 2026-08-06: Multilingual partner text/button overrides use system defaults per language when an override is empty.
- 2026-08-06: Late-cancellation penalties are real monetary add-ons to the next visit and are visible to both master and client.
- 2026-08-06: No-show marker is required in MVP.
- 2026-08-06: MVP currency is UAH.
- 2026-08-06: Initial idea was that late-cancellation penalties are added to the next appointment total. Refined on 2026-08-08: unpaid penalties accumulate, but the master chooses which penalties to apply to a current appointment.
- 2026-08-06: Multiple late-cancellation penalties accumulate.
- 2026-08-06: Master replies to client messages through the bot.
- 2026-08-06: The master separately marks whether a penalty was paid.
- 2026-08-06: Client-to-master messages can be initiated from the client personal area without being tied to a specific appointment.
- 2026-08-10: MVP client-master conversations are scoped to `partner + client`.
- 2026-08-10: Master receives client messages through the partner bot/admin Telegram context.
- 2026-08-10: Client receives master replies from the partner/master bot.
- 2026-08-10: If client blocks the bot, master reply failure is shown as "message not delivered" and the client is marked unavailable for this partner bot.
- 2026-08-10: MVP does not need a separate "close dialog / do not write me" action. Marketing unsubscribe is separate from service/manual messages.
- 2026-08-06: Manual prepayment by payment details/requisites is deferred beyond MVP, but the desired future flow is that the master receives a notification/request and confirms prepayment with an inline button.
- 2026-08-06: The master can manually waive/remove a penalty.
- 2026-08-06: Penalties are shown as a separate line in income/revenue reports.
- 2026-08-06: MVP appointment statuses are `requested`, `confirmed`, `cancelled_by_client`, `cancelled_by_master`, `completed`, and `no_show`; no separate `rejected` status is required for now.
- 2026-08-06: Auto-confirmed bookings start as `confirmed`; manually confirmed bookings start as `requested`.
- 2026-08-06: Initial idea was that if two clients try to book the same slot concurrently, the second receives a "time already occupied" response. Superseded on 2026-08-08 for manual-confirmation `requested` appointments.
- 2026-08-06: Confirmed MVP transitions are `requested -> confirmed`, `requested -> cancelled_by_master`, `requested -> cancelled_by_client`, `confirmed -> completed`, `confirmed -> no_show`, `confirmed -> cancelled_by_client`, and `confirmed -> cancelled_by_master`.
- 2026-08-06: If a client cancels a `requested` appointment before master confirmation, it becomes `cancelled_by_client`.
- 2026-08-06: Created appointments preserve the booked service price even if the partner later changes the service price.
- 2026-08-06: If schedule changes create conflicts with existing appointments, the system asks the master to process those conflicts.
- 2026-08-06: Created appointments also preserve booked service duration; changing service duration affects only new appointments.
- 2026-08-06: For schedule conflicts, the master should see a list of conflict appointments and actions: leave as is, propose reschedule, cancel, or message the client.
- 2026-08-06: When proposing a reschedule, the master can send concrete alternative slots; if they do not fit, the client can choose another available slot or cancel.
- 2026-08-06: Bulk actions for conflict appointments are included in MVP.
- 2026-10-23: `Leave as is` persists a partner-scoped acknowledgement for the current schedule-conflict fingerprint rather than changing the appointment. Matching acknowledgements hide active markers/counts, explicit reopen removes the decision, and relevant schedule/appointment changes make a stale decision visible again.
- 2026-10-23: Schedule conflict keep/reopen actions support bounded bulk selection in MVP and create partner-visible audit events.
- 2026-10-23: Active schedule conflicts support a bounded bulk action that asks Telegram-linked
  clients to choose another time through the existing client reschedule flow. The current
  appointment remains `confirmed`; manual clients without Telegram are reported and skipped.
- 2026-10-23: Schedule-conflict reschedule requests are durable and idempotent per conflict
  fingerprint. Queued requests become stale when the conflict resolves, changes, is kept as is,
  or the appointment is no longer future and confirmed.
- 2026-08-06: Client reminder intervals are configurable by the partner in MVP.
- 2026-08-06: Master reminders before appointments are configurable by the partner in MVP; the partner may enable/disable them and choose timing.
- 2026-08-06: If a client reminder is not delivered, the master should see/know about it so they can act.
- 2026-08-06: Default client reminders for a new partner are enabled at 24 hours and 2 hours before the appointment.
- 2026-08-06: Default master reminder before an appointment is 45 minutes.
- 2026-08-06: Initial idea was that if a client reminder is not delivered, the master sees an immediate bot notification and the appointment shows a "reminder not delivered" status/marker. Refined on 2026-08-10: notify after automatic retries are exhausted where practical.
- 2026-08-06: Failed reminder notification includes inline actions: retry sending, write to client, and view client.
- 2026-08-06: Morning daily appointment digest for the master should be included in MVP as a simple message.
- 2026-08-06: Failed reminder retry can be triggered without a limit/cooldown.
- 2026-08-06: Morning digest time is configurable by the partner in bot settings.
- 2026-08-06: Default morning digest time is 08:00 in the partner timezone.
- 2026-08-06: If the master has no appointments today, the morning digest still sends a "no appointments today" message.
- 2026-08-06: Master reminders before appointments are sent for every `confirmed` appointment when enabled.
- 2026-08-06: Client reminders are sent only for `confirmed` appointments, not for `requested` appointments.
- 2026-08-06: If a `requested` appointment remains unprocessed longer than a partner-configured interval, the bot reminds the master that a client wants to book and the request is still unhandled.
- 2026-08-06: Default unprocessed `requested` reminder interval is 3 hours.
- 2026-08-06: Repeated reminders for unprocessed `requested` appointments should use a decreasing interval pattern: first after the configured interval, then after half of that interval, then after a quarter of that interval. For the default 3-hour interval, repeats would be after 3 hours, then 1.5 hours, then 45 minutes.
- 2026-08-06: Repeated reminders for unprocessed `requested` appointments should respect partner quiet hours.
- 2026-08-06: Quiet hours are required in MVP for both partner/master notifications and client notifications.
- 2026-08-06: Audit log is required in MVP and should be partner-scoped: partners see logs for their own area, while superuser/platform admin sees all logs.
- 2026-08-06: Required audit events include appointment creation/update/cancellation, appointment status changes, penalties, reminder send/failure events, and client-master messages.
- 2026-08-06: Partner-visible audit log contains only events that concern the partner's own area; internal technical payloads and platform-wide diagnostics are platform-only.
- 2026-08-19: MVP should provide a separate partner-visible activity log/journal screen; appointment/client cards may also show related local history.
- 2026-08-19: Partner-visible audit also includes expense creation/update/deletion, broadcast creation/scheduling/start/cancellation/completion/failure, and partner bot/settings changes.
- 2026-08-19: Partner-visible business audit logs are retained for 6 months by default.
- 2026-08-19: Superuser-visible system/audit logs include technical errors from bot runner and background jobs, with sensitive data masked.
- 2026-09-22: Sensitive/destructive partner actions must be audited, including appointment cancellation, no-show marking, penalty changes/payment/waiver, expense changes/deletion, bot token/settings changes, and corrections after final status.
- 2026-09-22: Partner-visible Activity Log entries should be business-friendly and should not expose raw technical payloads.
- 2026-10-24: The partner Activity Log is a read-only, partner-scoped journal
  with business-area filters, curated event labels, partner-local timestamps,
  safe whitelisted details, and links to known surviving business records.
- 2026-10-24: Raw event keys, target identifiers, and masked payload JSON are
  hidden from partner users. Superusers may inspect the already-redacted
  technical context in a collapsed support-only section; audit history cannot
  be edited or deleted through admin.
- 2026-10-24: Appointment creation emits `appointment.created` in the same
  transaction as the appointment and its service snapshots, so the activity
  history begins with the source business action.
- 2026-09-22: Audit reason is required for correction-flow actions after a final appointment status.
- 2026-09-22: For master cancellation, penalty waiver, and expense deletion, reason is optional in MVP unless a later policy makes it required.
- 2026-09-22: Appointment service item/line records are used for every appointment, including one-service appointments.
- 2026-09-22: Custom/manual one-off services do not automatically enter the partner's service catalog; they remain appointment item lines unless the partner separately creates a catalog service.
- 2026-09-22: Penalty applications should be represented separately from penalties and appointments so applying a penalty to an appointment stores an applied amount snapshot.
- 2026-09-22: If an appointment with an applied unpaid penalty is cancelled before payment/settlement, the penalty application is cancelled/released historically and the penalty returns to `unpaid`.
- 2026-09-22: Appointment proposal storage starts with one typed unified `AppointmentProposal` concept instead of three separate proposal concepts, covering master reschedule proposals, requested-appointment alternative slots, and client-visible appointment change proposals.
- 2026-09-22: MVP `AppointmentProposal` types are `reschedule_confirmed`, `requested_alternatives`, and `appointment_change`; service/price/duration/text-only client-visible edits are included in `appointment_change`.
- 2026-09-22: MVP `AppointmentProposal` statuses are `pending`, `accepted`, `declined`, `expired`, `cancelled`, and `superseded`.
- 2026-09-22: Creating a new proposal for an appointment should supersede any older pending proposal for that appointment.
- 2026-09-22: Proposal options/slots should be represented as separate structured records such as `AppointmentProposalOption`, not only as embedded JSON.
- 2026-09-22: Proposal metadata belongs on `AppointmentProposal`; proposed variants belong on `AppointmentProposalOption`; proposed service/price/duration changes belong on typed option item rows such as `AppointmentProposalOptionItem`.
- 2026-09-22: Business-critical proposed appointment values should be stored in typed fields/rows. Small structured metadata may exist for display/runtime convenience, but it should not be the only source for important proposed changes.
- 2026-08-06: Sensitive data includes bot tokens, client phone numbers, client-master messages, and master notes about clients.
- 2026-08-06: Visit history and penalties are not considered highly sensitive by default, but still belong to partner-scoped client/business data.
- 2026-08-06: Future engineering preference: comments are welcome for hard-to-understand logic and deliberate workarounds.
- 2026-08-06: Future testing preference: prioritize important, fragile, business-critical, and foundational behavior rather than every trivial detail.

- 2026-08-07: Default quiet hours for both clients and partners are 22:00-08:00 in the partner timezone.
- 2026-08-07: If a reminder falls inside quiet hours, it should be sent immediately after quiet hours end.
- 2026-08-07: Initial minimum interval for repeated unprocessed-request reminders was 30 minutes. Superseded on 2026-08-10 by 5 minutes.
- 2026-08-07: After saving, partners should not see the full bot token; the UI should show only a safe status or encrypted/masked representation.
- 2026-08-10: Bot tokens should be stored encrypted.
- 2026-10-02: Bot tokens are stored only encrypted at rest; raw token values are allowed only during input/replacement and runtime decrypt.
- 2026-10-02: Bot token UI after save shows only status/masked representation, never the full token.
- 2026-08-07: Masters can see full client phone numbers when needed in their own client context, but phone numbers should not be unnecessarily exposed elsewhere.
- 2026-08-07: Phone numbers can be stored in normal usable form in the database, subject to access controls and log hygiene.
- 2026-10-02: Client phone is stored normalized/usable; full phone is shown to the owning master in client cards, appointment details, and communication contexts, while broad UI lists should mask/shorten it where full display is not needed.
- 2026-08-07: The partner/master sees client-master conversations for their own clients.
- 2026-08-07: Superuser/platform admin may access client-master conversations for support and incident investigation.
- 2026-08-07: Master notes about clients are visible only to the master/partner, not to the superuser by default.
- 2026-08-10: Sensitive values may appear in logs only in masked/redacted form. Bot tokens, phone numbers, message text, and private notes must not be logged raw.
- 2026-10-02: Client-master message text is stored as partner-scoped business data for conversation history/support, but raw message text must not be written to technical logs.
- 2026-10-02: Partner-visible audit may record message events without full raw message text; short masked/previews are acceptable when useful.
- 2026-10-02: Master private notes are partner-scoped sensitive business data visible to the partner/master; raw private note text must not be written to logs or audit payloads.
- 2026-10-02: Superuser does not need a casual/default UI for reading master private notes, though technical/support access may exist for incident handling.
- 2026-10-02: A shared masking/redaction helper should cover bot tokens, phones, message text, private notes, and raw external payloads before platform diagnostics/errors/logs.
- 2026-10-02: Raw Telegram payloads should not be stored without filtering/masking.
- 2026-10-02: Sensitive-data helper strategy is approved. Bot tokens use a `cryptography` authenticated-encryption wrapper, preferably Fernet/MultiFernet, with key-ring keys from environment/secret storage and `token_encryption_key_id` for future rotation.
- 2026-10-02: Duplicate active bot token detection uses a non-reversible keyed HMAC/fingerprint with a separate secret such as `TOKEN_FINGERPRINT_KEY`; do not compare raw tokens or deterministic ciphertext.
- 2026-10-02: Client phone numbers, client-master messages, and master private notes are not app-field-encrypted in MVP. They remain normalized partner-scoped business data protected by access control plus masking/redaction from logs, diagnostics, audit payloads, exceptions, and raw external payload persistence.
- 2026-08-10: MVP does not require audit events for every superuser conversation view.
- 2026-08-07: Appointment/request comment text is separate from private master notes and is visible to both client and master.
- 2026-08-07: Data export is not required in MVP.
- 2026-08-10: Future sensitive data export requires a separate approved decision.
- 2026-08-07: Client self-service data deletion request through the bot is deferred beyond MVP.
- 2026-08-07: Initial real usage may start with only a few masters, including at least one interested nail master; MVP should still leave room to scale beyond the first few users.
- 2026-08-07: Initial load target can use 50 partners, 500 appointments per day total, and 10 active bots as a reasonable early benchmark, while preserving room to scale higher later.
- 2026-08-07: Client and appointment data should be stored indefinitely while the partner is active.
- 2026-08-07: If a partner disconnects, stops paying, or is suspended/frozen, their bot should stop and their data should be retained.
- 2026-08-07: MVP readiness includes partner/bot setup, partner-scoped admin isolation, service/schedule/bot/reminder settings, client registration, booking, cancellation, rescheduling, partner-side appointment processing, notifications, reminders, client personal area, and basic broadcasts.
- 2026-08-07: Broadcasts are needed in MVP.
- 2026-08-07: MVP broadcasts support filters: all clients, long-absent clients, clients who had a specific service, clients with future appointments, and clients without future appointments.
- 2026-08-07: Broadcasts can be sent immediately or scheduled for later.
- 2026-08-07: Clients can unsubscribe from marketing broadcasts while still receiving service appointment notifications.
- 2026-08-07: Broadcast content should support text, photo, and buttons, including a desired "Book" button.
- 2026-08-07: MVP broadcast buttons are enough with: "Book", "My appointments", and external link.
- 2026-08-07: Partner should not have a strict business limit like "one broadcast per day" in MVP.
- 2026-08-07: Broadcast delivery must respect Telegram limits and handle Telegram rate limiting, including possible `429` responses; large recipient lists may take a long time to send.
- 2026-08-07: Broadcast sending should be paced, for example through queued sending with small delays between messages.
- 2026-08-07: Partner should see broadcast statistics. MVP statuses should be `queued`, `sent`, and `failed`; `delivered` should not be promised if Telegram does not provide reliable delivery confirmation.
- 2026-08-07: Broadcasts can be composed manually, and partners should be able to save reusable broadcast templates.
- 2026-08-07: The "long-absent clients" filter period is chosen by the partner.
- 2026-08-07: Broadcast buttons should be supported generally, with exact button types expandable over time.
- 2026-08-07: Broadcast recipients should include only clients who have not unsubscribed from marketing broadcasts.
- 2026-08-07: If a client blocks the bot, the client should be marked unavailable for broadcasts, while their profile and history remain stored.
- 2026-08-07: Broadcast audit events were initially uncertain; superseded on 2026-08-19 by the decision to include broadcast lifecycle events in partner-visible audit.
- 2026-08-10: An immediate broadcast starts as `queued`; background processing then sends recipient messages gradually.
- 2026-08-10: Broadcast statistics should use per-recipient delivery records with statuses `queued`, `sent`, `failed`, and `skipped`.
- 2026-08-10: If a client unsubscribes from marketing or blocks the bot after broadcast creation but before their send turn, the recipient delivery becomes `skipped`, not `failed`.
- 2026-08-10: Temporary Telegram errors and `429` should not fail the whole broadcast. The system should back off and continue later.
- 2026-08-10: Detailed per-recipient broadcast delivery records should not be stored indefinitely; default cleanup retention is 90 days.
- 2026-08-10: Manual retry of failed broadcast recipients is outside MVP unless real usage shows it is needed earlier.
- 2026-10-24: The partner broadcast admin uses explicit content, audience,
  button, and delivery-mode fields rather than exposing JSON configuration;
  started campaigns are read-only and show durable recipient progress.
- 2026-10-24: Saved broadcast templates can prefill a new campaign, while
  template and campaign mutations remain partner-scoped and service-backed.
- 2026-10-24: Celery Beat queues due scheduled campaigns through the isolated
  `broadcasts` queue; repeated scheduler passes must not duplicate recipients or
  lifecycle events.
- 2026-10-24: Campaign creation, scheduling, start, cancellation, completion,
  and partial failure are recorded as partner-visible audit events without
  storing campaign message content in audit payloads.
- 2026-08-10: Cleanup-eligible noisy technical records should use `retain_until`, not `expires_at`, to mark when the system may delete them.
- 2026-08-10: Candidate cleanup-eligible records include detailed per-recipient broadcast delivery records, delivery attempt records, partner-visible technical logs, and platform/system logs.
- 2026-08-10: Default retention for cleanup-eligible records is 90 days, using `retain_until = created_at + 90 days` unless a specific record type later receives a different approved policy.
- 2026-08-10: Business records such as clients, appointments, visit history, penalties, and partner data are not cleanup-eligible by default.
- 2026-08-07: The idea for BoteraMaster came from building TableOS and recognizing that a similar partner-owned bot/service model could fit masters and appointment-based services.
- 2026-08-07: BoteraMaster is part of a broader Botera ecosystem direction where multiple vertical products may later share promotions, bonuses, and partner-program mechanics.
- 2026-08-07: Cross-product Botera partner program, shared bonuses, and ecosystem-level promotions are outside BoteraMaster MVP.
- 2026-08-07: Discovery checkpoint is prepared for approval. It is not a final specification or architecture. Work must stop at discovery until the user explicitly confirms `DISCOVERY_APPROVED`.
- 2026-08-07: User explicitly confirmed `DISCOVERY_APPROVED`. Discovery checkpoint is approved and may now be used as input for final specification and architecture work.
- 2026-08-08: Separate `Client Communication State` entity is deferred for now; communication flags can remain lightweight partner/bot-scoped details until complexity requires separation.
- 2026-08-08: Bot blocking/reachability is partner-bot scoped, not a global Telegram identity property.
- 2026-09-22: MVP stores communication flags directly on partner-scoped `ClientProfile`, not in a separate communication-state table.
- 2026-09-22: `ClientProfile` communication flags include `marketing_opt_out`, `bot_unreachable`, `last_delivery_failure_code`, and `last_delivery_failure_at`.
- 2026-09-22: Marketing opt-out blocks partner marketing broadcasts only; service notifications and manual master messages remain separate.
- 2026-09-22: `bot_unreachable` is set for terminal Telegram delivery failures such as blocked/deactivated/chat-not-found and cleared when the client later sends activity to that partner bot.
- 2026-09-22: Raw Telegram delivery payloads are not stored on `ClientProfile`; detailed attempts/diagnostics are stored separately with masking and retention.
- 2026-09-22: Manual clients without Telegram identity are shown as having no Telegram connection, not as blocked/unreachable.
- 2026-08-08: Client visit count should be calculated from appointments/visits rather than stored as a basic client profile field.
- 2026-08-08: MVP bot statuses are `active`, `paused`, `suspended`, and `error`; `paused` is voluntary/manual stop, while `suspended` is platform/admin/payment-related stop.
- 2026-08-08: MVP service minimum fields are name, price, duration, and active/inactive state; description, category, photo, buffer/pause after service, and calendar color are deferred.
- 2026-08-08: Partner booking slot step should be configurable.
- 2026-08-08: Schedule design must support irregular availability/free days because many masters may work this as a second job, not only a fixed weekly schedule.
- 2026-08-08: Primary MVP calendar workflow should let the partner draw/open available windows directly in a calendar.
- 2026-08-08: Partner should be able to save and reuse multiple availability templates, including regular weekly patterns and irregular second-job patterns.
- 2026-08-08: Booking horizon should be partner-configurable.
- 2026-08-08: Blocking/unavailable intervals inside available windows are needed as a product capability, but the exact UX is not approved yet.
- 2026-08-10: Clients see bookable slots only inside partner-created availability windows.
- 2026-08-10: Main calendar view defaults to week view and supports day/week/month switching.
- 2026-08-10: Availability windows can be created by selecting a time range or through quick manual input: date, start time, end time.
- 2026-09-22: Calendar range selection also supports creating blocked/unavailable time and manual appointments.
- 2026-09-22: When selecting a calendar range, partner chooses whether they are creating an availability window, blocked time, or manual appointment.
- 2026-09-22: Availability windows, blocked time, appointments, conflicts, and near-fit/request markers should be visually distinguishable by type in the calendar.
- 2026-09-22: Clicking an appointment in Calendar opens a detail panel/modal with actions to edit, propose reschedule, cancel, mark completed, mark no-show, and message client.
- 2026-09-22: Calendar supports quick copy actions such as copy day and copy week in addition to saved availability templates.
- 2026-09-22: Calendar admin should be usable on mobile with adapted interactions, while dense editing may remain more comfortable on desktop/tablet in MVP.
- 2026-08-10: Multiple availability templates per partner are required in MVP, and partners can apply templates to future periods.
- 2026-08-10: Applying an availability template should preview conflicts with existing confirmed appointments before applying.
- 2026-08-10: Partner can block/unavailable time inside an available window.
- 2026-08-10: Blocked/unavailable time reason text is optional.
- 2026-09-22: Client-visible slots are calculated from concrete availability windows only. Availability templates do not create slots until applied into real windows.
- 2026-09-22: Availability windows are stored as concrete UTC intervals. Overlapping or adjacent windows are allowed and can be merged logically during display/slot generation.
- 2026-09-22: Blocked time is stored as a concrete UTC interval with optional reason and may exist inside or outside availability windows.
- 2026-09-22: MVP availability templates store reusable weekday/start/end rules; date-specific template windows are not required.
- 2026-09-22: Availability windows and blocked time can be physically deleted in MVP. Existing confirmed appointments are not silently changed; conflicts are surfaced for partner action.
- 2026-09-22: Time-range records require `start_at < end_at`; template window rules require `start_time < end_time`.
- 2026-09-22: Partner-created past availability/blocked records are blocked in normal admin/service flows, while historical records remain stored.
- 2026-09-22: Maximum single availability window length is 24 hours.
- 2026-09-22: Maximum single blocked-time interval length is 31 days.
- 2026-09-22: Overnight availability template rules are not supported in MVP and should be split into two day-local rules.
- 2026-09-22: Schedule/calendar time-range records should be indexed by partner and time, including `partner_id + start_at`, `partner_id + end_at`, and `partner_id + status + start_at` for appointments.
- 2026-09-22: Slot step allowed values are 5, 10, 15, 20, 30, and 60 minutes; default is 15 minutes.
- 2026-09-22: Booking horizon minimum is 1 day, maximum is 365 days, and default is 30 days.
- 2026-09-22: Client reminder offsets have minimum 15 minutes and maximum 30 days; defaults are 24 hours and 2 hours before appointment, with up to 5 client reminder rules per partner.
- 2026-09-22: Master reminder offset has minimum 5 minutes and maximum 7 days; default is 45 minutes and the setting can be disabled.
- 2026-09-22: Near-fit tolerance has minimum 0 minutes, maximum 30 minutes, and default 10 minutes.
- 2026-09-22: Cancellation deadline has minimum 0 hours, maximum 168 hours / 7 days, and default 6 hours. `0` means clients can cancel until appointment start without late-cancel penalty.
- 2026-09-22: Quiet hours are stored as local start/end times in partner timezone, default to 22:00-08:00, can be disabled, and may be overnight.
- 2026-09-22: Stale requested reminder base interval has minimum 10 minutes, maximum 72 hours, and default 3 hours; repeats halve down to a 5-minute floor.
- 2026-09-22: Morning digest time is stored as local time in partner timezone, can be any time from 00:00 to 23:59, defaults to 08:00, and can be disabled.
- 2026-09-22: If morning digest time falls inside quiet hours, the digest is still sent at the configured time because the partner explicitly controls this master-facing notification.
- 2026-09-22: If an older saved setting becomes invalid after a system change and a safe default exists, runtime uses the safe default and shows a warning instead of crashing.
- 2026-09-22: Runtime blocks only when safe operation is impossible: invalid/missing bot token, missing timezone, missing language, corrupted encrypted token, missing system content default for fallback, or severely broken critical bot settings.
- 2026-09-22: Partner-visible setting warnings appear in Bot/settings/admin; superuser sees them in problem/health views.
- 2026-08-10: Existing confirmed appointments are not silently moved/invalidated when availability windows change; conflicts are shown to the partner for resolution.
- 2026-08-10: Calendar conflict list should show client, service, current/old appointment time, conflict reason/problem, and actions.
- 2026-08-08: Partner-created manual appointments may exist for clients without Telegram, using minimal name and/or phone data.
- 2026-09-22: Manual appointment creation from Calendar starts with selected time/range first, then client and service details.
- 2026-09-22: If no matching client exists, the partner can quickly create a manual client inside the appointment modal/panel.
- 2026-09-22: Manual appointments are `confirmed` by default.
- 2026-09-22: Manual appointments for Telegram-linked clients should send a Telegram notification.
- 2026-09-22: Manual appointments may be created outside availability windows with a warning, but still cannot overlap another `confirmed` appointment.
- 2026-08-10: Manual appointments should create or use a partner-scoped client profile even when there is no Telegram identity yet.
- 2026-08-10: Telegram client reminders are unavailable for manual appointments until the client profile is linked to Telegram identity, but master reminders and morning digest still include manual appointments.
- 2026-08-10: If a Telegram user later appears with the same phone as an existing manual client profile for that partner, the system should suggest linking/merging to the master.
- 2026-08-10: Linking/merging manual client data to a Telegram identity requires master confirmation and must not happen silently.
- 2026-08-10: When linked, previous manual appointments and visit history become visible in the partner-scoped client profile.
- 2026-08-10: Manual clients without phone are not auto-linked later.
- 2026-08-08: Confirmed appointments must not overlap for one partner.
- 2026-09-08: Confirmed appointment no-overlap for one partner is reaffirmed as a critical business invariant before choosing the exact database/transaction strategy.
- 2026-09-09: Initial direction said confirmed appointment overlap protection should use both a transactional service-layer check and PostgreSQL database-level protection. Superseded the same day by the lighter MVP strategy below.
- 2026-09-09: The previous heavy database-level overlap-protection direction is softened for MVP. MVP starts with transactional service-layer conflict checking plus a PostgreSQL transaction-level advisory lock keyed by partner. PostgreSQL range/exclusion constraints are deferred as later hardening unless they remain simple during final schema design.
- 2026-09-09: Advisory lock is preferred over locking the partner row because it keeps the booking concurrency rule explicit and avoids coupling appointment booking to unrelated partner-row updates.
- 2026-10-02: The previous "lock keyed by partner" wording is refined for future studio compatibility. Confirmed overlap protection is scoped to a booking resource. Solo-master MVP has one default booking resource per partner; future studios can have multiple resources under one partner.
- 2026-10-02: Advisory lock key should be derived from booking resource identity, not directly from partner identity, so different future masters/resources under one partner can book in parallel.
- 2026-10-02: Booking-resource advisory lock is required for auto-confirm booking, manual appointment creation, confirming `requested`, accepting proposals into `confirmed`, restoring/reopening to `confirmed`, and admin interval edits for confirmed appointments.
- 2026-10-02: Booking-resource advisory lock is not required for creating `requested`, cancellation, marking completed/no-show, private note edits, client-visible text-only edits, or creating availability/blocked time.
- 2026-10-02: Lock-protected operations run as: begin transaction, acquire booking-resource advisory lock, run fresh overlap query, save or return conflict, commit, then enqueue notifications/reminders after commit.
- 2026-10-02: MVP uses blocking transaction-level advisory lock behavior rather than try-lock behavior.
- 2026-10-02: Telegram/network I/O, sleeps, and retry loops must not happen inside lock-protected transactions.
- 2026-10-02: Booking-resource advisory-lock helper is approved: store immutable unique `BookingResource.advisory_lock_key`, use a fixed PostgreSQL advisory-lock namespace, and acquire `pg_advisory_xact_lock(namespace, advisory_lock_key)` inside the same transaction as the fresh overlap check and appointment write.
- 2026-08-08: Manual-confirmation `requested` appointments do not block public availability in MVP; multiple requests may compete for the same slot, but confirmation must re-check availability and reject confirmation if the slot is already occupied.
- 2026-08-08: Initial MVP appointment fields included a single service reference and service name/price/duration snapshots. Superseded on 2026-08-12 by multi-service appointment requirements.
- 2026-08-08: Initial MVP appointment total was a single service price snapshot plus penalties. Superseded on 2026-08-12 by multi-service total: selected service price snapshots sum plus penalties applied to that appointment. Discounts, promo codes, bonuses, and manual price adjustments are future extension areas.
- 2026-08-08: Money amounts are stored as integer minor units with explicit currency. Example: `500.00 UAH` is stored as `50000`.
- 2026-08-08: Unpaid penalties accumulate, but the master chooses which penalties to apply to a current appointment.
- 2026-08-08: Penalty payment/waiver is managed from the client penalty/debt context, while appointments show which penalties were applied to their total.
- 2026-08-08: Client-facing price display should be detailed: service price, penalties, and final total.
- 2026-08-09: MVP owner/master has full permissions within their own partner scope, including services, prices, calendar, appointments, clients, penalties, broadcasts, bot texts/buttons, reminders, quiet hours, required fields, and bot token.
- 2026-08-09: Partner owner can replace their own bot token; full token is not shown after save, and replacement should stop the old bot runtime and reconnect/start the new bot configuration after validation.
- 2026-08-09: Use a global Telegram identity plus partner-scoped client profiles. One Telegram identity can have separate client profiles for multiple partners, and partner-specific client data must not mix.
- 2026-08-09: BoteraMaster should use a TableOS-like partner-bound data pattern conceptually: partner-owned records carry explicit partner scope and partner admin filters/mutates by that scope.
- 2026-08-09: TableOS `PartnerBoundModel`, partner-scoped admin mixin, and shared Telegram account plus partner-specific guest profile are relevant references. BoteraMaster should not copy TableOS global `is_blocked` blindly because bot blocking should be partner-bot scoped.
- 2026-08-09: Do not spend MVP complexity on technically blocking superuser from private master notes. Private notes remain operationally sensitive, and superuser should not casually view them.
- 2026-08-09: Suspended partners may access admin only for limited viewing/recovery/payment/problem-fix flows while client-facing bot actions are stopped.
- 2026-08-09: If bot token/startup is invalid, bot status becomes `error`, partner sees the problem in admin, and superuser can be notified or see the problem in platform diagnostics.
- 2026-08-09: Background jobs are required for client reminders, master reminders, morning digest, stale `requested` reminders, broadcasts, and failed-reminder retries; these should not live inside bot handler flow.
- 2026-08-09: Partner-scoped jobs operate within partner scope; system jobs may operate globally but must preserve partner boundaries.
- 2026-08-09: Reminder jobs must be idempotent and must not send duplicate reminders on job retry. Resend is allowed only through failed-send retry logic or explicit master resend action.
- 2026-08-09: Broadcast sending direction is queued and paced per partner bot, with an initial policy around one message per second per bot and backoff/continuation on Telegram `429`; superseded on 2026-09-17 by the stricter 0.5-second minimum interval rule.
- 2026-09-17: Broadcast sending must be paced per partner bot and must not send faster than one message every 0.5 seconds per bot.
- 2026-09-17: Broadcast sending should include a simple configurable global safety limit / worker concurrency cap so broadcasts cannot overload BoteraMaster itself as active bots grow.
- 2026-09-17: Partners should see visible long-running broadcast progress using recipient counters/statuses and progress indication.
- 2026-09-17: If a broadcast worker crashes and restarts, sending should resume from durable unsent recipient records without duplicate sends for recipients already recorded as completed.
- 2026-09-09: Technical spec draft recommends Celery + Redis broker + scheduler/beat for MVP background jobs, with durable database-backed schedule/delivery records.
- 2026-09-09: Technical spec draft recommends isolating broadcast fan-out from urgent reminders through a separate queue/worker or strict routing/concurrency.
- 2026-09-09: Technical spec draft recommends after-commit task enqueueing and forbids Telegram/network I/O inside source business transactions.
- 2026-09-10: Celery + Redis broker + scheduler/beat is confirmed as the MVP background job stack, with durable schedule/delivery records stored in PostgreSQL.
- 2026-09-10: Production MVP must isolate broadcast fan-out from urgent reminders, preferably through a separate broadcast worker.
- 2026-09-16: Confirmed Celery queue names are `default`, `notifications`, `broadcasts`, and `maintenance`.
- 2026-09-16: Production MVP process roles are web/admin, bot runner, Celery Beat/scheduler, notifications worker, broadcast worker, PostgreSQL, and Redis.
- 2026-09-16: Broadcast lag is acceptable when progress is visible; notifications lag is a health problem.
- 2026-09-16: Superuser/admin operations should include a basic health dashboard for queue/worker/beat status.
- 2026-09-17: Superuser/admin health dashboard should use simple `OK`, `Warning`, and `Critical` states.
- 2026-09-17: Partner-facing admin should show only partner-relevant bot health/status, not internal queue/worker/beat infrastructure.
- 2026-09-17: External Telegram/email alerts are nice-to-have for MVP, not required for first implementation.
- 2026-09-17: Platform health should be stored as durable current-state records, with noisy heartbeat/diagnostic history cleanup-eligible through `retain_until`.
- 2026-09-17: MVP health thresholds are approved as 3/5 minutes for `beat` and `notifications` pings, 2/5 minutes for due reminder lag, 10/30 minutes for `broadcasts` ping, and 15/60 minutes for active broadcast no-progress warnings.
- 2026-09-17: Docker is the confirmed deployment direction for MVP.
- 2026-09-17: Production MVP requires process supervision through Docker Compose restart policies / healthchecks unless the deployment target later demands a heavier orchestrator.
- 2026-09-17: Kubernetes or other heavy orchestration is not required for MVP.
- 2026-09-17: MVP may run on a single server/VPS with Docker Compose, including PostgreSQL and Redis in Compose.
- 2026-09-17: Initial Docker Compose service direction is `web`, `bot-runner`, `celery-beat`, `notifications-worker`, `broadcast-worker`, `default-worker`, `postgres`, and `redis`.
- 2026-09-17: Initial Celery concurrency direction is `notifications-worker` around 4, `broadcast-worker` 1, and `default-worker` 1.
- 2026-09-17: `maintenance` jobs should be handled by the small `default-worker`; a dedicated `maintenance-worker` is not required in MVP.
- 2026-09-17: Bot runner hot reload is not part of MVP; bot token/status changes take effect through runner restart/redeploy.
- 2026-09-17: MVP logging uses Docker stdout/stderr plus application-level sensitive-data masking and durable audit/domain records; ELK/Loki/Sentry are not required for first implementation.
- 2026-09-17: Sentry or an equivalent error-monitoring service is nice-to-have/post-MVP.
- 2026-09-17: A short operational runbook should exist before implementation starts.
- 2026-10-02: `docs/spec/RUNBOOK_DRAFT.md` is approved as the MVP operational runbook direction, covering deployment/restart flow, health dashboard checks, worker/queue checks, bot-runner checks, invalid-token recovery, PostgreSQL/Redis checks, disk/log growth, reminder/broadcast incidents, and sensitive-data handling in operations. Exact command names/URLs are finalized during implementation.
- 2026-08-09: Bot runtime options included manual runner restart, periodic config reload, or hot reload. Superseded on 2026-08-10 by simple TableOS-like runner for MVP.
- 2026-08-10: MVP bot runtime uses a simple TableOS-like runner: one runner process/command loads eligible active bots at startup and runs polling. Bot token/status changes require runner restart/redeploy to affect live polling in MVP. Hot reload/periodic reload are future improvements.
- 2026-08-10: Multilingual MVP uses Ukrainian as default language. Partner/master and client users can choose their own language where relevant.
- 2026-08-10: System UI/content is localized for Ukrainian, Russian, and English according to the user's selected language.
- 2026-08-10: Partner-authored content is not automatically translated.
- 2026-08-10: Partner template overrides are optional and language-specific. If an override exists for the user's language, use it; otherwise use the system default for that language. Do not show an override written for another language just because it exists.
- 2026-08-10: Mixed-language output is acceptable when localized system text includes partner-authored content, such as service names.
- 2026-08-10: Partner should have broad control over bot content in MVP, including as many user-facing bot messages and button labels as is practical for the initial release.
- 2026-08-10: Partner-editable button labels require language-specific overrides as well.
- 2026-08-10: Admin UI for partner-editable multilingual bot content should expose language tabs for Ukrainian, Russian, and English.
- 2026-08-10: Invalid or unrenderable partner template overrides should block saving with an error. Runtime rendering should still be defensive so invalid content cannot break bot processing if it somehow exists.
- 2026-08-10: Save-time validation applies to all editable templates and editable button labels. Button labels must satisfy basic validation such as non-empty text, length limits, and routed-label collision rules where relevant.
- 2026-08-10: If a partner marks a booking field such as phone as required, the booking flow stops and asks the client to fill that field before continuing.
- 2026-08-10: Reminder settings, cancellation settings, quiet hours, required booking fields, and other numeric/time settings should use explicit min/max constraints instead of accepting nonsensical values.
- 2026-08-10: If a previously saved setting becomes invalid after a system change, runtime should use safe defaults/fallbacks where possible and show a partner-visible admin warning. Invalid legacy settings must not crash bot runtime or background jobs.
- 2026-08-10: Multilingual partner template/button overrides should be stored as separate records by partner, content key, and language, not as one large JSON blob.
- 2026-08-10: Empty partner override values mean "use the system default". If a partner customizes only Ukrainian, Russian and English continue to use their system defaults until explicitly overridden.
- 2026-08-10: MVP editable bot content includes booking flow, reminders, cancellation/reschedule, client profile, broadcast buttons, contact master, penalties, and no-show related messages/buttons.
- 2026-09-21: Multilingual content uses conceptual `SystemTemplate(key, language)` records plus `PartnerTemplateOverride(partner, key, language)` records.
- 2026-09-21: System templates define default text/label, content type, allowed placeholders, and whether the template is required.
- 2026-09-21: Partner overrides are optional and language-specific; empty or missing overrides use the system default for that language.
- 2026-09-21: If a requested system default language is unexpectedly missing, Ukrainian is the fallback language.
- 2026-09-21: Unknown placeholders and render errors block saving partner template overrides, and save-time validation should render against a sample context for the selected content key.
- 2026-09-21: Admin content UI should show language tabs, system defaults, allowed placeholders, preview/render test, and reset-to-default action per key/language.
- 2026-09-21: Initial editable content groups are start/welcome, booking, reschedule/cancellation, reminders, client profile, penalties/no-show/late-arrival, client-master messaging, and broadcast buttons.
- 2026-09-21: Common navigation buttons and system error/service texts are system-only localized in MVP.
- 2026-10-02: Initial system-only common/navigation keys are `common.back`, `common.next`, `common.cancel`, `common.confirm`, `common.done`, `common.clear`, `common.yes`, `common.no`, `common.open_profile`, `common.book`, `common.my_appointments`, and `common.contact_master`. (Implementation note, 2026-11-14 audit: these labels are code-owned uk/ru/en strings in the bot adapters, not registry keys; see `docs/spec/IMPLEMENTATION_PLAN.md` > Known Gaps.) (Superseded on 2026-12-10: the registry has the used keys `common.back`, `common.previous`, `common.next`, `common.cancel`, `common.confirm`, `common.done`, `common.clear`, `common.book`, `common.my_appointments`, and `common.contact_master`; `common.yes`, `common.no`, and `common.open_profile` are not created because no bot flow uses them.)
- 2026-10-02: Initial system-only error/service keys are `error.generic`, `error.invalid_action`, `error.expired_action`, `error.slot_taken`, `error.no_slots`, `error.required_field_missing`, `error.bot_temporarily_unavailable`, `error.too_many_items_paginated`, and `error.delivery_failed`. (Implementation note, 2026-11-14 audit: only `error.invalid_action` and `error.required_field_missing` exist in the registry; slot/no-slot texts live under `booking.*`.) (Superseded on 2026-12-10: the registry has `error.generic`, `error.invalid_action`, `error.slot_taken`, and `error.no_slots`; `booking.slot_taken`/`booking.no_slots` were renamed to the `error.*` keys, the booking phone gate uses the editable `profile.missing_fields_prompt` instead of `error.required_field_missing`, and `error.expired_action`, `error.required_field_missing`, `error.bot_temporarily_unavailable`, `error.too_many_items_paginated`, and `error.delivery_failed` are not kept because no bot flow uses them.)
- 2026-10-02: Broadcast marketing CTA labels remain a separate editable group even though common navigation keys are system-only.
- 2026-10-02: Initial MVP multilingual content registry is approved at the key, editable/system-only, placeholder allowlist, and sample validation context level.
- 2026-10-02: Every runtime content key must have system defaults for `uk`, `ru`, and `en`; Ukrainian is the emergency fallback language.
- 2026-10-02: New content keys can be added later when they have system defaults, placeholder allowlist, sample validation context, and editable/system-only classification.
- 2026-10-02: Exact default localized wording for approved content keys is a seed/copywriting task, not a reopened registry decision.
- 2026-09-21: Partner-editable start/welcome message is included and can be overridden per language.
- 2026-09-21: Initial editable `start/welcome` and `booking` keys are confirmed as the first content-key group.
- 2026-09-21: `booking.slot_taken` and "no available slots" remain system-only localized service texts in MVP. (Renamed on 2026-12-10 to the system-only `error.slot_taken` and `error.no_slots`.)
- 2026-09-21: Ordinary client booking summary/final confirmation does not show penalties unless penalties have already been explicitly applied to that appointment.
- 2026-09-21: Initial editable cancellation/reschedule keys are confirmed as the second content-key group.
- 2026-09-21: `appointment.late_cancel_blocked` remains system-only localized in MVP.
- 2026-09-21: Master notifications for cancellation/reschedule events are partner-editable in MVP.
- 2026-09-21: Cancellation/reschedule reason text is optional and templates must handle an empty reason.
- 2026-09-21: Initial editable reminders keys are confirmed as the third content-key group.
- 2026-09-21: Repeated stale requested reminders reuse one `reminder.stale_requested` template.
- 2026-09-21: Manual retry sent/failed reminder texts remain system-only localized in MVP.
- 2026-09-21: Reminder failure reasons shown to partners must be business-friendly and must not expose raw technical payloads.
- 2026-09-21: Initial editable client profile keys are confirmed as the fourth content-key group.
- 2026-09-21: Profile updated success, marketing subscribe/unsubscribe confirmations, and contact-master sent confirmation remain system-only localized in MVP.
- 2026-09-21: Profile appointment details must be able to show penalties and total when penalties are applied to that appointment.
- 2026-09-21: Profile detail comment/reason are optional and templates must handle empty values.
- 2026-09-21: Initial editable penalty/no-show/late-arrival keys are confirmed as the fifth content-key group.
- 2026-09-21: Master-facing penalty notifications are partner-editable in MVP.
- 2026-09-21: Internal penalty status labels remain system-only localized.
- 2026-09-21: Penalty template placeholders expose localized business labels for penalty reasons rather than raw enum values.
- 2026-09-21: Initial editable client-master messaging keys are confirmed as the sixth content-key group.
- 2026-09-21: Client confirmation after sending a message and messaging delivery failure texts remain system-only localized in MVP.
- 2026-09-21: Messaging failure reasons shown to users must be business-friendly and must not expose raw Telegram payloads.
- 2026-09-21: Initial editable broadcast button keys are confirmed as the seventh content-key group.
- 2026-09-21: Broadcast message bodies are partner-authored manually or via partner-saved templates, not system-provided marketing defaults.
- 2026-09-21: Broadcast unsubscribe confirmation and broadcast service/status labels remain system-only localized in MVP.
- 2026-08-10: Client appointment reminders are created only when an appointment becomes `confirmed`; `requested` appointments do not receive client reminders.
- 2026-08-10: Old pending reminders for an appointment must be invalidated or skipped when the appointment is rescheduled, cancelled, completed, or marked `no_show`.
- 2026-08-10: If a reminder is delayed by quiet hours but becomes obsolete before quiet hours end, such as when the appointment time has already passed, it should be skipped.
- 2026-08-10: Repeated stale `requested` reminders continue until the request is processed, respect quiet hours, and use decreasing intervals down to a 5-minute minimum. Example: a 10-minute configured interval becomes 10 minutes, then 5 minutes, then 5 minutes repeatedly because the 5-minute minimum prevents 2.5-minute sends.
- 2026-08-10: Failed reminder visibility should ideally happen after automatic delivery retries are exhausted, rather than immediately after the first send error.
- 2026-08-10: Failed reminder delivery uses 3 automatic attempts before partner notification.
- 2026-08-10: Automatic reminder retry backoff is 1 minute, then 5 minutes, then 15 minutes.
- 2026-08-10: If Telegram reports that a client blocked the partner bot, the delivery failure is terminal: do not retry, mark the client unavailable for this partner bot, and retain profile/history.
- 2026-08-10: When the master manually retries/resends a failed reminder, it creates a new send attempt on top of the existing delivery history. The failed marker remains until resend succeeds or the partner handles the situation.
- 2026-09-22: Client business event notifications are required for appointment created/confirmed, appointment change proposed, change accepted/declined/expired, appointment cancelled, appointment completed, no-show marked, and penalty created/paid/waived.
- 2026-09-22: If a client business event notification cannot be delivered because the client blocked the bot, the event is logged, the client is marked unavailable for this partner bot, and the master sees a delivery failed marker/notification where action is useful.
- 2026-09-22: For manual clients without Telegram identity, Telegram notifications are not created; partner admin should clearly show that there is no Telegram connection for that client.
- 2026-09-22: Failed appointment change proposal delivery should expose a manual notify/resend action for the master.
- 2026-08-12: Client history shows all appointment outcomes, including `completed`, `cancelled_by_client`, `cancelled_by_master`, and `no_show`.
- 2026-08-12: If the master provides a cancellation or reschedule reason, the client sees it in the bot.
- 2026-08-12: A client can see that an appointment was marked `no_show`; this is not only an internal master marker.
- 2026-08-12: If penalties were applied to an appointment, the client history shows the penalty line and final total.
- 2026-08-12: For a manual client without Telegram identity, appointment history is visible only to the partner/admin until that client profile is linked to a Telegram identity.
- 2026-08-12: Telegram bot flows must support pagination for long text outputs and entity-bound inline keyboards, including client history, appointment lists, services, slot lists, conflict lists, and broadcast previews.
- 2026-08-12: Client history in the bot is sorted from newest appointments to oldest.
- 2026-08-12: Client history list shows short appointment cards, with full details opened through a button/action.
- 2026-08-12: Default client history page size is 5 records.
- 2026-08-12: Default Telegram pagination uses previous/next navigation and a page indicator such as `1/4`; exact labels should be localized.
- 2026-08-12: MVP does not require a separate private cancellation/reschedule reason hidden from the client.
- 2026-08-12: Client appointment detail shows service, date/time, status, service price, applied penalties, final total, client/request comment, and cancellation/reschedule reason when provided.
- 2026-08-12: Master appointment detail shows the client-visible appointment information plus client phone and private master note.
- 2026-08-12: For future `confirmed` appointments, client actions are cancel, reschedule, and contact master.
- 2026-08-12: A client can cancel a `requested` appointment before master response.
- 2026-08-12: Completed, cancelled, and no-show appointments are read-only for the client.
- 2026-08-12: Master-initiated reschedule should be sent to the client as a proposal, not silently applied.
- 2026-08-12: When the master proposes alternative slots, the existing appointment remains `confirmed` until the client selects a new slot or another final action happens.
- 2026-08-12: A master reschedule proposal may include multiple concrete alternative slots; if they do not fit, the client can choose another available slot or cancel.
- 2026-08-12: Client-initiated reschedule follows the partner's auto-confirm/manual-confirm setting, same as a new booking.
- 2026-08-12: If the partner uses auto-confirmation, a client-initiated reschedule is auto-confirmed after availability is re-checked.
- 2026-08-12: If the partner uses manual confirmation, a client-initiated reschedule requires master confirmation.
- 2026-08-12: Even when a client-initiated reschedule is auto-confirmed, the master receives a notification that the client moved the appointment.
- 2026-08-12: Master-initiated reschedule proposal lifetime defaults to 48 hours.
- 2026-08-12: If a master-initiated reschedule proposal expires, the old appointment remains `confirmed`, and the client must request reschedule again if still needed.
- 2026-08-12: Client self-service cancellation of a `confirmed` appointment follows the partner-configured cancellation deadline.
- 2026-08-12: Default cancellation deadline for a new partner is 6 hours before appointment.
- 2026-08-12: Late-cancellation penalties are disabled by default for a new partner.
- 2026-08-12: If the partner enables late-cancellation penalties, the default penalty amount is `50.00 UAH`, stored as `5000` minor units.
- 2026-08-12: If the client cancels after the deadline and partner penalties are enabled, the bot warns about the penalty and asks the client to confirm.
- 2026-08-12: If the client confirms late cancellation with penalties enabled, the appointment becomes `cancelled_by_client` and the penalty is created according to partner settings.
- 2026-08-12: Only one automatic late-cancellation penalty is created for one cancelled appointment.
- 2026-08-12: If the client tries to cancel after the deadline and penalties are disabled, self-service cancellation is blocked and the bot suggests contacting the master.
- 2026-08-12: Master can cancel an appointment after the deadline and can choose whether to cancel without penalty or with a penalty.
- 2026-08-12: MVP penalty statuses are `unpaid`, `applied_to_appointment`, `paid`, and `waived`.
- 2026-08-12: If a penalty was applied to an appointment and that appointment is later cancelled before the penalty is paid/settled, the penalty returns to `unpaid`.
- 2026-08-12: Penalties should be tied to a concrete business reason, not arbitrary free-form charges.
- 2026-08-12: MVP penalty reasons include late cancellation, no-show, and being late by more than partner-configured X minutes.
- 2026-08-12: Late-arrival penalty threshold is partner-configurable.
- 2026-08-12: Default late-arrival penalty threshold is 15 minutes.
- 2026-08-12: Default no-show penalty amount is `50.00 UAH`, stored as `5000` minor units.
- 2026-08-12: Default late-arrival penalty amount is `20.00 UAH`, stored as `2000` minor units.
- 2026-08-12: Income/revenue reports show penalties as one combined penalties line, not split by penalty reason.
- 2026-08-13: MVP income report should be simple day/week/month reporting with service revenue, penalties as one separate combined line, and total.
- 2026-08-13: Reports should show expected revenue from future `confirmed` appointments separately from actual revenue.
- 2026-08-15: Actual revenue is calculated from `completed` appointments using the current appointment state and includes paid/settled penalties applied to those appointments. (Penalty part superseded on 2026-12-11: penalties count on the date they were marked paid.)
- 2026-08-15: Expected revenue includes only penalties already applied to future `confirmed` appointments.
- 2026-08-15: If a `completed` appointment is corrected and its amount changes, reports recalculate from the appointment's current corrected state.
- 2026-08-15: Reports use the partner's timezone for day/week/month boundaries.
- 2026-08-13: MVP reporting includes simple partner-entered expense records with amount, date, and description/reason.
- 2026-08-13: Expense categories are not part of MVP.
- 2026-08-13: Expenses are partner-only data and are not client-visible.
- 2026-08-15: Partner can edit/delete expense records, and these changes are audit logged.
- 2026-10-24: Partner finance uses a dedicated tenant-scoped workspace with day,
  week, and month views calculated in the partner timezone; it shows actual
  revenue, expected revenue, expenses, and actual net amount.
- 2026-10-24: Partner-facing expense and penalty-setting forms accept and show
  major currency units while persistent money values remain integer minor
  units.
- 2026-10-24: Expense create/update/delete operations go through finance owner
  services and produce partner-visible audit events; partner-owner admin access
  includes only the reviewed tenant-scoped expense surface.
- 2026-08-13: Partner admin default landing screen should be an operational dashboard focused on today's/tomorrow's appointments/calendar, pending `requested` appointments, failed reminders/notifications, active conflicts/problems, and compact basic stats/revenue.
- 2026-09-22: MVP partner admin main navigation is Dashboard, Calendar, Appointments, Clients, Catalog, Broadcasts, Finance, Bot, and Activity Log.
- 2026-09-22: Calendar is the primary day-to-day working screen for the master; Appointments list is a secondary searchable/filterable operational view.
- 2026-09-22: Partner Activity Log is a standalone screen, while appointment and client cards may show short related local history.
- 2026-09-22: Superuser admin can remain Django-admin-like/pragmatic in MVP, with dedicated operational views/filters for health, setup-required partners, and problems/incidents.
- 2026-08-13: Appointment list MVP filters are limited to date/period, status, client search, service/category, penalty presence/unpaid penalty, and requested/near-fit markers.
- 2026-08-13: Partner client card should show client data, future appointments, appointment history, unpaid penalties, visit count, and total amount spent with this partner.
- 2026-08-12: If penalties are enabled, the client personal area shows active unpaid penalties separately from appointment history.
- 2026-08-12: Penalty-specific client messaging is not needed in MVP; the general "contact master" action is enough.
- 2026-08-12: MVP does not auto-complete appointments; after appointment time, master manually sets `completed` or `no_show`.
- 2026-08-12: When master sets `completed`, master can mark applied penalties as paid.
- 2026-08-13: Setting an appointment to `completed` does not change services, service snapshots, durations, prices, or final total.
- 2026-08-13: Payment state for already-applied penalties may be marked separately while completing the appointment.
- 2026-08-13: For future `confirmed` appointments, client-visible master changes such as time, services, price/duration, or client-visible comment require client confirmation before taking effect.
- 2026-09-22: Internal-only appointment changes such as master private note, internal-only status metadata, and internal comments do not require client confirmation.
- 2026-09-22: While a client-visible appointment change proposal is pending, the existing appointment remains unchanged.
- 2026-09-22: Client-visible appointment change proposals are sent with accept and decline actions.
- 2026-09-22: Appointment change proposals expire after 48 hours by default.
- 2026-09-22: If a client-visible change proposal expires or is declined, the old appointment remains unchanged and both sides should be notified where possible.
- 2026-09-22: If client confirmation is impossible, such as for a manual client without Telegram identity, the master can save directly with audit logging and a clear indication that client confirmation/notification was not possible.
- 2026-08-13: If a future appointment price or duration is changed by the master, the client sees a marker that the value was changed by the master.
- 2026-08-13: Final appointment statuses are not fully immutable in MVP; master may correct mistakes after `completed`, `no_show`, or cancellation, with audit logging and client notification when client-visible data changes.
- 2026-08-13: Correction flow requires a master-provided reason for audit.
- 2026-08-13: Returning a final appointment back to `confirmed` is allowed only through an explicit restore/reopen action for a future appointment, with availability re-check and client notification or confirmation when client-visible changes are involved.
- 2026-08-13: Past final appointments should not be returned to `confirmed`; if another visit is needed, the partner creates or proposes a new appointment.
- 2026-08-13: Old reminders from before finalization are not restored automatically. If a future appointment is explicitly restored/reconfirmed, a fresh reminder schedule is created.
- 2026-08-12: When master sets `no_show` and penalties are enabled, the system suggests creating a no-show penalty with the default amount.
- 2026-08-12: For late-arrival penalty, master manually marks lateness, enters minutes and optional reason, and the system suggests the default penalty if lateness exceeds the partner-configured threshold.
- 2026-08-12: Client receives notifications when master marks `completed`, marks `no_show`, or creates a penalty.
- 2026-08-12: Booking flow starts with category selection, then service selection, then date/time selection.
- 2026-08-12: A client can choose multiple services for one appointment in MVP.
- 2026-08-13: Selected services may come from different service categories.
- 2026-08-12: Inactive services are hidden from client booking flow, but existing appointments/history with those services remain visible.
- 2026-08-12: Slot availability is based on the full total duration of selected service(s), availability windows, blocked time, and existing confirmed appointments.
- 2026-08-12: Service order inside one appointment is not business-significant in MVP; selected service prices and durations are summed.
- 2026-08-12: MVP has no hard service-count limit per appointment, but practical bot UX/message limits and availability duration still apply.
- 2026-08-12: Service selection in the client booking flow should use a multi-select/checkbox-like UX.
- 2026-08-13: Service selection screen needs actions: done, clear selection, and back.
- 2026-08-13: If the client goes back from summary/service selection, the current service selection is reset.
- 2026-08-13: Unfinished booking selections are not restored later in MVP; when the client starts booking again after abandoning the flow, they start from scratch.
- 2026-08-13: Before selecting time, the client sees a booking summary with selected services, total duration, and total amount; categories do not need to be shown in the summary.
- 2026-08-12: From the booking summary, the client can remove selected services before choosing a time.
- 2026-08-12: If a selected service becomes inactive or changes while the client is still in the booking flow, the bot revalidates the selection and asks the client to review/reselect before proceeding.
- 2026-08-13: After summary, client selects a date first, then a time slot for that date.
- 2026-08-13: Date selection uses a hybrid Telegram UX: show 7 nearest available dates at a time with a "next dates" action, plus month selection for farther booking.
- 2026-08-13: Month selection shows only dates with available slots.
- 2026-08-13: If the selected date has no slots for the selected services, bot shows a no-slots message and actions: choose another date, write to master, or change services.
- 2026-08-13: Time slots for a selected day are paginated when there are many slots, roughly 8-10 slots per page.
- 2026-08-13: Near-fit slots are shown in the same slot list as normal slots, with a marker that master confirmation is required.
- 2026-08-13: Selecting a slot does not create an appointment immediately.
- 2026-08-13: After selecting a slot, client sees a final confirmation summary with selected services, date/time, duration, total amount, and relevant markers such as near-fit or penalties.
- 2026-08-13: The appointment is created only after the client explicitly confirms the final summary.
- 2026-08-13: Client booking comment is optional and must not block booking when empty.
- 2026-08-13: At final confirmation, the system re-checks slot availability before creating the appointment.
- 2026-08-13: If the slot became unavailable during final confirmation, bot shows that the slot is no longer available and returns the client to time selection.
- 2026-08-13: Auto-confirmed booking creates a `confirmed` appointment; client immediately receives a confirmed message, and master receives a notification about the new confirmed appointment.
- 2026-08-13: Manual-confirmation booking creates a `requested` appointment; client receives a message that the request was sent and is waiting for master confirmation.
- 2026-08-13: For a `requested` appointment, the master receives inline actions: confirm, decline/cancel, or propose another time.
- 2026-08-13: After creating a `requested` appointment, client immediately has an action to cancel the request.
- 2026-08-13: When master confirms a `requested` appointment, appointment becomes `confirmed`, client receives a confirmed message, and reminders are created.
- 2026-08-13: When master declines/cancels a `requested` appointment, client-facing reason is optional.
- 2026-08-13: When master proposes another time for a `requested` appointment, master may propose multiple alternative slots.
- 2026-08-13: When master proposes alternative slots for a `requested` appointment, the original appointment remains `requested` until the client chooses a slot, cancels the request, or the proposal expires.
- 2026-08-13: If the client chooses one of the master-proposed slots, the system re-checks availability, then the appointment becomes `confirmed` and reminders are created.
- 2026-08-13: If none of the proposed slots works for the client, the client may choose another available time; that choice follows the partner's normal auto-confirm/manual-confirm mode.
- 2026-08-13: Requested appointment alternative proposals expire after 48 hours.
- 2026-08-13: If a requested appointment alternative proposal expires, the appointment is automatically cancelled and both client and master are notified.
- 2026-08-13: If client cancels a `requested` appointment, master receives a notification that the request was cancelled by the client.
- 2026-08-13: Near-fit client-facing text must explain that the selected slot requires master confirmation.
- 2026-08-12: BoteraMaster does not provide a shared/global service catalog for masters; each partner defines their own service list.
- 2026-08-12: Partner-defined services have categories in MVP.
- 2026-09-08: Future app/package name `catalog` is confirmed for partner-defined service categories and services.
- 2026-08-12: Service categories are manually sorted by the partner.
- 2026-08-12: Service categories can have an optional description.
- 2026-08-12: If a service category is inactive, services inside it are hidden from client booking flow, while existing appointments/history remain visible.
- 2026-08-12: Partner-defined services can have an optional short client-facing description.
- 2026-08-12: Partner-defined services may have price `0.00`, for example free consultations.
- 2026-08-12: Partner-defined services need sort/display order for client-facing display.
- 2026-08-12: Client-facing service lists in the bot must be paginated when they grow large.
- 2026-08-12: Manual appointments may use a one-off custom service that is not saved in the partner-defined service list.
- 2026-08-12: In manual appointments, the master may override selected service price and/or duration only for that appointment.
- 2026-08-12: If a manual appointment uses overridden price and/or duration for a partner-defined service, the client sees a marker that the value was changed by the master.
- 2026-08-12: One-off custom services in manual appointments appear in client history as normal appointment service lines.
- 2026-08-12: Multi-service appointment snapshots should be represented conceptually as appointment service item/line records under the appointment, one line per selected/custom service.
- 2026-08-12: If no slots are available for the selected service(s), the bot shows that there are no suitable slots in the searched/nearest period and suggests contacting the master.
- 2026-08-12: Near-fit tolerance is included in MVP and is partner-configurable.
- 2026-08-12: Default near-fit tolerance is 10 minutes.
- 2026-08-12: Near-fit tolerance applies only when the appointment exceeds the end of an availability window by the allowed tolerance.
- 2026-08-12: Near-fit tolerance does not allow overlap with blocked time or another `confirmed` appointment in MVP.
- 2026-08-12: Near-fit slots are shown to the client with a marker that they require master confirmation.
- 2026-08-12: Near-fit bookings always start as `requested`, even if the partner uses auto-confirmation.
- 2026-09-08: Top-level application boundaries are confirmed for the technical spec draft: `core`, `partners`, `accounts`, `bot`, `clients`, `catalog`, `schedule`, `appointments`, `notifications`, `broadcasts`, `messaging`, `finance`, and `audit`. (`integrations` was added by the 2026-10-08 outbox decision.)
- 2026-09-08: `accounts` and `clients` are confirmed as separate modules; there will be no generic `users` app in MVP. `accounts` owns platform/admin users, while `clients` owns Telegram identities, partner-scoped client profiles, manual clients, and partner-bot communication flags.

## ASSUMPTION

- 2026-08-06: Repeat visits, smart broadcasts, loyalty, and partner programs are likely future expansion areas.
- 2026-08-06: The first useful product may need a connected bundle of booking, reminders, user messages, and a small client account rather than a single isolated feature.
- 2026-08-06: TableOS patterns for encrypted bot tokens, polling runtime, runtime middleware, bot settings, and partner-scoped admin are likely relevant references.
- 2026-08-06: TableOS `apps/users` identity split is relevant, but its staff/admin-access complexity should be simplified for BoteraMaster MVP if possible.
- 2026-08-06: TableOS content/settings patterns are relevant for default texts, button labels, partner overrides, template fallback, and settings validation; BoteraMaster needs to extend this with translations.
- 2026-09-17: After reviewing TableOS `bot`, `core`, `apps/partners`, and `apps/users`, Django + aiogram 3.x is the preferred reference direction for the BoteraMaster MVP bot runtime unless implementation reveals a concrete blocker.
- 2026-09-17: Reuse conceptually from TableOS: encrypted bot token handling, multi-bot polling runner shape, runtime config validation, duplicate-token safety, partner runtime middleware/context, per-update partner/bot state checks, partner-customized button-label filters, safe template fallback, and partner-scoped admin querysets/FK filtering.
- 2026-09-17: Do not copy TableOS hospitality handlers/business logic, menu/cart/orders/tables/billing flows, `AdminAccessProfile` / section-permission complexity, single large content settings structure, global `is_blocked`, or per-partner file logging as MVP defaults.
- 2026-08-06: Multilingual partner-edited content still needs exact storage/editing/validation design.
- 2026-08-06: Partner schedule editing likely needs a convenient calendar-like admin UI for weekly/monthly planning and available hours.
- 2026-08-22: Technical spec draft recommends a modular monolith; final approval is still required before implementation. (Superseded: the modular monolith was approved through `IMPLEMENTATION_PLAN_APPROVED` on 2026-10-08; `TECH_SPEC_APPROVED` was never used.)
- 2026-09-08: PostgreSQL is confirmed as the real MVP production database target; SQLite may be used only for early local experiments if useful.
- 2026-09-08: The `selectors.py` / `services.py` convention is confirmed as the intended project rule: non-trivial tenant-sensitive reads go through selectors, and business mutations go through services.

## OPEN QUESTION

Entries marked "Resolved by implementation" were closed by the implemented MVP and checked in
the documentation/code audit on 2026-11-14. New questions from that audit are in
`docs/discovery/OPEN_QUESTIONS.md` > Decisions Needed After Pilot Acceptance.

- Future studio support may require extending the partner concept, but this is outside MVP.
- Exact dependency/version choices, model/migration details, project skill, and implementation work remain gated by explicit milestone approval.
- Product problem validation remains open because the current product origin is TableOS analogy and Botera ecosystem strategy, not a concrete observed "before BoteraMaster" scenario from a master.
- Exact post-MVP advanced no-show consequence rules are not approved.
- Exact future bot-mediated messaging moderation/abuse/reporting controls are not approved.
- Resolved by implementation: sensitive-data helpers live in `core.security` (`crypto`, `fingerprints`, `masking`) with focused tests.
- Partly resolved by implementation: diagnostic enum/class names are `PlatformDiagnostic.Component` / `Severity` and the dashboard is **Audit > Worker heartbeats**. Metadata schemas, aggregation/deduplication, and emitters for most codes are still open. (Resolved on 2026-12-10 except a formal metadata schema per code: emitters exist for every observable situation and repeats are deduplicated per hour.)
- Exact post-MVP manual prepayment lifecycle is not approved.
- Partly resolved by implementation: per-recipient retry backoff is 1/5/15 minutes with Telegram `retry_after` honored (corrected 2026-12-11: 3 attempts in total, so only the 1-minute and 5-minute waits are used). Global concurrency and alert thresholds are not approved.
- Resolved by implementation: exact command names/URLs are in `docs/spec/RUNBOOK_DRAFT.md` > Command Reference and Partner Web Surfaces.
- Future Botera ecosystem architecture and cross-product partner-program design are not approved.
- Resolved by implementation: day/week/month calendar, quick create, copy day/week, appointment panel, mobile smoke check, and mouse/touch range selection (2026-12-10) exist.
- Future expansion of near-fit tolerance to blocked-time or confirmed-appointment overlaps is not approved.
- Resolved by implementation: localized appointment history labels exist for `uk`, `ru`, and `en`.
- Resolved by implementation: localized Telegram pagination controls exist for `uk`, `ru`, and `en`.
- Resolved by implementation: `docs/spec/SCHEMA_DRAFT.md` was reconciled with the implemented model and field names on 2026-11-14; the models and migrations are authoritative.
- `docs/spec/ECOSYSTEM_GUARDRAILS_DRAFT.md` captures draft ecosystem guardrails from advisory discussion; exact Partnership/Discovery architecture, first event payloads, and future partner-program panel UX are still open.

## REJECTED

- 2026-08-06: Shared platform bot as the primary MVP bot model is rejected for now.
- 2026-08-06: Manual prepayment by requisites is not part of MVP.
- 2026-08-07: Data export is not required in MVP.
- 2026-08-07: Client self-service data deletion request through the bot is not part of MVP.
- 2026-08-07: Reviews are not part of MVP.
- 2026-08-07: Employee roles are not part of MVP.
- 2026-08-07: Online payments are not part of MVP.
- 2026-08-07: Repeat previous service is not part of MVP.
- 2026-08-07: Google Calendar integration is not part of MVP.
- 2026-08-07: Loyalty is not part of MVP.
