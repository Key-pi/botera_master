import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, call } from "../api/client";
import { Button, Field, Notice, Row, Screen, Section, Segmented, Toggle } from "../components/ui";
import { errorMessage, LANGUAGES, useI18n, type Language, type MessageKey } from "../i18n";
import { formatDate, formatMoney } from "../shared/format";
import { useNavigation } from "../shared/navigation";
import { useSession } from "../shared/session";

const LANGUAGE_NAMES: Record<Language, string> = { uk: "Українська", ru: "Русский", en: "English" };

export function Profile() {
  const { language, t } = useI18n();
  const { me, refreshMe, platform } = useSession();
  const { push } = useNavigation();
  const [name, setName] = useState(me.client?.display_name ?? "");
  const [phone, setPhone] = useState("");
  const [chosenLanguage, setChosenLanguage] = useState(me.language);
  const save = useMutation({
    mutationFn: () =>
      call(
        api.PATCH("/api/app/v1/client/profile", {
          body: { name, language: chosenLanguage, ...(phone.trim() ? { phone } : {}) },
        }),
      ),
    onSuccess: (updated) => {
      platform.haptic("success");
      setPhone("");
      refreshMe(updated);
    },
  });

  const broadcasts = useMutation({
    mutationFn: (optOut: boolean) =>
      call(api.PATCH("/api/app/v1/client/profile", { body: { marketing_opt_out: optOut } })),
    onSuccess: (updated) => {
      platform.haptic("success");
      refreshMe(updated);
    },
  });
  const receivesNews = !(broadcasts.isPending ? broadcasts.variables : me.client?.marketing_opt_out);

  return (
    <Screen title={t("profile.title")}>
      <Section>
        <Row
          title={t("chat.writeTo", { name: me.partner.name })}
          subtitle={t("chat.writeHint")}
          chevron
          onClick={() => push({ name: "clientMessages" })}
        />
      </Section>
      <Debts />
      <Field label={t("profile.name")}>
        <input
          className="input"
          value={name}
          maxLength={255}
          autoComplete="name"
          onChange={(event) => setName(event.target.value)}
        />
      </Field>
      <Field label={t("profile.phone")} hint={me.client?.has_phone ? t("profile.phoneSaved") : undefined}>
        <input
          className="input"
          type="tel"
          autoComplete="tel"
          value={phone}
          onChange={(event) => setPhone(event.target.value)}
        />
      </Field>
      <div className="field">
        <span className="field-label">{t("profile.language")}</span>
        <Segmented
          items={LANGUAGES.map((code) => ({ value: code, label: LANGUAGE_NAMES[code] }))}
          value={chosenLanguage as Language}
          onChange={setChosenLanguage}
        />
      </div>
      {save.isSuccess ? <Notice kind="success">{t("profile.saved")}</Notice> : null}
      {save.isError ? <Notice kind="error">{errorMessage(language, save.error)}</Notice> : null}
      <Button busy={save.isPending} disabled={!name.trim()} onClick={() => save.mutate()}>
        {t("profile.save")}
      </Button>
      <Section title={t("profile.messages")}>
        <Toggle
          checked={receivesNews}
          disabled={broadcasts.isPending}
          onChange={(value) => broadcasts.mutate(!value)}
          title={t("profile.news")}
          hint={t("profile.newsHint")}
        />
      </Section>
      {broadcasts.isError ? <Notice kind="error">{errorMessage(language, broadcasts.error)}</Notice> : null}
    </Screen>
  );
}

/** Unpaid penalties, as the bot's "Debts" shows them; nothing when there are none. */
function Debts() {
  const { language, t } = useI18n();
  const { me } = useSession();
  const debts = useQuery({
    queryKey: ["client", "debts"],
    queryFn: () => call(api.GET("/api/app/v1/client/debts")),
  });
  if (!debts.data || debts.data.items.length === 0) return null;
  const zone = me.partner.timezone;
  const total = debts.data.totals
    .map((item) => formatMoney(item.amount, item.currency, language))
    .join(" + ");
  return (
    <Section title={t("debts.title")} trailing={<span className="debt-total">{total}</span>} footer={t("debts.hint")}>
      {debts.data.items.map((item) => (
        <Row
          key={item.id}
          title={t(`debts.reason.${item.reason}` as MessageKey)}
          subtitle={
            item.status === "applied_to_appointment"
              ? t("debts.applied", { date: formatDate(item.created_at, zone, language) })
              : formatDate(item.created_at, zone, language)
          }
          detail={formatMoney(item.amount, item.currency, language)}
        />
      ))}
    </Section>
  );
}
