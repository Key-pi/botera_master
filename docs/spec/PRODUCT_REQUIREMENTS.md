# BoteraMaster Product Requirements

Status: finalized MVP product requirements on 2026-08-20, extended with approved behavior through
the Pilot Wiring and Pilot Acceptance milestones, the 2026-12-10 gap closure, the Mini App, and
salons phases 1 to 4 (2026-12-11 to 2026-12-15). Last checked against the implementation on
2026-12-15.

This document describes product requirements for the BoteraMaster MVP. It is based on `docs/spec/MVP_SPEC_OVERVIEW.md`. It is not an implementation plan and does not choose a final technical architecture.

Requirements that the implemented MVP does not fully meet yet are listed in
`docs/spec/IMPLEMENTATION_PLAN.md` > Known Gaps After Pilot Acceptance. They remain requirements;
the list only records the current state.

## Product Summary

BoteraMaster is a Telegram-first scheduling, client-management, communication, notification, and broadcast service for solo beauty masters.

The first MVP user is a solo appointment-based beauty master without a team. In user-facing language this person is a master. In platform/back-office/internal language the same tenant boundary is called a partner.

Each partner has their own Telegram bot. The partner provides a bot token, and BoteraMaster operates the bot. The partner does not manage servers, hosting, workers, deployment, or bot runtime.

BoteraMaster belongs to the broader Botera ecosystem idea. Future cross-product promotions, bonuses, and partner programs are out of scope for this MVP.

## MVP Goals

- Let a solo beauty master accept and manage client bookings through their own Telegram bot.
- Give clients a predictable bot flow for booking, cancellation, rescheduling, profile management, and contact with the master.
- Give partners control over their own services, schedule, clients, appointments, bot texts, buttons, language, reminders, cancellation rules, and broadcasts.
- Keep partner data isolated: partners only see their own data; superuser can see platform-wide data.
- Provide reliable reminder and notification behavior, including failure visibility.
- Support Ukrainian, Russian, and English from MVP, with Ukrainian as default.

## MVP Non-Goals

- Studios or multi-master organizations (salons). Planned after the MVP since 2026-12-11 in
  `SALONS_PLAN.md`; until its phases ship, a partner has one master.
- Employee roles or granular partner-side permissions.
- Online payments.
- Manual prepayment by requisites.
- Reviews.
- Loyalty.
- Google Calendar sync.
- Self-service client data deletion through bot.
- Data export.
- Repeat previous service.
- Advanced no-show consequences beyond MVP penalties, such as prepayment requirements.
- Cross-product Botera partner program, bonuses, and promotions.

## Users And Roles

### Client

A Telegram user who interacts with a partner's bot to book and manage visits.

Client can:

- Open the partner bot.
- Select language.
- Enter or edit profile data.
- Book one or more services.
- View future appointments.
- Cancel appointments according to partner cancellation rules.
- Reschedule appointments.
- View full visit/appointment history.
- Contact the master through the bot.
- Unsubscribe from marketing broadcasts while still receiving service notifications.

### Partner / Master

The solo master who owns a partner area in BoteraMaster.

Partner can:

- Manage own bot token.
- Manage services, prices, and durations.
- Manage schedule, working time, days off, and blocked time.
- Manage appointments.
- Manage clients.
- Configure bot texts, button labels, languages, reminders, quiet hours, required booking fields, cancellation rules, and penalties.
- Send client broadcasts.
- View partner-scoped audit logs.
- See failed reminders and act on them.

In MVP, the partner role is a single owner/master role. The owner/master can manage all partner-scoped data and settings, including services, prices, calendar, appointments, clients, penalties, broadcasts, bot texts/buttons, reminders, quiet hours, required fields, and bot token.

### Superuser / Platform Admin

Platform operator with access across all partners.

Superuser can:

- Connect and manage partners.
- See platform-wide data and logs.
- Investigate support/incidents, including client-master conversations when required.
- Manage global settings that affect platform behavior or multiple partners.
- Technically access partner private notes if needed, but this is treated as operationally sensitive and should not be used casually.

## Functional Requirements

### Partner And Bot Setup

- MVP partner onboarding is controlled by superuser.
- Public/self-service partner registration is not part of MVP.
- Superuser creates the partner record.
- Superuser creates the partner admin account and gives the partner login/password.
- Partner must complete minimum setup before the bot is considered ready for clients.
- Minimum setup before bot launch: bot token, language, timezone, at least one service category/service, at least one availability window, and booking confirmation mode.
- Most other settings may use defaults at first launch, including texts/buttons, reminders, quiet hours, cancellation deadline, penalties off, and basic required fields.
- Setup should have a draft/setup-required state so the bot does not run for clients before required setup is complete.
- Partner admin should include an onboarding checklist/setup guide with the minimum launch steps: add bot token, choose language/timezone, create at least one category/service, open at least one availability window, choose booking confirmation mode, check bot connection, and launch bot.
- While setup is incomplete, client booking/profile flows must not be available.
- If a client opens an incomplete partner bot, the bot may answer with a short system-only localized "bot is being configured / soon available" message instead of silently doing nothing.
- After the minimum checklist is complete, the partner can launch their bot without a final superuser approval step.
- Superuser can still suspend a partner/bot if needed.
- If an already launched partner later removes all services or availability windows, the bot may remain active but should show clients a proper "no services" or "no available slots" state.
- Superuser admin should include a view or filters for new/setup-required partners, including what setup steps are missing.
- Each partner must have one primary Telegram bot in MVP.
- Bot configuration should be split conceptually into Bot Instance and Bot Settings.
- Bot Instance represents the technical Telegram bot connection/runtime identity: token, operational status, runtime eligibility, last error, and runtime health.
- Bot Settings represent partner-controlled behavior/content: languages, texts, buttons, reminders, quiet hours, booking rules, required fields, cancellation rules, and penalties.
- Partner bot/settings configuration is admin-only in MVP; partners do not configure these settings through the Telegram bot.
- Admin UX should expose one main `Bot` section with tabs: Instance, Settings, Content, Notifications, Booking, and Penalties.
- Partner may enter or replace their own bot token.
- Partner can switch their own bot between `active` and `paused`.
- Outbound Telegram delivery (reminders, service notifications, morning digests, broadcasts, and client-master messages) runs only while both the partner and its bot are `active`. While the bot is `paused`, `suspended`, or in `error`, or the partner is suspended or archived, queued work stays queued and is sent after both are active again. Work that became obsolete meanwhile is skipped by the normal rules (for example a reminder for an appointment that already started, or a morning digest more than 12 hours late).
- `suspended` is superuser-only and cannot be set or cleared by the partner.
- After saving, the full token must not be shown back to the partner.
- The UI should show safe bot connection status, such as `active`, `paused`, `suspended`, or `error`.
- Partner should see bot health/status in admin, including operational status, last startup/runtime error when present, and last successful polling/activity timestamp when available.
- When partner replaces a bot token, the old bot runtime should stop and the new bot configuration should reconnect/start according to bot status and validation result.
- If a bot token is obviously invalid by format/required validation at save time, saving should be blocked with an error.
- If a bot token passes save-time validation but Telegram/runtime later refuses startup, bot status should become `error`, partner should see the problem in admin, and superuser should be notified or be able to see the problem in platform diagnostics.
- When bot status is `error`, partner can use an admin action such as "Check connection" / "Retry check" to revalidate the token/configuration and see the current error without necessarily changing the token.
- If the token/configuration is fixed, saving the corrected token/settings and/or retrying the connection check should update the visible bot health.
- In MVP, because the runner is simple and does not hot-reload, a successful check may still require runner restart/redeploy before live polling actually changes.
- Multiple bots per partner are not baseline MVP and may be treated as custom/paid future work.

### Bot Runtime

- MVP bot delivery channel is Telegram polling.
- Runtime must only start bots that are eligible to run, such as active bot, active partner, valid token, and polling mode.
- TableOS active bot config loading is a relevant reference: validate active partner, polling mode, decryptable/usable token, and duplicate token safety before startup.
- MVP runtime uses a simple TableOS-like bot runner: one runner process/command loads eligible active bots at startup and runs polling for them.
- In MVP, bot token/status changes are applied to runtime through runner restart/redeploy rather than hot reload.
- Hot reload or periodic config reload can be added later if operational pain justifies it.

### Background Jobs

- Background jobs are foundational for MVP.
- Client reminders, master reminders, morning digest, stale `requested` reminders, broadcasts, and failed-reminder retries should be processed outside bot handler flow.
- Background jobs that belong to a partner must operate inside that partner scope.
- System-level jobs may operate globally but must still preserve partner boundaries when touching partner data.
- Reminder sending must be idempotent: a retry of the same job must not send the same reminder twice.
- A reminder can be sent again only as an explicit failed-send retry or when the master presses a resend action.
- Failed reminder delivery uses 3 delivery attempts in total (the first send plus 2 automatic retries) before notifying the partner.
- Automatic reminder retries wait 1 minute after the first failure and 5 minutes after the second.
- If Telegram reports that the client blocked the partner bot, the failure is terminal: do not retry, mark the client unavailable for this partner bot, and keep their profile/history.
- Client business event notifications are required for appointment created/confirmed, appointment change proposed, change accepted/declined/expired, appointment cancelled, appointment completed, no-show marked, and penalty created/paid/waived.
- If a client business event notification cannot be delivered because the client blocked the bot, the event is logged, the client is marked unavailable for this partner bot, and the master sees a delivery failed marker/notification where action is useful.
- For manual clients without Telegram identity, Telegram notifications are not created; partner admin should clearly show that there is no Telegram connection for that client.
- For failed appointment change proposal delivery, the master should have a manual "notify/resend" action.
- Implemented resend paths: an exhausted client reminder or appointment proposal sends the master a Telegram alert with retry, write to client, and view client buttons (the proposal alert has its own editable text, `master.proposal_delivery_failed`). Any partner-visible failed notification also has a **Resend** button in the dashboard's failed-notification list, a bulk resend action in the notification admin, and "Send again" in the Mini App (the home list and the booking card, 2026-12-15). A resend queues the same notification again (audit event `notification.resend_requested`); it waits while the partner or bot is stopped, and obsolete notifications are skipped instead of sent late.
- Client appointment reminders are scheduled only when an appointment becomes `confirmed`.
- Pending reminders for an appointment become stale/invalid when the appointment is rescheduled, cancelled, completed, or marked `no_show`.
- Broadcast sending should be queued and paced per partner bot.
- MVP broadcast pacing direction: no faster than one message every 0.5 seconds per bot, with backoff when Telegram returns `429`.
- Large broadcasts may take a long time to complete, and the partner should see visible progress/status counters while sending continues.
- If broadcast sending is interrupted by a worker crash/restart, it should resume from unsent recipients without duplicate sends for recipients already recorded as completed.

