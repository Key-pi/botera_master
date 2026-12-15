import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { api, call, newIdempotencyKey, type Schemas } from "../../api/client";
import { Badge, BottomBar, Button, Card, CheckMark, ErrorView, Field, Loading, Notice, Row, Screen, Section } from "../../components/ui";
import { errorMessage, useI18n } from "../../i18n";
import { formatDuration, formatMoney, moneyInputValue, parseMoneyInput } from "../../shared/format";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";

type Catalog = Schemas["SalonCatalogOut"];
type Service = Schemas["SalonServiceOut"];
type Category = Schemas["SalonCategoryOut"];

function useCatalog() {
  return useQuery({
    queryKey: ["salon", "services"],
    queryFn: () => call(api.GET("/api/app/v1/salon/services")),
  });
}

/** The catalog: categories and services with the salon's own prices (each master may differ). */
export function SalonServices() {
  const { language, t } = useI18n();
  const { push } = useNavigation();
  const catalog = useCatalog();
  if (catalog.isPending) return <Screen title={t("salon.services")}><Loading /></Screen>;
  if (catalog.isError) {
    return <Screen title={t("salon.services")}><ErrorView error={catalog.error} onRetry={() => catalog.refetch()} /></Screen>;
  }
  const { categories, services } = catalog.data;
  return (
    <Screen title={t("salon.services")}>
      {categories.map((category) => (
        <Section
          key={category.id}
          title={category.is_active ? category.name : `${category.name} · ${t("salon.hidden")}`}
          trailing={
            <Button variant="plain" size="small" onClick={() => push({ name: "salonCategory", id: category.id })}>
              {t("salon.editCategory")}
            </Button>
          }
        >
          {services
            .filter((service) => service.category_id === category.id)
            .map((service) => (
              <Row
                key={service.id}
                title={service.name}
                subtitle={`${formatMoney(service.price_amount, service.currency, language)} · ${formatDuration(service.duration_minutes, language)}`}
                detail={service.is_active ? undefined : <Badge>{t("salon.hidden")}</Badge>}
                chevron
                onClick={() => push({ name: "salonService", id: service.id })}
              />
            ))}
          <Row title={t("salon.addService")} tone="accent" onClick={() => push({ name: "salonService", id: `new:${category.id}` })} />
        </Section>
      ))}
      {!categories.length ? <Notice>{t("salon.noCategories")}</Notice> : null}
      <Button variant="secondary" icon="plus" onClick={() => push({ name: "salonCategory", id: "new" })}>
        {t("salon.addCategory")}
      </Button>
    </Screen>
  );
}

/** Add (id `new:<category>`) or change one service; past bookings keep their own copy. */
export function SalonService({ id }: { id: string }) {
  const { t } = useI18n();
  const catalog = useCatalog();
  if (catalog.isPending) return <Screen title={t("salon.service")}><Loading /></Screen>;
  if (catalog.isError) return <Screen><ErrorView error={catalog.error} onRetry={() => catalog.refetch()} /></Screen>;
  const isNew = id.startsWith("new:");
  const service = isNew ? null : catalog.data.services.find((item) => item.id === id) ?? null;
  if (!isNew && !service) return <Screen><ErrorView error={null} /></Screen>;
  return (
    <ServiceEditor
      key={id}
      catalog={catalog.data}
      service={service}
      categoryId={isNew ? id.slice(4) : (service as Service).category_id}
    />
  );
}

