import type { ButtonHTMLAttributes, ReactNode } from "react";
import { createPortal } from "react-dom";

import { errorMessage, useI18n } from "../i18n";
import { useNavigationDirection } from "../shared/navigation";
import { Icon, type IconName } from "./icons";

export type Tone = "ok" | "warn" | "danger" | "neutral" | "accent";

/** How a booking status looks everywhere (client and master wording differ, colors do not). */
export function statusTone(status: string): Tone {
  if (status === "confirmed") return "ok";
  if (status === "requested") return "warn";
  if (status === "completed") return "neutral";
  return "danger";
}

export function Screen({
  title,
  subtitle,
  leading,
  trailing,
  children,
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  leading?: ReactNode;
  trailing?: ReactNode;
  children: ReactNode;
}) {
  const direction = useNavigationDirection();
  return (
    <main className={`screen screen-${direction}`}>
      {title || leading ? (
        <header className="screen-head">
          {leading}
          <div className="screen-head-text">
            {title ? <h1 className="screen-title">{title}</h1> : null}
            {subtitle ? <p className="screen-subtitle">{subtitle}</p> : null}
          </div>
          {trailing}
        </header>
      ) : null}
      {children}
    </main>
  );
}

/** The partner's initials: the app is the master's, so their name leads the home screen. */
export function Monogram({ name }: { name: string }) {
  const initials = name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((word) => word[0]?.toUpperCase() ?? "")
    .join("");
  return (
    <span className="monogram" aria-hidden="true">
      {initials || "•"}
    </span>
  );
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "danger" | "plain";
  size?: "default" | "small";
  icon?: IconName;
  busy?: boolean;
};

export function Button({
  variant = "primary",
  size = "default",
  icon,
  busy,
  disabled,
  children,
  className,
  ...rest
}: ButtonProps) {
  return (
    <button
      type="button"
      className={`button button-${variant}${size === "small" ? " button-small" : ""}${className ? ` ${className}` : ""}`}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      {...rest}
    >
      {busy ? <span className="spinner" aria-hidden="true" /> : icon ? <Icon name={icon} size={20} /> : null}
      <span className="button-label">{children}</span>
    </button>
  );
}

export function Card({ children, onClick, tone }: { children: ReactNode; onClick?: () => void; tone?: Tone }) {
  const toneClass = tone ? ` card-tone tone-${tone}` : "";
  if (onClick) {
    return (
      <button type="button" className={`card card-link${toneClass}`} onClick={onClick}>
        {children}
      </button>
    );
  }
  return <section className={`card${toneClass}`}>{children}</section>;
}

/** A titled group of rows on one surface (the Telegram settings pattern). */
export function Section({
  title,
  footer,
  trailing,
  children,
}: {
  title?: ReactNode;
  footer?: ReactNode;
  trailing?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="group">
      {title || trailing ? (
        <div className="group-head">
          {title ? <h2 className="group-title">{title}</h2> : <span />}
          {trailing}
        </div>
      ) : null}
      <div className="group-body">{children}</div>
      {footer ? <p className="group-footer">{footer}</p> : null}
    </section>
  );
}

export function Row({
  title,
  subtitle,
  detail,
  leading,
  chevron,
  onClick,
  tone,
  disabled,
  ariaLabel,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  detail?: ReactNode;
  leading?: ReactNode;
  chevron?: boolean;
  onClick?: () => void;
  tone?: Tone;
  disabled?: boolean;
  ariaLabel?: string;
}) {
  const content = (
    <>
      {leading ? <span className="cell-leading">{leading}</span> : null}
      <span className="cell-text">
        <span className="cell-title">{title}</span>
        {subtitle ? <span className="cell-subtitle">{subtitle}</span> : null}
      </span>
      {detail !== undefined && detail !== null ? <span className="cell-detail">{detail}</span> : null}
      {chevron ? (
        <span className="cell-chevron">
          <Icon name="chevronRight" size={18} />
        </span>
      ) : null}
    </>
  );
  const className = `cell${tone ? ` tone-${tone}` : ""}`;
  if (onClick) {
    return (
      <button type="button" className={`${className} cell-link`} onClick={onClick} disabled={disabled} aria-label={ariaLabel}>
        {content}
      </button>
    );
  }
  return <div className={className}>{content}</div>;
}

