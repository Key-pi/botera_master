import { useQuery } from "@tanstack/react-query";

import { api, call } from "../api/client";
import { Count } from "../components/ui";
import { Icon, type IconName } from "../components/icons";
import { useI18n, type MessageKey } from "../i18n";
import { todayIn } from "./format";
import { useNavigation, type Route } from "./navigation";
import { useSession } from "./session";
import { salonSections, staffOf, type Staff } from "./staff";

interface Tab {
  route: Route;
  label: MessageKey;
  icon: IconName;
  count?: number;
}

function sameTab(a: Route, b: Route): boolean {
  if (a.name !== b.name) return false;
  if (a.name === "masterList" && b.name === "masterList") return a.period === b.period;
  return true;
}

/**
 * The owner's tab: the Salon home, or (a role with one section, such as a master's own clients)
 * that section itself under its own name.
 */
function salonTab(staff: Staff): Tab | null {
  const sections = salonSections(staff);
  if (sections.length === 1 && sections[0] === "clients") {
    return { route: { name: "salonClients" }, label: "salon.clients", icon: "profile" };
  }
  if (sections.length === 1 && sections[0] === "finance") {
    return { route: { name: "salonFinance" }, label: "salon.finance", icon: "list" };
  }
  if (!sections.length) return null;
  return { route: { name: "salon" }, label: staff.masters.length > 1 ? "app.tab.salon" : "app.tab.business", icon: "salon" };
}

/** The sections of each side; shown on a section's first screen only. */
export function TabBar() {
  const { t } = useI18n();
  const { me, mode, timeZone } = useSession();
  const staff = staffOf(me);
  const { route, isRoot, switchTab } = useNavigation();
  const summary = useQuery({
    queryKey: ["master", "summary"],
    queryFn: () => call(api.GET("/api/app/v1/master/summary")),
    enabled: mode === "master",
  });
  if (!isRoot) return null;

  const tabs: Tab[] =
    mode === "master"
      ? ([
          { route: { name: "home" }, label: "app.tab.calendar", icon: "calendar" },
          staff.can("bookings.view")
            ? {
                route: { name: "masterList", period: "requests" },
                label: "app.tab.requests",
                icon: "inbox",
                count: summary.data?.request_count,
              }
            : null,
          staff.can("bookings.view")
            ? { route: { name: "masterList", period: "upcoming" }, label: "app.tab.bookings", icon: "list" }
            : null,
          staff.can("schedule.hours")
            ? {
                route: { name: "scheduleTools", date: summary.data?.today ?? todayIn(timeZone) },
                label: "app.tab.schedule",
                icon: "schedule",
              }
            : null,
          salonTab(staff),
        ].filter(Boolean) as Tab[])
      : [
          { route: { name: "home" }, label: "app.tab.home", icon: "home" },
          { route: { name: "appointments", scope: "future" }, label: "app.tab.bookings", icon: "bookings" },
          { route: { name: "profile" }, label: "app.tab.profile", icon: "profile" },
        ];

  return (
    <nav className="tabbar">
      {tabs.map((tab) => {
        const active = sameTab(route, tab.route);
        return (
          <button
            key={tab.label}
            type="button"
            className={`tab${active ? " tab-on" : ""}`}
            aria-current={active ? "page" : undefined}
            onClick={() => {
              if (!active) switchTab(tab.route);
            }}
          >
            <Icon name={tab.icon} size={26} />
            {t(tab.label)}
            {tab.count ? <Count value={tab.count} tone="danger" /> : null}
          </button>
        );
      })}
    </nav>
  );
}