function ServiceEditor({ catalog, service, categoryId }: { catalog: Catalog; service: Service | null; categoryId: string }) {
  const { language, t } = useI18n();
  const { platform } = useSession();
  const { back } = useNavigation();
  const queryClient = useQueryClient();
  const key = useRef(newIdempotencyKey());
  const [name, setName] = useState(service?.name ?? "");
  const [description, setDescription] = useState(service?.description ?? "");
  const [price, setPrice] = useState(service ? moneyInputValue(service.price_amount) : "");
  const [duration, setDuration] = useState(service ? String(service.duration_minutes) : "60");
  const [category, setCategory] = useState(categoryId);
  const [active, setActive] = useState(service?.is_active ?? true);
  const priceAmount = parseMoneyInput(price);
  const minutes = Number.parseInt(duration, 10);
  const valid = name.trim().length > 0 && priceAmount !== null && minutes > 0 && Boolean(category);

  const save = useMutation({
    mutationFn: () => {
      const body = {
        category_id: category,
        name: name.trim(),
        description: description.trim(),
        price_amount: priceAmount ?? 0,
        duration_minutes: minutes,
        sort_order: service?.sort_order ?? 0,
        is_active: active,
      };
      return service
        ? call(api.PUT("/api/app/v1/salon/services/{service_id}", { params: { path: { service_id: service.id } }, body }))
        : call(api.POST("/api/app/v1/salon/services", { params: { header: { "Idempotency-Key": key.current } }, body }));
    },
    onSuccess: () => {
      platform.haptic("success");
      void queryClient.invalidateQueries({ queryKey: ["salon"] });
      void queryClient.invalidateQueries({ queryKey: ["master", "services"] });
      back();
    },
    onError: () => platform.haptic("error"),
  });
  const touch = () => {
    key.current = newIdempotencyKey();
  };

  return (
    <Screen title={service ? service.name : t("salon.newService")}>
      <Card>
        <Field label={t("salon.serviceName")}>
          <input className="input" value={name} maxLength={255} onChange={(event) => { touch(); setName(event.target.value); }} />
        </Field>
        <div className="row">
          <Field label={t("salon.price")}>
            <input className="input" inputMode="decimal" value={price} onChange={(event) => { touch(); setPrice(event.target.value); }} />
          </Field>
          <Field label={t("salon.duration")}>
            <input
              className="input"
              inputMode="numeric"
              value={duration}
              onChange={(event) => { touch(); setDuration(event.target.value.replace(/\D/g, "")); }}
            />
          </Field>
        </div>
        {price && priceAmount === null ? <span className="small notice-error">{t("change.invalidMoney")}</span> : null}
        <Field label={t("salon.category")}>
          <select className="input" value={category} onChange={(event) => { touch(); setCategory(event.target.value); }}>
            {catalog.categories.map((item: Category) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label={t("salon.serviceDescription")}>
          <textarea
            className="input"
            rows={3}
            maxLength={2000}
            value={description}
            onChange={(event) => { touch(); setDescription(event.target.value); }}
          />
        </Field>
        <label className={`option${active ? " option-on" : ""}`}>
          <input type="checkbox" checked={active} onChange={() => { touch(); setActive(!active); }} />
          <CheckMark checked={active} />
          <span className="option-text">
            <span className="option-title">{t("salon.serviceShown")}</span>
            <span className="option-meta">{t("salon.serviceShownHint")}</span>
          </span>
        </label>
      </Card>
      {save.isError ? <Notice kind="error">{errorMessage(language, save.error)}</Notice> : null}
      <BottomBar>
        <Button disabled={!valid} busy={save.isPending} onClick={() => save.mutate()}>
          {t(service ? "salon.save" : "salon.add")}
        </Button>
      </BottomBar>
    </Screen>
  );
}

/** Add (id `new`) or rename and hide a category. */
export function SalonCategory({ id }: { id: string }) {
  const { t } = useI18n();
  const catalog = useCatalog();
  if (catalog.isPending) return <Screen title={t("salon.category")}><Loading /></Screen>;
  if (catalog.isError) return <Screen><ErrorView error={catalog.error} onRetry={() => catalog.refetch()} /></Screen>;
  const category = id === "new" ? null : catalog.data.categories.find((item) => item.id === id) ?? null;
  if (id !== "new" && !category) return <Screen><ErrorView error={null} /></Screen>;
  return <CategoryEditor key={id} category={category} />;
}

function CategoryEditor({ category }: { category: Category | null }) {
  const { language, t } = useI18n();
  const { platform } = useSession();
  const { back } = useNavigation();
  const queryClient = useQueryClient();
  const key = useRef(newIdempotencyKey());
  const [name, setName] = useState(category?.name ?? "");
  const [active, setActive] = useState(category?.is_active ?? true);
  const save = useMutation({
    mutationFn: () => {
      const body = { name: name.trim(), sort_order: category?.sort_order ?? 0, is_active: active };
      return category
        ? call(api.PUT("/api/app/v1/salon/categories/{category_id}", { params: { path: { category_id: category.id } }, body }))
        : call(api.POST("/api/app/v1/salon/categories", { params: { header: { "Idempotency-Key": key.current } }, body }));
    },
    onSuccess: () => {
      platform.haptic("success");
      void queryClient.invalidateQueries({ queryKey: ["salon"] });
      back();
    },
    onError: () => platform.haptic("error"),
  });
  return (
    <Screen title={category ? category.name : t("salon.newCategory")}>
      <Card>
        <Field label={t("salon.categoryName")}>
          <input
            className="input"
            value={name}
            maxLength={255}
            onChange={(event) => {
              key.current = newIdempotencyKey();
              setName(event.target.value);
            }}
          />
        </Field>
        <label className={`option${active ? " option-on" : ""}`}>
          <input type="checkbox" checked={active} onChange={() => setActive(!active)} />
          <CheckMark checked={active} />
          <span className="option-text">
            <span className="option-title">{t("salon.categoryShown")}</span>
            <span className="option-meta">{t("salon.categoryShownHint")}</span>
          </span>
        </label>
      </Card>
      {save.isError ? <Notice kind="error">{errorMessage(language, save.error)}</Notice> : null}
      <BottomBar>
        <Button disabled={!name.trim()} busy={save.isPending} onClick={() => save.mutate()}>
          {t(category ? "salon.save" : "salon.add")}
        </Button>
      </BottomBar>
    </Screen>
  );
}
