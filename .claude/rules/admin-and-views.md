---
paths:
  - "apps/*/admin.py"
  - "apps/*/views.py"
  - "apps/*/forms.py"
  - "apps/*/urls.py"
  - "core/admin.py"
  - "templates/**"
  - "locale/**"
---

# Админка, веб-экраны партнёра, шаблоны

- Admin-классы с данными партнёра наследуют `core.admin.PartnerScopedAdminMixin`; внешние ключи
  на объекты партнёра фильтруются по `partner_ids_for_user`.
- `save_model` и admin actions пишут через сервисы-владельцы, а не через `obj.save()`.
- Права владельца партнёра — только allowlist в `apps/accounts/permissions.py`. Добавить туда
  право можно лишь для поверхности, которая уже ограничена tenant и пишет через сервисы. После
  изменения — `sync_partner_owner_access` (его вызывает `init`).
- Веб-экраны `/partner/...` (dashboard, setup, calendar, conflicts, finance, bot) выбирают
  партнёра из членства пользователя; суперпользователь — через `?partner=<uuid>`. Новый URL
  добавить в таблицу Partner Web Surfaces в `docs/spec/RUNBOOK_DRAFT.md`.
- Критичные настройки сохраняются с подтверждением (`data-confirm` в шаблоне), деньги в формах —
  в гривнах, в базе — в копейках.
- Строки интерфейса — через `gettext`/`{% translate %}`; переводы в `locale/uk` и `locale/ru`.
  Язык по умолчанию — украинский.
- Телефоны в списках маскируются, полный номер — только в карточке клиента своего партнёра.
