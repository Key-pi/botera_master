---
paths:
  - "apps/integrations/**"
---

# Интеграции с другими продуктами Botera

## Утверждённые правила

Детали раздела «Integrations and ecosystem rules» из `AGENTS.md` (`PROJECT_RULES_APPROVED`),
перенесены сюда 2026-11-14 с одобрения пользователя. Главные границы между продуктами остались в
`AGENTS.md`.

- В BoteraMaster с самого начала есть небольшое приложение `integrations`.
- `integrations` публикует факты через минимальный локальный outbox `IntegrationEvent`. Оно не
  проверяет условия Partnership, не выдаёт награды и не владеет состоянием партнёрских программ.
- Доменный сервис может создать интеграционное событие в той же локальной транзакции, что и
  бизнес-изменение. Доставка в Partnership идёт позже, через фоновых воркеров.
- Будущие панели партнёрских программ внутри BoteraMaster и BoteraMarket — клиенты отдельного
  проекта Partnership.

## Текущее состояние

- Доменные сервисы пишут факты через `record_integration_fact` (идемпотентно по факту):
  жизненный цикл записи (`apps/appointments/integration_events.py`, включая
  `appointment.services_changed`), `client.created` и `client.merged` (`apps/clients/services.py`). Доставка выключена (`INTEGRATION_EVENT_DELIVERY_ENABLED=false`),
  адаптера нет; если её включить, события завершаются с ошибкой
  `integration_target_not_configured` (fail closed).
- Payload события — только безопасные для интеграции данные, без сырых чувствительных значений.
