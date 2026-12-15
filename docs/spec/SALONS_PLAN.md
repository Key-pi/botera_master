# Salons Plan (several masters under one partner)

Status: approved direction, 2026-12-11 (user: "можешь приступать к салонам", and the four
answers recorded in `docs/discovery/DECISION_LOG.md`). Built so far: phases 1 to 4 (see
Built So Far); each phase updates this file and the current references when it ships.

## Goal

Principle (user, 2026-12-11: "нужно что б через наше приложение мог и салон вести бизнес и соло
мастер - любой"): one product for any business. Every feature works for a solo master and for a
salon; a solo master never sees a salon step while they have one working master.

A partner can be a salon: one bot, one admin, one set of clients, and several masters, each with
an own calendar, working hours, and services. A solo master stays exactly as today: a salon with
one master, with no new steps and no new screens until a second master is added.

## Decisions

From the user, 2026-12-11:

1. Booking order is a salon setting: "service, then master" (with an "any free master" choice)
   or "master, then that master's services".
2. One salon catalog. Each service lists the masters who perform it; a master may have an own
   price and duration for a service.
3. Masters who are not the owner work only in the Telegram bot and the Mini App: their own
   calendar, appointments, requests, and working hours. The salon admin (web) is for the owner.
4. Who confirms booking requests and who is notified about bookings is a salon setting.

Defaults proposed by Claude in this plan (change any of them before its phase starts):

- A master is a `BookingResource` (the calendar that already guards against overlaps) with a
  short profile. The existing default resource becomes the salon's first master, named after the
  partner, so existing data needs no other move.
- Clients, their history, penalties and debts, broadcasts, messaging, the bot, the Mini App, its
  texts and colors, and booking rules (confirmation mode, near-fit, horizons, penalties, reminders)
  belong to the salon and are shared by all masters.
- One booking is done by one master, also when it has several services. Splitting a visit
  between masters is out of scope.
- "Any free master": the dates and times offered are those at which at least one suitable master
  (one who performs every chosen service) is free, with that master's own durations. At booking
  the first free suitable master in the salon's master order gets the appointment; the client
  sees the master and the price before confirming.
- A client's reschedule keeps the master. The owner can move a booking to another master in admin.
- One location. Branches are a later question.
- Masters do not log in to the admin, but every action needs an actor for the audit trail and
  for permission checks. Each team member therefore gets a platform user without admin access
  (`is_staff` false, unusable password), created when the member is added, and linked to the
  member's Telegram account through a signed invitation link. Services check the member's rights.

Team and roles (user, 2026-12-11: "а вообще я думаю лучше сделать права доступа", "что бы можно
было назначать, кто что может, роли были"; answers to Claude's questions the same day):

- Instead of fixed master rights, the owner gives each person a role. A role is a set of rights;
  rights about bookings, working hours, clients and finance are granted for the person's own
  calendar or for every master; salon rights (services and prices, masters, broadcasts, settings)
  are all or nothing. The catalog is in `apps/team/permissions.py`.
- Every salon starts with Administrator and Master roles; the owner can change them and add own
  roles.
- Roles apply in the bot and the Mini App. The web admin stays the owner's.
- A person may have no own calendar (a front desk who books clients and confirms requests).
- Requests go to the booking's master by default, and the owner gets a copy (user's choice); who
  else gets them follows from the rights.

## Data Model (proposed)

| Change | Notes |
| --- | --- |
| `BookingResource`: new `description` (built; short, shown to clients); `photo` later | sort order and active already exist; `type` stays as it is |
| new `team.Role` and `team.TeamMember` (built, phase 3) | a role's rights; a person with a role, an optional own calendar, a platform user, and a linked Telegram account (replaces the planned `BookingResource.user` and the `master` contact role) |
| new `schedule.MasterService` (built) | `partner`, `booking_resource`, `service`, `is_offered`, `price_amount` and `duration_minutes` (empty: the service's own); unique per (`booking_resource`, `service`). Rows are exceptions: without a row a master performs the service at catalog terms, so a new service or master needs no setup |
| `PartnerScheduleSettings`: `booking_flow` (`service_first` / `master_first`), `offer_any_master` | built with defaults that keep today's flow; edited and used from phase 2 |
| `ScheduledNotification.team_member` (built, phase 3 part 4) | a team member's copy of a master notification; empty for the owner's |
| `AvailabilityTemplate`: optional `booking_resource` | a template can belong to one master or be shared |

Every model change goes to `SCHEMA_DRAFT.md`, every new rule to a service or selector with tests and
a Channel Parity row, as for the rest of the product.

## Channels

- Bot (client): the booking flow follows `booking_flow`; master choice screens; the master's name
  in summaries, confirmations, reminders, and the client's booking list (new content placeholders
  `{master_name}`). A salon with one active master never shows a master choice.
- Mini App (client): the same order and choices; master shown on tickets and lists.
- Bot and Mini App (master): a master sees only their calendar, lists, requests, and working
  hours; the owner and admin recipients see all masters with a master filter.
- Admin (owner): Masters page (add, rename, describe, order, deactivate, invitation link), services
  per master with price and duration overrides, the calendar by master (filter and a day view with a
  column per master), manual appointments with a master, moving a booking to another master,
  reports split by master, and the new salon settings.

## Phases

1. Foundation: masters, `MasterService`, the new settings fields, the data migration (the default
   resource becomes the first master and offers every active service); selectors that list
   suitable masters and their price and duration; slot search per master and for "any master";
   admin pages for masters and services per master; the admin calendar filtered by master.
   Booking channels keep working unchanged on the first master.
2. Client booking in the bot and the Mini App with both orders and "any master"; the master on
   every client surface and in client notifications.
3. Team in Telegram: (1) roles, team members, invitation links, and the Team admin pages (built);
   (2) the team workspace in the bot by rights, with permission checks in the appointment,
   proposal, penalty, messaging and working-hours services (built); (3) the team in the Mini
   App (built); (4) routing of requests and booking notifications to the people whose rights cover
   them (built).
4. Owner overview: admin day view with a column per master, moving bookings between masters,
   reports by master, the Mini App owner view with a master filter (built).
5. Pilot with one salon.

The owner, of a salon or a solo master, also runs the business from the Mini App (user,
2026-12-11 and 2026-12-15): a Salon tab with masters, services, clients, finance, and booking
and bot settings (built 2026-12-15); see `MINI_APP_PLAN.md` > Phases (owner side).

## Built So Far

Phase 1, 2026-12-11 (`tests/test_salon_masters.py`):

- Models: `BookingResource.description`, `schedule.MasterService`, the two booking settings
  (migration `schedule.0006`).
- Services `create_master`, `update_master` (the first master stays on; no switching off with
  bookings ahead), `set_master_service_terms`; selectors `master_service_terms`,
  `masters_for_services`, `master_service_rows`, `master_in_partners`.
- Admin: the Masters page (`/partner/calendar/masters/`) and a page per master with the services
  table; a Masters link in every workspace menu; the calendar's resource selector is labelled
  Master.
- Slot search for a chosen master and for "any master" moved to phase 2 with the client flows.

Phase 2, 2026-12-11 (part 1):

- Engine (`appointments.client_booking`): `build_booking_summary`, dates, months, and slots take a
  master (`booking_resource`) or `any_master`; a master's own price and duration flow into the
  appointment lines without the "changed by the master" marker (`AppointmentServiceItemInput`
  `standard_price_amount` / `standard_duration_minutes`); "any master" offers each start time
  once with the first suitable master in the salon's order (a normal fit by a later master wins
  over a near-fit); `booking_masters_for_services`; `resolve_booking_master` refuses another
  partner's or a switched-off master.
