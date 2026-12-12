import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef } from "react";

import { api, call, newIdempotencyKey, type AppointmentDetail, type SlotOption } from "../api/client";
import { DateSlotPicker } from "../components/DateSlotPicker";
import { Icon } from "../components/icons";
import { Button, Loading, Notice, Screen } from "../components/ui";
import { errorMessage, useI18n } from "../i18n";
import { useNavigation } from "../shared/navigation";
import { useSession } from "../shared/session";

/** Move a confirmed booking (client_reschedule_horizon on the server). */
export function Reschedule({ id }: { id: string }) {
  const { t } = useI18n();
  const key = useRef(newIdempotencyKey());
  return (
    <PickAndSubmit
      title={t("reschedule.title")}
      queryKey={["reschedule", id]}
      appointmentId={id}
      loadDates={() =>
        call(
          api.GET("/api/app/v1/client/appointments/{appointment_id}/reschedule/dates", {
            params: { path: { appointment_id: id } },
          }),
        )
      }
      loadSlots={(date) =>
        call(
          api.GET("/api/app/v1/client/appointments/{appointment_id}/reschedule/slots", {
            params: { path: { appointment_id: id }, query: { date } },
          }),
        )
      }
      submit={(slot) =>
        call(
          api.POST("/api/app/v1/client/appointments/{appointment_id}/reschedule", {
            params: { path: { appointment_id: id }, header: { "Idempotency-Key": key.current } },
            body: { start_at: slot.start_at },
          }),
        )
      }
    />
  );
}

/** Answer the master's alternatives with a time of the client's own. */
export function Alternative({ proposalId, appointmentId }: { proposalId: string; appointmentId: string }) {
  const { t } = useI18n();
  const key = useRef(newIdempotencyKey());
  return (
    <PickAndSubmit
      title={t("alternative.title")}
      queryKey={["alternative", proposalId]}
      appointmentId={appointmentId}
      loadDates={() =>
        call(
          api.GET("/api/app/v1/client/proposals/{proposal_id}/alternative/dates", {
            params: { path: { proposal_id: proposalId } },
          }),
        )
      }
      loadSlots={(date) =>
        call(
          api.GET("/api/app/v1/client/proposals/{proposal_id}/alternative/slots", {
            params: { path: { proposal_id: proposalId }, query: { date } },
          }),
        )
      }
      submit={(slot) =>
        call(
          api.POST("/api/app/v1/client/proposals/{proposal_id}/alternative", {
            params: { path: { proposal_id: proposalId }, header: { "Idempotency-Key": key.current } },
            body: { start_at: slot.start_at },
          }),
        )
      }
    />
  );
}

function PickAndSubmit({
  title,
  queryKey,
  appointmentId,
  loadDates,
  loadSlots,
  submit,
}: {
  title: string;
  queryKey: readonly unknown[];
  appointmentId: string;
  loadDates: Parameters<typeof DateSlotPicker>[0]["loadDates"];
  loadSlots: Parameters<typeof DateSlotPicker>[0]["loadSlots"];
  submit: (slot: SlotOption) => Promise<{ appointment: AppointmentDetail; requires_master_confirmation: boolean }>;
}) {
  const { language, t } = useI18n();
  const { platform } = useSession();
  const { reset } = useNavigation();
  const queryClient = useQueryClient();
  const send = useMutation({
    mutationFn: submit,
    onSuccess: (result) => {
      platform.haptic("success");
      // The answer already holds the updated booking: show it at once, no stale flash.
      queryClient.setQueryData(["appointment", appointmentId], result.appointment);
      void queryClient.invalidateQueries({ queryKey: ["appointments"] });
    },
    onError: () => platform.haptic("error"),
  });

  if (send.isSuccess) {
    return (
      <Screen key="done">
        <div className="success">
          <span className="success-mark">
            <Icon name="check" size={38} />
          </span>
          <p className="success-title">
            {t(send.data.requires_master_confirmation ? "reschedule.doneRequested" : "reschedule.doneMoved")}
          </p>
        </div>
        <Button onClick={() => reset({ name: "appointment", id: appointmentId })}>
          {t("booking.toMyBookings")}
        </Button>
      </Screen>
    );
  }
  return (
    <Screen title={title}>
      {send.isError ? <Notice kind="error">{errorMessage(language, send.error)}</Notice> : null}
      {send.isPending ? <Loading rows={1} /> : null}
      <DateSlotPicker
        queryKey={queryKey}
        loadDates={loadDates}
        loadSlots={loadSlots}
        onPick={(slot) => {
          if (!send.isPending) send.mutate(slot);
        }}
      />
    </Screen>
  );
}
