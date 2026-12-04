import asyncio
import logging
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, ErrorEvent

import config
from app.domain.calendar import as_timezone, today_in
from app.domain.models import ST_DUP
from app.domain.reports import build_report
from app.pipeline import Pipeline
from app.storage.errors import DirectoryUnavailable
from app.storage.service import ServiceLedger
from app.storage.sqlite_store import SqliteStore
from app.telegram.callbacks import router as callback_router
from app.telegram.commands import router as command_router
from app.telegram.documents import router as document_router
from app.telegram.render import esc

logger = logging.getLogger(__name__)


def build_ledger() -> tuple[ServiceLedger, object | None]:
    store = SqliteStore(config.DB_PATH, config.TIMEZONE)
    books = None
    if config.sheets_configured():
        from app.storage.google_api import GoogleBooks

        books = GoogleBooks(config.GOOGLE_SA_FILE, config.SHEET_ID, config.DRIVE_FOLDER_ID, config.TIMEZONE)
        try:
            books.ensure()
            logger.info("Google Таблица подключена")
        except Exception:
            logger.exception("Не удалось подготовить листы Google Таблицы")
    else:
        logger.info("Справочник и план хранятся в базе бота, Google не используется")
    if not config.drive_configured():
        logger.info("Оригиналы документов хранятся в %s", config.INBOX_DIR)
    if not config.LLM_API_KEY:
        logger.info("ИИ-ключ не задан: реквизиты читает консервативный разбор, поля без подписи остаются пустыми")
    return ServiceLedger(store, books), books


async def _daily(bot: Bot, ledger: ServiceLedger) -> None:
    sent_on = None
    zone = ZoneInfo(config.TIMEZONE)
    while True:
        now = datetime.now(zone)
        if now.hour == config.REPORT_HOUR and sent_on != now.date():
            sent_on = now.date()
            await _send_daily(bot, ledger)
            _backup()
        await asyncio.sleep(30)


async def _send_daily(bot: Bot, ledger: ServiceLedger) -> None:
    try:
        plans = await ledger.list_plans()
        reviews = await ledger.open_reviews()
    except DirectoryUnavailable as exc:
        text = f"Ежедневная сводка не собрана: Google Таблица недоступна.\n{exc}"
    else:
        day = today_in(config.TIMEZONE)
        received = [
            document
            for document in await ledger.list_documents()
            if document.status != ST_DUP and as_timezone(document.received_at, config.TIMEZONE).date() == day
        ]
        text = build_report(today=day, received_today=received, plans=plans, open_reviews=len(reviews))
    for manager_id in config.MANAGER_IDS:
        try:
            await bot.send_message(manager_id, esc(text)[:4000])
        except Exception:
            logger.exception("Сводка не доставлена руководителю %s", manager_id)


def _backup() -> None:
    source = Path(config.DB_PATH)
    if not source.exists():
        return
    folder = source.parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    target = folder / f"dnbot-{stamp}.sqlite"
    if not target.exists():
        shutil.copy2(source, target)


async def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not config.BOT_TOKEN:
        logging.error("BOT_TOKEN не задан. Заполните DNBot/.env по образцу .env.example.")
        return 1
    if not config.MANAGER_IDS:
        logging.error("MANAGER_IDS пуст. Без руководителя бот некому отдаёт спорные документы.")
        return 1
    logging.info("DNBot, токен %s", config.masked_token())
    ledger, books = build_ledger()
    pipeline = Pipeline(
        ledger,
        config.TIMEZONE,
        {"api_key": config.LLM_API_KEY, "base_url": config.LLM_BASE_URL, "model": config.LLM_MODEL},
    )
    bot = Bot(token=config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    try:
        try:
            me = await bot.get_me()
        except TelegramUnauthorizedError:
            logging.error("Telegram отклонил токен %s", config.masked_token())
            await asyncio.sleep(30)
            return 1
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="Запуск"),
                BotCommand(command="today", description="Платежи на сегодня"),
                BotCommand(command="tomorrow", description="Платежи на завтра"),
                BotCommand(command="week", description="Платежи на неделю"),
                BotCommand(command="month", description="Платежи на месяц"),
                BotCommand(command="overdue", description="Просроченные"),
                BotCommand(command="report", description="Сводка"),
                BotCommand(command="check", description="Документы на проверке"),
                BotCommand(command="companies", description="Поставщики и отсрочки"),
                BotCommand(command="monthly", description="Постоянный месячный платёж"),
                BotCommand(command="help", description="Помощь"),
            ]
        )
        dispatcher = Dispatcher(storage=MemoryStorage())
        dispatcher["ledger"] = ledger
        dispatcher["pipeline"] = pipeline
        dispatcher["books"] = books

        @dispatcher.error()
        async def on_error(event: ErrorEvent) -> None:
            logger.exception("Ошибка обработки обновления: %s", event.exception)

        dispatcher.include_router(command_router)
        dispatcher.include_router(callback_router)
        dispatcher.include_router(document_router)
        asyncio.create_task(_daily(bot, ledger))
        logging.info("DNBot запущен: @%s", me.username)
        await bot.delete_webhook(drop_pending_updates=False)
        await dispatcher.start_polling(bot)
        return 0
    finally:
        await bot.session.close()
