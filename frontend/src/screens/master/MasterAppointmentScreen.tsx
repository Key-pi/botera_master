import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError, api, call, type MasterAppointment, type PenaltyOffer } from "../../api/client";
import { Icon } from "../../components/icons";
import { Badge, Button, Card, ErrorView, Field, Loading, Notice, Screen, Section, Ticket, statusTone } from "../../components/ui";
import { errorMessage, useI18n, type MessageKey } from "../../i18n";
import { formatDate, formatDateTime, formatMoney } from "../../shared/format";
import { TicketTime } from "../AppointmentCard";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";
import { staffOf } from "../../shared/staff";
import { masterStatusKey } from "./MasterHome";
import { ActivitySection, FailedNotificationsSection } from "./Delivery";

/**
 * Codes that mean "what you saw changed": reload the card so the buttons match the current
 * state (a refused repeat after a lost answer, or a change made in the bot meanwhile).
 */
const STALE_CODES = new Set(["proposal_outdated", "request_outdated", "debts_changed", "validation_error", "not_found"]);

/**
 * The master's appointment card. Every button comes from `actions` in the API answer
 * (the shared `appointment_actions`), so the card offers what the bot and admin offer.
 */
export function MasterAppointmentScreen({ id }: { id: string }) {
  const { language, t } = useI18n();
  const { me, timeZone, platform } = useSession();
  const { push } = useNavigation();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const [panel, setPanel] = useState<string | null>(null);
  const key = ["master", "appointment", id];
  const detail = useQuery({
    queryKey: key,
    queryFn: () =>
      call(api.GET("/api/app/v1/master/appointments/{appointment_id}", { params: { path: { appointment_id: id } } })),
  });

  const act = useMutation({
    mutationFn: async ({ run }: { run: () => Promise<MasterAppointment>; done: MessageKey }) => run(),
    onSuccess: (data, { done }) => {
      queryClient.setQueryData(key, data);
      void queryClient.invalidateQueries({ queryKey: ["master"], predicate: (query) => query.queryKey[1] !== "appointment" });
      setNotice(t(done));
      setPanel(null);
      platform.haptic("success");
    },
    onError: (error) => {
      platform.haptic("error");
      if (error instanceof ApiError && STALE_CODES.has(error.code)) void detail.refetch();
    },
  });
  const run = (done: MessageKey, request: () => Promise<MasterAppointment>, question?: string) => {
    void (async () => {
      if (question && !(await platform.confirm(question))) return;
      setNotice(null);
      act.mutate({ run: request, done });
    })();
  };

  if (detail.isPending) return <Screen><Loading /></Screen>;
  if (detail.isError) return <Screen><ErrorView error={detail.error} onRetry={() => detail.refetch()} /></Screen>;
  const appointment = detail.data;
  const { actions } = appointment;
  const money = (amount: number, currency = appointment.currency) => formatMoney(amount, currency, language);
  const path = { appointment_id: id };

  const setStatus = (target: string, reason = "") =>
    call(api.POST("/api/app/v1/master/appointments/{appointment_id}/status", { params: { path }, body: { target, reason } }));

  return (
    <Screen>
      <Ticket
        time={<TicketTime startAt={appointment.start_at} endAt={appointment.end_at} />}
        date={formatDate(appointment.start_at, timeZone, language)}
        status={<Badge tone={statusTone(appointment.status)}>{t(masterStatusKey(appointment.status))}</Badge>}
      >
        <span className="card-title">{appointment.client.name}</span>
        {appointment.client.phone ? (
          <a className="link client-contact" href={`tel:${appointment.client.phone}`}>
            <Icon name="phone" size={18} />
            {appointment.client.phone}
          </a>
        ) : null}
        {appointment.client.telegram_username ? (
          <span className="muted">@{appointment.client.telegram_username}</span>
        ) : null}
        {!appointment.client.reachable ? <span className="muted small">{t("mcard.notReachable")}</span> : null}
        {staffOf(me).masters.length > 1 && appointment.master_name ? (
          <span className="muted">{t("mcard.master", { name: appointment.master_name })}</span>
        ) : null}
      </Ticket>
      {notice ? <Notice kind="success">{notice}</Notice> : null}
      {act.isError ? <Notice kind="error">{errorMessage(language, act.error)}</Notice> : null}
      {appointment.failed_notifications?.length ? (
        <FailedNotificationsSection
          items={appointment.failed_notifications}
          onResent={() => setNotice(t("failed.queued"))}
        />
      ) : null}

      {appointment.client_request?.options[0] ? (
        <Card tone="warn">
          <span className="card-title">
            {t("mcard.clientRequest", {
              time: formatDateTime(appointment.client_request.options[0].start_at, timeZone, language),
            })}
          </span>
          <div className="row">
            <Button
              busy={act.isPending}
              onClick={() =>
                run("mcard.requestAccepted", () =>
                  call(
                    api.POST("/api/app/v1/master/proposals/{proposal_id}/accept", {
                      params: { path: { proposal_id: appointment.client_request!.id } },
                    }),
                  ),
                )
              }
            >
              {t("mcard.acceptRequest")}
            </Button>
            <Button
              variant="secondary"
              busy={act.isPending}
              onClick={() =>
                run("mcard.requestDeclined", () =>
                  call(
                    api.POST("/api/app/v1/master/proposals/{proposal_id}/decline", {
                      params: { path: { proposal_id: appointment.client_request!.id } },
                    }),
                  ),
                )
              }
            >
              {t("mcard.declineRequest")}
            </Button>
          </div>
        </Card>
      ) : null}

      {appointment.master_proposal ? (
        <Card tone="accent">
          <span className="card-title">{t("mcard.yourProposal")}</span>
          {appointment.master_proposal.options.map((option) => (
            <span key={option.id} className="line small">
              <span>{formatDateTime(option.start_at, timeZone, language)}</span>
              <span>{money(option.total_amount, option.currency)}</span>
            </span>
          ))}
          <Button
            variant="secondary"
            busy={act.isPending}
            onClick={() =>
              run("mcard.withdrawn", () =>
                call(
                  api.POST("/api/app/v1/master/proposals/{proposal_id}/withdraw", {
                    params: { path: { proposal_id: appointment.master_proposal!.id } },
                  }),
                ),
              )
            }
          >
            {t("mcard.withdraw")}
          </Button>
        </Card>
      ) : null}

      <Section title={t("detail.services")}>
        <div className="card-body">
          {appointment.lines.map((line, index) => (
            <span key={index} className="line">
              <span>{line.name}</span>
              <span>{money(line.price_amount)}</span>
            </span>
          ))}
          <span className="line line-total">
            <span>{t("booking.total")}</span>
            <span>{money(appointment.total_amount)}</span>
          </span>
          {appointment.penalties_total_amount ? (
            <span className="muted small">
              {t("detail.debts")}: {money(appointment.penalties_total_amount)}
            </span>
          ) : null}
        </div>
      </Section>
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
      <PrivateNote
        key={appointment.private_note}
        note={appointment.private_note}
        busy={act.isPending}
        onSave={(note) =>
          run("mcard.noteSaved", () =>
            call(api.PUT("/api/app/v1/master/appointments/{appointment_id}/note", { params: { path }, body: { note } })),
          )
        }
      />

      <div className="stack">
        {actions.status_targets.includes("confirmed") ? (
          <Button busy={act.isPending} onClick={() => run("mcard.statusChanged", () => setStatus("confirmed"))}>
            {t("mcard.confirm")}
          </Button>
        ) : null}
        {actions.status_targets.includes("completed") ? (
          <Button
            busy={act.isPending}
            onClick={() => run("mcard.statusChanged", () => setStatus("completed"), t("mcard.ask.completed"))}
          >
            {t("mcard.complete")}
          </Button>
        ) : null}
        {actions.status_targets.includes("no_show") ? (
          <Button
            variant="secondary"
            busy={act.isPending}
            onClick={() => run("mcard.statusChanged", () => setStatus("no_show"), t("mcard.ask.no_show"))}
          >
            {t("mcard.noShow")}
          </Button>
        ) : null}
        {actions.can_propose_time ? (
          <Button variant="secondary" onClick={() => push({ name: "masterTimes", id })}>
            {t("mcard.proposeTime")}
          </Button>
        ) : null}
        {actions.can_propose_changes || actions.can_change_directly ? (
          <Button variant="secondary" onClick={() => push({ name: "masterChange", id })}>
            {t("mcard.change")}
          </Button>
        ) : null}
        {actions.can_move_master ? (
          panel === "move" ? (
            <MoveMasterPanel
              id={id}
              busy={act.isPending}
              onCancel={() => setPanel(null)}
              onMove={(master) =>
                run(
                  "mcard.moved",
                  () =>
                    call(
                      api.POST("/api/app/v1/master/appointments/{appointment_id}/move-master", {
                        params: { path },
                        body: { master_id: master.id, reason: "" },
                      }),
                    ),
                  t("mcard.ask.move", { master: master.name }),
                )
              }
            />
          ) : (
            <Button variant="secondary" onClick={() => setPanel("move")}>
              {t("mcard.moveMaster")}
            </Button>
          )
        ) : null}
        {actions.penalty_offers.map((offer) => (
          <PenaltyButton
            key={offer.reason}
            offer={offer}
            open={panel === `penalty:${offer.reason}`}
            busy={act.isPending}
            onOpen={() => setPanel(`penalty:${offer.reason}`)}
            onCharge={(lateBy) =>
              run(
                "mcard.penaltyCharged",
                () =>
                  call(
                    api.POST("/api/app/v1/master/appointments/{appointment_id}/penalties", {
                      params: { path },
                      body: { reason: offer.reason, late_by_minutes: lateBy ?? null, note: "" },
                    }),
                  ),
                lateBy === undefined ? t("mcard.ask.penalty", { amount: money(offer.amount, offer.currency) }) : undefined,
              )
            }
          />
        ))}
        {actions.applicable_debts.length ? (
          <Button
            variant="secondary"
            busy={act.isPending}
            onClick={() => {
              const total = actions.applicable_debts.reduce((sum, item) => sum + item.amount, 0);
              run(
                "mcard.debtsAdded",
                () =>
                  call(
                    api.POST("/api/app/v1/master/appointments/{appointment_id}/debts", {
                      params: { path },
                      body: { fingerprint: actions.debts_fingerprint },
                    }),
                  ),
                t("mcard.ask.debts", { amount: money(total) }),
              );
            }}
          >
            {t("mcard.addDebts", {
              amount: money(actions.applicable_debts.reduce((sum, item) => sum + item.amount, 0)),
            })}
          </Button>
        ) : null}
        {actions.applied_penalty_amount ? (
          <Button
            variant="secondary"
            busy={act.isPending}
            onClick={() =>
              run(
                "mcard.settled",
                () =>
                  call(
                    api.POST("/api/app/v1/master/appointments/{appointment_id}/penalties/settle", { params: { path } }),
                  ),
                t("mcard.ask.settle", { amount: money(actions.applied_penalty_amount) }),
              )
            }
          >
            {t("mcard.settle", { amount: money(actions.applied_penalty_amount) })}
          </Button>
        ) : null}
        {actions.outdated_penalties.map((penalty) => (
          <Button
            key={penalty.id}
            variant="secondary"
            busy={act.isPending}
            onClick={() =>
              run(
                "mcard.waived",
                () =>
                  call(
                    api.POST("/api/app/v1/master/penalties/{penalty_id}/waive-outdated", {
                      params: { path: { penalty_id: penalty.id } },
                    }),
                  ),
                t("mcard.ask.waive", { amount: money(penalty.amount, penalty.currency) }),
              )
            }
          >
            {t("mcard.waive", {
              reason: t(`penaltyReason.${penalty.reason}` as MessageKey),
              amount: money(penalty.amount, penalty.currency),
            })}
          </Button>
        ))}
        {actions.status_targets.includes("cancelled_by_master") ? (
          <ReasonPanel
            open={panel === "cancel"}
            label={t(appointment.status === "requested" ? "mcard.decline" : "mcard.cancel")}
            busy={act.isPending}
            onOpen={() => setPanel("cancel")}
            onSubmit={(reason) => run("mcard.statusChanged", () => setStatus("cancelled_by_master", reason))}
          />
        ) : null}
        {actions.correction_targets.length ? (
          <CorrectionPanel
            open={panel === "correct"}
            targets={actions.correction_targets}
            busy={act.isPending}
            onOpen={() => setPanel("correct")}
            onSubmit={(body) =>
              run("mcard.corrected", () =>
                call(
                  api.POST("/api/app/v1/master/appointments/{appointment_id}/correct-status", {
                    params: { path },
                    body,
                  }),
                ),
              )
            }
          />
        ) : null}
      </div>
      <ActivitySection items={appointment.activity ?? []} />
    </Screen>
  );
}

