import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { api, call, newIdempotencyKey } from "../../api/client";
import { BottomBar, Button, Card, ErrorView, Field, Loading, Notice, Row, Screen, Section, Segmented } from "../../components/ui";
import { errorMessage, useI18n } from "../../i18n";
import { formatMoney, moneyInputValue, parseMoneyInput } from "../../shared/format";
import { useNavigation } from "../../shared/navigation";
import { useSession } from "../../shared/session";

type Period = "day" | "week" | "month";

function rangeLabel(period: Period, start: string, end: string, language: string): string {
  const day = (value: string, options: Intl.DateTimeFormatOptions) =>
    new Intl.DateTimeFormat(language, { timeZone: "UTC", ...options }).format(new Date(`${value}T00:00:00Z`));
  if (period === "day") return day(start, { weekday: "short", day: "numeric", month: "long" });
  if (period === "month") return day(start, { month: "long", year: "numeric" });
  return `${day(start, { day: "numeric", month: "short" })} – ${day(end, { day: "numeric", month: "short" })}`;
}

/**
 * Money for a day, week or month: the admin's finance report (`finance_report_for_partner`),
 * by master in a salon, and expenses. A role with reports for its own calendar sees its row only.
 */
export function SalonFinance() {
  const { language, t } = useI18n();
  const { push } = useNavigation();
  const [period, setPeriod] = useState<Period>("month");
  const [date, setDate] = useState<string | undefined>(undefined);
  const report = useQuery({
    queryKey: ["salon", "finance", period, date ?? "today"],
    queryFn: () =>
      call(api.GET("/api/app/v1/salon/finance", { params: { query: { period, ...(date ? { date } : {}) } } })),
    placeholderData: (previous) => previous,
  });
  const data = report.data;
  const money = (amount: number) => formatMoney(amount, data?.currency ?? "UAH", language);
  return (
    <Screen title={t("salon.finance")}>
      <Segmented
        items={[
          { value: "day", label: t("salon.period.day") },
          { value: "week", label: t("salon.period.week") },
          { value: "month", label: t("salon.period.month") },
        ]}
        value={period}
        onChange={(value) => setPeriod(value)}
      />
      {report.isError ? <ErrorView error={report.error} onRetry={() => report.refetch()} /> : null}
      {!data ? (
        report.isPending ? <Loading /> : null
      ) : (
        <>
          <div className="line salon-period">
            <Button variant="plain" size="small" icon="chevronLeft" aria-label={t("salon.previous")} onClick={() => setDate(data.previous_date)}>
              {""}
            </Button>
            <span className="card-title">{rangeLabel(period, data.start_date, data.end_date, language)}</span>
            <Button variant="plain" size="small" icon="chevronRight" aria-label={t("salon.next")} onClick={() => setDate(data.next_date)}>
              {""}
            </Button>
          </div>
          {data.totals ? (
            <>
              <Card>
                <span className="muted small">{t("salon.revenue")}</span>
                <span className="salon-big">{money(data.totals.actual_revenue_amount)}</span>
                <span className="muted small">
                  {t("salon.revenueSplit", {
                    services: money(data.totals.actual_service_revenue_amount),
                    penalties: money(data.totals.actual_penalty_revenue_amount),
                  })}
                </span>
              </Card>
              <Section footer={t("salon.financeHint")}>
                <Row title={t("salon.expected")} detail={money(data.totals.expected_revenue_amount)} />
                <Row title={t("salon.expenses")} detail={money(data.totals.expense_amount)} />
                <Row title={t("salon.net")} detail={money(data.totals.net_actual_amount)} tone={data.totals.net_actual_amount < 0 ? "danger" : undefined} />
              </Section>
            </>
          ) : null}
          {data.masters.length ? (
            <Section title={t(data.totals ? "salon.byMaster" : "salon.myVisits")}>
              {data.masters.map((row) => (
                <Row
                  key={row.master_id}
                  title={row.master_name}
                  subtitle={t("salon.masterLine", {
                    visits: row.completed_count,
                    noShows: row.no_show_count,
                    ahead: row.expected_count,
                    expected: money(row.expected_service_revenue_amount),
                  })}
                  detail={money(row.actual_service_revenue_amount)}
                />
              ))}
            </Section>
          ) : null}
          {data.totals ? (
            <Section title={t("salon.expenses")}>
              {data.expenses.map((expense) => (
                <Row
                  key={expense.id}
                  title={expense.description}
                  subtitle={rangeLabel("day", expense.date, expense.date, language)}
                  detail={formatMoney(expense.amount, expense.currency, language)}
                  chevron={data.can_edit_expenses}
                  onClick={
                    data.can_edit_expenses
                      ? () =>
                          push({
                            name: "salonExpense",
                            id: expense.id,
                            date: expense.date,
                            amount: expense.amount,
                            description: expense.description,
                          })
                      : undefined
                  }
                />
              ))}
              {data.can_edit_expenses ? (
                <Row
                  title={t("salon.addExpense")}
                  tone="accent"
                  onClick={() =>
                    push({
                      name: "salonExpense",
                      id: "new",
                      date: period === "day" ? data.start_date : data.date,
                      amount: 0,
                      description: "",
                    })
                  }
                />
              ) : null}
            </Section>
          ) : null}
        </>
      )}
    </Screen>
  );
}

