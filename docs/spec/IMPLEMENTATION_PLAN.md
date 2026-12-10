# BoteraMaster Implementation Plan

Status: approved implementation plan after `IMPLEMENTATION_PLAN_APPROVED` on
2026-10-08; all explicitly approved MVP milestones, including Pilot Acceptance
And Release Hardening, are implemented. Requirements that the code does not yet
meet are listed under **Known Gaps After Pilot Acceptance**.
Last updated: 2026-12-10.

This document translates the approved MVP specification into an implementation sequence. It does not create or approve future application code, migrations, dependencies, AGENTS.md changes, or project skills by itself.

## Approval Boundary

Approved for implementation planning:
- MVP product behavior in `PRODUCT_REQUIREMENTS.md`.
- Domain model direction in `DOMAIN_MODEL.md`.
- Data map in `SCHEMA_DRAFT.md`.
- Architecture decisions in `ARCHITECTURE_DECISIONS.md`.
- Operational runbook direction in `RUNBOOK_DRAFT.md`.
- Platform diagnostics taxonomy in `DIAGNOSTICS_TAXONOMY.md`.

Still requires explicit approval before future milestone work:
- project skills, if any
- dependencies or version changes not already approved
- migrations/models outside the currently approved milestone
- application code outside the currently approved milestone

## Recommended Stack

Backend:
- Django modular monolith.
- PostgreSQL production database.
- Redis broker.
- Celery workers plus scheduler/beat.
- aiogram 3.x for Telegram bot runtime, following the TableOS direction unless implementation discovers a concrete blocker.

Security/supporting libraries:
- `cryptography` for bot token encryption, preferably Fernet/MultiFernet through a small `core.security.crypto` wrapper.
- HMAC token fingerprinting through a dedicated secret from environment/secret storage.
- Environment-based configuration for secrets and deployment settings.

Frontend/admin:
- Start with Django admin or pragmatic server-rendered admin screens where possible.
- Add custom partner admin views for Calendar, Dashboard, Bot, and operational workflows that Django admin cannot make usable enough.
- Keep superuser admin pragmatic/Django-admin-like in MVP, with dedicated health/setup/problem views.

Deployment:
- Docker Compose MVP.
- Services: one-shot `init`, `web`, `bot-runner`, `celery-beat`, `notifications-worker`, `broadcast-worker`, `default-worker` (also consumes `maintenance`), `postgres`, `redis`; production adds `caddy` as the only public ingress.

## Project Layout Direction

Recommended top-level Django apps:
- `core`
- `partners`
- `accounts`
- `bot`
- `clients`
- `catalog`
- `schedule`
- `appointments`
- `notifications`
- `broadcasts`
- `messaging`
- `finance`
- `audit`
- `integrations`

Recommended per-app files:
- `models.py`
- `selectors.py`
- `services.py`
- `admin.py`
- `forms.py`
- `tasks.py` where the app owns async work
- `interfaces.py` only for stable cross-app contracts that would otherwise become messy

Rules:
- Non-trivial partner-scoped reads go through selectors.
- Business mutations go through services.
- Cross-app writes should call another app's service instead of casually mutating foreign models.
- Handlers/admin/actions stay thin and delegate to services/selectors.

## Integration Layer Direction

BoteraMaster should include a small `integrations` app/module early in implementation.

Purpose:
- Store and deliver integration events produced by BoteraMaster domain changes.
- Keep future Partnership/Discovery communication behind explicit boundaries.
- Prevent direct coupling to TableOS/BoteraMarket, Partnership, or Discovery models/tables.

Boundaries:
- `integrations` publishes facts, not partnership decisions.
- It must not contain Partnership rule-engine logic.
- It must not issue rewards, calculate cross-business conditions, or own partner-program state.
- It must not make core booking/appointment flows fail just because Partnership is unavailable.

