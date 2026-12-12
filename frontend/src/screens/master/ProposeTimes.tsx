import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { api, call, newIdempotencyKey } from "../../api/client";
import { DateSlotPicker } from "../../components/DateSlotPicker";
import { BottomBar, Button, Notice, Screen } from "../../components/ui";
import { errorMessage, useI18n } from "../../i18n";
import { formatDateTime } from "../../shared/format";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";

/** As many times as the bot offers (MAX_PROPOSED_TIMES on the server). */
const MAX_TIMES = 5;

/** Pick free slots (alternatives for a request, a move for a booking) and send them. */
export function ProposeTimes({ id }: { id: string }) {
  const { language, t } = useI18n();
  const { timeZone, platform } = useSession();
  const { back } = useNavigation();
  const queryClient = useQueryClient();
  const key = useRef(newIdempotencyKey());
  const [selected, setSelected] = useState<string[]>([]);
  const send = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/app/v1/master/appointments/{appointment_id}/times", {
          params: { path: { appointment_id: id }, header: { "Idempotency-Key": key.current } },
          body: { start_ats: [...selected].sort() },
        }),
      ),
    onSuccess: (data) => {
      platform.haptic("success");
      queryClient.setQueryData(["master", "appointment", id], data);
      back();
    },
    onError: () => platform.haptic("error"),
  });

  const toggle = (startAt: string) => {
    // A changed choice is a new request; a retry of the same choice keeps its key.
    key.current = newIdempotencyKey();
    setSelected((current) =>
      current.includes(startAt)
        ? current.filter((item) => item !== startAt)
        : current.length < MAX_TIMES
          ? [...current, startAt]
          : current,
    );
  };

  return (
    <Screen title={t("times.title")}>
      <Notice>{t("times.hint", { max: MAX_TIMES })}</Notice>
      {selected.length ? (
        <div className="stack-tight">
          {[...selected].sort().map((startAt) => (
            <button key={startAt} type="button" className="slot-row slot-selected" onClick={() => toggle(startAt)}>
              <span className="strong">{formatDateTime(startAt, timeZone, language)}</span>
              <span aria-hidden>✕</span>
            </button>
          ))}
        </div>
      ) : null}
      {send.isError ? <Notice kind="error">{errorMessage(language, send.error)}</Notice> : null}
      <DateSlotPicker
        queryKey={["master", "times", id]}
        selected={selected}
        loadDates={() =>
          call(
            api.GET("/api/app/v1/master/appointments/{appointment_id}/times/dates", {
              params: { path: { appointment_id: id } },
            }),
          )
        }
        loadSlots={(date) =>
          call(
            api.GET("/api/app/v1/master/appointments/{appointment_id}/times/slots", {
              params: { path: { appointment_id: id }, query: { date } },
            }),
          )
        }
        onPick={(slot) => toggle(slot.start_at)}
      />
      <BottomBar>
        <Button disabled={!selected.length} busy={send.isPending} onClick={() => send.mutate()}>
          {t("times.send", { count: selected.length })}
        </Button>
      </BottomBar>
    </Screen>
  );
}
