import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

import { api, call, type Schemas } from "../../api/client";
import { Button, Card, CheckMark, ErrorView, Field, Loading, Notice, Screen, Segmented } from "../../components/ui";
import { errorMessage, useI18n } from "../../i18n";
import { formatDuration, moneyInputValue, parseMoneyInput } from "../../shared/format";
import { useSession } from "../../shared/session";

type Settings = Schemas["SalonSettingsOut"];

const CLIENT_REMINDER_PRESETS = [15, 30, 60, 120, 180, 360, 720, 1440, 2880, 4320];
const MASTER_REMINDER_PRESETS = [5, 10, 15, 30, 45, 60, 120];

/**
 * Booking, notification, reminder and penalty settings: the admin's settings services, each card
 * saved on its own. The bot token, bot texts, broadcasts and imports stay in the web admin.
 */
export function SalonSettings() {
  const { t } = useI18n();
  const settings = useQuery({
    queryKey: ["salon", "settings"],
    queryFn: () => call(api.GET("/api/app/v1/salon/settings")),
  });
  if (settings.isPending) return <Screen title={t("salon.settings")}><Loading /></Screen>;
  if (settings.isError) return <Screen><ErrorView error={settings.error} onRetry={() => settings.refetch()} /></Screen>;
  const data = settings.data;
  return (
    <Screen title={t("salon.settings")}>
      <BookingCard key={JSON.stringify(data.booking)} settings={data} />
      <NotificationsCard key={JSON.stringify(data.notifications)} settings={data} />
      <RemindersCard key={JSON.stringify(data.reminders)} settings={data} />
      <PenaltiesCard key={JSON.stringify(data.penalties)} settings={data} />
      <p className="group-footer">{t("salon.webOnly")}</p>
    </Screen>
  );
}

function useSave<T>(path: "booking" | "notifications" | "reminders" | "penalties") {
  const { platform } = useSession();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: T) =>
      // Each card has its own endpoint; the bodies match the generated schema for that path.
      call(api.PUT(`/api/app/v1/salon/settings/${path}` as "/api/app/v1/salon/settings/booking", { body: body as never })),
    onSuccess: (data) => {
      platform.haptic("success");
      queryClient.setQueryData(["salon", "settings"], data);
    },
    onError: () => platform.haptic("error"),
  });
}

function SettingsCard({
  title,
  changed,
  busy,
  error,
  onSave,
  children,
}: {
  title: string;
  changed: boolean;
  busy: boolean;
  error: unknown;
  onSave: () => void;
  children: ReactNode;
}) {
  const { language, t } = useI18n();
  const { platform } = useSession();
  return (
    <Card>
      <span className="card-title">{title}</span>
      {children}
      {error ? <Notice kind="error">{errorMessage(language, error)}</Notice> : null}
      <Button
        disabled={!changed}
        busy={busy}
        onClick={() => {
          // Critical settings ask before saving (PRODUCT_REQUIREMENTS.md), as in the admin.
          void (async () => {
            if (await platform.confirm(t("salon.askSaveSettings"))) onSave();
          })();
        }}
      >
        {t("salon.save")}
      </Button>
    </Card>
  );
}

function Toggle({ checked, onChange, title, hint }: { checked: boolean; onChange: (value: boolean) => void; title: string; hint?: string }) {
  return (
    <label className={`option${checked ? " option-on" : ""}`}>
      <input type="checkbox" checked={checked} onChange={() => onChange(!checked)} />
      <CheckMark checked={checked} />
      <span className="option-text">
        <span className="option-title">{title}</span>
        {hint ? <span className="option-meta">{hint}</span> : null}
      </span>
    </label>
  );
}

