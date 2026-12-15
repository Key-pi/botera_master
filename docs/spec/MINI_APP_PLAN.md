# Telegram Mini App Plan

Status: approved direction, 2026-12-10. Built on 2026-12-11: phase 2 (API foundation), phase 3
(client API and screens), phase 4 (master API and screens), and phase 5 except the pilot (the
per-partner switches in admin, the bot's `web_app` buttons, the frontend built into the Caddy
image and served at `/app/`, the bot's chat menu button, per-partner menus and texts, and the
design pass), and the salon master step; on 2026-12-15 the owner side's first part (masters and
services, clients, finance and settings). Not done yet: a pilot with one partner and the store
apps (phase 6). The user chose the stack on
2026-12-10 (React + TypeScript + Vite with Capacitor later, Django Ninja, signed session tokens,
a `frontend/` folder in this repository; see `DECISION_LOG.md`). Choices still open are listed in
`docs/discovery/OPEN_QUESTIONS.md` > Decisions Needed After Pilot Acceptance.

## Goal

A Telegram Mini App is the third partner channel next to the bot and the admin
(`ARCHITECTURE_DECISIONS.md` > Channel Parity). It serves both clients and masters inside the
partner's own bot. The same frontend must later ship as iOS and Android apps in the App Store and
Google Play, so neither the API nor the frontend may depend on Telegram beyond one replaceable
layer.

First version (user decision, 2026-12-10):

| Audience | Screens |
| --- | --- |
| Client | Booking (categories, services, summary, date, slot, required profile fields, confirm); My appointments (future and history, cancel, reschedule, answer a master's proposal) |
| Master | Calendar (day/week/month, appointment card with the actions `appointment_actions` allows); Schedule (availability windows, blocked time, templates, copy day/week, conflicts) |

Entry point (user decision): `web_app` buttons in messages that the partner's bot sends.

Out of the first version: settings, catalog, clients, broadcasts, finance, bot content, and
master messaging. These stay in admin and the bot.

## Fixed Constraints

These come from the existing system and are not up for choice:

- One partner, one bot. The Mini App takes the partner from the bot it was opened in, never from
  request data (AD-001, AD-003, Channel Parity rules).
- Every change goes through the owner services, every read through the owner selectors listed
  in the Channel Parity table. The API is a thin adapter like the bot and admin; it never calls
  `save()`, `create()`, `update()`, or `delete()` on business models.
- What an appointment allows comes from `appointment_actions`, the client cancellation policy
  from `client_cancellation_policy`, proposals from `live_master_proposal_for_client` and
  `pending_client_request`. The frontend shows what the API says is allowed; it does not
  re-derive rules.
- Money is stored in kopecks; the API returns minor units plus currency and the frontend formats
  them. Times are returned as ISO 8601 with an explicit offset (stored times come back in UTC);
  the frontend shows them in the partner's time zone, which also decides day boundaries.
- Languages are `uk`, `ru`, and `en`; a client sees their profile language, a master the partner
  language.
- A paused or suspended partner or bot refuses client actions the same way the bot does
  (`apps.bot.selectors.partner_delivery_allowed` and the runtime checks the bot uses).
- New models, migrations, dependencies, and product behavior need the user's approval
  (`AGENTS.md`). Each step below names what it needs.

## Architecture

```
Telegram client ──web_app button──▶ https://<BOTERA_DOMAIN>/app/<bot_id>/...  (static SPA, Caddy)
                                         │  initData (once)          ▲
                                         ▼                           │ JSON
                              POST /api/app/v1/auth/telegram   GET/POST /api/app/v1/...
                                         │                           │
                                         └──────── Django (web container) ─────────┐
                                                   apps/app_api: auth, actor,      │
                                                   endpoints, schemas (no models)  │
                                                            │                      │
                                                            ▼                      │
                                         owner services and selectors (unchanged) ─┘
```

- One domain for all partners, as today (`BOTERA_DOMAIN`). The bot id in the path only tells
  the backend which partner token to check; it grants nothing by itself.
- The SPA is static files served by Caddy under `/app/`; the API runs in the existing `web`
  container under `/api/app/v1/`. Same origin, so no CORS for the Mini App. Native apps will
  need CORS for their own origin later.
- A new adapter app (working name `apps/app_api`) holds authentication, actor resolution,
  endpoints, request/response schemas, and error mapping. It owns no business rules.

## Authentication

### Mini App (now)

1. The bot sends a `web_app` button whose URL contains the partner bot's Telegram id.
2. The SPA sends `Telegram.WebApp.initData` once to `POST /api/app/v1/auth/telegram`.
3. The backend loads the `BotInstance` by that id and validates `initData` with the bot's token:
   HMAC-SHA256 with the secret `HMAC_SHA256(bot_token, "WebAppData")` over the sorted
   data-check-string, as Telegram documents. It rejects data older than a short window
   (proposed: 10 minutes) by `auth_date`. A valid hash proves the data was signed for exactly
   this partner's bot. Alternative without decrypting the token: Telegram's Ed25519 `signature`
   field checked with the bot id and Telegram's public key (`cryptography` already supports
   Ed25519).
4. The backend finds or creates the `TelegramIdentity`, then the actor:
   - client: `resolve_client_profile_for_telegram_identity` (the same call the bot makes; it
     clears `bot_unreachable`, which is correct because the user just used the bot);
   - master: `master_telegram_contact_for_user`; `contact.user` is the actor for services.
   A user who is both gets a role switch in the UI; each request names the role and the backend
   re-checks it.
