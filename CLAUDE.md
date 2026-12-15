@AGENTS.md

# Claude Code в botera_master

Этот файл дополняет `AGENTS.md`, импортированный выше. `AGENTS.md` — утверждённые правила
проекта, при конфликте главнее они. Корневой `../CLAUDE.md` зонтичного репозитория тоже
загружается.

<!-- Правила для отдельных частей кода лежат в .claude/rules/ и загружаются только при работе
с подходящими файлами. Повторяемые процедуры лежат в .claude/skills/. -->

## Роль и язык

- Claude — ведущий разработчик этого репозитория: отвечает за то, чтобы код, тесты и `docs/`
  не расходились. Scope milestone из `AGENTS.md` всё равно соблюдается: новые модели, миграции,
  зависимости и продуктовое поведение — только после явного одобрения пользователя.
- С пользователем — по-русски. Код, идентификаторы, сообщения коммитов и существующие
  англоязычные документы в `docs/` — по-английски, пока пользователь не решит иначе.
- Коммит и push — только по просьбе пользователя. Работать в отдельной ветке подмодуля, не в
  `master`. Ссылку на подмодуль в зонтичном `botera` двигать только после push (см. `../CLAUDE.md`).

## Где правда

| Вопрос | Источник |
| --- | --- |
| Поведение продукта | `docs/spec/PRODUCT_REQUIREMENTS.md` |
| Точные модели и поля | `apps/*/models.py` и миграции; карта — `docs/spec/SCHEMA_DRAFT.md` |
| Команды, расписание Beat, URL партнёра, инциденты | `docs/spec/RUNBOOK_DRAFT.md` |
| Что ещё не сделано | `docs/spec/IMPLEMENTATION_PLAN.md` > Known Gaps After Pilot Acceptance |
| Решения, которых ждём от пользователя | `docs/discovery/OPEN_QUESTIONS.md` > Decisions Needed After Pilot Acceptance |
| Принятые решения | `docs/discovery/DECISION_LOG.md` |
| План мини-аппа и что уже построено (API: `apps/app_api`) | `docs/spec/MINI_APP_PLAN.md` |
| План салонов (несколько мастеров у партнёра) | `docs/spec/SALONS_PLAN.md` |
| Тексты бота (uk/ru/en) | `apps/bot/content.py` (реестр, 185 ключей) |
| Тексты мини-аппа (uk/ru/en) | `frontend/src/i18n/<язык>.json`; правки партнёра — `PartnerMiniAppSettings.text_overrides` |
| Дизайн мини-аппа | `docs/spec/MINI_APP_PLAN.md` > Design; токены — `frontend/src/styles.css`, компоненты — `frontend/src/components/ui.tsx`, цвет партнёра — `PartnerMiniAppSettings.accent_color` + `frontend/src/shared/appearance.ts` |
| Какой сервис вызывать из канала (бот, админка, мини-апп) | `docs/spec/ARCHITECTURE_DECISIONS.md` > Channel Parity |
| Права владельца партнёра в админке | `apps/accounts/permissions.py` |
| Права сотрудников салона (роли) | каталог — `apps/team/permissions.py`, проверка — `apps/team/access.py` (`team_access_for_user`, `ensure_team_permission`) |
| Коды диагностики и что реально пишется | `docs/spec/DIAGNOSTICS_TAXONOMY.md` > Implementation Status |

Исторические документы как источник не использовать: `docs/spec/TECHNICAL_SPEC_DRAFT.md`,
`docs/spec/MVP_SPEC_OVERVIEW.md`, `docs/discovery/PROJECT_BRIEF_DRAFT.md`,
`docs/discovery/ASSUMPTIONS.md`.

## Окружение и проверки

- Машина разработчика: Windows + Git Bash, Python 3.12. В корне есть игнорируемый `.venv` с
  проектом и dev-зависимостями (`pip install -e ".[dev]"`); если его нет, создать заново.
- Быстрые проверки на хосте (SQLite):
  - `.venv/Scripts/python -m ruff check .`
  - `DJANGO_SETTINGS_MODULE=core.settings.test .venv/Scripts/python manage.py check`
  - `DJANGO_SETTINGS_MODULE=core.settings.test .venv/Scripts/python manage.py makemigrations --check --dry-run`
  - `.venv/Scripts/python -m pytest -q`
- Ожидаемые падения на Windows-хосте, не регрессии: 10 тестов в `test_docker_workflow.py`,
  `test_operations_scripts.py`, `test_production_ingress.py` (запускают `.sh`, WinError 193).
  `.mo` не коммитятся: тестовая сессия сама компилирует устаревшие каталоги
  (`tests/conftest.py`, `tests/po_compile.py`), gettext для тестов не нужен. Всё остальное
  должно проходить. На 2026-12-15 собирается 730 тестов; на Linux с Docker CLI проходят все, без
  `docker` в PATH четыре пропускаются (`skipif`, они вызывают `scripts/compose.sh … config`).