- App API: `/me` `partner.has_several_masters`; catalog lists masters, the booking order, and
  "any master", and filters by `master`; `/client/booking/masters`; `master` (`<id>`, `any`, or
  empty) on dates and slots, `master_id` on summary and booking; slots and appointments carry
  the master's name.
- Mini App: the master step in both orders with "Any free master" (master names on times),
  the master on the confirmation ticket, the next visit, and the booking lists in a salon.
- Admin: Bot > Booking gets the booking order and "Offer any free master".

Phase 2, 2026-12-11 (part 2, the Telegram bot; `tests/test_salon_masters.py` `test_bot_*`):

- The bot follows the salon's booking order. Service first: after the summary, "Choose time" asks
  for the master (each with their total for the chosen services, "Any free master" first when
  offered) and then shows that master's dates. Master first: `/book`, the menu's Book button,
  and a broadcast's booking button open the master list; the catalog then shows only that
  master's categories and services, and the summary shows their prices.
- The chosen master sits above the summary, the categories (master first), and the dates, with a
  "Change master" button. Changing the services in service-first order forgets the master (they
  may not do the new set); a master who does not do the chosen services is not listed, and a
  stale button for one shows the list again. In master-first order a newly chosen master keeps
  the services if they do them all, else the services start over; "Start over" forgets both.
