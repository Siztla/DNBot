import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message

import config
from app.actions import add_company, assign_company, confirm_document, mark_paid, reject_document, set_pay_date
from app.domain.calendar import parse_user_date
from app.storage.errors import DirectoryUnavailable
from app.telegram.access import is_manager
from app.telegram.keyboards import Act, cancel_kb, companies_kb, review_kb, skip_kpp_kb
from app.telegram.render import esc
from app.telegram.states import CompanyForm, DateForm

logger = logging.getLogger(__name__)
router = Router(name="dn-callbacks")


def _actor(user) -> str:
    return f"{user.full_name} ({user.id})"


async def _guard(callback: CallbackQuery) -> bool:
    user = callback.from_user
    if user is None or not is_manager(user.id):
        await callback.answer("Это решение доступно только руководителю.", show_alert=True)
        return False
    return True


@router.callback_query(Act.filter(F.a == "ok"))
async def confirm(callback: CallbackQuery, callback_data: Act, ledger) -> None:
    if not await _guard(callback):
        return
    text = await confirm_document(ledger, callback_data.i, _actor(callback.from_user), config.TIMEZONE)
    await callback.message.answer(esc(text))
    await callback.answer()


@router.callback_query(Act.filter(F.a == "no"))
async def reject(callback: CallbackQuery, callback_data: Act, ledger) -> None:
    if not await _guard(callback):
        return
    text = await reject_document(ledger, callback_data.i, _actor(callback.from_user))
    await callback.message.answer(esc(text))
    await callback.answer()


@router.callback_query(Act.filter(F.a == "paid"))
async def paid(callback: CallbackQuery, callback_data: Act, ledger) -> None:
    if not await _guard(callback):
        return
    text = await mark_paid(ledger, callback_data.i, _actor(callback.from_user))
    await callback.message.answer(esc(text))
    await callback.answer()


@router.callback_query(Act.filter(F.a == "file"))
async def original(callback: CallbackQuery, callback_data: Act, ledger) -> None:
    if not await _guard(callback):
        return
    document = await ledger.by_id(callback_data.i)
    if document is None:
        await callback.answer("Документ не найден", show_alert=True)
        return
    try:
        await callback.message.answer_document(FSInputFile(document.local_path), caption=f"Оригинал #{document.id}")
    except Exception:
        logger.exception("Оригинал %s не отправлен", document.local_path)
        link = document.drive_url or "локальный файл недоступен"
        await callback.message.answer(f"Не удалось приложить файл. {esc(link)}")
    await callback.answer()


@router.callback_query(Act.filter(F.a == "ent"))
async def choose_company(callback: CallbackQuery, callback_data: Act, ledger) -> None:
    if not await _guard(callback):
        return
    try:
        companies = [item for item in await ledger.companies() if item.active]
    except DirectoryUnavailable as exc:
        await callback.answer("Справочник недоступен", show_alert=True)
        await callback.message.answer(esc(str(exc)))
        return
    if not companies:
        await callback.answer("В базе нет активных юрлиц", show_alert=True)
        return
    await callback.message.answer("Выберите юридическое лицо из утверждённой базы.", reply_markup=companies_kb(callback_data.i, companies))
    await callback.answer()


@router.callback_query(Act.filter(F.a == "co"))
async def set_company(callback: CallbackQuery, callback_data: Act, ledger) -> None:
    if not await _guard(callback):
        return
    try:
        text = await assign_company(ledger, callback_data.i, callback_data.c, _actor(callback.from_user), config.TIMEZONE)
    except DirectoryUnavailable as exc:
        await callback.answer("Справочник недоступен", show_alert=True)
        await callback.message.answer(esc(str(exc)))
        return
    await callback.message.answer(esc(text), reply_markup=review_kb(callback_data.i, False))
    await callback.answer()


@router.callback_query(Act.filter(F.a == "date"))
async def ask_date(callback: CallbackQuery, callback_data: Act, state: FSMContext) -> None:
    if not await _guard(callback):
        return
    await state.set_state(DateForm.day)
    await state.update_data(document_id=callback_data.i)
    await callback.message.answer("Новая дата оплаты в формате 24.11.2026.", reply_markup=cancel_kb(callback_data.i))
    await callback.answer()


