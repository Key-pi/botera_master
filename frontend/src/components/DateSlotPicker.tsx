import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import type { DateOption, SlotOption } from "../api/client";
import { useI18n, type MessageKey } from "../i18n";
import {
  dayPart,
  formatDayNumber,
  formatMonth,
  formatTime,
  formatWeekdayOf,
  type DayPart,
} from "../shared/format";
import { useSession } from "../shared/session";
import { EmptyState, ErrorView, Loading, Notice } from "./ui";

const DAY_PARTS: DayPart[] = ["morning", "afternoon", "evening"];

/**
 * One picker for booking, rescheduling, choosing another time, and a master's proposal:
 * a strip of free dates and that date's times by part of the day. The server decides
 * which dates and times are free (the same selectors as the bot).
 */
export function DateSlotPicker({
  queryKey,
  loadDates,
  loadSlots,
  onPick,
  selected = [],
  showMaster = false,
}: {
  queryKey: readonly unknown[];
  loadDates: () => Promise<{ dates: DateOption[] }>;
  loadSlots: (date: string) => Promise<{ slots: SlotOption[] }>;
  onPick: (slot: SlotOption) => void;
  /** Slots already chosen (several can be picked, e.g. a master's proposal). */
  selected?: string[];
  /** Salons, any free master: name the master under each time. */
  showMaster?: boolean;
}) {
  const { language, t } = useI18n();
  const { timeZone, platform } = useSession();
  const [picked, setPicked] = useState<string | null>(null);
  const dates = useQuery({ queryKey: [...queryKey, "dates"], queryFn: loadDates });
  // The first free date is open from the start: one tap fewer for most bookings.
  const date = picked ?? dates.data?.dates[0]?.date ?? null;
  const slots = useQuery({
    queryKey: [...queryKey, "slots", date],
    queryFn: () => loadSlots(date ?? ""),
    enabled: date !== null,
  });

  if (dates.isPending) return <Loading rows={2} />;
  if (dates.isError) return <ErrorView error={dates.error} onRetry={() => dates.refetch()} />;
  if (!dates.data.dates.length || date === null) return <EmptyState icon="calendar" text={t("booking.noDates")} />;

  const parts = DAY_PARTS.map(
    (part) => [part, (slots.data?.slots ?? []).filter((slot) => dayPart(slot.start_at, timeZone) === part)] as const,
  ).filter(([, items]) => items.length);

  return (
    <div className="picker">
      <div className="stack-tight">
        <h2 className="month-title">{formatMonth(date, language)}</h2>
        <div className="date-strip" role="group" aria-label={t("booking.chooseDate")}>
          {dates.data.dates.map((option) => (
            <button
              key={option.date}
              type="button"
              className={`date-chip${option.date === date ? " date-chip-on" : ""}`}
              aria-pressed={option.date === date}
              onClick={() => {
                platform.haptic("light");
                setPicked(option.date);
              }}
            >
              <span className="date-chip-weekday">{formatWeekdayOf(option.date, language)}</span>
              <span className="date-chip-day">{formatDayNumber(option.date)}</span>
              <span className="date-chip-slots">{t("booking.slots", { count: option.slot_count })}</span>
            </button>
          ))}
        </div>
      </div>
      {slots.isPending ? <Loading rows={2} /> : null}
      {slots.isError ? <ErrorView error={slots.error} onRetry={() => slots.refetch()} /> : null}
      {slots.data && !slots.data.slots.length ? <Notice>{t("booking.noSlots")}</Notice> : null}
      <div className="time-groups" aria-label={t("booking.chooseTime")}>
        {parts.map(([part, items]) => (
          <section key={part} className="stack-tight">
            <h3 className="month-title">{t(`booking.${part}` as MessageKey)}</h3>
            <div className="time-grid">
              {items.map((slot) => {
                const on = selected.includes(slot.start_at);
                return (
                  <button
                    key={slot.start_at}
                    type="button"
                    className={`time-chip${on ? " time-chip-on" : ""}`}
                    aria-pressed={on || undefined}
                    onClick={() => onPick(slot)}
                  >
                    {formatTime(slot.start_at, timeZone, language)}
                    {showMaster && slot.master_name ? (
                      <span className="time-chip-master">{slot.master_name.split(" ")[0]}</span>
                    ) : null}
                    {slot.is_near_fit ? <span className="time-chip-note">{t("booking.nearFit")}</span> : null}
                  </button>
                );
              })}
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}
