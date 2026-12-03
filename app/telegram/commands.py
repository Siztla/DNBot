import asyncio
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import FSInputFile, Message

import config
from app.appscript import push_payment
from app.domain.calendar import as_timezone, next_month_day, today_in
from app.domain.models import DOC_OTHER, ST_DUP, ST_PAY, Document, Extracted, Plan
from app.domain.money import format_money, parse_money
from app.domain.reports import build_report, filter_plans
from app.domain.suppliers import match_supplier
from app.storage.errors import DirectoryUnavailable
from app.telegram.access import is_manager, is_staff
from app.telegram.render import esc, plan_lines

router = Router(name="dn-commands")

HELP = (
    "<b>DNBot</b> ставит суммы накладных на день оплаты по отсрочке поставщика "
    "и принимает постоянные месячные траты.\n"
    "Бот не подключается к банку и не отправляет деньги.\n\n"
    "Накладную или счёт пришлите файлом PDF, JPG, JPEG или PNG.\n"
    "Постоянный платёж, например интернет: <code>/monthly 3500 5 Москомнет</code>\n\n"
    "/today — платежи на сегодня\n"
    "/tomorrow — на завтра\n"
    "/week — на 7 дней\n"
    "/month — на 30 дней\n"
    "/overdue — просроченные\n"
    "/report — сводка\n"
    "/check — документы на проверке\n"
    "/companies — поставщики и отсрочки\n"
    "/monthly — постоянный платёж: сумма, день месяца, название\n"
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


def _monthly_parts(raw: str) -> tuple[str, int, str] | None:
    parts = (raw or "").split()
    if len(parts) < 2:
        return None
    amount = parse_money(parts[0])
    if amount is None:
        return None
    if parts[1].isdigit() and 1 <= int(parts[1]) <= 31 and len(parts) >= 3:
        return str(amount), int(parts[1]), " ".join(parts[2:]).strip()
    return str(amount), 0, " ".join(parts[1:]).strip()


@router.message(Command("monthly"))
async def monthly(message: Message, command: CommandObject, ledger) -> None:
    if not message.from_user or not is_manager(message.from_user.id):
        await message.answer("Постоянные траты добавляет руководитель.")
        return
    parsed = _monthly_parts(command.args or "")
    if parsed is None:
        await message.answer("Формат: <code>/monthly 3500 5 Москомнет</code>")
        return
    amount_text, day_num, title = parsed
    if not title:
        await message.answer("Нужно название: <code>/monthly 3500 5 Москомнет</code>")
        return
    try:
        suppliers = await ledger.suppliers()
    except DirectoryUnavailable as exc:
        await message.answer(f"Справочник поставщиков сейчас недоступен.\n{esc(exc)}")
        return
    supplier = match_supplier(suppliers, title)
    if day_num == 0:
        day_num = supplier.fixed_day if supplier and supplier.fixed_day else 0
    if not day_num:
        await message.answer("У этого платежа нет числа. Напишите его: <code>/monthly 3500 5 Москомнет</code>")
        return
    pay_date = next_month_day(today_in(config.TIMEZONE), day_num)
    name = supplier.name if supplier else title
    now = datetime.now(ZoneInfo(config.TIMEZONE))
    document_id = await ledger.allocate_id()
    document = Document(
        id=document_id,
        received_at=now,
        employee_name=_actor(message),
        user_id=message.from_user.id,
        chat_id=message.chat.id,
        message_id=message.message_id,
        file_name="ежемесячный платёж",
        file_hash=f"monthly-{message.chat.id}-{message.message_id}",
        local_path="",
        drive_url=None,
        extracted=Extracted(
            doc_type=DOC_OTHER,
            supplier_name=name,
            number=f"месяц-{pay_date.strftime('%m.%Y')}",
            doc_date=pay_date,
            amount=parse_money(amount_text),
            currency="RUB",
        ),
        company_id=supplier.id if supplier else None,
        company_name=name,
        pay_date=pay_date,
        status=ST_PAY,
        review_reason=None,
        comment="Постоянный месячный платёж",
        sheet_synced=False,
    )
    plan = Plan(
        document_id=document_id,
        pay_date=pay_date,
        company_name=name,
        supplier_name=name,
        doc_type="Ежемесячный платёж",
        number=document.extracted.number or "",
        amount=document.extracted.amount,
        currency="RUB",
        status=ST_PAY,
        comment=document.comment,
    )
    await ledger.save_document(document)
    await ledger.save_plan(plan)
    await ledger.add_journal(_actor(message), "ежемесячный платёж", name, f"{format_money(plan.amount)} на {pay_date.strftime('%d.%m.%Y')}")
    synced, note = await asyncio.to_thread(push_payment, pay_date, name, plan.amount)
    if synced:
        document.sheet_synced = True
        await ledger.save_document(document)
    await message.answer(
        f"{esc(name)}: {esc(format_money(plan.amount))} ₽ поставлено на {pay_date.strftime('%d.%m.%Y')}.\n{esc(note)}"
    )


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
