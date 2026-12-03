from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from app.domain.models import CRITICAL_FIELDS, Extracted


def _compact(text: str) -> str:
    return (text or "").replace("\u00a0", "").replace(" ", "").lower().replace("ё", "е")


def _inn_in_text(inn: str, text: str) -> bool:
    return re.search(rf"(?<!\d){re.escape(inn)}(?!\d)", text or "") is not None


def _date_in_text(value: date, text: str) -> bool:
    variants = {
        value.strftime("%d.%m.%Y"),
        value.strftime("%d.%m.%y"),
        f"{value.day}.{value.month}.{value.year}",
        value.strftime("%Y-%m-%d"),
    }
    compact = _compact(text)
    return any(_compact(item) in compact for item in variants)


def _amount_in_text(value: Decimal, text: str) -> bool:
    whole, frac = f"{value:.2f}".split(".")
    compact = _compact(text).replace(".", ",").replace(" ", "")
    needle_comma = f"{whole},{frac}"
    needle_dot = f"{whole}.{frac}"
    plain = _compact(text)
    if needle_comma in compact or needle_dot in plain:
        return True
    if frac == "00":
        return re.search(rf"(?<!\d){re.escape(whole)}(?!\d)", plain) is not None
    return False


def _name_in_text(name: str, text: str) -> bool:
    words = [word for word in re.split(r"[^A-Za-zА-Яа-яЁё0-9]+", name.lower().replace("ё", "е")) if len(word) >= 4]
    if not words:
        return False
    haystack = (text or "").lower().replace("ё", "е")
    return all(word in haystack for word in words if word not in {"общество", "ограниченной", "ответственностью"})


def ground(extracted: Extracted, source_text: str) -> Extracted:
    """Убирает значения, которых нет в тексте документа. Недостающие поля остаются пустыми."""
    text = source_text or ""
    if extracted.supplier_inn and not _inn_in_text(extracted.supplier_inn, text):
        extracted.supplier_inn = None
        extracted.confidence["supplier_inn"] = 0
    if extracted.payer_inn and not _inn_in_text(extracted.payer_inn, text):
        extracted.payer_inn = None
        extracted.confidence["payer_inn"] = 0
    if extracted.supplier_kpp and extracted.supplier_kpp not in text:
        extracted.supplier_kpp = None
        extracted.confidence["supplier_kpp"] = 0
    if extracted.payer_kpp and extracted.payer_kpp not in text:
        extracted.payer_kpp = None
        extracted.confidence["payer_kpp"] = 0
    if extracted.doc_date and not _date_in_text(extracted.doc_date, text):
        extracted.doc_date = None
        extracted.confidence["doc_date"] = 0
    if extracted.due_date and not _date_in_text(extracted.due_date, text):
        extracted.due_date = None
        extracted.confidence["due_date"] = 0
    if extracted.amount is not None and not _amount_in_text(extracted.amount, text):
        extracted.amount = None
        extracted.confidence["amount"] = 0
    if extracted.vat is not None and not _amount_in_text(extracted.vat, text):
        extracted.vat = None
        extracted.confidence["vat"] = 0
    if extracted.number and extracted.number.lower() not in text.lower():
        extracted.number = None
        extracted.confidence["number"] = 0
    if extracted.supplier_name and not _name_in_text(extracted.supplier_name, text):
        extracted.supplier_name = None
        extracted.confidence["supplier_name"] = 0
    if extracted.payer_name and not _name_in_text(extracted.payer_name, text):
        extracted.payer_name = None
        extracted.confidence["payer_name"] = 0
    if extracted.currency and extracted.currency.lower() not in text.lower() and extracted.currency != "RUB":
        extracted.currency = None
        extracted.confidence["currency"] = 0
    if extracted.currency == "RUB":
        if not re.search(r"руб|₽|RUB", text, re.IGNORECASE):
            extracted.currency = None
            extracted.confidence["currency"] = 0
    if extracted.bank_details and _compact(extracted.bank_details)[:12] not in _compact(text):
        extracted.bank_details = None
        extracted.confidence["bank_details"] = 0
    return extracted


def apply_threshold(extracted: Extracted, threshold: float) -> Extracted:
    for name in extracted.field_names():
        confidence = extracted.confidence.get(name, 0.0)
        if confidence < threshold:
            setattr(extracted, name, None)
    for name in CRITICAL_FIELDS:
        if extracted.confidence.get(name, 0.0) < threshold:
            setattr(extracted, name, None)
    return extracted