function PrivateNote({ note, busy, onSave }: { note: string; busy: boolean; onSave: (note: string) => void }) {
  const { t } = useI18n();
  const [value, setValue] = useState(note);
  return (
    <Card>
      <Field label={t("mcard.privateNote")}>
        <textarea className="input" rows={2} maxLength={2000} value={value} onChange={(event) => setValue(event.target.value)} />
      </Field>
      {value !== note ? (
        <Button variant="secondary" busy={busy} onClick={() => onSave(value)}>
          {t("mcard.saveNote")}
        </Button>
      ) : null}
    </Card>
  );
}

/**
 * Salon: masters who can take the booking now (the shared `master_move_options`, so the
 * same list as in the bot and admin). The time, services and price stay.
 */
function MoveMasterPanel({
  id,
  busy,
  onMove,
  onCancel,
}: {
  id: string;
  busy: boolean;
  onMove: (master: { id: string; name: string }) => void;
  onCancel: () => void;
}) {
  const { t } = useI18n();
  const options = useQuery({
    queryKey: ["master", "move-masters", id],
    gcTime: 0,
    queryFn: () =>
      call(
        api.GET("/api/app/v1/master/appointments/{appointment_id}/move-masters", {
          params: { path: { appointment_id: id } },
        }),
      ),
  });
  return (
    <Card>
      <span className="muted small">{t("mcard.moveHint")}</span>
      {options.isPending ? (
        <Loading rows={2} />
      ) : options.isError ? (
        <ErrorView error={options.error} onRetry={() => options.refetch()} />
      ) : options.data.masters.length ? (
        options.data.masters.map((master) => (
          <Button key={master.id} variant="secondary" busy={busy} onClick={() => onMove(master)}>
            {master.name}
          </Button>
        ))
      ) : (
        <Notice>{t(`mcard.moveBlocked.${options.data.blocked || "no_free_master"}` as MessageKey)}</Notice>
      )}
      <Button variant="plain" onClick={onCancel}>
        {t("app.back")}
      </Button>
    </Card>
  );
}

