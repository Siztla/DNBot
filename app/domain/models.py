from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal


DOC_DELIVERY = "Накладная"
DOC_BILL = "Счёт на оплату"
DOC_UPD = "УПД"
DOC_ACT = "Акт выполненных работ"
DOC_CONTRACT = "Договор"
DOC_OTHER = "Другой документ"
DOC_TYPES = {DOC_DELIVERY, DOC_BILL, DOC_UPD, DOC_ACT, DOC_CONTRACT, DOC_OTHER}

ST_PAY = "К оплате"
ST_REVIEW = "На проверке"
ST_REJECT = "Отклонён"
ST_PAID = "Оплачен"
ST_DUP = "Дубликат"
ST_SYNC = "Ошибка синхронизации"

CRITICAL_FIELDS = ("doc_type", "supplier_inn", "payer_inn", "amount", "number", "doc_date")


@dataclass
class Supplier:
    id: int
    name: str
    product: str
    section: str
    terms: str
    schedule: str
    days: int | None
    limit_rub: int | None
    fixed_day: int | None
    active: bool = True


@dataclass
class Company:
    id: int
    name: str
    inn: str
    kpp: str
    payment_days: int
    active: bool
    added_at: str
    confirmed_by: str


@dataclass
class Extracted:
    doc_type: str | None = None
    supplier_name: str | None = None
    supplier_inn: str | None = None
    supplier_kpp: str | None = None
    number: str | None = None
    doc_date: date | None = None
    amount: Decimal | None = None
    vat: Decimal | None = None
    currency: str | None = None
    bank_details: str | None = None
    payer_name: str | None = None
    payer_inn: str | None = None
    payer_kpp: str | None = None
    due_date: date | None = None
    confidence: dict[str, float] = field(default_factory=dict)

    def field_names(self) -> tuple[str, ...]:
        return (
            "doc_type",
            "supplier_name",
            "supplier_inn",
            "supplier_kpp",
            "number",
            "doc_date",
            "amount",
            "vat",
            "currency",
            "bank_details",
            "payer_name",
            "payer_inn",
            "payer_kpp",
            "due_date",
        )


@dataclass
class BotSettings:
    payment_weekdays: set[int] = field(default_factory=lambda: {1, 4})
    confidence_threshold: float = 0.75


@dataclass
class Document:
    id: int
    received_at: datetime
    employee_name: str
    user_id: int
    chat_id: int
    message_id: int
    file_name: str
    file_hash: str
    local_path: str
    drive_url: str | None
    extracted: Extracted
    company_id: int | None
    company_name: str | None
    pay_date: date | None
    status: str
    review_reason: str | None
    comment: str
    sheet_synced: bool = False


@dataclass
class Plan:
    document_id: int
    pay_date: date | None
    company_name: str
    supplier_name: str
    doc_type: str
    number: str
    amount: Decimal | None
    currency: str | None
    status: str
    comment: str


@dataclass
class Incoming:
    received_at: datetime
    employee_name: str
    user_id: int
    chat_id: int
    message_id: int
    file_name: str
    local_path: str
    caption: str = ""
    drive_url: str | None = None
