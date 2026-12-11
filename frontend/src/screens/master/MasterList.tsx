import { useInfiniteQuery } from "@tanstack/react-query";

import { api, call } from "../../api/client";
import { Button, Card, ErrorView, Loading, Notice, Screen } from "../../components/ui";
import { useI18n, type MessageKey } from "../../i18n";
import { formatDateTime, formatMoney } from "../../shared/format";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";
import { masterStatusKey } from "./MasterHome";

type Period = "requests" | "today" | "tomorrow" | "upcoming";

/** The bot's working lists: requests, today, tomorrow, upcoming (same selector). */
export function MasterList({ period }: { period: Period }) {
  const { language, t } = useI18n();
  const { timeZone } = useSession();
  const { push } = useNavigation();
  const pages = useInfiniteQuery({
    queryKey: ["master", "list", period],
    initialPageParam: 1,
    queryFn: ({ pageParam }) =>
      call(api.GET("/api/app/v1/master/appointments", { params: { query: { period, page: pageParam } } })),
    getNextPageParam: (last) => (last.page < last.total_pages ? last.page + 1 : undefined),
  });
  const items = pages.data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <Screen title={t(`list.${period}` as MessageKey)}>
      {pages.isPending ? <Loading /> : null}
      {pages.isError ? <ErrorView error={pages.error} onRetry={() => pages.refetch()} /> : null}
      {pages.data && !items.length ? <Notice>{t("list.empty")}</Notice> : null}
      <div className="stack">
        {items.map((item) => (
          <Card key={item.id} onClick={() => push({ name: "masterAppointment", id: item.id })}>
            <span className="card-title">{formatDateTime(item.start_at, timeZone, language)}</span>
            <span>{item.client_name}</span>
            <span className="muted small">{item.service_names.join(", ")}</span>
            <span className="card-meta">
              <span className={`chip chip-${item.status}`}>{t(masterStatusKey(item.status))}</span>
              <span>{formatMoney(item.total_amount, item.currency, language)}</span>
            </span>
          </Card>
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
