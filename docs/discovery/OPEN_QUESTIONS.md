# Open Questions

Status: consistency pass on 2026-10-02 before implementation planning; reconciled with the
implemented MVP on 2026-11-14, 2026-12-10, and 2026-12-11.

This file contains questions that remain open after discovery approval and technical-spec interviews. They are separated by whether they block implementation planning, are design details that can be resolved during implementation, or are explicitly post-MVP/future topics.

## Blocks Implementation Planning

No blocking open questions remain. All approved MVP milestones are implemented.

## Decisions Needed After Pilot Acceptance

The questions raised by the 2026-11-14 audit were answered on 2026-12-10 (see below).

Open questions for the Telegram Mini App (`docs/spec/MINI_APP_PLAN.md`), each with the phase that
needs the answer:

Salons (`docs/spec/SALONS_PLAN.md`, user decisions of 2026-12-11 in `DECISION_LOG.md`): the plan
lists defaults Claude proposed (a master is a calendar resource with a non-admin platform user,
one master per visit, "any free master" assigns the first free master in the salon's order, a
reschedule keeps the master, one location); each may change before its phase starts.

- Owner side in the Mini App (planned 2026-12-11, `MINI_APP_PLAN.md` > Phases): which sections
  come first (proposed: masters and their services, then clients, then finance, then booking
  and bot settings); what stays web-only (proposed: bot token and content texts, broadcasts,
  data imports); whether it is one app with an owner tab or a separate entry button. Since
  2026-12-11 these screens follow team roles (`team.permissions`), so an administrator with a
  salon right can use them too.
- Moving a booking to another master (built 2026-12-15, admin only): whether the move should
  also take the new master's own price and duration for the services (now it keeps the booking's
  price and duration, so the client's terms never change without asking), and whether the bot
  and the Mini App should offer the move (the service `appointments.master_moves` is ready).
- Before the store apps (phase 6): one Botera app or a branded app per partner (Apple accepts
  template apps only from the content provider, guideline 4.2.6); the login method without
  Telegram; in-app account deletion, which Apple requires and which reopens the deferred
  self-service client deletion; push notifications as a delivery channel.

## Implementation Design Details

Resolved by the implementation:
- Calendar treatment: week view by default with day/month views, quick-create form, copy
  day/week, appointment detail panel, conflict list with bulk actions, and a 390 px mobile smoke
  check, and mouse/touch range selection on a 30-minute time strip.
- Localized wording: seeded for `uk`, `ru`, and `en` in `apps/bot/content.py`.
- Pagination controls and appointment history labels: implemented as localized system-only text.
- Broadcast backoff: up to 3 attempts per recipient in total, waiting 1 minute and then 5 minutes,
  or Telegram's `retry_after` when present. Worker health thresholds are in the runbook.
- Broadcast pacing: each Beat tick (1 s) serves up to 20 partner bots with one recipient each,
  and a bot that sent a broadcast message less than `MIN_BROADCAST_SEND_INTERVAL_SECONDS` (0.5 s)
  ago waits for a later tick. Campaigns of different partners progress side by side.
- Minimum pilot path: `IMPLEMENTATION_PLAN.md` > First Pilot Cut; the full MVP was implemented.

Still open:
- Global broadcast safety limits and alerting thresholds beyond the worker health dashboard.

## Resolved During Later Consistency Passes

- 2026-12-11: Partners can give the Mini App their own main color and a light background tint
  in admin (user: "что б партнеры могли чуть в свои цвета мини апп приводить"); light or dark
  stays the user's Telegram theme. A logo is not asked for yet.

- 2026-12-10: Client-visible appointment change proposals exist both in admin and in the master
  Telegram workspace.
