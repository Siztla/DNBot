from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.domain.models import Company


class Act(CallbackData, prefix="n"):
    a: str
    i: int = 0
    c: int = 0


def review_kb(document_id: int, can_add_company: bool) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="Подтвердить документ", callback_data=Act(a="ok", i=document_id))
    builder.button(text="Изменить юридическое лицо", callback_data=Act(a="ent", i=document_id))
    builder.button(text="Изменить дату оплаты", callback_data=Act(a="date", i=document_id))
    if can_add_company:
        builder.button(text="Добавить новое юридическое лицо", callback_data=Act(a="add", i=document_id))
    builder.button(text="Отклонить документ", callback_data=Act(a="no", i=document_id))
    builder.button(text="Отметить как оплаченный", callback_data=Act(a="paid", i=document_id))
    builder.button(text="Посмотреть оригинал", callback_data=Act(a="file", i=document_id))
    builder.adjust(1)
    return builder.as_markup()


def companies_kb(document_id: int, companies: list[Company]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for company in companies:
        if not company.active:
            continue
        label = company.name[:40]
        builder.button(text=label, callback_data=Act(a="co", i=document_id, c=company.id))
    builder.button(text="Отмена", callback_data=Act(a="back", i=document_id))
    builder.adjust(1)
    return builder.as_markup()


def cancel_kb(document_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="Отмена", callback_data=Act(a="back", i=document_id))
    return builder.as_markup()


def skip_kpp_kb(document_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="Без КПП", callback_data=Act(a="nokpp", i=document_id))
    builder.button(text="Отмена", callback_data=Act(a="back", i=document_id))
    builder.adjust(1)
    return builder.as_markup()
