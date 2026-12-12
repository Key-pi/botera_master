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
  сервисы; роль есть, только пока у пользователя есть доступ к партнёру —
  `user_can_access_partner`, проверка на каждом запросе, как в боте). Чужие объекты отдавать как 404, не 403.
- Мини-апп включается у партнёра отдельно для клиентов и для мастера (`bot.PartnerMiniAppSettings`,
  админка > Bot > Mini App). Выключенная роль получает `403 mini_app_disabled` прямо в
  `actors.client_profile` / `actors.master_user`; логин тогда не создаёт профиль клиента. Кнопки в
  боте — только через `apps/bot/mini_app.py` (`MINI_APP_URL` + переключатель + место показа);
  меню бота — `apps/bot/menus.py`.
- Тексты мини-аппа — `frontend/src/i18n/<язык>.json` (их же читает Django для правок партнёра).
  Новый ключ — во все три файла; `{плейсхолдеры}` партнёр может только убирать, не добавлять.
- Ошибки — `{code, message, fields}`; `code` стабильный, его переводит клиент. Новые коды
  записывать в `MINI_APP_PLAN.md` > Error codes.
- Новый эндпоинт: сервис или селектор уже есть (или сначала добавляется с тестом), тест на
  чужого партнёра и на чужую роль, колонка Mini App в Channel Parity.
- Эндпоинт, который создаёт запись или предложение, идёт через `idempotency.run_idempotent`
  (заголовок `Idempotency-Key`, ключи в Redis) и возвращает `Status(код, тело)`.
- Мастер: эндпоинты в `apps/app_api/master.py` и `master_schedule.py`, каждый сначала вызывает
  `master_actor` и передаёт этого `User` в сервисы. Что показать на карточке записи — только
  `appointment_actions`; ответ на предложение или запрос клиента и отзыв предложения сверяют id с
  живым предложением, долги добавляются только с `penalties_fingerprint` показанного списка;
  устаревшее — `409` (`proposal_outdated`, `request_outdated`, `debts_changed`), приложение
  перезагружает карточку. Не более `proposals.MAX_PROPOSED_TIMES` вариантов времени, как в боте.
- Расписание мастера принимает местную дату и `HH:MM` партнёра (как форма календаря админки) и
  работает с ресурсом `master.calendar_resource` (ресурс по умолчанию). Изменение или удаление
  окна, которое оставит подтверждённые записи вне рабочего времени, — `409 confirm_conflicts`, пока
  не придёт `confirm_conflicts` (список — `availability_window_change_conflicts`).
- Окна поиска дат — только `booking_horizon`, `client_reschedule_horizon`,
  `booking_month_window`; все даты и слоты сразу — `per_page=None` у селекторов `client_booking`.
- Схема OpenAPI для генерации клиента: `python manage.py export_app_api_schema`; результат
  лежит в `frontend/openapi.json`, типы — `frontend/src/api/schema.d.ts` (`npm run api:types`).
- Фронтенд: с Telegram говорит только `frontend/src/platform/`; правила (что свободно, что можно
  отменить или перенести) приходят из API, во фронтенде их не вычислять; тексты — во всех трёх
  языках `frontend/src/i18n/`; время показывать в часовом поясе партнёра из `/me`.
- Дизайн (`MINI_APP_PLAN.md` > Design): цвета только через переменные `styles.css` поверх темы
  Telegram, без своих hex в экранах и без веб-шрифтов; экраны собираются из
  `components/ui.tsx` (Screen, Section/Row, Ticket, Badge, Segmented, EmptyState, Loading,
  BottomBar) и `components/icons.tsx`. Шаги внутри одного экрана отдают кнопку «Назад»
  через `useBackStep`. Тексты, которые уходят в `platform.confirm`, держать короче 200 символов.
  Цвет партнёра (`/me` `accent_color`, `tint_background`) применяет только
  `shared/appearance.ts`; новый цветной элемент берёт `--accent`/`--accent-text`, а не свой цвет.
