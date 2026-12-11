/**
 * A partner's main color, made safe for any Telegram theme: the text on a filled button
 * and the colored text on a page must stay readable in light and dark themes alike.
 */

export type Scheme = "light" | "dark";

type Rgb = [number, number, number];

export function parseHex(value: string): Rgb | null {
  const match = /^#?([0-9a-f]{6})$/i.exec(value.trim());
  if (!match?.[1]) return null;
  const hex = match[1];
  return [0, 2, 4].map((index) => Number.parseInt(hex.slice(index, index + 2), 16)) as Rgb;
}

export function toHex([r, g, b]: Rgb): string {
  return `#${[r, g, b].map((part) => Math.round(part).toString(16).padStart(2, "0")).join("")}`;
}

/** WCAG relative luminance. */
export function luminance([r, g, b]: Rgb): number {
  const channel = (value: number) => {
    const c = value / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

/** WCAG contrast ratio, 1 to 21. */
export function contrast(a: Rgb, b: Rgb): number {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (light + 0.05) / (dark + 0.05);
}

/** `amount` of `b` mixed into `a` (0 keeps `a`). */
export function mix(a: Rgb, b: Rgb, amount: number): Rgb {
  return a.map((value, index) => value + ((b[index] ?? value) - value) * amount) as Rgb;
}

const WHITE: Rgb = [255, 255, 255];
const NEAR_BLACK: Rgb = [17, 20, 26];
/** Typical surfaces of Telegram's light and dark themes. */
const SURFACE: Record<Scheme, Rgb> = { light: [255, 255, 255], dark: [28, 28, 30] };

/** Move `color` toward `target` in small steps until it reaches `ratio` against `against`. */
function untilReadable(color: Rgb, against: Rgb, target: Rgb, ratio: number): Rgb {
  let current = color;
  for (let step = 1; step <= 20 && contrast(current, against) < ratio; step += 1) {
    current = mix(color, target, step / 20);
  }
  return current;
}

export interface AccentPalette {
  /** Fills: buttons, the chosen date and time, the today mark. */
  accent: string;
  /** Text and icons on a fill. */
  onAccent: string;
  /** Colored text on the page: links, the active tab, plain buttons. */
  accentText: string;
}

export function accentPalette(hex: string, scheme: Scheme): AccentPalette | null {
  const base = parseHex(hex);
  if (!base) return null;
  const surface = SURFACE[scheme];
  // A fill must stand out from the surface a little (a pale yellow on white would vanish).
  const fill = untilReadable(base, surface, scheme === "light" ? NEAR_BLACK : WHITE, 1.6);
  const onAccent = contrast(WHITE, fill) >= contrast(NEAR_BLACK, fill) ? WHITE : NEAR_BLACK;
  const text = untilReadable(base, surface, scheme === "light" ? NEAR_BLACK : WHITE, 4.5);
  return { accent: toHex(fill), onAccent: toHex(onAccent), accentText: toHex(text) };
}

/** The page color with a light tint of the partner's color. */
export function tintedPage(page: string, hex: string, scheme: Scheme): string | null {
  const base = parseHex(page);
  const accent = parseHex(hex);
  if (!base || !accent) return null;
  return toHex(mix(base, accent, scheme === "light" ? 0.08 : 0.12));
}