### Partner-Scoped Admin

- Partner must see only their own data area.
- Superuser must be able to see all partners and all relevant platform data.
- Partner-editable settings are settings that affect only that partner.
- Global settings that affect root application behavior or multiple partners are superuser-only.
- Partner-owned records should be scoped by partner as a foundational rule, conceptually similar to TableOS partner-bound data patterns.
- Partner-scoped admin must filter data by partner and must prevent creating/changing/deleting records under another partner.
- Suspended partners may access admin only for limited purposes such as viewing data, payment/recovery, or fixing the suspension reason. New client-facing bot actions should be unavailable while suspended.
- While a partner is suspended, its owner's admin is view-only: model add/change/delete permissions, the partner web surfaces (calendar, conflicts, Bot workspace), and owner services refuse changes with a business-friendly message. A superuser can still change the partner's data.
- MVP partner admin main navigation should include Dashboard, Calendar, Appointments, Clients, Catalog, Broadcasts, Finance, Bot, and Activity Log.
- Partner admin default landing screen should be an operational dashboard, not a marketing-style or analytics-heavy page.
- Dashboard should prioritize today's and tomorrow's calendar/appointments, pending `requested` appointments, failed reminders/notifications, active conflicts or problems, and compact basic stats/revenue.
- Calendar should be the primary day-to-day working screen for the master because availability and appointments are the product's core operational surface.
- Appointments list remains important as a searchable/filterable operational list, but it is secondary to Calendar as the default working surface.
- Appointment list MVP filters should stay limited to practical operational filters: date/period, status, client search, service/category, penalty presence/unpaid penalty, and requested/near-fit markers.
- MVP income report should be simple day/week/month reporting with service revenue, penalties as a separate combined line, and total.
- MVP reporting should also show expected revenue from future `confirmed` appointments separately from actual revenue.
- Actual revenue is calculated from `completed` appointments using the current appointment state. Since 2026-12-11 penalty money counts as actual revenue on the partner-local date it was marked paid, whether it was paid through an appointment or directly, and even if that appointment is cancelled later: the money was received.
- Expected revenue is calculated from future `confirmed` appointments and includes only penalties already applied to those appointments, not all unpaid client penalties.
- If a `completed` appointment is corrected and its amount changes, reports recalculate from the appointment's current corrected state.
- Reports must use the partner's timezone for day/week/month boundaries.
- MVP reporting should let the partner add simple expense records with amount, date, and description/reason.
- Expense categories are not required in MVP; partner can search/filter by description/title later if needed.
- Expenses are partner-only data and must not be shown to clients.
- Expenses can be edited or deleted by the partner, and these changes must be audit logged.
- Partner client card should show client data, future appointments, appointment history, unpaid penalties, visit count, and total amount spent with this partner.
- Partner Activity Log should exist as a standalone screen, while appointment and client cards may also show short related local history.
- Implemented (2026-12-10): the admin appointment card shows the last ten Activity Log entries about the appointment, its proposals, and its penalties; the client card shows them for the client, the client's appointments, and the client's penalties. Both link to the full Activity Log. The Mini App booking and client cards show the same lines (2026-12-15); a team member sees only bookings on its calendars and penalty lines only with the penalties right.
- Implemented (2026-12-10): partner owners can create a client without Telegram from the client list (**Add client without Telegram**), not only while creating a manual appointment.
- Superuser admin in MVP can remain Django-admin-like/pragmatic rather than a polished separate product dashboard, with dedicated operational views/filters for health, setup-required partners, and problems/incidents.

### Services

- Partner can create, edit, disable/archive, and view services.
- Partner can create, edit, disable/archive, sort, and view service categories.
- A service category has at least name, optional description, sort order, and active/inactive state.
- A service has at least name, category, optional short description, price, duration, sort order, and active/inactive state.
- Services are fully partner-defined; BoteraMaster does not provide a shared/global service catalog for masters.
- Service price may be `0.00`, for example for a free consultation.
- Service categories need partner-controlled sort order for client-facing display.
- Services need partner-controlled sort order for client-facing display.
- If a service category is inactive, services inside it are hidden from client booking flow.
- Client-facing service lists in the bot must be paginated when they grow large.
- Existing appointments keep the service price and duration captured at booking time.
- Service price/duration changes affect only new appointments.
- Inactive services are hidden from client booking flow.
- Existing appointments and history that reference inactive services remain visible.
- Photo, buffer/pause after service, and calendar color are outside the minimum service fields for now.

### Schedule And Availability

- Partner can configure availability, days off/unavailable dates, blocked time, timezone, and booking slot step.
- Booking availability must respect total selected service duration, availability windows, blocked time, and existing appointments.
- Schedule UX must handle partners with irregular availability, including masters who work in this field as a second job and may open only specific free days/hours.
- Main calendar view defaults to week view.
- Calendar should support switching between day, week, and month views.
- The primary MVP calendar workflow should let the partner open a calendar and mark/draw available windows directly.
- Partner can create an availability window by selecting a time range with mouse/touch.
- Partner can also create an availability window through quick manual input: date, start time, end time.
- From the calendar, partner should also be able to create blocked/unavailable time and manual appointments through the same select/range workflow.
- Calendar selection should let the partner choose what they are creating: availability window, blocked time, or manual appointment.
- Implemented range selection: day and week views show a 30-minute time strip (06:00–23:00) under each day, colored by availability, blocked time, and appointments. Dragging across it with a mouse, finger, or pen (or tapping/pressing Enter on the first and the last cell) opens the quick-create form with that date and range filled in; the partner then chooses availability, blocked time, or a manual appointment. Past cells are disabled. The month view keeps the date/time form only.
- A future availability window can be edited (start and end) or deleted by the partner owner in admin. If the change leaves confirmed appointments outside availability, the form lists them and asks for confirmation; after saving, those appointments stay as they are and appear in the schedule conflict list. A window that already started is read-only and cannot be deleted. Each edit and deletion is audited.
- Availability windows, blocked time, appointments, conflicts, and near-fit/request markers should be visually distinguishable by type, such as color/treatment/label.
- Clicking an existing appointment in the calendar should open a detail panel or modal with key actions: edit, propose reschedule, cancel, mark completed, mark no-show, and message client.
- Calendar should support quick copy actions such as copy day and copy week in addition to saved availability templates.
- Calendar admin should be usable on mobile with adapted interactions, while dense schedule editing may remain more comfortable on desktop/tablet in MVP.
- Clients see bookable slots only inside partner-created availability windows.
- Partners should be able to save availability templates and reuse/apply them later.
- More than one availability template per partner should be supported in MVP.
- Partner can apply an availability template to a future week or date range.
- Since 2026-12-11 (user answer "да"): applying a template and copying a day or a week add only
  the working hours the calendar does not have yet. Hours already open (by hand, from another
  template, or from an earlier copy) are not added twice; a template window that partly overlaps
  them adds only the rest. Applying a template from today skips today's hours that already began
  instead of refusing the whole application.
- Applying a template should preview conflicts with existing confirmed appointments instead of silently applying a conflicting change.
- A repeatable weekly base schedule can be represented as a reusable template rather than being the only scheduling mode.
- Booking horizon must be partner-configurable so partners can decide how far ahead clients may book.
- Near-fit tolerance is part of MVP and is partner-configurable.
- Default near-fit tolerance is 10 minutes.
- Near-fit tolerance applies only when the appointment exceeds the end of an availability window by the allowed tolerance.
- Near-fit tolerance does not allow overlap with blocked time or another `confirmed` appointment in MVP.
- Partner can block/unavailable time inside an available window, such as a personal break or one-off unavailable interval.
- Blocked/unavailable time can be created similarly to availability windows by selecting a time range and choosing a blocked/unavailable type.
- Blocked/unavailable reason text is optional.
- If schedule changes create conflicts with existing appointments, the system must not silently move or invalidate them.
- Conflict list shows client, service, current/old appointment time, conflict reason/problem, and available actions.
- Available conflict actions: leave as is, propose reschedule, cancel, or message client.
- Partner can send concrete alternative slots to clients.
- Implemented rule for master time proposals, the same in admin, the Telegram master workspace, and the Mini App (2026-12-10): a request (even one whose time passed) or a future confirmed appointment of a client the bot can reach may get new times; every proposed time must be in the future, differ from the current time, and not overlap another confirmed appointment. It may lie outside availability. A time that lands on a near-fit slot is marked near-fit. The Telegram flow still lists free slots as a convenience.
- If proposed slots do not fit, client can choose another available slot or cancel.
- Bulk actions for schedule conflicts are part of MVP.
- From active conflicts, the partner can ask selected Telegram-linked clients to choose another
  time. The current appointment stays `confirmed` until the client completes the existing
  reschedule flow; manual clients without a Telegram connection are reported and skipped.
