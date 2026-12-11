import { Button } from "../components/ui";
import { useI18n } from "../i18n";
import { useSession } from "../shared/session";

/** For someone who is both the master and a client of this partner: switch sides. */
export function ModeSwitch() {
  const { t } = useI18n();
  const { me, mode, setMode } = useSession();
  if (!(me.roles.includes("master") && me.roles.includes("client"))) return null;
  return (
    <Button variant="plain" onClick={() => setMode(mode === "master" ? "client" : "master")}>
      {t(mode === "master" ? "app.asClient" : "app.asMaster")}
    </Button>
  );
}
