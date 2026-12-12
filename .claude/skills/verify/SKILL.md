---
name: verify
description: Run the BoteraMaster check suite (ruff, Django system check, migration drift, fast SQLite tests in the local .venv, optional PostgreSQL tests in Docker) and report every result honestly. Use before saying a code change is done, before a commit, or when the user asks to run tests or checks.
argument-hint: "[fast|full] [extra pytest args]"
allowed-tools: Bash(.venv/Scripts/python -m ruff check *) Bash(.venv/Scripts/python -m pytest *) Bash(DJANGO_SETTINGS_MODULE=core.settings.test .venv/Scripts/python manage.py check *) Bash(DJANGO_SETTINGS_MODULE=core.settings.test .venv/Scripts/python manage.py makemigrations --check --dry-run *) Bash(.venv/bin/python -m ruff check *) Bash(.venv/bin/python -m pytest *) Bash(DJANGO_SETTINGS_MODULE=core.settings.test .venv/bin/python manage.py check *) Bash(DJANGO_SETTINGS_MODULE=core.settings.test .venv/bin/python manage.py makemigrations --check --dry-run *) Bash(docker info *) Bash(./scripts/compose.sh dev ps *) Bash(./scripts/compose.sh dev exec web env DJANGO_SETTINGS_MODULE=core.settings.postgres_test pytest *) Bash(npm --prefix frontend run check) Bash(npm --prefix frontend test) Bash(npm --prefix frontend run build)
---

# Прогон проверок BoteraMaster

Режим: `$ARGUMENTS`. Пусто или `fast` — только локальные проверки; `full` — ещё и набор на
PostgreSQL в Docker. Остальные аргументы передать в pytest (путь к тесту или `-k name`).

Набор на PostgreSQL запускать и в режиме `fast`, если дифф трогает блокировки, переходы статусов
записей, `select_for_update`, advisory lock или доставку уведомлений: на SQLite это не
проверяется.

## Локальные проверки (`.venv`)

Интерпретатор: `.venv/Scripts/python` на Windows, `.venv/bin/python` в остальных системах. Если
`.venv` нет, предложить `python -m venv .venv` и `.venv/Scripts/python -m pip install -e ".[dev]"`.
Без согласия пользователя не ставить.

Запустить по порядку, не останавливаясь на первой ошибке:

1. `.venv/Scripts/python -m ruff check .`
2. `DJANGO_SETTINGS_MODULE=core.settings.test .venv/Scripts/python manage.py check`
3. `DJANGO_SETTINGS_MODULE=core.settings.test .venv/Scripts/python manage.py makemigrations --check --dry-run`
4. `.venv/Scripts/python -m pytest -q -p no:cacheprovider <args>`

На Windows-хосте ожидаемы падения из `CLAUDE.md` > Окружение и проверки: тесты скриптов
(WinError 193). Каталоги `.mo` тестовая сессия компилирует сама, поэтому падений i18n быть не
должно. В отчёте отделить их от новых
падений и не выдавать известные падения за регрессию, а новые — за известные.

## Мини-апп (`frontend/`)

Если дифф трогает `frontend/` или `apps/app_api/`, и в `frontend/` есть `node_modules` (иначе
предложить `npm --prefix frontend ci`, без согласия не ставить):

1. `npm --prefix frontend run check` (TypeScript)
2. `npm --prefix frontend test` (Vitest)
3. `npm --prefix frontend run build`

Схему API для клиента проверяет pytest (`tests/test_app_api_schema_file.py`); если он упал,
схему и типы перегенерировать по `frontend/README.md`.

## PostgreSQL (Docker)

1. `docker info --format '{{.ServerVersion}}'`. Если команда упала, сообщить, что Docker не
   запущен, и отметить набор как «не запускался».
2. `./scripts/compose.sh dev ps`. Если `web` не `healthy`, предложить
   `./scripts/compose.sh dev up --build -d`; без согласия не поднимать. Если нет `.env`, попросить
   создать его из `.env.example`: читать и писать `.env` Claude не может.
3. `./scripts/compose.sh dev exec web env DJANGO_SETTINGS_MODULE=core.settings.postgres_test pytest -q <args>`.
   Без явного `DJANGO_SETTINGS_MODULE` не запускать: подхватится `core.settings.local`.

## Отчёт

Таблица: проверка, итог (прошло, упало или не запускалось), счётчики pytest (`N passed, M failed,
K skipped`). Для новых падений — имена тестов и первые строки ошибки. Что не запускалось, так и
назвать. Код не чинить, если пользователь об этом не просил: предложить исправление.
