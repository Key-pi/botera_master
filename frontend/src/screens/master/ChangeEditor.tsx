import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useRef, useState } from "react";

import { api, call, newIdempotencyKey, type MasterAppointment, type MasterService } from "../../api/client";
import { BottomBar, Button, Card, ErrorView, Field, Loading, Notice, Screen } from "../../components/ui";
import { errorMessage, useI18n } from "../../i18n";
import { formatMoney, moneyInputValue, parseMoneyInput } from "../../shared/format";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";

interface DraftLine {
  serviceId: string | null;
  name: string;
  description: string;
  price: string;
  duration: string;
}

/** Edit services, prices, durations, and the comment; the server decides proposal vs. direct save. */
export function ChangeEditor({ id }: { id: string }) {
  const { t } = useI18n();
  const detail = useQuery({
    queryKey: ["master", "appointment", id],
    queryFn: () =>
      call(api.GET("/api/app/v1/master/appointments/{appointment_id}", { params: { path: { appointment_id: id } } })),
  });
  const services = useQuery({
    queryKey: ["master", "services"],
    queryFn: () => call(api.GET("/api/app/v1/master/services")),
  });
  if (detail.isPending || services.isPending) return <Screen title={t("change.title")}><Loading /></Screen>;
  if (detail.isError) return <Screen><ErrorView error={detail.error} onRetry={() => detail.refetch()} /></Screen>;
  if (services.isError) return <Screen><ErrorView error={services.error} onRetry={() => services.refetch()} /></Screen>;
  return <Editor appointment={detail.data} services={services.data} />;
}

function Editor({ appointment, services }: { appointment: MasterAppointment; services: MasterService[] }) {
  const { language, t } = useI18n();
  const { platform } = useSession();
  const { back } = useNavigation();
  const queryClient = useQueryClient();
  const key = useRef(newIdempotencyKey());
  const direct = !appointment.actions.can_propose_changes && appointment.actions.can_change_directly;
  const [lines, setLines] = useState<DraftLine[]>(() =>
    appointment.lines.map((line) => ({
      serviceId: line.service_id ?? null,
      name: line.name,
      description: line.description,
      price: moneyInputValue(line.price_amount),
      duration: String(line.duration_minutes),
    })),
  );
  const [comment, setComment] = useState(appointment.comment);
  const [message, setMessage] = useState("");
  const [adding, setAdding] = useState("");

  const parsed = useMemo(
    () =>
      lines.map((line) => ({
        line,
        price: parseMoneyInput(line.price),
        duration: Number.parseInt(line.duration, 10),
      })),
    [lines],
  );
  const valid = parsed.length > 0 && parsed.every((item) => item.price !== null && item.duration > 0);
  const total = parsed.reduce((sum, item) => sum + (item.price ?? 0), 0);

  const edit = (index: number, patch: Partial<DraftLine>) => {
    key.current = newIdempotencyKey();
    setLines((current) => current.map((line, at) => (at === index ? { ...line, ...patch } : line)));
  };
  const remove = (index: number) => {
    key.current = newIdempotencyKey();
    setLines((current) => current.filter((_, at) => at !== index));
  };
  const add = (serviceId: string) => {
    const service = services.find((item) => item.id === serviceId);
    if (!service) return;
    key.current = newIdempotencyKey();
    setLines((current) => [
      ...current,
      {
        serviceId: service.id,
        name: service.name,
        description: service.description,
        price: moneyInputValue(service.price_amount),
        duration: String(service.duration_minutes),
      },
    ]);
    setAdding("");
  };

  const send = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/app/v1/master/appointments/{appointment_id}/changes", {
          params: { path: { appointment_id: appointment.id }, header: { "Idempotency-Key": key.current } },
          body: {
            lines: parsed.map(({ line, price, duration }) => ({
              service_id: line.serviceId,
              name: line.name,
              description: line.description,
              price_amount: price ?? 0,
              duration_minutes: duration,
            })),
            comment: comment.trim(),
            message: message.trim(),
          },
        }),
      ),
    onSuccess: (result) => {
      platform.haptic("success");
      queryClient.setQueryData(["master", "appointment", appointment.id], result.appointment);
      void queryClient.invalidateQueries({ queryKey: ["master", "calendar"] });
      back();
    },
    onError: () => platform.haptic("error"),
  });

  return (
    <Screen title={t("change.title")}>
      <Notice>{t(direct ? "change.hintDirect" : "change.hintProposal")}</Notice>
      {lines.map((line, index) => (
        <Card key={index}>
          <span className="line">
            <span className="card-title">{line.name}</span>
            <Button variant="plain" onClick={() => remove(index)}>
              {t("change.remove")}
            </Button>
          </span>
          <div className="row">
            <Field label={t("change.price")}>
              <input
                className="input"
                inputMode="decimal"
                value={line.price}
                onChange={(event) => edit(index, { price: event.target.value })}
              />
            </Field>
            <Field label={t("change.duration")}>
              <input
                className="input"
                inputMode="numeric"
                value={line.duration}
                onChange={(event) => edit(index, { duration: event.target.value.replace(/\D/g, "") })}
              />
            </Field>
          </div>
          {parseMoneyInput(line.price) === null ? (
            <span className="small notice-error">{t("change.invalidMoney")}</span>
          ) : null}
        </Card>
      ))}
      <Field label={t("change.addService")}>
        <select className="input" value={adding} onChange={(event) => add(event.target.value)}>
          <option value="">{t("change.chooseService")}</option>
          {services.map((service) => (
            <option key={service.id} value={service.id}>
              {service.category_name} · {service.name} · {formatMoney(service.price_amount, service.currency, language)}
            </option>
          ))}
        </select>
      </Field>
      <Field label={t("change.comment")}>
        <textarea
          className="input"
          rows={2}
          maxLength={1000}
          value={comment}
          onChange={(event) => {
            key.current = newIdempotencyKey();
            setComment(event.target.value);
          }}
        />
      </Field>
      <Field label={t(direct ? "change.reason" : "change.message")}>
        <textarea
          className="input"
          rows={2}
          maxLength={1000}
          value={message}
          onChange={(event) => {
            key.current = newIdempotencyKey();
            setMessage(event.target.value);
          }}
        />
      </Field>
      {send.isError ? <Notice kind="error">{errorMessage(language, send.error)}</Notice> : null}
      <BottomBar>
        <span className="bottom-total">
          <span className="bottom-total-amount">{formatMoney(total, appointment.currency, language)}</span>
        </span>
        <Button disabled={!valid} busy={send.isPending} onClick={() => send.mutate()}>
          {t(direct ? "change.submitDirect" : "change.submitProposal")}
        </Button>
      </BottomBar>
    </Screen>
  );
}
