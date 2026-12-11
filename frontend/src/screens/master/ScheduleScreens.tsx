import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { ApiError, api, call, newIdempotencyKey, type MasterAppointmentSummary } from "../../api/client";
import { Button, Card, ErrorView, Field, Loading, Notice, Screen, Segmented } from "../../components/ui";
import { errorMessage, useI18n } from "../../i18n";
import {
  addDays,
  formatDateTime,
  formatTime,
  formatWeekdayShort,
  localDateInput,
  localTimeInput,
} from "../../shared/format";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";
import { useCalendarState } from "./MasterHome";

/** After any schedule change the calendar, counts, and conflicts are stale. */
function useScheduleChanged() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: ["master"] });
}

/** Add a working window or blocked time on one local day. */
export function ScheduleForm({ kind, date }: { kind: "availability" | "blocked"; date: string }) {
  const { language, t } = useI18n();
  const { platform } = useSession();
  const { back } = useNavigation();
  const changed = useScheduleChanged();
  const key = useRef(newIdempotencyKey());
  const [day, setDay] = useState(date);
  const [start, setStart] = useState(kind === "availability" ? "10:00" : "13:00");
  const [end, setEnd] = useState(kind === "availability" ? "18:00" : "14:00");
  const [reason, setReason] = useState("");
  const { master } = useCalendarState();
  const save = useMutation({
    mutationFn: () => {
      const body = { date: day, start_time: start, end_time: end };
      const params = {
        header: { "Idempotency-Key": key.current },
        query: { master: master ?? undefined },
      };
      return kind === "availability"
        ? call(api.POST("/api/app/v1/master/schedule/windows", { params, body }))
        : call(api.POST("/api/app/v1/master/schedule/blocked", { params, body: { ...body, reason: reason.trim() } }));
    },
    onSuccess: () => {
      platform.haptic("success");
      void changed();
      back();
    },
    onError: () => platform.haptic("error"),
  });
  const touch = <T,>(setter: (value: T) => void) => (value: T) => {
    key.current = newIdempotencyKey();
    setter(value);
  };

  return (
    <Screen title={t(kind === "availability" ? "schedule.addWindow" : "schedule.addBlocked")}>
      <IntervalFields
        day={day}
        start={start}
        end={end}
        onDay={touch(setDay)}
        onStart={touch(setStart)}
        onEnd={touch(setEnd)}
      />
      {kind === "blocked" ? (
        <Field label={t("schedule.reason")}>
          <input className="input" maxLength={500} value={reason} onChange={(event) => touch(setReason)(event.target.value)} />
        </Field>
      ) : null}
      {save.isError ? <Notice kind="error">{errorMessage(language, save.error)}</Notice> : null}
      <Button busy={save.isPending} disabled={!day || !start || !end} onClick={() => save.mutate()}>
        {t("schedule.save")}
      </Button>
    </Screen>
  );
}

