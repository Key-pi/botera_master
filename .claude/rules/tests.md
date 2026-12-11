---
paths:
  - "tests/**"
---

# Тесты

- По умолчанию `core.settings.test` (SQLite в памяти, eager Celery, язык `en`). На SQLite
  advisory lock — пустая операция (`acquire_booking_resource_advisory_lock_if_supported`), а
  `select_for_update` не блокирует. Поэтому всё, что касается конкурентности, подтверждается
  только полным прогоном на PostgreSQL (`core.settings.postgres_test`). Отдельной пометки для
  таких тестов нет. Три теста пропускаются, только если `docker` нет в PATH
  (`skipif shutil.which("docker") is None`; они вызывают `scripts/compose.sh … config`).
- В контейнере модуль настроек передаётся явно (`env DJANGO_SETTINGS_MODULE=...`), иначе
  подхватится `core.settings.local`.
- Приоритет покрытия — из `AGENTS.md` > Tests and definition of done: изоляция партнёров, токены,
  пересечения подтверждённых записей, переходы статусов и снимки, идемпотентность доставки,
  маскирование, пагинация бота.
- Токены в тестах — только фейковые, с хвостом `ABCDEFGHIJKLMNOPQRSTUVWXYZ...` (как `VALID_TOKEN`).
  Хук блокирует всё, что похоже на настоящий токен.
- Сетевых вызовов в тестах нет: Telegram подменяется адаптерами доставки (`deliver=...`).
- Количество тестов в `docs/spec/PILOT_ACCEPTANCE.md` — историческая запись от 2026-11-11, её не
  обновлять.
