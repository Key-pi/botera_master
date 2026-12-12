import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, call, type AppointmentDetail as Detail, type Proposal } from "../api/client";
import { Badge, Button, Card, ErrorView, Loading, Notice, Screen, Section, Ticket, statusTone } from "../components/ui";
import { errorMessage, useI18n } from "../i18n";
import { formatDate, formatDateTime, formatMoney, formatTimeRange } from "../shared/format";
import { useNavigation } from "../shared/navigation";
import { useSession } from "../shared/session";
import { statusKey, TicketTime, useMasterName } from "./AppointmentCard";

export function AppointmentDetail({ id }: { id: string }) {
  const { language, t } = useI18n();
  const { timeZone, platform } = useSession();
  const { push } = useNavigation();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const key = ["appointment", id];
  const detail = useQuery({
    queryKey: key,
    queryFn: () =>
      call(api.GET("/api/app/v1/client/appointments/{appointment_id}", { params: { path: { appointment_id: id } } })),
  });

  const updated = (data: Detail, message: string) => {
    queryClient.setQueryData(key, data);
    void queryClient.invalidateQueries({ queryKey: ["appointments"] });
    setNotice(message);
    platform.haptic("success");
  };

  const cancel = useMutation({
    mutationFn: async () => {
      const policy = await call(
        api.GET("/api/app/v1/client/appointments/{appointment_id}/cancellation", {
          params: { path: { appointment_id: id } },
        }),
      );
      if (!policy.allowed) {
        setNotice(t("cancel.blocked"));
        return null;
      }
      const question = policy.requires_penalty_confirmation
        ? t("cancel.penalty", {
            amount: formatMoney(policy.penalty_amount, policy.currency, language),
            hours: policy.deadline_hours,
          })
        : t("cancel.confirm");
      if (!(await platform.confirm(question))) return null;
      return call(
        api.POST("/api/app/v1/client/appointments/{appointment_id}/cancel", {
          params: { path: { appointment_id: id } },
          body: { accept_late_penalty: policy.requires_penalty_confirmation },
        }),
      );
    },
    onSuccess: (result) => {
      if (!result) return;
      updated(
        result.appointment,
        result.penalty_amount
          ? t("cancel.donePenalty", {
              amount: formatMoney(result.penalty_amount, result.appointment.currency, language),
            })
          : t("cancel.done"),
      );
    },
  });

  const masterName = useMasterName(detail.data ?? {});
  if (detail.isPending) return <Screen><Loading /></Screen>;
  if (detail.isError) return <Screen><ErrorView error={detail.error} onRetry={() => detail.refetch()} /></Screen>;
  const appointment = detail.data;

  return (
    <Screen>
      <Ticket
        label={masterName || undefined}
        time={<TicketTime startAt={appointment.start_at} endAt={appointment.end_at} />}
        date={formatDate(appointment.start_at, timeZone, language)}
        status={<Badge tone={statusTone(appointment.status)}>{t(statusKey(appointment.status))}</Badge>}
      >
        {appointment.lines.map((line, index) => (
          <span key={index} className="line">
            <span>{line.name}</span>
            <span>{formatMoney(line.price_amount, appointment.currency, language)}</span>
          </span>
        ))}
        <span className="line line-total">
          <span>{t("detail.total")}</span>
          <span>{formatMoney(appointment.total_amount, appointment.currency, language)}</span>
        </span>
        {appointment.penalties_total_amount ? (
          <span className="muted small">
            {t("detail.debts")}: {formatMoney(appointment.penalties_total_amount, appointment.currency, language)}
          </span>
        ) : null}
      </Ticket>
      {notice ? <Notice kind="success">{notice}</Notice> : null}
      {appointment.master_proposal ? (
        <ProposalCard
          proposal={appointment.master_proposal}
          appointmentId={appointment.id}
          onAnswered={(data) => updated(data, t("reschedule.doneMoved"))}
        />
      ) : null}
      {appointment.own_request?.options[0] ? (
        <Notice>
          {t("detail.ownRequest", {
            time: formatDateTime(appointment.own_request.options[0].start_at, timeZone, language),
          })}
        </Notice>
      ) : null}
      {appointment.comment ? (
        <Section title={t("detail.comment")}>
          <p className="cell pre">{appointment.comment}</p>
        </Section>
      ) : null}
      {appointment.client_visible_reason ? (
        <Section title={t("detail.reason")}>
          <p className="cell pre">{appointment.client_visible_reason}</p>
        </Section>
      ) : null}
      {cancel.isError ? <Notice kind="error">{errorMessage(language, cancel.error)}</Notice> : null}
      <div className="stack">
        {appointment.actions.can_reschedule ? (
          <Button
            variant="secondary"
            icon="calendar"
            onClick={() => push({ name: "reschedule", id: appointment.id })}
          >
            {t("detail.reschedule")}
          </Button>
        ) : null}
        {appointment.actions.can_cancel ? (
          <Button variant="danger" busy={cancel.isPending} onClick={() => cancel.mutate()}>
            {t("detail.cancel")}
          </Button>
        ) : null}
      </div>
    </Screen>
  );
}

