import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useState } from "react";

import { api, call, type Schemas } from "../../api/client";
import { EmptyState, ErrorView, Loading, Notice, Row, Screen, Section } from "../../components/ui";
import { errorMessage, useI18n, type MessageKey } from "../../i18n";
import { formatDateTime } from "../../shared/format";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";

type FailedNotification = Schemas["FailedNotificationOut"];
type Activity = Schemas["ActivityOut"];

/** Messages to clients that did not arrive, as the home count shows them. */
export function FailedNotifications() {
  const { t } = useI18n();
  const [queued, setQueued] = useState(false);
  const failed = useQuery({
    queryKey: ["master", "failed-notifications"],
    queryFn: () => call(api.GET("/api/app/v1/master/failed-notifications")),
  });
  return (
    <Screen title={t("failed.title")}>
      {queued ? <Notice kind="success">{t("failed.queued")}</Notice> : null}
      {failed.isPending ? <Loading /> : null}
      {failed.isError ? <ErrorView error={failed.error} onRetry={() => failed.refetch()} /> : null}
      {failed.data && failed.data.items.length === 0 ? <EmptyState icon="check" text={t("failed.empty")} /> : null}
      {failed.data && failed.data.items.length ? (
        <FailedNotificationsSection items={failed.data.items} withBooking onResent={() => setQueued(true)} />
      ) : null}
    </Screen>
  );
}

/** Each failed message with its reason and "Send again"; on a booking card, the booking's own. */
export function FailedNotificationsSection({
  items,
  withBooking = false,
  onResent,
}: {
  items: FailedNotification[];
  withBooking?: boolean;
  /** The resent line leaves the list, so the screen around it confirms the resend. */
  onResent: () => void;
}) {
  const { language, t } = useI18n();
  const { timeZone, platform } = useSession();
  const { push } = useNavigation();
  const queryClient = useQueryClient();
  const resend = useMutation({
    mutationFn: (id: string) =>
      call(
        api.POST("/api/app/v1/master/failed-notifications/{notification_id}/resend", {
          params: { path: { notification_id: id } },
        }),
      ),
    onSuccess: () => {
      platform.haptic("success");
      onResent();
      void queryClient.invalidateQueries({ queryKey: ["master"] });
    },
    onError: () => platform.haptic("error"),
  });
  return (
    <>
      <Section title={withBooking ? undefined : t("failed.title")} footer={t("failed.hint")}>
        {items.map((item) => (
          <Fragment key={item.id}>
            <Row
              title={withBooking ? item.client_name || item.title : item.title}
              subtitle={
                <>
                  {withBooking && item.client_name ? <span className="failed-line">{item.title}</span> : null}
                  {withBooking && item.appointment_start_at ? (
                    <span className="failed-line">
                      {t("failed.booking", {
                        time: formatDateTime(item.appointment_start_at, timeZone, language),
                      })}
                    </span>
                  ) : null}
                  <span className="failed-line failed-reason">
                    {t(`failed.reason.${item.reason}` as MessageKey)}
                  </span>
                </>
              }
              chevron={withBooking && Boolean(item.appointment_id)}
              onClick={
                withBooking && item.appointment_id
                  ? () => push({ name: "masterAppointment", id: item.appointment_id! })
                  : undefined
              }
            />
            {item.can_resend ? (
              <Row
                tone="accent"
                title={t("failed.resend")}
                disabled={resend.isPending}
                onClick={() => resend.mutate(item.id)}
              />
            ) : null}
          </Fragment>
        ))}
      </Section>
      {resend.isError ? <Notice kind="error">{errorMessage(language, resend.error)}</Notice> : null}
    </>
  );
}

/** The card's recent history, the same lines the admin card shows. */
export function ActivitySection({ items }: { items: Activity[] }) {
  const { language, t } = useI18n();
  const { timeZone } = useSession();
  if (!items.length) return null;
  return (
    <Section title={t("activity.title")}>
      {items.map((item, index) => (
        <Row
          key={`${item.at}-${index}`}
          title={item.title}
          subtitle={item.reason ? `${item.actor}: ${item.reason}` : item.actor}
          detail={<span className="activity-time">{formatDateTime(item.at, timeZone, language)}</span>}
        />
      ))}
    </Section>
  );
}