function NumberInput({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return <input className="input" inputMode="numeric" value={value} onChange={(event) => onChange(event.target.value.replace(/\D/g, ""))} />;
}

function BookingCard({ settings }: { settings: Settings }) {
  const { language, t } = useI18n();
  const initial = settings.booking;
  const [mode, setMode] = useState(initial.confirmation_mode);
  const [step, setStep] = useState(initial.slot_step_minutes);
  const [horizon, setHorizon] = useState(String(initial.booking_horizon_days));
  const [deadline, setDeadline] = useState(String(initial.cancellation_deadline_hours));
  const [tolerance, setTolerance] = useState(String(initial.near_fit_tolerance_minutes));
  const [phone, setPhone] = useState(initial.require_phone_for_booking);
  const [flow, setFlow] = useState(initial.booking_flow);
  const [anyMaster, setAnyMaster] = useState(initial.offer_any_master);
  const body = {
    confirmation_mode: mode,
    slot_step_minutes: step,
    booking_horizon_days: Number(horizon || 0),
    cancellation_deadline_hours: Number(deadline || 0),
    near_fit_tolerance_minutes: Number(tolerance || 0),
    require_phone_for_booking: phone,
    booking_flow: flow,
    offer_any_master: anyMaster,
  };
  const save = useSave<typeof body>("booking");
  const changed = !same(body, initial);
  return (
    <SettingsCard title={t("salon.bookingSettings")} changed={changed} busy={save.isPending} error={save.error} onSave={() => save.mutate(body)}>
      <Field label={t("salon.confirmation")} hint={t(mode === "auto" ? "salon.confirmAutoHint" : "salon.confirmManualHint")}>
        <Segmented
          items={[
            { value: "auto", label: t("salon.confirmAuto") },
            { value: "manual", label: t("salon.confirmManual") },
          ]}
          value={mode}
          onChange={setMode}
        />
      </Field>
      {settings.is_salon ? (
        <>
          <Field label={t("salon.bookingFlow")}>
            <Segmented
              items={[
                { value: "service_first", label: t("salon.flowService") },
                { value: "master_first", label: t("salon.flowMaster") },
              ]}
              value={flow}
              onChange={setFlow}
            />
          </Field>
          <Toggle checked={anyMaster} onChange={setAnyMaster} title={t("salon.anyMaster")} hint={t("salon.anyMasterHint")} />
        </>
      ) : null}
      <div className="row">
        <Field label={t("salon.slotStep")}>
          <select className="input" value={step} onChange={(event) => setStep(Number(event.target.value))}>
            {settings.limits.slot_steps.map((value) => (
              <option key={value} value={value}>
                {formatDuration(value, language)}
              </option>
            ))}
          </select>
        </Field>
        <Field label={t("salon.horizon")} hint={t("salon.upTo", { max: settings.limits.max_booking_horizon_days })}>
          <NumberInput value={horizon} onChange={setHorizon} />
        </Field>
      </div>
      <div className="row">
        <Field label={t("salon.deadline")} hint={t("salon.upTo", { max: settings.limits.max_cancellation_deadline_hours })}>
          <NumberInput value={deadline} onChange={setDeadline} />
        </Field>
        <Field
          label={t("salon.tolerance")}
          hint={t("salon.toleranceHint", { max: settings.limits.max_near_fit_tolerance_minutes })}
        >
          <NumberInput value={tolerance} onChange={setTolerance} />
        </Field>
      </div>
      <Toggle checked={phone} onChange={setPhone} title={t("salon.requirePhone")} hint={t("salon.requirePhoneHint")} />
    </SettingsCard>
  );
}

/** The stored values for the keys being edited, so "changed" compares like with like. */
function pick<T extends object>(source: T, keys: object): Partial<T> {
  return Object.fromEntries(Object.keys(keys).map((key) => [key, source[key as keyof T]])) as Partial<T>;
}

function same(a: object, b: object): boolean {
  return JSON.stringify(a) === JSON.stringify(pick(b, a));
}

function NotificationsCard({ settings }: { settings: Settings }) {
  const { t } = useI18n();
  const initial = settings.notifications;
  const [quiet, setQuiet] = useState(initial.quiet_hours_enabled);
  const [quietStart, setQuietStart] = useState(initial.quiet_hours_start);
  const [quietEnd, setQuietEnd] = useState(initial.quiet_hours_end);
  const [digest, setDigest] = useState(initial.morning_digest_enabled);
  const [digestTime, setDigestTime] = useState(initial.morning_digest_time);
  const [stale, setStale] = useState(String(initial.stale_requested_minutes));
  const body = {
    quiet_hours_enabled: quiet,
    quiet_hours_start: quietStart,
    quiet_hours_end: quietEnd,
    morning_digest_enabled: digest,
    morning_digest_time: digestTime,
    stale_requested_minutes: Number(stale || 0),
  };
  const save = useSave<typeof body>("notifications");
  return (
    <SettingsCard title={t("salon.notificationSettings")} changed={!same(body, initial)} busy={save.isPending} error={save.error} onSave={() => save.mutate(body)}>
      <Toggle checked={quiet} onChange={setQuiet} title={t("salon.quietHours")} hint={t("salon.quietHoursHint")} />
      {quiet ? (
        <div className="row">
          <Field label={t("salon.from")}>
            <input className="input" type="time" value={quietStart} onChange={(event) => setQuietStart(event.target.value)} />
          </Field>
          <Field label={t("salon.to")}>
            <input className="input" type="time" value={quietEnd} onChange={(event) => setQuietEnd(event.target.value)} />
          </Field>
        </div>
      ) : null}
      <Toggle checked={digest} onChange={setDigest} title={t("salon.digest")} hint={t("salon.digestHint")} />
      {digest ? (
        <Field label={t("salon.digestTime")}>
          <input className="input" type="time" value={digestTime} onChange={(event) => setDigestTime(event.target.value)} />
        </Field>
      ) : null}
      <Field label={t("salon.staleMinutes")} hint={t("salon.staleHint")}>
        <NumberInput value={stale} onChange={setStale} />
      </Field>
    </SettingsCard>
  );
}

function RemindersCard({ settings }: { settings: Settings }) {
  const { language, t } = useI18n();
  const initial = settings.reminders;
  const [client, setClient] = useState<number[]>(initial.client_offsets_minutes);
  const [master, setMaster] = useState<number | null>(initial.master_offset_minutes ?? null);
  const presets = [...new Set([...CLIENT_REMINDER_PRESETS, ...initial.client_offsets_minutes])].sort((a, b) => a - b);
  const masterPresets = [...new Set([...MASTER_REMINDER_PRESETS, ...(initial.master_offset_minutes ? [initial.master_offset_minutes] : [])])].sort(
    (a, b) => a - b,
  );
  const body = { client_offsets_minutes: [...client].sort((a, b) => b - a), master_offset_minutes: master };
  const save = useSave<typeof body>("reminders");
  const changed =
    JSON.stringify(body.client_offsets_minutes) !== JSON.stringify([...initial.client_offsets_minutes].sort((a, b) => b - a)) ||
    master !== (initial.master_offset_minutes ?? null);
  const full = client.length >= settings.limits.max_client_reminders;
  return (
    <SettingsCard title={t("salon.reminders")} changed={changed} busy={save.isPending} error={save.error} onSave={() => save.mutate(body)}>
      <Field label={t("salon.clientReminders")} hint={t("salon.clientRemindersHint", { max: settings.limits.max_client_reminders })}>
        <div className="salon-chips">
          {presets.map((minutes) => {
            const on = client.includes(minutes);
            return (
              <button
                key={minutes}
                type="button"
                className={`master-chip${on ? " master-chip-on" : ""}`}
                aria-pressed={on}
                disabled={!on && full}
                onClick={() => setClient(on ? client.filter((value) => value !== minutes) : [...client, minutes])}
              >
                {formatDuration(minutes, language)}
              </button>
            );
          })}
        </div>
      </Field>
      <Field label={t("salon.masterReminder")}>
        <select className="input" value={master ?? ""} onChange={(event) => setMaster(event.target.value ? Number(event.target.value) : null)}>
          <option value="">{t("salon.off")}</option>
          {masterPresets.map((minutes) => (
            <option key={minutes} value={minutes}>
              {t("salon.before", { time: formatDuration(minutes, language) })}
            </option>
          ))}
        </select>
      </Field>
    </SettingsCard>
  );
}

function PenaltiesCard({ settings }: { settings: Settings }) {
  const { t } = useI18n();
  const initial = settings.penalties;
  const [enabled, setEnabled] = useState(initial.penalties_enabled);
  const [lateCancel, setLateCancel] = useState(moneyInputValue(initial.late_cancel_penalty_amount));
  const [noShow, setNoShow] = useState(moneyInputValue(initial.no_show_penalty_amount));
  const [lateArrival, setLateArrival] = useState(moneyInputValue(initial.late_arrival_penalty_amount));
  const [threshold, setThreshold] = useState(String(initial.late_arrival_threshold_minutes));
  const amounts = [parseMoneyInput(lateCancel), parseMoneyInput(noShow), parseMoneyInput(lateArrival)];
  const valid = amounts.every((value) => value !== null) && Number(threshold) > 0;
  const body = {
    penalties_enabled: enabled,
    late_cancel_penalty_amount: amounts[0] ?? 0,
    no_show_penalty_amount: amounts[1] ?? 0,
    late_arrival_threshold_minutes: Number(threshold || 0),
    late_arrival_penalty_amount: amounts[2] ?? 0,
  };
  const save = useSave<typeof body>("penalties");
  return (
    <SettingsCard
      title={t("salon.penaltySettings")}
      changed={valid && !same(body, initial)}
      busy={save.isPending}
      error={save.error}
      onSave={() => save.mutate(body)}
    >
      <Toggle checked={enabled} onChange={setEnabled} title={t("salon.penaltiesOn")} hint={t("salon.penaltiesOnHint")} />
      {enabled ? (
        <>
          <div className="row">
            <Field label={t("salon.penalty.late_cancel")}>
              <input className="input" inputMode="decimal" value={lateCancel} onChange={(event) => setLateCancel(event.target.value)} />
            </Field>
            <Field label={t("salon.penalty.no_show")}>
              <input className="input" inputMode="decimal" value={noShow} onChange={(event) => setNoShow(event.target.value)} />
            </Field>
          </div>
          <div className="row">
            <Field label={t("salon.penalty.late_arrival")}>
              <input className="input" inputMode="decimal" value={lateArrival} onChange={(event) => setLateArrival(event.target.value)} />
            </Field>
            <Field label={t("salon.lateFrom")}>
              <NumberInput value={threshold} onChange={setThreshold} />
            </Field>
          </div>
          {!valid ? <span className="small notice-error">{t("change.invalidMoney")}</span> : null}
        </>
      ) : null}
    </SettingsCard>
  );
}
