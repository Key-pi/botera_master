import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { api, call, newIdempotencyKey } from "../../api/client";
import { BottomBar, Button, Card, CheckMark, ErrorView, Field, Loading, Notice, Row, Screen, Section, Segmented } from "../../components/ui";
import { errorMessage, useI18n } from "../../i18n";
import { formatDuration, formatLocalDate, formatMoney, localTimeInput, todayIn } from "../../shared/format";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";
import { MasterStrip } from "./MasterHome";

interface PickedClient {
  id: string;
  name: string;
}

/**
 * Staff create a confirmed booking (a phone call, a walk-in), through the admin's
 * `create_manual_appointment_with_client`: the master's own price and duration, no overlap
 * with a confirmed booking, and a new client created with it when needed.
 */
export function NewBooking({ masterId, date, client }: { masterId?: string; date?: string; client?: PickedClient }) {
  const { language, t } = useI18n();
  const { timeZone, platform } = useSession();
  const { replace } = useNavigation();
  const key = useRef(newIdempotencyKey());
  const [master, setMaster] = useState<string | undefined>(masterId);
  const [serviceIds, setServiceIds] = useState<string[]>([]);
  const [day, setDay] = useState(date ?? todayIn(timeZone));
  const [time, setTime] = useState("");
  const [picked, setPicked] = useState<PickedClient | null>(client ?? null);
  const [clientMode, setClientMode] = useState<"existing" | "new">(client ? "existing" : "new");
  const [newName, setNewName] = useState("");
  const [newPhone, setNewPhone] = useState("");
  const [note, setNote] = useState("");
  useEffect(() => {
    key.current = newIdempotencyKey();
  }, [master, serviceIds, day, time, picked, clientMode, newName, newPhone, note]);

  const options = useQuery({
    queryKey: ["master", "booking-options", master ?? "default"],
    queryFn: () =>
      call(api.GET("/api/app/v1/master/booking-options", { params: { query: master ? { master } : {} } })),
    placeholderData: (previous) => previous,
  });
  const chosenMaster = master ?? options.data?.master_id;
  const offered = options.data?.services ?? [];
  const selected = offered.filter((service) => serviceIds.includes(service.id));
  const slots = useQuery({
    queryKey: ["master", "booking-slots", chosenMaster, day, serviceIds.join(",")],
    enabled: Boolean(chosenMaster) && serviceIds.length > 0 && Boolean(day),
    queryFn: () =>
      call(
        api.GET("/api/app/v1/master/booking-slots", {
          params: { query: { master: chosenMaster as string, date: day, service_ids: serviceIds.join(",") } },
        }),
      ),
  });
  const total = selected.reduce((sum, service) => sum + service.price_amount, 0);
  const minutes = selected.reduce((sum, service) => sum + service.duration_minutes, 0);
  const clientReady = clientMode === "existing" ? Boolean(picked) : Boolean(newName.trim() || newPhone.trim());
  const valid = Boolean(chosenMaster) && selected.length > 0 && Boolean(day) && /^\d\d:\d\d$/.test(time) && clientReady;

  const create = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/app/v1/master/appointments", {
          params: { header: { "Idempotency-Key": key.current } },
          body: {
            master_id: chosenMaster as string,
            date: day,
            time,
            service_ids: selected.map((service) => service.id),
            client_id: clientMode === "existing" ? (picked?.id ?? null) : null,
            new_client_name: clientMode === "new" ? newName.trim() : "",
            new_client_phone: clientMode === "new" ? newPhone.trim() : "",
            client_comment: "",
            private_note: note.trim(),
          },
        }),
      ),
    onSuccess: (appointment) => {
      platform.haptic("success");
      replace({ name: "masterAppointment", id: appointment.id });
    },
    onError: () => platform.haptic("error"),
  });

  if (options.isPending) return <Screen title={t("newBooking.newTitle")}><Loading /></Screen>;
  if (options.isError) return <Screen title={t("newBooking.newTitle")}><ErrorView error={options.error} onRetry={() => options.refetch()} /></Screen>;
  const data = options.data;

  return (
    <Screen title={t("newBooking.newTitle")}>
      {data.masters.length > 1 ? (
        <MasterStrip
          masters={data.masters.map((item) => ({ ...item, isOwn: false }))}
          value={chosenMaster ?? null}
          onChange={(value) => {
            if (!value) return;
            setMaster(value);
            setTime("");
            // The new master may not do every chosen service; keep the ones they do.
            setServiceIds([]);
          }}
        />
      ) : null}

      <Section title={t("newBooking.services")} footer={offered.length ? undefined : t("newBooking.noServices")}>
        {offered.map((service) => {
          const on = serviceIds.includes(service.id);
          return (
            <label key={service.id} className={`option${on ? " option-on" : ""}`}>
              <input
                type="checkbox"
                checked={on}
                onChange={() => {
                  setTime("");
                  setServiceIds(on ? serviceIds.filter((id) => id !== service.id) : [...serviceIds, service.id]);
                }}
              />
              <CheckMark checked={on} />
              <span className="option-text">
                <span className="option-title">{service.name}</span>
                <span className="option-meta">
                  {formatMoney(service.price_amount, service.currency, language)} · {formatDuration(service.duration_minutes, language)}
                </span>
              </span>
            </label>
          );
        })}
      </Section>

      <Card>
        <div className="row">
          <Field label={t("newBooking.date")}>
            <input className="input" type="date" value={day} onChange={(event) => { setDay(event.target.value); setTime(""); }} />
          </Field>
          <Field label={t("newBooking.time")}>
            <input className="input" type="time" step={300} value={time} onChange={(event) => setTime(event.target.value)} />
          </Field>
        </div>
        {serviceIds.length ? (
          slots.isPending ? (
            <Loading rows={1} />
          ) : slots.data?.slots.length ? (
            <>
              <span className="muted small">{t("newBooking.freeTimes", { date: formatLocalDate(day, language) })}</span>
              <div className="salon-chips">
                {slots.data.slots.map((slot) => {
                  const value = localTimeInput(slot.start_at, timeZone);
                  return (
                    <button
                      key={slot.start_at}
                      type="button"
                      className={`master-chip${time === value ? " master-chip-on" : ""}`}
                      aria-pressed={time === value}
                      onClick={() => setTime(value)}
                    >
                      {value}
                    </button>
                  );
                })}
              </div>
            </>
          ) : (
            <span className="muted small">{t("newBooking.noFreeTimes")}</span>
          )
        ) : (
          <span className="muted small">{t("newBooking.pickServicesFirst")}</span>
        )}
      </Card>

      <Card>
        <span className="card-title">{t("newBooking.client")}</span>
        {data.can_pick_client ? (
          <Segmented
            items={[
              { value: "existing", label: t("newBooking.existingClient") },
              { value: "new", label: t("newBooking.newClient") },
            ]}
            value={clientMode}
            onChange={setClientMode}
          />
        ) : null}
        {clientMode === "existing" && data.can_pick_client ? (
          picked ? (
            <Row title={picked.name} detail={<Button variant="plain" size="small" onClick={() => setPicked(null)}>{t("newBooking.changeClient")}</Button>} />
          ) : (
            <ClientPicker onPick={setPicked} />
          )
        ) : (
          <>
            <Field label={t("salon.clientName")}>
              <input className="input" value={newName} maxLength={255} onChange={(event) => setNewName(event.target.value)} />
            </Field>
            <Field label={t("salon.phone")} hint={t("newBooking.newClientHint")}>
              <input className="input" type="tel" value={newPhone} maxLength={32} onChange={(event) => setNewPhone(event.target.value)} />
            </Field>
          </>
        )}
        <Field label={t("salon.privateNote")} hint={t("salon.privateNoteHint")}>
          <textarea className="input" rows={2} maxLength={4000} value={note} onChange={(event) => setNote(event.target.value)} />
        </Field>
      </Card>

      {create.isError ? <Notice kind="error">{errorMessage(language, create.error)}</Notice> : null}
      <BottomBar>
        <Button disabled={!valid} busy={create.isPending} onClick={() => create.mutate()}>
          {selected.length
            ? t("newBooking.createFor", { price: formatMoney(total, selected[0]?.currency ?? "UAH", language), time: formatDuration(minutes, language) })
            : t("newBooking.create")}
        </Button>
      </BottomBar>
    </Screen>
  );
}

/** Search the client cards the role may see (`/salon/clients`) and pick one. */
function ClientPicker({ onPick }: { onPick: (client: PickedClient) => void }) {
  const { t } = useI18n();
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(query.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [query]);
  const results = useQuery({
    queryKey: ["salon", "clients", search, "picker"],
    enabled: search.length >= 2,
    queryFn: () => call(api.GET("/api/app/v1/salon/clients", { params: { query: { q: search, page: 1 } } })),
  });
  return (
    <>
      <input
        className="input"
        type="search"
        value={query}
        placeholder={t("salon.clientSearch")}
        onChange={(event) => setQuery(event.target.value)}
      />
      {search.length >= 2 && results.data ? (
        results.data.items.length ? (
          results.data.items.slice(0, 8).map((item) => (
            <Row key={item.id} title={item.name} subtitle={item.phone || undefined} chevron onClick={() => onPick({ id: item.id, name: item.name })} />
          ))
        ) : (
          <span className="muted small">{t("salon.noClientsFound")}</span>
        )
      ) : null}
    </>
  );
}