- A repeated request for the same conflict facts must not create duplicate notifications. A queued
  request becomes stale if the conflict disappears or its relevant schedule facts change before
  delivery.
- `Leave as is` keeps the appointment unchanged and moves the current conflict out of active review; the decision can be reopened.
- Active conflict indicators return when conflict-relevant schedule or appointment facts change after `leave as is`.
- Active and `kept as is` conflict lists support bulk keep/reopen decisions.
- A convenient calendar-like admin experience for weekly/monthly planning is desired.

### Booking Flow

- Client opens partner bot and chooses booking.
- Client selects a service category first, then selects one or more services, then selects date and available time.
- Multiple services may be included in one appointment in MVP.
- Selected services may come from different service categories.
- Service order inside one appointment is not business-significant in MVP; selected service prices and durations are summed.
- There is no hard service-count limit per appointment in MVP, but practical UI/message limits and availability duration still apply.
- Service selection in the client booking flow should use a multi-select/checkbox-like UX.
- Service selection screen needs actions: done, clear selection, and back.
- If the client goes back from summary/service selection, the current service selection is reset.
- Unfinished booking selections are not restored later in MVP; when the client starts booking again after abandoning the flow, they start from scratch.
- Before selecting a time, client sees a booking summary with selected services, total duration, and total amount; categories do not need to be shown in the summary.
- From the booking summary, the client can remove selected services before choosing a time.
- If a selected service becomes inactive or changes while the client is still in the booking flow, the bot must revalidate the selection and ask the client to review/reselect before proceeding.
- After summary, client selects a date first, then a time slot for that date.
- Date selection uses a hybrid Telegram UX: show the nearest available dates as a list, plus an action to choose a month for farther booking.
- The nearest available dates list shows 7 dates at a time and has a "next dates" action.
- Month selection shows only dates with available slots; unavailable dates do not need to be shown.
- If the selected date has no slots for the selected services, show a no-slots message and actions: choose another date, write to master, or change services.
- Time slots for a day are paginated when there are many slots, roughly 8-10 slots per page.
- Near-fit slots are shown in the same slot list as normal slots, with a marker that master confirmation is required.
- Selecting a slot does not create an appointment immediately.
- After selecting a slot, client sees a final confirmation summary with selected services, date/time, duration, total amount, and relevant markers such as near-fit or penalties.
- The appointment is created only after the client explicitly confirms the final summary.
- Client booking comment is optional and must not block booking when empty.
- At final confirmation, the system re-checks slot availability before creating the appointment.
- If the slot became unavailable during final confirmation, bot shows that the slot is no longer available and returns the client to time selection.
- Bot requests missing required client data.
- Required booking fields are configurable per partner.
- If partner marks a field such as phone as required, booking must stop and ask the client to fill that field before continuing.
- If partner uses manual confirmation, booking starts as `requested`.
- If partner uses auto-confirmation, booking starts as `confirmed`.
- If auto-confirmation creates a `confirmed` appointment, client immediately receives a booking confirmed message, and the master receives a notification about the new confirmed appointment.
- If manual confirmation creates a `requested` appointment, client receives a message that the request was sent and is waiting for master confirmation.
- For a `requested` appointment, the master receives a booking request with inline actions: confirm, decline/cancel, or propose another time.
- After creating a `requested` appointment, client should immediately have an action to cancel the request.
- When master confirms a `requested` appointment, appointment becomes `confirmed`, client receives a confirmed message, and reminders are created.
- When master declines/cancels a `requested` appointment, client-facing reason is optional.
- When master proposes another time for a `requested` appointment, master may propose multiple alternative slots.
- The MVP Telegram master flow allows up to five alternatives in one proposal; proposal storage remains capable of supporting more options in future adapters.
- When master proposes alternative slots for a `requested` appointment, the original appointment remains `requested` until the client chooses a slot, cancels the request, or the proposal expires.
- Stale-request reminders pause while a requested-alternatives proposal is pending and resume on the next sequence if the client declines it or the master cancels it.
- If the client chooses one of the master-proposed slots, the system re-checks availability, then the appointment becomes `confirmed` and reminders are created.
- If none of the proposed slots works for the client, the client may choose another available time; that choice follows the partner's normal auto-confirm/manual-confirm mode.
- Choosing another time supersedes the pending master proposal. A normal slot in auto-confirm mode becomes `confirmed` after a lock-protected availability re-check; manual-confirm and near-fit choices remain `requested` and create a fresh actionable master notification.
- Requested appointment alternative proposals expire after 48 hours.
- If a requested appointment alternative proposal expires, the appointment is automatically cancelled and both client and master are notified.
- If client cancels a `requested` appointment, master receives a notification that the request was cancelled by the client.
- Master receives notification for manual booking requests with inline actions.
- Client receives confirmation/cancellation/reschedule information after master action.
- Double booking of accepted appointments must be prevented.
- A slot is available only if the full total duration of selected service(s) fits into an availability window and does not overlap a `confirmed` appointment or blocked time.
- A near-fit slot that exceeds the end of an availability window within partner-configured tolerance may be shown to the client with a "requires master confirmation" marker.
- A near-fit booking always starts as `requested`, even if the partner uses auto-confirmation.
- For near-fit bookings, client-facing text must explain that this slot requires master confirmation.
- `confirmed` appointments block availability.
- Auto-confirmed bookings start as `confirmed` and block availability immediately.
- Manual-confirmation `requested` appointments do not block public availability in MVP.
- Multiple `requested` appointments may exist for the same slot.
- When the partner tries to confirm a `requested` appointment, the system must re-check availability.
- If another appointment already occupies the slot, the partner cannot confirm the request as-is and must choose another action, such as propose reschedule, cancel, or adjust time.

### Appointment Management

- Partner can view today, tomorrow, and upcoming appointments.
- Partner can create an appointment manually.
- Manual appointment creation from Calendar starts with selected time/range first, then the partner chooses or creates the client and selects services.
- If the client is not found during manual appointment creation, the partner can quickly create a manual client inside the modal/panel.
- Manual appointments are `confirmed` by default.
- If a manual appointment is created for a client profile linked to Telegram identity, the client receives a Telegram notification.
- Manual appointments may be created outside availability windows with a warning, but they still must not overlap another `confirmed` appointment.
- Manual appointments may be created for clients without Telegram, using minimal name and/or phone data.
- Manual appointments may use a one-off custom service that is not saved in the partner-defined service list.
- In manual appointments, the master may override selected service price and/or duration only for that appointment.
- If a manual appointment uses overridden price and/or duration for a partner-defined service, the client sees a marker that the value was changed by the master.
- Manual appointments should create or use a partner-scoped client profile even when there is no Telegram identity yet.
- A manual client profile may have name and/or phone without Telegram identity.
- Telegram client reminders are not possible for manual appointments until the client profile is linked to a Telegram identity.
- Master reminders and morning digest still include manual appointments.
- If a Telegram user later appears with the same phone as an existing manual client profile for that partner, the system should suggest linking/merging to the master.
- Linking/merging manual client data to a Telegram client profile should not happen silently; master confirmation is required.
- When linked, previous manual appointment history and visit count should become visible in the partner-scoped client profile.
- Manual clients without phone, for example only name/note, are not auto-linked later.
- Implemented linking: the client card of a Telegram client lists manual clients with the same phone (and the manual client's card lists the Telegram client), and the dashboard's **Needs attention** block names Telegram clients with such a match. **Review and merge** shows what moves; after confirmation the Telegram profile is kept, the manual profile's appointments, penalties, and notes move to it, empty name/phone values are filled from the manual profile, and the manual profile is deleted. Future confirmed appointments then get Telegram reminders. The client gets no separate message about the merge. The merge is audited and cannot be undone.
- Partner can confirm, cancel, complete, reschedule, and mark no-show.
- For a future `confirmed` appointment, the master may propose client-visible changes such as time, service set, price/duration, or client-visible comment, but these changes should require client confirmation before taking effect.
- Master private note may be edited by the master without client confirmation because it is not client-visible. It can be edited from the appointment card and the calendar appointment panel in admin, and from the Telegram master workspace.
- Internal-only changes such as master private note, internal-only status metadata, and internal comments do not require client confirmation.
- When a client-visible appointment change requires confirmation, the current appointment remains unchanged until the client accepts.
- Client receives a "master proposed appointment changes" message with accept and decline actions.
- Implemented change proposals: for a future confirmed appointment of a client the bot can reach, the appointment card and the calendar panel offer **Propose changes** (time, service lines with price and duration, client-visible comment, optional message to the client), and the master's Telegram appointment card offers **Propose service changes** (add catalog services, change a line's price and duration, remove lines, change the comment). The client gets `appointment.change_proposed`, sees the booking now and after the change, and accepts or declines; the master gets `master.client_accepted_change` / `master.client_declined_change`, and an expired offer sends `appointment.change_proposal_expired` and `master.change_proposal_expired`. A new proposal supersedes a pending one; acceptance re-checks overlaps.
- Appointment change proposals expire after 48 hours by default.
- If a client-visible change proposal expires or is declined, the old appointment remains as it was and both sides should be notified where possible.
- If the client cannot be reached through Telegram, such as a manual client without Telegram identity, the master can save the change directly with audit logging; the system should make clear that client confirmation/notification was not possible.
- Implemented direct change: for a future requested or confirmed appointment whose client has no Telegram connection or whose bot is unreachable, the appointment card and the calendar panel offer **Change time or services**. The form edits start time, service lines (catalog or custom, with price and duration overrides), and the client-visible comment, with an optional reason. It warns that the client cannot confirm or be notified, refuses an overlap with another confirmed appointment and a change while a proposal is pending, and keeps an unchanged line's booked snapshot. The change is audited as `appointment.changed_directly` (with the reason) and reminders follow the new time.
- If a future appointment price or duration is changed by the master, the client must see a marker that the value was changed by the master.
- Client can cancel and reschedule appointments from the bot.
- Client can cancel a `requested` appointment before the master responds.
- Appointment history must include all appointment outcomes, including `completed`, `cancelled_by_client`, `cancelled_by_master`, and `no_show`.
- If the master provides a cancellation or reschedule reason, the client sees that reason in the bot.
- MVP does not require a separate private cancellation/reschedule reason hidden from the client.
- A client can see when an appointment is marked `no_show`; it is not only an internal master marker.
- If penalties were applied to an appointment, the client history shows the penalty line and final total.
- For a manual client without Telegram identity, appointment history is visible only to the partner/admin until that client profile is linked to a Telegram identity.
- Final statuses such as `completed`, `no_show`, and cancelled states are not fully immutable in MVP: the master may correct mistakes after finalization.
- Corrections after finalization should be audit logged, and if the correction changes client-visible information, the client should be notified.
- Correction flow must require a master-provided reason for audit.
- Final status correction can change data or move between final statuses.
- Returning a final appointment back to `confirmed` is allowed only through an explicit restore/reopen action for a future appointment, with availability re-check and client notification or confirmation when client-visible changes are involved.
- A correction keeps the required internal audit reason separate from an optional client-visible message. Restoring to `confirmed` sends the client a "booking restored" notice, and correcting to `cancelled_by_client` sends a "status corrected" notice; corrections to other final statuses send the normal status notice. Clients without a Telegram connection receive nothing.
- Past final appointments should not be returned to `confirmed`; if another visit is needed, the partner should create or propose a new appointment.
- Old reminders from before finalization must not be restored automatically. If a future appointment is explicitly restored/reconfirmed, the system creates a fresh reminder schedule.
- If no slots are available for the selected service(s), the bot should show that there are no suitable slots in the searched/nearest period and suggest contacting the master.
- Appointment should store partner, client or manual client snapshot, selected service references, service name snapshots, service price snapshots, service duration snapshots, total service duration snapshot, start time, end time, status, client/request comment, private master note, and total amount.
- For multi-service appointments, stored service snapshots preserve selected services without treating their order as a business rule.
- One-off custom services in manual appointments appear in client history as normal appointment service lines.
- Conceptually, selected partner-defined services and one-off custom services should be represented as appointment service items/lines under the appointment, with snapshots per line, so future discounts, bonuses, reporting, and manual adjustments can extend without rewriting the appointment concept.

