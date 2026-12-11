# BoteraMaster repository instructions

Status: approved project rules after `PROJECT_RULES_APPROVED` on 2026-10-11.
All approved MVP milestones, through Pilot Acceptance And Release Hardening on
2026-11-11, are implemented; the per-milestone approval history is in
`docs/discovery/DECISION_LOG.md`. On 2026-11-14, with explicit user approval,
the area-specific sections moved to `.claude/rules/` (see **Area rules**) and
the Claude Code project configuration in `CLAUDE.md` and `.claude/` was added.
Application code is allowed only within the currently approved milestone scope.

## System summary

BoteraMaster is a Django modular monolith for Telegram-first scheduling, CRM,
reminders, messaging, broadcasts, and lightweight finance for solo masters and
service professionals.

The MVP is a standalone product/project. TableOS/BoteraMarket is a reference
project, not a codebase to copy wholesale. Partnership and Discovery are future
separate products/projects. BoteraMaster may publish integration events for
them, but it must not own their business logic.

This repository contains the specification documents and the implemented MVP.
Do not create application code, Django apps, models, migrations, dependencies,
project skills, or deployment files outside the currently approved milestone
scope.

## Canonical documents

Read these before implementation work:

- product behavior: `docs/spec/PRODUCT_REQUIREMENTS.md`
- domain model: `docs/spec/DOMAIN_MODEL.md`
- architecture decisions: `docs/spec/ARCHITECTURE_DECISIONS.md`
- data map: `docs/spec/SCHEMA_DRAFT.md`
- implementation sequence: `docs/spec/IMPLEMENTATION_PLAN.md`
- pilot acceptance: `docs/spec/PILOT_ACCEPTANCE.md`
- operational direction: `docs/spec/RUNBOOK_DRAFT.md`
- diagnostics direction: `docs/spec/DIAGNOSTICS_TAXONOMY.md`
- ecosystem guardrails: `docs/spec/ECOSYSTEM_GUARDRAILS_DRAFT.md`
- approval and open questions: `docs/discovery/DECISION_LOG.md`,
  `docs/discovery/OPEN_QUESTIONS.md`

`docs/spec/IMPLEMENTATION_PLAN.md` is approved as an implementation plan, but
future milestone implementation remains gated by explicit approval. Do not
treat draft or advisory text as stronger than approved decisions.

## Mandatory workflow

1. Identify the owning module and adapter boundary before editing.
2. Check relevant docs and existing decisions before making product or
   architecture assumptions.
3. Keep changes scoped to the requested milestone or bug.
4. Put business mutations in owner services and non-trivial reads in selectors.
5. Keep handlers, admin actions, Celery tasks, management commands, and bot
   routers thin. They call services/selectors; they do not reimplement
   invariants.
6. Review tenant scope, transaction boundaries, idempotency, and background
   delivery behavior before changing a workflow.
7. Update canonical docs when a rule, boundary, or approved product behavior
   changes.

## Project layout direction

The approved top-level Django app direction is:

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
- `app_api` (JSON API for the Telegram Mini App and later the store apps; an adapter over the
  owner services with no models of its own; approved 2026-12-11)

Per-app conventions:

- `models.py` owns local persistent data.
- `selectors.py` is read-only query logic.
- `services.py` owns use cases, writes, transactions, locks, and invariants.
- `admin.py`, bot handlers, API views, tasks, and commands are adapters.
- `interfaces.py` is only for stable cross-app contracts that would otherwise
  become messy.
- Extra layers such as repositories, policies, engines, or event buses require a
  concrete consumer and a clear reason.

## Tenant and access rules

- `partner` is the MVP tenant boundary.
- Client-facing text may say "master"; internal code and docs use `partner`.
- All partner-owned records must be explicitly partner-scoped.
- Derive partner scope from trusted actor/runtime context, not from callback
  payloads, hidden form fields, visible UI, or submitted foreign keys.
- Before a mutation, owner services must verify that actor, target, and related
  objects belong to the same partner unless the actor is superuser.
