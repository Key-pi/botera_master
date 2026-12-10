---
paths:
  - "apps/*/services.py"
  - "apps/*/selectors.py"
  - "apps/*/tasks.py"
  - "apps/*/client_booking.py"
  - "apps/*/proposals.py"
  - "apps/*/setup.py"
  - "core/**/*.py"
---

# Сервисы, селекторы и фоновые задачи

## Утверждённые правила

Раздел «Background jobs and delivery rules» из `AGENTS.md` (`PROJECT_RULES_APPROVED`), перенесён
сюда 2026-11-14 с одобрения пользователя. Сила правил прежняя.

- Направление MVP — Celery + Redis + планировщик/beat.
- Итоги бизнес-доставки хранятся в записях PostgreSQL.
- Очереди: `notifications`, `broadcasts`, `default` и `maintenance`.
- Рассылки не должны задерживать срочные напоминания.
- Доставка напоминаний, уведомлений, рассылок и интеграционных событий идемпотентна.
- Бизнес-сервисы ставят задачи в очередь только после коммита.
- Неудачная отправка в Telegram обновляет записи доставки или диагностики и, где это полезно,
  состояние, видимое партнёру.
- Очистка по retention касается только шумных записей из allowlist и никогда не удаляет
  бизнес-историю.

## Практика в коде

- Каналов три: бот, админка с веб-экранами партнёра и будущий мини-апп (для мастера и для
  клиента). Канал — тонкий адаптер: определяет tenant и актора, вызывает сервис или селектор,
  показывает результат. Своих записей в базу и своих бизнес-правил у канала нет. Какой сервис
  за какую операцию отвечает — таблица `ARCHITECTURE_DECISIONS.md` > Channel Parity; новое
  правило сначала в сервис (с тестом), потом в таблицу, потом в каналы.

- Порядок блокировок в финансах: сначала записи (по id), потом штраф. Применение и оплата через
  запись так и делают; изменения самого штрафа сначала вызывают
  `_lock_appointments_before_penalty`. Иначе два параллельных действия на PostgreSQL ловят
  deadlock.

- Перед мутацией сервис-владелец проверяет tenant: `apps.accounts.services.ensure_partner_access`
  для актора и проверку, что цель и связанные объекты принадлежат тому же партнёру.
- Записи, которые нельзя гонять параллельно, идут через `transaction.atomic()` и
  `select_for_update()`. Внутри транзакции нет Telegram, HTTP, `sleep` и циклов повторов;
  доставка ставится через `transaction.on_commit`.
- Идемпотентность в коде: у `ScheduledNotification` уникальный `idempotency_key`, у рассылки —
  уникальная пара `campaign + client_profile`, у интеграций — уникальный `event_id`.
- Бизнес-событие для партнёра пишется через `apps.audit.services.record_audit_event`. Техническая
  ошибка — через `record_platform_diagnostic`: он сам маскирует текст и метаданные. Сырые токены,
  телефоны, тексты сообщений и приватные заметки не попадают в audit payload, диагностику и логи;
  общие маскирующие функции лежат в `core/security/masking.py`.
- Новая задача Celery: явное `name=`, маршрут в `CELERY_TASK_ROUTES`, при необходимости запись в
  `CELERY_BEAT_SCHEDULE` (`core/settings/base.py`) и строка в таблице Scheduled Jobs в
  `docs/spec/RUNBOOK_DRAFT.md`.
- Allowlist очистки — `_cleanup_eligible_models()` в `apps/audit/services.py`; незавершённая
  работа (например, `ScheduledNotification` в `queued`/`sending`) исключается через
  `_unfinished_work_filter()`.