export function Badge({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  return <span className={`badge tone-${tone}`}>{children}</span>;
}

/** A count pill for rows and tabs ("2 new requests"). */
export function Count({ value, tone = "accent" }: { value: number; tone?: Tone }) {
  if (!value) return null;
  return <span className={`count tone-${tone}`}>{value}</span>;
}

/**
 * A booking as a ticket: the time is the largest thing on it, because time is what a
 * client books and what a master plans around.
 */
export function Ticket({
  label,
  time,
  date,
  status,
  children,
  onClick,
}: {
  label?: ReactNode;
  time: ReactNode;
  date: ReactNode;
  status?: ReactNode;
  children?: ReactNode;
  onClick?: () => void;
}) {
  const body = (
    <>
      <span className="ticket-main">
        {label || status ? (
          <span className="ticket-top">
            {label ? <span className="ticket-label">{label}</span> : <span />}
            {status}
          </span>
        ) : null}
        <span className="ticket-time">{time}</span>
        <span className="ticket-date">{date}</span>
      </span>
      {children ? <span className="ticket-foot">{children}</span> : null}
    </>
  );
  if (onClick) {
    return (
      <button type="button" className="ticket ticket-link" onClick={onClick}>
        {body}
      </button>
    );
  }
  return <article className="ticket">{body}</article>;
}

export function Segmented<T extends string>({
  items,
  value,
  onChange,
}: {
  items: { value: T; label: ReactNode }[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <div className="segmented" role="radiogroup">
      {items.map((item) => (
        <button
          key={item.value}
          type="button"
          role="radio"
          aria-checked={value === item.value}
          className={`segment${value === item.value ? " segment-on" : ""}`}
          onClick={() => onChange(item.value)}
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}

export function Notice({ kind = "info", children }: { kind?: "info" | "error" | "success"; children: ReactNode }) {
  const icon: IconName = kind === "error" ? "alert" : kind === "success" ? "check" : "info";
  return (
    <p className={`notice notice-${kind}`} role={kind === "error" ? "alert" : "status"}>
      <Icon name={icon} size={20} />
      <span>{children}</span>
    </p>
  );
}

/** An empty list says what to do next, not just that it is empty. */
export function EmptyState({ icon, text, action }: { icon: IconName; text: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <span className="empty-icon">
        <Icon name={icon} size={26} />
      </span>
      <p className="empty-text">{text}</p>
      {action}
    </div>
  );
}

/** Placeholder rows in the shape of what is loading. */
export function Loading({ rows = 3 }: { rows?: number }) {
  const { t } = useI18n();
  return (
    <div className="skeleton" role="status" aria-label={t("app.loading")}>
      {Array.from({ length: rows }, (_, index) => (
        <span key={index} className="skeleton-row">
          <span className="skeleton-bar skeleton-short" />
          <span className="skeleton-bar" />
        </span>
      ))}
    </div>
  );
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

/**
 * The flow's main action, kept above the home indicator. Rendered into <body>: the screen's
 * entrance animation would otherwise carry a fixed bar along with it.
 */
export function BottomBar({ children }: { children: ReactNode }) {
  return createPortal(
    <div className="bottom-bar">
      <div className="bottom-bar-inner">{children}</div>
    </div>,
    document.body,
  );
}

/** The round mark of a selectable line; the real checkbox before it stays for keyboards. */
export function CheckMark({ checked }: { checked: boolean }) {
  return (
    <span className={`check${checked ? " check-on" : ""}`} aria-hidden="true">
      <Icon name="check" size={16} />
    </span>
  );
}

/** A setting that is on or off, with a line saying what it does. */
export function Toggle({
  checked,
  onChange,
  title,
  hint,
  disabled,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  title: string;
  hint?: string;
  disabled?: boolean;
}) {
  return (
    <label className={`option${checked ? " option-on" : ""}`}>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={() => onChange(!checked)} />
      <CheckMark checked={checked} />
      <span className="option-text">
        <span className="option-title">{title}</span>
        {hint ? <span className="option-meta">{hint}</span> : null}
      </span>
    </label>
  );
}
