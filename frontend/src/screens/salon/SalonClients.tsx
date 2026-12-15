import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { api, call, newIdempotencyKey, type Schemas } from "../../api/client";
import { Badge, BottomBar, Button, Card, EmptyState, ErrorView, Field, Loading, Monogram, Notice, Row, Screen, Section, statusTone } from "../../components/ui";
import { errorMessage, useI18n, type MessageKey } from "../../i18n";
import { formatDateTime, formatMoney } from "../../shared/format";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";
import { staffOf } from "../../shared/staff";
import { masterStatusKey } from "../master/MasterHome";
import { ActivitySection } from "../master/Delivery";

type ClientCard = Schemas["SalonClientOut"];
type Penalty = Schemas["SalonClientPenaltyOut"];

/** Client cards the role may see (a master's own clients with the Master role), with search. */
export function SalonClients() {
  const { language, t } = useI18n();
  const { me, timeZone } = useSession();
  const { push } = useNavigation();
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(query.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [query]);
  const pages = useInfiniteQuery({
    queryKey: ["salon", "clients", search],
    initialPageParam: 1,
    queryFn: ({ pageParam }) =>
      call(api.GET("/api/app/v1/salon/clients", { params: { query: { q: search, page: pageParam } } })),
    getNextPageParam: (last) => (last.has_next ? last.page + 1 : undefined),
  });
  const items = pages.data?.pages.flatMap((page) => page.items) ?? [];
  const canAdd = pages.data?.pages[0]?.can_add ?? false;
  return (
    <Screen
      title={t("salon.clients")}
      trailing={
        staffOf(me).can("bookings.message") ? (
          <Button variant="plain" size="small" onClick={() => push({ name: "conversations" })}>
            {t("chat.inboxShort")}
          </Button>
        ) : null
      }
    >
      <input
        className="input"
        type="search"
        value={query}
        placeholder={t("salon.clientSearch")}
        onChange={(event) => setQuery(event.target.value)}
      />
      {pages.isPending ? (
        <Loading />
      ) : pages.isError ? (
        <ErrorView error={pages.error} onRetry={() => pages.refetch()} />
      ) : items.length ? (
        <Section>
          {items.map((item) => (
            <Row
              key={item.id}
              leading={<Monogram name={item.name} />}
              title={item.name}
              subtitle={
                item.next_appointment_at
                  ? t("salon.nextVisit", { time: formatDateTime(item.next_appointment_at, timeZone, language) })
                  : t("salon.visits", { count: item.completed_visits })
              }
              detail={item.outstanding_penalties ? <Badge tone="warn">{t("salon.debt")}</Badge> : undefined}
              chevron
              onClick={() => push({ name: "salonClient", id: item.id })}
            />
          ))}
        </Section>
      ) : (
        <EmptyState icon="profile" text={t(search ? "salon.noClientsFound" : "salon.noClients")} />
      )}
      {pages.hasNextPage ? (
        <Button variant="secondary" busy={pages.isFetchingNextPage} onClick={() => pages.fetchNextPage()}>
          {t("salon.more")}
        </Button>
      ) : null}
      {canAdd ? (
        <Button variant="secondary" icon="plus" onClick={() => push({ name: "salonClient", id: "new" })}>
          {t("salon.addClient")}
        </Button>
      ) : null}
    </Screen>
  );
}

/** One client: details and private note, visits, bookings, penalties; `new` adds a client. */
export function SalonClient({ id }: { id: string }) {
  const { t } = useI18n();
  const card = useQuery({
    queryKey: ["salon", "client", id],
    enabled: id !== "new",
    queryFn: () => call(api.GET("/api/app/v1/salon/clients/{client_id}", { params: { path: { client_id: id } } })),
  });
  if (id === "new") return <ClientEditor client={null} />;
  if (card.isPending) return <Screen title={t("salon.client")}><Loading /></Screen>;
  if (card.isError) return <Screen><ErrorView error={card.error} onRetry={() => card.refetch()} /></Screen>;
  return <ClientView client={card.data} />;
}

