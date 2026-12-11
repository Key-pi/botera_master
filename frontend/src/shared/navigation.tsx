import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import type { Platform } from "../platform";

export type Route =
  | { name: "home" }
  | { name: "book" }
  | { name: "appointments"; scope: "future" | "history" }
  | { name: "appointment"; id: string }
  | { name: "reschedule"; id: string }
  | { name: "alternative"; proposalId: string; appointmentId: string }
  | { name: "profile" };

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

/** Routing hint from the bot's button ("a_<appointment id>"); access is still checked by the API. */
export function routesFromStartParam(startParam: string | null): Route[] {
  const home: Route = { name: "home" };
  if (!startParam) return [home];
  if (startParam === "book") return [home, { name: "book" }];
  const match = /^a_([0-9a-f]{32})$/.exec(startParam);
  if (match?.[1]) {
    const hex = match[1];
    const id = `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
    return [home, { name: "appointment", id }];
  }
  return [home];
}