function PenaltyButton({
  offer,
  open,
  busy,
  onOpen,
  onCharge,
}: {
  offer: PenaltyOffer;
  open: boolean;
  busy: boolean;
  onOpen: () => void;
  onCharge: (lateBy?: number) => void;
}) {
  const { language, t } = useI18n();
  const [minutes, setMinutes] = useState("");
  const label = t(`mcard.penalty.${offer.reason}` as MessageKey, {
    amount: formatMoney(offer.amount, offer.currency, language),
  });
  if (offer.reason !== "late_arrival") {
    return (
      <Button variant="secondary" busy={busy} onClick={() => onCharge()}>
        {label}
      </Button>
    );
  }
  if (!open) {
    return (
      <Button variant="secondary" onClick={onOpen}>
        {label}
      </Button>
    );
  }
  const value = Number.parseInt(minutes, 10);
  return (
    <Card>
      <Field label={t("mcard.lateMinutes", { threshold: offer.threshold_minutes ?? 0 })}>
        <input
          className="input"
          inputMode="numeric"
          value={minutes}
          onChange={(event) => setMinutes(event.target.value.replace(/\D/g, ""))}
        />
      </Field>
      <Button busy={busy} disabled={!(value > 0)} onClick={() => onCharge(value)}>
        {t("mcard.chargePenalty")}
      </Button>
    </Card>
  );
}

