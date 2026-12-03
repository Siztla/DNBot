"""Решения руководителя. Справочник и план меняются только отсюда."""

from __future__ import annotations

import asyncio
from datetime import date, datetime

from app.appscript import push_payment
from app.domain.calendar import as_timezone, nearest_payment_day, shift_days
from app.domain.inn import is_valid_inn, is_valid_kpp
from app.domain.models import ST_PAID, ST_PAY, ST_REJECT, Company, Document, Plan
from app.pipeline import _plan


async def confirm_document(ledger, document_id: int, actor: str, timezone: str) -> str:
    document = await ledger.by_id(document_id)
    if document is None:
        return "Документ не найден."
    if document.pay_date is None:
        settings = await ledger.settings()
        company = next((item for item in await ledger.companies() if item.id == document.company_id), None)
        document.pay_date = suggest_pay_date(
            document,
            timezone,
            settings.payment_weekdays,
            company.payment_days if company else None,
        )
    if document.pay_date is None:
        return "Нет даты оплаты. Укажите её вручную."
    document.status = ST_PAY
    document.review_reason = None
    await ledger.save_document(document)
    await ledger.save_plan(_plan(document))
    await ledger.close_review(document.id)
    await ledger.add_journal(actor, "подтверждение", f"документ {document.id}", document.pay_date.isoformat())
    text = f"Документ #{document.id} включён в план на {document.pay_date.strftime('%d.%m.%Y')}."
    if document.sheet_synced:
        return text
    synced, note = await asyncio.to_thread(
        push_payment,
        document.pay_date,
        document.company_name or document.extracted.supplier_name or "",
        document.extracted.amount,
    )
    if synced:
        document.sheet_synced = True
        await ledger.save_document(document)
    return f"{text}\n{note}"


async def assign_company(ledger, document_id: int, company_id: int, actor: str, timezone: str) -> str:
    document = await ledger.by_id(document_id)
    if document is None:
        return "Документ не найден."
    company = next((item for item in await ledger.companies() if item.id == company_id and item.active), None)
    if company is None:
        return "Этого юридического лица нет среди активных записей базы."
    document.company_id = company.id
    document.company_name = company.name
    if document.pay_date is None:
        settings = await ledger.settings()
        document.pay_date = suggest_pay_date(document, timezone, settings.payment_weekdays, company.payment_days)
    await ledger.save_document(document)
    await ledger.add_journal(actor, "назначение юрлица", f"документ {document.id}", company.inn)
    return (
        f"Для документа #{document.id} выбрано {company.name}. "
        "В план оно попадёт после кнопки «Подтвердить документ»."
    )


async def set_pay_date(ledger, document_id: int, pay_date: date, actor: str) -> str:
    document = await ledger.by_id(document_id)
    if document is None:
        return "Документ не найден."
    document.pay_date = pay_date
    await ledger.save_document(document)
    for plan in await ledger.list_plans():
        if plan.document_id == document.id:
            plan.pay_date = pay_date
            await ledger.save_plan(plan)
            break
    await ledger.add_journal(actor, "изменение даты", f"документ {document.id}", pay_date.isoformat())
    return f"Дата оплаты документа #{document.id}: {pay_date.strftime('%d.%m.%Y')}."


async def reject_document(ledger, document_id: int, actor: str) -> str:
    document = await ledger.by_id(document_id)
    if document is None:
        return "Документ не найден."
    document.status = ST_REJECT
    await ledger.save_document(document)
    for plan in await ledger.list_plans():
        if plan.document_id == document.id:
            plan.status = ST_REJECT
            await ledger.save_plan(plan)
    await ledger.close_review(document.id)
    await ledger.add_journal(actor, "отклонение", f"документ {document.id}", "")
    return f"Документ #{document.id} отклонён и в план не входит."


async def mark_paid(ledger, document_id: int, actor: str) -> str:
    document = await ledger.by_id(document_id)
    if document is None:
        return "Документ не найден."
    found = False
    for plan in await ledger.list_plans():
        if plan.document_id == document.id:
            plan.status = ST_PAID
            await ledger.save_plan(plan)
            found = True
    if not found:
        return "В плане этого платежа нет. Отметка «оплачен» не ставится."
    document.status = ST_PAID
    await ledger.save_document(document)
    await ledger.add_journal(actor, "статус оплачен", f"документ {document.id}", "учётная отметка, не банковский перевод")
    return f"Платёж #{document.id} отмечен как оплаченный. Деньги бот не отправляет."


async def add_company(
    ledger,
    document_id: int | None,
    name: str,
    inn: str,
    kpp: str,
    days: int,
    actor: str,
    timezone: str,
) -> str:
    if not name.strip():
        raise ValueError("нужно полное название")
    if not is_valid_inn(inn):
        raise ValueError("ИНН не проходит контрольную сумму")
    if kpp and not is_valid_kpp(kpp):
        raise ValueError("КПП должен содержать 9 цифр")
    if days < 0 or days > 365:
        raise ValueError("срок оплаты указывается в днях от 0 до 365")
    company = Company(
        id=0,
        name=name.strip(),
        inn=inn,
        kpp=kpp,
        payment_days=days,
        active=True,
        added_at=datetime.now().strftime("%d.%m.%Y"),
        confirmed_by=actor,
    )
    saved = await ledger.add_company(company)
    await ledger.add_journal(actor, "новое юрлицо", saved.inn, saved.name)
    if document_id:
        await assign_company(ledger, document_id, saved.id, actor, timezone)
    return f"{saved.name} добавлено в базу. ИНН {saved.inn}, срок {saved.payment_days} дн."


def suggest_pay_date(document: Document, timezone: str, weekdays: set[int], payment_days: int | None):
    extracted = document.extracted
    if extracted.doc_type == "Накладная" and extracted.doc_date is not None and payment_days is not None:
        return shift_days(extracted.doc_date, payment_days)
    if extracted.doc_type == "Счёт на оплату":
        return nearest_payment_day(as_timezone(datetime.now(), timezone).date(), weekdays)
    return None
