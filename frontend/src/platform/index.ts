import { botIdFromLocation, telegramPlatform, telegramWebApp } from "./telegram";
import type { Platform } from "./types";

export type { Platform } from "./types";

/**
 * Outside Telegram (a plain browser) there is no signed initData. In development
 * `?initData=` can carry data signed for a test bot; in production the app asks the
 * user to open it from the bot.
 */
function browserPlatform(): Platform {
  const params = new URLSearchParams(window.location.search);
  const devInitData = import.meta.env.DEV ? params.get("initData") : null;
  return {
    kind: "browser",
    initData: () => devInitData,
    botId: () => botIdFromLocation(window.location),
    startParam: () => params.get("startapp") ?? params.get("start"),
    ready: () => undefined,
    showBackButton: () => () => undefined,
    haptic: () => undefined,
    confirm: (message) => Promise.resolve(window.confirm(message)),
    watchColorScheme: (apply) => {
      const query = window.matchMedia("(prefers-color-scheme: dark)");
      apply(query.matches ? "dark" : "light");
      query.addEventListener("change", (event) => apply(event.matches ? "dark" : "light"));
    },
    setPageColor: () => undefined,
    shareLink: (url, text) => {
      if (typeof navigator.share === "function") void navigator.share({ url, text }).catch(() => undefined);
      else window.open(url, "_blank", "noopener");
    },
  };
}

export function detectPlatform(): Platform {
  const webApp = telegramWebApp();
  return webApp ? telegramPlatform(webApp) : browserPlatform();
}