5. The backend returns an app session token. The SPA sends it as `Authorization: Bearer` on
   every request. No cookies, so no CSRF handling, and the same transport works in Capacitor.

Session token options (decided 2026-12-10: A):

| Option | What it needs | Trade-off |
| --- | --- | --- |
| A. Signed stateless token (`django.core.signing`), 12 hours, carries partner, Telegram identity, and role; the actor is re-checked on every request | nothing new | cannot revoke one token; fine for the Mini App because initData can silently issue a new one |
| B. Opaque random token stored hashed in a new `AppSession` model, with expiry and revocation | model + migration | needed anyway for native apps (long sessions, logout, "sign out everywhere") |

Decision: A for the Mini App now; B arrives with native login.

### Native apps (later)

Native apps have no `initData`, so they need their own login. The API stays the same; only a new
`/auth/...` exchange is added. See Native Apps Later.

## JSON API

### Framework (decided 2026-12-10: Django Ninja)

| Option | New dependency | Fit |
| --- | --- | --- |
| Django Ninja | `django-ninja` (pydantic is already installed with aiogram) | typed schemas and an OpenAPI schema out of the box; thin views that call services; little code |
| Django REST Framework + drf-spectacular | two packages | most common; serializers tend to duplicate validation the services already do |
| Plain Django views returning JSON | none | no schema generation, so the TypeScript client and request validation are hand-written |

Decision: Django Ninja. The OpenAPI schema generates the TypeScript client, so the frontend
cannot drift from the API. Adding `django-ninja` to `pyproject.toml` happens with the API
foundation phase.

### Conventions

- Versioned prefix `/api/app/v1/`. The client and master endpoints are separate routers
  (`/client/...`, `/master/...`), each with its own actor dependency.
- Domain `ValidationError` becomes `400 {"code", "message", "fields"}` with a localized message;
  access errors become `403`; objects of another partner are `404`, never `403`, so ids from
  other tenants reveal nothing.
- Response schemas are built from the selector results (`PartnerCalendarSnapshot`,
  `AppointmentActions`, booking pages). If a channel needs data that only a bot or admin view
  computes today, that logic moves into a selector first, with a test, and the old channel
  calls it too.
- Lists use the selectors' pagination, not new queries.
- Double submit: in manual confirmation mode a repeated `POST` booking would create a second
  request (the overlap check only protects confirmed appointments). The API takes an
  `Idempotency-Key` header on create endpoints. The keys live in the shared Redis cache
  (decided 2026-12-11); phase 3 configures `CACHES` with the existing Redis, because the
  default per-process cache would not work across workers. No model.
- Rate limits for the auth endpoint at Caddy or in Django.

### First endpoints

Client (actor: `ClientProfile`):

| Endpoint | Calls |
| --- | --- |
| `GET /client/me` | profile overview, language, missing booking fields |
| `GET /client/catalog/categories`, `/services` | `booking_category_page`, `booking_services_page` |
| `POST /client/booking/summary` | `build_booking_summary` |
| `GET /client/booking/months`, `/dates`, `/slots` | `available_booking_months`, `available_booking_dates`, `available_booking_slots` |
| `PATCH /client/profile` | `update_client_profile_*_from_telegram`, `update_client_profile_language` |
| `POST /client/bookings` | `confirm_client_booking` |
| `GET /client/appointments?scope=future|history` | `client_future_appointments_page`, `client_appointment_history_page` |
| `GET /client/appointments/{id}` | appointment, cancellation policy, live master proposal |
| `POST /client/appointments/{id}/cancel` | `cancel_appointment_by_client` |
| `GET .../reschedule/dates`, `/slots`; `POST .../reschedule` | `available_client_reschedule_*`, `reschedule_client_appointment` |
| `POST /client/proposals/{id}/accept`, `/decline`; alternative time | `accept_appointment_proposal_option`, `decline_appointment_proposal`, `select_client_requested_alternative_time` |

Master (actor: `PartnerTelegramContact.user`):

| Endpoint | Calls |
| --- | --- |
| `GET /master/calendar?view=&date=` | `partner_calendar_snapshot` |
| `GET /master/appointments/{id}` | appointment plus `appointment_actions` |
| `POST /master/appointments/{id}/status` | `transition_appointment_status` |
| `POST /master/appointments/{id}/correct-status` | `correct_final_appointment_status` |
| `POST /master/appointments/{id}/proposals`, `DELETE .../proposals/{id}` | `propose_appointment_times`, `create_appointment_change_proposal`, `cancel_appointment_proposal` |
| `POST /master/appointments/{id}/client-request/accept`, `/decline` | `accept_appointment_proposal_option_as_partner`, `decline_appointment_proposal_as_partner` |
| `POST /master/appointments/{id}/penalties`, `/debts` | `penalty_offer_for_appointment` services, `apply_penalties_to_appointment` |
| `GET/POST/PATCH/DELETE /master/schedule/windows` | `availability_windows_for_resource`, `create_/update_/delete_availability_window` |
| `GET/POST /master/schedule/blocked` | `blocked_times_for_resource`, `create_blocked_time` |
| `POST /master/schedule/templates/{id}/apply`, `/copy-day`, `/copy-week` | `apply_availability_template`, `copy_schedule_day`, `copy_schedule_week` |
| `GET /master/schedule/conflicts`; acknowledge, reopen, request reschedules | `upcoming_schedule_conflicts_for_partner` and the conflict services |

