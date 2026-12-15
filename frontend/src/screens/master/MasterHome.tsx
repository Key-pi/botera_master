import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, useMemo, useState, type ReactNode } from "react";

import { api, call, type Calendar, type CalendarEntry } from "../../api/client";
import { Icon } from "../../components/icons";
import {
  Badge,
  Button,
  Count,
  ErrorView,
  Loading,
  Monogram,
  Row,
  Screen,
  Section,
  Segmented,
  statusTone,
} from "../../components/ui";
import { useI18n, type MessageKey } from "../../i18n";
import {
  formatDayNumber,
  formatLocalDate,
  formatMonth,
  formatTime,
  formatWeekdayShort,
  localTimeInput,
} from "../../shared/format";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";
import { staffOf, type Staff } from "../../shared/staff";
import { ModeSwitch } from "../ModeSwitch";

type View = "day" | "week" | "month";

/** Status labels from the master's side ("cancelled by the client", not "by you"). */
export function masterStatusKey(status: string): MessageKey {
  return `mstatus.${status}` as MessageKey;
}

interface CalendarState {
  view: View;
  date: string | null;
  /** The salon master whose calendar is shown; null: the default (own calendar, else the first). */
  master: string | null;
  setView: (view: View) => void;
  setDate: (date: string | null) => void;
  setMaster: (master: string | null) => void;
}

const CalendarStateContext = createContext<CalendarState | null>(null);

/** Keeps the calendar's view and date while the master opens a card or a form and comes back. */
export function CalendarStateProvider({ children }: { children: ReactNode }) {
  const [view, setView] = useState<View>("day");
  const [date, setDate] = useState<string | null>(null);
  const [master, setMaster] = useState<string | null>(null);
  const value = useMemo(
    () => ({ view, date, master, setView, setDate, setMaster }),
    [view, date, master],
  );
  return <CalendarStateContext.Provider value={value}>{children}</CalendarStateContext.Provider>;
}

export function useCalendarState(): CalendarState {
  const state = useContext(CalendarStateContext);
  if (!state) throw new Error("useCalendarState outside CalendarStateProvider");
  return state;
}

/** The master's home: what needs attention, then the calendar (day, week, month). */
export function MasterHome() {
  const { language, t } = useI18n();
  const { me } = useSession();
  const { push, switchTab } = useNavigation();
  const { view, date, master, setView, setDate, setMaster } = useCalendarState();
  const staff = staffOf(me);
  const summary = useQuery({
    queryKey: ["master", "summary"],
    queryFn: () => call(api.GET("/api/app/v1/master/summary")),
  });
  const calendar = useQuery({
    queryKey: ["master", "calendar", view, date, master],
    queryFn: () =>
      call(
        api.GET("/api/app/v1/master/calendar", {
          params: { query: { view, date: date ?? undefined, master: master ?? undefined } },
        }),
      ),
  });

  const openDay = (day: string) => {
    setView("day");
    setDate(day);
  };
  const counts = summary.data;
  const onToday = calendar.data ? calendar.data.focus_date === calendar.data.today_date && view === "day" : true;

  return (
    <Screen
      leading={<Monogram name={me.partner.name} />}
      title={me.partner.name}
      subtitle={counts ? formatLocalDate(counts.today, language) : undefined}
      trailing={<ModeSwitch />}
    >
      {counts &&
      (counts.request_count || counts.conflict_count || counts.message_count || counts.failed_notification_count) ? (
        <Section>
          {counts.request_count ? (
            <Row
              leading={
                <span className="icon-tile tone-accent">
                  <Icon name="inbox" size={20} />
                </span>
              }
              title={t("list.requests")}
              detail={<Count value={counts.request_count} tone="accent" />}
              chevron
              onClick={() => switchTab({ name: "masterList", period: "requests" })}
            />
          ) : null}
          {counts.conflict_count ? (
            <Row
              leading={
                <span className="icon-tile tone-danger">
                  <Icon name="alert" size={20} />
                </span>
              }
              title={t("conflicts.title")}
              detail={<Count value={counts.conflict_count} tone="danger" />}
              chevron
              onClick={() => push({ name: "conflicts" })}
            />
          ) : null}
          {counts.message_count ? (
            <Row
              leading={
                <span className="icon-tile tone-accent">
                  <Icon name="inbox" size={20} />
                </span>
              }
              title={t("chat.inbox")}
              subtitle={t("chat.recent")}
              detail={<Count value={counts.message_count} tone="accent" />}
              chevron
              onClick={() => push({ name: "conversations" })}
            />
          ) : null}
          {counts.failed_notification_count ? (
            <Row
              leading={
                <span className="icon-tile tone-danger">
                  <Icon name="alert" size={20} />
                </span>
              }
              title={t("failed.title")}
              subtitle={t("failed.homeHint")}
              detail={<Count value={counts.failed_notification_count} tone="danger" />}
              chevron
              onClick={() => push({ name: "failedNotifications" })}
            />
          ) : null}
        </Section>
      ) : null}
      {staff.masters.length > 1 ? (
        <MasterStrip
          masters={staff.masters}
          value={master ?? calendar.data?.master_id ?? null}
          onChange={setMaster}
        />
      ) : null}
      <div className="view-bar">
        <Segmented
          items={(["day", "week", "month"] as const).map((item) => ({
            value: item,
            label: t(`master.view.${item}` as MessageKey),
          }))}
          value={view}
          onChange={setView}
        />
        <Button
          variant="secondary"
          size="small"
          disabled={onToday}
          onClick={() => calendar.data && setDate(calendar.data.today_date)}
        >
          {t("master.today")}
        </Button>
        {staff.can("bookings.manage") ? (
          <Button
            size="small"
            icon="plus"
            onClick={() =>
              push({
                name: "newBooking",
                masterId: master ?? calendar.data?.master_id ?? undefined,
                date: calendar.data && calendar.data.view === "day" ? calendar.data.period_start : undefined,
              })
            }
          >
            {t("newBooking.short")}
          </Button>
        ) : null}
      </div>
      {calendar.isPending ? <Loading /> : null}
      {calendar.isError ? <ErrorView error={calendar.error} onRetry={() => calendar.refetch()} /> : null}
      {calendar.data ? (
        <CalendarView calendar={calendar.data} onNavigate={setDate} onOpenDay={openDay} />
      ) : null}
    </Screen>
  );
}

