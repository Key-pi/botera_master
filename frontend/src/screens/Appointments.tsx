import { useInfiniteQuery } from "@tanstack/react-query";

import { api, call } from "../api/client";
import { Button, ErrorView, Loading, Notice, Screen } from "../components/ui";
import { useI18n } from "../i18n";
import { AppointmentCard } from "./AppointmentCard";

export function Appointments({ scope }: { scope: "future" | "history" }) {
  const { t } = useI18n();
  const pages = useInfiniteQuery({
    queryKey: ["appointments", scope],
    initialPageParam: 1,
    queryFn: ({ pageParam }) =>
      call(api.GET("/api/app/v1/client/appointments", { params: { query: { scope, page: pageParam } } })),
    getNextPageParam: (last) => (last.page < last.total_pages ? last.page + 1 : undefined),
  });
  const items = pages.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <Screen title={t(scope === "future" ? "appointments.future" : "appointments.history")}>
      {pages.isPending ? <Loading /> : null}
      {pages.isError ? <ErrorView error={pages.error} onRetry={() => pages.refetch()} /> : null}
      {pages.data && !items.length ? <Notice>{t("appointments.empty")}</Notice> : null}
      <div className="stack">
        {items.map((item) => (
          <AppointmentCard key={item.id} appointment={item} />
        ))}
      </div>
      {pages.hasNextPage ? (
        <Button variant="plain" busy={pages.isFetchingNextPage} onClick={() => pages.fetchNextPage()}>
          {t("appointments.more")}
        </Button>
      ) : null}
    </Screen>
  );
}