Appointment completion/no-show/late-arrival handling:

- MVP does not auto-complete appointments.
- After the appointment time, master manually sets `completed` or `no_show`.
- When master sets `completed`, master can mark applied penalties as paid.
- Setting an appointment to `completed` fixes the appointment as it already exists: services, service snapshots, durations, prices, and final total are not edited as part of completion.
- Payment state for already-applied penalties may be marked separately while completing the appointment.
- When master sets `no_show` and penalties are enabled, the system suggests creating a no-show penalty with the default amount.
- For late-arrival penalty, master manually marks that the client was late, enters minutes and optional reason, and the system suggests the default late-arrival penalty if the lateness is greater than the partner-configured threshold.
- Client receives a notification when master marks an appointment `completed`.
- Client receives a notification when master marks an appointment `no_show`.
- Client receives a notification when a penalty is created.

### Client Personal Area

Client personal area must include:

- Profile/card.
- Editable client data.
- Visit count calculated from appointments/visits.
- Additional free-text field.
- Future appointments.
- Cancellation.
- Rescheduling.
- Full history.
- Contact master through bot-mediated messages.

Client history UX:

- Sort from newest appointments to oldest.
- Show short appointment cards in the list.
- Open full appointment details through a button/action.
- Default page size is 5 history records per page.

Client appointment detail must show:

- Service(s).
- Date/time.
- Status.
- Service price(s).
- Applied penalties.
- Final total.
- Client/request comment.
- Cancellation or reschedule reason when provided.

Master appointment detail must show the client-visible appointment information plus:

- Client phone when available and allowed in partner scope.
- Private master note.

Client actions by appointment status:

- Future `confirmed` appointment: cancel, reschedule, contact master.
- `requested` appointment: cancel request before master response.
- `completed`, `cancelled_by_client`, `cancelled_by_master`, and `no_show`: details only, no appointment-changing actions.

Reschedule flow:

- Master-initiated reschedule should be sent to the client as a proposal, not silently applied.
- When master proposes alternative slots, the existing appointment remains `confirmed` until the client selects a new slot or another final action happens.
- A master proposal may contain multiple concrete alternative slots.
- If proposed alternatives do not fit the client, the client can choose another available slot or cancel.
- Client-initiated reschedule follows the partner's confirmation mode, same as a new booking.
- If the partner uses auto-confirmation, a client-initiated reschedule is auto-confirmed after availability is re-checked.
- If the partner uses manual confirmation, a client-initiated reschedule requires master confirmation.
- Even when a client-initiated reschedule is auto-confirmed, the master receives a notification that the client moved the appointment.
- Master-initiated reschedule proposal lifetime defaults to 48 hours.
- If a master-initiated reschedule proposal expires, the old appointment remains `confirmed`, and the client must request reschedule again if they still want to move it.

Repeat previous service is outside MVP.

### Bot Pagination And Long Lists

Telegram bot flows must not assume that lists fit into one message or one inline keyboard.

Long or entity-based bot outputs should support pagination, including:

- Client appointment history.
- Future appointment lists.
- Service lists.
- Calendar slot lists.
- Conflict lists.
- Broadcast recipient/filter previews.
- Any inline keyboard where buttons are tied to domain entities.

The bot should respect Telegram message length and inline keyboard limits by splitting long text and button lists into pages with navigation controls.

Default pagination UX:

- Use previous/next navigation buttons.
- Show a page indicator, for example `1/4`.
- Use localized button labels through the multilingual content system.

### Client Data

Default client fields:

- Name.
- Phone.
- Language.
- Booking comment.

Automatically captured Telegram identity data may be shown in the client context:

- Telegram identity.
- Telegram username, if available.
- Telegram Premium status, if available.

Telegram bot reachability, such as whether the client blocked a specific partner bot, is partner/bot-scoped and should not be treated as a global Telegram identity field.

Date of birth is not required by default in MVP.

The partner can require a minimal configurable set of fields for booking. If data is missing, the client fills it during booking or in the client personal area.

### Bot-Mediated Messages

- Client can initiate a message to master from the client personal area.
- MVP messages are scoped to `partner + client`.
- MVP messages do not need to be tied to a specific appointment.
- Master receives client messages through a partner-scoped linked master Telegram contact.
- Master replies through the bot, and the client receives the answer from the partner/master bot.
- Partner/master can see conversations with own clients.
- Superuser may access conversations for support and incident investigation.
- If client blocks the bot, master reply failure is shown as "message not delivered" and the client is marked unavailable for this partner bot.
- MVP does not need a separate "close dialog / do not write me" button.
- Marketing unsubscribe is separate from service/manual messages.

Exact moderation/abuse handling and detailed privacy/support policies remain design questions.

### Master Telegram Contact

- Bot token validation identifies the bot only; it does not identify the master's personal Telegram account.
- Master-facing Telegram delivery requires an explicit partner-scoped master contact binding.
- Binding is created through a signed admin/deep link opened in the partner's own bot.
- A normal client `/start` must never grant master-contact privileges.
- MVP can expose one primary master contact, with room to add extra notification recipients later.
- For an already linked active master contact, `/start` opens the master workspace instead of
  creating or opening a partner-scoped client profile.
- The MVP master workspace provides tenant-scoped views for pending booking requests, today's
  appointments, tomorrow's appointments, upcoming appointments, appointment details, and the
  master/bot language choice.
- Pending requests opened from the workspace reuse the same confirm, decline, and propose-time
  actions as actionable master notifications; callbacks never supply or override partner scope.
- Confirmed appointment details expose only currently valid operational actions. Cancellation,
  completion, and no-show require an explicit confirmation click and use the same appointment
  services, audit, reminder invalidation, and client-notification flow as the admin workspace.
- Completion and no-show become available only after the appointment starts. Final-status
  correction is available in admin and, since 2026-12-10, in the workspace: the master chooses the
  new status and must send a reason, which goes to the Activity Log (the same service and audit as
  admin). A correction to completed or no-show, like the ordinary transition, is possible only
  once the appointment has started; a future final appointment can move between the cancelled
  statuses or back to confirmed. Admin also takes an optional message to the client; the
  workspace sends the standard correction notice without one.
- Appointment details show the combined amount of penalties already applied to that appointment.
  The master may explicitly mark all still-active applications as paid through a separate
  confirmation action; completing the appointment alone never marks them paid automatically.
- Appointment details show the appointment-specific private master note when present. A verified
  master may add, replace, or explicitly clear that note in Telegram without client confirmation
  or notification. The note remains master-only and its raw text must not enter audit or technical
  logs.
- When penalties are enabled, a newly marked no-show offers the configured no-show penalty as a
  separate confirmed action. The penalty is never created implicitly by the status transition.
- After a confirmed or completed appointment has started, the workspace offers late-arrival
  recording when penalties are enabled and no late-arrival penalty exists yet. The master enters
  lateness minutes plus an optional note; the existing partner threshold, configured amount,
  duplicate protection, audit, and client-notification flow remain authoritative.
- A linked master can queue a direct message from appointment details when the client has a
  reachable Telegram connection for that partner bot. Message delivery remains asynchronous and
  durable through the existing messaging/notification worker path.
- For a future confirmed appointment with a reachable linked client, the workspace lets the
  master propose up to five freshly validated replacement times. Sending the proposal does not
  move the appointment or reserve a slot: the old confirmed time remains until the client accepts
  one option, and acceptance performs the existing fresh availability/overlap check.