- With "Any free master" each time button names its master. After a time is picked, the concrete
  master travels in the callbacks (`bk:final|comment|uncomment|create:<time>:<source>:<master>`,
  a 12-character id prefix), so the confirmation, a comment or phone typed in between, and the
  booking all use the master shown on the time. The confirmation and the "booked" message name
  the master in a salon.
- A solo master (one working master) sees exactly the old flow: no master step and 4-part
  callbacks.

Phase 2, 2026-12-11 (part 3, messages; done):

- Every scheduled notification about one booking, to the client or to the owner, ends with the
  master line in a salon (`bot.delivery._with_master_line`, one hook, so partner-edited texts
  need no new placeholder); the owner's morning digest adds the master to each line.
- The bot's booking lists and booking details name the master; the "booked" message ends with the
  master line.
- The line is the editable content key `appointment.master_line` ("Майстер: {master_name}"), so a
  barbershop can say "Барбер". The bot's booking steps use it too.
- A solo master's messages are unchanged.

Phase 3, 2026-12-11 (part 1, team and roles; `tests/test_team.py`):

- New app `team`: `Role` and `TeamMember` (migration `team.0001`), the rights catalog and presets
  (`team.permissions`), access checks (`team.access`), and services for roles, members and
  invitations (`team.services`).
- Admin: the Team page (`/partner/team/`) with people and roles, a page per person (role, own
  calendar, invitation link, disconnect Telegram, switch off), and a page per role with the
  rights; a Team link in every workspace menu; a master's page shows who works on that calendar.
- Bot: `/start team_…` links the person's Telegram (`team.joined`, `team.invite_invalid`, system
  texts); the owner's own Telegram cannot join as a member.

Phase 3, 2026-12-11 (part 2, the team in the bot; `tests/test_team_workspace.py`):

- The bot finds staff with `bot.selectors.staff_contact_for_user` (the owner, else an active
  member who joined); a member who joined gets the workspace right after the invitation.
- The workspace counts and lists only the calendars the role may see; a booking of another
  calendar reads as not found; the booking card shows request, status, change, penalty, note
  and message buttons only when the role allows them; the bot language button needs the salon
  settings right; the Mini App button for members came with part 3.
- Services refuse what the role does not allow, whatever the channel: requests, status changes,
  notes, proposals and direct changes, penalties, client messages, resent reminders, working
  hours and blocked time (shared weekly templates need the right for every master), conflict
  decisions. The bot answers a refused action like an invalid one.

Phase 3, 2026-12-11 (part 3, the team in the Mini App; `tests/test_team_app.py`):

- A member who joined signs in to the Mini App with the master role (never as a client); `/me`
  returns their role and rights and the calendars they may open.
