# BoteraMaster Specification Docs

Status: specification layer for the implemented MVP. Discovery was approved with
`DISCOVERY_APPROVED`, the implementation plan with `IMPLEMENTATION_PLAN_APPROVED` on
2026-10-08, and the Pilot Acceptance milestone was completed on 2026-11-11. The documents were
reconciled with the code on 2026-11-14, 2026-12-10, and 2026-12-11.

This folder describes product behavior, architecture, data, and operations. Application code,
migrations, and project rules live outside it (`apps/`, `core/`, `AGENTS.md`). When a document
and the code disagree, record the difference in `IMPLEMENTATION_PLAN.md` > Known Gaps After
Pilot Acceptance or fix the document; do not silently follow either side.

## Current References

Use these for day-to-day work. `AGENTS.md` lists the same set as canonical.

- `PRODUCT_REQUIREMENTS.md` - product requirements and MVP behavior.
- `DOMAIN_MODEL.md` - MVP domain concepts, lifecycles, states, and invariants.
- `ARCHITECTURE_DECISIONS.md` - approved architecture decisions and the status of deferred ones.
- `SCHEMA_DRAFT.md` - data map reconciled with the implemented models; the models and migrations
  are authoritative for exact names.
- `IMPLEMENTATION_PLAN.md` - milestone history, First Pilot Cut, and Known Gaps After Pilot
  Acceptance.
- `PILOT_ACCEPTANCE.md` - release-candidate evidence for the first pilot (2026-11-11).
- `RUNBOOK_DRAFT.md` - operational runbook for the Docker Compose pilot and production stack,
  including the command reference, scheduled jobs, and partner web surfaces.
- `DIAGNOSTICS_TAXONOMY.md` - platform-diagnostic taxonomy and its implementation status.
- `ECOSYSTEM_GUARDRAILS_DRAFT.md` - draft cross-product guardrails; not a final
  TableOS/Partnership/Discovery architecture.

## Plans

Approved direction, with a record of what is already built. Current behavior is in
`PRODUCT_REQUIREMENTS.md` and the code.

- `MINI_APP_PLAN.md` - Telegram Mini App for clients and masters (2026-12-10): scope, API,
  authentication, frontend stack and design, bot entry points, partner configuration, and the
  later App Store / Google Play path. Phases 2-5 are built (see its Built So Far section); the
  pilot and the store apps are not.
- `SALONS_PLAN.md` - salons: several masters under one partner (2026-12-11): decisions, proposed
  data model, channels, and phases. Not built yet.

## Historical Documents

Kept for traceability. Do not use them as current references.

- `MVP_SPEC_OVERVIEW.md` - MVP overview from 2026-08-20 that started the specification work.
- `TECHNICAL_SPEC_DRAFT.md` - technical draft from 2026-09-09; never approved on its own and
  superseded by `IMPLEMENTATION_PLAN.md`.

File names ending in `_DRAFT` are historical names. `SCHEMA_DRAFT.md` and `RUNBOOK_DRAFT.md` are
current references despite the suffix.

## Discovery Records

- `docs/discovery/DECISION_LOG.md` - approval record and confirmed decisions.
- `docs/discovery/OPEN_QUESTIONS.md` - open questions, including decisions needed after pilot
  acceptance.
- `docs/discovery/PROJECT_BRIEF_DRAFT.md`, `docs/discovery/ASSUMPTIONS.md` - discovery
  checkpoint from 2026-08-07 (historical).
