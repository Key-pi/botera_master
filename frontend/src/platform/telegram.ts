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
}

declare global {
  interface Window {
    Telegram?: { WebApp?: TelegramWebApp };
  }
}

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
  return {
    kind: "telegram",
    initData: () => webApp.initData || null,
    botId: () => botIdFromLocation(window.location),
    // A direct link carries start_param; the bot's web_app buttons put the hint in ?start=.
    startParam: () => webApp.initDataUnsafe.start_param ?? startFromLocation(window.location),
    ready: () => {
      webApp.ready();
      webApp.expand();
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
        if (webApp.showConfirm) webApp.showConfirm(message, resolve);
        else resolve(window.confirm(message));
      }),
  };
}