Initial shape:
- Generic `IntegrationEvent`/outbox record.
- `event_id` UUID for idempotency.
- `event_type`, source product/business identifiers, integration-safe payload, status, attempts, timestamps, and retry timing.
- Service helper to create events from domain services.
- Celery task/worker path to deliver pending events later.
- Optional future subpackage such as `integrations/partnership/` for Partnership API client, schemas, and event mapping.

Operational rule:
- Domain services can create outbox events in the same local DB transaction as the source business change.
- Network delivery happens after commit through background jobs.
- No Telegram, HTTP, sleep, or retry loop runs inside the source business transaction.

## TableOS Reuse Policy

Direction:
- Start BoteraMaster as a clean Django project.
- Use TableOS as a reference implementation, not as a codebase to copy wholesale.
- Port small, proven patterns manually when they fit BoteraMaster's model.

Concepts worth reusing:
- Django modular-monolith shape with `apps`, `bot`, and `core`.
- aiogram polling runner direction.
- Runtime bot config validation before polling starts.
- Partner runtime middleware/context pattern.
- Partner-bound base model/query convention.
- Bot token encryption wrapper idea, expanded for key ids/fingerprints/key rotation.
- Partner-scoped admin filtering.
- Template rendering fallback idea, but implemented through BoteraMaster's multilingual registry/override design.
- Focused tests around bot runtime, navigation/pagination, and partner scoping.

Do not copy blindly:
- Hospitality business logic: tables, menu/cart/orders/billing/staff-call flows.
- TableOS `apps/users` access model with staff roles, section permissions, and presets.
- TableOS thick `PartnerBotSettings` content model, because BoteraMaster needs `SystemTemplate` + `PartnerTemplateOverride` per key/language.
- TableOS global Telegram blocked flag as-is; BoteraMaster communication state is partner-scoped on `ClientProfile`.
- Any TableOS shortcut that assumes cafe/shop workflows instead of appointment time safety.

Rationale:
- The TableOS stack is a good proof that Django + aiogram + Celery + Docker Compose works for this product family.
- A clean start avoids dragging cafe-specific coupling into BoteraMaster and keeps the solo-master MVP understandable.

## Foundation Milestone

Status: implemented on 2026-10-12.

Goal:
- Create the project skeleton and core conventions without implementing large business workflows yet.

Deliverables:
- Django project/app skeleton.
- Environment/settings split.
- PostgreSQL/Redis local Docker Compose.
- Base UUID/timestamp model primitives.
- Money helper for minor units.
- Timezone helper conventions.
- Partner-bound base/query conventions.
- Shared masking/redaction helpers.
- Token crypto wrapper and token fingerprint helper.
- Platform diagnostic skeleton.
- Audit/diagnostics/retention contracts without full UI polish.
- Minimal integration/outbox contracts and app skeleton.

High-value tests:
- token encryption/decryption
- key-ring decrypt behavior
- token fingerprint stability/non-reversibility expectation
- masking/redaction helpers
- partner-bound queryset/service guard basics
- integration event idempotency/status basics

Exit criteria:
- Project boots locally.
- Tests run.
- No business workflow depends on unscoped partner data access.
- Later milestones have a lightweight way to emit audit/diagnostic events from the start.
- Later milestones have a lightweight way to record integration events without network I/O in domain transactions.

## Tenant And Admin Milestone

Status: implemented on 2026-10-12.

Goal:
- Establish partner setup, admin identity, and tenant isolation before bot and booking logic.

Deliverables:
- Partner model and lifecycle states.
- Account/owner access.
- Superuser-created partner onboarding.
- Setup-required checks.
- Partner admin scoping.
- Basic partner dashboard placeholder.

High-value tests:
- partner owner sees only own partner data
- superuser can access all partner scopes
- setup-required state blocks client-facing bot eligibility

Exit criteria:
- A superuser can create a partner and owner account.
- Partner owner can log in and see only their area.
- Incomplete partner cannot be treated as bot-runtime eligible.

