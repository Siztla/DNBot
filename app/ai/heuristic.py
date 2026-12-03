"""Консервативный разбор: поле заполняется только при явной подписи в тексте."""

from __future__ import annotations

import re
from datetime import date

from app.domain.inn import find_valid_inns, is_valid_kpp
from app.domain.models import DOC_ACT, DOC_BILL, DOC_CONTRACT, DOC_DELIVERY, DOC_OTHER, DOC_UPD, Extracted
from app.domain.money import parse_money

_HIGH = 0.93
_ORG = re.compile(r"\b(ООО|ИП|АО|ПАО|ЗАО|ОАО)\b", re.IGNORECASE)
_DATE = re.compile(r"(\d{1,2})[./](\d{1,2})[./](\d{2,4})")
_MONEY = re.compile(r"\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d{2})|\d+[.,]\d{2}")
_AMOUNT_LABELS = (
    r"всего\s+к\s+оплате",
    r"итого\s+к\s+оплате",
    r"сумма\s+к\s+оплате",
    r"сумма\s+документа",
    r"^итого\b",
    r"всего",
)


def _parse_date(raw: str) -> date | None:
    match = _DATE.fullmatch(raw.strip())
    if not match:
        return None
    day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _section(line: str) -> str | None:
    low = line.lower().replace("ё", "е")
    if re.search(r"поставщик|продавец|грузоотправитель", low):
        return "supplier"
    if re.search(r"покупатель|плательщик|заказчик|грузополучатель", low):
        return "payer"
    return None


def _org_line(line: str) -> str | None:
    if _ORG.search(line):
        return " ".join(line.split())[:180]
    return None


def _currency(line: str) -> str | None:
    low = line.lower()
    if "руб" in low or "₽" in line or re.search(r"\brub\b", low):
        return "RUB"
    if "€" in line or re.search(r"\beur\b", low):
        return "EUR"
    if "$" in line or re.search(r"\busd\b", low):
        return "USD"
    return None


def _labeled_amount(lines: list[str]) -> tuple[str | None, str | None]:
    for label in _AMOUNT_LABELS:
        pattern = re.compile(label, re.IGNORECASE)
        for index, line in enumerate(lines):
            if not pattern.search(line):
                continue
            blob = line
            if not _MONEY.search(blob) and index + 1 < len(lines):
                blob = line + " " + lines[index + 1]
            tokens = _MONEY.findall(blob)
            if not tokens:
                continue
            return tokens[-1], _currency(blob)
    return None, None


def _doc_type(text: str) -> tuple[str | None, float]:
    low = text.lower().replace("ё", "е")
    if ("универсальн" in low and "передаточ" in low) or re.search(r"\bупд\b", low):
        return DOC_UPD, _HIGH
    if "акт выполненных" in low or "акт оказанных" in low:
        return DOC_ACT, _HIGH
    if "накладн" in low or "торг-12" in low or "торг 12" in low:
        return DOC_DELIVERY, _HIGH
    if re.search(r"счет\s+на\s+оплату|сч[её]т\s+на\s+оплату", text, re.IGNORECASE):
        return DOC_BILL, _HIGH
    if re.search(r"\bдоговор\b", low):
        return DOC_CONTRACT, _HIGH
    if text.strip():
        return DOC_OTHER, 0.4
    return None, 0


def _number_and_date(text: str) -> tuple[str | None, date | None]:
    match = re.search(
        r"(?:сч[её]т(?:\s+на\s+оплату)?|накладн\w*|упд|акт|договор)\s*№\s*([0-9A-Za-zА-Яа-яЁё\-/]+)\s+от\s+(\d{1,2}[./]\d{1,2}[./]\d{2,4})",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None, None
    return match.group(1), _parse_date(match.group(2))


def _due(text: str) -> date | None:
    match = re.search(
        r"(?:оплатить\s+до|срок\s+оплаты|оплата\s+до|оплатить\s+не\s+позднее)\s*[:\-]?\s*(\d{1,2}[./]\d{1,2}[./]\d{2,4})",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    return _parse_date(match.group(1))


def _vat(lines: list[str]) -> str | None:
    for index, line in enumerate(lines):
        if not re.search(r"\bндс\b", line, re.IGNORECASE):
            continue
        blob = line if _MONEY.search(line) or index + 1 >= len(lines) else line + " " + lines[index + 1]
        if re.search(r"без\s+ндс|ндс\s+не\s+облага", blob, re.IGNORECASE):
            return None
        tokens = _MONEY.findall(blob)
        if tokens:
            return tokens[-1]
    return None


def _bank(lines: list[str]) -> str | None:
    kept = [line.strip() for line in lines if re.search(r"р/с|р\\с|к/с|бик", line, re.IGNORECASE)]
    if not kept:
        return None
    return "\n".join(kept)[:500]


def _party_fields(lines: list[str]) -> dict[str, str | None]:
    current: str | None = None
    data: dict[str, str | None] = {
        "supplier_name": None,
        "supplier_inn": None,
        "supplier_kpp": None,
        "payer_name": None,
        "payer_inn": None,
        "payer_kpp": None,
    }
    for line in lines:
        section = _section(line)
        if section:
            current = section
        if current is None:
            continue
        inns = find_valid_inns(line)
        kpp_match = re.search(r"КПП\s*[:№]?\s*(\d{9})", line, re.IGNORECASE)
        org = _org_line(line)
        if inns and data[f"{current}_inn"] is None:
            data[f"{current}_inn"] = inns[0]
        if kpp_match and is_valid_kpp(kpp_match.group(1)) and data[f"{current}_kpp"] is None:
            data[f"{current}_kpp"] = kpp_match.group(1)
        if org and data[f"{current}_name"] is None:
            data[f"{current}_name"] = org
    return data


def extract_heuristic(text: str) -> Extracted:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    extracted = Extracted()
    doc_type, type_confidence = _doc_type(text or "")
    extracted.doc_type = doc_type
    extracted.confidence["doc_type"] = type_confidence
    number, doc_date = _number_and_date(text or "")
    if number:
        extracted.number = number
        extracted.confidence["number"] = _HIGH
    if doc_date:
        extracted.doc_date = doc_date
        extracted.confidence["doc_date"] = _HIGH
    amount_raw, currency = _labeled_amount(lines)
    amount = parse_money(amount_raw) if amount_raw else None
    if amount is not None:
        extracted.amount = amount
        extracted.confidence["amount"] = _HIGH
    if currency:
        extracted.currency = currency
        extracted.confidence["currency"] = _HIGH
    vat = parse_money(_vat(lines))
    if vat is not None:
        extracted.vat = vat
        extracted.confidence["vat"] = _HIGH
    due = _due(text or "")
    if due:
        extracted.due_date = due
        extracted.confidence["due_date"] = _HIGH
    bank = _bank(lines)
    if bank:
        extracted.bank_details = bank
        extracted.confidence["bank_details"] = _HIGH
    parties = _party_fields(lines)
    for key, value in parties.items():
        if value:
            setattr(extracted, key, value)
            extracted.confidence[key] = _HIGH
    if extracted.doc_type == DOC_OTHER:
        extracted.confidence["doc_type"] = 0.4
    return extracted
