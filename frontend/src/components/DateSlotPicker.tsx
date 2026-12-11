import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import type { DateOption, SlotOption } from "../api/client";
import { useI18n } from "../i18n";
import { formatLocalDate, formatMonth, formatTime, groupByMonth } from "../shared/format";
import { useSession } from "../shared/session";
import { Button, ErrorView, Loading, Notice } from "./ui";

/**
 * One picker for booking, rescheduling, and choosing another time: the server
 * decides which dates and slots are free (same selectors as the bot).
 */
export function DateSlotPicker({
  queryKey,
  loadDates,
  loadSlots,
  onPick,
  selected = [],
}: {
  queryKey: readonly unknown[];
  loadDates: () => Promise<{ dates: DateOption[] }>;
  loadSlots: (date: string) => Promise<{ slots: SlotOption[] }>;
  onPick: (slot: SlotOption) => void;
  /** Slots already chosen (several can be picked, e.g. a master's proposal). */
  selected?: string[];
}) {
  const { language, t } = useI18n();
  const { timeZone } = useSession();
  const [date, setDate] = useState<string | null>(null);
  const dates = useQuery({ queryKey: [...queryKey, "dates"], queryFn: loadDates });
  const slots = useQuery({
    queryKey: [...queryKey, "slots", date],
    queryFn: () => loadSlots(date ?? ""),
    enabled: date !== null,
  });

  if (dates.isPending) return <Loading />;
  if (dates.isError) return <ErrorView error={dates.error} onRetry={() => dates.refetch()} />;
  if (!dates.data.dates.length) return <Notice>{t("booking.noDates")}</Notice>;

  if (date === null) {
    return (
      <div className="stack">
        <h2 className="section-title">{t("booking.chooseDate")}</h2>
        {groupByMonth(dates.data.dates).map(([month, items]) => (
          <section key={month} className="stack-tight">
            <h3 className="month-title">{formatMonth(month, language)}</h3>
            <div className="grid">
              {items.map((option) => (
                <Button key={option.date} variant="secondary" onClick={() => setDate(option.date)}>
                  <span className="date-label">{formatLocalDate(option.date, language)}</span>
                  <span className="muted small">{t("booking.slots", { count: option.slot_count })}</span>
                </Button>
              ))}
            </div>
          </section>
        ))}
      </div>
    );
  }

  return (
    <div className="stack">
      <h2 className="section-title">
        {t("booking.chooseTime")} · {formatLocalDate(date, language)}
      </h2>
      {slots.isPending ? <Loading /> : null}
      {slots.isError ? <ErrorView error={slots.error} onRetry={() => slots.refetch()} /> : null}
      {slots.data && !slots.data.slots.length ? <Notice>{t("booking.noSlots")}</Notice> : null}
      <div className="grid grid-times">
        {slots.data?.slots.map((slot) => (
          <Button
            key={slot.start_at}
            variant={selected.includes(slot.start_at) ? "primary" : "secondary"}
            aria-pressed={selected.includes(slot.start_at) || undefined}
            onClick={() => onPick(slot)}
          >
            {formatTime(slot.start_at, timeZone, language)}
            {slot.is_near_fit ? <span className="muted small"> · {t("booking.nearFit")}</span> : null}
          </Button>
        ))}
      </div>
      <Button variant="plain" onClick={() => setDate(null)}>
        {t("app.back")}
      </Button>
    </div>
  );
}
