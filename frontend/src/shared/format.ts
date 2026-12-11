/** Formatting in the partner's time zone and the user's language. */

const LOCALES: Record<string, string> = { uk: "uk-UA", ru: "ru-UA", en: "en-GB" };

export function locale(language: string): string {
  return LOCALES[language] ?? "uk-UA";
}

/** Money is stored in minor units (kopecks). */
export function formatMoney(amountMinor: number, currency: string, language: string): string {
  return new Intl.NumberFormat(locale(language), {
    style: "currency",
    currency,
    minimumFractionDigits: amountMinor % 100 === 0 ? 0 : 2,
    maximumFractionDigits: 2,
  }).format(amountMinor / 100);
}

export function formatTime(iso: string, timeZone: string, language: string): string {
  return new Intl.DateTimeFormat(locale(language), {
    hour: "2-digit",
    minute: "2-digit",
    timeZone,
  }).format(new Date(iso));
}

export function formatDateTime(iso: string, timeZone: string, language: string): string {
  return new Intl.DateTimeFormat(locale(language), {
    weekday: "short",
    day: "numeric",
    month: "long",
    hour: "2-digit",
    minute: "2-digit",
    timeZone,
  }).format(new Date(iso));
}

/** A partner-local calendar date "YYYY-MM-DD" (no time zone shift). */
export function formatLocalDate(value: string, language: string): string {
  return new Intl.DateTimeFormat(locale(language), {
    weekday: "short",
    day: "numeric",
    month: "long",
    timeZone: "UTC",
  }).format(new Date(`${value}T12:00:00Z`));
}

export function formatMonth(value: string, language: string): string {
  return new Intl.DateTimeFormat(locale(language), {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(`${value.slice(0, 7)}-15T12:00:00Z`));
}

export function formatDuration(minutes: number, language: string): string {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  const units: Record<string, [string, string]> = {
    uk: ["год", "хв"],
    ru: ["ч", "мин"],
    en: ["h", "min"],
  };
  const [h, m] = units[language] ?? units.uk!;
  if (hours && rest) return `${hours} ${h} ${rest} ${m}`;
  return hours ? `${hours} ${h}` : `${rest} ${m}`;
}

/** Group "YYYY-MM-DD" dates by their month, keeping order. */
export function groupByMonth<T extends { date: string }>(items: T[]): [string, T[]][] {
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const month = item.date.slice(0, 7);
    groups.set(month, [...(groups.get(month) ?? []), item]);
  }
  return [...groups.entries()];
}

/** "YYYY-MM-DD" plus whole days (calendar arithmetic on local dates, no time zone). */
export function addDays(value: string, days: number): string {
  const date = new Date(`${value}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

/** Monday-based weekday of a "YYYY-MM-DD" date: 0 is Monday. */
export function weekday(value: string): number {
  return (new Date(`${value}T12:00:00Z`).getUTCDay() + 6) % 7;
}

export function formatDayNumber(value: string): string {
  return String(Number(value.slice(8, 10)));
}

export function formatWeekdayShort(index: number, language: string): string {
  // 2024-01-01 was a Monday.
  return new Intl.DateTimeFormat(locale(language), { weekday: "short", timeZone: "UTC" }).format(
    new Date(Date.UTC(2024, 0, 1 + index, 12)),
  );
}

/** Hryvnias typed by the master ("450", "450,50") to kopecks; null when not a valid amount. */
export function parseMoneyInput(value: string): number | null {
  const normalized = value.trim().replace(/\s/g, "").replace(",", ".");
  if (!/^\d+(\.\d{1,2})?$/.test(normalized)) return null;
  const [whole = "0", fraction = ""] = normalized.split(".");
  return Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
}

/** Kopecks to the text shown in a money input ("450" or "450.50"). */
export function moneyInputValue(amountMinor: number): string {
  const whole = Math.floor(amountMinor / 100);
  const rest = amountMinor % 100;
  return rest ? `${whole}.${String(rest).padStart(2, "0")}` : String(whole);
}

/** Partner-local "HH:MM" of an ISO time. */
export function localTimeInput(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZone,
  }).format(new Date(iso));
}

/** Partner-local "YYYY-MM-DD" of an ISO time. */
export function localDateInput(iso: string, timeZone: string): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    timeZone,
  }).formatToParts(new Date(iso));
  const part = (type: string) => parts.find((item) => item.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")}`;
}

/** "пт, 12 грудня" for an ISO time in the partner's time zone. */
export function formatDate(iso: string, timeZone: string, language: string): string {
  return new Intl.DateTimeFormat(locale(language), {
    weekday: "short",
    day: "numeric",
    month: "long",
    timeZone,
  }).format(new Date(iso));
}

/** "14:30–15:30" in the partner's time zone. */
export function formatTimeRange(startIso: string, endIso: string, timeZone: string, language: string): string {
  return `${formatTime(startIso, timeZone, language)}–${formatTime(endIso, timeZone, language)}`;
}

/** Short weekday of a "YYYY-MM-DD" date ("пт"). */
export function formatWeekdayOf(value: string, language: string): string {
  return formatWeekdayShort(weekday(value), language);
}

/** Partner-local hour (0–23) of an ISO time. */
export function localHour(iso: string, timeZone: string): number {
  return Number(localTimeInput(iso, timeZone).slice(0, 2));
}

/** Today's "YYYY-MM-DD" in the partner's time zone. */
export function todayIn(timeZone: string, now: Date = new Date()): string {
  return localDateInput(now.toISOString(), timeZone);
}

export type DayPart = "morning" | "afternoon" | "evening";

/** Morning before 12:00, afternoon before 17:00, evening after (partner-local). */
export function dayPart(iso: string, timeZone: string): DayPart {
  const hour = localHour(iso, timeZone);
  if (hour < 12) return "morning";
  return hour < 17 ? "afternoon" : "evening";
}
