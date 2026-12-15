import { Row, Screen, Section } from "../../components/ui";
import { useI18n } from "../../i18n";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";
import { salonSections, staffOf } from "../../shared/staff";

/**
 * The owner's tab: running the salon (or a solo master's business) from the app. Each section
 * shows only with its team right; the bot token, bot texts, broadcasts and imports stay in the
 * web admin (user, 2026-12-15).
 */
export function SalonHome() {
  const { t } = useI18n();
  const { me } = useSession();
  const staff = staffOf(me);
  const { push } = useNavigation();
  const sections = salonSections(staff);
  return (
    <Screen title={t(staff.masters.length > 1 ? "salon.title" : "salon.titleSolo")}>
      <Section footer={t("salon.webOnly")}>
        {sections.includes("masters") ? (
          <Row
            title={t("salon.masters")}
            subtitle={t("salon.mastersHint")}
            chevron
            onClick={() => push({ name: "salonMasters" })}
          />
        ) : null}
        {sections.includes("services") ? (
          <Row
            title={t("salon.services")}
            subtitle={t("salon.servicesHint")}
            chevron
            onClick={() => push({ name: "salonServices" })}
          />
        ) : null}
        {sections.includes("clients") ? (
          <Row
            title={t("salon.clients")}
            subtitle={t("salon.clientsHint")}
            chevron
            onClick={() => push({ name: "salonClients" })}
          />
        ) : null}
        {sections.includes("finance") ? (
          <Row
            title={t("salon.finance")}
            subtitle={t("salon.financeRowHint")}
            chevron
            onClick={() => push({ name: "salonFinance" })}
          />
        ) : null}
        {sections.includes("settings") ? (
          <Row
            title={t("salon.settings")}
            subtitle={t("salon.settingsHint")}
            chevron
            onClick={() => push({ name: "salonSettings" })}
          />
        ) : null}
      </Section>
    </Screen>
  );
}
