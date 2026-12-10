---
name: docs-sync
description: Compare the current BoteraMaster diff with the docs and update every document the change affects (SCHEMA_DRAFT, RUNBOOK_DRAFT, PRODUCT_REQUIREMENTS, DECISION_LOG, Known Gaps, OPEN_QUESTIONS, README). Use after changing models, enums, management commands, Celery tasks or Beat schedule, settings, Compose, partner URLs, bot content, or user-visible behavior, and before reporting a change as done.
---

# Синхронизация документации с изменением

## Текущие изменения

!`git status --short || true`

!`git diff --stat HEAD || true`

## Шаги

1. Посмотреть полный дифф (`git diff HEAD`, плюс новые файлы из `git status`).
2. Для каждой изменённой области найти документ по таблице «Определение готово» в `CLAUDE.md`.
   Дополнительно:
   - новый или изменённый `TextChoices` — `SCHEMA_DRAFT.md`; если значение видит пользователь —
     ещё `DOMAIN_MODEL.md`;
   - новый код платформенной диагностики — раздел Implementation Status в
     `DIAGNOSTICS_TAXONOMY.md`;
   - новое право владельца в `apps/accounts/permissions.py` — описание поверхности в
     `RUNBOOK_DRAFT.md`;
   - закрыт пункт Known Gaps — удалить его из `IMPLEMENTATION_PLAN.md`, а связанный вопрос в
     `OPEN_QUESTIONS.md` перенести в решённые.
3. Каждое утверждение, которое пишешь в документ, проверить по коду (Read или Grep), а не по
   памяти или старому тексту документа.
4. Править по правилам `.claude/rules/docs.md`: по-английски, обновить `Last updated:`,
   `DECISION_LOG.md` только дополнять.
5. Если изменение расходится с требованием в `PRODUCT_REQUIREMENTS.md`, требование не
   переписывать: записать расхождение в Known Gaps и спросить пользователя.

## Отчёт

Коротко по-русски: какие документы и разделы обновлены, что осталось на решение пользователя.
Если документы обновлять не нужно, сказать это одной строкой и объяснить почему.
