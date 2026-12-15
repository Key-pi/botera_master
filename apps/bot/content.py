from __future__ import annotations

# ruff: noqa: E501
from dataclasses import dataclass

from apps.bot.models import BotTemplateContentType


@dataclass(frozen=True, slots=True)
class TemplateDefinition:
    """Code-owned default for one multilingual bot content key."""

    key: str
    content_type: str
    editable: bool
    placeholders: tuple[str, ...]
    translations: dict[str, str]
    sample_context: dict[str, str]
    is_required: bool = True


def _sample(placeholders: tuple[str, ...]) -> dict[str, str]:
    return {placeholder: f"<{placeholder}>" for placeholder in placeholders}


def _definition(
    key: str,
    *,
    uk: str,
    ru: str,
    en: str,
    placeholders: tuple[str, ...] = (),
    content_type: str = BotTemplateContentType.MESSAGE,
    editable: bool = True,
) -> TemplateDefinition:
    return TemplateDefinition(
        key=key,
        content_type=content_type,
        editable=editable,
        placeholders=placeholders,
        translations={"uk": uk, "ru": ru, "en": en},
        sample_context=_sample(placeholders),
    )


SYSTEM_TEMPLATE_DEFINITIONS: tuple[TemplateDefinition, ...] = (
    _definition(
        "start.welcome",
        uk="Вітаємо у боті {partner_name}.",
        ru="Добро пожаловать в бот {partner_name}.",
        en="Welcome to {partner_name}.",
        placeholders=("partner_name",),
    ),
    _definition(
        "start.choose_language",
        uk="Оберіть мову.",
        ru="Выберите язык.",
        en="Choose a language.",
    ),
    _definition(
        "start.profile_incomplete",
        uk="Потрібно заповнити: {missing_fields}.",
        ru="Нужно заполнить: {missing_fields}.",
        en="Please fill in: {missing_fields}.",
        placeholders=("missing_fields",),
    ),
    _definition(
        "error.invalid_action",
        uk="Дія недоступна або застаріла. Відкрийте розділ ще раз.",
        ru="Действие недоступно или устарело. Откройте раздел ещё раз.",
        en="This action is unavailable or expired. Open the section again.",
        editable=False,
    ),
    _definition(
        "error.generic",
        uk="Щось пішло не так. Спробуйте ще раз трохи пізніше.",
        ru="Что-то пошло не так. Попробуйте ещё раз чуть позже.",
        en="Something went wrong. Please try again a little later.",
        editable=False,
    ),
    _definition(
        "error.slot_taken",
        uk="Цей час вже зайнятий. Оберіть інший.",
        ru="Это время уже занято. Выберите другое.",
        en="This time is already taken. Please choose another.",
        editable=False,
    ),
    _definition(
        "error.no_slots",
        uk="На цю дату немає доступного часу. Оберіть іншу дату.",
        ru="На эту дату нет доступного времени. Выберите другую дату.",
        en="No times are available for this date. Choose another date.",
        editable=False,
    ),
    _definition(
        "common.back",
        uk="Назад",
        ru="Назад",
        en="Back",
        content_type=BotTemplateContentType.BUTTON,
        editable=False,
    ),
    _definition(
        "common.previous",
        uk="<",
        ru="<",
        en="<",
        content_type=BotTemplateContentType.BUTTON,
        editable=False,
    ),
    _definition(
        "common.next",
        uk=">",
        ru=">",
        en=">",
        content_type=BotTemplateContentType.BUTTON,
        editable=False,
    ),
    _definition(
        "common.cancel",
        uk="Скасувати",
        ru="Отменить",
        en="Cancel",
        content_type=BotTemplateContentType.BUTTON,
        editable=False,
    ),
    _definition(
        "common.confirm",
        uk="Підтвердити",
        ru="Подтвердить",
        en="Confirm",
        content_type=BotTemplateContentType.BUTTON,
        editable=False,
    ),
    _definition(
        "common.done",
        uk="Готово",
        ru="Готово",
        en="Done",
        content_type=BotTemplateContentType.BUTTON,
        editable=False,
    ),
    _definition(
        "common.clear",
        uk="Очистити вибір",
        ru="Очистить выбор",
        en="Clear selection",
        content_type=BotTemplateContentType.BUTTON,
        editable=False,
    ),
    _definition(
        "common.book",
        uk="Записатися",
        ru="Записаться",
        en="Book",
        content_type=BotTemplateContentType.BUTTON,
        editable=False,
    ),
    _definition(
        "common.my_appointments",
        uk="Мої записи",
        ru="Мои записи",
        en="My bookings",
        content_type=BotTemplateContentType.BUTTON,
        editable=False,
    ),
    _definition(
        "common.contact_master",
        uk="Написати майстру",
        ru="Написать мастеру",
        en="Message master",
        content_type=BotTemplateContentType.BUTTON,
        editable=False,
    ),
    _definition(
        "team.joined",
        uk="Вітаємо в команді {partner_name}! Ваша роль: {role_name}.",
        ru="Добро пожаловать в команду {partner_name}! Ваша роль: {role_name}.",
        en="Welcome to the {partner_name} team! Your role: {role_name}.",
        placeholders=("partner_name", "role_name"),
        editable=False,
    ),
    _definition(
        "team.invite_invalid",
        uk="Це запрошення недійсне або застаріло. Попросіть власника надіслати нове посилання.",
        ru="Это приглашение недействительно или устарело. Попросите владельца прислать новую ссылку.",
        en="This invitation is invalid or has expired. Ask the owner for a new link.",
        editable=False,
    ),
    _definition(
        "admin.master_contact_linked",
        uk="Telegram майстра підключено. Сюди надходитимуть робочі сповіщення.",
        ru="Telegram мастера подключен. Сюда будут приходить рабочие уведомления.",
        en="Master Telegram is connected. Work notifications will arrive here.",
        editable=False,
    ),
    _definition(
        "admin.master_contact_link_invalid",
        uk="Посилання для підключення недійсне або прострочене. Створіть нове в адмінці.",
        ru="Ссылка для подключения недействительна или устарела. Создайте новую в админке.",
        en="This connection link is invalid or expired. Create a new one in admin.",
        editable=False,
    ),
    _definition(
        "booking.category_select",
        uk="Оберіть категорію послуг.",
        ru="Выберите категорию услуг.",
        en="Choose a service category.",
    ),
    _definition(
        "booking.service_select",
        uk="Оберіть послуги в категорії {category_name}.",
        ru="Выберите услуги в категории {category_name}.",
        en="Choose services in {category_name}.",
        placeholders=("category_name",),
    ),
    _definition(
        "booking.summary",
        uk="Ваш вибір:\n{services}\nТривалість: {duration}\nСума: {service_total} {currency}",
        ru="Ваш выбор:\n{services}\nДлительность: {duration}\nСумма: {service_total} {currency}",
        en="Your selection:\n{services}\nDuration: {duration}\nTotal: {service_total} {currency}",
        placeholders=("services", "duration", "service_total", "currency"),
    ),
    _definition(
        "booking.selection_changed",
        uk="Набір або параметри послуг змінилися. Перевірте вибір ще раз.",
        ru="Набор или параметры услуг изменились. Проверьте выбор ещё раз.",
        en="The selected services or their details changed. Review your selection again.",
        editable=False,
    ),
    _definition(
        "booking.date_select",
        uk="Оберіть дату. Доступний запис на {booking_horizon_days} днів вперед.",
        ru="Выберите дату. Запись доступна на {booking_horizon_days} дней вперед.",
        en="Choose a date. Booking is available {booking_horizon_days} days ahead.",
        placeholders=("booking_horizon_days",),
    ),
    _definition(
        "booking.month_select",
        uk="Оберіть місяць, у якому є доступні дати.",
        ru="Выберите месяц, в котором есть доступные даты.",
        en="Choose a month that has available dates.",
        editable=False,
    ),
    _definition(
        "booking.no_categories",
        uk="Наразі немає доступних категорій послуг.",
        ru="Сейчас нет доступных категорий услуг.",
        en="No service categories are available right now.",
        editable=False,
    ),
    _definition(
        "booking.no_services",
        uk="У цій категорії немає доступних послуг.",
        ru="В этой категории нет доступных услуг.",
        en="No services are available in this category.",
        editable=False,
    ),
    _definition(
        "booking.no_dates",
        uk="Немає доступних дат для обраних послуг. Спробуйте пізніше або напишіть майстру.",
        ru="Нет доступных дат для выбранных услуг. Попробуйте позже или напишите мастеру.",
        en="No dates are available for the selected services. Try later or message the master.",
        editable=False,
    ),
    _definition(
        "booking.time_select",
        uk="Оберіть час на {date} для {services}. Тривалість: {duration}.",
        ru="Выберите время на {date} для {services}. Длительность: {duration}.",
        en="Choose a time on {date} for {services}. Duration: {duration}.",
        placeholders=("date", "services", "duration"),
    ),
    _definition(
        "booking.near_fit_notice",
        uk="Цей час трохи виходить за доступне вікно до {tolerance_minutes} хв і потребує підтвердження майстра.",
        ru="Это время немного выходит за доступное окно до {tolerance_minutes} мин и требует подтверждения мастера.",
        en="This time exceeds the available window by up to {tolerance_minutes} min and needs master confirmation.",
        placeholders=("tolerance_minutes",),
    ),
    _definition(
        "booking.comment_prompt",
        uk="Надішліть коментар до запису одним текстовим повідомленням (до {max_length} символів). Коментар необов'язковий.",
        ru="Отправьте комментарий к записи одним текстовым сообщением (до {max_length} символов). Комментарий необязателен.",
        en="Send the booking comment as one text message (up to {max_length} characters). The comment is optional.",
        placeholders=("max_length",),
    ),
    _definition(
        "booking.final_confirm",
        uk="Підтвердіть запис:\n{services}\n{date} о {time}\nТривалість: {duration}\nСума: {service_total} {currency}{comment}",
        ru="Подтвердите запись:\n{services}\n{date} в {time}\nДлительность: {duration}\nСумма: {service_total} {currency}{comment}",
        en="Confirm booking:\n{services}\n{date} at {time}\nDuration: {duration}\nTotal: {service_total} {currency}{comment}",
        placeholders=(
            "services",
            "date",
            "time",
            "duration",
            "service_total",
            "currency",
            "comment",
        ),
    ),
    _definition(
        "booking.requested_created",
        uk="Заявку на запис до {partner_name} відправлено: {date} о {time}, {services}.",
        ru="Заявка на запись к {partner_name} отправлена: {date} в {time}, {services}.",
        en="Booking request sent to {partner_name}: {date} at {time}, {services}.",
        placeholders=("partner_name", "date", "time", "services"),
    ),
    _definition(
        "booking.confirmed_created",
        uk="Запис до {partner_name} підтверджено: {date} о {time}, {services}.",
        ru="Запись к {partner_name} подтверждена: {date} в {time}, {services}.",
        en="Booking with {partner_name} confirmed: {date} at {time}, {services}.",
        placeholders=("partner_name", "date", "time", "services"),
    ),
    _definition(
        "booking.request_cancelled_by_client",
        uk="Заявку скасовано: {date} о {time}.",
        ru="Заявка отменена: {date} в {time}.",
        en="Request cancelled: {date} at {time}.",
        placeholders=("date", "time"),
    ),
    _definition(
        "booking.request_confirmed_by_master",
        uk="{partner_name} підтвердив запис: {date} о {time}, {services}.",
        ru="{partner_name} подтвердил запись: {date} в {time}, {services}.",
        en="{partner_name} confirmed your booking: {date} at {time}, {services}.",
        placeholders=("partner_name", "date", "time", "services"),
    ),
    _definition(
        "booking.request_declined_by_master",
        uk="{partner_name} відхилив заявку: {date} о {time}. {reason}",
        ru="{partner_name} отклонил заявку: {date} в {time}. {reason}",
        en="{partner_name} declined the request: {date} at {time}. {reason}",
        placeholders=("partner_name", "date", "time", "reason"),
    ),
    _definition(
        "appointment.master_line",
        uk="Майстер: {master_name}",
        ru="Мастер: {master_name}",
        en="Master: {master_name}",
        placeholders=("master_name",),
    ),
    _definition(
        "appointment.cancel_confirm_prompt",
        uk="Скасувати запис {date} о {time}: {services}?",
        ru="Отменить запись {date} в {time}: {services}?",
        en="Cancel booking on {date} at {time}: {services}?",
        placeholders=("date", "time", "services"),
    ),
    _definition(
        "appointment.cancelled_by_client",
        uk="Запис скасовано: {date} о {time}, {services}.",
        ru="Запись отменена: {date} в {time}, {services}.",
        en="Booking cancelled: {date} at {time}, {services}.",
        placeholders=("date", "time", "services"),
    ),
    _definition(
        "appointment.cancelled_by_master",
        uk="{partner_name} скасував запис: {date} о {time}, {services}. {reason}",
        ru="{partner_name} отменил запись: {date} в {time}, {services}. {reason}",
        en="{partner_name} cancelled the booking: {date} at {time}, {services}. {reason}",
        placeholders=("partner_name", "date", "time", "services", "reason"),
    ),
    _definition(
        "appointment.completed",
        uk="Візит до {partner_name} завершено: {date} о {time}, {services}.",
        ru="Визит к {partner_name} завершён: {date} в {time}, {services}.",
        en="Visit with {partner_name} completed: {date} at {time}, {services}.",
        placeholders=("partner_name", "date", "time", "services"),
    ),
    _definition(
        "appointment.no_show",
        uk="{partner_name} позначив запис як неявку: {date} о {time}, {services}.",
        ru="{partner_name} отметил запись как неявку: {date} в {time}, {services}.",
        en="{partner_name} marked the booking as a no-show: {date} at {time}, {services}.",
        placeholders=("partner_name", "date", "time", "services"),
    ),
    _definition(
        "appointment.restored_by_master",
        uk="{partner_name} відновив ваш запис: {date} о {time}, {services}. Запис знову підтверджено. {reason}",
        ru="{partner_name} восстановил вашу запись: {date} в {time}, {services}. Запись снова подтверждена. {reason}",
        en="{partner_name} restored your booking: {date} at {time}, {services}. The booking is confirmed again. {reason}",
        placeholders=("partner_name", "date", "time", "services", "reason"),
    ),
    _definition(
        "appointment.master_changed",
        uk="{partner_name}: ваш запис {date} о {time} ({services}) тепер в іншого майстра. Час і ціна ті самі.",
        ru="{partner_name}: ваша запись {date} в {time} ({services}) теперь у другого мастера. Время и цена те же.",
        en="{partner_name}: your booking on {date} at {time} ({services}) is now with another master. The time and price stay the same.",
        placeholders=("partner_name", "date", "time", "services"),
    ),
    _definition(
        "appointment.corrected_to_cancelled_by_client",
        uk="{partner_name} виправив статус запису {date} о {time}, {services}: тепер він позначений як скасований вами. {reason}",
        ru="{partner_name} исправил статус записи {date} в {time}, {services}: теперь она отмечена как отменённая вами. {reason}",
        en="{partner_name} corrected the status of your booking on {date} at {time}, {services}: it is now recorded as cancelled by you. {reason}",
        placeholders=("partner_name", "date", "time", "services", "reason"),
    ),
    _definition(
        "appointment.late_cancel_penalty_warning",
        uk="Скасування пізнє. Буде створено штраф {penalty_amount} {currency}. Дедлайн: {deadline_hours} год.",
        ru="Отмена поздняя. Будет создан штраф {penalty_amount} {currency}. Дедлайн: {deadline_hours} ч.",
        en="Late cancellation. A {penalty_amount} {currency} penalty will be created. Deadline: {deadline_hours} h.",
        placeholders=("penalty_amount", "currency", "deadline_hours"),
    ),
    _definition(
        "appointment.late_cancelled_with_penalty",
        uk="Запис скасовано. Штраф: {penalty_amount} {currency}.",
        ru="Запись отменена. Штраф: {penalty_amount} {currency}.",
        en="Booking cancelled. Penalty: {penalty_amount} {currency}.",
        placeholders=("penalty_amount", "currency"),
    ),
    _definition(
        "appointment.reschedule_start",
        uk="Перенесення запису {date} о {time}: {services}.",
        ru="Перенос записи {date} в {time}: {services}.",
        en="Rescheduling booking on {date} at {time}: {services}.",
        placeholders=("date", "time", "services"),
    ),
    _definition(
        "appointment.schedule_conflict_reschedule_requested",
        uk="У графіку {partner_name} відбулися зміни. Будь ласка, оберіть інший час для запису {date} о {time}: {services}. Поточний запис залишається підтвердженим, доки ви не оберете новий час.",
        ru="В графике {partner_name} произошли изменения. Пожалуйста, выберите другое время для записи {date} в {time}: {services}. Текущая запись остаётся подтверждённой, пока вы не выберете новое время.",
        en="The schedule at {partner_name} has changed. Please choose another time for your booking on {date} at {time}: {services}. Your current booking stays confirmed until you choose a new time.",
        placeholders=("partner_name", "date", "time", "services"),
    ),
    _definition(
        "appointment.reschedule_requested",
        uk="Запит на перенесення з {old_date} {old_time} на {new_date} {new_time}: {services}.",
        ru="Запрос на перенос с {old_date} {old_time} на {new_date} {new_time}: {services}.",
        en="Reschedule request from {old_date} {old_time} to {new_date} {new_time}: {services}.",
        placeholders=("old_date", "old_time", "new_date", "new_time", "services"),
    ),
    _definition(
        "appointment.reschedule_auto_confirmed",
        uk="Запис перенесено з {old_date} {old_time} на {new_date} {new_time}: {services}.",
        ru="Запись перенесена с {old_date} {old_time} на {new_date} {new_time}: {services}.",
        en="Booking moved from {old_date} {old_time} to {new_date} {new_time}: {services}.",
        placeholders=("old_date", "old_time", "new_date", "new_time", "services"),
    ),
    _definition(
        "appointment.reschedule_proposed",
        uk="{partner_name} запропонував інший час для {services}: {date} о {time}. Пропозиція діє до {proposal_expires_at}.",
        ru="{partner_name} предложил другое время для {services}: {date} в {time}. Предложение действует до {proposal_expires_at}.",
        en="{partner_name} proposed another time for {services}: {date} at {time}. Offer expires at {proposal_expires_at}.",
        placeholders=("partner_name", "date", "time", "services", "proposal_expires_at"),
    ),
    _definition(
        "appointment.reschedule_proposal_accepted",
        uk="Новий час підтверджено: {new_date} о {new_time}, {services}.",
        ru="Новое время подтверждено: {new_date} в {new_time}, {services}.",
        en="New time confirmed: {new_date} at {new_time}, {services}.",
        placeholders=("new_date", "new_time", "services"),
    ),
    _definition(
        "appointment.reschedule_proposal_declined",
        uk="Пропозицію перенесення відхилено: {date} о {time}, {services}.",
        ru="Предложение переноса отклонено: {date} в {time}, {services}.",
        en="Reschedule proposal declined: {date} at {time}, {services}.",
        placeholders=("date", "time", "services"),
    ),
    _definition(
        "appointment.reschedule_proposal_expired",
        uk="Пропозиція перенесення застаріла: {date} о {time}, {services}.",
        ru="Предложение переноса устарело: {date} в {time}, {services}.",
        en="Reschedule proposal expired: {date} at {time}, {services}.",
        placeholders=("date", "time", "services"),
    ),
    _definition(
        "appointment.change_proposed",
        uk="{partner_name} пропонує змінити запис: {date} о {time}, {services}, разом {total}. Поки ви не відповіли, запис залишається без змін. Пропозиція діє до {proposal_expires_at}.",
        ru="{partner_name} предлагает изменить запись: {date} в {time}, {services}, итого {total}. Пока вы не ответили, запись остаётся без изменений. Предложение действует до {proposal_expires_at}.",
        en="{partner_name} proposes to change your booking: {date} at {time}, {services}, total {total}. Until you answer, the booking stays as it is. Offer expires at {proposal_expires_at}.",
        placeholders=("partner_name", "date", "time", "services", "total", "proposal_expires_at"),
    ),
    _definition(
        "appointment.change_proposal_accepted",
        uk="Зміни запису підтверджено: {date} о {time}, {services}, разом {total}.",
        ru="Изменения записи подтверждены: {date} в {time}, {services}, итого {total}.",
        en="Booking changes confirmed: {date} at {time}, {services}, total {total}.",
        placeholders=("date", "time", "services", "total"),
    ),
    _definition(
        "appointment.change_proposal_declined",
        uk="Ви відхилили зміни. Запис залишається без змін: {date} о {time}, {services}.",
        ru="Вы отклонили изменения. Запись остаётся без изменений: {date} в {time}, {services}.",
        en="You declined the changes. Your booking stays as it was: {date} at {time}, {services}.",
        placeholders=("date", "time", "services"),
    ),
    _definition(
        "appointment.change_proposal_expired",
        uk="Пропозиція змінити запис застаріла. Запис залишається без змін: {date} о {time}, {services}.",
        ru="Предложение изменить запись устарело. Запись остаётся без изменений: {date} в {time}, {services}.",
        en="The booking change offer expired. Your booking stays as it was: {date} at {time}, {services}.",
        placeholders=("date", "time", "services"),
    ),
    _definition(
        "appointment.late_cancel_blocked",
        uk="Скасувати вже не можна. Напишіть майстру.",
        ru="Отменить уже нельзя. Напишите мастеру.",
        en="Cancellation is no longer available. Message the master.",
        editable=False,
    ),
    _definition(
        "master.workspace_main",
        uk=(
            "Робочий кабінет {partner_name}.\n"
            "Заявки: {requested_count} · сьогодні: {today_count} · завтра: {tomorrow_count}\n"
            "Проблеми доставки: {failed_count} · конфлікти календаря: {conflict_count}"
        ),
        ru=(
            "Рабочий кабинет {partner_name}.\n"
            "Заявки: {requested_count} · сегодня: {today_count} · завтра: {tomorrow_count}\n"
            "Проблемы доставки: {failed_count} · конфликты календаря: {conflict_count}"
        ),
        en=(
            "{partner_name} workspace.\n"
            "Requests: {requested_count} · today: {today_count} · tomorrow: {tomorrow_count}\n"
            "Delivery problems: {failed_count} · calendar conflicts: {conflict_count}"
        ),
        placeholders=(
            "partner_name",
            "requested_count",
            "today_count",
            "tomorrow_count",
            "failed_count",
            "conflict_count",
        ),
        editable=False,
    ),
    _definition(
        "master.workspace_list",
        uk="{period}: {count}. Оберіть запис, щоб відкрити деталі.",
        ru="{period}: {count}. Выберите запись, чтобы открыть детали.",
        en="{period}: {count}. Choose an appointment to open its details.",
        placeholders=("period", "count"),
        editable=False,
    ),
    _definition(
        "master.workspace_empty",
        uk="{period}: записів немає.",
        ru="{period}: записей нет.",
        en="{period}: no appointments.",
        placeholders=("period", "count"),
        editable=False,
    ),
    _definition(
        "master.workspace_appointment_details",
        uk=(
            "{client_name} · {client_phone}\n"
            "Статус: {status}\n"
            "{date}, {start_time}–{end_time}\n"
            "{services}\n"
            "Сума: {total} {currency}{comment}"
        ),
        ru=(
            "{client_name} · {client_phone}\n"
            "Статус: {status}\n"
            "{date}, {start_time}–{end_time}\n"
            "{services}\n"
            "Сумма: {total} {currency}{comment}"
        ),
        en=(
            "{client_name} · {client_phone}\n"
            "Status: {status}\n"
            "{date}, {start_time}–{end_time}\n"
            "{services}\n"
            "Total: {total} {currency}{comment}"
        ),
        placeholders=(
            "client_name",
            "client_phone",
            "status",
            "date",
            "start_time",
            "end_time",
            "services",
            "total",
            "currency",
            "comment",
        ),
        editable=False,
    ),
    _definition(
        "master.workspace_choose_language",
        uk="Оберіть мову робочого кабінету та сповіщень майстра.",
        ru="Выберите язык рабочего кабинета и уведомлений мастера.",
        en="Choose the language for the master workspace and notifications.",
        editable=False,
    ),
    _definition(
        "master.workspace_language_updated",
        uk="Мову майстра змінено: {language}.",
        ru="Язык мастера изменён: {language}.",
        en="Master language changed to {language}.",
        placeholders=("language",),
        editable=False,
    ),
    _definition(
        "master.workspace_move_choose",
        uk=(
            "Кому передати запис клієнта {client_name} на {date} о {time}? "
            "Час, послуги й ціна не зміняться."
        ),
        ru=(
            "Кому передать запись клиента {client_name} на {date} в {time}? "
            "Время, услуги и цена не изменятся."
        ),
        en=(
            "Who should take {client_name}'s booking on {date} at {time}? "
            "The time, services and price stay the same."
        ),
        placeholders=("client_name", "date", "time"),
        editable=False,
    ),
    _definition(
        "master.workspace_move_confirm",
        uk=(
            "Передати запис клієнта {client_name} на {date} о {time} майстру {master_name}? "
            "Клієнт отримає повідомлення."
        ),
        ru=(
            "Передать запись клиента {client_name} на {date} в {time} мастеру {master_name}? "
            "Клиент получит сообщение."
        ),
        en=(
            "Give {client_name}'s booking on {date} at {time} to {master_name}? "
            "The client will get a message."
        ),
        placeholders=("client_name", "date", "time", "master_name"),
        editable=False,
    ),
    _definition(
        "master.workspace_move_done",
        uk="Запис передано майстру {master_name}.",
        ru="Запись передана мастеру {master_name}.",
        en="The booking is now with {master_name}.",
        placeholders=("master_name",),
        editable=False,
    ),
    _definition(
        "master.workspace_status_confirm",
        uk="Підтвердити дію «{action}» для запису клієнта {client_name}?",
        ru="Подтвердить действие «{action}» для записи клиента {client_name}?",
        en="Confirm “{action}” for {client_name}'s appointment?",
        placeholders=("action", "client_name"),
        editable=False,
    ),
    _definition(
        "master.workspace_status_updated",
        uk="Статус запису змінено: {status}.",
        ru="Статус записи изменён: {status}.",
        en="Appointment status changed to {status}.",
        placeholders=("status",),
        editable=False,
    ),
    _definition(
        "master.workspace_penalty_payment_confirm",
        uk=(
            "Позначити сплаченими застосовані штрафи клієнта {client_name}: "
            "{penalty_count} на суму {penalty_amount} {currency}?"
        ),
        ru=(
            "Отметить оплаченными применённые штрафы клиента {client_name}: "
            "{penalty_count} на сумму {penalty_amount} {currency}?"
        ),
        en=(
            "Mark {client_name}'s applied penalties as paid: {penalty_count} totaling "
            "{penalty_amount} {currency}?"
        ),
        placeholders=(
            "client_name",
            "penalty_count",
            "penalty_amount",
            "currency",
        ),
        editable=False,
    ),
    _definition(
        "master.workspace_penalties_paid",
        uk=(
            "Застосовані штрафи позначено сплаченими: {penalty_count} на суму "
            "{penalty_amount} {currency}."
        ),
        ru=(
            "Применённые штрафы отмечены оплаченными: {penalty_count} на сумму "
            "{penalty_amount} {currency}."
        ),
        en=(
            "Applied penalties marked paid: {penalty_count} totaling "
            "{penalty_amount} {currency}."
        ),
        placeholders=("penalty_count", "penalty_amount", "currency"),
        editable=False,
    ),
    _definition(
        "master.workspace_penalties_already_paid",
        uk="Застосовані штрафи вже сплачені або більше не очікують оплати.",
        ru="Применённые штрафы уже оплачены или больше не ожидают оплаты.",
        en="Applied penalties are already paid or no longer awaiting payment.",
        editable=False,
    ),
    _definition(
        "master.workspace_private_note_prompt",
        uk=(
            "Надішліть приватну нотатку до запису клієнта {client_name}. "
            "Її бачить лише майстер. Поточне значення:\n{current_note}\n\n"
            "Максимум {max_length} символів."
        ),
        ru=(
            "Отправьте приватную заметку к записи клиента {client_name}. "
            "Её видит только мастер. Текущее значение:\n{current_note}\n\n"
            "Максимум {max_length} символов."
        ),
        en=(
            "Send a private note for {client_name}'s appointment. Only the master can "
            "see it. Current value:\n{current_note}\n\nMaximum {max_length} characters."
        ),
        placeholders=("client_name", "current_note", "max_length"),
        editable=False,
    ),
    _definition(
        "master.workspace_private_note_invalid",
        uk="Нотатка має бути непорожньою і не довшою за {max_length} символів.",
        ru="Заметка должна быть непустой и не длиннее {max_length} символов.",
        en="The note must be non-empty and at most {max_length} characters.",
        placeholders=("max_length",),
        editable=False,
    ),
    _definition(
        "master.workspace_private_note_updated",
        uk="Приватну нотатку оновлено.",
        ru="Приватная заметка обновлена.",
        en="Private note updated.",
        editable=False,
    ),
    _definition(
        "master.workspace_no_show_penalty_confirm",
        uk=("Створити для {client_name} штраф за неявку {penalty_amount} {currency}?"),
        ru=("Создать для {client_name} штраф за неявку {penalty_amount} {currency}?"),
        en=("Create a {penalty_amount} {currency} no-show penalty for {client_name}?"),
        placeholders=("client_name", "penalty_amount", "currency"),
        editable=False,
    ),
    _definition(
        "master.workspace_late_cancel_penalty_confirm",
        uk=("Створити для {client_name} штраф за пізнє скасування {penalty_amount} {currency}?"),
        ru=("Создать для {client_name} штраф за позднюю отмену {penalty_amount} {currency}?"),
        en=("Create a {penalty_amount} {currency} late-cancellation penalty for {client_name}?"),
        placeholders=("client_name", "penalty_amount", "currency"),
        editable=False,
    ),
    _definition(
        "master.workspace_late_cancel_penalty_created",
        uk="Штраф за пізнє скасування створено: {penalty_amount} {currency}.",
        ru="Штраф за позднюю отмену создан: {penalty_amount} {currency}.",
        en="Late-cancellation penalty created: {penalty_amount} {currency}.",
        placeholders=("penalty_amount", "currency"),
        editable=False,
    ),
    _definition(
        "master.workspace_no_show_penalty_created",
        uk="Штраф за неявку створено: {penalty_amount} {currency}.",
        ru="Штраф за неявку создан: {penalty_amount} {currency}.",
        en="No-show penalty created: {penalty_amount} {currency}.",
        placeholders=("penalty_amount", "currency"),
        editable=False,
    ),
    _definition(
        "master.workspace_message_prompt",
        uk="Надішліть повідомлення для {client_name} одним текстом.",
        ru="Отправьте сообщение для {client_name} одним текстом.",
        en="Send one text message for {client_name}.",
        placeholders=("client_name",),
        editable=False,
    ),
    _definition(
        "master.workspace_message_invalid",
        uk="Потрібне непорожнє текстове повідомлення.",
        ru="Нужно непустое текстовое сообщение.",
        en="A non-empty text message is required.",
        editable=False,
    ),
    _definition(
        "master.workspace_message_queued",
        uk="Повідомлення для {client_name} поставлено в чергу доставки.",
        ru="Сообщение для {client_name} поставлено в очередь доставки.",
        en="Message for {client_name} was queued for delivery.",
        placeholders=("client_name",),
        editable=False,
    ),
    _definition(
        "master.workspace_late_arrival_prompt",
        uk=(
            "Надішліть кількість хвилин запізнення для {client_name} і, за бажанням, "
            "причину через пробіл. Наприклад: 20 затор. Надсилання створить штраф "
            "{penalty_amount} {currency}; мінімум — {threshold_minutes} хв."
        ),
        ru=(
            "Отправьте количество минут опоздания для {client_name} и, при желании, "
            "причину через пробел. Например: 20 пробка. Отправка создаст штраф "
            "{penalty_amount} {currency}; минимум — {threshold_minutes} мин."
        ),
        en=(
            "Send the number of minutes {client_name} was late and, optionally, a note "
            "after a space. Example: 20 traffic. Sending creates a {penalty_amount} "
            "{currency} penalty; minimum {threshold_minutes} min."
        ),
        placeholders=(
            "client_name",
            "threshold_minutes",
            "penalty_amount",
            "currency",
        ),
        editable=False,
    ),
    _definition(
        "master.workspace_late_arrival_invalid",
        uk=(
            "Вкажіть число не менше {threshold_minutes}. Після нього можна додати причину."
        ),
        ru=(
            "Укажите число не меньше {threshold_minutes}. После него можно добавить причину."
        ),
        en=(
            "Enter a number of at least {threshold_minutes}. You may add a note after it."
        ),
        placeholders=("threshold_minutes",),
        editable=False,
    ),
    _definition(
        "master.workspace_late_arrival_created",
        uk=(
            "Запізнення {late_minutes} хв зафіксовано. Штраф створено: "
            "{penalty_amount} {currency}."
        ),
        ru=(
            "Опоздание {late_minutes} мин зафиксировано. Штраф создан: "
            "{penalty_amount} {currency}."
        ),
        en=(
            "Late arrival of {late_minutes} min recorded. Penalty created: "
            "{penalty_amount} {currency}."
        ),
        placeholders=("late_minutes", "penalty_amount", "currency"),
        editable=False,
    ),
    _definition(
        "master.reschedule_dates",
        uk=(
            "Оберіть дати для нового часу запису {client_name}. "
            "Вибрано {selected_count} з {selection_limit} варіантів."
        ),
        ru=(
            "Выберите даты для нового времени записи {client_name}. "
            "Выбрано {selected_count} из {selection_limit} вариантов."
        ),
        en=(
            "Choose dates for {client_name}'s new appointment time. "
            "Selected {selected_count} of {selection_limit} options."
        ),
        placeholders=("client_name", "selected_count", "selection_limit"),
        editable=False,
    ),
    _definition(
        "master.reschedule_slots",
        uk=("Оберіть новий час на {date}. Вибрано {selected_count} з {selection_limit} варіантів."),
        ru=(
            "Выберите новое время на {date}. "
            "Выбрано {selected_count} из {selection_limit} вариантов."
        ),
        en=("Choose a new time on {date}. Selected {selected_count} of {selection_limit} options."),
        placeholders=("date", "selected_count", "selection_limit"),
        editable=False,
    ),
    _definition(
        "master.reschedule_review",
        uk="Надіслати {client_name} ці варіанти перенесення?\n\n{options}",
        ru="Отправить {client_name} эти варианты переноса?\n\n{options}",
        en="Send these reschedule options to {client_name}?\n\n{options}",
        placeholders=("client_name", "options"),
        editable=False,
    ),
    _definition(
        "master.reschedule_sent",
        uk="Клієнту {client_name} надіслано варіанти перенесення: {option_count}.",
        ru="Клиенту {client_name} отправлены варианты переноса: {option_count}.",
        en="Sent {option_count} reschedule options to {client_name}.",
        placeholders=("client_name", "option_count"),
        editable=False,
    ),
    _definition(
        "master.reschedule_no_dates",
        uk="Для запису {client_name} немає доступних дат для перенесення.",
        ru="Для записи {client_name} нет доступных дат для переноса.",
        en="No reschedule dates are available for {client_name}'s appointment.",
        placeholders=("client_name",),
        editable=False,
    ),
    _definition(
        "master.reschedule_no_slots",
        uk="На {date} немає доступного часу. Оберіть іншу дату.",
        ru="На {date} нет доступного времени. Выберите другую дату.",
        en="No times are available on {date}. Choose another date.",
        placeholders=("date",),
        editable=False,
    ),
    _definition(
        "master.reschedule_action_failed",
        uk=("Не вдалося підготувати перенесення. Запис або доступний час могли змінитися."),
        ru=("Не удалось подготовить перенос. Запись или доступное время могли измениться."),
        en=(
            "The reschedule could not be prepared. The appointment or available "
            "time may have changed."
        ),
        editable=False,
    ),
    _definition(
        "master.booking_request",
        uk="Нова заявка: {client_name} {client_phone}\n{date} о {time}\n{services}{fit_note}{comment}",
        ru="Новая заявка: {client_name} {client_phone}\n{date} в {time}\n{services}{fit_note}{comment}",
        en="New booking request: {client_name} {client_phone}\n{date} at {time}\n{services}{fit_note}{comment}",
        placeholders=(
            "client_name",
            "client_phone",
            "date",
            "time",
            "services",
            "fit_note",
            "comment",
        ),
    ),
    _definition(
        "master.client_booked_appointment",
        uk="Новий підтверджений запис: {client_name} {client_phone}\n{date} о {time}\n{services}{comment}",
        ru="Новая подтверждённая запись: {client_name} {client_phone}\n{date} в {time}\n{services}{comment}",
        en="New confirmed booking: {client_name} {client_phone}\n{date} at {time}\n{services}{comment}",
        placeholders=(
            "client_name",
            "client_phone",
            "date",
            "time",
            "services",
            "comment",
        ),
    ),
    _definition(
        "master.booking_request_decline_confirm",
        uk="Відхилити заявку {client_name} на {date} о {time}?",
        ru="Отклонить заявку {client_name} на {date} в {time}?",
        en="Decline {client_name}'s request for {date} at {time}?",
        placeholders=("client_name", "date", "time"),
        editable=False,
    ),
    _definition(
        "master.booking_request_confirmed",
        uk="Заявку підтверджено: {client_name}, {date} о {time}.",
        ru="Заявка подтверждена: {client_name}, {date} в {time}.",
        en="Request confirmed: {client_name}, {date} at {time}.",
        placeholders=("client_name", "date", "time"),
        editable=False,
    ),
    _definition(
        "master.booking_request_declined",
        uk="Заявку відхилено: {client_name}, {date} о {time}.",
        ru="Заявка отклонена: {client_name}, {date} в {time}.",
        en="Request declined: {client_name}, {date} at {time}.",
        placeholders=("client_name", "date", "time"),
        editable=False,
    ),
    _definition(
        "master.booking_request_action_failed",
        uk="Не вдалося обробити заявку. Її стан міг змінитися або час уже зайнято.",
        ru="Не удалось обработать заявку. Её статус мог измениться или время уже занято.",
        en="The request could not be processed. Its status may have changed or the time is occupied.",
        editable=False,
    ),
    _definition(
        "master.booking_request_proposal_dates",
        uk="Оберіть дати для {client_name}. Вибрано {selected_count} з {selection_limit} варіантів.",
        ru="Выберите даты для {client_name}. Выбрано {selected_count} из {selection_limit} вариантов.",
        en="Choose dates for {client_name}. Selected {selected_count} of {selection_limit} options.",
        placeholders=("client_name", "selected_count", "selection_limit"),
        editable=False,
    ),
    _definition(
        "master.booking_request_proposal_slots",
        uk="Оберіть час на {date}. Вибрано {selected_count} з {selection_limit} варіантів.",
        ru="Выберите время на {date}. Выбрано {selected_count} из {selection_limit} вариантов.",
        en="Choose a time on {date}. Selected {selected_count} of {selection_limit} options.",
        placeholders=("date", "selected_count", "selection_limit"),
        editable=False,
    ),
    _definition(
        "master.booking_request_proposal_review",
        uk="Надіслати {client_name} ці варіанти?\n\n{options}",
        ru="Отправить {client_name} эти варианты?\n\n{options}",
        en="Send these options to {client_name}?\n\n{options}",
        placeholders=("client_name", "options"),
        editable=False,
    ),
    _definition(
        "master.booking_request_proposal_sent",
        uk="Клієнту {client_name} надіслано варіанти часу: {option_count}.",
        ru="Клиенту {client_name} отправлены варианты времени: {option_count}.",
        en="Sent {option_count} time options to {client_name}.",
        placeholders=("client_name", "option_count"),
        editable=False,
    ),
    _definition(
        "master.booking_request_proposal_no_dates",
        uk="Для заявки {client_name} немає доступних альтернативних дат.",
        ru="Для заявки {client_name} нет доступных альтернативных дат.",
        en="No alternative dates are available for {client_name}'s request.",
        placeholders=("client_name",),
        editable=False,
    ),
    _definition(
        "master.booking_request_proposal_no_slots",
        uk="На {date} більше немає доступного часу. Оберіть іншу дату.",
        ru="На {date} больше нет доступного времени. Выберите другую дату.",
        en="No times remain available on {date}. Choose another date.",
        placeholders=("date",),
        editable=False,
    ),
    _definition(
        "master.appointment_assigned",
        uk="Вам передали запис: {client_name}, {date} о {time}, {services}.",
        ru="Вам передали запись: {client_name}, {date} в {time}, {services}.",
        en="A booking was handed to you: {client_name}, {date} at {time}, {services}.",
        placeholders=("client_name", "date", "time", "services"),
    ),
    _definition(
        "master.client_cancelled_appointment",
        uk="Клієнт скасував запис: {client_name}, {date} о {time}, {services}.",
        ru="Клиент отменил запись: {client_name}, {date} в {time}, {services}.",
        en="Client cancelled booking: {client_name}, {date} at {time}, {services}.",
        placeholders=("client_name", "date", "time", "services"),
    ),
    _definition(
        "master.client_requested_reschedule",
        uk="Клієнт просить перенести запис: {client_name}, {date} о {time}, {services}.",
        ru="Клиент просит перенести запись: {client_name}, {date} в {time}, {services}.",
        en="Client requested reschedule: {client_name}, {date} at {time}, {services}.",
        placeholders=("client_name", "date", "time", "services"),
    ),
    _definition(
        "master.client_accepted_reschedule",
        uk="Клієнт прийняв перенесення: {client_name}, {date} о {time}, {services}.",
        ru="Клиент принял перенос: {client_name}, {date} в {time}, {services}.",
        en="Client accepted reschedule: {client_name}, {date} at {time}, {services}.",
        placeholders=("client_name", "date", "time", "services"),
    ),
    _definition(
        "master.client_declined_reschedule",
        uk="Клієнт відхилив перенесення: {client_name}, {date} о {time}, {services}.",
        ru="Клиент отклонил перенос: {client_name}, {date} в {time}, {services}.",
        en="Client declined reschedule: {client_name}, {date} at {time}, {services}.",
        placeholders=("client_name", "date", "time", "services"),
    ),
    _definition(
        "master.appointment_proposal_expired",
        uk="Пропозиція перенесення для {client_name} застаріла: {date} о {time}, {services}.",
        ru="Предложение переноса для {client_name} устарело: {date} в {time}, {services}.",
        en="Reschedule proposal for {client_name} expired: {date} at {time}, {services}.",
        placeholders=("client_name", "date", "time", "services"),
    ),
    _definition(
        "master.client_accepted_change",
        uk="Клієнт прийняв зміни запису: {client_name}, {date} о {time}, {services}, разом {total}.",
        ru="Клиент принял изменения записи: {client_name}, {date} в {time}, {services}, итого {total}.",
        en="Client accepted the booking changes: {client_name}, {date} at {time}, {services}, total {total}.",
        placeholders=("client_name", "date", "time", "services", "total"),
    ),
    _definition(
        "master.client_declined_change",
        uk="Клієнт відхилив зміни запису: {client_name}. Запис залишився без змін: {date} о {time}, {services}.",
        ru="Клиент отклонил изменения записи: {client_name}. Запись осталась без изменений: {date} в {time}, {services}.",
        en="Client declined the booking changes: {client_name}. The booking stays as it was: {date} at {time}, {services}.",
        placeholders=("client_name", "date", "time", "services"),
    ),
    _definition(
        "master.change_proposal_expired",
        uk="Пропозиція змін для {client_name} застаріла. Запис залишився без змін: {date} о {time}, {services}.",
        ru="Предложение изменений для {client_name} устарело. Запись осталась без изменений: {date} в {time}, {services}.",
        en="The change offer for {client_name} expired. The booking stays as it was: {date} at {time}, {services}.",
        placeholders=("client_name", "date", "time", "services"),
    ),
    _definition(
        "reminder.client_before_appointment",
        uk="Нагадування: {partner_name}, {date} о {time}, {services}.",
        ru="Напоминание: {partner_name}, {date} в {time}, {services}.",
        en="Reminder: {partner_name}, {date} at {time}, {services}.",
        placeholders=("partner_name", "date", "time", "services"),
    ),
    _definition(
        "reminder.master_before_appointment",
        uk="Скоро запис: {client_name} {client_phone}, {date} о {time}, {services}.",
        ru="Скоро запись: {client_name} {client_phone}, {date} в {time}, {services}.",
        en="Upcoming booking: {client_name} {client_phone}, {date} at {time}, {services}.",
        placeholders=("client_name", "client_phone", "date", "time", "services"),
    ),
    _definition(
        "reminder.master_morning_digest_empty",
        uk="На {date} записів немає.",
        ru="На {date} записей нет.",
        en="No bookings for {date}.",
        placeholders=("date",),
    ),
    _definition(
        "reminder.master_morning_digest",
        uk="Записи на {date}:\n{appointments}",
        ru="Записи на {date}:\n{appointments}",
        en="Bookings for {date}:\n{appointments}",
        placeholders=("date", "appointments"),
    ),
    _definition(
        "reminder.stale_requested",
        uk="Необроблена заявка: {client_name}, {date} о {time}, {services}. Очікує {request_age}.",
        ru="Необработанная заявка: {client_name}, {date} в {time}, {services}. Ждет {request_age}.",
        en="Pending request: {client_name}, {date} at {time}, {services}. Waiting {request_age}.",
        placeholders=("client_name", "date", "time", "services", "request_age"),
    ),
    _definition(
        "reminder.failed_delivery_to_master",
        uk="Нагадування клієнту не доставлено: {client_name}, {date} о {time}, {services}. Причина: {failure_reason}.",
        ru="Напоминание клиенту не доставлено: {client_name}, {date} в {time}, {services}. Причина: {failure_reason}.",
        en="Client reminder was not delivered: {client_name}, {date} at {time}, {services}. Reason: {failure_reason}.",
        placeholders=("client_name", "date", "time", "services", "failure_reason"),
    ),
    _definition(
        "master.proposal_delivery_failed",
        uk="Пропозицію щодо запису не доставлено клієнту: {client_name}, запис {date} о {time}, {services}. Причина: {failure_reason}.",
        ru="Предложение по записи не доставлено клиенту: {client_name}, запись {date} в {time}, {services}. Причина: {failure_reason}.",
        en="The booking proposal was not delivered: {client_name}, booking {date} at {time}, {services}. Reason: {failure_reason}.",
        placeholders=("client_name", "date", "time", "services", "failure_reason"),
    ),
    _definition(
        "reminder.manual_retry_sent",
        uk="Повідомлення успішно надіслано клієнту.",
        ru="Сообщение успешно отправлено клиенту.",
        en="The message was sent to the client.",
        editable=False,
    ),
    _definition(
        "reminder.manual_retry_failed",
        uk="Повторно надіслати повідомлення не вдалося. Причина: {failure_reason}.",
        ru="Повторно отправить сообщение не удалось. Причина: {failure_reason}.",
        en="The message could not be resent. Reason: {failure_reason}.",
        placeholders=("failure_reason",),
        editable=False,
    ),
    _definition(
        "reminder.manual_retry_skipped",
        uk="Повідомлення вже неактуальне, тому повторне надсилання пропущено.",
        ru="Сообщение уже неактуально, поэтому повторная отправка пропущена.",
        en="The message is no longer relevant, so the resend was skipped.",
        editable=False,
    ),
    _definition(
        "reminder.manual_retry_queued",
        uk="Повідомлення поставлено в чергу. Його буде надіслано, щойно бот знову працюватиме.",
        ru="Сообщение поставлено в очередь. Оно будет отправлено, как только бот снова заработает.",
        en="The message is queued. It will be sent as soon as the bot is running again.",
        editable=False,
    ),
    _definition(
        "reminder.failed_client_summary",
        uk="Клієнт: {client_name}\nТелефон: {client_phone}\nВізитів: {visit_count}\nМайбутніх записів: {future_count}\nАктивних штрафів: {penalty_count}\nTelegram: {telegram_status}",
        ru="Клиент: {client_name}\nТелефон: {client_phone}\nВизитов: {visit_count}\nБудущих записей: {future_count}\nАктивных штрафов: {penalty_count}\nTelegram: {telegram_status}",
        en="Client: {client_name}\nPhone: {client_phone}\nVisits: {visit_count}\nFuture bookings: {future_count}\nActive penalties: {penalty_count}\nTelegram: {telegram_status}",
        placeholders=(
            "client_name",
            "client_phone",
            "visit_count",
            "future_count",
            "penalty_count",
            "telegram_status",
        ),
        editable=False,
    ),
    _definition(
        "profile.main",
        uk="Профіль: {client_name}\nТелефон: {phone}\nМова: {language}\nВізитів: {visit_count}\n{extra_text}",
        ru="Профиль: {client_name}\nТелефон: {phone}\nЯзык: {language}\nВизитов: {visit_count}\n{extra_text}",
        en="Profile: {client_name}\nPhone: {phone}\nLanguage: {language}\nVisits: {visit_count}\n{extra_text}",
        placeholders=("client_name", "phone", "language", "visit_count", "extra_text"),
    ),
    _definition(
        "profile.missing_fields_prompt",
        uk="Заповніть дані: {missing_fields}.",
        ru="Заполните данные: {missing_fields}.",
        en="Fill in: {missing_fields}.",
        placeholders=("missing_fields",),
    ),
    _definition(
        "profile.language_updated",
        uk="Мову змінено на {language}.",
        ru="Язык изменён на {language}.",
        en="Language changed to {language}.",
        placeholders=("language",),
        editable=False,
    ),
    _definition(
        "profile.edit_data",
        uk="Дані профілю:\nІм'я: {name}\nТелефон: {phone}\nДодатково: {extra_text}",
        ru="Данные профиля:\nИмя: {name}\nТелефон: {phone}\nДополнительно: {extra_text}",
        en="Profile data:\nName: {name}\nPhone: {phone}\nAdditional information: {extra_text}",
        placeholders=("name", "phone", "extra_text"),
        editable=False,
    ),
    _definition(
        "profile.edit_prompt",
        uk="Надішліть нове значення для поля «{field_name}».\nПоточне значення: {current_value}",
        ru="Отправьте новое значение для поля «{field_name}».\nТекущее значение: {current_value}",
        en="Send a new value for “{field_name}”.\nCurrent value: {current_value}",
        placeholders=("field_name", "current_value"),
        editable=False,
    ),
    _definition(
        "profile.edit_invalid",
        uk="Не вдалося зберегти поле «{field_name}». Перевірте формат і довжину.",
        ru="Не удалось сохранить поле «{field_name}». Проверьте формат и длину.",
        en="Could not save “{field_name}”. Check the format and length.",
        placeholders=("field_name",),
        editable=False,
    ),
    _definition(
        "profile.updated_success",
        uk="Профіль оновлено.",
        ru="Профиль обновлён.",
        en="Profile updated.",
        editable=False,
    ),
    _definition(
        "profile.marketing_preferences",
        uk="Розсилки: {marketing_status}.\nСервісні повідомлення про записи надходитимуть незалежно від цієї настройки.",
        ru="Рассылки: {marketing_status}.\nСервисные сообщения о записях будут приходить независимо от этой настройки.",
        en="Broadcasts: {marketing_status}.\nService messages about bookings are not affected by this setting.",
        placeholders=("marketing_status",),
        editable=False,
    ),
    _definition(
        "profile.marketing_unsubscribed",
        uk="Ви відписалися від розсилок. Сервісні повідомлення залишаються увімкненими.",
        ru="Вы отписались от рассылок. Сервисные сообщения остаются включенными.",
        en="You unsubscribed from broadcasts. Service messages remain enabled.",
        editable=False,
    ),
    _definition(
        "profile.marketing_subscribed",
        uk="Ви підписалися на розсилки.",
        ru="Вы подписались на рассылки.",
        en="You subscribed to broadcasts.",
        editable=False,
    ),
    _definition(
        "profile.future_appointments_empty",
        uk="Майбутніх записів немає.",
        ru="Будущих записей нет.",
        en="No future bookings.",
    ),
    _definition(
        "profile.future_appointments_list",
        uk="Майбутні записи:\n{appointments}",
        ru="Будущие записи:\n{appointments}",
        en="Future bookings:\n{appointments}",
        placeholders=("appointments",),
    ),
    _definition(
        "profile.history_empty",
        uk="Історія поки порожня.",
        ru="История пока пустая.",
        en="History is empty.",
    ),
    _definition(
        "profile.history_list",
        uk="Історія записів:\n{appointments}",
        ru="История записей:\n{appointments}",
        en="Booking history:\n{appointments}",
        placeholders=("appointments",),
    ),
    _definition(
        "profile.appointment_details",
        uk="{date} о {time}\n{services}\nСтатус: {status}\nПослуги: {service_total}\nШтрафи: {penalties_total}\nРазом: {total} {currency}\n{comment}\n{reason}",
        ru="{date} в {time}\n{services}\nСтатус: {status}\nУслуги: {service_total}\nШтрафы: {penalties_total}\nИтого: {total} {currency}\n{comment}\n{reason}",
        en="{date} at {time}\n{services}\nStatus: {status}\nServices: {service_total}\nPenalties: {penalties_total}\nTotal: {total} {currency}\n{comment}\n{reason}",
        placeholders=(
            "date",
            "time",
            "services",
            "status",
            "service_total",
            "penalties_total",
            "total",
            "currency",
            "comment",
            "reason",
        ),
    ),
    _definition(
        "profile.penalties_empty",
        uk="Активних штрафів немає.",
        ru="Активных штрафов нет.",
        en="No active penalties.",
    ),
    _definition(
        "profile.penalties_list",
        uk="Активні штрафи:\n{penalties}\nРазом: {total_penalties} {currency}",
        ru="Активные штрафы:\n{penalties}\nИтого: {total_penalties} {currency}",
        en="Active penalties:\n{penalties}\nTotal: {total_penalties} {currency}",
        placeholders=("penalties", "total_penalties", "currency"),
    ),
    _definition(
        "profile.contact_master_prompt",
        uk="Напишіть повідомлення для {partner_name}.",
        ru="Напишите сообщение для {partner_name}.",
        en="Write a message for {partner_name}.",
        placeholders=("partner_name",),
    ),
    _definition(
        "profile.contact_master_sent",
        uk="Повідомлення передано майстру.",
        ru="Сообщение передано мастеру.",
        en="Your message was sent to the master.",
        editable=False,
    ),
    _definition(
        "profile.contact_master_invalid",
        uk="Надішліть текстове повідомлення довжиною до 3500 символів.",
        ru="Отправьте текстовое сообщение длиной до 3500 символов.",
        en="Send a text message up to 3500 characters long.",
        editable=False,
    ),
    _definition(
        "penalty.created_late_cancel",
        uk="Створено штраф за пізнє скасування: {penalty_amount} {currency}, запис {appointment_date} о {appointment_time}.",
        ru="Создан штраф за позднюю отмену: {penalty_amount} {currency}, запись {appointment_date} в {appointment_time}.",
        en="Late-cancel penalty created: {penalty_amount} {currency}, booking {appointment_date} at {appointment_time}.",
        placeholders=("penalty_amount", "currency", "appointment_date", "appointment_time"),
    ),
    _definition(
        "penalty.created_no_show",
        uk="Створено штраф за no-show: {penalty_amount} {currency}, запис {appointment_date} о {appointment_time}.",
        ru="Создан штраф за no-show: {penalty_amount} {currency}, запись {appointment_date} в {appointment_time}.",
        en="No-show penalty created: {penalty_amount} {currency}, booking {appointment_date} at {appointment_time}.",
        placeholders=("penalty_amount", "currency", "appointment_date", "appointment_time"),
    ),
    _definition(
        "penalty.created_late_arrival",
        uk="Створено штраф за запізнення на {late_minutes} хв: {penalty_amount} {currency}, запис {appointment_date} о {appointment_time}.",
        ru="Создан штраф за опоздание на {late_minutes} мин: {penalty_amount} {currency}, запись {appointment_date} в {appointment_time}.",
        en="Late-arrival penalty created for {late_minutes} min: {penalty_amount} {currency}, booking {appointment_date} at {appointment_time}.",
        placeholders=(
            "penalty_amount",
            "currency",
            "late_minutes",
            "appointment_date",
            "appointment_time",
        ),
    ),
    _definition(
        "penalty.applied_to_appointment",
        uk="Штраф {penalty_amount} {currency} додано до запису {appointment_date} о {appointment_time}. Разом: {appointment_total}.",
        ru="Штраф {penalty_amount} {currency} добавлен к записи {appointment_date} в {appointment_time}. Итого: {appointment_total}.",
        en="Penalty {penalty_amount} {currency} added to booking {appointment_date} at {appointment_time}. Total: {appointment_total}.",
        placeholders=(
            "penalty_amount",
            "currency",
            "appointment_date",
            "appointment_time",
            "appointment_total",
        ),
    ),
    _definition(
        "penalty.paid",
        uk="Штраф оплачено: {penalty_amount} {currency}.",
        ru="Штраф оплачен: {penalty_amount} {currency}.",
        en="Penalty paid: {penalty_amount} {currency}.",
        placeholders=("penalty_amount", "currency"),
    ),
    _definition(
        "penalty.waived",
        uk="Штраф списано: {penalty_amount} {currency}.",
        ru="Штраф списан: {penalty_amount} {currency}.",
        en="Penalty waived: {penalty_amount} {currency}.",
        placeholders=("penalty_amount", "currency"),
    ),
    _definition(
        "master.penalty_created",
        uk="Штраф для {client_name}: {penalty_reason}, {penalty_amount} {currency}.",
        ru="Штраф для {client_name}: {penalty_reason}, {penalty_amount} {currency}.",
        en="Penalty for {client_name}: {penalty_reason}, {penalty_amount} {currency}.",
        placeholders=("client_name", "penalty_reason", "penalty_amount", "currency"),
    ),
    _definition(
        "master.penalty_paid",
        uk="{client_name} оплатив штраф {penalty_amount} {currency}.",
        ru="{client_name} оплатил штраф {penalty_amount} {currency}.",
        en="{client_name} paid penalty {penalty_amount} {currency}.",
        placeholders=("client_name", "penalty_amount", "currency"),
    ),
    _definition(
        "master.penalty_waived",
        uk="Штраф для {client_name} списано: {penalty_amount} {currency}.",
        ru="Штраф для {client_name} списан: {penalty_amount} {currency}.",
        en="Penalty waived for {client_name}: {penalty_amount} {currency}.",
        placeholders=("client_name", "penalty_amount", "currency"),
    ),
    _definition(
        "messaging.client_message_received_for_master",
        uk="Повідомлення від {client_name} {client_phone}: {message_preview}",
        ru="Сообщение от {client_name} {client_phone}: {message_preview}",
        en="Message from {client_name} {client_phone}: {message_preview}",
        placeholders=("client_name", "client_phone", "message_preview"),
    ),
    _definition(
        "messaging.master_reply_prompt",
        uk="Напишіть відповідь для {client_name}. Вона буде надіслана клієнту через цього бота.",
        ru="Напишите ответ для {client_name}. Он будет отправлен клиенту через этого бота.",
        en="Write a reply for {client_name}. It will be sent to the client through the bot.",
        placeholders=("client_name",),
        editable=False,
    ),
    _definition(
        "messaging.master_reply_invalid",
        uk="Надішліть відповідь одним текстовим повідомленням.",
        ru="Отправьте ответ одним текстовым сообщением.",
        en="Send the reply as one text message.",
        editable=False,
    ),
    _definition(
        "messaging.master_reply_queued",
        uk="Відповідь для {client_name} поставлено в чергу на надсилання.",
        ru="Ответ для {client_name} поставлен в очередь на отправку.",
        en="The reply for {client_name} was queued for delivery.",
        placeholders=("client_name",),
        editable=False,
    ),
    _definition(
        "messaging.master_reply_cancelled",
        uk="Відповідь скасовано.",
        ru="Ответ отменён.",
        en="Reply cancelled.",
        editable=False,
    ),
    _definition(
        "messaging.master_reply_unavailable",
        uk="Неможливо написати клієнту {client_name}: зв'язок через Telegram зараз недоступний.",
        ru="Невозможно написать клиенту {client_name}: связь через Telegram сейчас недоступна.",
        en="Cannot message {client_name}: the Telegram connection is currently unavailable.",
        placeholders=("client_name",),
        editable=False,
    ),
    _definition(
        "messaging.master_reply_received_for_client",
        uk="{partner_name} відповідає: {message_text}",
        ru="{partner_name} отвечает: {message_text}",
        en="{partner_name} replies: {message_text}",
        placeholders=("partner_name", "message_text"),
    ),
    _definition(
        "broadcast.default_cta_book",
        uk="Записатися",
        ru="Записаться",
        en="Book",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "broadcast.default_cta_my_appointments",
        uk="Мої записи",
        ru="Мои записи",
        en="My bookings",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "broadcast.default_cta_external_link",
        uk="Відкрити",
        ru="Открыть",
        en="Open",
        content_type=BotTemplateContentType.BUTTON,
    ),
    # Telegram Mini App buttons (shown only when the partner switched the app on).
    _definition(
        "profile.open_app",
        uk="Відкрити застосунок",
        ru="Открыть приложение",
        en="Open the app",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "profile.menu_button",
        uk="Застосунок",
        ru="Приложение",
        en="App",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "master.open_app",
        uk="Відкрити в застосунку",
        ru="Открыть в приложении",
        en="Open in the app",
        content_type=BotTemplateContentType.BUTTON,
    ),
    # Menu button labels (admin > Bot > Menus picks the buttons; the master's
    # list buttons add their counts after the label).
    _definition(
        "menu.client.book",
        uk="Записатися",
        ru="Записаться",
        en="Book",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "menu.client.my_appointments",
        uk="Мої записи",
        ru="Мои записи",
        en="My bookings",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "menu.client.history",
        uk="Історія",
        ru="История",
        en="History",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "menu.client.edit_profile",
        uk="Редагувати профіль",
        ru="Редактировать профиль",
        en="Edit profile",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "menu.client.contact_master",
        uk="Написати майстру",
        ru="Написать мастеру",
        en="Message master",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "menu.client.marketing",
        uk="Розсилки",
        ru="Рассылки",
        en="Broadcasts",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "menu.client.penalties",
        uk="Штрафи",
        ru="Штрафы",
        en="Penalties",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "menu.client.language",
        uk="Мова",
        ru="Язык",
        en="Language",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "menu.master.requests",
        uk="Заявки",
        ru="Заявки",
        en="Requests",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "menu.master.today",
        uk="Сьогодні",
        ru="Сегодня",
        en="Today",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "menu.master.tomorrow",
        uk="Завтра",
        ru="Завтра",
        en="Tomorrow",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "menu.master.upcoming",
        uk="Найближчі",
        ru="Ближайшие",
        en="Upcoming",
        content_type=BotTemplateContentType.BUTTON,
    ),
    _definition(
        "menu.master.language",
        uk="Мова",
        ru="Язык",
        en="Language",
        content_type=BotTemplateContentType.BUTTON,
    ),
)


