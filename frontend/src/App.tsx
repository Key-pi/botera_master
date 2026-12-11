import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { api, call, setSessionToken, type Me } from "./api/client";
import { ErrorView, Loading, Notice, Screen } from "./components/ui";
import { I18nContext, normalizeLanguage, translate, type I18n } from "./i18n";
import type { Platform } from "./platform";
import { NavigationProvider, routesFromStartParam, useNavigation } from "./shared/navigation";
import { SessionContext, type Session } from "./shared/session";
import { AppointmentDetail } from "./screens/AppointmentDetail";
import { Appointments } from "./screens/Appointments";
import { Booking } from "./screens/Booking";
import { Home } from "./screens/Home";
import { Profile } from "./screens/Profile";
import { Alternative, Reschedule } from "./screens/Reschedule";

export function App({ platform }: { platform: Platform }) {
  const initData = platform.initData();
  const botId = platform.botId();
  const login = useQuery({
    queryKey: ["login", botId],
    enabled: Boolean(initData && botId),
    staleTime: Infinity,
    retry: false,
    queryFn: async () => {
      const result = await call(
        api.POST("/api/app/v1/auth/telegram", {
          body: { bot_id: botId ?? 0, init_data: initData ?? "" },
        }),
      );
      setSessionToken(result.token);
      return result;
    },
  });
  const [me, setMe] = useState<Me | null>(null);
  useEffect(() => {
    if (login.data) setMe(login.data);
  }, [login.data]);
  useEffect(() => platform.ready(), [platform]);

  const language = normalizeLanguage(me?.language ?? navigator.language.slice(0, 2));
  const i18n = useMemo<I18n>(
    () => ({ language, t: (key, params) => translate(language, key, params) }),
    [language],
  );

  let content;
  if (!initData || !botId) {
    content = (
      <Screen>
        <Notice>{i18n.t("app.openFromBot")}</Notice>
      </Screen>
    );
  } else if (login.isError) {
    content = (
      <Screen>
        <ErrorView error={login.error} />
      </Screen>
    );
  } else if (!me) {
    content = (
      <Screen>
        <Loading />
      </Screen>
    );
  } else if (!me.roles.includes("client")) {
    content = (
      <Screen title={me.partner.name}>
        <Notice>{i18n.t("app.masterSoon")}</Notice>
      </Screen>
    );
  } else {
    const session: Session = { platform, me, timeZone: me.partner.timezone, refreshMe: setMe };
    content = (
      <SessionContext.Provider value={session}>
        <NavigationProvider platform={platform} initial={routesFromStartParam(platform.startParam())}>
          <CurrentScreen />
        </NavigationProvider>
      </SessionContext.Provider>
    );
  }
  return <I18nContext.Provider value={i18n}>{content}</I18nContext.Provider>;
}

function CurrentScreen() {
  const { route } = useNavigation();
  switch (route.name) {
    case "home":
      return <Home />;
    case "book":
      return <Booking />;
    case "appointments":
      return <Appointments scope={route.scope} />;
    case "appointment":
      return <AppointmentDetail key={route.id} id={route.id} />;
    case "reschedule":
      return <Reschedule id={route.id} />;
    case "alternative":
      return <Alternative proposalId={route.proposalId} appointmentId={route.appointmentId} />;
    case "profile":
      return <Profile />;
  }
}