Before the master schedule endpoints, the calendar view's form handling
(`apps/schedule/views.py` `_run_quick_create`, `_run_schedule_copy`) was checked for rules that
live in the view rather than in services (2026-12-11). None had to move: the "not in the past",
"end after start", and "another target period" checks are already in `schedule.services`; the
form only turns a local date and wall-clock times into aware datetimes, and the API does the
same. The window form's "confirm before uncovering bookings" step uses the shared selector
`availability_window_change_conflicts`, and the API asks for the same confirmation.

## Frontend

### Options

| | React + TypeScript + Vite, Capacitor later | Expo (React Native + React Native Web) | Flutter |
| --- | --- | --- | --- |
| Inside Telegram | a normal small web app; fast start in the Telegram web view | web output works but is a second-class target; some native libraries have no web version | web build ships a rendering engine (CanvasKit, about 1.5 MB more) and starts slowly in a web view |
| App stores | the same build inside a native shell (WKWebView / Android WebView) with plugins for push, deep links, biometrics | real native UI on iOS and Android | real native UI |
| Master calendar | many mature web calendar and drag libraries | fewer libraries that work on both native and web | custom work |
| Apple review risk | a thin web wrapper can be rejected under 4.2 ("beyond a repackaged website"); needs native features such as push notifications | low | low |
| Shared with this repo | TypeScript client generated from OpenAPI | same | Dart client generated from OpenAPI |

Decision (2026-12-10): React + TypeScript + Vite now, Capacitor for the store apps later. The Mini App is the
first and main surface, the calendar is web-heavy, and the whole UI is reused as is. Store apps
add native features (push notifications at least) so they are more than a wrapped website.

### Structure

- `platform/` is the only place that talks to Telegram (`initData`, theme, back button, haptics,
  closing, opening links). A `platform/native` implementation replaces it in Capacitor.
  Screens never touch `window.Telegram`.
- Generated API client from the OpenAPI schema; server state through a query cache (for example
  TanStack Query); no business rules in the frontend.
- Translations `uk`, `ru`, `en` in `frontend/src/i18n/<language>.json`. Partners override any
  key per language in admin (decided 2026-12-11); `/me` sends the overrides and the app prefers
  them. Django reads the same JSON files to list the keys and check placeholders.
- Theme follows Telegram `themeParams` in the Mini App and the system theme in native apps.

### Design (2026-12-11, user: a modern design)

- Colors are the user's Telegram theme: `styles.css` maps `--tg-theme-*` variables (page,
  surface, text, hint, accent, destructive, separator) to its own tokens, with Telegram's
  defaults as fallbacks for a plain browser. `platform` marks the light or dark scheme on
  `<html data-scheme>` (only the status colors depend on it) and sets Telegram's header and
  background to the page color. No web fonts: the platform's UI font with tabular numerals.
- The one strong element is time: the client's next visit and the booking card are a "ticket"
  with the time set large; the master's day is a timeline with the time on the left and
  working hours, blocked time, and bookings as bands and cards. Everything else follows the
  Telegram settings pattern (grouped lists on the page background).
- Navigation: tabs on each side's first screens (client: Home, Bookings, Profile; master:
  Calendar, Requests with a count, Bookings, Schedule), a stack with Telegram's back button
  below them. A screen with steps (booking) takes the back button first (`useBackStep`).
- Shared pieces in `components/ui.tsx` (Screen, Section and Row, Ticket, Badge, Segmented,
  EmptyState, Loading skeletons, BottomBar) and `components/icons.tsx`; screens use them and
  CSS variables only, never raw colors. Motion only answers the user: a screen slides in the
  direction of navigation, a booking ends with a drawn check mark; reduced motion turns it off.
- Partner colors (same day, user request): `/me` returns `accent_color` and
  `tint_background`; `shared/appearance.ts` sets `--accent`, `--on-accent`, `--accent-text` and,
  with the tint, `--page` on `<html>`, recomputed when Telegram switches light and dark.
  `shared/color.ts` keeps it readable: the text on a fill is white or near-black, whichever
  contrasts more; colored text is darkened (light theme) or lightened (dark theme) to at least
  4.5:1; a fill is kept visible against the surface. The tinted page also colors Telegram's
  header (`platform.setPageColor`).

### Where the code lives (decided 2026-12-10)

A `frontend/` folder in `botera_master`: one branch changes the API and the screens together, a
check verifies that the generated client matches the schema, and one Docker build ships both.
A separate submodule repository was rejected because every API change would need two
coordinated merge requests.

### Build and deploy

- A Node build stage in the Docker build produces static files; Caddy serves them under
  `/app/*` with a fallback to `index.html` and long cache headers for hashed assets.
- Development: Vite dev server with a proxy to Django. Telegram phone clients need HTTPS, so
  phone testing uses a tunnel or Telegram's test environment, which allows plain HTTP.
- Decided 2026-12-11: the platform setting `MINI_APP_URL` (the `https://` address of `/app/`;
  empty means no buttons anywhere) plus per-partner switches in admin
  (`bot.PartnerMiniAppSettings`, Bot workspace > Mini App), one for clients and one for the
  master, both off by default. So the app is deployed before anyone is shown it, and each
  partner decides when its clients and its master see it.