SYSTEM_TEMPLATE_DEFINITION_BY_KEY = {
    definition.key: definition for definition in SYSTEM_TEMPLATE_DEFINITIONS
}

# Adapter label names that map to system-only `common.*` registry keys.
COMMON_LABEL_KEYS = {
    "back": "common.back",
    "previous": "common.previous",
    "next": "common.next",
    "cancel": "common.cancel",
    "confirm": "common.confirm",
    "done": "common.done",
    "clear": "common.clear",
    "book": "common.book",
    "my_appointments": "common.my_appointments",
    "contact_master": "common.contact_master",
}


def system_text(key: str, language: str) -> str:
    """Return a system-only registry text without a database round trip.

    System-only keys cannot be overridden by partners, so the code registry is
    authoritative for them. Unknown languages fall back to Ukrainian.
    """

    definition = SYSTEM_TEMPLATE_DEFINITION_BY_KEY[key]
    if definition.editable:
        raise ValueError(f"{key} is partner-editable; render it with render_content_template.")
    return definition.translations.get(language) or definition.translations["uk"]


def common_label(name: str, language: str) -> str | None:
    """Return the `common.*` text for an adapter label name, or None if it is not common."""

    key = COMMON_LABEL_KEYS.get(name)
    if key is None:
        return None
    return system_text(key, language)
