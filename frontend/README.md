# BoteraMaster Mini App

The Telegram Mini App for clients (masters follow in phase 4). React + TypeScript + Vite; the
same build will ship to the App Store and Google Play through Capacitor. Plan, decisions, API
endpoints, and error codes: `../docs/spec/MINI_APP_PLAN.md`.

## Layout

- `src/platform/` is the only code that talks to Telegram (`initData`, back button, haptics,
  dialogs). A native implementation replaces it in the store apps; screens never touch
  `window.Telegram`.
- `src/api/client.ts` is the typed API client; `src/api/schema.d.ts` is generated from
  `openapi.json`, which is exported from Django. The backend test
  `tests/test_app_api_schema_file.py` fails when `openapi.json` is out of date.
- `src/screens/` are the screens; rules (what is free, what may be cancelled or moved) come from
  the API, never from the frontend.
- `src/i18n/` holds the `uk`, `ru`, and `en` texts; a test checks that every key exists in all
  three.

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

Telegram opens the app only over HTTPS. To try it in a plain browser during development, pass
initData signed for a test bot: `http://127.0.0.1:5173/app/<bot id>/?initData=<url-encoded>`
(accepted only by the dev server; see `apps/app_api/init_data.py` > `sign_init_data_for_tests`).
