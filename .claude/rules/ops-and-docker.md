---
paths:
  - "docker-compose*.yml"
  - "infrastructure/**"
  - "scripts/**"
  - "core/settings/**"
  - ".env.example"
  - ".env.production.example"
  - ".dockerignore"
  - "pyproject.toml"
---

# Docker, настройки, эксплуатационные скрипты

## Утверждённые правила

Раздел «Docker workflow rules» из `AGENTS.md` (`PROJECT_RULES_APPROVED`), перенесён сюда
2026-11-14 с одобрения пользователя. Сила правил прежняя.

- `docker-compose.yml` — полный локальный пилотный рантайм: PostgreSQL, Redis, одноразовый `init`,
  web, bot runner, beat и изолированные Celery-воркеры.
- Долгоживущие сервисы приложения стартуют только после того, как `init` успешно проверил
  настройки безопасности и применил миграции.
- PostgreSQL и Redis по умолчанию внутренние; порты на хосте — только через явный
  loopback-оверрайд для разработки (`infrastructure/docker/compose.ports.yml`).
- Локальное демо создаётся идемпотентно и никогда не сохраняет сырой токен Telegram.
- Публичный продакшен использует `docker-compose.production.yml`, отдельный игнорируемый
  `.env.production`, код из собранного образа, непривилегированного пользователя приложения и
  Caddy как единственный публичный вход.
- Точки входа — `scripts/compose.sh dev ...` и `scripts/compose.sh prod ...`. Разработка и
  продакшен выбирают явные настройки, env-файлы и имена Compose-проектов.

## Практика

- `prod` трогает продакшен: перед такими командами спросить пользователя.
- `init` выполняет: проверки, миграции, `sync_system_templates`, `sync_partner_owner_access`,
  вне продакшена — `compilemessages` (без остановки при ошибке) и демо-данные.
- Образ ставит `gettext` и компилирует `locale/*.po` при сборке; `.mo` не коммитятся.
- Секреты не попадают в репозиторий, примеры, логи и аргументы команд. Новая переменная
  окружения — в `.env.example` и/или `.env.production.example` с комментарием.
- Зависимости и версии в `pyproject.toml` не менять без явного одобрения (`AGENTS.md`).
- Восстановление из бэкапа — только во временную базу `botera_master_restore_check`
  (`scripts/rehearse_postgres_restore.sh`), никогда не в рабочую.
- Изменение сервисов, команд, задач Beat или переменных окружения обновляет
  `docs/spec/RUNBOOK_DRAFT.md` и, если затронут быстрый старт, `README.md`.
