from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from app.domain.models import Company, Document, Plan, Supplier
from app.domain.suppliers import seed_suppliers
from app.storage.serialize import dump_document, dump_plan, load_document, load_plan


class SqliteStore:
    def __init__(self, path: str, timezone: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.path = path
        self.timezone = timezone
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY,
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS documents_message
                    ON documents(chat_id, message_id);
                CREATE TABLE IF NOT EXISTS plans (
                    document_id INTEGER PRIMARY KEY,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reviews (
                    document_id INTEGER PRIMARY KEY,
                    reason TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    open INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS suppliers (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    product TEXT NOT NULL DEFAULT '',
                    section TEXT NOT NULL DEFAULT '',
                    terms TEXT NOT NULL DEFAULT '',
                    schedule TEXT NOT NULL,
                    days INTEGER,
                    limit_rub INTEGER,
                    fixed_day INTEGER,
                    active INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS companies (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    inn TEXT NOT NULL UNIQUE,
                    kpp TEXT NOT NULL DEFAULT '',
                    payment_days INTEGER NOT NULL,
                    active INTEGER NOT NULL,
                    added_at TEXT NOT NULL,
                    confirmed_by TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS journal (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    at TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    object TEXT NOT NULL,
                    details TEXT NOT NULL
                );
                """
            )
            self._seed_suppliers(conn)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def by_message(self, chat_id: int, message_id: int) -> Document | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload FROM documents WHERE chat_id = ? AND message_id = ?",
                (chat_id, message_id),
            ).fetchone()
        return load_document(row["payload"]) if row else None

    def by_id(self, document_id: int) -> Document | None:
        with self._connect() as conn:
            row = conn.execute("SELECT payload FROM documents WHERE id = ?", (document_id,)).fetchone()
        return load_document(row["payload"]) if row else None

    def list_documents(self) -> list[Document]:
        with self._connect() as conn:
            rows = conn.execute("SELECT payload FROM documents ORDER BY id").fetchall()
        return [load_document(row["payload"]) for row in rows]

    def allocate_id(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 AS next_id FROM documents").fetchone()
            return int(row["next_id"])

    def save_document(self, document: Document) -> None:
        payload = dump_document(document)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO documents (id, chat_id, message_id, payload)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET payload = excluded.payload
                """,
                (document.id, document.chat_id, document.message_id, payload),
            )

    def save_plan(self, plan: Plan) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO plans (document_id, payload) VALUES (?, ?)
                ON CONFLICT(document_id) DO UPDATE SET payload = excluded.payload
                """,
                (plan.document_id, dump_plan(plan)),
            )

    def list_plans(self) -> list[Plan]:
        with self._connect() as conn:
            rows = conn.execute("SELECT payload FROM plans").fetchall()
        return [load_plan(row["payload"]) for row in rows]

    def add_review(self, document_id: int, reason: str, summary: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO reviews (document_id, reason, summary, open) VALUES (?, ?, ?, 1)
                ON CONFLICT(document_id) DO UPDATE SET reason = excluded.reason,
                    summary = excluded.summary, open = 1
                """,
                (document_id, reason, summary),
            )

    def close_review(self, document_id: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE reviews SET open = 0 WHERE document_id = ?", (document_id,))

    def open_reviews(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT document_id, reason, summary FROM reviews WHERE open = 1 ORDER BY document_id"
            ).fetchall()
        return [dict(row) for row in rows]

    def _seed_suppliers(self, conn: sqlite3.Connection) -> None:
        row = conn.execute("SELECT COUNT(*) AS c FROM suppliers").fetchone()
        if row["c"]:
            return
        for supplier in seed_suppliers():
            conn.execute(
                """
                INSERT INTO suppliers
                    (id, name, product, section, terms, schedule, days, limit_rub, fixed_day, active)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    supplier.id,
                    supplier.name,
                    supplier.product,
                    supplier.section,
                    supplier.terms,
                    supplier.schedule,
                    supplier.days,
                    supplier.limit_rub,
                    supplier.fixed_day,
                ),
            )

    def list_suppliers(self) -> list[Supplier]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, name, product, section, terms, schedule, days, limit_rub, fixed_day, active
                FROM suppliers ORDER BY id
                """
            ).fetchall()
        return [
            Supplier(
                id=row["id"],
                name=row["name"],
                product=row["product"],
                section=row["section"],
                terms=row["terms"],
                schedule=row["schedule"],
                days=row["days"],
                limit_rub=row["limit_rub"],
                fixed_day=row["fixed_day"],
                active=bool(row["active"]),
            )
            for row in rows
        ]

    def list_companies(self) -> list[Company]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, inn, kpp, payment_days, active, added_at, confirmed_by FROM companies ORDER BY id"
            ).fetchall()
        return [
            Company(
                id=row["id"],
                name=row["name"],
                inn=row["inn"],
                kpp=row["kpp"],
                payment_days=row["payment_days"],
                active=bool(row["active"]),
                added_at=row["added_at"],
                confirmed_by=row["confirmed_by"],
            )
            for row in rows
        ]

    def add_company(self, company: Company) -> Company:
        with self._connect() as conn:
            existing = conn.execute("SELECT id FROM companies WHERE inn = ?", (company.inn,)).fetchone()
            if existing:
                raise ValueError("юрлицо с таким ИНН уже есть")
            if not company.id:
                row = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 AS next_id FROM companies").fetchone()
                company.id = int(row["next_id"])
            conn.execute(
                """
                INSERT INTO companies (id, name, inn, kpp, payment_days, active, added_at, confirmed_by)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    company.id,
                    company.name,
                    company.inn,
                    company.kpp,
                    company.payment_days,
                    1 if company.active else 0,
                    company.added_at,
                    company.confirmed_by,
                ),
            )
        return company

    def add_journal(self, actor: str, action: str, obj: str, details: str) -> None:
        moment = datetime.now(ZoneInfo(self.timezone)).strftime("%d.%m.%Y %H:%M")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO journal (at, actor, action, object, details) VALUES (?, ?, ?, ?, ?)",
                (moment, actor, action, obj, details),
            )

    def journal(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT at, actor, action, object, details FROM journal ORDER BY id"
            ).fetchall()
        return [dict(row) for row in rows]