- 2026-12-11: Partners configure in admin what the bot and the Mini App show (user: "everything
  in the bot and in the Mini App"): the client and master menus (buttons, order, rows), where the
  bot offers the app, the chat menu button, and every Mini App text in `uk`/`ru`/`en`. Earlier
  default "fixed Mini App texts" is replaced.
- 2026-12-11: The Mini App is switched on per partner in admin, separately for clients and for
  the master (`bot.PartnerMiniAppSettings`), plus the platform address `MINI_APP_URL` (user
  decision).
- 2026-12-11: Applying a template or copying a schedule adds only hours not yet open, and a
  penalty its appointment's corrected status no longer supports is not a debt of that
  appointment (user decision, one rule for every channel).
- 2026-12-11: Mini App idempotency keys for create endpoints live in the shared Redis cache
  (`CACHES` is configured in phase 3); no model (user decision).
- 2026-12-11: After a status correction, a penalty the new status no longer supports is offered
  for waiving in admin and in the Telegram workspace (user decision).
- 2026-12-11: Paid penalties count as actual revenue on the date they were marked paid, also when
  the appointment is cancelled later (decided by Claude at the user's request).
- 2026-12-10: Clients the bot cannot reach get direct, audited appointment changes in admin; the
  reason is optional. The Telegram workspace offers the same change without a time change.
- 2026-12-10: Manual clients are linked by merging them into the phone-matched Telegram profile
  after the master confirms; the Telegram profile stays.
- 2026-12-10: Owners can edit or delete a future availability window; appointments left outside
  availability are listed, need confirmation, and then appear in the conflict list.
- 2026-12-10: The calendar has mouse/touch range selection in day and week views; the date/time
  quick-create form stays as the second way.
- 2026-12-10: Every partner-visible failed notification can be resent from admin; failed
  appointment proposals also get the master's Telegram failure alert with a retry button.
- 2026-12-10: Platform diagnostics are emitted for every runtime situation the application can
  observe (runner, Telegram delivery, Celery task failures, notification retries, broadcasts,
  health, stranded work, token decryption, content fallbacks, cleanup); see
  `DIAGNOSTICS_TAXONOMY.md` > Implementation Status. Superusers can mark diagnostics resolved.
- 2026-12-10: The integration outbox records the appointment lifecycle and new partner clients;
  delivery stays disabled until a consumer product exists.
- 2026-12-10: The polling runner checks every running bot's token with `getMe` every 5 minutes and
  stops only the bot whose token Telegram revoked.
- 2026-12-10: Compiled translations stay out of git; the test session compiles stale `.po`
  catalogs with a small built-in compiler, so a bare checkout without GNU gettext passes.
- 2026-12-10: The `common.*` / `error.*` keys are registry keys. Only keys a bot flow uses are
  created (10 `common.*`, 4 `error.*`); the rest of the 2026-10-02 list is not created.

- 2026-12-10: A Telegram token rejection when the polling runner starts moves only that bot to
  `error` and writes `bot_runner.token_validation_failed`; the runner keeps polling the other
  bots. This was already required by `PRODUCT_REQUIREMENTS.md` > Partner And Bot Setup.
- 2026-12-10: Failed reminders keep the implemented policy of 3 delivery attempts in total, waiting
  1 minute after the first failure and 5 minutes after the second. Documents that described a
  1 -> 5 -> 15 minute sequence were corrected.
- 2026-12-10: Final `ScheduledNotification` rows are cleanup-eligible 90 days after the later of
  creation and due time; queued and sending rows are never deleted.
- 2026-12-10: Admin translations are compiled during the Docker image build and by the local
  Compose `init` service; GNU gettext is approved as an image dependency.

- Master-facing Telegram delivery uses an explicit partner-scoped owner/master Telegram contact binding created through a signed deep link in the partner's own bot. The bot token is not treated as proof of owner identity. MVP can start with one primary contact while keeping the model expandable.
- Exact min/max values for slot step, booking horizon, reminders, quiet hours, cancellation deadline, near-fit tolerance, stale requested reminders, and morning digest are approved and belong in settings validation.
- Multilingual content registry is approved at key group/editable-vs-system-only/placeholder-validation level. Exact localized default wording remains an implementation/copy task.
- `ClientProfile` communication flags stay on the partner-scoped client profile in MVP; no separate communication-state model is required.
- Telegram delivery failures shown to partners use localized business-friendly labels derived from stable failure codes. Raw Telegram payloads and exception text remain masked diagnostics only.
- Confirmed appointment overlap protection is scoped to `BookingResource`, not directly to whole partner. Solo-master MVP has one default booking resource per partner.
- `docs/spec/SCHEMA_DRAFT.md` is approved as the implementation-planning data map. Exact Django model/field names and migration details can still be adjusted during implementation, but entity boundaries and approved invariants should not drift without an explicit decision.
- Booking-resource advisory-lock helper is approved: immutable unique `BookingResource.advisory_lock_key`, fixed PostgreSQL advisory-lock namespace, and `pg_advisory_xact_lock(namespace, advisory_lock_key)` inside the same transaction as the fresh overlap check and appointment write.
- Sensitive-data helper strategy is approved: encrypted bot tokens through a `cryptography`/Fernet-style key-ring wrapper, non-reversible HMAC token fingerprints for duplicate-token checks, normalized unencrypted phone/message/private-note business storage in MVP, and shared masking/redaction helpers for logs, diagnostics, audit payloads, exceptions, and raw external payloads.
- `docs/spec/RUNBOOK_DRAFT.md` is approved as the MVP operational runbook direction. Exact Docker Compose service names, Django management commands, URLs, and host log commands are finalized during implementation when those artifacts exist.
- `docs/spec/DIAGNOSTICS_TAXONOMY.md` is approved as the MVP platform-diagnostic taxonomy. Exact enum/class names, metadata schemas, aggregation/deduplication behavior, and superuser dashboard filters are finalized during implementation.
- Operational retention direction is approved: noisy delivery/broadcast/system diagnostic records default to 3 months, partner-visible audit to 6 months, and core business history is retained while partner data is retained.
- Partner onboarding uses a dedicated owner-facing setup guide with required and operational sections, progress, completion states, and direct tenant-scoped action links. Dashboard, Bot workspace, Partner admin, and pilot-readiness checks derive setup facts from the same composed onboarding selector.

## Product Validation And Risk

These should be tracked during MVP/pilot, but they do not block writing a coherent technical plan.

- How will the product problem be validated before or during MVP, given that the product origin is TableOS analogy and Botera ecosystem strategy rather than a concrete observed "before BoteraMaster" scenario from a master?
- What business metrics define success for the first release? Examples may include active partners, bookings created, repeat usage, reminder reliability, broadcast usage, and partner retention.
- What makes a solo master choose BoteraMaster instead of Google Calendar, Telegram notes, existing booking systems, or manual messages?

## Future And Post-MVP Design

These are explicitly not required to start the MVP implementation.

- How should future discounts, promo codes, bonuses, loyalty balances, and manual price adjustments extend appointment totals after MVP?
- For post-MVP manual prepayment by requisites, how should it be marked: requested, sent, confirmed, rejected, expired?
- For post-MVP manual prepayment, should the client send proof through the bot and the master approve it with inline buttons?
- How should the future Botera ecosystem layer, including cross-product promotions, bonuses, and partner programs, stay separate from BoteraMaster MVP?
- Which future external integrations, if any, should be prioritized after MVP: Google Calendar, online payments, Instagram, WhatsApp, SMS, email, or something else?
- What moderation/abuse/reporting controls should be added later if bot-mediated client-master messages create support or misuse cases?