## Bot Entry Points

- Client: an "Open app" `web_app` button in the main menu, after a booking, and on appointment
  notifications (opening that appointment through a route parameter).
- Master: an "Open in the app" button in the master workspace menu (opens the calendar) and on
  new-request notifications.
- Button labels are partner-editable content keys in `apps/bot/content.py`
  (`profile.open_app`, `master.open_app`; built 2026-12-11).
- The bot's chat menu button (`setChatMenuButton`, no BotFather step) opens the app when the
  partner turns it on and the app is on for clients (built 2026-12-11).

## Native Apps Later

Not part of the first version. Questions that must be answered before store work starts:

- Distribution. One Botera app where a client picks their master by link or code, or a branded
  app per partner. Apple rejects template-generated apps unless the content provider submits
  them itself (guideline 4.2.6), so branded apps would have to be published from each
  partner's own developer account.
- Login without Telegram. Options: confirm the login in the partner's Telegram bot through a
  deep link (no SMS cost, same identity as today; Apple may treat it as a third-party login,
  which requires an equivalent option such as Sign in with Apple under 4.8); phone number with an
  SMS code (own account system, paid SMS; a phone match must not silently merge clients, AD-005);
  Sign in with Apple or Google (a new identity type next to `TelegramIdentity`).
- Account deletion. Apple requires in-app account deletion when an app lets users create an
  account (5.1.1(v)). Self-service client deletion is currently an explicitly deferred product
  area, so store apps reopen it.
- Push notifications as a delivery channel next to Telegram, through the notification
  services, with the same idempotency and outcome records.

## Phases

Each phase ends with tests, the documentation updates from `CLAUDE.md` > Definition of done, and
the user's review.

1. Decisions. Stack chosen on 2026-12-10; the remaining open questions are answered before the
   phase that needs them.
2. API foundation. Done on 2026-12-11, see Built So Far.
3. Client API and screens. Booking and My appointments end to end in the Mini App; channel
   parity tests that run the same scenario through the bot handler and the API.
4. Master API and screens. Calendar, appointment card actions, schedule, conflicts.
5. Entry and release. `web_app` buttons in bot messages behind the per-partner switches and
   `MINI_APP_URL`, Caddy and Docker build, runbook section (done 2026-12-11); pilot with one
   partner (open).
6. Store apps. Capacitor shell, native login, push notifications, store listings.

The owner side (user, 2026-12-11: "да было бы круто"; scope 2026-12-15): the owner of a salon
or a solo master runs the business from the Mini App as well as the web admin. It is a tab of the
same app ("Салон" in a salon, "Бізнес" for a solo master), shown to anyone whose role opens one
of its sections: masters and their services, clients, finance, and booking and bot settings
(all built 2026-12-15). The bot token, the bot's content texts, broadcasts and data
imports stay in the web admin. Every screen calls the admin's services, which check the team
rights (`team.permissions`: `salon.masters`, `salon.services`, ...); the team itself (who joins
with which role) stays the owner's.

## Built So Far

Owner side, part 1, 2026-12-15 (`apps/app_api/salon.py`, `frontend/src/screens/salon/`,
`tests/test_app_api_salon.py`). All under `/api/app/v1/salon/`, signed in as staff:

| Endpoint | Right | Calls |
| --- | --- | --- |
| `GET /masters` | `salon.masters` | every calendar with its order, on/off, bookings ahead and team member |
| `POST /masters` (Idempotency-Key) | `salon.masters` | `schedule.services.create_master` |
| `PUT /masters/{id}` | `salon.masters` | `update_master` (rename, describe, order, on/off) |
| `GET`, `PUT /masters/{id}/services` | `salon.masters` | `master_service_rows`, `set_master_service_terms` |
| `POST /masters/{id}/invite` | owner | `team.services.add_team_member` (preset Master role, once) and `create_team_invite` |
| `GET /services` | `salon.services` | categories and services |
| `POST /services` (Idempotency-Key), `PUT /services/{id}` | `salon.services` | `catalog.services.create_service`, `update_service` |
| `POST /categories` (Idempotency-Key), `PUT /categories/{id}` | `salon.services` | `create_service_category`, `update_service_category` |

Owner side, part 2, 2026-12-15 (clients; same files):

| Endpoint | Right | Calls |
| --- | --- | --- |
| `GET /clients?q=&page=` | `clients.view` (`own`: clients with a booking on the own calendar) | `client_profiles_for_partner`, `with_client_operational_annotations`; search by name, Telegram name or username, and phone digits |
| `POST /clients` (Idempotency-Key) | `clients.view` for every master | `clients.services.create_manual_client_profile` |
| `GET`, `PUT /clients/{id}` | `clients.view` covering the client (else 404) | `client_operational_summary` (salon-wide only for a role that sees every calendar; otherwise visits, spending and debts from the calendars it sees); bookings the role may see; penalties with `finance.penalties` (`own`: from its own bookings); `update_client_profile` |
| `POST /penalties/{id}/paid`, `/waive` | `finance.penalties` on the penalty's booking (or for every master) | `finance.services.mark_penalty_paid`, `waive_penalty` |

A role whose only section is clients (the Master preset) gets a Clients tab instead of the Salon
tab.

Owner side, part 3, 2026-12-15 (finance; same files):