function CalendarView({
  calendar,
  onNavigate,
  onOpenDay,
}: {
  calendar: Calendar;
  onNavigate: (date: string) => void;
  onOpenDay: (date: string) => void;
}) {
  const { language, t } = useI18n();
  const title =
    calendar.view === "month"
      ? formatMonth(calendar.period_start, language)
      : calendar.view === "week"
        ? `${formatLocalDate(calendar.period_start, language)} – ${formatLocalDate(calendar.period_end, language)}`
        : formatLocalDate(calendar.period_start, language);
  return (
    <div className="stack">
      <div className="calendar-nav">
        <button
          type="button"
          className="icon-button"
          aria-label={t("master.previous")}
          onClick={() => onNavigate(calendar.previous_date)}
        >
          <Icon name="chevronLeft" size={20} />
        </button>
        <span className="calendar-title">{title}</span>
        <button
          type="button"
          className="icon-button"
          aria-label={t("master.next")}
          onClick={() => onNavigate(calendar.next_date)}
        >
          <Icon name="chevronRight" size={20} />
        </button>
      </div>
      {calendar.view === "month" ? (
        <MonthGrid calendar={calendar} onOpenDay={onOpenDay} />
      ) : (
        calendar.days.map((day) => (
          <DaySection
            key={day.date}
            date={day.date}
            entries={day.entries}
            isToday={day.is_today}
            showHeader={calendar.view === "week"}
            canEditHours={calendar.can_edit_hours ?? true}
            onOpenDay={onOpenDay}
          />
        ))
      )}
    </div>
  );
}

function DaySection({
  date,
  entries,
  isToday,
  showHeader,
  canEditHours,
  onOpenDay,
}: {
  date: string;
  entries: CalendarEntry[];
  isToday: boolean;
  showHeader: boolean;
  /** The person may change this calendar's hours (their role; salons). */
  canEditHours: boolean;
  onOpenDay: (date: string) => void;
}) {
  const { language, t } = useI18n();
  const { push } = useNavigation();
  return (
    <section className="timeline">
      {showHeader ? (
        <button
          type="button"
          className={`day-header${isToday ? " day-today" : ""}${entries.length ? "" : " day-free"}`}
          onClick={() => onOpenDay(date)}
        >
          {formatLocalDate(date, language)}
        </button>
      ) : null}
      {!entries.length && !showHeader ? <p className="tl-empty">{t("master.emptyDay")}</p> : null}
      {entries.map((entry) => (
        <EntryRow key={`${entry.kind}-${entry.id}-${date}`} entry={entry} canEdit={canEditHours} />
      ))}
      {!showHeader && canEditHours ? (
        <div className="row">
          <Button
            variant="secondary"
            icon="plus"
            onClick={() => push({ name: "scheduleForm", kind: "availability", date })}
          >
            {t("master.addWindow")}
          </Button>
          <Button variant="secondary" icon="plus" onClick={() => push({ name: "scheduleForm", kind: "blocked", date })}>
            {t("master.addBlocked")}
          </Button>
        </div>
      ) : null}
    </section>
  );
}

