"""Google Sheets и Drive. Вызывается из потока, чтобы не блокировать Telegram."""

from __future__ import annotations

import logging
from datetime import date, datetime
from decimal import Decimal

from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from app.domain.calendar import parse_weekdays
from app.domain.models import BotSettings, Company, Document, Plan
from app.domain.money import format_money, parse_money

logger = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
]
COMPANIES = "Юридические лица"
REGISTRY = "Реестр документов"
PLAN = "План оплат"
REVIEW = "На проверку"
JOURNAL = "Журнал изменений"
SETTINGS = "Настройки"

COMPANY_HEADERS = [
    "ID", "Полное наименование", "ИНН", "КПП", "Срок оплаты в днях",
    "Статус активности", "Дата добавления", "Кем подтверждено",
]
REGISTRY_HEADERS = [
    "ID", "Получено", "Сотрудник", "Telegram ID", "ID чата", "ID сообщения",
    "Тип", "Поставщик", "ИНН поставщика", "КПП поставщика", "Номер", "Дата документа",
    "Сумма", "НДС", "Валюта", "Плательщик", "ИНН плательщика", "Дата оплаты",
    "Статус", "Уверенность", "Ссылка", "Хеш", "Комментарий", "Причина",
]
PLAN_HEADERS = [
    "ID документа", "Дата оплаты", "Юридическое лицо", "Поставщик", "Тип документа",
    "Номер документа", "Сумма", "Валюта", "Статус платежа", "Комментарий",
]
REVIEW_HEADERS = ["ID документа", "Причина", "Данные", "Статус", "Когда"]
JOURNAL_HEADERS = ["Когда", "Кто", "Действие", "Объект", "Детали"]
SETTINGS_HEADERS = ["Ключ", "Значение"]
SHEETS = {
    COMPANIES: COMPANY_HEADERS,
    REGISTRY: REGISTRY_HEADERS,
    PLAN: PLAN_HEADERS,
    REVIEW: REVIEW_HEADERS,
    JOURNAL: JOURNAL_HEADERS,
    SETTINGS: SETTINGS_HEADERS,
}


def _money(value: Decimal | None) -> str:
    if value is None:
        return ""
    return format(value, "f").replace(".", ",")


def _date(value: date | None) -> str:
    return value.strftime("%d.%m.%Y") if value else ""


def _parse_date(value: str) -> date | None:
    raw = (value or "").strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            return datetime.strptime(raw[:10], fmt).date()
        except ValueError:
            continue
    return None


def _pad(row: list, size: int) -> list[str]:
    values = [str(item) for item in row]
    return values + [""] * (size - len(values))


