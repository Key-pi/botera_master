# BoteraMaster

BoteraMaster is a Django modular monolith for Telegram-first scheduling, CRM,
reminders, messaging, broadcasts, and lightweight finance for solo masters.

All approved MVP milestones are implemented, including Pilot Wiring, the Docker
production ingress baseline, and Pilot Acceptance And Release Hardening
(2026-11-11). Read `AGENTS.md` and `docs/spec/README.md` before changing code.
Requirements that are not met yet are listed in
`docs/spec/IMPLEMENTATION_PLAN.md` > Known Gaps After Pilot Acceptance.

Runtime: Python 3.12 in Docker (`pyproject.toml` allows 3.10+), Django 5,
aiogram 3, Celery + Redis, PostgreSQL 16, and Django Ninja for the Mini App API
(`apps/app_api`, `docs/spec/MINI_APP_PLAN.md`). The interface languages are Ukrainian
(default), Russian, and English.

## Local checks

Create the ignored virtualenv once (on Windows use `.venv/Scripts/python`):

```bash
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

```bash
DJANGO_SETTINGS_MODULE=core.settings.test .venv/bin/python manage.py check
DJANGO_SETTINGS_MODULE=core.settings.test .venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check .
```

The host suite uses in-memory SQLite (`core.settings.test`). On a Windows host,
the tests that execute the shell scripts in `scripts/` cannot run and fail with
`WinError 193`; run them in Docker or on Linux/macOS.

Compiled `.mo` translation files are not committed. The image build and the
Compose `init` service compile them with GNU gettext; the test session compiles
any missing or outdated catalog itself (`tests/conftest.py` with
`tests/po_compile.py`), so a bare checkout without gettext passes the admin
translation tests.

Before a pilot/release candidate, also run the suite against the Compose
PostgreSQL backend. The default fast suite uses SQLite and cannot exercise
PostgreSQL advisory locks or every `SELECT ... FOR UPDATE` rule:

```bash
./scripts/compose.sh dev exec web env \
  DJANGO_SETTINGS_MODULE=core.settings.postgres_test pytest -q
```

Always pass the settings module inside the container: the container exports
`DJANGO_SETTINGS_MODULE=core.settings.local`, and pytest-django gives that
variable priority over `pyproject.toml`, so a bare `pytest` would run with the
interactive local settings.

## Bot runtime smoke check

```bash
python manage.py run_partner_bots --dry-run
python manage.py check_bot_connection --partner-id <partner-uuid>
python manage.py check_pilot_readiness --partner-id <partner-uuid>
python manage.py check_pilot_readiness --partner-id <partner-uuid> --check-telegram
```

The commands read the encrypted token already stored for the partner. Never put
a raw bot token in a command argument, committed file, issue, or log.

## Docker Compose pilot stack

Docker is the default local workflow. Copy the example once and generate the
Fernet/fingerprint secrets using the commands beside those variables:

```bash
cp .env.example .env
./scripts/compose.sh dev up --build -d
./scripts/compose.sh dev ps
./scripts/compose.sh dev logs init
```

PostgreSQL and Redis become healthy first. The one-shot `init` service validates
token-security settings, applies migrations, synchronizes system templates and
owner permissions, compiles admin translations, and ensures an idempotent local
`Preview Studio` demo. Only then do `web`,
`bot-runner`, `celery-beat`, isolated notification/broadcast workers, and the
default/maintenance worker start.

Admin is at `http://127.0.0.1:8001/admin/`. Demo usernames and passwords are in
the ignored `.env`; `init` logs the usernames without printing passwords.
PostgreSQL and Redis are internal by default. Use
`infrastructure/docker/compose.ports.yml` only when a host-side database or
Redis client needs loopback access.

## Production Compose ingress

Public production deploys use the reviewed overlay with Gunicorn and Caddy:

```bash
cp .env.production.example .env.production
./scripts/compose.sh prod config --quiet
./scripts/compose.sh prod up --build -d
```

Set every production-only value documented in `.env.production.example`. DNS must
point `BOTERA_DOMAIN` to the server and public TCP ports `80/443` must reach
Caddy. Django, PostgreSQL, and Redis are not published by the production
overlay. See `docs/spec/RUNBOOK_DRAFT.md` for the complete deploy and recovery
procedure.

The mode launcher is intentionally strict: `dev` always uses `.env` and local
settings, while `prod` always uses `.env.production`, the production settings,
and a separate `botera-master-production` Compose project.
