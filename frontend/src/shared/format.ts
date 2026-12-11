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
