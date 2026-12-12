import { useQuery } from "@tanstack/react-query";

import { api, call } from "../api/client";
import { AppointmentRow, NextVisitTicket } from "./AppointmentCard";
import { Button, EmptyState, ErrorView, Loading, Monogram, Screen, Section } from "../components/ui";
import { useI18n } from "../i18n";
import { useNavigation } from "../shared/navigation";
import { useSession } from "../shared/session";
import { ModeSwitch } from "./ModeSwitch";

export function Home() {
  const { t } = useI18n();
  const { me } = useSession();
  const { push, switchTab } = useNavigation();
  const upcoming = useQuery({
    queryKey: ["appointments", "future", 1],
    queryFn: () =>
      call(api.GET("/api/app/v1/client/appointments", { params: { query: { scope: "future", page: 1 } } })),
  });
  const [next, ...later] = upcoming.data?.items ?? [];
  const book = () => push({ name: "book" });

  return (
    <Screen leading={<Monogram name={me.partner.name} />} title={me.partner.name} trailing={<ModeSwitch />}>
      {upcoming.isPending ? <Loading rows={2} /> : null}
      {upcoming.isError ? <ErrorView error={upcoming.error} onRetry={() => upcoming.refetch()} /> : null}
      {next ? <NextVisitTicket appointment={next} /> : null}
      {upcoming.data && !next ? <EmptyState icon="calendar" text={t("home.noUpcoming")} /> : null}
      <Button icon="plus" onClick={book}>
        {t("home.book")}
      </Button>
      {later.length ? (
        <Section
          title={t("home.later")}
          trailing={
            upcoming.data && upcoming.data.total_items > upcoming.data.items.length ? (
              <Button
                variant="plain"
                size="small"
                onClick={() => switchTab({ name: "appointments", scope: "future" })}
              >
                {t("appointments.more")}
              </Button>
            ) : null
          }
        >
          {later.map((item) => (
            <AppointmentRow key={item.id} appointment={item} />
          ))}
        </Section>
      ) : null}
    </Screen>
  );
}
