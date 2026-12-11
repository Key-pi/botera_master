import { accentPalette, tintedPage, type Scheme } from "./color";

/**
 * The partner's own colors (admin > Bot > Mini App > Colors) laid over the Telegram theme.
 * Called with `/me` and again whenever Telegram switches between light and dark.
 */

interface PartnerLook {
  accentColor: string;
  tintBackground: boolean;
}

const FALLBACK_PAGE: Record<Scheme, string> = { light: "#eff0f3", dark: "#0f1115" };
const PROPERTIES = ["--accent", "--on-accent", "--accent-text", "--page"] as const;

let look: PartnerLook | null = null;
let onPageColor: ((color: string | null) => void) | null = null;

/** The host gets the page color so Telegram's header matches it. */
export function watchPageColor(callback: (color: string | null) => void): void {
  onPageColor = callback;
}

export function setPartnerLook(value: PartnerLook | null): void {
  look = value?.accentColor ? value : null;
  refreshLook();
}

export function refreshLook(root: HTMLElement = document.documentElement): void {
  for (const property of PROPERTIES) root.style.removeProperty(property);
  const scheme: Scheme = root.dataset.scheme === "dark" ? "dark" : "light";
  const palette = look ? accentPalette(look.accentColor, scheme) : null;
  if (!look || !palette) {
    onPageColor?.(null);
    return;
  }
  root.style.setProperty("--accent", palette.accent);
  root.style.setProperty("--on-accent", palette.onAccent);
  root.style.setProperty("--accent-text", palette.accentText);
  let page: string | null = null;
  if (look.tintBackground) {
    const themePage = getComputedStyle(root).getPropertyValue("--tg-theme-secondary-bg-color").trim();
    page = tintedPage(themePage || FALLBACK_PAGE[scheme], look.accentColor, scheme);
    if (page) root.style.setProperty("--page", page);
  }
  onPageColor?.(page);
}