/** Move, resize, or delete a future window; uncovered bookings are shown before saving. */
export function WindowEdit({ id, start, end }: { id: string; start: string; end: string }) {
  const { language, t } = useI18n();
  const { timeZone, platform } = useSession();
  const { back } = useNavigation();
  const changed = useScheduleChanged();
  const [day, setDay] = useState(localDateInput(start, timeZone));
  const [from, setFrom] = useState(localTimeInput(start, timeZone));
  const [to, setTo] = useState(localTimeInput(end, timeZone));
  const [pending, setPending] = useState<{ action: "save" | "delete"; affected: MasterAppointmentSummary[] } | null>(
    null,
  );
  const path = { window_id: id };
  const interval = { date: day, start_time: from, end_time: to };

  const run = useMutation({
    mutationFn: async ({ action, confirm }: { action: "save" | "delete"; confirm: boolean }) => {
      try {
        if (action === "save") {
          await call(
            api.PATCH("/api/app/v1/master/schedule/windows/{window_id}", {
              params: { path },
              body: { ...interval, confirm_conflicts: confirm },
            }),
          );
        } else {
          await call(
            api.DELETE("/api/app/v1/master/schedule/windows/{window_id}", {
              params: { path, query: { confirm_conflicts: confirm } },
            }),
          );
        }
        return "done" as const;
      } catch (error) {
        if (!(error instanceof ApiError && error.code === "confirm_conflicts")) throw error;
        const affected = await call(
          api.GET("/api/app/v1/master/schedule/windows/{window_id}/conflicts", {
            params: { path, query: action === "save" ? interval : {} },
          }),
        );
        setPending({ action, affected });
        return "confirm" as const;
      }
    },
    onSuccess: (result) => {
      if (result !== "done") return;
      platform.haptic("success");
      void changed();
      back();
    },
    onError: () => platform.haptic("error"),
  });

  return (
    <Screen title={t("schedule.editWindow")}>
      <IntervalFields
        day={day}
        start={from}
        end={to}
        onDay={(value) => {
          setPending(null);
          setDay(value);
        }}
        onStart={(value) => {
          setPending(null);
          setFrom(value);
        }}
        onEnd={(value) => {
          setPending(null);
          setTo(value);
        }}
      />
      {run.isError ? <Notice kind="error">{errorMessage(language, run.error)}</Notice> : null}
      {pending ? (
        <Card>
          <span>{t("schedule.conflictsWarning")}</span>
          {pending.affected.map((item) => (
            <span key={item.id} className="line small">
              <span>{formatDateTime(item.start_at, timeZone, language)}</span>
              <span>{item.client_name}</span>
            </span>
          ))}
          <Button
            variant="danger"
            busy={run.isPending}
            onClick={() => run.mutate({ action: pending.action, confirm: true })}
          >
            {t(pending.action === "save" ? "schedule.saveAnyway" : "schedule.deleteAnyway")}
          </Button>
        </Card>
      ) : (
        <div className="stack">
          <Button busy={run.isPending} onClick={() => run.mutate({ action: "save", confirm: false })}>
            {t("schedule.save")}
          </Button>
          <Button
            variant="danger"
            busy={run.isPending}
            onClick={() => {
              void (async () => {
                if (await platform.confirm(t("schedule.ask.deleteWindow"))) run.mutate({ action: "delete", confirm: false });
              })();
            }}
          >
            {t("schedule.delete")}
          </Button>
        </div>
      )}
    </Screen>
  );
}

/** Blocked time can only be removed here; a new one is added from the day view. */
export function BlockedView({ id, start, end, reason }: { id: string; start: string; end: string; reason: string }) {
  const { language, t } = useI18n();
  const { timeZone, platform } = useSession();
  const { back } = useNavigation();
  const changed = useScheduleChanged();
  const remove = useMutation({
    mutationFn: () =>
      call(api.DELETE("/api/app/v1/master/schedule/blocked/{blocked_time_id}", { params: { path: { blocked_time_id: id } } })),
    onSuccess: () => {
      platform.haptic("success");
      void changed();
      back();
    },
    onError: () => platform.haptic("error"),
  });
  return (
    <Screen title={t("schedule.blockedTitle")}>
      <Card>
        <span className="card-title">{formatDateTime(start, timeZone, language)}</span>
        <span>
          {formatTime(start, timeZone, language)}–{formatTime(end, timeZone, language)}
        </span>
        {reason ? <span className="pre">{reason}</span> : null}
      </Card>
      {remove.isError ? <Notice kind="error">{errorMessage(language, remove.error)}</Notice> : null}
      <Button
        variant="danger"
        busy={remove.isPending}
        onClick={() => {
          void (async () => {
            if (await platform.confirm(t("schedule.ask.deleteBlocked"))) remove.mutate();
          })();
        }}
      >
        {t("schedule.delete")}
      </Button>
    </Screen>
  );
}

function IntervalFields({
  day,
  start,
  end,
  onDay,
  onStart,
  onEnd,
}: {
  day: string;
  start: string;
  end: string;
  onDay: (value: string) => void;
  onStart: (value: string) => void;
  onEnd: (value: string) => void;
}) {
  const { t } = useI18n();
  return (
    <>
      <Field label={t("schedule.date")}>
        <input className="input" type="date" value={day} onChange={(event) => onDay(event.target.value)} />
      </Field>
      <div className="row">
        <Field label={t("schedule.start")}>
          <input className="input" type="time" step={300} value={start} onChange={(event) => onStart(event.target.value)} />
        </Field>
        <Field label={t("schedule.end")}>
          <input className="input" type="time" step={300} value={end} onChange={(event) => onEnd(event.target.value)} />
        </Field>
      </div>
    </>
  );
}

