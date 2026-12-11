import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import type { Platform } from "../platform";
import type { Mode } from "./session";

export type Route =
  | { name: "home" }
  | { name: "book" }
  | { name: "appointments"; scope: "future" | "history" }
  | { name: "appointment"; id: string }
  | { name: "reschedule"; id: string }
  | { name: "alternative"; proposalId: string; appointmentId: string }
  | { name: "profile" }
  | { name: "masterList"; period: "requests" | "today" | "tomorrow" | "upcoming" }
  | { name: "masterAppointment"; id: string }
  | { name: "masterTimes"; id: string }
  | { name: "masterChange"; id: string }
  | { name: "scheduleForm"; kind: "availability" | "blocked"; date: string }
  | { name: "windowEdit"; id: string; start: string; end: string }
  | { name: "blockedView"; id: string; start: string; end: string; reason: string }
  | { name: "scheduleTools"; date: string }
  | { name: "conflicts" };

interface Navigation {
  route: Route;
  push: (route: Route) => void;
  back: () => void;
  reset: (route: Route) => void;
}

const NavigationContext = createContext<Navigation | null>(null);

/** A small in-app stack; the host's back button pops it (Telegram BackButton, later Android back). */
export function NavigationProvider({
  platform,
  initial,
  children,
}: {
  platform: Platform;
  initial: Route[];
  children: ReactNode;
}) {
  const [stack, setStack] = useState<Route[]>(initial.length ? initial : [{ name: "home" }]);
  const push = useCallback((route: Route) => setStack((current) => [...current, route]), []);
  const back = useCallback(
    () => setStack((current) => (current.length > 1 ? current.slice(0, -1) : current)),
    [],
  );
  const reset = useCallback((route: Route) => setStack([{ name: "home" }, route]), []);

  useEffect(() => {
    if (stack.length <= 1) return undefined;
    return platform.showBackButton(back);
  }, [platform, stack.length, back]);

  const value = useMemo(
    () => ({ route: stack[stack.length - 1] ?? { name: "home" as const }, push, back, reset }),
    [stack, push, back, reset],
  );
  return <NavigationContext.Provider value={value}>{children}</NavigationContext.Provider>;
}

export function useNavigation(): Navigation {
  const navigation = useContext(NavigationContext);
  if (!navigation) throw new Error("useNavigation outside NavigationProvider");
  return navigation;
}

/** Routing hint from the bot's button; access is still checked by the API.
 *
 * Client: "a_<appointment id hex>" opens a booking, "book" the booking flow.
 * Master: "m_<appointment id hex>" opens the appointment card, "cal" the calendar.
 */
export function routesFromStartParam(startParam: string | null): Route[] {
  const home: Route = { name: "home" };
  if (!startParam) return [home];
  if (startParam === "book") return [home, { name: "book" }];
  const match = /^([am])_([0-9a-f]{32})$/.exec(startParam);
  if (match?.[1] && match[2]) {
    const id = uuidFromHex(match[2]);
    return [home, match[1] === "a" ? { name: "appointment", id } : { name: "masterAppointment", id }];
  }
  return [home];
}

/** Which side opens first: the link's side when it names one, else master for masters. */
export function initialMode(roles: string[], startParam: string | null): Mode {
  const canMaster = roles.includes("master");
  const canClient = roles.includes("client");
  if (startParam && /^(a_|book$)/.test(startParam) && canClient) return "client";
  if (startParam && /^(m_|cal$)/.test(startParam) && canMaster) return "master";
  return canMaster ? "master" : "client";
}

function uuidFromHex(hex: string): string {
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