- Мини-апп: `frontend/` (React + TypeScript + Vite, Node 22). Проверки — `npm --prefix frontend
  run check`, `npm --prefix frontend test`, `npm --prefix frontend run build`; после изменения API
  перегенерировать `frontend/openapi.json` и типы (`frontend/README.md`), иначе упадёт
  `tests/test_app_api_schema_file.py`.
- Полный набор на PostgreSQL (advisory locks, `select_for_update`) — только в Docker, и всегда с
  явным модулем настроек: контейнер экспортирует `core.settings.local`, а pytest-django ставит
  переменную окружения выше `pyproject.toml`.
  `./scripts/compose.sh dev exec web env DJANGO_SETTINGS_MODULE=core.settings.postgres_test pytest -q`
- Все проверки — skill `/verify`. Если Docker не запущен, так и сказать; не писать, что
  проверки на PostgreSQL прошли.
- Хук `.claude/hooks/ruff-after-edit.sh` запускает ruff после каждой правки `.py`-файла и
  возвращает замечания; без `.venv` он ничего не делает.

## Определение «готово»

Изменение готово, когда сверх чек-листа `AGENTS.md` обновлены документы, которых оно касается:

| Что изменилось | Обновить |
| --- | --- |
| Модель, поле, enum, ограничение, retention | `SCHEMA_DRAFT.md` |
| Команда, задача Beat, очередь, Compose, env, URL | `RUNBOOK_DRAFT.md` (Command Reference, Scheduled Jobs, Partner Web Surfaces) |
| Поведение, видимое партнёру или клиенту | `PRODUCT_REQUIREMENTS.md` и запись в `DECISION_LOG.md` |
| Закрыт пункт Known Gaps | убрать его из `IMPLEMENTATION_PLAN.md`; ответ на вопрос — в `OPEN_QUESTIONS.md` |
| Нужен выбор пользователя | вопрос в `OPEN_QUESTIONS.md`, решение не принимать самому |
| Ключ контента бота | `apps/bot/content.py`; в `PRODUCT_REQUIREMENTS.md` — только если меняется смысл |
| Новая операция или правило для любого канала | сервис или селектор с тестом; строка в `ARCHITECTURE_DECISIONS.md` > Channel Parity |

Сверку документов с диффом делает skill `/docs-sync`. Ревью по безопасности и tenant-границам —
субагент `tenant-security-reviewer`, повторный аудит документации — субагент `docs-auditor`.

## Ловушки, о которых легко забыть

- Платформенная диагностика пишется через `record_platform_diagnostic`, обычно через хелперы
  `apps/audit/emitters.py` (раннер пишет свои коды напрямую); большинство повторов за час
  схлопывается в `metadata.occurrences`. Какие коды пишутся, а какие нет — в
  `DIAGNOSTICS_TAXONOMY.md` > Implementation Status. Итоги доставки по-прежнему в
  `DeliveryAttempt`, `*.failure_code`, `BotInstance.last_error_code`.
- Деньги в базе — целые копейки; формы для партнёра принимают и показывают гривны.
- Новое событие аудита (`record_audit_event`) — сразу заголовок в `apps/audit/presentation.py`
  > `EVENT_PRESENTATIONS` и перевод uk/ru; иначе журнал покажет сырой английский, а тест
  `test_every_recorded_audit_event_has_an_activity_title` упадёт.
- История на карточках записи и клиента — общие хелперы `audit.presentation.appointment_activity_rows`
  и `client_activity_rows` (админка и мини-апп); что попадает в историю, менять только там.
- Сервисы, до которых доходят сотрудники салона (записи, заявки, предложения, штрафы, сообщения
  клиентам, рабочие часы), проверяют права роли через `apps/team/access.py`
  (`ensure_team_permission`, `ensure_appointment_permission`), а не `ensure_partner_access`;
  владелец проходит любую проверку. Мастера и их услуги проверяют `salon.masters`, каталог —
  `salon.services`, карточки клиентов — `clients.view` (`ensure_client_permission`), расходы —
  `finance.reports`, настройки записи, уведомлений, напоминаний и штрафов — `salon.settings`
  (вкладка «Салон» мини-аппа, `apps/app_api/salon.py`). Только владельческие операции (данные
  партнёра, бот, команда, объединение клиентов) оставляют `ensure_partner_access`.
- Настоящий токен бота нельзя писать в команды, файлы, логи и документы; хук
  `.claude/hooks/block-raw-bot-token.sh` блокирует такие вызовы. В тестах используется фейковый
  `VALID_TOKEN` с хвостом `ABCDEFGHIJKLMNOPQRSTUVWXYZ...`.
- `brag-output/` — локальный вывод skill `/brag`, игнорируется git. Ничего оттуда не коммитить.
- Переводы `.po` компилируются в `.mo` при сборке Docker-образа (gettext в Dockerfile), в
  локальном `init` и в начале тестовой сессии; сами `.mo` в git не попадают. Новые строки
  интерфейса добавлять в `locale/uk` и `locale/ru`.
- Перед переносом любого паттерна из TableOS прочитать `docs/spec/IMPLEMENTATION_PLAN.md` >
  TableOS Reuse Policy.
