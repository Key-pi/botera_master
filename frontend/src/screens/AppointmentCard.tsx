import type { AppointmentSummary } from "../api/client";
import { Card } from "../components/ui";
import { useI18n, type MessageKey } from "../i18n";
import { formatDateTime, formatMoney } from "../shared/format";
import { useNavigation } from "../shared/navigation";
import { useSession } from "../shared/session";

export function statusKey(status: string): MessageKey {
  return `status.${status}` as MessageKey;
}

export function AppointmentCard({ appointment }: { appointment: AppointmentSummary }) {
  const { language, t } = useI18n();
  const { timeZone } = useSession();
  const { push } = useNavigation();
  return (
    <Card onClick={() => push({ name: "appointment", id: appointment.id })}>
      <span className="card-title">{formatDateTime(appointment.start_at, timeZone, language)}</span>
      <span className="muted">{appointment.lines.map((line) => line.name).join(", ")}</span>
      <span className="card-meta">
        <span className={`chip chip-${appointment.status}`}>{t(statusKey(appointment.status))}</span>
        <span>{formatMoney(appointment.total_amount, appointment.currency, language)}</span>
      </span>
    </Card>
  );
}