## Bot Runtime Milestone

Status: implemented on 2026-10-12. Runtime health fields and runtime error
diagnostics are still open; see Known Gaps.

Goal:
- Connect partner bot instances safely before building full booking flows.

Deliverables:
- BotInstance model with encrypted token, key id, token fingerprint, masked display.
- Bot status handling: active, paused, suspended, error.
- Token validation at save/check time where possible.
- Duplicate-token safety.
- Simple runner loading eligible active bots at startup.
- Runtime partner context middleware.
- Bot health/status fields.

High-value tests:
- invalid token handling
- duplicate active token detection
- encrypted token missing/corrupted key failure
- runtime eligibility filtering
- partner/bot paused/suspended blocks handling

Exit criteria:
- Active eligible bot can run through polling in development.
- Unsafe/incomplete bot config is skipped with masked diagnostics.
- Token/status changes require runner restart/redeploy in MVP and docs/admin text reflect this.

## Identity And Catalog Milestone

Status: implemented on 2026-10-12.

Goal:
- Establish client identity/profile separation and partner-defined service catalog.

Deliverables:
- TelegramIdentity.
- ClientProfile with partner-scoped communication flags.
- Manual client profile support.
- Basic linking suggestion by phone for manual profile + Telegram identity.
- ServiceCategory and Service.
- Partner admin CRUD for categories/services.
- Bot pagination primitives for lists.

High-value tests:
- one Telegram identity can have multiple partner client profiles
- manual client without Telegram identity works
- marketing opt-out and bot_unreachable are partner-scoped
- inactive category/service is hidden from booking but historical data remains displayable

Exit criteria:
- Partner can create categories/services.
- Bot/admin can resolve or create client profile in partner scope.

## Schedule Milestone

Status: implemented on 2026-10-12.

Goal:
- Build the time availability engine before appointments rely on it.

Deliverables:
- BookingResource with immutable advisory_lock_key.
- Default booking resource per solo partner.
- AvailabilityWindow.
- BlockedTime.
- AvailabilityTemplate and template windows.
- Slot generation for selected service durations.
- Booking horizon and slot step settings.
- Near-fit tolerance.
- Conflict preview/records where needed.

High-value tests:
- slot generation with availability windows
- blocked time removes slots
- booking horizon limits slots
- multi-service duration
- near-fit only extends past availability window end and never overlaps blocked/confirmed time
- no past availability/block creation through normal service

Exit criteria:
- Given partner, booking resource, selected services, and date range, service can return valid slots.
- Schedule data is partner/resource scoped and indexed in the planned query shape.

## Appointment Core Milestone

Status: implemented on 2026-10-12.

Goal:
- Implement appointments, snapshots, statuses, and confirmed overlap safety.

Deliverables:
- Appointment.
- AppointmentServiceItem.
- Appointment status transitions.
- Confirmed-overlap service with transaction + `pg_advisory_xact_lock(namespace, advisory_lock_key)`.
- Requested appointment creation without slot blocking.
- Manual appointment creation.
- Basic appointment admin views/actions.

High-value tests:
- confirmed appointments cannot overlap for one booking resource
- requested appointments may overlap but confirmation re-checks availability
- concurrent confirmation/create is protected by advisory lock helper
- service item snapshots remain stable after service edits
- final statuses do not block slots

Exit criteria:
- System can create requested and confirmed appointments safely.
- Manual appointments can be created with manual clients and custom service item lines.

## Client Booking Flow Milestone

Status: implemented on 2026-10-12.

Goal:
- Build the client-facing happy path before advanced reschedule/penalty flows.

Deliverables:
- Start/profile language handling.
- Category selection.
- Multi-service selection.
- Booking summary.
- Date and slot selection.
- Final confirmation.
- Auto/manual confirmation mode.
- Requested cancellation by client.
- Basic appointment history/profile views with pagination.

