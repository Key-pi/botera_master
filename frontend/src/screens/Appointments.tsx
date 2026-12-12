import { useInfiniteQuery } from "@tanstack/react-query";

import { api, call } from "../api/client";
import { Button, EmptyState, ErrorView, Loading, Screen, Section, Segmented } from "../components/ui";
import { useI18n } from "../i18n";
import { formatMonth, groupByMonth, localDateInput } from "../shared/format";
import { useNavigation } from "../shared/navigation";
import { useSession } from "../shared/session";
import { AppointmentRow } from "./AppointmentCard";

type Scope = "future" | "history";

/** The client's bookings, coming and past, grouped by month. */
export function Appointments({ scope }: { scope: Scope }) {
  const { language, t } = useI18n();
  const { timeZone } = useSession();
  const { push, replace } = useNavigation();
  // The scope lives in the route, so Back from a booking returns to the same list.
  const setScope = (value: Scope) => replace({ name: "appointments", scope: value });
  const pages = useInfiniteQuery({
    queryKey: ["appointments", scope],
    initialPageParam: 1,
    queryFn: ({ pageParam }) =>
      call(api.GET("/api/app/v1/client/appointments", { params: { query: { scope, page: pageParam } } })),
    getNextPageParam: (last) => (last.page < last.total_pages ? last.page + 1 : undefined),
  });
  const items = (pages.data?.pages.flatMap((page) => page.items) ?? []).map((item) => ({
    ...item,
    date: localDateInput(item.start_at, timeZone),
  }));

  return (
    <Screen title={t("app.tab.bookings")}>
      <Segmented
        items={[
          { value: "future", label: t("appointments.future") },
          { value: "history", label: t("appointments.history") },
        ]}
        value={scope}
        onChange={setScope}
      />
      {pages.isPending ? <Loading /> : null}
      {pages.isError ? <ErrorView error={pages.error} onRetry={() => pages.refetch()} /> : null}
      {pages.data && !items.length ? (
        <EmptyState
          icon="bookings"
          text={t(scope === "future" ? "home.noUpcoming" : "appointments.empty")}
          action={
            scope === "future" ? (
              <Button icon="plus" onClick={() => push({ name: "book" })}>
                {t("home.book")}
              </Button>
            ) : null
          }
        />
      ) : null}
      {groupByMonth(items).map(([month, monthItems]) => (
        <Section key={month} title={formatMonth(month, language)}>
          {monthItems.map((item) => (
            <AppointmentRow key={item.id} appointment={item} />
          ))}
        </Section>
      ))}
      {pages.hasNextPage ? (
        <Button variant="plain" busy={pages.isFetchingNextPage} onClick={() => pages.fetchNextPage()}>
          {t("appointments.more")}
        </Button>
      ) : null}
    </Screen>
  );
}