class GoogleBooks:
    def __init__(self, sa_file: str, spreadsheet_id: str, folder_id: str, timezone: str) -> None:
        creds = Credentials.from_service_account_file(sa_file, scopes=SCOPES)
        self.sheets = build("sheets", "v4", credentials=creds, cache_discovery=False)
        self.drive = build("drive", "v3", credentials=creds, cache_discovery=False)
        self.spreadsheet_id = spreadsheet_id
        self.folder_id = folder_id
        self.timezone = timezone

    def ensure(self) -> None:
        meta = self.sheets.spreadsheets().get(spreadsheetId=self.spreadsheet_id).execute()
        titles = {item["properties"]["title"] for item in meta.get("sheets", [])}
        requests = [
            {"addSheet": {"properties": {"title": name}}}
            for name in SHEETS
            if name not in titles
        ]
        if requests:
            self.sheets.spreadsheets().batchUpdate(
                spreadsheetId=self.spreadsheet_id,
                body={"requests": requests},
            ).execute()
        for name, headers in SHEETS.items():
            self._ensure_header(name, headers)
        self._ensure_setting("payment_weekdays", "1,4")
        self._ensure_setting("confidence_threshold", "0.75")

    def _ensure_header(self, name: str, headers: list[str]) -> None:
        values = self._values(name)
        if not values:
            self._write(name, 1, headers)

    def _ensure_setting(self, key: str, default: str) -> None:
        rows = self._values(SETTINGS)
        for row in rows[1:]:
            if row and row[0] == key:
                return
        if not rows:
            self._write(SETTINGS, 1, SETTINGS_HEADERS)
            self._write(SETTINGS, 2, [key, default])
            return
        self._write(SETTINGS, len(rows) + 1, [key, default])

    def _values(self, name: str) -> list[list[str]]:
        result = self.sheets.spreadsheets().values().get(
            spreadsheetId=self.spreadsheet_id,
            range=f"'{name}'!A:Z",
            valueRenderOption="FORMATTED_VALUE",
        ).execute()
        return result.get("values", [])

    def _write(self, name: str, row_number: int, row: list) -> None:
        self.sheets.spreadsheets().values().update(
            spreadsheetId=self.spreadsheet_id,
            range=f"'{name}'!A{row_number}",
            valueInputOption="RAW",
            body={"values": [row]},
        ).execute()

    def _upsert(self, name: str, key: str, row: list) -> None:
        values = self._values(name)
        for index, existing in enumerate(values[1:], start=2):
            if existing and str(existing[0]) == str(key):
                self._write(name, index, row)
                return
        self._write(name, len(values) + 1 if values else 2, row)

    def list_companies(self) -> list[Company]:
        companies = []
        for raw in self._values(COMPANIES)[1:]:
            row = _pad(raw, len(COMPANY_HEADERS))
            if not row[0] or not row[2]:
                continue
            try:
                company_id = int(row[0])
                days = int(row[4] or "0")
            except ValueError:
                logger.warning("Пропущена строка справочника с ID %s", row[0])
                continue
            companies.append(
                Company(
                    id=company_id,
                    name=row[1],
                    inn=row[2].strip(),
                    kpp=row[3].strip(),
                    payment_days=days,
                    active=row[5].strip().lower() == "активно",
                    added_at=row[6],
                    confirmed_by=row[7],
                )
            )
        return companies

    def add_company(self, company: Company) -> Company:
        existing = self.list_companies()
        if any(item.inn == company.inn for item in existing):
            raise ValueError("юрлицо с таким ИНН уже есть")
        company.id = (max((item.id for item in existing), default=0) + 1)
        self._upsert(
            COMPANIES,
            str(company.id),
            [
                company.id, company.name, company.inn, company.kpp, company.payment_days,
                "активно" if company.active else "неактивно", company.added_at, company.confirmed_by,
            ],
        )
        return company

    def settings(self) -> BotSettings:
        data = {}
        for raw in self._values(SETTINGS)[1:]:
            if len(raw) >= 2:
                data[str(raw[0])] = str(raw[1])
        try:
            threshold = float(str(data.get("confidence_threshold", "0.75")).replace(",", "."))
        except ValueError:
            threshold = 0.75
        return BotSettings(parse_weekdays(data.get("payment_weekdays")), threshold)

    def upsert_document(self, document: Document) -> None:
        extracted = document.extracted
        confidence = "; ".join(
            f"{key}:{value:.2f}" for key, value in sorted(extracted.confidence.items()) if value
        )
        received = document.received_at.strftime("%d.%m.%Y %H:%M")
        self._upsert(
            REGISTRY,
            str(document.id),
            [
                document.id, received, document.employee_name, document.user_id, document.chat_id,
                document.message_id, extracted.doc_type or "", extracted.supplier_name or "",
                extracted.supplier_inn or "", extracted.supplier_kpp or "", extracted.number or "",
                _date(extracted.doc_date), _money(extracted.amount), _money(extracted.vat),
                extracted.currency or "", extracted.payer_name or "", extracted.payer_inn or "",
                _date(document.pay_date), document.status, confidence, document.drive_url or document.local_path,
                document.file_hash, document.comment, document.review_reason or "",
            ],
        )

    def upsert_plan(self, plan: Plan) -> None:
        self._upsert(
            PLAN,
            str(plan.document_id),
            [
                plan.document_id, _date(plan.pay_date), plan.company_name, plan.supplier_name,
                plan.doc_type, plan.number, _money(plan.amount), plan.currency or "",
                plan.status, plan.comment,
            ],
        )

    def list_plans(self) -> list[Plan]:
        plans = []
        for raw in self._values(PLAN)[1:]:
            row = _pad(raw, len(PLAN_HEADERS))
            if not row[0]:
                continue
            try:
                document_id = int(row[0])
            except ValueError:
                continue
            plans.append(
                Plan(
                    document_id=document_id,
                    pay_date=_parse_date(row[1]),
                    company_name=row[2],
                    supplier_name=row[3],
                    doc_type=row[4],
                    number=row[5],
                    amount=parse_money(row[6]),
                    currency=row[7] or None,
                    status=row[8],
                    comment=row[9],
                )
            )
        return plans

    def upsert_review(self, document_id: int, reason: str, summary: str, open_review: bool) -> None:
        moment = datetime.now().strftime("%d.%m.%Y %H:%M")
        self._upsert(
            REVIEW,
            str(document_id),
            [document_id, reason, summary, "ожидает" if open_review else "решено", moment],
        )

    def open_reviews(self) -> list[dict]:
        items = []
        for raw in self._values(REVIEW)[1:]:
            row = _pad(raw, len(REVIEW_HEADERS))
            if row[3] != "ожидает" or not row[0]:
                continue
            try:
                document_id = int(row[0])
            except ValueError:
                continue
            items.append({"document_id": document_id, "reason": row[1], "summary": row[2]})
        return items

    def add_journal(self, actor: str, action: str, obj: str, details: str) -> None:
        moment = datetime.now().strftime("%d.%m.%Y %H:%M")
        values = self._values(JOURNAL)
        self._write(JOURNAL, len(values) + 1 if values else 2, [moment, actor, action, obj, details])

    def upload(self, path: str, name: str) -> str:
        if not self.folder_id:
            raise RuntimeError("GOOGLE_DRIVE_FOLDER_ID не задан")
        media = MediaFileUpload(path, resumable=False)
        created = self.drive.files().create(
            body={"name": name, "parents": [self.folder_id]},
            media_body=media,
            fields="id, webViewLink",
        ).execute()
        return created.get("webViewLink") or f"https://drive.google.com/file/d/{created['id']}/view"