function ReasonPanel({
  open,
  label,
  busy,
  onOpen,
  onSubmit,
}: {
  open: boolean;
  label: string;
  busy: boolean;
  onOpen: () => void;
  onSubmit: (reason: string) => void;
}) {
  const { t } = useI18n();
  const [reason, setReason] = useState("");
  if (!open) {
    return (
      <Button variant="danger" onClick={onOpen}>
        {label}
      </Button>
    );
  }
  return (
    <Card>
      <Field label={t("mcard.reasonForClient")}>
        <textarea className="input" rows={2} maxLength={1000} value={reason} onChange={(event) => setReason(event.target.value)} />
      </Field>
      <Button variant="danger" busy={busy} onClick={() => onSubmit(reason)}>
        {label}
      </Button>
    </Card>
  );
}

function CorrectionPanel({
  open,
  targets,
  busy,
  onOpen,
  onSubmit,
}: {
  open: boolean;
  targets: string[];
  busy: boolean;
  onOpen: () => void;
  onSubmit: (body: { target: string; reason: string; client_message: string }) => void;
}) {
  const { t } = useI18n();
  const [target, setTarget] = useState("");
  const [reason, setReason] = useState("");
  const [message, setMessage] = useState("");
  if (!open) {
    return (
      <Button variant="plain" onClick={onOpen}>
        {t("mcard.correct")}
      </Button>
    );
  }
  return (
    <Card>
      <Field label={t("mcard.correctTo")}>
        <select className="input" value={target} onChange={(event) => setTarget(event.target.value)}>
          <option value="">{t("mcard.chooseStatus")}</option>
          {targets.map((item) => (
            <option key={item} value={item}>
              {t(masterStatusKey(item))}
            </option>
          ))}
        </select>
      </Field>
      <Field label={t("mcard.correctReason")}>
        <textarea className="input" rows={2} maxLength={500} value={reason} onChange={(event) => setReason(event.target.value)} />
      </Field>
      <Field label={t("mcard.correctClientMessage")}>
        <textarea className="input" rows={2} maxLength={1000} value={message} onChange={(event) => setMessage(event.target.value)} />
      </Field>
      <Button
        busy={busy}
        disabled={!target || !reason.trim()}
        onClick={() => onSubmit({ target, reason: reason.trim(), client_message: message.trim() })}
      >
        {t("mcard.correct")}
      </Button>
    </Card>
  );
}