function ClientView({ client }: { client: ClientCard }) {
  const { language, t } = useI18n();
  const { me, timeZone, platform } = useSession();
  const { push } = useNavigation();
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const settle = useMutation({
    mutationFn: ({ penalty, waive }: { penalty: Penalty; waive: boolean }) =>
      waive
        ? call(
            api.POST("/api/app/v1/salon/penalties/{penalty_id}/waive", {
              params: { path: { penalty_id: penalty.id } },
              body: { note: "" },
            }),
          )
        : call(api.POST("/api/app/v1/salon/penalties/{penalty_id}/paid", { params: { path: { penalty_id: penalty.id } } })),
    onSuccess: (data) => {
      platform.haptic("success");
      queryClient.setQueryData(["salon", "client", client.id], data);
      void queryClient.invalidateQueries({ queryKey: ["salon", "clients"] });
    },
    onError: () => platform.haptic("error"),
  });
  if (editing) return <ClientEditor client={client} onDone={() => setEditing(false)} />;
  const money = (items: { amount: number; currency: string }[]) =>
    items.length ? items.map((item) => formatMoney(item.amount, item.currency, language)).join(" · ") : "—";
  const ask = (penalty: Penalty, waive: boolean) => {
    void (async () => {
      const amount = formatMoney(penalty.amount, penalty.currency, language);
      if (!(await platform.confirm(t(waive ? "salon.askWaive" : "salon.askPaid", { amount })))) return;
      settle.mutate({ penalty, waive });
    })();
  };
  return (
    <Screen
      title={client.name}
      trailing={
        <Button variant="plain" size="small" onClick={() => setEditing(true)}>
          {t("salon.edit")}
        </Button>
      }
    >
      <Section>
        {client.phone ? <Row title={<a className="link" href={`tel:${client.phone}`}>{client.phone}</a>} subtitle={t("salon.phone")} /> : null}
        {client.telegram_username ? (
          <Row
            title={<a className="link" href={`https://t.me/${client.telegram_username}`}>@{client.telegram_username}</a>}
            subtitle="Telegram"
          />
        ) : null}
        {!client.has_telegram ? <Row title={t("salon.noTelegram")} /> : client.reachable ? null : <Row title={t("mcard.notReachable")} />}
        <Row title={t("salon.visitsDone")} detail={String(client.completed_visits)} />
        <Row title={t("salon.upcoming")} detail={String(client.upcoming_count)} />
        <Row title={t("salon.spent")} detail={money(client.total_spent)} />
        {client.outstanding.length ? <Row title={t("salon.owes")} detail={money(client.outstanding)} tone="warn" /> : null}
      </Section>
      {staffOf(me).can("bookings.manage") || (staffOf(me).can("bookings.message") && client.has_telegram) ? (
        <div className="row">
          {staffOf(me).can("bookings.manage") ? (
            <Button variant="secondary" icon="plus" onClick={() => push({ name: "newBooking", client: { id: client.id, name: client.name } })}>
              {t("newBooking.bookClient")}
            </Button>
          ) : null}
          {staffOf(me).can("bookings.message") && client.has_telegram ? (
            <Button variant="secondary" onClick={() => push({ name: "conversation", clientId: client.id })}>
              {t("chat.write")}
            </Button>
          ) : null}
        </div>
      ) : null}
      {client.private_note ? (
        <Card>
          <span className="muted small">{t("salon.privateNote")}</span>
          <span>{client.private_note}</span>
        </Card>
      ) : null}
      {client.client_text ? (
        <Card>
          <span className="muted small">{t("salon.clientText")}</span>
          <span>{client.client_text}</span>
        </Card>
      ) : null}
      {settle.isError ? <Notice kind="error">{errorMessage(language, settle.error)}</Notice> : null}
      {client.can_see_penalties && client.penalties.length ? (
        <Section title={t("salon.penalties")}>
          {client.penalties.map((penalty) => (
            <div key={penalty.id} className="salon-term">
              <Row
                title={t(`salon.penalty.${penalty.reason}` as MessageKey)}
                subtitle={`${formatDateTime(penalty.created_at, timeZone, language)}${penalty.note ? ` · ${penalty.note}` : ""}`}
                detail={
                  <span className="salon-penalty-detail">
                    <span>{formatMoney(penalty.amount, penalty.currency, language)}</span>
                    <Badge tone={penalty.status === "paid" ? "ok" : penalty.status === "waived" ? "neutral" : "warn"}>
                      {t(`salon.penaltyStatus.${penalty.status}` as MessageKey)}
                    </Badge>
                  </span>
                }
              />
              {penalty.can_settle ? (
                <div className="row salon-term-fields">
                  <Button size="small" busy={settle.isPending} onClick={() => ask(penalty, false)}>
                    {t("salon.markPaid")}
                  </Button>
                  <Button size="small" variant="secondary" busy={settle.isPending} onClick={() => ask(penalty, true)}>
                    {t("salon.waive")}
                  </Button>
                </div>
              ) : null}
            </div>
          ))}
        </Section>
      ) : null}
      {client.bookings.length ? (
        <Section title={t("salon.bookings")}>
          {client.bookings.map((booking) => (
            <Row
              key={booking.id}
              title={formatDateTime(booking.start_at, timeZone, language)}
              subtitle={[booking.master_name, booking.service_names.join(", ")].filter(Boolean).join(" · ")}
              detail={<Badge tone={statusTone(booking.status)}>{t(masterStatusKey(booking.status))}</Badge>}
              chevron
              onClick={() => push({ name: "masterAppointment", id: booking.id })}
            />
          ))}
        </Section>
      ) : null}
      <ActivitySection items={client.activity ?? []} />
    </Screen>
  );
}

