import { createContext, useContext } from "react";

import type { Me } from "../api/client";
import type { Platform } from "../platform";

export type Mode = "client" | "master";

export interface Session {
  platform: Platform;
  me: Me;
  /** Which side of the app is shown; a user with both roles can switch. */
  mode: Mode;
  setMode: (mode: Mode) => void;
  /** Partner time zone: every time is shown in it. */
  timeZone: string;
  refreshMe: (me: Me) => void;
}

export const SessionContext = createContext<Session | null>(null);

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession outside SessionContext");
  return session;
}