| Endpoint | Right | Calls |
| --- | --- | --- |
| `GET /finance?period=day\|week\|month&date=` | `finance.reports` | `finance_period_window`, `finance_report_for_partner`, `finance_report_by_master`, `expenses_for_partner`; without `date` the salon's today; `all`: totals, by master (salons), expenses; `own`: the own master row only |
| `POST /expenses` (Idempotency-Key), `PUT`, `DELETE /expenses/{id}` | `finance.reports` for every master | `finance.services.create_expense`, `update_expense`, `delete_expense` |

A role whose only section is finance gets a Finance tab.

Owner side, part 4, 2026-12-15 (settings; same files):

| Endpoint | Right | Calls |
| --- | --- | --- |
| `GET /settings` | `salon.settings` | booking, notification, reminder and penalty settings with their limits |
| `PUT /settings/booking` | `salon.settings` | `schedule.services.update_schedule_settings` |
| `PUT /settings/notifications` | `salon.settings` | `notifications.services.update_partner_notification_settings` |
| `PUT /settings/reminders` | `salon.settings` | `replace_partner_reminder_rules` |
| `PUT /settings/penalties` | `salon.settings` | `finance.services.update_penalty_settings` |

Each settings card asks before saving, as the requirements ask for critical settings.

Staff booking, 2026-12-15 (`apps/app_api/master.py`, `frontend/src/screens/master/NewBooking.tsx`):
a member who manages bookings on a calendar creates a confirmed booking from the calendar's
"Запис" button or a client card. `GET /master/booking-options?master=` lists the calendars the
role manages and the master's services at their own terms; `GET /master/booking-slots` offers
free start times (a hint: any time may be typed, as in the admin); `POST /master/appointments`
(Idempotency-Key; `master_id`, partner-local `date` and `time`, `service_ids`, an existing
`client_id` the role may see or a new client's name or phone, a team-only note) calls
`appointments.services.create_manual_appointment_with_client`.

Conversations, 2026-12-15 (`apps/app_api/master.py`, `apps/app_api/client.py`,
`frontend/src/screens/Conversation.tsx`): staff with `bookings.message` see the clients who
wrote or were written to (`GET /master/conversations`; `own`: clients with a booking on their
calendar), open one conversation (`GET /master/conversations/{client_id}`, the last 50
messages with the team member who wrote each reply) and reply through the bot (`POST`,
Idempotency-Key; `messaging.services.create_master_reply_to_client`). The home screen shows the
client messages of the last 3 days (`summary.message_count`); a client card has "Написати". A
client writes from the profile ("Написати в …"; `GET`, `POST /client/messages`,
`create_client_message_to_master`) and sees the answers there and in Telegram.

Remaining parity, 2026-12-15 (`apps/app_api/client.py`, `apps/app_api/master.py`,
`apps/app_api/salon.py`, `frontend/src/screens/Profile.tsx`,
`frontend/src/screens/master/Delivery.tsx`):

- Client debts and broadcasts. The profile lists unpaid penalties, also ones already added to a
  booking, with a total (`GET /client/debts`, `finance.selectors.outstanding_penalties_for_client`,
  as the bot's "Debts"), and has a "News and offers" switch (`PATCH /client/profile`
  `{marketing_opt_out}`, `clients.services.set_marketing_opt_out`; `/me` reports it). Service
  messages about bookings arrive either way.
- Failed messages. The home screen counts messages to clients that did not arrive and opens the
  list (`GET /master/failed-notifications`; a member sees bookings on the calendars it views, as
  the count does); the booking card shows its own (`failed_notifications`). "Send again" calls
  `notifications.services.resend_failed_notification` (needs `bookings.message` there) and leaves
  the message to the worker's next pass, as the admin does; a second click gets
  `409 notification_not_failed`. The reason comes from `delivery_failure_reason_key`, shared with
  the bot's text.
- History. The booking card and the Salon client card show the last 10 audit lines in the app
  language (`activity`, `audit.presentation.appointment_activity_rows`, `client_activity_rows`,
  the admin cards' own helpers). A member sees only bookings on the calendars it views, and
  penalty lines only with the penalties right there.

The app shows the tab when the role opens a section (`shared/staff.ts` > `salonSections`):
Masters (list, reorder, add; a master's name, description, on/off, the services they do with an
own price or duration folded until needed, and for the owner a Telegram invitation link to send
or copy) and Services (catalog by category, add and edit services and categories). A role
without the right gets `403 forbidden`. Platform: `shareLink` opens Telegram's share sheet.

Phase 2, 2026-12-11 (`apps/app_api`, `tests/test_app_api.py`):

- `POST /api/app/v1/auth/telegram` with `{bot_id, init_data}`. The bot id is the partner bot's
  Telegram id; the backend checks `initData` with that bot's token (HMAC as Telegram
  documents), refuses data older than 10 minutes, and returns `{token, expires_in, roles,
  language, partner, client}`. A linked master whose user still owns the partner (an active user
  with an active owner membership, checked again on every request, as the bot does) gets the
  `master` role and no client profile; anyone
  else becomes or stays a client of the partner, as with `/start` in the bot.
- `GET /api/app/v1/me` with `Authorization: Bearer <token>` returns the same profile part.
- The token is signed and lives 12 hours. Every request loads the partner and its bot again; a
  partner or bot that is not active ends the session with `403 partner_unavailable`. The token
  also carries a tag of the stored bot token fingerprint, so a replaced bot token, even a new
  token for the same Telegram bot after a leak, ends every older session with `401`.
- Mini App login creates the client profile like `/start`, but clears the profile's
  "bot cannot reach" marker only when Telegram says the bot may write to the user
  (`allows_write_to_pm`): a Mini App can be opened without a chat with the bot.
- Interactive docs at `/api/app/v1/docs` and the schema at `/api/app/v1/openapi.json` exist
  only with `DEBUG`; `python manage.py export_app_api_schema` prints the schema anywhere.
- The login endpoint allows 30 attempts a minute per client IP (Ninja throttling on the shared
  cache; `NINJA_NUM_PROXIES = 1` takes the address Caddy appends to `X-Forwarded-For`).

Phase 3, client API, 2026-12-11 (`apps/app_api/client.py`, `tests/test_app_api_client.py`). All
under `/api/app/v1/client/`, signed in as a client:

| Endpoint | Calls |
| --- | --- |
| `GET catalog` | active categories with their services |
| `POST booking/summary` `{service_ids}` | `build_booking_summary`, `missing_booking_profile_fields` |
| `GET booking/dates?services=<id,id>` | every date with slots in `booking_horizon` |
| `GET booking/slots?services=<id,id>&date=YYYY-MM-DD` | every slot of that date |
| `POST bookings` `{service_ids, start_at, comment}` + `Idempotency-Key` | `confirm_client_booking` |
| `GET appointments?scope=future\|history&page=N` | the client's future bookings or history, 10 a page |
| `GET appointments/{id}` | the booking, `client_appointment_actions`, the master's live proposal, the client's own pending request |
| `GET appointments/{id}/cancellation`; `POST .../cancel` `{accept_late_penalty}` | `client_cancellation_policy`, `cancel_appointment_by_client` |
| `GET .../reschedule/dates`, `.../reschedule/slots?date=`; `POST .../reschedule` `{start_at}` + `Idempotency-Key` | `client_reschedule_horizon`, `reschedule_client_appointment` |
| `POST proposals/{id}/accept` `{option_id}`, `POST proposals/{id}/decline` | `accept_appointment_proposal_option`, `decline_appointment_proposal` |
| `GET proposals/{id}/alternative/dates`, `.../slots?date=`; `POST proposals/{id}/alternative` `{start_at}` + `Idempotency-Key` | requested-alternative selectors and `select_client_requested_alternative_time` |
| `PATCH profile` `{name, phone, language, marketing_opt_out}` | the client profile services and `set_marketing_opt_out`; returns `/me` |
| `GET debts` | `outstanding_penalties_for_client`, with a total per currency (added 2026-12-15) |

A proposal's option shows `total_amount` with the appointment's current debts, as acceptance
keeps them; an option that keeps the time or the services shows the booking's own. Idempotency
keys live in the shared Redis cache (`CACHES`, `CACHE_URL`, by default database 2 of the
`REDIS_URL` server) for 24 hours; create endpoints look objects up inside the idempotent step,
so a retry after success gets the stored answer. Accept, decline, and cancel have no key: after
a lost response the app reloads the booking. `PATCH profile` saves all fields or none.

### Error codes

| HTTP | `code` | Meaning |
| --- | --- | --- |
| 400 | `invalid_request` | The body does not match the schema |
| 400 | `validation_error` | A service refused the change; `fields` names the fields |
| 401 | `init_data_invalid` | initData is forged, old, or signed by another bot |
| 401 | `not_authenticated` | No token, a bad or expired one, or the bot changed |
| 403 | `partner_unavailable` | The partner or its bot is not active now |
| 403 | `not_a_client` / `not_a_master` | The signed-in user has no such role at this partner |
| 403 | `mini_app_disabled` | The partner has not switched the Mini App on for this role |
| 403 | `no_role` | Neither role (should not happen after login) |
| 403 | `no_calendar` | A salon team member's role opens no calendar |
| 400 | `idempotency_key_required` | A create request without a valid `Idempotency-Key` |
| 403 | `forbidden` | Access refused by a service |
| 404 | `not_found` | Missing, or belongs to another client or partner |
| 409 | `request_in_progress` | The same create request is still running |
| 422 | `idempotency_key_reused` | The key was used for a different request body |
| 409 | `proposal_outdated` | The master's proposal was answered, withdrawn, or replaced; reload the card |
| 409 | `request_outdated` | The client's request was answered or replaced; reload the card |
| 409 | `debts_changed` | The client's debts differ from the ones shown; reload the card |
| 409 | `notification_not_failed` | The message is already queued again or was sent |
| 409 | `confirm_conflicts` | The window change would leave confirmed appointments outside availability; preview them and send `confirm_conflicts` |
| 429 | `too_many_requests` | Too many login attempts from one address |

Phase 3, client screens, 2026-12-11 (`frontend/`, see `frontend/README.md`): home with the
upcoming bookings, booking (services, dates by month, times, check and comment, phone when the
partner requires it), booking details (status, services and total, the master's proposal with
accept / decline / another time, the client's own pending request, reschedule, cancel with the
late-cancellation policy), all bookings and history, and profile (name, phone, language). The
app reads the bot id from `/app/<bot id>/` and opens a booking from the `start_param`
`a_<appointment id hex>` (or `book`); both are only routing hints. Times are shown in the
partner's time zone. Checked in a browser against a local Django: booking, reschedule, and
cancel end to end.

Phase 4, master API, 2026-12-11 (`apps/app_api/master.py`, `master_schedule.py`,
`tests/test_app_api_master.py`, `tests/test_app_api_master_schedule.py`). All under
`/api/app/v1/master/`, signed in as the linked master; the master's `User` is the actor for every
service, which re-checks partner access. The calendar and schedule use the partner's default
active booking resource, as the admin calendar does.

| Endpoint | Calls |
| --- | --- |
| `GET summary` | `partners.selectors.partner_dashboard_snapshot` (today, tomorrow, requests, conflicts, failed notifications) |
| `GET calendar?view=day\|week\|month&date=` | `schedule.selectors.partner_calendar_snapshot` |
| `GET appointments?period=requests\|today\|tomorrow\|upcoming&page=N` | `appointments.selectors.partner_appointment_list`, 20 a page |
| `GET appointments/{id}` | the appointment, the client, and `appointment_actions` (status and correction targets, time and change proposals, penalty offers, debts with their digest, penalties to waive, the master's proposal, the client's request) |
| `POST appointments/{id}/status` `{target, reason}` | `transition_appointment_status` (targets from `appointment_actions`) |
| `POST appointments/{id}/correct-status` `{target, reason, client_message}` | `correct_final_appointment_status` |
| `PUT appointments/{id}/note` `{note}` | `update_appointment_private_master_note` |
| `GET .../times/dates`, `.../times/slots?date=`; `POST .../times` `{start_ats}` + `Idempotency-Key` | the bot's slot lists (`available_requested_alternative_*` for a request, `available_master_reschedule_*` for a booking) and `create_requested_alternative_proposal` / `create_master_reschedule_proposal`; at most `proposals.MAX_PROPOSED_TIMES` (5) times |
| `GET services`; `POST appointments/{id}/changes` `{lines, comment, message}` + `Idempotency-Key` | `create_appointment_change_proposal`, or `change_appointment_directly` for a client the bot cannot reach; the time stays, as in the bot |
| `POST proposals/{id}/withdraw` | `cancel_appointment_proposal`, only for the live master proposal |
| `POST proposals/{id}/accept`, `.../decline` | `accept_appointment_proposal_option_as_partner`, `decline_appointment_proposal_as_partner`, only for the live client request |
| `POST appointments/{id}/penalties` `{reason, late_by_minutes}`; `.../penalties/settle` | the offered no-show, late-arrival, or late-cancellation penalty; `settle_active_penalty_applications_for_appointment` |
| `POST appointments/{id}/debts` `{fingerprint}` | `apply_penalties_to_appointment` with every applicable debt, only if `finance.selectors.penalties_fingerprint` of the current debts matches |
| `POST penalties/{id}/waive-outdated` | `waive_penalty_no_longer_matching_status` |
| `POST schedule/windows` `{date, start_time, end_time}` + `Idempotency-Key` | `create_availability_window` |
| `GET schedule/windows/{id}/conflicts[?date&start_time&end_time]` | `availability_window_change_conflicts` (without times: for deleting) |
| `PATCH schedule/windows/{id}` `{..., confirm_conflicts}`; `DELETE schedule/windows/{id}[?confirm_conflicts=true]` | `update_availability_window`, `delete_availability_window`; `409 confirm_conflicts` while bookings would be uncovered and not confirmed |
| `POST schedule/blocked` `{date, start_time, end_time, reason}` + `Idempotency-Key`; `DELETE schedule/blocked/{id}` | `create_blocked_time`, `delete_blocked_time` |
| `GET schedule/templates`; `POST schedule/templates/{id}/apply` `{start_date, end_date}` | `availability_templates_for_partner`, `apply_availability_template` |
| `POST schedule/copy` `{scope: day\|week, source_date, target_date}` | `copy_schedule_day`, `copy_schedule_week` |
| `GET schedule/conflicts?show=active\|kept`; `POST schedule/conflicts/keep`, `.../reopen`, `.../request-reschedule` `{appointment_ids}` | `upcoming_schedule_conflicts_for_partner`; `acknowledge_schedule_conflicts`, `reopen_schedule_conflicts`, `request_schedule_conflict_reschedules` |

Schedule times come in as the partner's local date and `HH:MM` wall-clock times, like the admin
quick-create form; a window or blocked time ends on the day it starts. Every date or time the
app sends (client and master) must lie within ten years of today (`app_api.common.check_near_today`);
farther ones get `400`. A new change line takes a service from the active catalog; a line the
appointment already has may keep a service hidden since, as in the bot. Buttons that act on
something replaceable send its id (proposals) or the digest of what was shown (debts); a stale one
gets `409` and the app reloads the card. Messaging the client, resending failed notifications,
manual appointments, and penalty payment outside an appointment stay in the bot and admin.

Salon team, 2026-12-11 (salons phase 3 part 3, `tests/test_team_app.py`): the `master` role
also belongs to an active salon team member who joined in the bot (`actors.linked_master_user`;
they never become a client at login). `/me` returns `staff` (owner or not, role name, rights
as `{code: own|all}`, own calendar, and the calendars this person may open). The master
endpoints work by rights: counts and lists cover the calendars the role may see, another
calendar's booking or proposal reads as 404, a booking card offers only the actions the role
allows, and penalties need the penalty right. `GET /master/calendar?master=<id>` shows one
master's calendar (default: own calendar, else the salon's first master); without the bookings
right it shows hours only, and `can_edit_hours` says whether the person may change them.
Schedule writes (`windows`, `blocked`, template apply, copy) take the same `master` query.
The working lists name each booking's master (`master_id`, `master_name`) and take an optional
`master` query that narrows them to one calendar the role may see (salons phase 4); the app
shows a strip with "All masters" above a list when there are several. The card names the
booking's master (`master_id`, `master_name`) and, when `actions.can_move_master`, offers
moving it: `GET /master/appointments/{id}/move-masters` lists who can take it now (or a
`blocked` code: `not_movable`, `pending_proposal`, `no_free_master`), `POST …/move-master`
with `{master_id}` moves it through `appointments.master_moves`.
The app shows a strip of masters above the calendar when there are several, hides Requests and
Bookings without the bookings right and Schedule without the hours right, and the bot offers
members the app button.

