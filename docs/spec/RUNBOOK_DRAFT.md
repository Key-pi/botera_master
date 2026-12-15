# BoteraMaster MVP Runbook

Status: implemented operational baseline after the Pilot Acceptance And Release Hardening
milestone. The file keeps its historical `_DRAFT` name.
Last updated: 2026-12-15.

This runbook covers the implemented single-host Docker Compose pilot. Durable
business state remains in PostgreSQL; Redis and Celery transport work but do not
replace database delivery records.
Redis is also Django's shared cache (`CACHES`, `CACHE_URL`, by default database 2 of the
`REDIS_URL` server, apart from the Celery broker): Mini App idempotency keys (24 hours) and the
login rate limit live there, so losing it only means a retried booking may need a new key.

## Deployment Shape

MVP may run on a single VPS/server with Docker Compose.

Required production MVP services:
- `init` (one-shot startup gate)
- `web`
- `bot-runner`
- `celery-beat`
- `notifications-worker`
- `broadcast-worker`
- `default-worker`
- `postgres`
- `redis`
- `caddy`

Recommended worker roles:
- `notifications-worker`: urgent reminders/service notifications, initial concurrency around 4.
- `broadcast-worker`: broadcasts only, initial concurrency 1.
- `default-worker`: `default` and `maintenance` queues, initial concurrency 1.

Rules:
- `broadcasts` must not share the urgent notification worker in production MVP.
- `celery-beat` / scheduler must run explicitly; scheduled features are not supported if beat is down.
- Docker Compose restart policies and healthchecks are enough for MVP process supervision.
- Base Compose publishes only the local/pilot web port on `127.0.0.1`.
  PostgreSQL and Redis stay on the internal network unless the explicit
  `infrastructure/docker/compose.ports.yml` development override is used. The
  production overlay publishes only Caddy on TCP `80/443` and UDP `443`.
- Production HTTP is served by Gunicorn behind Caddy. Caddy owns automatic TLS,
  HTTPS redirect, and static-file delivery. Its persistent data/config volumes
  must survive deploys because they contain certificate state.
- Caddy and Gunicorn request access logs are disabled by default. Admin search
  query strings may contain sensitive business data and must not be copied into
  unredacted technical logs.
- Kubernetes/heavier orchestration is not required for MVP.
- Sentry or equivalent error monitoring is nice-to-have/post-MVP.

## Standard Deploy / Restart Procedure

### Local Docker pilot

Docker Compose is the default local workflow. It uses PostgreSQL rather than a
separate SQLite state, so locks, migrations, bot runtime, Celery delivery, and
the admin all exercise the same deployment shape.

1. Copy `.env.example` to ignored `.env`.
2. Generate the Fernet key and independent fingerprint secret using the
   commands in that file. Keep those values stable after storing bot tokens.
3. Run `./scripts/compose.sh dev up --build -d`.
4. Inspect `./scripts/compose.sh dev logs init`. The idempotent init service validates
   bot-token security, runs checks/migrations, synchronizes the code-owned multilingual
   system-template registry and owner permissions, compiles the uk/ru admin
   translations into the bind-mounted `locale/` folder, and ensures local demo users,
   catalog, booking settings, and seven upcoming availability windows. If the
   translations cannot be compiled (for example a read-only mount), init prints a
   warning and the admin falls back to English; the stack still starts.
5. Open `http://127.0.0.1:${WEB_PORT_ON_HOST:-8001}/admin/`. Add the real test
   token through **Bot instances**; never put it in `.env` or a CLI argument.

```bash
cp .env.example .env
./scripts/compose.sh dev up --build -d
./scripts/compose.sh dev ps
./scripts/compose.sh dev logs init
./scripts/compose.sh dev logs -f web bot-runner notifications-worker broadcast-worker
```

The web source is bind-mounted and auto-reloads. Restart workers, beat, or the
bot runner after changing their code. Bot token/status changes also require
`./scripts/compose.sh dev restart bot-runner`; `--wait` only keeps an empty runner alive
and does not implement hot reload.

Before treating a pilot/release candidate as ready, run the complete suite in
the web container as well as the fast host-side suite. The test session compiles stale
`locale/*/LC_MESSAGES/django.mo` catalogs itself (`tests/po_compile.py`), so the host run needs
no GNU gettext. The container run uses
an isolated PostgreSQL test database and covers backend-specific advisory-lock
and row-lock behavior that SQLite cannot validate:

```bash
./scripts/compose.sh dev exec web env \
  DJANGO_SETTINGS_MODULE=core.settings.postgres_test pytest -q
```

Do not omit the settings override: the running `web` service normally uses
`core.settings.local`, including Ukrainian as the interface default. The dedicated
container test settings keep the Compose PostgreSQL connection while making test
language, password hashing, and eager Celery behavior deterministic.

Rehearse a completely fresh local installation in an isolated Compose project
and isolated volumes without touching the active pilot stack:

```bash
./scripts/check_clean_bootstrap.sh .env
```

The script accepts only project names beginning with
`botera-master-acceptance`, uses host port `18081` by default, reruns the
idempotent startup synchronizers, checks migrations/health, and removes its
containers and volumes on exit. Set `KEEP_ACCEPTANCE_STACK=true` only when a
failed rehearsal must remain available for debugging.

PostgreSQL and Redis intentionally have no host ports. For temporary host-side
CLI access, use:

```bash
./scripts/compose.sh dev \
  -f infrastructure/docker/compose.ports.yml up -d postgres redis
```

### Public production

The base `docker-compose.yml` remains the local/pilot stack. Public production
deploys explicitly add `docker-compose.production.yml`. The overlay requires
Docker Compose 2.24.4 or newer for `!reset` / `!override` merge tags.