- Superuser may operate across partners, but sensitive data still requires
  masking/log hygiene.
- MVP has one owner/master role per partner. Future studios and employee roles
  must remain possible but are not MVP.

## Integrations and ecosystem rules

- BoteraMaster, BoteraMarket/TableOS, Partnership, and Discovery remain separate
  products/projects.
- Do not import models across products or read another product's tables.
- Cross-product communication goes through explicit APIs/events/projections.
- If Partnership or Discovery is unavailable, core BoteraMaster booking,
  reminder, messaging, and admin workflows must keep working.
- Outbox details for the `integrations` app are in
  `.claude/rules/integrations.md`.

## Security and sensitive data rules

- Bot tokens are encrypted at rest and never shown raw after save.
- Duplicate active token detection uses a keyed non-reversible fingerprint, not
  raw token comparison or deterministic ciphertext.
- Client phone, client-master messages, and private master notes are
  partner-scoped business data. They are not app-field-encrypted in MVP, but
  require strict access control and log masking.
- Technical logs, diagnostics, exceptions, audit payloads, and raw external
  payload persistence must redact or mask bot tokens, phones, message text,
  private notes, and other sensitive values.
- Shared masking/redaction helpers belong in `core`.
- Raw Telegram payloads must not be persisted without filtering/masking.

## TableOS reuse policy

Use TableOS only as a conceptual reference. Before porting any TableOS pattern,
read `docs/spec/IMPLEMENTATION_PLAN.md` > TableOS Reuse Policy, which lists what
to reuse and what must not be copied (hospitality logic, the `apps/users`
role model, the thick `PartnerBotSettings` content model, global Telegram
blocked flags, and cafe/shop shortcuts that break appointment time safety).

## Area rules

These sections were part of this file until 2026-11-14 and keep the same
authority. Claude Code loads each file automatically when it works on matching
paths. Other agents must read the matching file before editing that area.

| Area | Rule file | Applies to |
| --- | --- | --- |
| Bot runtime | `.claude/rules/bot-runtime.md` | `apps/bot/**` |
| Docker workflow | `.claude/rules/ops-and-docker.md` | Compose files, `infrastructure/`, `scripts/`, `core/settings/`, env examples, `pyproject.toml` |
| Scheduling and appointments | `.claude/rules/scheduling-and-appointments.md` | `apps/schedule/**`, `apps/appointments/**`, bot booking/profile/master adapters |
| Background jobs and delivery | `.claude/rules/services-and-tasks.md` | `apps/*/services.py`, `selectors.py`, `tasks.py`, `core/` |
| Integrations outbox | `.claude/rules/integrations.md` | `apps/integrations/**` |

Additional Claude Code guidance, not part of the approved rules, lives in
`.claude/rules/models-and-migrations.md`, `admin-and-views.md`, `tests.md`, `docs.md`,
and `app-api.md` (`apps/app_api/**`, `frontend/**`).

## Tests and definition of done

Test coverage should focus on behavior that can hurt the product:

- tenant isolation and partner-scoped access.
- token encryption/fingerprint/masking.
- advisory lock and confirmed-overlap safety.
- appointment status transitions and snapshots.
- reminder/notification idempotency.
- integration outbox idempotency and retry behavior.
- sensitive-data redaction.
- bot pagination/message-limit safety.

A change is done only when the relevant owner/adapters, tenant checks,
transactions/locks, background jobs, tests, and docs have been reviewed.

## Prohibited without explicit approval

- Creating application code before implementation approval.
- Adding dependencies or pinning versions before dependency approval.
- Creating migrations/models outside the approved milestone.
- Broad rewrites, module moves, formatting sweeps, or dependency upgrades
  bundled into unrelated work.
- Direct cross-product imports or shared-table coupling.
- Partnership rule engine inside BoteraMaster.
- Discovery catalog/bot implementation inside BoteraMaster.
- Kafka, RabbitMQ, Kubernetes, service mesh, or distributed auth for MVP unless
  explicitly approved.
- Destructive data repair, cross-tenant cleanup, or history deletion without an
  approved audit/migration plan.
