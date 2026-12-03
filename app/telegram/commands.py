import os
from datetime import timedelta

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import FSInputFile, Message

import config
from app.domain.calendar import as_timezone, today_in
from app.domain.models import ST_DUP
from app.domain.reports import build_report, filter_plans
from app.storage.errors import DirectoryUnavailable
from app.telegram.access import is_manager, is_staff
from app.telegram.render import esc, plan_lines

router = Router(name="dn-commands")

HELP = (
    "<b>DNBot</b> принимает накладные и счета из рабочего чата и собирает план платежей.\n"
    "Бот не подключается к банку и не отправляет деньги.\n\n"
    "Сотрудник отправляет PDF, JPG, JPEG или PNG в рабочий чат.\n"
    "Руководитель решает спорные документы и ведёт справочник юридических лиц.\n\n"
    "/today — платежи на сегодня\n"
    "/tomorrow — на завтра\n"
    "/week — на 7 дней\n"
    "/month — на 30 дней\n"
    "/overdue — просроченные\n"
    "/report — сводка\n"
    "/check — документы на проверке\n"
    "/companies — юридические лица\n"
    "/chatid — ID этого чата\n"
    "/backup — копия локальной базы\n"
    "/help — эта справка"
)


def _actor(message: Message) -> str:
    user = message.from_user
    name = user.full_name if user else "сотрудник"
    return f"{name} ({user.id if user else 0})"


@router.message(CommandStart())
@router.message(Command("help"))
async def start(message: Message) -> None:
    user = message.from_user
    if user is None:
        return
    if is_manager(user.id):
        await message.answer(HELP + "\n\nВам доступны решения по документам и справочник.")
        return
    if is_staff(user.id):
        await message.answer(
            "Пришлите накладную или счёт файлом PDF/JPG/PNG в рабочий чат. "
            "План платежей и справочник юридических лиц меняет только руководитель."
        )
        return
    await message.answer("Нет доступа к DNBot.")


@router.message(Command("chatid"))
async def chat_id(message: Message) -> None:
    if not message.from_user or not is_manager(message.from_user.id):
        return
    await message.answer(f"ID чата: <code>{message.chat.id}</code>")


@router.message(Command("backup"))
async def backup(message: Message) -> None:
    if not message.from_user or not is_manager(message.from_user.id):
        return
    if not os.path.exists(config.DB_PATH):
        await message.answer("Локальная база ещё не создана.")
        return
    await message.answer_document(FSInputFile(config.DB_PATH, filename="dnbot.sqlite"), caption="Копия локальной базы DNBot")


async def _plans_for(message: Message, ledger, start, end):
    if not message.from_user or not is_manager(message.from_user.id):
        await message.answer("Сводки доступны руководителю.")
        return
    try:
        plans = await ledger.list_plans()
    except DirectoryUnavailable as exc:
        await message.answer(f"План оплат читается из Google Таблицы. Сейчас она недоступна.\n{esc(exc)}")
        return
    today = today_in(config.TIMEZONE)
    chosen = filter_plans(plans, today=today, start=start, end=end)
    await message.answer(plan_lines(chosen))


@router.message(Command("today"))
async def today(message: Message, ledger) -> None:
    day = today_in(config.TIMEZONE)
    await _plans_for(message, ledger, day, day)


@router.message(Command("tomorrow"))
async def tomorrow(message: Message, ledger) -> None:
    day = today_in(config.TIMEZONE) + timedelta(days=1)
    await _plans_for(message, ledger, day, day)


@router.message(Command("week"))
async def week(message: Message, ledger) -> None:
    day = today_in(config.TIMEZONE)
    await _plans_for(message, ledger, day, day + timedelta(days=6))


@router.message(Command("month"))
async def month(message: Message, ledger) -> None:
    day = today_in(config.TIMEZONE)
    await _plans_for(message, ledger, day, day + timedelta(days=30))


@router.message(Command("overdue"))
async def overdue(message: Message, ledger) -> None:
    await _plans_for(message, ledger, today_in(config.TIMEZONE), None)


@router.message(Command("companies"))
async def companies(message: Message, ledger) -> None:
    if not message.from_user or not is_manager(message.from_user.id):
        await message.answer("Справочник доступен руководителю.")
        return
    try:
        suppliers = await ledger.suppliers()
    except DirectoryUnavailable as exc:
        await message.answer(f"Справочник поставщиков сейчас недоступен.\n{esc(exc)}")
        return
    if not suppliers:
        await message.answer("В базе нет поставщиков, отсрочку посчитать не из чего.")
        return
    lines = ["Поставщики и отсрочка из платёжного календаря:"]
    for item in suppliers:
        terms = item.terms or "отсрочка не указана"
        limit = f", лимит {item.limit_rub}" if item.limit_rub else ""
        lines.append(f"{esc(item.name)} — {esc(item.section)}. {esc(terms)}{limit}")
    await message.answer("\n".join(lines)[:4000])


@router.message(Command("check"))
async def check(message: Message, ledger) -> None:
    if not message.from_user or not is_manager(message.from_user.id):
        await message.answer("Очередь проверки доступна руководителю.")
        return
    try:
        items = await ledger.open_reviews()
    except DirectoryUnavailable as exc:
        await message.answer(f"Лист «На проверку» сейчас недоступен.\n{esc(exc)}")
        return
    if not items:
        await message.answer("Документов на проверке нет.")
        return
    lines = [f"#{item['document_id']}: {esc(item['reason'])}" for item in items]
    await message.answer("\n".join(lines)[:4000])


@router.message(Command("report"))
async def report(message: Message, ledger) -> None:
    if not message.from_user or not is_manager(message.from_user.id):
        await message.answer("Отчёт доступен руководителю.")
        return
    try:
        plans = await ledger.list_plans()
        reviews = await ledger.open_reviews()
    except DirectoryUnavailable as exc:
        await message.answer(f"Отчёт строится по Google Таблице. Сейчас она недоступна.\n{esc(exc)}")
        return
    day = today_in(config.TIMEZONE)
    received = []
    for document in await ledger.list_documents():
        if document.status == ST_DUP:
            continue
        if as_timezone(document.received_at, config.TIMEZONE).date() == day:
            received.append(document)
    await message.answer(esc(build_report(today=day, received_today=received, plans=plans, open_reviews=len(reviews))))
