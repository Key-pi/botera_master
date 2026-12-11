import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, useMemo, useState, type ReactNode } from "react";

import { api, call, type Calendar, type CalendarEntry } from "../../api/client";
import { Button, Card, ErrorView, Loading, Notice, Screen } from "../../components/ui";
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
import { ModeSwitch } from "../ModeSwitch";

type View = "day" | "week" | "month";

/** Status labels from the master's side ("cancelled by the client", not "by you"). */
export function masterStatusKey(status: string): MessageKey {
  return `mstatus.${status}` as MessageKey;
}

interface CalendarState {
  view: View;
  date: string | null;
  setView: (view: View) => void;
  setDate: (date: string | null) => void;
}

const CalendarStateContext = createContext<CalendarState | null>(null);

/** Keeps the calendar's view and date while the master opens a card or a form and comes back. */
export function CalendarStateProvider({ children }: { children: ReactNode }) {
  const [view, setView] = useState<View>("day");
  const [date, setDate] = useState<string | null>(null);
  const value = useMemo(() => ({ view, date, setView, setDate }), [view, date]);
  return <CalendarStateContext.Provider value={value}>{children}</CalendarStateContext.Provider>;
}

function useCalendarState(): CalendarState {
  const state = useContext(CalendarStateContext);
  if (!state) throw new Error("useCalendarState outside CalendarStateProvider");
  return state;
}

/** The master's home: counts that need attention and the calendar (day, week, month). */
export function MasterHome() {
  const { t } = useI18n();
  const { me } = useSession();
  const { push } = useNavigation();
  const { view, date, setView, setDate } = useCalendarState();
  const summary = useQuery({
    queryKey: ["master", "summary"],
    queryFn: () => call(api.GET("/api/app/v1/master/summary")),
  });
  const calendar = useQuery({
    queryKey: ["master", "calendar", view, date],
    queryFn: () =>
      call(api.GET("/api/app/v1/master/calendar", { params: { query: { view, date: date ?? undefined } } })),
  });

  const openDay = (day: string) => {
    setView("day");
    setDate(day);
  };

  return (
    <Screen title={me.partner.name}>
      <ModeSwitch />
      {summary.data ? (
        <div className="row">
          <Button
            variant={summary.data.request_count ? "primary" : "secondary"}
            onClick={() => push({ name: "masterList", period: "requests" })}
          >
            {t("master.requests", { count: summary.data.request_count })}
          </Button>
          <Button
            variant={summary.data.conflict_count ? "danger" : "secondary"}
            onClick={() => push({ name: "conflicts" })}
          >
            {t("master.conflicts", { count: summary.data.conflict_count })}
          </Button>
        </div>
      ) : null}
      {summary.data?.failed_notification_count ? (
        <Notice kind="error">{t("master.failedNotifications", { count: summary.data.failed_notification_count })}</Notice>
      ) : null}
      <div className="segmented" role="tablist">
        {(["day", "week", "month"] as const).map((item) => (
          <button
            key={item}
            type="button"
            role="tab"
            aria-selected={view === item}
            className={`segment${view === item ? " segment-on" : ""}`}
            onClick={() => setView(item)}
          >
            {t(`master.view.${item}` as MessageKey)}
          </button>
        ))}
      </div>
      {calendar.isPending ? <Loading /> : null}
      {calendar.isError ? <ErrorView error={calendar.error} onRetry={() => calendar.refetch()} /> : null}
      {calendar.data ? (
        <CalendarView calendar={calendar.data} onNavigate={setDate} onOpenDay={openDay} />
      ) : null}
      <div className="row">
        <Button variant="secondary" onClick={() => push({ name: "masterList", period: "upcoming" })}>
          {t("list.upcoming")}
        </Button>
        <Button
          variant="secondary"
          onClick={() => push({ name: "scheduleTools", date: calendar.data?.focus_date ?? summary.data?.today ?? "" })}
        >
          {t("master.scheduleTools")}
        </Button>
      </div>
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
        <Button variant="secondary" aria-label={t("master.previous")} onClick={() => onNavigate(calendar.previous_date)}>
          ‹
        </Button>
        <span className="calendar-title date-label">{title}</span>
        <Button variant="secondary" aria-label={t("master.next")} onClick={() => onNavigate(calendar.next_date)}>
          ›
        </Button>
      </div>
      <Button variant="plain" onClick={() => onNavigate(calendar.today_date)}>
        {t("master.today")}
      </Button>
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
  onOpenDay,
}: {
  date: string;
  entries: CalendarEntry[];
  isToday: boolean;
  showHeader: boolean;
  onOpenDay: (date: string) => void;
}) {
  const { language, t } = useI18n();
  const { push } = useNavigation();
  return (
    <section className="stack-tight">
      {showHeader ? (
        <button type="button" className={`day-header${isToday ? " day-today" : ""}`} onClick={() => onOpenDay(date)}>
          <span className="date-label">{formatLocalDate(date, language)}</span>
        </button>
      ) : null}
      {!entries.length ? <span className="muted small">{t("master.emptyDay")}</span> : null}
      {entries.map((entry) => (
        <EntryRow key={`${entry.kind}-${entry.id}-${date}`} entry={entry} />
      ))}
      {!showHeader ? (
        <div className="row">
          <Button variant="secondary" onClick={() => push({ name: "scheduleForm", kind: "availability", date })}>
            {t("master.addWindow")}
          </Button>
          <Button variant="secondary" onClick={() => push({ name: "scheduleForm", kind: "blocked", date })}>
            {t("master.addBlocked")}
          </Button>
        </div>
      ) : null}
    </section>
  );
}