- Manual clients without a Telegram link and currently unreachable bot clients do not receive a
  Telegram reschedule-proposal action (neither "Propose another time" on a request nor a
  reschedule proposal); those appointments remain manageable through admin and through the
  workspace's direct change below.
- Since 2026-12-10 the workspace also offers, when the shared rules allow them: accepting or
  declining a client's reschedule request (also as buttons on the request notification);
  withdrawing the master's pending proposal; changing services, price, duration, and comment
  directly for a client the bot cannot reach (saved at once and audited; time changes stay in
  admin; offered only while no proposal waits); and adding all of the client's unpaid debts to the
  appointment after a confirmation.
- A button acts only on what its message showed. Accept/decline answers that exact client
  request, withdraw removes that exact proposal, a change-draft button belongs to its draft, and
  the debt confirmation applies only the debts it listed. If that changed in the meantime, the
  workspace shows the current state (or the updated debt list) instead of acting.
- Business configuration remains admin-only in MVP. The Telegram workspace is an operational
  surface, not a second settings panel.

### Bot Menus

- Since 2026-12-11 (user: everything in the bot and the app should be configurable in admin):
  each partner sets the client menu (shown with `/start` and in the personal area) and the
  master workspace menu: which buttons appear, in what order, and which buttons share a row (at
  most three). The built-in menus stay until a partner saves their own, and can be restored.
  A menu keeps at least one button besides the app button; hiding every button is refused
  rather than read as a reset. Every label is bot content the partner can edit (Content tab,
  Menu buttons: `menu.client.*`, `menu.master.*`; the app button keeps `profile.open_app` and
  `master.open_app`). The master's list buttons still add their counts after the label.

### Salons (several masters)

Planned in `SALONS_PLAN.md` (2026-12-11). Built so far (phase 1):

- The owner adds masters on the Masters page (name, a short description for clients, order) and
  switches them off; the salon's first master (the partner's existing calendar) always stays on,
  and a master with bookings ahead cannot be switched off.
- Each master performs every catalog service at the catalog price and duration unless the owner
  unticks a service or sets an own price or duration for that master.
- Each master has an own calendar: working hours, blocked time, and bookings added in the admin
  calendar (its Master selector) belong to that master and never overlap within it.
- One product for any business (user, 2026-12-11): a solo master sees no salon step while they
  have one working master.
- In the Mini App a salon's client picks a master (or "any free master" if the salon offers it)
  before or after the services, as set in Bot > Booking (booking order); the client sees the
  master's own price and duration, and the master's name on the booking. With "any free master"
  each free time is offered once and goes to the first free master in the salon's order.
- The Telegram bot follows the same booking order. Service first: the master is chosen after the
  services (each with their total; "Any free master" first when offered), then their dates.
  Master first: booking opens with the masters, and the catalog shows only the chosen master's
  services at their prices. The chosen master is shown above the steps with a "Change master"
  button; changing the services in service-first order asks for the master again. With "any
  free master" each time names its master, and the booking goes to that master. The confirmation
  and the "booked" message name the master. A solo master's bot is unchanged.
- Messages name the master in a salon: every notification about a booking, to the client or to
  the owner, ends with a master line, the owner's morning digest names the master on each line,
  and the bot's booking lists and details show the master. The line is partner content
  (`appointment.master_line`, "Майстер: {master_name}" by default), so a salon can call masters
  differently.
- Team and roles (2026-12-11, user: "что бы можно было назначать, кто что может, роли были"):
  the owner adds people on the Team page, each with a role and optionally an own calendar (a
  master); someone without a calendar, such as a front desk, is allowed. A role is a set of rights
  with checkboxes; bookings, hours, clients and finance rights apply to the own calendar or to
  every master. Every salon starts with the roles Administrator and Master, which the owner can
  change, and can add own roles. A person joins by opening the invitation link in the salon's bot.
  Roles apply in the bot and the Mini App; the web admin stays the owner's. Changes apply at once.
  In the bot a team member gets the same workspace as the owner, limited by the role: lists and
  counts show only the calendars they may see, and a booking shows only the actions they may
  take (confirm or decline, change, penalties, note, message the client). Changing the bot's
  language needs the salon settings right. The Mini App works the same way: a member opens the
  master side with their rights, picks whose calendar to see among the masters they may open
  (the owner sees every master), and sees only the tabs and actions the role allows.
- Who is notified in a salon: the owner keeps getting every work notification (a copy). A team
  member also gets the notifications about bookings their role covers: requests (with the right
  to decide them), bookings made, cancelled or moved by clients, answers to proposals, failed
  deliveries to clients, and penalty notices. Reminders before a booking go to the master who
  does it; the owner gets them only for calendars without a joined master. Each person's
  morning digest lists only what they may see. A client's message goes to the owner and to
  every team member who may write to that client (a master with their own clients: when the
  client booked with them; a role for every master: always); each can answer from the bot's
  reply button or the Mini App.
- Salon day: the admin shows one day with a column per active master (working hours, blocked
  time, bookings) on one time grid; a booking opens its card in the calendar.
- Moving a booking to another master (booking card in the admin, the bot and the Mini App): only a
  future requested or confirmed booking, and only to an active master of the same salon who does
  every service of the booking, works at that time and is free; every channel lists the same
  masters, and a pending proposal is cancelled first. The time, services,
  price and duration stay the same. The person needs the right to manage bookings on both
  calendars. The client is told the booking is now with another master (the message names the
  master); the new master, if joined, is told the booking was handed to them; the reminder
  before the booking goes to the new master. The owner gets no handover notice. The bot and the
  Mini App ask before the move; a master's own card in a salon names the booking's master.
- Finance by master: in a salon, the finance report also shows, per master, completed visits and
  their services, no-shows, and upcoming confirmed bookings with their expected services.
  Penalties and expenses are not split.
- In the Mini App, a salon's lists name each booking's master and can be narrowed to one master.
- The owner (salon or solo master) runs the business from the Mini App too: a tab of the same
  app ("Салон", or "Бізнес" for a solo master) shown to anyone whose role opens a section. Built:
  masters (add, rename, describe, reorder, switch off with the admin's rules, the services each
  master does with an own price or duration, and for the owner an invitation link that adds the
  master to the team with the Master role), the service catalog (categories and services), and
  clients (search, a card with visits, spending, debts, the bookings the role may see and the
  team-only note; edit the name, phone, language and note; add a client without Telegram; mark
  a penalty paid or waive it), and finance (income, expected income, expenses and what is left
  for a day, week or month, by master in a salon; add, change and delete expenses). A master
  with the Master role sees only clients who booked with them, in a Clients tab; a role with
  reports for its own calendar sees only its own visits and income. Settings: confirmation mode,
  booking order and "any free master" (salons), time step, how far ahead, free cancellation,
  near-fit tolerance, required phone; quiet hours, the morning summary, reminders about waiting
  requests; reminders to clients and masters; penalties and their amounts. Each card asks
  before saving.
- Staff create a booking in the Mini App too (a phone call, a walk-in): a master, services at
  that master's price and duration, a date and a time (free times are suggested, any time may
  be typed), an existing client or a new one by name or phone, and a team-only note. As in the
  admin, it is confirmed at once, may not overlap a confirmed booking, and a Telegram client is
  told. A manual booking in the admin or the Mini App now takes a salon master's own price and
  duration and refuses a service that master does not do.
- Conversations in the Mini App: staff see the clients who wrote, read a conversation and
  answer (the answer reaches the client in Telegram); a client writes to the salon from the
  profile and reads the answers there. The bot token, the bot's texts, broadcasts
  and imports stay in the web admin. Masters need the right "Masters and their services", the
  catalog "Services and prices", clients "Client cards" (adding a client: for every master),
  penalties "Penalties", finance "Income and reports" (expenses: for every master), settings
  "Bot, booking and notification settings"; the owner has every right, the team and client merges stay the owner's.

### Telegram Mini App

Built on 2026-12-11 (`MINI_APP_PLAN.md`). Each partner switches it on in admin (Bot workspace >
Mini App), separately for clients and for the master; both are off by default (user decision
2026-12-11). The bot then shows the app buttons, and the app refuses a switched-off audience.

- The Mini App opens inside the partner's own bot and works only for that partner. Clients and
  the linked master sign in with Telegram; nothing else is asked.
- Entry points: clients get an "Open the app" button in the bot menu, with a new booking, and
  on notifications about a booking (each opens that booking); the master gets an "Open in the
  app" button in the workspace (the calendar) and on request notifications (that request). The
  bot's chat menu button can open the app as well; it is shown in every chat with the bot, so it
  works only while the app is on for clients. Partners choose each of these places in admin and
  edit the labels as bot content.
- Partners can change every text of the app in each language (admin > Bot > Mini App > Texts);
  an empty field keeps the built-in text. A question the app asks in Telegram's confirmation
  popup (cancel a booking, mark a visit, delete working hours) is limited to 200 characters.
- Look (2026-12-11, user: a modern design): the app takes the colors of the user's own Telegram
  theme, light or dark, with its accent color, so it reads as part of Telegram. Client sections
  are tabs (Home, Bookings, Profile); master sections are tabs (Calendar, Requests with a count,
  Bookings, Schedule). The client's next visit is a ticket with the time set large; the master's
  day is a timeline. Booking picks a date from a strip of free days and a time grouped into
  morning, afternoon, and evening; Telegram's back button steps back through the booking.
- Partner colors (2026-12-11): a partner may set its own main color in admin (Bot > Mini App >
  Colors) for buttons, the chosen date and time, the active tab, and links, and may tint the page
  background lightly with it. Light or dark stays the user's Telegram theme; the app shifts the
  shade where a color would be hard to read.
