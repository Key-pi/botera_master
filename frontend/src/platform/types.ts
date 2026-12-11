/**
 * Everything the app needs from its host. Screens use this interface only, so the
 * Telegram implementation can be replaced by a native one (Capacitor) later.
 */
export interface Platform {
  kind: "telegram" | "browser";
  /** Signed login data for the API, or null when the host cannot provide it. */
  initData(): string | null;
  /** Telegram id of the partner bot this app runs for. */
  botId(): number | null;
  /** Untrusted routing hint from the link that opened the app (never used for access). */
  startParam(): string | null;
  /** Called once the first screen is rendered. */
  ready(): void;
  /** Shows the host's back button while `onBack` is set; returns a cleanup. */
  showBackButton(onBack: () => void): () => void;
  haptic(kind: "success" | "error" | "light"): void;
  confirm(message: string): Promise<boolean>;
}