High-value tests:
- booking flow revalidates selected services and slot before creation
- auto-confirm creates confirmed appointment and blocks slot
- manual-confirm creates requested appointment
- near-fit always becomes requested
- Telegram pagination does not exceed practical message/keyboard limits

Exit criteria:
- First real pilot client can book through a partner bot.
- Partner receives new confirmed/requested appointment notification path.

## Notifications Milestone

Status: implemented on 2026-10-12.

Goal:
- Make reminders and service notifications durable/idempotent.

Deliverables:
- ReminderRule.
- ScheduledNotification.
- DeliveryAttempt.
- Celery/beat dispatchers.
- Client reminders for confirmed appointments.
- Master reminders.
- Morning digest.
- Stale requested reminders.
- Failed reminder marker and manual retry action.
- Quiet hours behavior.

High-value tests:
- reminder creation only after confirmed
- old reminders stale/cancel on move/cancel/complete/no_show
- quiet-hours delayed reminders skip if obsolete
- idempotency prevents duplicate sends
- terminal Telegram failure marks partner-scoped client unreachable

Exit criteria:
- Confirmed appointments receive scheduled reminders.
- Failed reminders become visible to partner after retry exhaustion.

## Reschedule And Proposal Milestone

Status: implemented on 2026-10-13.

Goal:
- Add appointment change/reschedule flows using unified proposals.

Deliverables:
- AppointmentProposal.
- AppointmentProposalOption.
- AppointmentProposalOptionItem.
- Master proposed alternatives for requested appointment.
- Master proposed reschedule/change for confirmed appointment.
- Client-initiated reschedule following auto/manual mode.
- Proposal expiration handling.

High-value tests:
- new pending proposal supersedes previous pending proposal
- accepted option re-checks availability
- requested alternative proposal expiry cancels requested appointment
- confirmed appointment remains unchanged while proposal pending

Exit criteria:
- Partner and client can handle the normal reschedule/change paths without manual DB intervention.

## Penalties And Finance Milestone

Status: implemented on 2026-10-13.

Goal:
- Add penalties, no-show/late-arrival, basic reports, and expenses.

Deliverables:
- Penalty.
- PenaltyApplication.
- Late cancellation penalty creation.
- No-show and late-arrival penalty creation/suggestion.
- Apply unpaid penalties to appointment total.
- Paid/waived/released/settled flows.
- Expenses.
- Actual and expected revenue reports.

High-value tests:
- penalty lifecycle: unpaid, applied, settled, released, paid, waived
- cancelling appointment before settlement releases applied penalty
- money totals use minor units
- reports include penalties correctly and use partner timezone

Exit criteria:
- Partner can manage penalty debt and basic finance/reporting without spreadsheet fallback for MVP cases.

## Content, Messaging, Broadcasts Milestone

Status: implemented on 2026-10-13.

Goal:
- Complete flexibility and engagement features after booking/notification core is safe.

Deliverables:
- SystemTemplate and PartnerTemplateOverride.
- Template validation with placeholder allowlists/sample contexts.
- Partner content admin with language tabs and reset-to-default.
- Client-master messaging through bot.
- BroadcastCampaign, BroadcastTemplate, BroadcastRecipient.
- Broadcast filters and buttons.
- Broadcast pacing/backoff.
- Marketing opt-out.

High-value tests:
- template unknown placeholder blocks save
- fallback to system default per language
- message delivery terminal failure marks client unreachable
- broadcast excludes opted-out/unreachable clients
- broadcast resumes from unsent recipients after worker restart

Exit criteria:
- Partner can customize content, message clients, and send basic marketing broadcasts safely.

## Audit, Diagnostics, Cleanup Milestone

Status: implemented on 2026-10-13.

Goal:
- Finish operational visibility and data hygiene.

Note:
- The skeleton and emission contracts start in the Foundation milestone.
- This milestone finishes partner/superuser views, cleanup jobs, retention behavior, and health/problem polish.

