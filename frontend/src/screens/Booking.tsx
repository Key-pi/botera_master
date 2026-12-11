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
  Monogram,
  Notice,
  Row,
  Screen,
  Section,
  Ticket,
} from "../components/ui";
import { errorMessage, useI18n } from "../i18n";
import { formatDate, formatDuration, formatMoney } from "../shared/format";
import { useBackStep, useNavigation } from "../shared/navigation";
import { useSession } from "../shared/session";
import { TicketTime } from "./AppointmentCard";

type Step = "master" | "services" | "time" | "confirm" | "done";

/** "Any free master" in the master step (salons). */
const ANY = "any";

export function Booking() {
  const { language, t } = useI18n();
  const { timeZone, refreshMe, platform } = useSession();
  const { reset, markDirection } = useNavigation();
  const queryClient = useQueryClient();
  const [step, setStepState] = useState<Step>("services");
  const [selected, setSelected] = useState<string[]>([]);
  // A master's id, ANY, or null (none chosen yet, or a solo master's salon).
  const [master, setMaster] = useState<string | null>(null);
  const [slot, setSlot] = useState<SlotOption | null>(null);
  const [comment, setComment] = useState("");
  const [phone, setPhone] = useState("");
  // One key per confirmation; a retry after a network error reuses it (no double booking).
  const idempotencyKey = useRef(newIdempotencyKey());

  const catalog = useQuery({
    queryKey: ["catalog", ""],
    queryFn: () => call(api.GET("/api/app/v1/client/catalog")),
  });
  const salon = (catalog.data?.masters?.length ?? 0) > 1;
  const masterFirst = salon && catalog.data?.booking_flow === "master_first";
  const chosenMaster = master && master !== ANY ? master : null;
  // Master first: the chosen master's own services and prices.
  const masterCatalog = useQuery({
    queryKey: ["catalog", chosenMaster],
    queryFn: () =>
      call(api.GET("/api/app/v1/client/catalog", { params: { query: { master: chosenMaster ?? "" } } })),
    enabled: masterFirst && chosenMaster !== null,
  });
  const shownCatalog = masterFirst && chosenMaster ? masterCatalog : catalog;
  const summaryMaster = slot?.master_id ?? chosenMaster;
  const summary = useQuery({
    queryKey: ["summary", selected, summaryMaster],
    queryFn: () =>
      call(
        api.POST("/api/app/v1/client/booking/summary", {
          body: { service_ids: selected, master_id: summaryMaster },
        }),
      ),
    enabled: selected.length > 0,
  });
  const services = useMemo(() => selected.join(","), [selected]);
  const needsPhone = summary.data?.missing_profile_fields.includes("phone") ?? false;

  // The order of steps: a solo master's clients never see a master step.
  const order: Step[] = !salon
    ? ["services", "time", "confirm"]
    : masterFirst
      ? ["master", "services", "time", "confirm"]
      : ["services", "master", "time", "confirm"];
  const current: Step = step === "services" && masterFirst && master === null ? "master" : step;
  const previous: Step | null = (() => {
    const index = order.indexOf(current);
    return index > 0 ? (order[index - 1] ?? null) : null;
  })();
  const next = (from: Step): Step => order[order.indexOf(from) + 1] ?? "confirm";

  const go = useCallback(
    (to: Step, direction: "forward" | "back") => {
      markDirection(direction);
      setStepState(to);
    },
    [markDirection],
  );

  const book = useMutation({
    mutationFn: async () => {
      if (needsPhone) {
        refreshMe(await call(api.PATCH("/api/app/v1/client/profile", { body: { phone } })));
      }
      return call(
        api.POST("/api/app/v1/client/bookings", {
          body: {
            service_ids: selected,
            start_at: slot?.start_at ?? "",
            comment,
            master_id: slot?.master_id ?? chosenMaster,
          },
          params: { header: { "Idempotency-Key": idempotencyKey.current } },
        }),
      );
    },
    onSuccess: (result) => {
      platform.haptic("success");
      queryClient.setQueryData(["appointment", result.appointment.id], result.appointment);
      void queryClient.invalidateQueries({ queryKey: ["appointments"] });
      go("done", "forward");
    },
    onError: () => platform.haptic("error"),
  });

  // Telegram's back button steps back through the booking before it leaves it.
  const bookingPending = book.isPending;
  const stepBack = useCallback(() => {
    if (!previous || bookingPending) return;
    if (previous === "master" && masterFirst) {
      setMaster(null);
      setSelected([]);
    }
    if (previous === "time") setSlot(null);
    go(previous, "back");
  }, [previous, bookingPending, masterFirst, go]);
  useBackStep(previous && current !== "done" ? stepBack : null);

  const toggle = (id: string) =>
    setSelected((items) => (items.includes(id) ? items.filter((item) => item !== id) : [...items, id]));

  if (current === "done" && book.data) {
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

  if (current === "master") {
    const pick = (value: string) => {
      platform.haptic("light");
      setMaster(value);
      go(masterFirst ? "services" : "time", "forward");
    };
    return (
      <Screen key="master" title={t("booking.chooseMaster")}>
        {masterFirst ? (
          <MasterPicker
            options={(catalog.data?.masters ?? []).map((item) => ({ ...item, detail: null }))}
            offerAny={catalog.data?.offer_any_master ?? false}
            onPick={pick}
          />
        ) : (
          <MastersForServices services={services} onPick={pick} />
        )}
      </Screen>
    );
  }

  if (current === "time") {
    const masterParam = master ?? "";
    return (
      <Screen key="time" title={t("booking.chooseTime")}>
        <DateSlotPicker
          queryKey={["booking", services, masterParam]}
          showMaster={master === ANY}
          loadDates={() =>
            call(
              api.GET("/api/app/v1/client/booking/dates", {
                params: { query: { services, master: masterParam } },
              }),
            )
          }
          loadSlots={(date) =>
            call(
              api.GET("/api/app/v1/client/booking/slots", {
                params: { query: { services, date, master: masterParam } },
              }),
            )
          }
          onPick={(picked) => {
            setSlot(picked);
            idempotencyKey.current = newIdempotencyKey();
            go("confirm", "forward");
          }}
        />
      </Screen>
    );
  }

  if (current === "confirm" && slot && summary.data) {
    const masterName =
      slot.master_name || catalog.data?.masters?.find((item) => item.id === chosenMaster)?.name || "";
    return (
      <Screen key="confirm" title={t("booking.confirmTitle")}>
        <Ticket
          label={salon && masterName ? masterName : undefined}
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
      {shownCatalog.isPending ? <Loading rows={4} /> : null}
      {shownCatalog.isError ? (
        <ErrorView error={shownCatalog.error} onRetry={() => shownCatalog.refetch()} />
      ) : null}
      {shownCatalog.data && !shownCatalog.data.categories.length ? (
        <EmptyState icon="sparkle" text={t("booking.noServices")} />
      ) : null}
      {shownCatalog.data?.categories.map((category) => (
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
          <Button disabled={!summary.data} onClick={() => go(next("services"), "forward")}>
            {t("booking.next")}
          </Button>
        </BottomBar>
      ) : null}
      {summary.isError ? <ErrorView error={summary.error} /> : null}
    </Screen>
  );
}

interface MasterOption {
  id: string;
  name: string;
  description: string;
  /** Total price and time for the chosen services (service first). */
  detail: { amount: number; currency: string; minutes: number } | null;
}

/** Service first: the masters who perform every chosen service, with their totals. */
function MastersForServices({ services, onPick }: { services: string; onPick: (value: string) => void }) {
  const masters = useQuery({
    queryKey: ["booking", "masters", services],
    queryFn: () =>
      call(api.GET("/api/app/v1/client/booking/masters", { params: { query: { services } } })),
  });
  const { t } = useI18n();
  if (masters.isPending) return <Loading rows={3} />;
  if (masters.isError) return <ErrorView error={masters.error} onRetry={() => masters.refetch()} />;
  if (!masters.data.masters.length) return <EmptyState icon="profile" text={t("booking.noMaster")} />;
  return (
    <MasterPicker
      options={masters.data.masters.map((item) => ({
        id: item.id,
        name: item.name,
        description: item.description,
        detail: { amount: item.service_total_amount, currency: item.currency, minutes: item.duration_minutes },
      }))}
      offerAny={masters.data.offer_any_master && masters.data.masters.length > 1}
      onPick={onPick}
    />
  );
}

function MasterPicker({
  options,
  offerAny,
  onPick,
}: {
  options: MasterOption[];
  offerAny: boolean;
  onPick: (value: string) => void;
}) {
  const { language, t } = useI18n();
  return (
    <>
      {offerAny ? (
        <Section>
          <Row
            leading={
              <span className="icon-tile tone-accent">
                <Icon name="sparkle" size={20} />
              </span>
            }
            title={t("booking.anyMaster")}
            subtitle={t("booking.anyMasterHint")}
            chevron
            onClick={() => onPick(ANY)}
          />
        </Section>
      ) : null}
      <Section>
        {options.map((option) => (
          <Row
            key={option.id}
            leading={<Monogram name={option.name} />}
            title={option.name}
            subtitle={option.description || undefined}
            detail={
              option.detail ? (
                <span className="master-detail">
                  <span className="strong">{formatMoney(option.detail.amount, option.detail.currency, language)}</span>
                  <span className="small">{formatDuration(option.detail.minutes, language)}</span>
                </span>
              ) : undefined
            }
            chevron
            onClick={() => onPick(option.id)}
          />
        ))}
      </Section>
    </>
  );
}