Phase 4, master screens, 2026-12-11 (`frontend/src/screens/master/`): home with the counts of
requests and conflicts and the calendar by day, week, or month (windows, blocked time,
appointments with a conflict mark); the working lists; the appointment card with only the actions
the API offers (confirm, decline with a reason, done, no-show, cancel, propose up to five free
times, change services and prices, withdraw a proposal, answer the client's request, penalties,
debts, mark paid, correct a status with a reason, waive an outdated penalty, private note);
adding, moving, and deleting working hours with the list of uncovered bookings before saving;
adding and removing blocked time; applying a weekly template; copying a day or a week; the
conflict list (keep as is, ask to reschedule, reopen). The master sees the partner language and
master-side status names. Someone who is both the master and a client switches sides on the home
screen. The link parameter `m_<appointment id hex>` opens a master card, `cal` the calendar (both
only routing hints for phase 5). Checked in a browser against a local Django: confirm a request,
propose two times and withdraw them, propose a price change, no-show with a penalty, correction
and waiver, shrinking a window over a booking, blocked time, keeping a conflict, a template, and
copying a day. The production build is about 104 KB gzipped.

Phase 5, 2026-12-11 (`apps/bot/mini_app.py`, `bot.PartnerMiniAppSettings`,
`infrastructure/caddy/Dockerfile`, `tests/test_mini_app_entry.py`):