Deliverables:
- Partner-visible AuditEvent.
- PlatformDiagnostic taxonomy implementation.
- WorkerHeartbeat/current health records.
- Superuser health/problem views.
- Cleanup jobs for retain_until records.
- Runbook command implementation and docs update.

High-value tests:
- partner audit visibility is partner-scoped
- diagnostics redact sensitive payloads
- cleanup deletes only cleanup-eligible expired records
- worker health thresholds map to OK/Warning/Critical

Exit criteria:
- Superuser can see operational health and problems.
- Partner can see business-friendly activity log.
- Noisy records clean up without touching business history.

## Pilot Wiring Milestone

Status: implemented on 2026-11-01 after explicit approval with
`PILOT_WIRING_APPROVED`; production ingress dependencies were approved with
`PRODUCTION_INGRESS_DEPENDENCIES_APPROVED` on 2026-10-29.

Goal:
- Turn the implemented domain foundations into a runnable first pilot path
  without broadening product scope or adding Partnership/Discovery logic.

Why this milestone exists:
- The durable notification, broadcast, and messaging state machines already
  exist, but their Celery entrypoints are intentionally inert until a real
  Telegram transport adapter is wired.
- Client-facing Telegram delivery can use `ClientProfile.telegram_identity`.
- Master-facing Telegram delivery still needs an explicit partner-scoped owner
  Telegram contact/binding; admin `User` accounts are not Telegram chats.
- The owner/master binding should be created through a signed deep link opened
  in the partner's own bot; a normal client `/start` never grants master
  delivery privileges.
- The polling runner exists, but business routers still need to be attached in
  a controlled, thin-adapter layer.

Deliverables:
- Partner-scoped owner/master Telegram contact binding for master-facing bot
  notifications, stale-request reminders, morning digests, and client-master
  messages. MVP starts with one primary contact, with the model kept expandable
  for extra recipients later.
- Signed admin-link flow that binds a Telegram identity/chat to the partner
  owner/master contact without trusting manually submitted chat ids.
- Telegram delivery adapter that sends through the partner bot token and maps
  Telegram errors into business-friendly failure codes without persisting raw
  payloads.
- Non-inert Celery tasks for due notifications and queued broadcasts, using the
  already implemented durable service state machines.
- A queued conversation-message dispatch path for master replies and
  client-to-master messages once master Telegram binding exists.
- Initial bot router wiring for `/start`, language/profile basics, and the
  already implemented booking service primitives.
- Smoke/test commands or tests for a real test bot token without saving raw
  tokens in code, docs, or logs.
- Runbook updates for starting runner/workers and checking end-to-end pilot
  delivery.

High-value tests:
- Telegram adapter maps success, terminal blocked/deactivated errors, and
  rate-limit retry hints into existing delivery result objects.
- Notification task dispatches due records through the adapter and remains
  idempotent.
- Broadcast task resumes queued recipients without duplicate sends and respects
  per-bot pacing.
- Master-facing delivery skips or fails safely when a partner has no Telegram
  owner contact bound.
- Bot routers preserve partner context and never derive tenant scope from
  untrusted callback payloads alone.

Exit criteria:
- A configured test partner can run through a minimal Telegram pilot: bot
  starts, client identity/profile is resolved, services and slots can be
  selected, an appointment can be requested/confirmed, and at least client
  delivery records are sent or fail durably.
- Master-facing notifications have a clear working path or an explicit
  partner-visible setup warning when owner Telegram binding is missing.
- Existing business services stay thin and no Telegram/network I/O runs inside
  source transactions.

## First Pilot Cut

If implementation gets too large, the smallest useful pilot should keep:
- partner/admin setup
- bot token/runtime
- client identity/profile
- catalog
- availability windows/basic calendar
- appointment creation/confirmation
- client booking flow
- basic reminders
- partner appointment/client admin
- audit/diagnostics enough to debug pilot issues