/** One line of the day: time on the left, then a booking, working hours, or blocked time. */
function EntryRow({ entry, canEdit }: { entry: CalendarEntry; canEdit: boolean }) {
  const { language, t } = useI18n();
  const { timeZone, platform } = useSession();
  const { push } = useNavigation();
  const time = (
    <span className="tl-time">
      <span className="tl-start">{formatTime(entry.start_at, timeZone, language)}</span>
      <span className="tl-end">{formatTime(entry.end_at, timeZone, language)}</span>
    </span>
  );

  if (entry.kind === "appointment") {
    return (
      <div className="tl-row">
        {time}
        <button
          type="button"
          className={`tl-item tl-appointment tone-${statusTone(entry.status)}`}
          onClick={() => push({ name: "masterAppointment", id: entry.id })}
        >
          <span className="tl-head">
            <span className="tl-client">{entry.client_name}</span>
            <Badge tone={statusTone(entry.status)}>{t(masterStatusKey(entry.status))}</Badge>
          </span>
          <span className="tl-services">{(entry.service_names ?? []).join(", ")}</span>
          {entry.has_conflict ? (
            <span className="conflict-flag">
              <Icon name="alert" size={14} />
              {t("master.conflictBadge")}
            </span>
          ) : null}
        </button>
      </div>
    );
  }
  const label = entry.kind === "availability" ? t("master.window") : t("master.blocked");
  const editable = entry.editable && canEdit;
  const open = () => {
    if (!editable) return;
    platform.haptic("light");
    if (entry.kind === "availability") {
      push({ name: "windowEdit", id: entry.id, start: entry.start_at, end: entry.end_at });
    } else {
      push({ name: "blockedView", id: entry.id, start: entry.start_at, end: entry.end_at, reason: entry.reason });
    }
  };
  return (
    <div className="tl-row">
      {time}
      <button
        type="button"
        className={`tl-item tl-${entry.kind}`}
        disabled={!editable}
        onClick={open}
        aria-label={`${label} ${localTimeInput(entry.start_at, timeZone)}`}
      >
        <span>
          <span className="tl-kind">{label}</span>
          {entry.reason ? ` · ${entry.reason}` : ""}
        </span>
      </button>
    </div>
  );
}

function MonthGrid({ calendar, onOpenDay }: { calendar: Calendar; onOpenDay: (date: string) => void }) {
  const { language } = useI18n();
  const first = calendar.days[0];
  const leading = first ? (new Date(`${first.date}T12:00:00Z`).getUTCDay() + 6) % 7 : 0;
  return (
    <div className="month-grid">
      {Array.from({ length: 7 }, (_, index) => (
        <span key={`weekday-${index}`} className="month-weekday">
          {formatWeekdayShort(index, language)}
        </span>
      ))}
      {Array.from({ length: leading }, (_, index) => (
        <span key={`blank-${index}`} />
      ))}
      {calendar.days.map((day) => {
        const bookings = day.entries.filter(
          (entry) => entry.kind === "appointment" && ["requested", "confirmed"].includes(entry.status),
        ).length;
        const works = day.entries.some((entry) => entry.kind === "availability");
        const conflict = day.entries.some((entry) => entry.has_conflict);
        return (
          <button
            key={day.date}
            type="button"
            className={`month-day${day.is_today ? " day-today" : ""}`}
            onClick={() => onOpenDay(day.date)}
          >
            <span className="month-num">{formatDayNumber(day.date)}</span>
            <span className="month-mark">
              {bookings ? (
                <span className={`month-count${conflict ? " month-conflict" : ""}`}>{bookings}</span>
              ) : works ? (
                <span className="month-dot" />
              ) : null}
            </span>
          </button>
        );
      })}
    </div>
  );
}

/**
 * A salon's masters as a strip of chips (only the ones allowed): whose calendar or list is shown.
 * With `allLabel`, a first chip shows every master (value null).
 */
export function MasterStrip({
  masters,
  value,
  onChange,
  allLabel,
  label,
}: {
  masters: Staff["masters"];
  value: string | null;
  onChange: (id: string | null) => void;
  allLabel?: string;
  label?: string;
}) {
  const { t } = useI18n();
  return (
    <div className="master-strip" role="radiogroup" aria-label={label ?? t("master.calendarOf")}>
      {allLabel ? (
        <button
          type="button"
          role="radio"
          aria-checked={value === null}
          className={`master-chip${value === null ? " master-chip-on" : ""}`}
          onClick={() => onChange(null)}
        >
          {allLabel}
        </button>
      ) : null}
      {masters.map((item) => (
        <button
          key={item.id}
          type="button"
          role="radio"
          aria-checked={value === item.id}
          className={`master-chip${value === item.id ? " master-chip-on" : ""}`}
          onClick={() => onChange(item.id)}
        >
          {item.name}
          {item.isOwn ? <span className="master-chip-own">{t("master.you")}</span> : null}
        </button>
      ))}
    </div>
  );
}
