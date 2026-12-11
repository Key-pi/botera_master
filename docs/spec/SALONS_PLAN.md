# Salons Plan (several masters under one partner)

Status: approved direction, 2026-12-11 (user: "можешь приступать к салонам", and the four
answers recorded in `docs/discovery/DECISION_LOG.md`). Built so far: phases 1 and 2 (see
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
  for permission checks. Each master therefore gets a platform user without admin access
  (`is_staff` false, no owner group), created when the master is added, and linked to the
  master's Telegram account through a signed invitation link (the same mechanism as today's
  master link). Services check that such a user acts only on appointments of their own master.

## Data Model (proposed)

| Change | Notes |
| --- | --- |
| `BookingResource`: new `description` (built; short, shown to clients); `user` (the master's platform user, phase 3); `photo` later | sort order and active already exist; `type` stays as it is |
| new `schedule.MasterService` (built) | `partner`, `booking_resource`, `service`, `is_offered`, `price_amount` and `duration_minutes` (empty: the service's own); unique per (`booking_resource`, `service`). Rows are exceptions: without a row a master performs the service at catalog terms, so a new service or master needs no setup |
| `PartnerScheduleSettings`: `booking_flow` (`service_first` / `master_first`), `offer_any_master` | built with defaults that keep today's flow; edited and used from phase 2 |
| `PartnerNotificationSettings`: `requests_handled_by` (`master` / `admins` / `master_and_admins`) | who gets new requests and booking notifications and may confirm or decline; the owner can always act in admin |
| `PartnerTelegramContact.role` gains `master`, with a `booking_resource` link | a master's contact sees and acts on that master's calendar only; `owner_master` and `admin_recipient` see every master |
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
3. Masters in Telegram: invitation links, master users, master-scoped workspace in the bot and the
   Mini App, permission checks in the appointment and schedule services, `requests_handled_by`
   routing of notifications and confirmations.
4. Owner overview: admin day view with a column per master, moving bookings between masters,
   reports by master, the Mini App owner view with a master filter.
5. Pilot with one salon.

The owner, of a salon or a solo master, will also run the business from the Mini App (user,
2026-12-11): masters, services, settings, clients, and finance, not only in the web admin. It is
planned in `MINI_APP_PLAN.md` > Phases (owner side) after the bot's master step; its scope is an
open question in `OPEN_QUESTIONS.md`.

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

## Not In Scope Yet

Branches (several addresses), master photos, payroll or commissions, per-master booking rules
(own confirmation mode or horizons), clients choosing several masters in one visit.

## Documents To Update While Building

`PRODUCT_REQUIREMENTS.md` (salon behavior per phase), `SCHEMA_DRAFT.md`, `ARCHITECTURE_DECISIONS.md`
> Channel Parity, `RUNBOOK_DRAFT.md` (admin pages, invitation links), `MINI_APP_PLAN.md` (master
choice and filters), `DECISION_LOG.md`, `OPEN_QUESTIONS.md`, `CLAUDE.md`.
