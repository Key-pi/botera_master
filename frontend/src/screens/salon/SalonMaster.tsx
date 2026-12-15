import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { api, call, type Schemas } from "../../api/client";
import { BottomBar, Button, Card, CheckMark, ErrorView, Field, Loading, Notice, Screen, Section } from "../../components/ui";
import { errorMessage, useI18n } from "../../i18n";
import { formatDuration, formatMoney, moneyInputValue, parseMoneyInput } from "../../shared/format";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";
import { staffOf } from "../../shared/staff";

type SalonMaster = Schemas["SalonMasterOut"];
type Term = Schemas["MasterServiceTermOut"];

interface DraftTerm {
  offered: boolean;
  price: string;
  duration: string;
}

/** One master: name, description, on or off, the services they do at their own terms, invite. */
export function SalonMaster({ id }: { id: string }) {
  const { t } = useI18n();
  const masters = useQuery({
    queryKey: ["salon", "masters"],
    queryFn: () => call(api.GET("/api/app/v1/salon/masters")),
  });
  const terms = useQuery({
    queryKey: ["salon", "master-services", id],
    queryFn: () =>
      call(api.GET("/api/app/v1/salon/masters/{master_id}/services", { params: { path: { master_id: id } } })),
  });
  if (masters.isPending || terms.isPending) return <Screen title={t("salon.master")}><Loading /></Screen>;
  if (masters.isError) return <Screen><ErrorView error={masters.error} onRetry={() => masters.refetch()} /></Screen>;
  if (terms.isError) return <Screen><ErrorView error={terms.error} onRetry={() => terms.refetch()} /></Screen>;
  const master = masters.data.find((item) => item.id === id);
  if (!master) return <Screen><ErrorView error={null} /></Screen>;
  return <MasterEditor key={`${master.id}:${master.name}:${master.is_active}`} master={master} terms={terms.data} />;
}

function draftOf(term: Term): DraftTerm {
  return {
    offered: term.is_offered,
    price: term.price_amount == null ? "" : moneyInputValue(term.price_amount),
    duration: term.duration_minutes == null ? "" : String(term.duration_minutes),
  };
}

