import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { api, call, setSessionToken, type Me } from "./api/client";
import { EmptyState, ErrorView, Loading, Screen } from "./components/ui";
import { I18nContext, normalizeLanguage, setTextOverrides, translate, type I18n } from "./i18n";
import type { Platform } from "./platform";
import { setPartnerLook } from "./shared/appearance";
import { initialMode, NavigationProvider, routesFromStartParam, useNavigation } from "./shared/navigation";
import { SessionContext, useSession, type Mode, type Session } from "./shared/session";
import { TabBar } from "./shared/TabBar";
import { AppointmentDetail } from "./screens/AppointmentDetail";
import { Appointments } from "./screens/Appointments";
import { Booking } from "./screens/Booking";
import { Home } from "./screens/Home";
import { Profile } from "./screens/Profile";
import { Alternative, Reschedule } from "./screens/Reschedule";
import { ChangeEditor } from "./screens/master/ChangeEditor";
import { FailedNotifications } from "./screens/master/Delivery";
import { Conflicts } from "./screens/master/Conflicts";
import { MasterAppointmentScreen } from "./screens/master/MasterAppointmentScreen";
import { CalendarStateProvider, MasterHome } from "./screens/master/MasterHome";
import { MasterList } from "./screens/master/MasterList";
import { ProposeTimes } from "./screens/master/ProposeTimes";
import { BlockedView, ScheduleForm, ScheduleTools, WindowEdit } from "./screens/master/ScheduleScreens";
import { SalonClient, SalonClients } from "./screens/salon/SalonClients";
import { SalonExpense, SalonFinance } from "./screens/salon/SalonFinance";
import { ClientMessages, Conversation, Conversations } from "./screens/Conversation";
import { NewBooking } from "./screens/master/NewBooking";
import { SalonHome } from "./screens/salon/SalonHome";
import { SalonSettings } from "./screens/salon/SalonSettings";
import { SalonMaster } from "./screens/salon/SalonMaster";
import { SalonMasters } from "./screens/salon/SalonMasters";
import { SalonCategory, SalonService, SalonServices } from "./screens/salon/SalonServices";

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
  const [mode, setMode] = useState<Mode | null>(null);
  useEffect(() => {
    if (!login.data) return;
    setMe(login.data);
    setMode((current) => current ?? initialMode(login.data.roles, platform.startParam()));
  }, [login.data, platform]);
  useEffect(() => platform.ready(), [platform]);

  // A client sees their profile language, a master the partner language (MINI_APP_PLAN.md).
  const language = normalizeLanguage(
    (mode === "master" ? me?.partner.language : me?.language) ?? navigator.language.slice(0, 2),
  );
  // The partner's own colors (admin > Bot > Mini App > Colors) over the Telegram theme.
  const accentColor = me?.accent_color ?? "";
  const tintBackground = me?.tint_background ?? false;
  useEffect(() => setPartnerLook({ accentColor, tintBackground }), [accentColor, tintBackground]);
  const overrides = me?.text_overrides;
  const i18n = useMemo<I18n>(() => {
    // The partner's own wording (admin > Bot > Mini App > Texts) wins over the built-in texts.
    setTextOverrides(overrides);
    return { language, t: (key, params) => translate(language, key, params) };
  }, [language, overrides]);

  let content;
  if (!initData || !botId) {
    content = (
      <Screen>
        <EmptyState icon="sparkle" text={i18n.t("app.openFromBot")} />
      </Screen>
    );
  } else if (login.isError) {
    content = (
      <Screen>
        <ErrorView error={login.error} />
      </Screen>
    );
  } else if (!me || !mode) {
    content = (
      <Screen>
        <Loading />
      </Screen>
    );
  } else {
    const session: Session = {
      platform,
      me,
      mode,
      setMode,
      timeZone: me.partner.timezone,
      refreshMe: setMe,
    };
    content = (
      <SessionContext.Provider value={session}>
        {/* A new stack per side: switching sides starts from that side's home. */}
        <NavigationProvider
          key={mode}
          platform={platform}
          initial={routesFromStartParam(mode === initialMode(me.roles, platform.startParam()) ? platform.startParam() : null)}
        >
          <CalendarStateProvider>
            <CurrentScreen />
            <TabBar />
          </CalendarStateProvider>
        </NavigationProvider>
      </SessionContext.Provider>
    );
  }
  return <I18nContext.Provider value={i18n}>{content}</I18nContext.Provider>;
}

function CurrentScreen() {
  const { route } = useNavigation();
  const { mode } = useSession();
  switch (route.name) {
    case "home":
      return mode === "master" ? <MasterHome /> : <Home />;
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
    case "masterList":
      return <MasterList key={route.period} period={route.period} />;
    case "masterAppointment":
      return <MasterAppointmentScreen key={route.id} id={route.id} />;
    case "masterTimes":
      return <ProposeTimes id={route.id} />;
    case "masterChange":
      return <ChangeEditor id={route.id} />;
    case "scheduleForm":
      return <ScheduleForm kind={route.kind} date={route.date} />;
    case "windowEdit":
      return <WindowEdit id={route.id} start={route.start} end={route.end} />;
    case "blockedView":
      return <BlockedView id={route.id} start={route.start} end={route.end} reason={route.reason} />;
    case "scheduleTools":
      return <ScheduleTools date={route.date} />;
    case "conflicts":
      return <Conflicts />;
    case "failedNotifications":
      return <FailedNotifications />;
    case "salon":
      return <SalonHome />;
    case "salonMasters":
      return <SalonMasters />;
    case "salonMaster":
      return <SalonMaster key={route.id} id={route.id} />;
    case "salonServices":
      return <SalonServices />;
    case "salonService":
      return <SalonService key={route.id} id={route.id} />;
    case "salonCategory":
      return <SalonCategory key={route.id} id={route.id} />;
    case "salonClients":
      return <SalonClients />;
    case "salonClient":
      return <SalonClient key={route.id} id={route.id} />;
    case "salonFinance":
      return <SalonFinance />;
    case "salonSettings":
      return <SalonSettings />;
    case "conversations":
      return <Conversations />;
    case "conversation":
      return <Conversation key={route.clientId} clientId={route.clientId} />;
    case "clientMessages":
      return <ClientMessages />;
    case "newBooking":
      return <NewBooking masterId={route.masterId} date={route.date} client={route.client} />;
    case "salonExpense":
      return <SalonExpense key={route.id} id={route.id} date={route.date} amount={route.amount} description={route.description} />;
  }
}