- Admin: Bot workspace > Mini App, one switch for clients and one for the master (both off by
  default), saved through `bot.services.update_mini_app_settings` with an audit event. The tab
  says when the server has no `MINI_APP_URL` and shows the app address for clients.
- Bot: a `web_app` button "Open the app" (`profile.open_app`) in the client menu and with a new
  booking (`?start=a_<hex>`), and "Open in the app" (`master.open_app`) in the master workspace
  (`?start=cal`) and on new and stale request notifications (`?start=m_<hex>`). Partners edit
  both labels as bot content. A button is sent only when `MINI_APP_URL` is set, the partner's bot
  has its Telegram id, and the audience's switch is on (`bot.selectors.mini_app_url`).
- App API: a switched-off audience gets `403 mini_app_disabled`; login then creates no client
  profile, and a linked master never becomes a client.
- Frontend: the route hint comes from `start_param` (direct links) or `?start=` (bot buttons).
- Hosting: the Caddy image builds `frontend/` with Node and serves it under `/app/` with a
  fallback to `index.html`; hashed assets are cached for a year, the page is revalidated. The
  production overlay sets `MINI_APP_URL` to `https://<BOTERA_DOMAIN>/app/`.
- Not done: a pilot with one partner.

Partner configuration, 2026-12-11 (user: everything in the bot and in the Mini App should be set in
admin; `apps/bot/menus.py`, `apps/bot/mini_app_texts.py`, `tests/test_bot_menus_and_app_options.py`):