function MasterEditor({ master, terms }: { master: SalonMaster; terms: Term[] }) {
  const { language, t } = useI18n();
  const { me, platform, refreshMe } = useSession();
  const { back } = useNavigation();
  const queryClient = useQueryClient();
  const [name, setName] = useState(master.name);
  const [description, setDescription] = useState(master.description);
  const [active, setActive] = useState(master.is_active);
  const [drafts, setDrafts] = useState<Record<string, DraftTerm>>(() =>
    Object.fromEntries(terms.map((term) => [term.service_id, draftOf(term)])),
  );
  // Own terms stay folded until the master has them or the person opens them.
  const [opened, setOpened] = useState<Set<string>>(() => new Set());

  const detailsChanged = name.trim() !== master.name || description.trim() !== master.description || active !== master.is_active;
  const parsed = useMemo(
    () =>
      terms.map((term) => {
        const draft = drafts[term.service_id] ?? draftOf(term);
        const price = draft.price.trim() ? parseMoneyInput(draft.price) : null;
        const duration = draft.duration.trim() ? Number.parseInt(draft.duration, 10) : null;
        return {
          term,
          draft,
          price,
          duration,
          valid: (!draft.price.trim() || price !== null) && (!draft.duration.trim() || (duration ?? 0) > 0),
        };
      }),
    [terms, drafts],
  );
  const termsChanged = parsed.some(
    ({ term, draft, price, duration }) =>
      draft.offered !== term.is_offered ||
      (draft.offered && (price !== (term.price_amount ?? null) || duration !== (term.duration_minutes ?? null))),
  );
  const valid = name.trim().length > 0 && parsed.every((item) => item.valid);

  const save = useMutation({
    mutationFn: async () => {
      if (detailsChanged) {
        await call(
          api.PUT("/api/app/v1/salon/masters/{master_id}", {
            params: { path: { master_id: master.id } },
            body: { name: name.trim(), description: description.trim(), sort_order: master.sort_order, is_active: active },
          }),
        );
      }
      if (termsChanged) {
        await call(
          api.PUT("/api/app/v1/salon/masters/{master_id}/services", {
            params: { path: { master_id: master.id } },
            body: {
              terms: parsed.map(({ term, draft, price, duration }) => ({
                service_id: term.service_id,
                is_offered: draft.offered,
                price_amount: draft.offered ? price : null,
                duration_minutes: draft.offered ? duration : null,
              })),
            },
          }),
        );
      }
    },
    onSuccess: () => {
      platform.haptic("success");
      void queryClient.invalidateQueries({ queryKey: ["salon"] });
      void call(api.GET("/api/app/v1/me")).then(refreshMe, () => undefined);
      back();
    },
    onError: () => {
      platform.haptic("error");
      void queryClient.invalidateQueries({ queryKey: ["salon"] });
    },
  });

  const edit = (serviceId: string, patch: Partial<DraftTerm>) =>
    setDrafts((current) => ({ ...current, [serviceId]: { ...(current[serviceId] as DraftTerm), ...patch } }));

  const categories = [...new Set(terms.map((term) => term.category_name))];
  return (
    <Screen title={master.name}>
      <Card>
        <Field label={t("salon.masterName")}>
          <input className="input" value={name} maxLength={255} onChange={(event) => setName(event.target.value)} />
        </Field>
        <Field label={t("salon.masterDescription")} hint={t("salon.masterDescriptionHint")}>
          <textarea
            className="input"
            rows={2}
            maxLength={500}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        </Field>
        <label className={`option${active ? " option-on" : ""}`}>
          <input type="checkbox" checked={active} disabled={master.is_default} onChange={() => setActive(!active)} />
          <CheckMark checked={active} />
          <span className="option-text">
            <span className="option-title">{t("salon.takesBookings")}</span>
            <span className="option-meta">
              {master.is_default
                ? t("salon.firstMasterStays")
                : !active && master.upcoming_count
                  ? t("salon.moveBookingsFirst", { count: master.upcoming_count })
                  : t("salon.takesBookingsHint")}
            </span>
          </span>
        </label>
      </Card>

      {staffOf(me).isOwner ? <InviteCard master={master} /> : null}

      {categories.map((category) => (
        <Section key={category} title={category} footer={category === categories[categories.length - 1] ? t("salon.ownTermsHint") : undefined}>
          {parsed
            .filter((item) => item.term.category_name === category)
            .map(({ term, draft, valid: termValid }) => (
              <div key={term.service_id} className="salon-term">
                <label className={`option${draft.offered ? " option-on" : ""}`}>
                  <input
                    type="checkbox"
                    checked={draft.offered}
                    onChange={() => edit(term.service_id, { offered: !draft.offered })}
                  />
                  <CheckMark checked={draft.offered} />
                  <span className="option-text">
                    <span className="option-title">{term.name}</span>
                    <span className="option-meta">
                      {formatMoney(term.catalog_price_amount, term.currency, language)} ·{" "}
                      {formatDuration(term.catalog_duration_minutes, language)}
                      {term.service_active ? "" : ` · ${t("salon.hiddenService")}`}
                    </span>
                  </span>
                </label>
                {draft.offered && !(opened.has(term.service_id) || draft.price || draft.duration) ? (
                  <div className="salon-term-fields">
                    <Button
                      variant="plain"
                      size="small"
                      onClick={() => setOpened((current) => new Set(current).add(term.service_id))}
                    >
                      {t("salon.setOwnTerms")}
                    </Button>
                  </div>
                ) : null}
                {draft.offered && (opened.has(term.service_id) || draft.price || draft.duration) ? (
                  <div className="row salon-term-fields">
                    <Field label={t("salon.ownPrice")}>
                      <input
                        className="input"
                        inputMode="decimal"
                        placeholder={moneyInputValue(term.catalog_price_amount)}
                        value={draft.price}
                        onChange={(event) => edit(term.service_id, { price: event.target.value })}
                      />
                    </Field>
                    <Field label={t("salon.ownDuration")}>
                      <input
                        className="input"
                        inputMode="numeric"
                        placeholder={String(term.catalog_duration_minutes)}
                        value={draft.duration}
                        onChange={(event) => edit(term.service_id, { duration: event.target.value.replace(/\D/g, "") })}
                      />
                    </Field>
                  </div>
                ) : null}
                {!termValid ? <span className="small notice-error">{t("change.invalidMoney")}</span> : null}
              </div>
            ))}
        </Section>
      ))}
      {!terms.length ? <Notice>{t("salon.noServicesYet")}</Notice> : null}

      {save.isError ? <Notice kind="error">{errorMessage(language, save.error)}</Notice> : null}
      <BottomBar>
        <Button disabled={!valid || !(detailsChanged || termsChanged)} busy={save.isPending} onClick={() => save.mutate()}>
          {t("salon.save")}
        </Button>
      </BottomBar>
    </Screen>
  );
}

/** Owner: a Telegram link that lets this master join with the Master role (7 days, one use). */
function InviteCard({ master }: { master: SalonMaster }) {
  const { language, t } = useI18n();
  const { platform } = useSession();
  const queryClient = useQueryClient();
  const [copied, setCopied] = useState(false);
  const invite = useMutation({
    mutationFn: () =>
      call(api.POST("/api/app/v1/salon/masters/{master_id}/invite", { params: { path: { master_id: master.id } } })),
    onSuccess: () => {
      platform.haptic("success");
      void queryClient.invalidateQueries({ queryKey: ["salon", "masters"] });
    },
    onError: () => platform.haptic("error"),
  });
  if (master.member?.joined) {
    return (
      <Notice kind="success">{t("salon.joinedAs", { name: master.member.name, role: master.member.role_name })}</Notice>
    );
  }
  const link = invite.data?.url;
  return (
    <Card>
      <span className="card-title">{t("salon.inviteTitle")}</span>
      <span className="muted small">{t("salon.inviteHint")}</span>
      {link ? (
        <>
          <code className="salon-link">{link}</code>
          <div className="row">
            <Button onClick={() => platform.shareLink(link, t("salon.inviteText", { name: master.name }))}>
              {t("salon.share")}
            </Button>
            <Button
              variant="secondary"
              icon="copy"
              onClick={() => {
                void navigator.clipboard?.writeText(link).then(() => setCopied(true), () => undefined);
              }}
            >
              {t(copied ? "salon.copied" : "salon.copy")}
            </Button>
          </div>
        </>
      ) : (
        <Button variant="secondary" busy={invite.isPending} onClick={() => invite.mutate()}>
          {t(master.member ? "salon.newInvite" : "salon.invite")}
        </Button>
      )}
      {invite.isError ? <Notice kind="error">{errorMessage(language, invite.error)}</Notice> : null}
    </Card>
  );
}
