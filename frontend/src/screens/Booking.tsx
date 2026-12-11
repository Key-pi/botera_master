import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo, useRef, useState } from "react";

import { api, call, newIdempotencyKey, type SlotOption } from "../api/client";
import { DateSlotPicker } from "../components/DateSlotPicker";
import { Icon } from "../components/icons";
import {
  BottomBar,
  Button,
  CheckMark,
  EmptyState,
  ErrorView,
  Field,
  Loading,
  Notice,
  Screen,
  Section,
  Ticket,
} from "../components/ui";
import { errorMessage, useI18n } from "../i18n";
import { formatDate, formatDuration, formatMoney } from "../shared/format";
import { useBackStep, useNavigation } from "../shared/navigation";
import { useSession } from "../shared/session";
import { TicketTime } from "./AppointmentCard";

type Step = "services" | "time" | "confirm" | "done";

export function Booking() {
  const { language, t } = useI18n();
  const { timeZone, refreshMe, platform } = useSession();
  const { reset, markDirection } = useNavigation();
  const queryClient = useQueryClient();
  const [step, setStepState] = useState<Step>("services");
  const setStep = useCallback(
    (next: Step) => {
      markDirection(next === "services" || (next === "time" && step === "confirm") ? "back" : "forward");
      setStepState(next);
    },
    [markDirection, step],
  );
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

  // Telegram's back button steps back through the booking before it leaves it.
  const previous: Step | null = step === "time" ? "services" : step === "confirm" ? "time" : null;
  const bookingPending = book.isPending;
  const stepBack = useCallback(() => {
    if (previous && !bookingPending) setStepState(previous);
  }, [previous, bookingPending]);
  useBackStep(previous ? stepBack : null);

  const toggle = (id: string) =>
    setSelected((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current, id]));

  if (step === "done" && book.data) {
    return (
      <Screen key="done">
        <div className="success">
          <span className="success-mark">
            <Icon name="check" size={38} />
          </span>
          <p className="success-title">
            {t(book.data.requires_master_confirmation ? "booking.doneRequested" : "booking.doneConfirmed")}
          </p>
        </div>
        <Button onClick={() => reset({ name: "appointment", id: book.data.appointment.id })}>
          {t("booking.toMyBookings")}
        </Button>
      </Screen>
    );
  }

  if (step === "time") {
    return (
      <Screen key="time" title={t("booking.chooseTime")}>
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
      </Screen>
    );
  }

  if (step === "confirm" && slot && summary.data) {
    return (
      <Screen key="confirm" title={t("booking.confirmTitle")}>
        <Ticket
          time={<TicketTime startAt={slot.start_at} endAt={slot.end_at} />}
          date={formatDate(slot.start_at, timeZone, language)}
        >
          {summary.data.lines.map((line) => (
            <span key={line.service_id} className="line">
              <span>{line.name}</span>
              <span>{formatMoney(line.price_amount, line.currency, language)}</span>
            </span>
          ))}
          <span className="line line-total">
            <span>{t("booking.total")}</span>
            <span>{formatMoney(summary.data.service_total_amount, summary.data.currency, language)}</span>
          </span>
        </Ticket>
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
      </Screen>
    );
  }

  return (
    <Screen key="services" title={t("booking.chooseServices")}>
      {catalog.isPending ? <Loading rows={4} /> : null}
      {catalog.isError ? <ErrorView error={catalog.error} onRetry={() => catalog.refetch()} /> : null}
      {catalog.data && !catalog.data.categories.length ? (
        <EmptyState icon="sparkle" text={t("booking.noServices")} />
      ) : null}
      {catalog.data?.categories.map((category) => (
        <Section key={category.id} title={category.name}>
          {category.services.map((service) => (
            <label key={service.id} className={`option${selected.includes(service.id) ? " option-on" : ""}`}>
              <input
                type="checkbox"
                checked={selected.includes(service.id)}
                onChange={() => {
                  platform.haptic("light");
                  toggle(service.id);
                }}
              />
              <CheckMark checked={selected.includes(service.id)} />
              <span className="option-text">
                <span className="option-title">{service.name}</span>
                {service.description ? <span className="option-description">{service.description}</span> : null}
                <span className="option-meta">
                  {formatMoney(service.price_amount, service.currency, language)} ·{" "}
                  {formatDuration(service.duration_minutes, language)}
                </span>
              </span>
            </label>
          ))}
        </Section>
      ))}
      {selected.length ? (
        <BottomBar>
          {summary.data ? (
            <span className="bottom-total">
              <span className="bottom-total-amount">
                {formatMoney(summary.data.service_total_amount, summary.data.currency, language)}
              </span>
              <span className="bottom-total-note">{formatDuration(summary.data.duration_minutes, language)}</span>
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
