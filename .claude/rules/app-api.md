---
paths:
  - "apps/app_api/**"
  - "frontend/**"
---

# App API для мини-аппа

- План и решения — `docs/spec/MINI_APP_PLAN.md`; какой сервис вызывать — таблица Channel Parity в
  `docs/spec/ARCHITECTURE_DECISIONS.md`. API — тонкий адаптер, как бот и админка: никаких
  `save()`/`create()`/`update()`/`delete()` на бизнес-моделях, правила только из сервисов,
  селекторов и `appointment_actions`.
- Партнёр берётся только из сессии (бот, в котором открыт мини-апп), никогда из тела запроса или
  URL. Вход — `POST /api/app/v1/auth/telegram`: initData проверяется токеном бота партнёра
  (`apps/app_api/init_data.py`), сессия — подписанный токен на 12 часов
  (`apps/app_api/sessions.py`), каждый запрос заново проверяет партнёра, бот и его Telegram id.
- Роли: клиент — `actors.client_profile`, мастер — `actors.master_user` (его `user` передаётся в
  сервисы). Чужие объекты отдавать как 404, не 403.
- Ошибки — `{code, message, fields}`; `code` стабильный, его переводит клиент. Новые коды
  записывать в `MINI_APP_PLAN.md` > Error codes.
- Новый эндпоинт: сервис или селектор уже есть (или сначала добавляется с тестом), тест на
  чужого партнёра и на чужую роль, колонка Mini App в Channel Parity.
- Схема OpenAPI для генерации клиента: `python manage.py export_app_api_schema`.