- Bot workspace > Menus: the client menu and the master menu, each button shown or hidden, its
  order, and whether it shares a row with the button before (`bot.PartnerBotMenu`; empty means
  the built-in menu). The "Open the app" button is one of the menu buttons.
- Bot workspace > Mini App: besides the two audience switches, where else the bot offers the app
  (after a booking, on client notifications about a booking, on request notifications to the
  master) and whether the bot's chat menu button opens the app. The menu button is set through
  Telegram's `setChatMenuButton` after the save commits, when its label (`profile.menu_button`)
  or the partner language changes, after a successful connection check, and by `init`
  (`sync_bot_menu_buttons`, which catches a changed `MINI_APP_URL`); the outcome is shown on
  the tab, and a failure never blocks saving. It is the bot's default for every chat, so it is
  set only while the app is on for clients.
- Bot workspace > Mini App > Texts: every text of the app, by language and screen group; an
  override may use only the placeholders of the built-in text (`update_mini_app_texts`).
- Bot workspace > Mini App > Colors: the partner's main color and a light background tint
  (`update_mini_app_look`).

## Documents To Update While Building

- `ARCHITECTURE_DECISIONS.md` > Channel Parity: set the Mini App column per operation as it
  ships; add a short AD entry for the API and authentication.
- `PRODUCT_REQUIREMENTS.md`: what clients and masters can do in the Mini App.
- `RUNBOOK_DRAFT.md`: URLs (`/app/`, `/api/app/v1/`), env settings, build steps, Caddy, how to
  test on a phone.
- `SCHEMA_DRAFT.md`: only if a model is approved (`AppSession`, idempotency records, a
  per-partner switch).
- `apps/bot/content.py` and `PRODUCT_REQUIREMENTS.md` for the new button labels.
