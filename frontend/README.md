# BoteraMaster Mini App

The Telegram Mini App for clients and the partner's master. React + TypeScript + Vite; the
same build will ship to the App Store and Google Play through Capacitor. Plan, decisions, API
endpoints, and error codes: `../docs/spec/MINI_APP_PLAN.md`.

## Layout

- `src/platform/` is the only code that talks to Telegram (`initData`, back button, haptics,
  dialogs). A native implementation replaces it in the store apps; screens never touch
  `window.Telegram`.
- `src/api/client.ts` is the typed API client; `src/api/schema.d.ts` is generated from
  `openapi.json`, which is exported from Django. The backend test
  `tests/test_app_api_schema_file.py` fails when `openapi.json` is out of date.
- `src/screens/` are the client screens, `src/screens/master/` the master's (calendar, appointment
  card, schedule, conflicts, staff booking, failed messages and card history in `Delivery.tsx`),
  `src/screens/salon/` the Salon tab; rules (what is free, what may be cancelled, moved, or offered on a
  card) come from the API, never from the frontend. Someone with both roles switches sides on the
  home screen (the switch in its header); `src/shared/navigation.tsx` picks the first side from the link (`a_…`/`book` for
  the client, `m_…`/`cal` for the master). The bot's buttons put that hint in `?start=`, a direct
  link in Telegram's `start_param`.
- Design (`MINI_APP_PLAN.md` > Design): `src/styles.css` maps Telegram's theme variables
  (`--tg-theme-*`) to the app's tokens (`--page`, `--surface`, `--ink`, `--quiet`, `--accent`,
  status tones), with Telegram's defaults as fallbacks; `<html data-scheme>` says light or
  dark. Screens are built from `src/components/ui.tsx` (Screen, Section and Row, Ticket, Badge,
  Count, Segmented, Notice, EmptyState, Loading, BottomBar) and `src/components/icons.tsx`, and
  use the tokens, never raw colors. The tab bar is `src/shared/TabBar.tsx`; a screen with steps
  takes Telegram's back button with `useBackStep`. A partner's own color (`/me`
  `accent_color`, `tint_background`) is laid over the theme by `src/shared/appearance.ts`, with
  the readability math in `src/shared/color.ts`.
- `src/i18n/<language>.json` hold the `uk`, `ru`, and `en` texts (a test checks that every key
  exists in all three). Django reads the same files to let partners override any text in admin
  (Bot > Mini App > Texts); `/me` returns those overrides and `translate` prefers them.

## Commands

```bash
npm ci                 # once
npm run dev            # http://127.0.0.1:5173/app/<bot id>/ ; /api goes to Django on :8000
npm run check          # TypeScript
npm test               # unit tests (Vitest)
npm run build          # production files in dist/
```

After an API change, refresh the schema and the types from the repository root:

```bash
DJANGO_SETTINGS_MODULE=core.settings.test python manage.py export_app_api_schema > frontend/openapi.json
cd frontend && npm run api:types
```

Production: the Caddy image builds this folder and serves it at `/app/`
(`infrastructure/caddy/Dockerfile`); partners switch the app on in admin (Bot > Mini App).

Telegram opens the app only over HTTPS. To try it in a plain browser during development, pass
initData signed for a test bot: `http://127.0.0.1:5173/app/<bot id>/?initData=<url-encoded>`
(accepted only by the dev server; see `apps/app_api/init_data.py` > `sign_init_data_for_tests`).