@router.message(DateForm.day)
async def save_date(message: Message, state: FSMContext, ledger) -> None:
    if message.from_user is None or not is_manager(message.from_user.id):
        return
    parsed = parse_user_date(message.text or "")
    if parsed is None:
        await message.answer("Дата нужна в виде 24.11.2026.")
        return
    data = await state.get_data()
    text = await set_pay_date(ledger, data["document_id"], parsed, _actor(message.from_user))
    await state.clear()
    await message.answer(esc(text))


@router.callback_query(Act.filter(F.a == "add"))
async def ask_company(callback: CallbackQuery, callback_data: Act, state: FSMContext) -> None:
    if not await _guard(callback):
        return
    await state.set_state(CompanyForm.name)
    await state.update_data(document_id=callback_data.i)
    await callback.message.answer("Полное название юридического лица.", reply_markup=cancel_kb(callback_data.i))
    await callback.answer()


@router.message(CompanyForm.name)
async def company_name(message: Message, state: FSMContext) -> None:
    if message.from_user is None or not is_manager(message.from_user.id):
        return
    name = (message.text or "").strip()
    if not name:
        await message.answer("Нужно название.")
        return
    await state.update_data(name=name)
    await state.set_state(CompanyForm.inn)
    await message.answer("ИНН. Контрольная сумма проверяется, случайный номер не запишется.")


@router.message(CompanyForm.inn)
async def company_inn(message: Message, state: FSMContext) -> None:
    if message.from_user is None or not is_manager(message.from_user.id):
        return
    inn = (message.text or "").strip()
    data = await state.get_data()
    await state.update_data(inn=inn)
    await state.set_state(CompanyForm.kpp)
    await message.answer("КПП из 9 цифр или кнопка «Без КПП».", reply_markup=skip_kpp_kb(data["document_id"]))


@router.callback_query(Act.filter(F.a == "nokpp"), CompanyForm.kpp)
async def skip_kpp(callback: CallbackQuery, state: FSMContext) -> None:
    if not await _guard(callback):
        return
    await state.update_data(kpp="")
    await state.set_state(CompanyForm.days)
    await callback.message.answer("Срок оплаты в днях от даты накладной. Для счетов бот всё равно берёт ближайший платёжный день.")
    await callback.answer()


@router.message(CompanyForm.kpp)
async def company_kpp(message: Message, state: FSMContext) -> None:
    if message.from_user is None or not is_manager(message.from_user.id):
        return
    kpp = (message.text or "").strip()
    if kpp and (not kpp.isdigit() or len(kpp) != 9):
        await message.answer("КПП — это 9 цифр, либо нажмите «Без КПП».")
        return
    await state.update_data(kpp=kpp)
    await state.set_state(CompanyForm.days)
    await message.answer("Срок оплаты в днях, число от 0 до 365.")


@router.message(CompanyForm.days)
async def company_days(message: Message, state: FSMContext, ledger) -> None:
    if message.from_user is None or not is_manager(message.from_user.id):
        return
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("Нужно целое число дней.")
        return
    data = await state.get_data()
    try:
        text = await add_company(
            ledger,
            data.get("document_id"),
            data.get("name", ""),
            data.get("inn", ""),
            data.get("kpp", ""),
            int(raw),
            _actor(message.from_user),
            config.TIMEZONE,
        )
    except (ValueError, DirectoryUnavailable) as exc:
        await message.answer(esc(str(exc)))
        return
    await state.clear()
    document_id = data.get("document_id")
    markup = review_kb(document_id, False) if document_id else None
    await message.answer(esc(text), reply_markup=markup)


@router.callback_query(Act.filter(F.a == "back"))
async def cancel_form(callback: CallbackQuery, state: FSMContext) -> None:
    if not await _guard(callback):
        return
    await state.clear()
    await callback.message.answer("Ввод отменён. Решение по документу можно принять кнопками выше.")
    await callback.answer()