Before the first public deploy:
1. Point the public DNS A/AAAA records for `BOTERA_DOMAIN` to the VPS. Remove a
   broken AAAA record when the host has no working public IPv6.
2. Allow inbound TCP `80/443`; allow UDP `443` when HTTP/3 is desired. Do not
   expose the Django, PostgreSQL, or Redis container ports.
3. Prepare `.env.production` from `.env.production.example`. Set a random
   `DJANGO_SECRET_KEY` of at least 50 characters, strong PostgreSQL and Redis
   passwords, the real `BOTERA_DOMAIN`, and all three bot-token
   encryption/fingerprint settings.
   Generate the Fernet and fingerprint secrets independently using the commands
   documented in `.env.production.example`; do not reuse one secret for both
   purposes.
   Production settings reject development/default secrets, wildcard hosts,
   invalid Fernet key rings, unknown current key ids, and weak/reused
   fingerprint secrets before any production process starts.
4. Keep `.env.production` readable only by the deployment account and never
   commit it.

Recommended production flow:
1. Pull the reviewed revision.
2. Validate the merged Compose configuration.
3. Build/start the stack. The image build compiles the uk/ru admin translations.
   The one-shot production `init` service runs deployment checks, migrations,
   system-template synchronization, and owner permission synchronization before
   long-running application processes are allowed to start.
4. Inspect service/init health, run the bot runtime dry-run, and run one
   configured partner readiness check.
5. Inspect health records and recent masked platform diagnostics.

```bash
./scripts/compose.sh prod config --quiet
./scripts/compose.sh prod up --build -d
./scripts/compose.sh prod ps
./scripts/compose.sh prod logs init
./scripts/compose.sh prod exec web python manage.py run_partner_bots --dry-run
./scripts/compose.sh prod exec web python manage.py check_pilot_readiness \
  --partner-id <partner-uuid>
./scripts/compose.sh prod logs --tail=200 caddy web bot-runner celery-beat \
  notifications-worker broadcast-worker default-worker
```

Verify `https://<BOTERA_DOMAIN>/admin/login/` and one static admin asset after
startup. The Caddy image (`infrastructure/caddy/Dockerfile`) also builds the Telegram Mini App
from `frontend/` with Node and serves it at `https://<BOTERA_DOMAIN>/app/`; the production overlay
sets `MINI_APP_URL` to that address for every application process. Check that
`https://<BOTERA_DOMAIN>/app/<bot telegram id>/` returns the app page (outside Telegram it asks
to be opened from the bot). Partners still see no Mini App buttons until an owner switches the
app on in the Bot workspace. Caddy obtains and renews certificates automatically once DNS and public
ports are correct. `static_data` is populated by `collectstatic` before Gunicorn
starts; application source comes from the built image, not a host bind mount.

Use `./scripts/compose.sh prod restart bot-runner` after bot token/status/setup
changes.
The runner intentionally does not hot-reload configs. A fresh installation with
no eligible bot stays idle without polling; restart it after the first partner
becomes eligible.

## Command Reference

All commands run inside a container, for example
`./scripts/compose.sh dev exec web python manage.py <command>`.

| Command | Purpose |
| --- | --- |
| `run_partner_bots [--dry-run] [--wait]` | Polling runner. `--dry-run` prints loaded and skipped bots; `--wait` keeps an empty runner alive |
| `check_bot_connection --partner-id <uuid>` | Telegram `getMe` check using the stored encrypted token |
| `check_pilot_readiness --partner-id <uuid> [--check-telegram]` | Aggregate setup/readiness check from the shared setup selector |
| `sync_system_templates` | Copy the code registry `apps/bot/content.py` into `SystemTemplate`; run by `init` |
| `sync_partner_owner_access [--dry-run]` | Rebuild the partner-owner permission group; run by `init` |
| `sync_bot_menu_buttons [--budget-seconds N]` | Bring every bot's chat menu button in line with its Mini App settings, `MINI_APP_URL`, and label; calls Telegram (10-second timeout) only for buttons that changed or failed last time; one partner's failure does not stop the rest; stops after `N` seconds (default 60) and reports how many are left; run by `init` (a failure only warns) |
| `seed_pilot_demo` | Idempotent local demo partner and users; run by `init` only outside production when `DEMO_SEED` is not `false` |
| `cleanup_retained_records` | Delete expired rows from the cleanup allowlist |
| `record_worker_heartbeat <component> [--queue <q>] [--worker <w>]` | Write one heartbeat by hand |
| `export_app_api_schema` | Print the Mini App API OpenAPI schema as JSON, for generating the frontend client (`frontend/README.md`) |
| `compilemessages` | Compile `locale/*/LC_MESSAGES/django.po` into `.mo`; needs GNU gettext. Run by the image build and by local `init`. The test session compiles stale catalogs itself (`tests/po_compile.py`) |

Dry-run skip reasons: `partner_not_runtime_eligible` (setup incomplete or partner not active),
`bot_token_missing`, `duplicate_token`, and `token_decrypt_failed`.

## Scheduled Jobs

Celery Beat schedule from `core/settings/base.py`:

| Task | Interval | Queue / worker |
| --- | --- | --- |
| `notifications.dispatch_due_notifications` | 15 s | `notifications` / notifications-worker |
| `messaging.dispatch_queued_conversation_messages` | 15 s | `notifications` / notifications-worker |
| `notifications.schedule_morning_digests` | 1 min | `notifications` / notifications-worker |
| `broadcasts.dispatch_due_recipients` | 1 s; up to 20 partner bots per tick, one recipient each, never faster than 0.5 s per bot | `broadcasts` / broadcast-worker |
| `broadcasts.queue_due_campaigns` | 1 min | `broadcasts` / broadcast-worker |
| `integrations.deliver_pending_events` | 1 min | `default` / default-worker (no-op while `INTEGRATION_EVENT_DELIVERY_ENABLED=false`) |
| `audit.refresh_worker_health` | 1 min; also records `health.*` and `scheduler.stranded_*` platform diagnostics for current problems | `maintenance` / default-worker |
| `appointments.expire_pending_proposals` | 1 min | `maintenance` / default-worker |
| `audit.cleanup_expired_retained_records` | daily 03:30 UTC | `maintenance` / default-worker |
| `audit.heartbeat` | 1 min per beat/default/notifications; 5 min for broadcasts | the queue of the component being checked |

## Partner Web Surfaces

Besides Django admin changelists, the partner area has these tenant-scoped views. Superusers
choose a partner with `?partner=<uuid>`; owners see only their own membership scope.