- A client can book (services, date, time, comment, and the phone when the partner requires
  it), see future bookings and history, cancel under the same late-cancellation rules as in the
  bot, move a confirmed booking, answer the master's proposal (accept, decline, or choose another
  time), and change their name, phone, and language. The profile also lists the client's unpaid
  penalties with a total (as the bot's "Debts") and has a "News and offers" switch: off stops
  broadcasts only, service messages about bookings still arrive (2026-12-15).
- The master sees the requests, conflicts, client messages and messages to clients that did
  not arrive; such a message can be sent again from that list or from its booking card, as in
  the bot and admin (a member resends only on calendars where it may write to clients). The
  booking card and the client card show the recent history the admin cards show; a member sees
  only its own calendars' part (2026-12-15).
- The master sees the requests and conflicts that need attention and a calendar by day, week, or
  month with working hours, blocked time, and appointments. On an appointment the master can do
  what the bot and admin allow at that moment: confirm or decline a request, mark the visit done
  or a no-show, cancel, propose up to five free times, propose changes to services, prices,
  durations, or the comment (saved at once for a client the bot cannot reach), withdraw a
  proposal, answer a client's reschedule request, charge the offered penalty, add the client's
  debts, mark added debts paid, correct a final status with a reason, waive a penalty the
  corrected status no longer supports, and keep a private note.
- The master can add, move, and delete working hours (seeing which confirmed bookings a change
  would leave outside working hours before saving), add and remove blocked time, apply a weekly
  template to a date range, copy a day or a week, and handle schedule conflicts (keep as is, ask
  clients to choose another time, reopen).
- The bot token, bot content and template editing, broadcasts, and imports stay in the web
  admin (user, 2026-12-15); everything else the bot or admin does is in the Mini App too
  (`ARCHITECTURE_DECISIONS.md` > Channel Parity).
- Texts are in Ukrainian, Russian, and English: a client sees their profile language, the master
  the partner language. Times are shown in the partner's time zone.

### Multilingual Content

- MVP languages: Ukrainian, Russian, English.
- Ukrainian is default language.
- Every user-facing profile should have a language preference where relevant. This includes partner/master and partner clients.
- If a user has not chosen a language, Ukrainian is used.
- Client can choose language in client personal area or during bot start flow.
- Partner chooses own language in admin and bot personal area.
- System UI/content must be localized for all MVP languages: navigation, buttons, labels, statuses, errors, booking flow, reminders, and service messages.
- Partner-authored content is not automatically translated. Examples: service names, service descriptions if added later, broadcast text, manual messages, comments, and partner-entered free text.
- System default texts and button labels exist for all MVP languages.
- Partner can optionally override system bot templates per language.
- Partner content overrides should be stored as separate records by partner, content key, and language, not as one large partner JSON blob.
- The confirmed conceptual schema is `SystemTemplate(key, language)` plus `PartnerTemplateOverride(partner, key, language)`.
- System templates define default text/label, content type, allowed placeholders, and whether the template is required.
- Partner overrides are optional and language-specific.
- The keys below are the initial approved set. The implemented registry in `apps/bot/content.py` is the complete authoritative list (185 keys on 2026-12-15, 97 of them partner-editable) and adds master workspace, booking, messaging, and profile keys beyond this list.
- Partner should have broad control over bot content in MVP, including as many user-facing bot messages and button labels as is practical for the initial release.
- MVP editable content should include booking flow, reminders, cancellation/reschedule, client profile, broadcast buttons, contact master, penalties, and no-show related messages/buttons.
- MVP editable content key groups start with: start/welcome, booking, reschedule/cancellation, reminders, client profile, penalties/no-show/late-arrival, client-master messaging, and broadcast buttons.
- Common navigation buttons such as back, next, cancel, confirm, retry, and view details are system-only localized in MVP. Shared labels live in the registry as system-only `common.*` keys.
- System error/service texts such as "something went wrong", "slot already taken", and "no available slots" are system-only localized in MVP (`error.generic`, `error.slot_taken`, `error.no_slots`). An unexpected bot error answers the client with `error.generic` instead of staying silent.
- Partner-editable start/welcome message is included and can be overridden per language.
- Initial editable `start/welcome` keys:
  - `start.welcome` with `{partner_name}`.
  - `start.choose_language` with no placeholders.
  - `start.profile_incomplete` with `{missing_fields}`. `/start` appends it when the partner requires a phone for booking and the client profile has none.
- Initial editable `booking` keys:
  - `booking.category_select` with no placeholders.
  - `booking.service_select` with `{category_name}`.
  - `booking.summary` with `{services}`, `{duration}`, `{service_total}`, `{currency}`.
  - `booking.date_select` with `{booking_horizon_days}`.
  - `booking.time_select` with `{date}`, `{services}`, `{duration}`.
  - `booking.near_fit_notice` with `{tolerance_minutes}`.
  - `booking.final_confirm` with `{services}`, `{date}`, `{time}`, `{duration}`, `{service_total}`, `{currency}`, `{comment}`.
  - `booking.requested_created` with `{partner_name}`, `{date}`, `{time}`, `{services}`.
  - `booking.confirmed_created` with `{partner_name}`, `{date}`, `{time}`, `{services}`.
  - `booking.request_cancelled_by_client` with `{date}`, `{time}`.
  - `booking.request_confirmed_by_master` with `{partner_name}`, `{date}`, `{time}`, `{services}`.
  - `booking.request_declined_by_master` with `{partner_name}`, `{date}`, `{time}`, `{reason}`.
- `error.slot_taken` and `error.no_slots` remain system-only localized service texts in MVP.
- Ordinary client booking summary/final confirmation does not show penalties unless penalties have already been explicitly applied to that appointment.
- Initial editable `cancellation/reschedule` keys:
  - `appointment.cancel_confirm_prompt` with `{date}`, `{time}`, `{services}`.
  - `appointment.cancelled_by_client` with `{date}`, `{time}`, `{services}`.
  - `appointment.cancelled_by_master` with `{partner_name}`, `{date}`, `{time}`, `{services}`, `{reason}`.
  - `appointment.completed` with `{partner_name}`, `{date}`, `{time}`, `{services}`.
  - `appointment.no_show` with `{partner_name}`, `{date}`, `{time}`, `{services}`.
  - `appointment.late_cancel_penalty_warning` with `{penalty_amount}`, `{currency}`, `{deadline_hours}`.
  - `appointment.late_cancelled_with_penalty` with `{penalty_amount}`, `{currency}`.
  - `appointment.reschedule_start` with `{date}`, `{time}`, `{services}`.
  - `appointment.reschedule_requested` with `{old_date}`, `{old_time}`, `{new_date}`, `{new_time}`, `{services}`.
  - `appointment.reschedule_auto_confirmed` with `{old_date}`, `{old_time}`, `{new_date}`, `{new_time}`, `{services}`.
  - `appointment.reschedule_proposed` with `{partner_name}`, `{date}`, `{time}`, `{services}`, `{proposal_expires_at}`.
  - `appointment.reschedule_proposal_accepted` with `{new_date}`, `{new_time}`, `{services}`.
  - `appointment.reschedule_proposal_declined` with `{date}`, `{time}`, `{services}`.
  - `appointment.reschedule_proposal_expired` with `{date}`, `{time}`, `{services}`.
- `appointment.late_cancel_blocked` remains system-only localized in MVP.
- Master booking and cancellation/reschedule notifications are partner-editable in MVP:
  - `master.client_booked_appointment` with `{client_name}`, `{client_phone}`, `{date}`, `{time}`, `{services}`, `{comment}`.
  - `master.client_cancelled_appointment`.
  - `master.client_requested_reschedule`.
  - `master.client_accepted_reschedule`.
  - `master.client_declined_reschedule`.
- Cancellation/reschedule `{reason}` is optional; templates must render cleanly when it is empty.
- Initial editable `reminders` keys:
  - `reminder.client_before_appointment` with `{partner_name}`, `{date}`, `{time}`, `{services}`.
  - `reminder.master_before_appointment` with `{client_name}`, `{client_phone}`, `{date}`, `{time}`, `{services}`.
  - `reminder.master_morning_digest_empty` with `{date}`.
  - `reminder.master_morning_digest` with `{date}`, `{appointments}`.
  - `reminder.stale_requested` with `{client_name}`, `{date}`, `{time}`, `{services}`, `{request_age}`.
  - `reminder.failed_delivery_to_master` with `{client_name}`, `{date}`, `{time}`, `{services}`, `{failure_reason}`.
  - `master.proposal_delivery_failed` (added 2026-12-10) with the same placeholders, for an exhausted appointment proposal.
- Appointment change proposal keys (added 2026-12-10, partner-editable): `appointment.change_proposed` with `{partner_name}`, `{date}`, `{time}`, `{services}`, `{total}`, `{proposal_expires_at}`; `appointment.change_proposal_accepted` with `{date}`, `{time}`, `{services}`, `{total}`; `appointment.change_proposal_declined` and `appointment.change_proposal_expired` with `{date}`, `{time}`, `{services}`; `master.client_accepted_change` with `{client_name}`, `{date}`, `{time}`, `{services}`, `{total}`; `master.client_declined_change` and `master.change_proposal_expired` with `{client_name}`, `{date}`, `{time}`, `{services}`.
- Repeated stale requested reminders reuse `reminder.stale_requested`; no separate repeated template is needed in MVP.
- `reminder.manual_retry_sent` and `reminder.manual_retry_failed` remain system-only localized in MVP; since 2026-12-10 their wording says "message" because they also answer proposal retries.
- `{failure_reason}` shown to partners must be business-friendly and must not expose raw technical payloads.
- Initial editable `client profile` keys:
  - `profile.main` with `{client_name}`, `{phone}`, `{language}`, `{visit_count}`, `{extra_text}`.
  - `profile.missing_fields_prompt` with `{missing_fields}`.
  - `profile.future_appointments_empty` with no placeholders.
  - `profile.future_appointments_list` with `{appointments}`.
  - `profile.history_empty` with no placeholders.
  - `profile.history_list` with `{appointments}`.
  - `profile.appointment_details` with `{date}`, `{time}`, `{services}`, `{status}`, `{service_total}`, `{penalties_total}`, `{total}`, `{currency}`, `{comment}`, `{reason}`.
  - `profile.penalties_empty` with no placeholders.
  - `profile.penalties_list` with `{penalties}`, `{total_penalties}`, `{currency}`.
  - `profile.contact_master_prompt` with `{partner_name}`.
- `profile.edit_data`, `profile.edit_prompt`, `profile.edit_invalid`, `profile.updated_success`, `profile.marketing_preferences`, `profile.marketing_unsubscribed`, `profile.marketing_subscribed`, and `profile.contact_master_sent` remain system-only localized in MVP.
- `profile.appointment_details` must be able to show penalties and total when penalties are applied to that appointment.
- Profile detail `{comment}` and `{reason}` are optional; templates must render cleanly when either is empty.
- Initial editable `penalties/no-show/late-arrival` keys:
  - `penalty.created_late_cancel` with `{penalty_amount}`, `{currency}`, `{appointment_date}`, `{appointment_time}`.
  - `penalty.created_no_show` with `{penalty_amount}`, `{currency}`, `{appointment_date}`, `{appointment_time}`.
  - `penalty.created_late_arrival` with `{penalty_amount}`, `{currency}`, `{late_minutes}`, `{appointment_date}`, `{appointment_time}`.
  - `penalty.applied_to_appointment` with `{penalty_amount}`, `{currency}`, `{appointment_date}`, `{appointment_time}`, `{appointment_total}`.
  - `penalty.paid` with `{penalty_amount}`, `{currency}`.
  - `penalty.waived` with `{penalty_amount}`, `{currency}`.
- Initial editable master-facing penalty notification keys:
  - `master.penalty_created` with `{client_name}`, `{penalty_reason}`, `{penalty_amount}`, `{currency}`.
  - `master.penalty_paid` with `{client_name}`, `{penalty_amount}`, `{currency}`.
  - `master.penalty_waived` with `{client_name}`, `{penalty_amount}`, `{currency}`.
- The primary master Telegram contact receives a penalty notice for every penalty creation, payment, and waiver, including those the master made; the client receives `penalty.applied_to_appointment` when a penalty is added to an appointment total.
- Internal penalty status labels such as `unpaid`, `applied_to_appointment`, `paid`, and `waived` remain system-only localized.
- Technical penalty validation errors, "penalties disabled" explanations, and admin-only correction confirmations remain system-only localized in MVP.
- Template placeholder `{penalty_reason}` must be a localized business label such as "late cancellation", "no-show", or "late arrival", not a raw enum value.
- Initial editable `client-master messaging` keys:
  - `messaging.client_message_received_for_master` with `{client_name}`, `{client_phone}`, `{message_preview}`.
  - `messaging.master_reply_received_for_client` with `{partner_name}`, `{message_text}`.
- Client confirmation after sending a message to the master remains system-only localized in MVP.
- Delivery failure texts for client-master messaging remain system-only localized in MVP.
- Messaging delivery failure reasons shown to partner/client must be business-friendly and must not expose raw Telegram payloads.
- Master-facing new-message notifications may include client phone when it exists, because the partner/master is allowed to see full client phone in their own area.
- Initial editable `broadcast buttons` keys:
  - `broadcast.default_cta_book` with no placeholders.
  - `broadcast.default_cta_my_appointments` with no placeholders.
  - `broadcast.default_cta_external_link` with no placeholders.
- Broadcast message body is partner-authored content, either typed manually for a campaign or reused from the partner's saved broadcast templates.
- The system should not provide generic marketing body defaults for partners in MVP; system defaults are needed for reusable button labels and service messages.
- Broadcast button labels are language-specific partner overrides with the same fallback rule as other editable button labels.
- A campaign may leave a button label empty: each recipient then sees the `broadcast.default_cta_*` label in their own language (with the partner's override for that language). A label typed in the campaign is partner-authored text and is sent to every recipient unchanged.
- If a partner leaves a broadcast button label override empty for a language, the system default for that language is used.
- Broadcast delivery/statistics status labels and service errors remain system-only localized in MVP.
- Partner-editable button labels are also language-specific.
- Partner is not required to provide overrides for all languages.
- Empty partner override fields mean "use the system default".
- If a partner override exists for the user's language, use it.
- If a partner override does not exist for the user's language, use the system default for that language rather than showing an override written for another language.
- If a system default for the requested language is unexpectedly missing, fallback should use Ukrainian before failing.
- If a partner customizes one language only, the other languages continue to use their own system defaults until explicitly overridden.
- Mixed-language output is acceptable when localized system text includes partner-authored content, such as an English service message containing a Ukrainian service name.
- Admin UI for editable bot content should expose language tabs for Ukrainian, Russian, and English so the partner can edit translations explicitly.
- Admin UI should show system default text/label, allowed placeholders, and a preview/render test for the selected content key/language.
- Admin UI should allow resetting a specific partner override language/text back to the system default.
- Partner template overrides must be validated before saving. Unknown placeholders or render errors block saving with an error.
- Save-time validation should render against a sample context for the selected content key.
- Save-time validation applies to all editable templates and editable button labels.
- Editable button labels must satisfy basic validation such as non-empty text, length limits, and no collisions where labels are used as routed reply actions.
- Runtime delivery should still have a defensive fallback so a bad template cannot break bot processing if invalid content somehow exists.

### Settings Validation And Recovery

- Critical partner settings should show a warning/confirmation before saving. Examples include bot token, auto-confirm/manual-confirm mode, cancellation deadline, penalties, reminder timings, quiet hours, and required booking fields.
- Critical settings use a normal confirmation modal in MVP; typed confirmations such as entering `CONFIRM` are not required.
- Settings screens should show a short local change history for that setting area where useful. Each Bot workspace tab lists its five most recent Activity Log entries with time and actor, plus a link to the full log.
- The full settings history remains in the partner-visible activity log/audit log.
- Partner-editable settings should be validated during save where possible.
- Invalid save-time values should be rejected with a clear validation error instead of saved and handled later.
- Reminder settings, cancellation settings, quiet hours, required booking fields, and other numeric/time settings should use explicit min/max constraints in admin/UI.
- The system should not try to execute nonsensical settings such as reminder timing of `0 minutes` or an extreme value such as `999 days`; those values should be blocked or constrained during configuration.
- If a previously saved setting becomes invalid after a system change, migration, or stricter validation, runtime should use safe defaults/fallbacks where possible and show a warning to the partner in admin. Database constraints keep stored values usable at runtime; the Bot workspace shows a "Settings need attention" warning naming each area (booking, notifications, reminders, penalties) whose stored values fail today's validation.
- Invalid legacy settings must not crash bot runtime or background jobs.

### Reminders And Notifications

- Client reminders are configurable per partner.
- Default client reminders: 24 hours and 2 hours before confirmed appointment.
- Client reminders are sent only for `confirmed` appointments.
- Client reminders are created when an appointment becomes `confirmed`, not while it is still `requested`.
- Master appointment reminders are configurable per partner.
- Default master appointment reminder: 45 minutes before each confirmed appointment.
- Morning master digest is included in MVP.
- Default digest time: 08:00 in partner timezone.
- Digest is sent even if there are no appointments, with "no appointments today" content.
- Quiet hours are required for client and partner notifications.
- Default quiet hours: 22:00-08:00 in partner timezone.
- If a reminder falls inside quiet hours, send immediately after quiet hours end.
- If a quiet-hours-delayed reminder becomes obsolete before quiet hours end, for example because the appointment time has already passed, skip it instead of sending late.
- If an appointment is rescheduled, cancelled, completed, or marked `no_show`, old pending reminders for that appointment must not send.
- If a `requested` appointment remains unprocessed, partner receives stale-request reminders.
- Default stale-request interval: 3 hours.
- Repeated stale-request reminders use decreasing intervals based on the partner-configured interval: configured interval, then half, then half again, until the minimum interval is reached.
- Minimum stale-request repeat interval: 5 minutes.
- Stale-request reminders continue until the request is processed, but never more often than the minimum interval.
- Stale-request reminders respect partner quiet hours.
- Failed client reminder must be visible to partner.
- Failed reminder should become visible to the partner after automatic retries are exhausted, not necessarily after the first send error.
- A finally failed reminder creates a partner bot notification and appointment marker/status.
- Failed reminder notification includes inline actions: retry, write to client, view client.
- If the master presses "retry/resend" after a failed reminder, the system creates a new send attempt on top of the existing delivery history.
- The failed-reminder marker remains visible until a resend succeeds or the partner otherwise handles the situation.
- Failed reminder retry has no limit/cooldown in MVP.

### Cancellation, No-Show, And Penalties

- Partner configures cancellation restrictions, such as "not later than N hours before appointment".
- Partner may configure a late-cancellation penalty.
- Default cancellation deadline for a new partner is 6 hours before appointment.
- Late-cancellation penalties are disabled by default for a new partner.
- If the partner enables late-cancellation penalties, the default penalty amount is `50.00 UAH`, stored as `5000` minor units.
- Client can cancel a `confirmed` appointment only according to the partner-configured cancellation deadline.
- If client tries to cancel after the deadline and partner penalties are enabled, the bot allows cancellation only after showing the penalty warning and asking the client to confirm.
- If client confirms late cancellation with penalties enabled, the appointment becomes `cancelled_by_client` and a penalty is created according to partner settings.
- Only one automatic late-cancellation penalty is created for one cancelled appointment.
- If client tries to cancel after the deadline and penalties are disabled, the bot does not allow self-service cancellation and suggests contacting the master.
- Master can cancel an appointment after the client deadline.
- Master can cancel without penalty or manually create/apply a penalty where appropriate.
- Implemented (2026-12-10): after an appointment is cancelled later than the cancellation deadline (by the master or by the client) and penalties are enabled, the admin appointment card and the master's Telegram appointment card offer the configured late-cancellation penalty. Cancelling late from admin opens the penalty form right away; it stays optional. One late-cancellation penalty per appointment.
- MVP currency is UAH.
- Money amounts must be stored as integer minor units. Example: `500.00 UAH` is stored as `50000`.
- MVP appointment total is `selected_service_price_snapshots_sum + penalties_applied_to_this_appointment`.
- Discounts, promo codes, bonuses, and manual price adjustments are not part of MVP, but are expected future extension areas.
- Late-cancellation penalties are monetary add-ons that can be applied to an appointment total.
- Client and master both see the penalty.
- Multiple penalties accumulate.
- MVP penalty statuses are `unpaid`, `applied_to_appointment`, `paid`, and `waived`.
- If a penalty was applied to an appointment and that appointment is later cancelled before the penalty is paid/settled, the penalty returns to `unpaid`.
- Penalties should be created for a concrete business reason, not as arbitrary free-form charges.
- MVP penalty reasons include late cancellation, no-show, and being late by more than partner-configured X minutes.
- Late-arrival penalty threshold is partner-configurable.
- Default late-arrival penalty threshold is 15 minutes.
- Default no-show penalty amount is `50.00 UAH`, stored as `5000` minor units.
- Default late-arrival penalty amount is `20.00 UAH`, stored as `2000` minor units.
- When master marks `no_show` and penalties are enabled, the system suggests creating a no-show penalty using the default amount.
- For late-arrival penalty, master manually marks lateness, enters minutes and optional reason, and the system suggests the default late-arrival penalty if the lateness exceeds the configured threshold.
- If penalties are enabled, the client personal area shows active unpaid penalties separately from appointment history.
- The master chooses which unpaid penalties to apply to the current appointment in admin; the
  Telegram workspace applies all applicable unpaid penalties at once after a confirmation.
- Master separately marks whether a penalty is paid.
- Penalty payment/waiver is managed from the client penalty/debt context, while appointments show applied penalties that affected their total.
- Implemented (2026-12-10): the admin appointment card can also mark all penalties applied to that appointment as paid in one step, like the master's Telegram card; it can withdraw the master's pending proposal and link to messaging the client.
- Master can manually waive/remove a penalty.
- Since 2026-12-11: when a status correction leaves an unsettled incident penalty that the new
  status no longer supports (for example, no-show corrected to completed), the admin card and the
  Telegram appointment details offer to waive it. Nothing is waived automatically; the offer
  disappears once the penalty is waived or paid, or the status supports it again.
- Since 2026-12-11 (user answer "да"): such a penalty is not offered as a debt of its own
  appointment, and adding it there is refused in every channel, so one card never offers to both
  waive and charge it. If the master keeps it, it stays an ordinary unpaid debt that can be added
  to the client's other appointments.
- Client does not need penalty-specific messaging in MVP; the general "contact master" action is enough.
- Client-facing price display should be detailed: service price, penalties, and final total.
- Penalties appear as one separate combined line in income/revenue reports.
- No-show marker is required in MVP.
- No-show and late-arrival penalties are part of MVP when penalties are enabled.
- Advanced no-show consequences beyond penalties, such as prepayment requirements, are outside MVP.

### Broadcasts

- Partner can create broadcasts in MVP.
- Broadcast filters include:
  - All clients.
  - Clients who have not visited for a partner-defined period.
  - Clients who had a specific service.
  - Clients with future appointment.
  - Clients without future appointment.
- Broadcasts can be sent immediately or scheduled for later.
- An immediate broadcast starts as `queued`; the system then sends recipient messages gradually in the background.
- Broadcast recipients must exclude clients who unsubscribed from marketing broadcasts.
- Client can unsubscribe from marketing while still receiving service notifications.
- Broadcast content supports text, photo, and buttons.
- MVP button types are enough with Book, My appointments, and external link.
- Partner can compose broadcasts manually.
- Partner can save reusable broadcast templates.
- No strict business limit such as one broadcast per day is required in MVP.
- Broadcast sending must respect Telegram limits and possible `429` responses.
- Temporary Telegram errors and `429` should not fail the whole broadcast. The system should back off and continue later.
- Large broadcasts may take a long time to send.
- Broadcast delivery should have per-recipient delivery records for statistics.
- MVP per-recipient broadcast delivery statuses: `queued`, `sent`, `failed`, `skipped`.
- If a client unsubscribes from marketing or blocks the bot after broadcast creation but before their send turn, that recipient delivery should become `skipped`, not `failed`.
- Detailed per-recipient delivery records should not be stored indefinitely; default retention is 90 days.
- Manual retry of failed broadcast recipients is outside MVP unless real usage shows it is needed earlier.
- Do not promise `delivered` if Telegram does not provide reliable delivery confirmation.
- If a client blocks the bot, mark them unavailable for broadcasts while retaining profile/history.

Exact pacing/rate-limit strategy remains a technical design question. Broadcast lifecycle events are part of partner-visible audit in MVP.

### Retention And Cleanup

- Business records such as clients, appointments, penalties, visit history, and partner data are retained indefinitely while the partner is active unless a later legal/product policy says otherwise.
- Noisy technical records should not be stored forever.
- Cleanup-eligible records should use a `retain_until` field to mark the date/time after which the system may delete them.
- `retain_until` is preferred over `expires_at` for cleanup records because the record is not necessarily invalid after that time; it is just no longer worth keeping.
- Cleanup-eligible records include detailed per-recipient broadcast delivery records, delivery attempt records, finished scheduled notification records, partner-visible technical logs, and platform/system logs. Queued or sending notifications are never deleted.
- Default retention for cleanup-eligible records is 90 days.
- By default, `retain_until` should be set to `created_at + 90 days` unless a specific record type later receives a different approved policy.

### Audit Logs

- Audit log is required in MVP.
- Audit log is partner-scoped.
- Partner sees own-area logs.
- MVP should provide a separate partner-visible "Activity log" / "Journal" screen.
- Appointment/client cards may also show related local history, but the standalone audit screen remains the primary full view.
- Superuser sees all logs.
- Required audit events:
  - Appointment creation.
  - Appointment update.
  - Appointment cancellation.
  - Appointment status change.
  - Penalty creation/update/payment/waiver.
  - Expense creation/update/deletion.
  - Broadcast creation/scheduling/start/cancellation/completion/failure.
  - Reminder send/failure.
  - Client-master message.
  - Partner bot/settings changes.
- Sensitive/destructive partner actions must be audited, including appointment cancellation, no-show marking, penalty changes/payment/waiver, expense changes/deletion, bot token/settings changes, and corrections after final status.
- Partner-visible logs contain only partner-area events.
- Partner-visible Activity Log entries must be business-friendly and must not expose raw technical payloads.
- Internal technical payloads and platform-wide diagnostics are platform-only.
- Partner-visible business audit logs are retained for 6 months by default.
- Platform/system logs include technical errors from bot runner and background jobs, with sensitive data masked.
- Platform/system logs follow cleanup retention unless a later approved policy overrides it.
- Audit reason is required for correction-flow actions after a final appointment status.
- For master cancellation, penalty waiver, and expense deletion, reason is optional in MVP unless a later policy makes it required.

### Sensitive Data

Sensitive data includes:

- Bot token.
- Client phone.
- Client-master messages.
- Master private notes.

Bot tokens must be stored encrypted. After save, the full bot token is not shown in UI; only safe status or masked representation is shown.

Partner/master can see full phone number when needed in own client context. Phone numbers should not be unnecessarily exposed elsewhere.

Master private notes are operationally sensitive. Partner/master sees them in normal product flows. Superuser may technically access them when needed, but this should be treated as exceptional/support/debug access and not used casually.

Client-master conversations are operationally sensitive. Superuser may access them only for support and incident investigation, not as a casual/default working screen.

Sensitive values may appear in logs only in masked/redacted form. Bot tokens, phone numbers, message text, and private notes must not be written to technical logs or plain errors in raw form.

MVP does not require audit events for every superuser conversation view. This can be added later if support/privacy requirements become stricter.

MVP has no data export. Future sensitive data export requires a separate approved decision.

Appointment/request comment is visible to client and master.

Visit history and penalties are not treated as highly sensitive by default, but still belong to partner-scoped client/business data.

### Retention And Suspension

- Client and appointment data are stored indefinitely while partner is active.
- If a partner disconnects, stops paying, or is suspended/frozen, bot stops.
- Suspended/frozen partner data remains stored.

## MVP Readiness Criteria

MVP is ready when:

- Platform admin can connect a partner and bot.
- Partner can configure services, prices, schedule, bot behavior/texts, reminders, and partner-scoped settings.
- Partner sees only own data.
- Client can register/use bot, book, cancel, and reschedule.
- Partner can create, process, cancel, reschedule, complete, and mark no-show for appointments.
- Notifications/reminders work for clients and partners.
- Failed reminder visibility and retry actions work.
- Stale `requested` reminders work.
- Morning digest works.
- Client personal area works.
- Basic broadcasts work within approved MVP boundary.
- Audit log records required events.

## First Release Validation

The product origin is based on TableOS analogy, Botera ecosystem strategy, and informal positive feedback. During MVP, validation should focus on whether solo masters:

- Actually use the bot/admin daily.
- Trust automatic booking availability.
- Keep services/schedule up to date.
- Rely on reminders.
- Use client history and messages.
- Send broadcasts.
- Feel that BoteraMaster replaces manual Telegram notes/messages/calendar work.
