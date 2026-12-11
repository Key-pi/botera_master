import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, call } from "../../api/client";
import { Button, ErrorView, Loading, Notice, Screen } from "../../components/ui";
import { errorMessage, useI18n, type MessageKey } from "../../i18n";
import { formatDateTime } from "../../shared/format";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";

type Show = "active" | "kept";
type Action = "keep" | "reopen" | "request-reschedule";

/** Confirmed bookings the schedule no longer covers: keep, ask to move, or reopen. */
export function Conflicts() {
  const { language, t } = useI18n();
  const { timeZone, platform } = useSession();
  const { push } = useNavigation();
  const queryClient = useQueryClient();
  const [show, setShow] = useState<Show>("active");
  const [selected, setSelected] = useState<string[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const conflicts = useQuery({
    queryKey: ["master", "conflicts", show],
    queryFn: () => call(api.GET("/api/app/v1/master/schedule/conflicts", { params: { query: { show } } })),
  });
  const act = useMutation({
    mutationFn: (action: Action) => {
      const body = { appointment_ids: selected };
      if (action === "keep") return call(api.POST("/api/app/v1/master/schedule/conflicts/keep", { body }));
      if (action === "reopen") return call(api.POST("/api/app/v1/master/schedule/conflicts/reopen", { body }));
      return call(api.POST("/api/app/v1/master/schedule/conflicts/request-reschedule", { body }));
    },
    onSuccess: (result) => {
      platform.haptic("success");
      setSelected([]);
      setNotice(
        [
          t("conflicts.done", { count: result.count }),
          result.skipped_without_telegram_count
            ? t("conflicts.skipped", { count: result.skipped_without_telegram_count })
            : "",
        ]
          .filter(Boolean)
          .join(" "),
      );
      void queryClient.invalidateQueries({ queryKey: ["master"] });
    },
    onError: () => platform.haptic("error"),
  });
  const toggle = (id: string) =>
    setSelected((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current, id]));

  return (
    <Screen title={t("conflicts.title")}>
      <div className="segmented" role="tablist">
        {(["active", "kept"] as const).map((item) => (
          <button
            key={item}
            type="button"
            role="tab"
            aria-selected={show === item}
            className={`segment${show === item ? " segment-on" : ""}`}
            onClick={() => {
              setShow(item);
              setSelected([]);
            }}
          >
            {t(`conflicts.${item}` as MessageKey)}
          </button>
        ))}
      </div>
      {notice ? <Notice kind="success">{notice}</Notice> : null}
      {act.isError ? <Notice kind="error">{errorMessage(language, act.error)}</Notice> : null}
      {conflicts.isPending ? <Loading /> : null}
      {conflicts.isError ? <ErrorView error={conflicts.error} onRetry={() => conflicts.refetch()} /> : null}
      {conflicts.data && !conflicts.data.length ? <Notice>{t("conflicts.empty")}</Notice> : null}
      {conflicts.data?.length ? <span className="muted small">{t("conflicts.selectHint")}</span> : null}
      <div className="stack">
        {conflicts.data?.map((conflict) => {
          const id = conflict.appointment.id;
          return (
            <div key={id} className={`option${selected.includes(id) ? " option-on" : ""}`}>
              <input
                type="checkbox"
                checked={selected.includes(id)}
                onChange={() => toggle(id)}
                aria-label={conflict.appointment.client_name}
              />
              <button type="button" className="option-text link-button" onClick={() => push({ name: "masterAppointment", id })}>
                <span className="strong">{formatDateTime(conflict.appointment.start_at, timeZone, language)}</span>
                <span>{conflict.appointment.client_name}</span>
                <span className="muted small">
                  {conflict.reasons.map((reason) => t(`conflicts.reason.${reason}` as MessageKey)).join(", ")}
                </span>
              </button>
            </div>
          );
        })}
      </div>
      {selected.length ? (
        <div className="stack">
          {show === "active" ? (
            <>
              <Button busy={act.isPending} onClick={() => act.mutate("request-reschedule")}>
                {t("conflicts.requestReschedule")}
              </Button>
              <Button variant="secondary" busy={act.isPending} onClick={() => act.mutate("keep")}>
                {t("conflicts.keep")}
              </Button>
            </>
          ) : (
            <Button variant="secondary" busy={act.isPending} onClick={() => act.mutate("reopen")}>
              {t("conflicts.reopen")}
            </Button>
          )}
        </div>
      ) : null}
    </Screen>
  );
}