/** Add (id `new`) or change one expense; deleting keeps a record in the activity log. */
export function SalonExpense({ id, date, amount, description }: { id: string; date: string; amount: number; description: string }) {
  const { language, t } = useI18n();
  const { platform } = useSession();
  const { back } = useNavigation();
  const queryClient = useQueryClient();
  const key = useRef(newIdempotencyKey());
  const isNew = id === "new";
  const [day, setDay] = useState(date);
  const [sum, setSum] = useState(isNew ? "" : moneyInputValue(amount));
  const [text, setText] = useState(description);
  const value = parseMoneyInput(sum);
  const valid = Boolean(day) && value !== null && value > 0 && text.trim().length > 0;
  const done = () => {
    platform.haptic("success");
    void queryClient.invalidateQueries({ queryKey: ["salon", "finance"] });
    back();
  };
  const save = useMutation({
    mutationFn: () => {
      const body = { date: day, amount: value ?? 0, description: text.trim() };
      return isNew
        ? call(api.POST("/api/app/v1/salon/expenses", { params: { header: { "Idempotency-Key": key.current } }, body }))
        : call(api.PUT("/api/app/v1/salon/expenses/{expense_id}", { params: { path: { expense_id: id } }, body }));
    },
    onSuccess: done,
    onError: () => platform.haptic("error"),
  });
  const remove = useMutation({
    mutationFn: () => call(api.DELETE("/api/app/v1/salon/expenses/{expense_id}", { params: { path: { expense_id: id } } })),
    onSuccess: done,
    onError: () => platform.haptic("error"),
  });
  const touch = () => {
    key.current = newIdempotencyKey();
  };
  return (
    <Screen title={isNew ? t("salon.newExpense") : description}>
      <Card>
        <Field label={t("salon.expenseWhat")}>
          <input className="input" value={text} maxLength={255} onChange={(event) => { touch(); setText(event.target.value); }} />
        </Field>
        <div className="row">
          <Field label={t("salon.amount")}>
            <input className="input" inputMode="decimal" value={sum} onChange={(event) => { touch(); setSum(event.target.value); }} />
          </Field>
          <Field label={t("salon.date")}>
            <input className="input" type="date" value={day} onChange={(event) => { touch(); setDay(event.target.value); }} />
          </Field>
        </div>
        {sum && value === null ? <span className="small notice-error">{t("change.invalidMoney")}</span> : null}
      </Card>
      {!isNew ? (
        <Button
          variant="danger"
          busy={remove.isPending}
          onClick={() => {
            void (async () => {
              if (await platform.confirm(t("salon.askDeleteExpense"))) remove.mutate();
            })();
          }}
        >
          {t("salon.deleteExpense")}
        </Button>
      ) : null}
      {save.isError || remove.isError ? (
        <Notice kind="error">{errorMessage(language, save.error ?? remove.error)}</Notice>
      ) : null}
      <BottomBar>
        <Button disabled={!valid} busy={save.isPending} onClick={() => save.mutate()}>
          {t(isNew ? "salon.add" : "salon.save")}
        </Button>
      </BottomBar>
    </Screen>
  );
}
