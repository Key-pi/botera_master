# Open Questions

Status: consistency pass on 2026-10-02 before implementation planning; reconciled with the
implemented MVP on 2026-11-14 and 2026-12-10.

This file contains questions that remain open after discovery approval and technical-spec interviews. They are separated by whether they block implementation planning, are design details that can be resolved during implementation, or are explicitly post-MVP/future topics.

## Blocks Implementation Planning

No blocking open questions remain. All approved MVP milestones are implemented.

## Decisions Needed After Pilot Acceptance

Raised by the documentation/code audit on 2026-11-14. Details are in
`docs/spec/IMPLEMENTATION_PLAN.md` > Known Gaps After Pilot Acceptance.

- Should owners be able to edit or delete a concrete availability window, and if so, how should
  the change surface conflicts with confirmed appointments?
- Is manual client to Telegram profile linking (phone-match suggestion plus master confirmation)
  needed for the first pilot, or can it move after the pilot?
- Is the date/time quick-create form an acceptable MVP replacement for mouse/touch range selection
  in the calendar?
- Which platform diagnostic emitters are required first? The bot runner (startup failure, skipped
  config, token decrypt) and Telegram delivery failures are the obvious candidates.
- A token revoked while polling already runs is not detected (aiogram keeps retrying). Should the
  runner check bot tokens periodically, or is a connection check after a partner report enough?
- Should the next slice implement client-visible appointment change proposals (services, price,
  duration, comment) in admin, in the master Telegram workspace, or in both?
- For clients without Telegram, should the master edit time/services/price directly in admin with
  an audit record, as `PRODUCT_REQUIREMENTS.md` describes, and is a reason required?
- Which business facts should the integration outbox record first, given that no Partnership or
  Discovery consumer exists yet?
- Should failed proposal and other non-reminder service notifications get a manual resend action?
- Should the `common.*` / `error.*` registry keys from the 2026-10-02 decisions be created, or should
  the decision be updated to accept code-owned system-only labels in the bot adapters?

## Implementation Design Details

Resolved by the implementation:
- Calendar treatment: week view by default with day/month views, quick-create form, copy
  day/week, appointment detail panel, conflict list with bulk actions, and a 390 px mobile smoke
  check. Mouse/touch range selection is still open above.
- Localized wording: seeded for `uk`, `ru`, and `en` in `apps/bot/content.py`.
- Pagination controls and appointment history labels: implemented as localized system-only text.
- Broadcast backoff: up to 3 attempts per recipient in total, waiting 1 minute and then 5 minutes,
  or Telegram's `retry_after` when present. Worker health thresholds are in the runbook.
- Broadcast pacing: Beat dispatches one recipient per second for the whole platform. This is
  stricter than the approved minimum of 0.5 s per bot, but several simultaneous campaigns share
  the same budget. `MIN_BROADCAST_SEND_INTERVAL_SECONDS` is declared but unused.
- Minimum pilot path: `IMPLEMENTATION_PLAN.md` > First Pilot Cut; the full MVP was implemented.

Still open:
- Global broadcast safety limits and alerting thresholds beyond the worker health dashboard.

## Resolved During Later Consistency Passes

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
- How should future studio/multi-master support extend the current partner model without breaking MVP assumptions?
- Which future external integrations, if any, should be prioritized after MVP: Google Calendar, online payments, Instagram, WhatsApp, SMS, email, or something else?
- What moderation/abuse/reporting controls should be added later if bot-mediated client-master messages create support or misuse cases?