const LANGUAGES = ["uk", "ru", "en"] as const;

function ClientEditor({ client, onDone }: { client: ClientCard | null; onDone?: () => void }) {
  const { language, t } = useI18n();
  const { platform } = useSession();
  const { replace } = useNavigation();
  const queryClient = useQueryClient();
  const key = useRef(newIdempotencyKey());
  const [name, setName] = useState(client?.name ?? "");
  const [phone, setPhone] = useState(client?.phone ?? "");
  const [clientLanguage, setClientLanguage] = useState(client?.language ?? language);
  const [note, setNote] = useState(client?.private_note ?? "");
  const touch = () => {
    key.current = newIdempotencyKey();
  };
  const save = useMutation({
    mutationFn: () =>
      client
        ? call(
            api.PUT("/api/app/v1/salon/clients/{client_id}", {
              params: { path: { client_id: client.id } },
              body: { name: name.trim(), phone: phone.trim(), language: clientLanguage, private_note: note.trim() },
            }),
          )
        : call(
            api.POST("/api/app/v1/salon/clients", {
              params: { header: { "Idempotency-Key": key.current } },
              body: { name: name.trim(), phone: phone.trim(), private_note: note.trim() },
            }),
          ),
    onSuccess: (data) => {
      platform.haptic("success");
      queryClient.setQueryData(["salon", "client", data.id], data);
      void queryClient.invalidateQueries({ queryKey: ["salon", "clients"] });
      if (client) onDone?.();
      else replace({ name: "salonClient", id: data.id });
    },
    onError: () => platform.haptic("error"),
  });
  // A Telegram client keeps their own name; a client without Telegram needs a name or a phone.
  const valid = Boolean(client?.has_telegram) || Boolean(name.trim() || phone.trim());
  return (
    <Screen title={client ? client.name : t("salon.newClient")}>
      <Card>
        <Field label={t("salon.clientName")} hint={client?.has_telegram ? t("salon.clientNameHint") : undefined}>
          <input className="input" value={name} maxLength={255} onChange={(event) => { touch(); setName(event.target.value); }} />
        </Field>
        <Field label={t("salon.phone")}>
          <input className="input" type="tel" value={phone} maxLength={32} onChange={(event) => { touch(); setPhone(event.target.value); }} />
        </Field>
        {client ? (
          <Field label={t("salon.clientLanguage")}>
            <select className="input" value={clientLanguage} onChange={(event) => setClientLanguage(event.target.value)}>
              {LANGUAGES.map((code) => (
                <option key={code} value={code}>
                  {t(`salon.language.${code}` as MessageKey)}
                </option>
              ))}
            </select>
          </Field>
        ) : null}
        <Field label={t("salon.privateNote")} hint={t("salon.privateNoteHint")}>
          <textarea className="input" rows={3} maxLength={4000} value={note} onChange={(event) => { touch(); setNote(event.target.value); }} />
        </Field>
      </Card>
      {save.isError ? <Notice kind="error">{errorMessage(language, save.error)}</Notice> : null}
      <BottomBar>
        {client ? (
          <Button variant="secondary" onClick={onDone}>
            {t("app.back")}
          </Button>
        ) : null}
        <Button disabled={!valid} busy={save.isPending} onClick={() => save.mutate()}>
          {t(client ? "salon.save" : "salon.add")}
        </Button>
      </BottomBar>
    </Screen>
  );
}
