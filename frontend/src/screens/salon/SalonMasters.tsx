import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { api, call, newIdempotencyKey, type Schemas } from "../../api/client";
import { Badge, Button, Card, ErrorView, Field, Loading, Monogram, Notice, Row, Screen, Section } from "../../components/ui";
import { errorMessage, useI18n } from "../../i18n";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";

type SalonMaster = Schemas["SalonMasterOut"];

/** The salon's masters (calendars): who takes bookings, in the order clients see them. */
export function SalonMasters() {
  const { language, t } = useI18n();
  const { platform, refreshMe } = useSession();
  const { push } = useNavigation();
  const queryClient = useQueryClient();
  const masters = useQuery({
    queryKey: ["salon", "masters"],
    queryFn: () => call(api.GET("/api/app/v1/salon/masters")),
  });
  const [name, setName] = useState("");
  const [ordering, setOrdering] = useState(false);
  const reorder = useMutation({
    // The order clients see: every master whose place changed gets its index (same service).
    mutationFn: async (ordered: SalonMaster[]) => {
      for (const [index, master] of ordered.entries()) {
        if (master.sort_order === index) continue;
        await call(
          api.PUT("/api/app/v1/salon/masters/{master_id}", {
            params: { path: { master_id: master.id } },
            body: { name: master.name, description: master.description, sort_order: index, is_active: master.is_active },
          }),
        );
      }
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["salon", "masters"] });
      void call(api.GET("/api/app/v1/me")).then(refreshMe, () => undefined);
    },
    onError: () => platform.haptic("error"),
  });
  const key = useRef(newIdempotencyKey());
  const add = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/app/v1/salon/masters", {
          params: { header: { "Idempotency-Key": key.current } },
          body: { name: name.trim(), description: "" },
        }),
      ),
    onSuccess: (master) => {
      platform.haptic("success");
      key.current = newIdempotencyKey();
      setName("");
      void queryClient.invalidateQueries({ queryKey: ["salon", "masters"] });
      // The calendar strips and lists take the masters from the session profile.
      void call(api.GET("/api/app/v1/me")).then(refreshMe, () => undefined);
      push({ name: "salonMaster", id: master.id });
    },
    onError: () => platform.haptic("error"),
  });

  if (masters.isPending) return <Screen title={t("salon.masters")}><Loading /></Screen>;
  if (masters.isError) {
    return <Screen title={t("salon.masters")}><ErrorView error={masters.error} onRetry={() => masters.refetch()} /></Screen>;
  }
  const move = (from: number, to: number) => {
    const ordered = [...masters.data];
    const [item] = ordered.splice(from, 1);
    if (!item) return;
    ordered.splice(to, 0, item);
    platform.haptic("light");
    reorder.mutate(ordered);
  };
  return (
    <Screen title={t("salon.masters")}>
      <Section
        footer={t("salon.mastersOrder")}
        trailing={
          masters.data.length > 1 ? (
            <Button variant="plain" size="small" onClick={() => setOrdering(!ordering)}>
              {t(ordering ? "salon.orderDone" : "salon.order")}
            </Button>
          ) : null
        }
      >
        {masters.data.map((master, index) =>
          ordering ? (
            <Row
              key={master.id}
              title={master.name}
              detail={
                <span className="row">
                  <Button
                    variant="plain"
                    size="small"
                    icon="arrowUp"
                    aria-label={t("salon.moveUp")}
                    disabled={index === 0 || reorder.isPending}
                    onClick={() => move(index, index - 1)}
                  >
                    {""}
                  </Button>
                  <Button
                    variant="plain"
                    size="small"
                    icon="arrowDown"
                    aria-label={t("salon.moveDown")}
                    disabled={index === masters.data.length - 1 || reorder.isPending}
                    onClick={() => move(index, index + 1)}
                  >
                    {""}
                  </Button>
                </span>
              }
            />
          ) : (
          <Row
            key={master.id}
            leading={<Monogram name={master.name} />}
            title={master.name}
            subtitle={
              master.member
                ? t(master.member.joined ? "salon.memberJoined" : "salon.memberInvited", { role: master.member.role_name })
                : master.description || undefined
            }
            detail={master.is_active ? undefined : <Badge>{t("salon.off")}</Badge>}
            chevron
            onClick={() => push({ name: "salonMaster", id: master.id })}
          />
          ),
        )}
      </Section>
      <Card>
        <Field label={t("salon.addMaster")}>
          <input
            className="input"
            value={name}
            maxLength={255}
            placeholder={t("salon.masterNamePlaceholder")}
            onChange={(event) => {
              key.current = newIdempotencyKey();
              setName(event.target.value);
            }}
          />
        </Field>
        {add.isError ? <Notice kind="error">{errorMessage(language, add.error)}</Notice> : null}
        <Button icon="plus" disabled={!name.trim()} busy={add.isPending} onClick={() => add.mutate()}>
          {t("salon.add")}
        </Button>
      </Card>
    </Screen>
  );
}
