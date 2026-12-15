import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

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
  | { name: "conflicts" }
  | { name: "failedNotifications" }
  | { name: "salon" }
  | { name: "salonMasters" }
  | { name: "salonMaster"; id: string }
  | { name: "salonServices" }
  | { name: "salonService"; id: string }
  | { name: "salonCategory"; id: string }
  | { name: "salonClients" }
  | { name: "salonClient"; id: string }
  | { name: "salonFinance" }
  | { name: "salonSettings" }
  | { name: "newBooking"; masterId?: string; date?: string; client?: { id: string; name: string } }
  | { name: "conversations" }
  | { name: "conversation"; clientId: string }
  | { name: "clientMessages" }
  | { name: "salonExpense"; id: string; date: string; amount: number; description: string };

export type Direction = "forward" | "back" | "none";

interface Navigation {
  route: Route;
  /** True on a tab's first screen (no back button; the tab bar shows). */
  isRoot: boolean;
  direction: Direction;
  push: (route: Route) => void;
  back: () => void;
  reset: (route: Route) => void;
  /** Open a tab: its screen becomes the whole stack. */
  switchTab: (route: Route) => void;
  /** Swap the current screen's route in place (a filter the screen keeps when you come back). */
  replace: (route: Route) => void;
  /** A screen with steps (booking) takes the back button first; return true when handled. */
  setBackInterceptor: (handler: (() => boolean) | null) => void;
  /** A step inside one screen moved forward or back (for the entrance animation). */
  markDirection: (direction: Direction) => void;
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
  const [direction, setDirection] = useState<Direction>("none");
  const push = useCallback((route: Route) => {
    setDirection("forward");
    setStack((current) => [...current, route]);
  }, []);
  const interceptor = useRef<(() => boolean) | null>(null);
  const setBackInterceptor = useCallback((handler: (() => boolean) | null) => {
    interceptor.current = handler;
  }, []);
  const back = useCallback(() => {
    setDirection("back");
    if (interceptor.current?.()) return;
    setStack((current) => (current.length > 1 ? current.slice(0, -1) : current));
  }, []);
  const reset = useCallback((route: Route) => {
    setDirection("forward");
    setStack([{ name: "home" }, route]);
  }, []);
  const switchTab = useCallback((route: Route) => {
    setDirection("none");
    setStack([route]);
  }, []);
  const replace = useCallback((route: Route) => {
    setStack((current) => [...current.slice(0, -1), route]);
  }, []);

  useEffect(() => {
    if (stack.length <= 1) return undefined;
    return platform.showBackButton(back);
  }, [platform, stack.length, back]);

  const value = useMemo(
    () => ({
      route: stack[stack.length - 1] ?? { name: "home" as const },
      isRoot: stack.length <= 1,
      direction,
      push,
      back,
      reset,
      switchTab,
      replace,
      setBackInterceptor,
      markDirection: setDirection,
    }),
    [stack, direction, push, back, reset, switchTab, replace, setBackInterceptor],
  );
  return <NavigationContext.Provider value={value}>{children}</NavigationContext.Provider>;
}

/** While `handler` is set, the back button calls it before leaving the screen. */
export function useBackStep(handler: (() => void) | null): void {
  const { setBackInterceptor } = useNavigation();
  useEffect(() => {
    if (!handler) return undefined;
    setBackInterceptor(() => {
      handler();
      return true;
    });
    return () => setBackInterceptor(null);
  }, [handler, setBackInterceptor]);
}

/** Which way the last move went, for the screen's entrance; "none" outside navigation. */
export function useNavigationDirection(): Direction {
  return useContext(NavigationContext)?.direction ?? "none";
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
