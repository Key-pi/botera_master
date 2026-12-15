import type { Platform } from "./types";

interface TelegramBackButton {
  show(): void;
  hide(): void;
  onClick(callback: () => void): void;
  offClick(callback: () => void): void;
}

interface TelegramWebApp {
  initData: string;
  initDataUnsafe: { start_param?: string };
  ready(): void;
  expand(): void;
  BackButton: TelegramBackButton;
  HapticFeedback?: {
    notificationOccurred(type: "success" | "error" | "warning"): void;
    impactOccurred(style: "light" | "medium" | "heavy"): void;
  };
  showConfirm?(message: string, callback: (ok: boolean) => void): void;
  colorScheme?: "light" | "dark";
  themeParams?: { secondary_bg_color?: string };
  onEvent?(event: "themeChanged", callback: () => void): void;
  isVersionAtLeast?(version: string): boolean;
  setHeaderColor?(color: string): void;
  setBackgroundColor?(color: string): void;
  openTelegramLink?(url: string): void;
}

declare global {
  interface Window {
    Telegram?: { WebApp?: TelegramWebApp };
  }
}

const TELEGRAM_POPUP_MAX = 256;

/** The bot id is the first path segment after /app/ (set by the bot's web_app button). */
export function botIdFromLocation(location: Pick<Location, "pathname" | "search">): number | null {
  const segment = location.pathname.split("/").filter(Boolean)[1];
  const raw = segment ?? new URLSearchParams(location.search).get("bot") ?? "";
  const value = Number.parseInt(raw, 10);
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}

/** The route hint a bot button adds to the app address (`?start=a_<hex>`, `m_<hex>`, `cal`). */
export function startFromLocation(location: Pick<Location, "search">): string | null {
  return new URLSearchParams(location.search).get("start");
}

export function telegramWebApp(): TelegramWebApp | null {
  const webApp = window.Telegram?.WebApp;
  return webApp && webApp.initData ? webApp : null;
}

export function telegramPlatform(webApp: TelegramWebApp): Platform {
  let pageColor: string | null = null;
  return {
    kind: "telegram",
    initData: () => webApp.initData || null,
    botId: () => botIdFromLocation(window.location),
    // A direct link carries start_param; the bot's web_app buttons put the hint in ?start=.
    startParam: () => webApp.initDataUnsafe.start_param ?? startFromLocation(window.location),
    ready: () => {
      webApp.ready();
      webApp.expand();
      matchTelegramChrome(webApp, pageColor);
    },
    showBackButton: (onBack) => {
      webApp.BackButton.onClick(onBack);
      webApp.BackButton.show();
      return () => {
        webApp.BackButton.offClick(onBack);
        webApp.BackButton.hide();
      };
    },
    haptic: (kind) => {
      if (kind === "light") webApp.HapticFeedback?.impactOccurred("light");
      else webApp.HapticFeedback?.notificationOccurred(kind);
    },
    confirm: (message) =>
      new Promise((resolve) => {
        // Telegram's popup refuses messages over 256 characters and throws; a partner's
        // own wording is capped below that, and the browser dialog is the fallback.
        if (webApp.showConfirm && message.length <= TELEGRAM_POPUP_MAX) {
          try {
            webApp.showConfirm(message, resolve);
            return;
          } catch {
            // Fall through to the browser dialog.
          }
        }
        resolve(window.confirm(message));
      }),
    watchColorScheme: (apply) => {
      apply(webApp.colorScheme === "dark" ? "dark" : "light");
      webApp.onEvent?.("themeChanged", () => {
        matchTelegramChrome(webApp, pageColor);
        apply(webApp.colorScheme === "dark" ? "dark" : "light");
      });
    },
    shareLink: (url, text) => {
      const share = `https://t.me/share/url?url=${encodeURIComponent(url)}&text=${encodeURIComponent(text)}`;
      if (webApp.openTelegramLink) webApp.openTelegramLink(share);
      else window.open(share, "_blank", "noopener");
    },
    setPageColor: (color) => {
      pageColor = color;
      matchTelegramChrome(webApp, pageColor);
    },
  };
}

/**
 * Telegram's header and overscroll area take the page color, so the app has no seam: the
 * theme's page color, or the partner's tinted one (a hex header color needs Bot API 6.9).
 */
function matchTelegramChrome(webApp: TelegramWebApp, pageColor: string | null): void {
  if (!webApp.isVersionAtLeast?.("6.1")) return;
  const tinted = pageColor && webApp.isVersionAtLeast?.("6.9") ? pageColor : null;
  webApp.setHeaderColor?.(tinted ?? "secondary_bg_color");
  const page = tinted ?? webApp.themeParams?.secondary_bg_color;
  if (page) webApp.setBackgroundColor?.(page);
}
