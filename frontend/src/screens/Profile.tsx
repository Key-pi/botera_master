import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { api, call } from "../api/client";
import { Button, Field, Notice, Row, Screen, Section, Segmented } from "../components/ui";
import { errorMessage, LANGUAGES, useI18n, type Language } from "../i18n";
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
    </Screen>
  );
}