function EntryRow({ entry }: { entry: CalendarEntry }) {
  const { language, t } = useI18n();
  const { timeZone, platform } = useSession();
  const { push } = useNavigation();
  const time = `${formatTime(entry.start_at, timeZone, language)}–${formatTime(entry.end_at, timeZone, language)}`;

  if (entry.kind === "appointment") {
    return (
      <Card onClick={() => push({ name: "masterAppointment", id: entry.id })}>
        <span className="card-meta">
          <span className="strong">{time}</span>
          <span className={`chip chip-${entry.status}`}>{t(masterStatusKey(entry.status))}</span>
        </span>
        <span>{entry.client_name}</span>
        <span className="muted small">{(entry.service_names ?? []).join(", ")}</span>
        {entry.has_conflict ? <span className="chip chip-no_show">{t("master.conflictBadge")}</span> : null}
      </Card>
    );
  }
  const label = entry.kind === "availability" ? t("master.window") : t("master.blocked");
  const open = () => {
    if (!entry.editable) return;
    platform.haptic("light");
    if (entry.kind === "availability") {
      push({ name: "windowEdit", id: entry.id, start: entry.start_at, end: entry.end_at });
    } else {
      push({ name: "blockedView", id: entry.id, start: entry.start_at, end: entry.end_at, reason: entry.reason });
    }
  };
  return (
    <button
      type="button"
      className={`slot-row slot-${entry.kind}`}
      disabled={!entry.editable}
      onClick={open}
      aria-label={`${label} ${localTimeInput(entry.start_at, timeZone)}`}
    >
      <span className="strong">{time}</span>
      <span>
        {label}
        {entry.reason ? ` · ${entry.reason}` : ""}
      </span>
    </button>
  );
}

function MonthGrid({ calendar, onOpenDay }: { calendar: Calendar; onOpenDay: (date: string) => void }) {
  const { language } = useI18n();
  const first = calendar.days[0];
  const leading = first ? (new Date(`${first.date}T12:00:00Z`).getUTCDay() + 6) % 7 : 0;
  return (
    <div className="month-grid">
      {Array.from({ length: 7 }, (_, index) => (
        <span key={`weekday-${index}`} className="month-weekday muted small">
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
            className={`month-day${day.is_today ? " day-today" : ""}${works ? " month-works" : ""}`}
            onClick={() => onOpenDay(day.date)}
          >
            <span>{formatDayNumber(day.date)}</span>
            {bookings ? <span className={`month-count${conflict ? " month-conflict" : ""}`}>{bookings}</span> : null}
          </button>
        );
      })}
    </div>
  );
}