| URL | Purpose |
| --- | --- |
| `/partner/dashboard/` | Operational dashboard and main navigation (default landing page `/`); the failed-notification list has a **Resend** button per row |
| `/partner/setup/` | Setup guide shared with readiness checks |
| `/partner/calendar/` | Day/week/month calendar, range selection on the day/week time strip (prefills quick create through `?create=1&date=&start=&end=&type=`), quick create, copy day/week, appointment panel (including **Edit private note**) |
| `/partner/calendar/day/` | Salon day: one day with a column per active master (working hours, blocked time, bookings) on one time grid; `?date=` picks the day, a booking opens its card in the calendar. The calendar shows a Salon day tab when there are several masters |
| `/partner/calendar/conflicts/` | Active and kept schedule conflicts with bulk keep/reopen/reschedule-request actions |
| `/partner/team/` | Salon team: people with their role, own calendar and Telegram status; add a person; the roles list. `/partner/team/members/<id>/` edits a person (role, calendar, switch off), creates the invitation link (`t.me/<bot>?start=team_…`, single use, 7 days) and disconnects Telegram; `/partner/team/roles/<id>/` and `/partner/team/roles/new/` edit a role's rights (own calendar or every master). Owner only |
| `/partner/calendar/masters/` | Salon masters: list, add (name, description for clients, order); each master's page edits these, switches the master off, and sets the services they perform with an own price or duration. The calendar's Master selector shows one master's hours and bookings |
| `/partner/finance/` | Day/week/month revenue, expected revenue, expenses; paid penalties count on the date they were marked paid. In a salon, a By master table: completed visits and services, no-shows, upcoming confirmed bookings and expected services |
| `/partner/bot/` | Bot workspace: Instance, Settings, Menus, Mini App, Content, Notifications, Booking, Penalties tabs; each tab lists its recent changes, and a "Settings need attention" block appears when stored values fail current validation |
| `/admin/notifications/schedulednotification/<id>/resend/` | POST only: queue one partner-visible failed notification again (used by the dashboard button; the changelist also has a bulk **Resend selected failed notifications** action) |
| `/admin/schedule/availabilitywindow/<id>/change/` and `.../delete/` | Owners edit or delete a future availability window; appointments left outside availability are listed and need confirmation |
| `/admin/clients/clientprofile/add/` | Create a client without Telegram (name or phone required); a later Telegram client with the same phone gets a merge suggestion |
| `/admin/appointments/appointment/<id>/status/` | Change the status, or correct a final status with the required reason and an optional message to the client |
| `/admin/appointments/appointment/<id>/propose-time/` | Propose new times to a reachable client (any future time without a confirmed overlap) |
| `/admin/appointments/appointment/<id>/penalties/` | Apply the client's unpaid debts to the appointment |
| `/admin/appointments/appointment/<id>/penalties/no-show/` and `.../late-arrival/` | Create the no-show or late-arrival penalty for the appointment |
| `/admin/appointments/appointment/<id>/move-master/` | Move a future requested or confirmed booking to another master of the salon (time, services and price stay; only masters who do every service, work then and are free) |
| `/admin/appointments/appointment/<id>/private-note/` | Edit the master's private note (never shown to the client) |
| `/admin/appointments/appointment/<id>/penalties/<penalty_id>/waive-outdated/` | POST only: waive a penalty the corrected status no longer supports (offered on the card) |
| `/admin/appointments/appointment/<id>/cancel-proposal/` | POST only: withdraw the master's pending proposal |
| `/admin/appointments/appointment/<id>/penalties/settle/` | POST only: mark every penalty applied to the appointment as paid |
| `/admin/appointments/appointment/<id>/penalties/late-cancel/` | Optional late-cancellation penalty for an appointment cancelled after the deadline |
| `/admin/appointments/appointment/<id>/propose-change/` | Send a reachable client a proposal to change time, services, price, duration, or comment |
| `/admin/appointments/appointment/<id>/change-directly/` | Direct time/service/price/comment change for a client the bot cannot reach (audited, optional reason) |
| `/admin/clients/clientprofile/<id>/merge/<other_id>/` | Confirm and merge a phone-matched manual client into the Telegram client |
| `/admin/clients/clientprofile/<id>/penalties/<penalty_id>/action/` | Mark one client penalty paid or waive it |
| `/admin/messaging/conversationmessage/client/<client_id>/reply/` | Reply to a client from admin |
| `/i18n/` | Django's language switch for the admin interface |
| `/api/app/v1/auth/telegram` | Mini App login: POST `{bot_id, init_data}`, returns a 12-hour bearer token (`MINI_APP_PLAN.md`) |
| `/api/app/v1/me` | Mini App: who is signed in (roles, partner, client profile) |
| `/api/app/v1/client/...` | Mini App client endpoints: catalog, booking, my appointments, cancel, reschedule, proposals, profile and broadcasts switch, debts, messages to the salon (list in `MINI_APP_PLAN.md`) |
| `/app/<bot telegram id>/` | Telegram Mini App (static, served by Caddy in production; `?start=` is only a routing hint) |
| `/api/app/v1/master/...` | Mini App master endpoints: summary, calendar, working lists (`?master=` narrows a salon's list to one master), appointment card actions (including moving a booking to another master), proposals, penalties and debts, staff booking, conversations, failed messages and their resend; `/api/app/v1/master/schedule/...` for windows, blocked time, templates, copying, and conflicts (list in `MINI_APP_PLAN.md`) |
| `/api/app/v1/salon/...` | Mini App Salon tab (owner side): masters, their services, the catalog, a master's team invitation, clients and their penalties, finance and expenses, booking/notification/reminder/penalty settings; each section needs its team right (`salon.masters`, `salon.services`, `clients.view`, `finance.penalties`, `finance.reports`, `salon.settings`), invitations the owner |
| `/api/app/v1/docs`, `/api/app/v1/openapi.json` | Interactive API docs and schema; only with `DEBUG` |
| `/health/` | Process liveness probe used by Compose; not a business health check |

## Telegram Mini App

- Production: built into the Caddy image and served at `/app/`; the API runs in `web` under
  `/api/app/v1/`. `MINI_APP_URL` (an `https://` address ending in `/`) tells the bot where the
  app is; an empty value means no Mini App buttons anywhere. Settings refuse an `http://`
  address, because Telegram rejects such `web_app` buttons and the whole message would fail.
- Per partner: Bot workspace > Mini App, one switch for clients and one for the master. A
  switched-off audience gets no buttons, and the App API refuses it with
  `403 mini_app_disabled` (login creates no client profile then). The chat menu button is the
  bot's default for every chat, so it opens the app only while the client switch is on.
- The chat menu button is set through Telegram after the settings are saved (after the
  transaction commits), after a label change of `profile.menu_button` or a partner language
  change in the Settings tab, after a successful connection check, and by `init`
  (`sync_bot_menu_buttons`), which catches a changed `MINI_APP_URL`. The Mini App tab shows
  when it was set or the last error: an error class name or `no_bot_token`.
- Local development: `npm --prefix frontend run dev` serves the app at
  `http://127.0.0.1:5173/app/<bot id>/` with `/api` proxied to Django; open it in a browser with
  `?initData=` signed for a test bot (`frontend/README.md`). Telegram on a phone needs HTTPS:
  put the dev server behind an HTTPS tunnel and set `MINI_APP_URL` to the tunnel address plus
  `/app/` for the local stack, or use Telegram's test environment, which allows plain HTTP.
- Caches: hashed files under `/app/assets/` are cached for a year, the page itself is always
  revalidated, so a deploy reaches open apps on their next start. A missing asset (an old chunk
  after a deploy) is a plain 404, never the app page.

## PostgreSQL Backup And Restore Safety

Create a custom-format PostgreSQL backup from the running Compose database. The
script writes to the ignored `backups/` directory by default and immediately
checks that `pg_restore` can read the archive catalog.

```bash
./scripts/backup_postgres.sh dev
BACKUP_DIR=/secure/off-host/path ./scripts/backup_postgres.sh prod
./scripts/verify_postgres_backup.sh prod backups/botera_master_<timestamp>.dump
./scripts/rehearse_postgres_restore.sh prod backups/botera_master_<timestamp>.dump
```

The mode argument is mandatory. It routes every database command through the
same mode-safe Compose launcher as deploy/restart operations, preventing a
production backup from silently targeting the local `botera-master` project.
Backups are written to a private partial file, verified, and only then renamed
to the final `0600` archive.

Rules:
- Copy successful backups off the VPS and protect them like production data;
  they contain client and partner business records.
- A zero-byte file or successful `pg_dump` process alone is not enough. Keep the
  archive only after the catalog verification succeeds.
- Rehearse restores into a separate temporary database first. Do not overwrite
  the active database merely to test a backup.
- An actual production restore is an incident operation: stop web, bot runner,
  beat, and workers; create one fresh pre-restore backup; record the selected
  archive and operator; then restore under an approved recovery plan.
- Never commit backup archives or place them under the repository working tree
  for long-term storage.

The rehearsal script always uses the fixed temporary database
`botera_master_restore_check`, verifies that the restored Django migration
history is readable, and drops the database on success or failure. Its
equivalent low-level flow is:

```bash
./scripts/compose.sh prod exec -T postgres sh -c \
  'dropdb --if-exists --username="$POSTGRES_USER" botera_master_restore_check'
./scripts/compose.sh prod exec -T postgres sh -c \
  'createdb --username="$POSTGRES_USER" botera_master_restore_check'
./scripts/compose.sh prod exec -T postgres sh -c \
  'pg_restore --exit-on-error --no-owner --no-privileges \
  --username="$POSTGRES_USER" --dbname=botera_master_restore_check' \
  < backups/botera_master_<timestamp>.dump
./scripts/compose.sh prod exec -T postgres sh -c \
  'dropdb --username="$POSTGRES_USER" botera_master_restore_check'
```

The rehearsal commands intentionally target only
`botera_master_restore_check`. Do not substitute the active database name while
testing. Final production restore commands depend on the selected VPS backup
storage and incident procedure and are not automated in the repository.

## Partner And Owner Onboarding

Partner creation is controlled by a superuser in the Django admin.

1. Open **Partners > Partners > Add partner**.
2. Enter the partner name, timezone, default language, and initial owner
   credentials.
3. Save once. The onboarding service atomically creates the setup-required
   partner, staff owner account, active owner membership, default booking
   resource, schedule settings, notification defaults, and penalty defaults.
4. Give the credentials to the intended owner through an appropriate private
   channel. Do not include credentials in logs or diagnostics.
5. The owner signs in to the same admin and opens **Setup guide** from the
   partner dashboard. Each required and operational step links directly to its
   tenant-scoped configuration surface.

The setup guide, Bot workspace, superuser Partner record, and
`check_pilot_readiness` command use the same composed setup selector, so token,
catalog, availability, booking-mode, connection, master contact, and launch
state cannot drift between the operational views. Superusers can select any
visible partner in the guide; partner owners remain restricted to their own
membership scope.

Partner-owner access is maintained by one reviewed Django permission group.
Run `python manage.py sync_partner_owner_access` after deployment when owner
permissions change, and once for installations that already contain partner
owners. The command is idempotent; `--dry-run` only reports the affected count.
Do not manually add broad model permissions to owner accounts: every permitted
admin surface must first be tenant-scoped and safe for its available writes.
Since 2026-12-10 owners also have `clients.add_clientprofile` (the **Add client
without Telegram** form), so run `init` or `sync_partner_owner_access` after
deploying that change.

Every admin write goes through the owner service that the bot and the planned
Mini App use: raw bot content overrides (`set_partner_template_override` /
`reset_partner_template_override`, with the same placeholder validation as the Bot
workspace), master Telegram contacts (`update_master_contact`, which moves the
primary flag instead of failing), clients, appointments, schedule, catalog,
finance, and broadcasts. Notification settings and reminder rules are read-only
in admin for everyone, including superusers; change them in the Bot workspace
**Notifications** tab.

## Partner Bot Setup In Admin

The primary owner surface is the Bot workspace at `/partner/bot/` (dashboard link
**Bot**). Its Instance tab offers token replacement, **Check Telegram connection**,
master-link creation, launch, and pause with a confirmation prompt; the other tabs
edit language/timezone, content overrides, notifications and reminder rules,
booking rules, and penalties through the owning services. The Mini App tab switches the
Telegram Mini App on or off separately for clients and for the master (both off by default);
the bot then adds "Open the app" buttons to the client menu and the booking confirmation, and
"Open in the app" to the master workspace and request notifications. Button labels are bot
content (`profile.open_app`, `master.open_app`). Without `MINI_APP_URL` (the local stack) no
button is sent. The same tab chooses the other places the bot offers the app (after a booking,
on client booking notifications, on request notifications) and whether the bot's chat menu
button opens the app (only while the app is on for clients); that button is set through
Telegram right after saving, and the tab shows when it was set or the error if Telegram refused
(save again or run **Check Telegram connection** to retry). The Colors part sets the partner's
main color and an optional background tint (the app reads them at its next start); the Texts
part overrides any Mini App text per language. The Menus tab sets the client and master menus (buttons,
order, rows; a menu keeps at least one button) or restores the built-in ones; their labels
are Content keys `menu.client.*` and `menu.master.*`. The same instance
actions also exist as Django admin actions, which the steps below use.

The Django admin adapter exposes token setup without rendering the stored raw
token. The token is always persisted through the bot service, so encryption,
fingerprinting, tenant access, and duplicate-token checks still apply.

1. Open **Bot > Bot instances** and add the instance for the visible partner.
2. Enter the BotFather token in **New bot token** and save. On later edits,
   leave this field empty to keep the existing token.
3. Select the bot and run **Check Telegram connection**. Confirm that bot id,
   username, and `last_checked_at` are populated and no error remains.
4. While logged in as the intended owner/master admin account, run **Create my
   master Telegram link**, open the short-lived link in that person's Telegram,
   and complete `/start`. The link binds the currently logged-in admin account.
5. Create at least one active category/service, choose booking confirmation
   mode, and add a future availability window.
6. Run **Launch selected bots after setup checks**. This atomically activates
   the setup-complete partner and bot; incomplete setup or an unchecked bot is
   rejected with a business-friendly message.
7. Restart `bot-runner`, because the MVP runner loads active bot configs only at
   process startup.

Use **Pause selected bots** for a voluntary stop. A platform-suspended bot
cannot be resumed by a partner owner.

While a bot is `paused`, `suspended`, or `error`, or its partner is suspended
or archived, the workers hold that partner's queued reminders, notifications,
broadcast recipients, and conversation messages: nothing is sent and nothing is
dropped. After partner and bot are `active` again the queue drains; reminders
for appointments that already started and morning digests more than 12 hours
late are skipped. Held work is excluded from the notification-lag and
broadcast-progress health checks. Owners of a suspended partner see a
read-only admin with a suspension banner.

## Partner Schedule Setup In Admin

The pilot admin exposes schedule writes only through schedule-domain services.
Day-to-day schedule work normally happens in the partner calendar
(`/partner/calendar/`): quick create of availability, blocked time, or a manual
appointment, and copy day/week. The admin screens below remain available.

1. Open **Schedule > Partner schedule settings** (or the Bot workspace **Booking**
   tab) and choose confirmation mode, slot step, booking horizon, near-fit
   tolerance, cancellation deadline, and the required-phone rule.
2. Use **Availability windows** for one-off concrete working intervals. Partner
   owners can create, edit (start and end), and delete windows that have not
   started yet; a window that already started is read-only. If a change leaves
   confirmed appointments outside availability, the form lists them and asks for
   confirmation, and they then appear in the conflict list. To close time inside
   an existing window, add a blocked time.
3. Use **Blocked times** for breaks, days off, vacations, or other unavailable
   intervals. Blocks can be created, edited, and deleted by the partner owner.
4. For reusable schedules, create an **Availability template**, then add its
   weekday/time rows under **Availability template windows**.
5. Select exactly one active template and run **Apply selected template to a
   date range**. Choose the booking resource and future period in the
   confirmation form.

Applying a template creates concrete availability windows; the template alone
does not expose client slots. Reapplying the same template to the same resource
and range does not duplicate identical generated windows. Deleting a template
keeps already generated concrete windows and only clears their template link.

## Manual Appointments In Admin

Use **Appointments > Appointments > Add appointment** for a partner-created
visit. Select the calendar resource and start time first, then either choose an
existing client or enter a new manual client's name and/or phone.
The start time is entered in the selected partner's timezone and stored as an
aware UTC timestamp.

Add one or more service lines. A catalog service uses its current price and
duration when the override fields are empty. Filled price or duration fields
apply only to this appointment snapshot. A line without a catalog service must
provide a custom service name, price, and duration; it is not added to the
partner catalog.

Manual appointments are created as `confirmed`. They may sit outside an
availability window, but the same resource-level advisory lock and fresh
overlap check used by normal confirmation still reject overlapping confirmed
appointments. If inline manual-client creation and appointment confirmation
fail together, both writes roll back. A Telegram-linked client receives a
durable immediate confirmation notification; a manual client without Telegram
still appears in master reminders and digests but has no client delivery target.

## End-To-End Pilot Check

Before the check, complete the admin setup flow above. The partner and bot must
be active and have an encrypted checked token, at least one active
category/service, schedule confirmation mode, a future availability window,
and a primary master Telegram contact created through the signed admin-link
flow.

1. Verify the stored token against Telegram. The raw token is read from encrypted
   storage and is never passed as a CLI argument.
2. Run the aggregate readiness command.
3. Restart the polling runner so it loads the current eligible bot set.
4. Send `/start`, then `/book`, from a client Telegram account.
5. Select a category, service, date, and time; confirm the booking.
6. For auto-confirmation, verify the master receives the durable new confirmed
   booking notice. For manual confirmation, verify the master receives the
   immediate request with **Confirm**, **Decline**, and **Propose another time**
   actions. Exercise the needed action in Telegram and verify the
   appointment/proposal state in partner admin. From a past confirmed visit,
   verify that master cancellation, **Complete**, and **No-show** each create
   the corresponding durable client notification.
   From the already linked master account, send `/start` and verify that the
   master workspace opens instead of the client menu. Check **Requests**,
   **Today**, **Tomorrow**, **Upcoming**, one appointment detail, and the
   workspace language switch. For a confirmed appointment, verify cancellation
   requires a second click and **Complete**/**No-show** appear only after its
   start. Add, replace, and explicitly clear the appointment private note; verify
   it appears only in the verified master workspace, creates no client notification,
   and its raw text is absent from audit payloads and technical logs. Verify both
   client and master appointment details show each snapshotted service price and
   duration, and mark a manually overridden catalog service as changed by the master.
   For an appointment with applied penalties, verify the combined amount
   is visible, **Complete** does not silently settle the debt, and the separate
   **Mark penalties paid** confirmation settles each active application exactly once.
   With penalties enabled, **No-show** should offer (but not silently
   create) the configured no-show penalty. A started confirmed/completed visit
   should also expose **Record late arrival**: enter minutes and an optional
   note, then verify the configured threshold is enforced and exactly one
   late-arrival penalty/client notification is created. A linked reachable client should
   expose **Message client** and queue the entered text for the notifications
   worker. A future confirmed appointment for that client should also expose
   **Propose reschedule**: select multiple options, review them, send, and verify
   that the original appointment time remains confirmed while a pending
   proposal/client notification is created. `/master`, `/requests`, `/today`,
   and `/tomorrow` are equivalent direct entry commands for the linked master.
   The operations added on 2026-12-10 work in the same workspace: answer a client's
   reschedule request from the appointment or from its notification (an older button for a
   replaced request only shows the current state), withdraw a pending proposal, add the
   client's unpaid debts (the confirmation shows the list again if it changed), change
   services/price/duration/comment directly for a client the bot cannot reach, and correct a
   final status with a reason (completed/no-show only for a started visit).
7. From the client profile, send a message to the master. Verify the linked master
   contact receives it with **Reply**, then answer in Telegram and verify the client
   receives the queued reply through the partner bot. Open **Edit profile** and update
   the client name, phone, and additional information; verify that clearing an optional
   value works and no private master note is exposed. Open **Broadcasts**, unsubscribe,
   and verify the client is excluded from a new marketing campaign while service
   appointment notifications remain enabled. Subscribe again and verify the client is
   eligible for subsequent campaigns. If the client has unpaid or applied penalties,
   open **Penalties** and verify the paginated debt list, reason, status, and total;
   paid or waived penalties must not appear there.
8. Send a test broadcast with **Book** and **My appointments** actions. Verify
   each action opens its existing partner-scoped bot flow in a new message; this
   must also work when the broadcast itself contains a photo.
9. Verify the client notification becomes `sent`, or has a durable masked
   failure/retry state. When client-reminder retries are exhausted, verify the
   linked master receives a business-friendly alert with **Retry**, **Message
   client**, and **View client** actions; raw Telegram errors must not appear in
   the message.
10. Verify the master receives partner-facing notifications, or readiness clearly
   reports the missing master contact. In a salon, also verify a team member who joined
   (Team page) gets requests and reminders for their own calendar; a member's copy has
   `team_member` set on the scheduled notification, and a failed copy does not appear in the
   owner's failed notifications.

```bash
./scripts/compose.sh dev exec web python manage.py check_bot_connection \
  --partner-id <partner-uuid>
./scripts/compose.sh dev exec web python manage.py check_pilot_readiness \
  --partner-id <partner-uuid> --check-telegram
./scripts/compose.sh dev restart bot-runner
./scripts/compose.sh dev logs --tail=200 -f bot-runner notifications-worker
```

Do not paste a raw token into shell arguments. Partner token setup must use the
admin **New bot token** field (or the underlying application service) so
encryption and duplicate fingerprint checks are applied.

## Health Dashboard Checklist

Open **Audit > Worker heartbeats** as a superuser. The changelist includes a
composed health dashboard above the individual durable heartbeat records. The
`web` row is always OK because the dashboard request itself proves the web
process answered. It shows:
- overall status: OK / Warning / Critical
- `web`
- `bot-runner`
- `celery-beat`
- `notifications-worker`
- `broadcast-worker`
- `default-worker`
- due notifications: queued notifications of any type past their due time
- active broadcast progress
- PostgreSQL connectivity
- Redis connectivity
- unresolved platform diagnostics count by severity (warnings and above; the
  emitted codes are listed in `DIAGNOSTICS_TAXONOMY.md` > Implementation Status).
  Repeats of one problem within an hour increase its **Occurrences** count instead
  of adding rows. After handling a problem, select it in **Audit > Platform
  diagnostics** and run **Mark selected diagnostics resolved**; **Reopen selected
  diagnostics** returns it to the active list.

The PostgreSQL row is healthy when the dashboard's composed queries complete.
The Redis/broker row is intentionally inferred from scheduled Celery heartbeat
tasks reaching beat and the isolated workers; the web request does not make a
blocking Redis network call. Use container logs and the Redis checks below when
that inferred row is Warning or Critical.

The polling runner records its own durable heartbeat once per minute while it
is running. Celery worker/beat heartbeats are scheduled through their target
queues, so a stale row indicates a real scheduler, broker, routing, or worker
problem rather than only an old display value.

Partner-facing admin shows only partner-relevant bot health/status, not internal queue/worker infrastructure.

## Worker Health Thresholds

MVP thresholds:
- `beat`: Warning after 3 minutes stale, Critical after 5 minutes stale.
- `bot-runner` and `default-worker` heartbeats: Warning after 3 minutes, Critical after 5 minutes.
- `notifications` ping: Warning after 3 minutes unprocessed, Critical after 5 minutes.
- due notification lag: Warning when due work is more than 2 minutes late, Critical when more than 5 minutes late.
- `broadcasts` ping: Warning after 10 minutes unprocessed, Critical after 30 minutes.
- active broadcast without progress: Warning after 15 minutes, Critical after 60 minutes.

Operational rule:
- broadcast lag can be acceptable if progress is visible.
- notification/reminder lag is a real health problem.

## Queue Checks

Notifications queue:
- verify `notifications-worker` is alive
- verify the due notifications row on the health dashboard
- inspect failed **Scheduled notifications** (`status=failed`, `last_failure_code`)
- inspect recent delivery attempts and failure codes
- for an exhausted client reminder, use the marker's retry action and verify the
  same source notification is updated rather than creating a duplicate reminder
- restart `notifications-worker` if stuck

Broadcast queue:
- verify `broadcast-worker` is alive
- check campaign progress counters: queued/sent/failed/skipped
- check whether Telegram 429/backoff is active: queued recipients with a future
  `next_attempt_at` and a rate-limit `failure_code`
- restart `broadcast-worker` if crashed/stuck
- do not manually duplicate-send a broadcast; durable recipient records are the source of truth

Default/maintenance queue:
- verify cleanup and health tasks are not starving urgent queues
- if cleanup becomes heavy, consider future dedicated maintenance worker

## Bot Runner Checks

Check when a bot does not respond or partner says the bot is unavailable:
1. Partner status is active.
2. BotInstance status is active.
3. Partner setup is complete.
4. Token decrypts successfully.
5. Token validation passes.
6. Token fingerprint is not duplicated by another active bot.
7. `bot-runner` is running.
8. The `bot-runner` row in **Audit > Worker heartbeats** is fresh. This is one
   heartbeat for the whole runner process. Per bot, `last_started_at` is written
   when polling starts and `last_activity_at` when updates arrive (at most once a
   minute); both are shown on the Bot instance and in the Bot workspace.
9. `run_partner_bots --dry-run` does not list the bot as skipped, and
   **Audit > Platform diagnostics** has no unresolved `bot_runner.*` problem for
   it. A bot whose polling fails for a reason other than a rejected token (for
   example a network error during startup) is retried with backoff (5 s up to
   5 min) and recorded as `bot_runner.polling_failed`; the other bots keep
   polling.

Commands:

```bash
./scripts/compose.sh prod exec web python manage.py run_partner_bots --dry-run
./scripts/compose.sh prod exec web python manage.py check_bot_connection \
  --partner-id <partner-uuid>
./scripts/compose.sh prod exec web python manage.py check_pilot_readiness \
  --partner-id <partner-uuid>
./scripts/compose.sh prod logs --tail=200 bot-runner
```

MVP runtime does not hot-reload bot token/status changes. After token/status changes, restart/redeploy `bot-runner` for live polling to pick up the new active bot set.

## Invalid Token Recovery

If partner enters an obviously invalid token:
- block save with a validation error where possible.

If token passes save-time validation but Telegram later rejects it:
- target behavior: set bot status to `error`, show the partner a business-friendly
  admin message, and create a masked platform diagnostic for the superuser.
- implemented today:
  - the explicit **Check Telegram connection** action (admin, Bot workspace, or
    `check_bot_connection`) sets `status=error` with `last_error_code`
    `bot_config_invalid` or `telegram_connection_failed`;
  - when `bot-runner` starts and Telegram rejects a token, only that bot moves to
    `error` (`last_error_code=telegram_unauthorized`, or `bot_token_invalid` for a
    malformed token), a
    `bot_runner.token_validation_failed` diagnostic is written, and the other bots
    keep polling;
  - a token revoked while polling already runs is caught by the runner's token
    watchdog, which calls `getMe` for every running bot every 5 minutes: that bot
    stops polling, moves to `error`, and gets a
    `bot_runner.token_validation_failed` diagnostic with `while_running=true`.
- operator flow: run **Check Telegram connection** for the affected partner so the
  error becomes visible in admin, let the partner replace the token, check again
  (a successful check moves an `error` bot to `paused`), launch, then restart
  `bot-runner`.

Sensitive data:
- never show raw token in UI after save.
- never write raw token to logs/diagnostics.
- diagnostics use masked token/status/error codes only.

## PostgreSQL Checks

Check when app/worker health is bad or database errors appear:
- PostgreSQL service/container is running.
- application can open a DB connection.
- migrations are applied.
- disk is not full.
- slow queries or locks are not growing unexpectedly.
- cleanup jobs are not deleting core business history.

Operational rule:
- PostgreSQL is the business source of truth for delivery records, broadcasts, notifications, appointments, and audit records.
- Celery/Redis result state is not the source of truth for business delivery outcomes.

## Redis Checks

Check when workers/queues look stuck:
- Redis service/container is running.
- workers can connect to Redis.
- queue length/lag is not growing without progress.
- broker errors in worker logs are masked and diagnosable.

If Redis restarts:
- workers should reconnect or be restarted.
- durable DB records should let reminder/broadcast dispatchers resume work safely.

## Disk And Log Growth

MVP logging:
- Docker stdout/stderr.
- application-level sensitive-data masking.
- durable audit/domain records for business events.
- cleanup-eligible diagnostics/attempt records use `retain_until`.

Checks:
- host disk usage.
- Docker log growth.
- PostgreSQL volume usage.
- old diagnostic/delivery/broadcast recipient/integration event/final notification cleanup execution.
- manual cleanup command: `python manage.py cleanup_retained_records`.
- heartbeat command for runbook checks: `python manage.py record_worker_heartbeat <component> --queue <queue> --worker <worker>`.
- maintenance tasks: `audit.cleanup_expired_retained_records`, `audit.refresh_worker_health`, `audit.heartbeat`, and `appointments.expire_pending_proposals`.

Operational rule:
- core business history is retained while partner data is retained.
- noisy technical records should not be stored forever.

## Reminder Incident Flow

If reminders are late:
1. Check the health dashboard due notifications row.
2. Check `celery-beat`.
3. Check `notifications-worker`.
4. Check Redis.
5. Check PostgreSQL connectivity.
6. Inspect failed/stale **Scheduled notifications** and their delivery attempts.
7. Restart `notifications-worker` and/or `celery-beat` if needed.
8. Confirm pending reminders resume from durable database records.

Do not manually send reminders from logs. Use system retry/manual resend actions where implemented.

## Appointment Proposal Checks

If a proposal remains pending after its 48-hour expiry:
1. Check that `celery-beat` is running.
2. Check that a worker consumes the `maintenance` queue.
3. Inspect the `appointments.expire_pending_proposals` task logs.
4. Restart beat or the maintenance-capable worker if needed.
5. Confirm the proposal becomes expired and its durable client/master expiry notifications are queued once.

Proposal delivery and response notifications run through the `notifications` queue. A superseded, accepted, declined, cancelled, or expired proposal's original pending notification must become stale rather than send as current.

## Broadcast Incident Flow

If a broadcast is not progressing:
1. Check broadcast campaign counters.
2. Check `broadcast-worker`.
3. Check Redis.
4. Check Telegram 429/backoff on recipient records (`failure_code`, `next_attempt_at`).
5. Check recipient delivery records.
6. Restart `broadcast-worker` if stuck.
7. Confirm sending resumes from queued recipients without duplicate sends.

Manual retry of failed broadcast recipients is post-MVP unless real usage forces earlier implementation.

## Bot Runner Incident Flow

If one bot fails:
- check partner/bot status and setup.
- run `run_partner_bots --dry-run` and **Check Telegram connection** for that partner.
- check partner-visible admin bot health (`status`, `last_error_code`).
- fix token/settings where needed.
- restart/redeploy `bot-runner` if runtime needs to reload active bot configs.

If all bots fail:
- check `bot-runner` service and its logs. All bots share one runner process, but
  one bot's failure does not stop the others (a rejected token ends only that bot;
  other errors are retried with backoff). If every bot is down, check that the process
  runs at all.
- check Telegram network reachability from the host.
- check shared encryption key configuration (`token_decrypt_failed` skips).
- check `duplicate_token` skips in the dry-run output.
- restart `bot-runner` after fixing configuration.

## Sensitive Data Rules In Operations

Operators must not ask partners for raw token screenshots if avoidable.

Allowed:
- masked token/status view.
- partner re-enters/replaces token.
- diagnostics with masked error codes/messages.

Forbidden:
- raw tokens in logs, screenshots, issue text, audit payloads, platform diagnostics, or support notes.
- raw phone/message/private-note text in technical logs or platform diagnostics.

## Still Implementation-Specific

To finalize in later pilot/admin slices:
- concrete VPS provisioning, firewall rules, DNS values, and off-host backup destination
- per-bot broadcast parallelism beyond the conservative pilot dispatcher
