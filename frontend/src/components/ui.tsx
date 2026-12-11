import type { ButtonHTMLAttributes, ReactNode } from "react";

import { errorMessage, useI18n } from "../i18n";

export function Screen({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <main className="screen">
      {title ? <h1 className="screen-title">{title}</h1> : null}
      {children}
    </main>
  );
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "danger" | "plain";
  busy?: boolean;
};

export function Button({ variant = "primary", busy, disabled, children, ...rest }: ButtonProps) {
  return (
    <button
      type="button"
      className={`button button-${variant}`}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      {...rest}
    >
      {busy ? "…" : children}
    </button>
  );
}

export function Card({ children, onClick }: { children: ReactNode; onClick?: () => void }) {
  if (onClick) {
    return (
      <button type="button" className="card card-link" onClick={onClick}>
        {children}
      </button>
    );
  }
  return <section className="card">{children}</section>;
}

export function Notice({ kind = "info", children }: { kind?: "info" | "error" | "success"; children: ReactNode }) {
  return (
    <p className={`notice notice-${kind}`} role={kind === "error" ? "alert" : "status"}>
      {children}
    </p>
  );
}

export function Loading() {
  const { t } = useI18n();
  return <p className="muted center">{t("app.loading")}</p>;
}

export function ErrorView({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const { language, t } = useI18n();
  return (
    <div className="stack">
      <Notice kind="error">{errorMessage(language, error)}</Notice>
      {onRetry ? (
        <Button variant="secondary" onClick={onRetry}>
          {t("app.retry")}
        </Button>
      ) : null}
    </div>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
      {hint ? <span className="field-hint">{hint}</span> : null}
    </label>
  );
}

export function BottomBar({ children }: { children: ReactNode }) {
  return <div className="bottom-bar">{children}</div>;
}
