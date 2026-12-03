import logging
import re
from datetime import timezone
from pathlib import Path

from aiogram import F, Router
from aiogram.types import Message

import config
from app.domain.calendar import as_timezone
from app.domain.models import Incoming
from app.ocr.reader import read_document
from app.telegram.access import is_manager, is_staff, work_chat
from app.telegram.keyboards import review_kb
from app.telegram.render import esc

logger = logging.getLogger(__name__)
router = Router(name="dn-documents")
_ALLOWED = {".pdf", ".jpg", ".jpeg", ".png"}


def _person(message: Message) -> str:
    user = message.from_user
    if user is None:
        return "неизвестно"
    return user.full_name or str(user.id)


@router.message(F.photo | F.document)
async def on_file(message: Message, ledger, pipeline, books) -> None:
    user = message.from_user
    if user is None or user.is_bot:
        return
    if not is_staff(user.id):
        await message.reply("Нет доступа к отправке документов.")
        return
    if not work_chat(message.chat.id, message.chat.type, user.id):
        await message.reply("Документ нужно отправить в рабочий чат.")
        return
    filename, file_id, suffix = _file_info(message)
    if suffix not in _ALLOWED:
        await message.reply("Принимаю PDF, JPG, JPEG и PNG.")
        return
    path = _destination(message, filename)
    telegram_file = await message.bot.get_file(file_id)
    await message.bot.download_file(telegram_file.file_path, path)
    drive_url = None
    if books is not None and config.DRIVE_FOLDER_ID:
        try:
            drive_url = await __import__("asyncio").to_thread(books.upload, str(path), path.name)
        except Exception:
            logger.exception("Не удалось загрузить оригинал в Drive")
    text = await __import__("asyncio").to_thread(read_document, str(path))
    incoming = Incoming(
        received_at=as_timezone(message.date.replace(tzinfo=timezone.utc), config.TIMEZONE),
        employee_name=_person(message),
        user_id=user.id,
        chat_id=message.chat.id,
        message_id=message.message_id,
        file_name=filename,
        local_path=str(path),
        caption=(message.caption or "").strip(),
        drive_url=drive_url,
    )
    try:
        outcome = await pipeline.handle(incoming, text)
    except Exception:
        logger.exception("Сбой обработки документа %s", message.message_id)
        await message.reply("Документ сохранился с ошибкой обработки. Руководитель увидит запись в журнале после повтора.")
        return
    if outcome.chat_text:
        await message.reply(esc(outcome.chat_text)[:4000])
    if outcome.notify_manager:
        await _notify_managers(message, outcome, str(path))


def _file_info(message: Message) -> tuple[str, str, str]:
    if message.document:
        name = message.document.file_name or "document"
        suffix = Path(name).suffix.lower()
        return name, message.document.file_id, suffix
    photo = message.photo[-1]
    return f"{photo.file_unique_id}.jpg", photo.file_id, ".jpg"


def _destination(message: Message, filename: str) -> Path:
    folder = Path(config.INBOX_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^0-9A-Za-zА-Яа-яЁё._-]+", "_", filename)[:80] or "file"
    return folder / f"{message.chat.id}_{message.message_id}_{safe}"


async def _notify_managers(message: Message, outcome, path: str) -> None:
    from aiogram.types import FSInputFile

    can_add = outcome.document.review_reason == "not_found"
    markup = review_kb(outcome.document.id, can_add)
    text = esc(outcome.manager_text)[:4000]
    for manager_id in config.MANAGER_IDS:
        try:
            await message.bot.send_message(manager_id, text, reply_markup=markup)
            await message.bot.send_document(manager_id, FSInputFile(path), caption=f"Оригинал документа #{outcome.document.id}")
        except Exception:
            logger.exception("Не удалось написать руководителю %s. Нужен /start в личном чате с ботом.", manager_id)


@router.message(F.text)
async def ignore_chat(message: Message) -> None:
    if message.text and message.text.startswith("/"):
        return
    if is_manager(message.from_user.id if message.from_user else 0):
        return
    return
