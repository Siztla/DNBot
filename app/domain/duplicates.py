from __future__ import annotations

from app.domain.models import Document, Extracted


def same_payment(existing: Document, new: Extracted, new_hash: str, payer_inn: str | None) -> bool:
    """Один и тот же файл — повтор. Счёт и накладная на одну сумму повтором не являются."""
    if new_hash and existing.file_hash and new_hash == existing.file_hash:
        return True
    old = existing.extracted
    if not old.doc_type or old.doc_type != new.doc_type:
        return False
    required = (
        old.supplier_inn,
        new.supplier_inn,
        old.number,
        new.number,
        old.doc_date,
        new.doc_date,
        old.amount,
        new.amount,
        existing.extracted.payer_inn or _payer_from_comment(existing),
        payer_inn,
    )
    if any(item is None or item == "" for item in required):
        return False
    return (
        old.supplier_inn == new.supplier_inn
        and old.number == new.number
        and old.doc_date == new.doc_date
        and old.amount == new.amount
        and (existing.extracted.payer_inn or "") == (payer_inn or "")
    )


def _payer_from_comment(existing: Document) -> str | None:
    return existing.extracted.payer_inn
