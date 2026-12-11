import { useInfiniteQuery } from "@tanstack/react-query";

import { api, call } from "../../api/client";
import { Badge, Button, EmptyState, ErrorView, Loading, Screen, Section, statusTone } from "../../components/ui";
import { useI18n, type MessageKey } from "../../i18n";
import { formatMoney, formatMonth, groupByMonth, localDateInput } from "../../shared/format";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";
import { BookingRow } from "../AppointmentCard";
import { masterStatusKey } from "./MasterHome";

type Period = "requests" | "today" | "tomorrow" | "upcoming";

/** The bot's working lists: requests, today, tomorrow, upcoming (same selector), by month. */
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
  const items = (pages.data?.pages.flatMap((page) => page.items) ?? []).map((item) => ({
    ...item,
    date: localDateInput(item.start_at, timeZone),
  }));

  return (
    <Screen title={t(`list.${period}` as MessageKey)}>
      {pages.isPending ? <Loading /> : null}
      {pages.isError ? <ErrorView error={pages.error} onRetry={() => pages.refetch()} /> : null}
      {pages.data && !items.length ? (
        <EmptyState icon={period === "requests" ? "inbox" : "list"} text={t("list.empty")} />
      ) : null}
      {groupByMonth(items).map(([month, monthItems]) => (
        <Section key={month} title={formatMonth(month, language)}>
          {monthItems.map((item) => (
            <BookingRow
              key={item.id}
              startAt={item.start_at}
              endAt={item.end_at}
              badge={<Badge tone={statusTone(item.status)}>{t(masterStatusKey(item.status))}</Badge>}
              subtitle={
                <>
                  <span className="strong">{item.client_name}</span>
                  {` · ${item.service_names.join(", ")} · ${formatMoney(item.total_amount, item.currency, language)}`}
                </>
              }
              onClick={() => push({ name: "masterAppointment", id: item.id })}
            />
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