function ProposalCard({
  proposal,
  appointmentId,
  onAnswered,
}: {
  proposal: Proposal;
  appointmentId: string;
  onAnswered: (data: Detail) => void;
}) {
  const { language, t } = useI18n();
  const { timeZone } = useSession();
  const { push } = useNavigation();
  const accept = useMutation({
    mutationFn: (optionId: number) =>
      call(
        api.POST("/api/app/v1/client/proposals/{proposal_id}/accept", {
          params: { path: { proposal_id: proposal.id } },
          body: { option_id: optionId },
        }),
      ),
    onSuccess: onAnswered,
  });
  const decline = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/app/v1/client/proposals/{proposal_id}/decline", {
          params: { path: { proposal_id: proposal.id } },
        }),
      ),
    onSuccess: onAnswered,
  });
  const busy = accept.isPending || decline.isPending;
  const error = accept.error ?? decline.error;

  return (
    <Card tone="accent">
      <span className="card-title">
        {t(proposal.type === "appointment_change" ? "detail.proposalChange" : "detail.proposalTitle")}
      </span>
      {proposal.message ? <span className="pre">{proposal.message}</span> : null}
      <span className="muted small">
        {t("detail.proposalExpires", { time: formatDateTime(proposal.expires_at, timeZone, language) })}
      </span>
      {proposal.options.map((option) => (
        <div key={option.id} className="option-block">
          <span className="stack-tight">
            <span className="time-range">{formatTimeRange(option.start_at, option.end_at, timeZone, language)}</span>
            <span className="muted small date-label">{formatDate(option.start_at, timeZone, language)}</span>
          </span>
          {proposal.type === "appointment_change"
            ? option.lines.map((line, index) => (
                <span key={index} className="line small">
                  <span>{line.name}</span>
                  <span>{formatMoney(line.price_amount, option.currency, language)}</span>
                </span>
              ))
            : null}
          <span className="line small">
            <span>{t("detail.total")}</span>
            <span>{formatMoney(option.total_amount, option.currency, language)}</span>
          </span>
          {option.comment ? <span className="pre small">{option.comment}</span> : null}
          <Button busy={busy} onClick={() => accept.mutate(option.id)}>
            {t("detail.accept")}
          </Button>
        </div>
      ))}
      {error ? <Notice kind="error">{errorMessage(language, error)}</Notice> : null}
      {proposal.type === "requested_alternatives" ? (
        <Button
          variant="secondary"
          disabled={busy}
          onClick={() => push({ name: "alternative", proposalId: proposal.id, appointmentId })}
        >
          {t("detail.otherTime")}
        </Button>
      ) : null}
      <Button variant="plain" busy={decline.isPending} disabled={busy} onClick={() => decline.mutate()}>
        {t("detail.decline")}
      </Button>
    </Card>
  );
}
