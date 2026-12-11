import type { ReactNode } from "react";

import type { AppointmentSummary } from "../api/client";
import { Badge, Row, Ticket, statusTone } from "../components/ui";
import { useI18n, type MessageKey } from "../i18n";
import {
  formatDate,
  formatDayNumber,
  formatMoney,
  formatTime,
  formatTimeRange,
  formatWeekdayOf,
  localDateInput,
  todayIn,
} from "../shared/format";
import { useNavigation } from "../shared/navigation";
import { useSession } from "../shared/session";

export function statusKey(status: string): MessageKey {
  return `status.${status}` as MessageKey;
}

/** A calendar-leaf mark for a "YYYY-MM-DD" date; today is filled with the accent. */
export function DateTile({ date }: { date: string }) {
  const { language } = useI18n();
  const { timeZone } = useSession();
  return (
    <span className={`date-tile${date === todayIn(timeZone) ? " date-tile-today" : ""}`} aria-hidden="true">
      <span className="date-tile-weekday">{formatWeekdayOf(date, language)}</span>
      <span className="date-tile-day">{formatDayNumber(date)}</span>
    </span>
  );
}

/** One booking in a list: date tile, time, status, services. */
export function BookingRow({
  startAt,
  endAt,
  title,
  badge,
  subtitle,
  onClick,
}: {
  startAt: string;
  endAt: string;
  title?: ReactNode;
  badge: ReactNode;
  subtitle: ReactNode;
  onClick: () => void;
}) {
  const { language } = useI18n();
  const { timeZone } = useSession();
  return (
    <Row
      leading={<DateTile date={localDateInput(startAt, timeZone)} />}
      title={
        <span className="cell-title-line">
          <span className="time-range">{title ?? formatTimeRange(startAt, endAt, timeZone, language)}</span>
          {badge}
        </span>
      }
      subtitle={subtitle}
      chevron
      onClick={onClick}
    />
  );
}

/** In a salon the master's name leads the booking's line; a solo master's clients never see it. */
export function useMasterName(appointment: { master_name?: string }): string {
  const { me } = useSession();
  return me.partner.has_several_masters ? (appointment.master_name ?? "") : "";
}

export function AppointmentRow({ appointment }: { appointment: AppointmentSummary }) {
  const { language, t } = useI18n();
  const { push } = useNavigation();
  const masterName = useMasterName(appointment);
  return (
    <BookingRow
      startAt={appointment.start_at}
      endAt={appointment.end_at}
      badge={<Badge tone={statusTone(appointment.status)}>{t(statusKey(appointment.status))}</Badge>}
      subtitle={`${masterName ? `${masterName} · ` : ""}${appointment.lines.map((line) => line.name).join(", ")} · ${formatMoney(
        appointment.total_amount,
        appointment.currency,
        language,
      )}`}
      onClick={() => push({ name: "appointment", id: appointment.id })}
    />
  );
}

/** The time of a booking as a ticket's headline: "14:30" with "–15:30" set small. */
export function TicketTime({ startAt, endAt }: { startAt: string; endAt?: string }) {
  const { language } = useI18n();
  const { timeZone } = useSession();
  return (
    <>
      {formatTime(startAt, timeZone, language)}
      {endAt ? <small>–{formatTime(endAt, timeZone, language)}</small> : null}
    </>
  );
}

/** The client's next visit on the home screen. */
export function NextVisitTicket({ appointment }: { appointment: AppointmentSummary }) {
  const { language, t } = useI18n();
  const { timeZone } = useSession();
  const { push } = useNavigation();
  const masterName = useMasterName(appointment);
  return (
    <Ticket
      label={masterName ? `${t("home.nextVisit")} · ${masterName}` : t("home.nextVisit")}
      time={<TicketTime startAt={appointment.start_at} endAt={appointment.end_at} />}
      date={formatDate(appointment.start_at, timeZone, language)}
      status={<Badge tone={statusTone(appointment.status)}>{t(statusKey(appointment.status))}</Badge>}
      onClick={() => push({ name: "appointment", id: appointment.id })}
    >
      <span className="line">
        <span>{appointment.lines.map((line) => line.name).join(", ")}</span>
        <span className="strong">{formatMoney(appointment.total_amount, appointment.currency, language)}</span>
      </span>
    </Ticket>
  );
}
