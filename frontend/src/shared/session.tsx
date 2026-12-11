import { createContext, useContext } from "react";

import type { Me } from "../api/client";
import type { Platform } from "../platform";

export interface Session {
  platform: Platform;
  me: Me;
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
