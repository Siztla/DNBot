from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import date, datetime

from app.appscript import push_payment
from app.ai.heuristic import extract_heuristic
from app.ai.llm import try_llm
from app.domain.calendar import shift_days
from app.domain.suppliers import match_supplier
from app.domain.duplicates import same_payment
from app.domain.grounding import apply_threshold, ground
from app.domain.models import (
    DOC_BILL,
    DOC_DELIVERY,
    ST_DUP,
    ST_PAY,
    ST_REVIEW,
    ST_SYNC,
    Document,
    Extracted,
    Incoming,
    Plan,
)
from app.domain.money import format_money
from app.storage.errors import DirectoryUnavailable

logger = logging.getLogger(__name__)

REASONS = {
    "no_inn": "ИНН плательщика не распознан",
    "invalid_inn": "ИНН плательщика не проходит контрольную сумму",
    "not_found": "юридического лица нет в утверждённой базе",
    "ambiguous": "в базе несколько записей с этим ИНН",
    "kpp_mismatch": "КПП не совпал с базой, автоматически не назначаю",
    "name_mismatch": "название не совпало с базой, автоматически не назначаю",
    "inactive": "юридическое лицо в базе неактивно",
    "bad_directory": "в базе запись с некорректным ИНН",
    "no_amount": "сумма не распознана",
    "no_number": "номер документа не распознан",
    "no_date": "дата документа не распознана",
    "no_supplier_inn": "ИНН поставщика не распознан",
    "no_supplier": "поставщик не распознан, отсрочку посчитать нельзя",
    "supplier_not_found": "поставщика нет в платёжном календаре, отсрочка неизвестна",
    "supplier_no_terms": "у поставщика в календаре не указана отсрочка",
    "supplier_schedule": "у поставщика постоянный платёж, не отсрочка в днях",
    "type_unknown": "тип документа не распознан",
    "type_manual": "этот тип не ставится в план без решения руководителя",
    "due_conflict": "срок в документе отличается от отсрочки поставщика",
    "directory_unavailable": "справочник поставщиков недоступен",
    "duplicate": "возможный дубликат, второй платёж не создан",
}


class Outcome:
    def __init__(self, document: Document, notify_manager: bool, chat_text: str, manager_text: str = "") -> None:
        self.document = document
        self.notify_manager = notify_manager
        self.chat_text = chat_text
        self.manager_text = manager_text


class Pipeline:
    def __init__(self, ledger, timezone: str, llm: dict | None = None) -> None:
        self.ledger = ledger
        self.timezone = timezone
        self.llm = llm or {}

    async def handle(self, incoming: Incoming, ocr_text: str) -> Outcome:
        previous = await self.ledger.by_message(incoming.chat_id, incoming.message_id)
        if previous:
            return Outcome(previous, False, "Этот документ уже обработан.", "")

        settings = await self.ledger.settings()
        extracted = await self._extract(ocr_text)
        extracted = ground(extracted, ocr_text)
        extracted = apply_threshold(extracted, settings.confidence_threshold)
        file_hash = _hash_file(incoming.local_path)
        document_id = await self.ledger.allocate_id()
        document = Document(
            id=document_id,
            received_at=incoming.received_at,
            employee_name=incoming.employee_name,
            user_id=incoming.user_id,
            chat_id=incoming.chat_id,
            message_id=incoming.message_id,
            file_name=incoming.file_name,
            file_hash=file_hash,
            local_path=incoming.local_path,
            drive_url=incoming.drive_url,
            extracted=extracted,
            company_id=None,
            company_name=None,
            pay_date=None,
            status=ST_REVIEW,
            review_reason=None,
            comment=incoming.caption.strip(),
        )

        try:
            suppliers = await self.ledger.suppliers()
            directory_ok = True
        except DirectoryUnavailable:
            suppliers = []
            directory_ok = False

        duplicate = await self._duplicate(document, extracted)
        if duplicate:
            document.status = ST_DUP
            document.review_reason = "duplicate"
            document.comment = _join(document.comment, f"Совпадение с документом #{duplicate.id}")
            await self._persist(document, plan=None, review=True, actor=incoming.employee_name, action="дубликат")
            text = (
                f"Документ #{document.id} похож на уже учтённый #{duplicate.id}. "
                "Второй платёж не создан, руководителю отправлено сравнение."
            )
            return Outcome(document, True, text, _manager_card(document, duplicate))

        reason, supplier, pay_date = self._decide(document, suppliers, directory_ok)
        if supplier and reason is None:
            document.company_id = supplier.id
            document.company_name = supplier.name
            document.pay_date = pay_date
            document.comment = _join(document.comment, _deferral_note(supplier))
            document.status = ST_PAY
            plan = _plan(document)
            await self._persist(document, plan, review=False, actor="DNBot", action="в план")
            when = pay_date.strftime("%d.%m.%Y") if pay_date else "дата не рассчитана"
            sheet_note = ""
            if pay_date is not None:
                synced, sheet_note = await asyncio.to_thread(
                    push_payment, pay_date, supplier.name, document.extracted.amount
                )
                if synced:
                    document.sheet_synced = True
                    await self.ledger.save_document(document)
            text = (
                f"Документ #{document.id} добавлен в план. "
                f"{supplier.name}, {format_money(document.extracted.amount)}, "
                f"отсрочка {supplier.terms or 'не указана'}, оплата {when}."
            )
            if sheet_note:
                text = f"{text}\n{sheet_note}"
            return Outcome(document, False, text, "")

        document.review_reason = reason
        document.status = ST_REVIEW
        if supplier and reason == "due_conflict":
            document.company_id = supplier.id
            document.company_name = supplier.name
            document.pay_date = pay_date
            document.comment = _join(document.comment, _deferral_note(supplier))
        await self._persist(document, plan=None, review=True, actor=incoming.employee_name, action="на проверку")
        reason_text = REASONS.get(reason or "", reason or "нужна проверка")
        chat = f"Документ #{document.id} отправлен руководителю: {reason_text}."
        return Outcome(document, True, chat, _manager_card(document, None))

    async def _extract(self, text: str) -> Extracted:
        llm_result = await try_llm(
            text,
            self.llm.get("api_key", ""),
            self.llm.get("base_url", ""),
            self.llm.get("model", ""),
        )
        if llm_result is not None:
            return llm_result
        return extract_heuristic(text)

    async def _duplicate(self, document: Document, extracted: Extracted) -> Document | None:
        for existing in await self.ledger.list_documents():
            if existing.id == document.id or existing.status == ST_DUP:
                continue
            if same_payment(existing, extracted, document.file_hash, extracted.payer_inn):
                return existing
        return None

    def _decide(
        self,
        document: Document,
        suppliers: list,
        directory_ok: bool,
    ) -> tuple[str | None, object | None, date | None]:
        extracted = document.extracted
        if not directory_ok:
            return "directory_unavailable", None, None
        if extracted.doc_type not in {DOC_DELIVERY, DOC_BILL}:
            return "type_unknown" if not extracted.doc_type else "type_manual", None, None
        if extracted.amount is None:
            return "no_amount", None, None
        if not extracted.number:
            return "no_number", None, None
        if extracted.doc_date is None:
            return "no_date", None, None
        supplier = match_supplier(suppliers, extracted.supplier_name)
        if supplier is None:
            return "no_supplier" if not extracted.supplier_name else "supplier_not_found", None, None
        if supplier.schedule != "days" or supplier.days is None:
            reason = "supplier_schedule" if supplier.schedule in {"monthly", "fixed_day"} else "supplier_no_terms"
            return reason, supplier, None
        pay_date = shift_days(extracted.doc_date, supplier.days)
        if extracted.due_date and extracted.due_date != pay_date:
            return "due_conflict", supplier, pay_date
        return None, supplier, pay_date

    async def _persist(self, document: Document, plan: Plan | None, review: bool, actor: str, action: str) -> None:
        try:
            await self.ledger.save_document(document)
            if plan:
                await self.ledger.save_plan(plan)
            if review:
                await self.ledger.add_review(document.id, document.review_reason or "", _summary(document))
            else:
                await self.ledger.close_review(document.id)
            await self.ledger.add_journal(actor, action, f"документ {document.id}", document.review_reason or document.status)
        except Exception:
            logger.exception("Не удалось записать документ %s", document.id)
            document.status = ST_SYNC
            document.sheet_synced = False
            await self.ledger.save_document(document, remote=False)