/** Weekly templates and copying a day or a week (windows and blocked time, never bookings). */
export function ScheduleTools({ date }: { date: string }) {
  const { language, t } = useI18n();
  const { platform } = useSession();
  const changed = useScheduleChanged();
  const [notice, setNotice] = useState<string | null>(null);
  const templates = useQuery({
    queryKey: ["master", "templates"],
    queryFn: () => call(api.GET("/api/app/v1/master/schedule/templates")),
  });
  const [from, setFrom] = useState(date);
  const [to, setTo] = useState(addDays(date, 27));
  const [scope, setScope] = useState<"day" | "week">("day");
  const [source, setSource] = useState(date);
  const [target, setTarget] = useState(addDays(date, 1));
  const { master } = useCalendarState();
  const query = { master: master ?? undefined };

  const done = (message: string) => {
    platform.haptic("success");
    setNotice(message);
    void changed();
  };
  const apply = useMutation({
    mutationFn: (templateId: string) =>
      call(
        api.POST("/api/app/v1/master/schedule/templates/{template_id}/apply", {
          params: { path: { template_id: templateId }, query },
          body: { start_date: from, end_date: to },
        }),
      ),
    onSuccess: (result) => done(t("tools.applied", { count: result.created_count })),
    onError: () => platform.haptic("error"),
  });
  const copy = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/app/v1/master/schedule/copy", {
          params: { query },
          body: { scope, source_date: source, target_date: target },
        }),
      ),
    onSuccess: (result) =>
      done(
        t("tools.copied", {
          availability: result.availability_created,
          blocked: result.blocked_created,
          skipped: result.skipped_existing,
        }),
      ),
    onError: () => platform.haptic("error"),
  });
  const error = apply.error ?? copy.error;

  return (
    <Screen title={t("tools.title")}>
      {notice ? <Notice kind="success">{notice}</Notice> : null}
      {error ? <Notice kind="error">{errorMessage(language, error)}</Notice> : null}
      <h2 className="section-title">{t("tools.templates")}</h2>
      {templates.isPending ? <Loading /> : null}
      {templates.isError ? <ErrorView error={templates.error} onRetry={() => templates.refetch()} /> : null}
      {templates.data && !templates.data.length ? <Notice>{t("tools.noTemplates")}</Notice> : null}
      {templates.data?.length ? (
        <div className="row">
          <Field label={t("tools.from")}>
            <input className="input" type="date" value={from} onChange={(event) => setFrom(event.target.value)} />
          </Field>
          <Field label={t("tools.to")}>
            <input className="input" type="date" value={to} onChange={(event) => setTo(event.target.value)} />
          </Field>
        </div>
      ) : null}
      {templates.data?.map((template) => (
        <Card key={template.id}>
          <span className="card-title">{template.name}</span>
          {template.windows.map((window, index) => (
            <span key={index} className="line small">
              <span className="date-label">{formatWeekdayShort(window.weekday, language)}</span>
              <span>
                {window.start_time}–{window.end_time}
              </span>
            </span>
          ))}
          <Button variant="secondary" busy={apply.isPending} onClick={() => apply.mutate(template.id)}>
            {t("tools.apply")}
          </Button>
        </Card>
      ))}

      <h2 className="section-title">{t(scope === "day" ? "tools.copyDay" : "tools.copyWeek")}</h2>
      <Segmented
        items={(["day", "week"] as const).map((item) => ({
          value: item,
          label: t(item === "day" ? "master.view.day" : "master.view.week"),
        }))}
        value={scope}
        onChange={(item) => {
          setScope(item);
          setTarget(addDays(source, item === "day" ? 1 : 7));
        }}
      />
      <div className="row">
        <Field label={t("tools.source")}>
          <input className="input" type="date" value={source} onChange={(event) => setSource(event.target.value)} />
        </Field>
        <Field label={t("tools.target")}>
          <input className="input" type="date" value={target} onChange={(event) => setTarget(event.target.value)} />
        </Field>
      </div>
      <span className="muted small">{t("tools.copyHint")}</span>
      <Button busy={copy.isPending} onClick={() => copy.mutate()}>
        {t("tools.copy")}
      </Button>
    </Screen>
  );
}
