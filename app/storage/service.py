from __future__ import annotations

import asyncio
import logging

from typing import Any

from app.domain.models import BotSettings, Company, Document, Plan, Supplier
from app.storage.errors import DirectoryUnavailable
from app.storage.sqlite_store import SqliteStore

logger = logging.getLogger(__name__)


class ServiceLedger:
    def __init__(self, store: SqliteStore, google: Any | None) -> None:
        self.store = store
        self.google = google

    async def _call(self, func, *args):
        return await asyncio.to_thread(func, *args)

    async def by_message(self, chat_id: int, message_id: int) -> Document | None:
        return await self._call(self.store.by_message, chat_id, message_id)

    async def by_id(self, document_id: int) -> Document | None:
        return await self._call(self.store.by_id, document_id)

    async def list_documents(self) -> list[Document]:
        return await self._call(self.store.list_documents)

    async def allocate_id(self) -> int:
        return await self._call(self.store.allocate_id)

    async def suppliers(self) -> list[Supplier]:
        return await self._call(self.store.list_suppliers)

    async def companies(self) -> list[Company]:
        if self.google is None:
            return await self._call(self.store.list_companies)
        try:
            return await self._call(self.google.list_companies)
        except Exception as exc:
            raise DirectoryUnavailable(str(exc)) from exc

    async def settings(self) -> BotSettings:
        if self.google is None:
            return BotSettings()
        try:
            return await self._call(self.google.settings)
        except Exception:
            logger.exception("Настройки из таблицы не прочитаны, используются значения по умолчанию")
            return BotSettings()

    async def add_company(self, company: Company) -> Company:
        if self.google is None:
            return await self._call(self.store.add_company, company)
        return await self._call(self.google.add_company, company)

    async def save_document(self, document: Document, remote: bool = True) -> None:
        await self._call(self.store.save_document, document)
        if remote and self.google is not None:
            await self._call(self.google.upsert_document, document)
            document.sheet_synced = True

    async def save_plan(self, plan: Plan, remote: bool = True) -> None:
        await self._call(self.store.save_plan, plan)
        if remote and self.google is not None:
            await self._call(self.google.upsert_plan, plan)

    async def list_plans(self) -> list[Plan]:
        if self.google is None:
            return await self._call(self.store.list_plans)
        try:
            return await self._call(self.google.list_plans)
        except Exception as exc:
            raise DirectoryUnavailable(str(exc)) from exc

    async def add_review(self, document_id: int, reason: str, summary: str) -> None:
        await self._call(self.store.add_review, document_id, reason, summary)
        if self.google is not None:
            await self._call(self.google.upsert_review, document_id, reason, summary, True)

    async def close_review(self, document_id: int) -> None:
        await self._call(self.store.close_review, document_id)
        if self.google is not None:
            await self._call(self.google.upsert_review, document_id, "", "", False)

    async def open_reviews(self) -> list[dict]:
        if self.google is None:
            return await self._call(self.store.open_reviews)
        try:
            return await self._call(self.google.open_reviews)
        except Exception as exc:
            raise DirectoryUnavailable(str(exc)) from exc

    async def add_journal(self, actor: str, action: str, obj: str, details: str) -> None:
        await self._call(self.store.add_journal, actor, action, obj, details)
        if self.google is not None:
            await self._call(self.google.add_journal, actor, action, obj, details)