- Lists, counts, booking cards, proposals and conflicts follow the role as in the bot; the
  calendar and schedule writes take a `master` (own calendar by default); a calendar opened
  with the hours right only shows no bookings.
- The app shows a strip of masters above the calendar (several calendars), hides tabs the role
  cannot use, and hides adding or editing hours on calendars the role cannot change. The owner
  gets the same strip, so the owner's Mini App now shows every master's calendar.

Phase 3, 2026-12-11 (part 4, who is notified; `tests/test_team_routing.py`):

- The owner keeps every master notification, as before (the copy the user chose). A team member
  who joined gets a copy when their role covers the booking: requests and stale-request
  reminders with the requests right; bookings made, cancelled or moved by clients and proposal
  answers with the bookings right (moves: the manage right); failed client deliveries with the
  messaging right; penalty notices with the penalty right.
- A reminder before a booking goes to that booking's own master when they joined; the owner gets
  reminders only for calendars without a joined master.
- The morning digest goes to the owner (everything) and to each member who may see bookings,
  with only their calendars; an empty member digest is not sent.
- Copies are checked again when sent: a role changed in between is respected. A member's failed
  copy is not shown to the owner as a delivery problem and does not mark the owner's contact.
- Client messages to the master (conversations) went to the owner only until 2026-12-15; since
  then team members whose `bookings.message` covers the client get a copy too (see below).

Phase 4, 2026-12-15 (the owner's overview; `tests/test_salon_owner.py`):

- Salon day (`/partner/calendar/day/`, `schedule.selectors.salon_day_for_partner`): one day with a
  column per active master, their working hours, blocked time and bookings on one time grid
  (09:00–20:00, wider when hours or bookings fall outside). A booking opens its card in the
  calendar. The calendar shows a Salon day tab when the salon has several masters.
- Moving a booking to another master (`appointments.master_moves`): from the booking card in the
  admin calendar, for a future requested or confirmed booking. The time, services, price and
  duration stay; the new master must do every service, work at that time (with the usual
  near-fit tolerance) and be free (no confirmed overlap, no blocked time); a pending proposal must
  be cancelled first. The person needs the bookings manage right on both calendars. Audit event
  `appointment.master_changed`. The client gets `appointment.master_changed` (with the master
  line), the new master (when joined) gets `master.appointment_assigned`, the reminder before the
  booking goes to the new master; the owner gets no handover notice. Same day: the move is in
  the bot (booking card, a list of masters, then a confirmation) and the Mini App (card button,
  `GET …/move-masters`, `POST …/move-master`); all three channels list masters through
  `master_move_options` (services, the person's rights on that calendar, free time), so a choice
  offered anywhere passes the service unless something changed meanwhile. The Mini App card
  also names the booking's master in a salon.
- Conversations (2026-12-15): a client's message also reaches each team member who may write
  to that client (`team.routing.message_recipients`, `master_client_message` notification copies,
  migration `notifications.0018`); they answer from the bot or the Mini App.
- Finance by master (`finance.selectors.finance_report_by_master`): in a salon, the finance
  report adds a table per master: completed visits and their services, no-shows, upcoming
  confirmed bookings and their expected services. Penalties and expenses stay salon-wide.
- Mini App: the lists (requests, today, tomorrow, upcoming) name each booking's master in a
  salon and take a master filter (a strip with "All masters"); the calendar strip came with
  phase 3 part 3.

## Not In Scope Yet

Branches (several addresses), master photos, payroll or commissions, per-master booking rules
(own confirmation mode or horizons), clients choosing several masters in one visit.

## Documents To Update While Building

`PRODUCT_REQUIREMENTS.md` (salon behavior per phase), `SCHEMA_DRAFT.md`, `ARCHITECTURE_DECISIONS.md`
> Channel Parity, `RUNBOOK_DRAFT.md` (admin pages, invitation links), `MINI_APP_PLAN.md` (master
choice and filters), `DECISION_LOG.md`, `OPEN_QUESTIONS.md`, `CLAUDE.md`.
