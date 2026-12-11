import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useRef, useState } from "react";

import { api, call, newIdempotencyKey, type SlotOption } from "../api/client";
import { DateSlotPicker } from "../components/DateSlotPicker";
import { BottomBar, Button, Card, ErrorView, Field, Loading, Notice, Screen } from "../components/ui";
import { errorMessage, useI18n } from "../i18n";
import { formatDateTime, formatDuration, formatMoney } from "../shared/format";
import { useNavigation } from "../shared/navigation";
import { useSession } from "../shared/session";

type Step = "services" | "time" | "confirm" | "done";

export function Booking() {
  const { language, t } = useI18n();
  const { timeZone, refreshMe, platform } = useSession();
  const { reset } = useNavigation();
  const queryClient = useQueryClient();
  const [step, setStep] = useState<Step>("services");
  const [selected, setSelected] = useState<string[]>([]);
  const [slot, setSlot] = useState<SlotOption | null>(null);
  const [comment, setComment] = useState("");
  const [phone, setPhone] = useState("");
  // One key per confirmation; a retry after a network error reuses it (no double booking).
  const idempotencyKey = useRef(newIdempotencyKey());

  const catalog = useQuery({
    queryKey: ["catalog"],
    queryFn: () => call(api.GET("/api/app/v1/client/catalog")),
  });
  const summary = useQuery({
    queryKey: ["summary", selected],
    queryFn: () =>
      call(api.POST("/api/app/v1/client/booking/summary", { body: { service_ids: selected } })),
    enabled: selected.length > 0,
  });
  const services = useMemo(() => selected.join(","), [selected]);
  const needsPhone = summary.data?.missing_profile_fields.includes("phone") ?? false;

  const book = useMutation({
    mutationFn: async () => {
      if (needsPhone) {
        refreshMe(await call(api.PATCH("/api/app/v1/client/profile", { body: { phone } })));
      }
      return call(
        api.POST("/api/app/v1/client/bookings", {
          body: { service_ids: selected, start_at: slot?.start_at ?? "", comment },
          params: { header: { "Idempotency-Key": idempotencyKey.current } },
        }),
      );
    },
    onSuccess: (result) => {
      platform.haptic("success");
      queryClient.setQueryData(["appointment", result.appointment.id], result.appointment);
      void queryClient.invalidateQueries({ queryKey: ["appointments"] });
      setStep("done");
    },
    onError: () => platform.haptic("error"),
  });

  const toggle = (id: string) =>
    setSelected((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current, id]));

  if (step === "done" && book.data) {
    return (
      <Screen title={t("booking.confirmTitle")}>
        <Notice kind="success">
          {t(book.data.requires_master_confirmation ? "booking.doneRequested" : "booking.doneConfirmed")}
        </Notice>
        <Button onClick={() => reset({ name: "appointment", id: book.data.appointment.id })}>
          {t("booking.toMyBookings")}
        </Button>
      </Screen>
    );
  }

  if (step === "time") {
    return (
      <Screen>
        <DateSlotPicker
          queryKey={["booking", services]}
          loadDates={() =>
            call(api.GET("/api/app/v1/client/booking/dates", { params: { query: { services } } }))
          }
          loadSlots={(date) =>
            call(api.GET("/api/app/v1/client/booking/slots", { params: { query: { services, date } } }))
          }
          onPick={(picked) => {
            setSlot(picked);
            idempotencyKey.current = newIdempotencyKey();
            setStep("confirm");
          }}
        />
        <Button variant="plain" onClick={() => setStep("services")}>
          {t("app.back")}
        </Button>
      </Screen>
    );
  }

  if (step === "confirm" && slot && summary.data) {
    return (
      <Screen title={t("booking.confirmTitle")}>
        <Card>
          <span className="card-title">{formatDateTime(slot.start_at, timeZone, language)}</span>
          {summary.data.lines.map((line) => (
            <span key={line.service_id} className="line">
              <span>{line.name}</span>
              <span>{formatMoney(line.price_amount, line.currency, language)}</span>
            </span>
          ))}
          <span className="line strong">
            <span>{t("booking.total")}</span>
            <span>{formatMoney(summary.data.service_total_amount, summary.data.currency, language)}</span>
          </span>
        </Card>
        {needsPhone ? (
          <Field label={t("booking.phone")} hint={t("booking.phoneHint")}>
            <input
              className="input"
              type="tel"
              autoComplete="tel"
              value={phone}
              onChange={(event) => setPhone(event.target.value)}
            />
          </Field>
        ) : null}
        <Field label={t("booking.comment")}>
          <textarea
            className="input"
            maxLength={1000}
            rows={3}
            value={comment}
            onChange={(event) => setComment(event.target.value)}
          />
        </Field>
        {book.isError ? <Notice kind="error">{errorMessage(language, book.error)}</Notice> : null}
        <BottomBar>
          <Button
            busy={book.isPending}
            disabled={needsPhone && !phone.trim()}
            onClick={() => book.mutate()}
          >
            {t("booking.confirm")}
          </Button>
        </BottomBar>
        <Button variant="plain" disabled={book.isPending} onClick={() => setStep("time")}>
          {t("app.back")}
        </Button>
      </Screen>
    );
  }

  return (
    <Screen title={t("booking.chooseServices")}>
      {catalog.isPending ? <Loading /> : null}
      {catalog.isError ? <ErrorView error={catalog.error} onRetry={() => catalog.refetch()} /> : null}
      {catalog.data && !catalog.data.categories.length ? <Notice>{t("booking.noServices")}</Notice> : null}
      {catalog.data?.categories.map((category) => (
        <section key={category.id} className="stack-tight">
          <h2 className="section-title">{category.name}</h2>
          {category.services.map((service) => (
            <label key={service.id} className={`option ${selected.includes(service.id) ? "option-on" : ""}`}>
              <input
                type="checkbox"
                checked={selected.includes(service.id)}
                onChange={() => toggle(service.id)}
              />
              <span className="option-text">
                <span>{service.name}</span>
                <span className="muted small">
                  {formatDuration(service.duration_minutes, language)} ·{" "}
                  {formatMoney(service.price_amount, service.currency, language)}
                </span>
              </span>
            </label>
          ))}
        </section>
      ))}
      {selected.length ? (
        <BottomBar>
          {summary.data ? (
            <span className="bottom-total">
              {formatMoney(summary.data.service_total_amount, summary.data.currency, language)} ·{" "}
              {formatDuration(summary.data.duration_minutes, language)}
            </span>
          ) : null}
          <Button disabled={!summary.data} onClick={() => setStep("time")}>
            {t("booking.next")}
          </Button>
        </BottomBar>
      ) : null}
      {summary.isError ? <ErrorView error={summary.error} /> : null}
    </Screen>
  );
}