def _hash_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _plan(document: Document) -> Plan:
    extracted = document.extracted
    comment = document.comment
    if extracted.doc_type == DOC_BILL and extracted.due_date:
        comment = _join(comment, f"Срок в документе: {extracted.due_date.strftime('%d.%m.%Y')}")
    return Plan(
        document_id=document.id,
        pay_date=document.pay_date,
        company_name=document.company_name or "",
        supplier_name=extracted.supplier_name or "",
        doc_type=extracted.doc_type or "",
        number=extracted.number or "",
        amount=extracted.amount,
        currency=extracted.currency,
        status=ST_PAY,
        comment=comment,
    )


def _deferral_note(supplier) -> str:
    note = f"Отсрочка: {supplier.terms or 'не указана'}"
    if supplier.limit_rub:
        note += f", лимит {supplier.limit_rub}"
    if supplier.fixed_day:
        note += f", платёж {supplier.fixed_day} числа"
    return note


def _join(*parts: str) -> str:
    return "\n".join(part for part in parts if part)


def _summary(document: Document) -> str:
    extracted = document.extracted
    return (
        f"тип={extracted.doc_type or '—'}\n"
        f"поставщик={extracted.supplier_name or '—'} ИНН={extracted.supplier_inn or '—'}\n"
        f"плательщик={extracted.payer_name or '—'} ИНН={extracted.payer_inn or '—'}\n"
        f"номер={extracted.number or '—'} дата={_date(extracted.doc_date)}\n"
        f"сумма={format_money(extracted.amount)} {extracted.currency or ''}\n"
        f"ндс={format_money(extracted.vat) if extracted.vat is not None else '—'}"
    )


def _date(value: date | None) -> str:
    return value.strftime("%d.%m.%Y") if value else "—"


def _manager_card(document: Document, duplicate: Document | None) -> str:
    reason = REASONS.get(document.review_reason or "", document.review_reason or "")
    lines = [f"Документ #{document.id}", reason, _summary(document)]
    if document.drive_url:
        lines.append(f"Оригинал: {document.drive_url}")
    else:
        lines.append(f"Файл: {document.file_name}")
    if document.pay_date:
        lines.append(f"Расчётная дата оплаты: {document.pay_date.strftime('%d.%m.%Y')}")
    if duplicate:
        lines.append(f"Уже учтён документ #{duplicate.id}, файл {duplicate.file_name}")
        if duplicate.drive_url:
            lines.append(f"Первый оригинал: {duplicate.drive_url}")
    if document.review_reason == "supplier_not_found":
        lines.append(
            "Поставщика нет в платёжном календаре, поэтому отсрочку бот не считает.\n"
            f"Название: {document.extracted.supplier_name or 'не распознано'}."
        )
    return "\n".join(lines)


