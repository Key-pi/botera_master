import { useQuery } from "@tanstack/react-query";

import { api, call } from "../api/client";
import { AppointmentCard } from "./AppointmentCard";
import { Button, ErrorView, Loading, Notice, Screen } from "../components/ui";
import { useI18n } from "../i18n";
import { useNavigation } from "../shared/navigation";
import { useSession } from "../shared/session";
import { ModeSwitch } from "./ModeSwitch";

export function Home() {
  const { t } = useI18n();
  const { me } = useSession();
  const { push } = useNavigation();
  const upcoming = useQuery({
    queryKey: ["appointments", "future", 1],
    queryFn: () =>
      call(api.GET("/api/app/v1/client/appointments", { params: { query: { scope: "future", page: 1 } } })),
  });

  return (
    <Screen title={me.partner.name}>
      <ModeSwitch />
      <Button onClick={() => push({ name: "book" })}>{t("home.book")}</Button>
      <h2 className="section-title">{t("home.upcoming")}</h2>
      {upcoming.isPending ? <Loading /> : null}
      {upcoming.isError ? <ErrorView error={upcoming.error} onRetry={() => upcoming.refetch()} /> : null}
      {upcoming.data && !upcoming.data.items.length ? <Notice>{t("home.noUpcoming")}</Notice> : null}
      <div className="stack">
        {upcoming.data?.items.map((item) => (
          <AppointmentCard key={item.id} appointment={item} />
        ))}
      </div>
      {upcoming.data && upcoming.data.total_items > upcoming.data.items.length ? (
        <Button variant="plain" onClick={() => push({ name: "appointments", scope: "future" })}>
          {t("appointments.more")}
        </Button>
      ) : null}
      <div className="row">
        <Button variant="secondary" onClick={() => push({ name: "appointments", scope: "history" })}>
          {t("home.history")}
        </Button>
        <Button variant="secondary" onClick={() => push({ name: "profile" })}>
          {t("home.profile")}
        </Button>
      </div>
    </Screen>
  );
}