Features that may be delayed inside MVP implementation if needed:
- polished mobile calendar interactions
- multiple saved availability templates
- broadcasts
- penalties beyond no-show/late-cancel basics
- expenses/reports polish
- full partner content override breadth
- advanced proposal UI polish

Do not cut:
- tenant isolation
- encrypted bot tokens
- confirmed overlap protection
- appointment snapshots
- reminder idempotency
- partner-scoped client profiles

## Pilot Acceptance And Release Hardening Milestone

Status: completed on 2026-11-11 after explicit approval with
`PILOT_ACCEPTANCE_APPROVED` and the evidence recorded in
`PILOT_ACCEPTANCE.md`.

Goal:
- Prove the implemented MVP as a reproducible pilot candidate before adding
  more product scope.
- Turn runbook-only expectations into executable checks where practical.
- Find and repair integration, restart, deployment, and real Telegram-flow
  defects without redesigning approved business behavior.

Scope:
- Traceable acceptance coverage for client booking, master operations,
  notifications, proposals, messaging, penalties, broadcasts, and admin.
- Clean Docker Compose bootstrap against PostgreSQL and Redis.
- Restart/resume and idempotency checks for runner, beat, and isolated workers.
- Production Compose/settings validation, ingress smoke checks, and backup/
  restore rehearsal safety.
- Tenant-isolation and sensitive-data regression checks on pilot-critical paths.
- Live test-bot verification where an external Telegram interaction is needed.

Boundaries:
- No new product feature is implied by this milestone.
- Fixes stay inside already approved MVP behavior unless the user explicitly
  approves a product change.
- External Telegram actions that cannot be deterministic in CI remain an
  explicit manual evidence item; domain and adapter behavior still require
  automated coverage.
- Destructive restore tests must use a separate temporary database and must
  never target the active pilot database.

Exit criteria:
- The acceptance matrix in `PILOT_ACCEPTANCE.md` has automated or explicit
  manual evidence for every release-critical scenario.
- Host and Compose/PostgreSQL suites pass from the documented commands.
- A clean Compose project reaches healthy services and passes readiness checks.
- Restarted workers and bot runner resume from durable state without duplicate
  business delivery.
- Production Compose configuration validates with safe example inputs.
- Backup verification and isolated restore rehearsal succeed.
- Remaining limitations are documented and do not block the first pilot.

## Known Gaps After Pilot Acceptance

Found by the documentation/code consistency audit on 2026-11-14 and rechecked
on 2026-12-10, when the items closed that day were removed. Each item is an
approved requirement or documented direction that the code does not fully meet
yet. None of them is scheduled; fixing any of them needs its own approved scope
under the project rules.

Operations and runtime:
- Platform diagnostics are almost empty. `record_platform_diagnostic` and the
  storage exist, but only `cleanup.deleted_records` and
  `bot_runner.token_validation_failed` are emitted. The other bot runner,
  Telegram, job, health, security, broadcast, notification, content, and
  scheduler codes from `DIAGNOSTICS_TAXONOMY.md` have no emitters, and there is
  no admin action to mark a diagnostic resolved.
- The runner never writes `BotInstance.last_started_at` / `last_activity_at`,
  so the partner sees no per-bot activity timestamp (Product Requirements >
  Partner And Bot Setup).
- Runner isolation covers only a Telegram token rejection at startup (closed on
  2026-12-10: that bot moves to `error` and the others keep polling). Any other
  exception from one bot's polling, such as a network error during its startup
  `getMe`, still stops the whole runner, which then restarts.
- A token that Telegram revokes while polling is already running is not
  detected: aiogram keeps retrying `getUpdates` with backoff and the bot stays
  `active`. The partner sees the problem only after a connection check or the
  next runner restart.
