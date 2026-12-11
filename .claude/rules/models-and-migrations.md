---
paths:
  - "apps/*/models.py"
  - "apps/*/migrations/**"
  - "core/database/**"
---

# Модели и миграции

- Новые модели и миграции — только в рамках одобренного milestone (`AGENTS.md`). Если задача
  этого требует, сначала спросить пользователя.
- Существующие миграции не редактировать: изменение схемы — только новой миграцией. Правки в
  `apps/*/migrations/**` спрашивают подтверждение (`.claude/settings.json`).
- Данные партнёра наследуются от `core.database.models.PartnerBoundModel`, где `partner`
  обязателен. Платформенные записи без партнёра — только для явно платформенных сущностей
  (`PlatformDiagnostic` с необязательным `partner`, `WorkerHeartbeat`, `IntegrationEvent`,
  `TelegramIdentity`, `SystemTemplate`). Настройки и бот один-к-одному (`BotInstance`,
  `Partner*Settings`) и `PartnerMembership` ссылаются на `Partner` напрямую; дочерние строки
  (позиции услуг, варианты предложений, окна шаблонов) берут партнёра у родителя.
- Деньги: `PositiveIntegerField` в копейках плюс поле `currency`. Время хранится aware UTC;
  локальное время партнёра — только для отображения и правил расписания.
- Enum — `TextChoices` внутри модели. Новое значение статуса обновляет `SCHEMA_DRAFT.md`, а если
  его видит партнёр или клиент — ещё и `DOMAIN_MODEL.md`.
- `retain_until` сам ничего не удаляет. Удаление идёт только по allowlist
  `_cleanup_eligible_models()` в `apps/audit/services.py`; бизнес-историю туда не добавлять.
- `BookingResource.advisory_lock_key` неизменяем и нигде не показывается.
- После изменения модели: `makemigrations --check --dry-run` в контейнере и обновление
  `docs/spec/SCHEMA_DRAFT.md` (поля, enum, ограничения, retention).