- Broadcast pacing is one recipient per second for the whole platform (Beat
  tick, batch size 1), not per bot. It is safe for Telegram limits, but
  concurrent campaigns of different partners slow each other down.
  `MIN_BROADCAST_SEND_INTERVAL_SECONDS` is declared and unused.
- Compiled translations (`*.mo`) are not committed. Since 2026-12-10 the image
  build and the local Compose `init` compile them, but a bare host checkout
  without GNU gettext and without a prior Compose run still fails the four
  `tests/test_admin_i18n.py` tests.
- Default `-created_at` ordering has no tiebreaker (for example on `Penalty`
  and `PenaltyApplication`). Rows created within one clock tick come back in
  arbitrary order; on Windows the clock tick is about 15.6 ms. The two tests
  that depended on this order were made deterministic on 2026-12-10; the
  production ordering itself is unchanged.
- The integration outbox is a contract only: no domain service calls
  `record_integration_event`, and delivery is disabled
  (`INTEGRATION_EVENT_DELIVERY_ENABLED=false`) with no target adapter.

Partner admin:
- Client-visible appointment changes: a master cannot propose changes to the
  services, price, duration, or client-visible comment of a future confirmed
  appointment (Product Requirements > Appointment Management). The
  `appointment_change` proposal type exists in the model and proposal service,
  but no admin or Telegram adapter creates it; only time proposals exist.
- Direct changes for clients without Telegram: appointment time, services, and
  price are read-only in admin, and **Propose another time** refuses clients
  without a Telegram connection. A manual client's appointment can only be
  cancelled and created again; the audited "save directly" path from the
  Product Requirements does not exist.
- Manual client to Telegram profile linking: `manual_client_link_candidates`
  and `link_client_profile_to_telegram_identity` exist, but no partner screen
  suggests a phone match or lets the master confirm the link (Product
  Requirements > Appointment Management).
- Availability windows can only be created (admin, calendar quick create, copy,
  template application). Owners cannot edit or delete a concrete window; there
  is no service for it. A superuser can still edit a window in admin; that goes
  through form validation but bypasses the service and writes no audit event.
- The calendar creates availability, blocked time, and manual appointments
  through a date/time quick-create form. Selecting a range with mouse/touch
  (Product Requirements > Schedule And Availability) is not implemented.
- Manual "notify/resend" exists only for exhausted client reminders, through the
  master's Telegram failure alert. Failed proposal and other service
  notifications have no resend action in admin or Telegram.

Content:
- System-only navigation and button labels are code-owned uk/ru/en strings in
  the bot adapters, not the `common.*` / `error.*` registry keys listed in the
  2026-10-02 decision-log entries. Only two `error.*` keys exist in the
  registry. Behavior matches the rule (system-only, localized); the storage
  location differs from the decision.

## Approval Checklist Review

Recommended approval state:
- Milestone order is approved as the implementation spine.
- Foundation must include small audit/diagnostic/retention contracts, while full visibility/cleanup remains late.
- First Pilot Cut is approved as the practical fallback if the full MVP grows too large.
- Start from a clean Django project and manually adapt TableOS concepts only where they fit.
- Keep the approved stack direction: Django, PostgreSQL, Redis, Celery/beat, aiogram 3.x, Docker Compose.
- Do not create AGENTS.md, project skills, app code, models, migrations, or dependencies until explicit implementation approval.

Recommended next step after approval (done: `AGENTS.md` was approved with
`PROJECT_RULES_APPROVED` on 2026-10-11):
- Draft `AGENTS.md` and project rules that encode the architectural guardrails before writing application code.

## Pre-Code Approval Checklist

Historical: this checklist was completed before the Foundation milestone.

Before writing code, explicitly approve:
- final Django project/package structure
- dependency list
- implementation milestone order
- minimum pilot cut
- AGENTS.md/project rules
- clean-project/TableOS-reference policy

Approval phrase recommendation:
- `IMPLEMENTATION_PLAN_APPROVED`
