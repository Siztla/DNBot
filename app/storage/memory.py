from __future__ import annotations

from app.domain.models import BotSettings, Company, Document, Plan, Supplier
from app.storage.errors import DirectoryUnavailable


class MemoryLedger:
    """Память для тестов и запасной учёт, когда таблица ещё не подключена."""

    def __init__(
        self,
        companies: list[Company] | None = None,
        available: bool = True,
        suppliers: list[Supplier] | None = None,
    ) -> None:
        self._companies = list(companies or [])
        self._suppliers = list(suppliers or [])
        self.available = available
        self.documents: list[Document] = []
        self.plans: list[Plan] = []
        self.reviews: list[dict] = []
        self.journal: list[dict] = []
        self.bot_settings = BotSettings()
        self._next_id = 1

    async def by_message(self, chat_id: int, message_id: int) -> Document | None:
        for document in self.documents:
            if document.chat_id == chat_id and document.message_id == message_id:
                return document
        return None

    async def by_id(self, document_id: int) -> Document | None:
        for document in self.documents:
            if document.id == document_id:
                return document
        return None

    async def companies(self) -> list[Company]:
        if not self.available:
            raise DirectoryUnavailable("справочник недоступен")
        return list(self._companies)

    async def suppliers(self) -> list[Supplier]:
        if not self.available:
            raise DirectoryUnavailable("справочник недоступен")
        return list(self._suppliers)

    async def settings(self) -> BotSettings:
        return self.bot_settings

    async def add_company(self, company: Company) -> Company:
        if any(item.inn == company.inn for item in self._companies):
            raise ValueError("юрлицо с таким ИНН уже есть")
        company.id = company.id or self._next_company_id()
        self._companies.append(company)
        return company

    def _next_company_id(self) -> int:
        if not self._companies:
            return 1
        return max(company.id for company in self._companies) + 1

    async def list_documents(self) -> list[Document]:
        return list(self.documents)

    async def allocate_id(self) -> int:
        value = self._next_id
        self._next_id += 1
        return value

    async def save_document(self, document: Document, remote: bool = True) -> None:
        for index, current in enumerate(self.documents):
            if current.id == document.id:
                self.documents[index] = document
                return
        self.documents.append(document)

    async def save_plan(self, plan: Plan) -> None:
        self.plans = [item for item in self.plans if item.document_id != plan.document_id]
        self.plans.append(plan)

    async def list_plans(self) -> list[Plan]:
        return list(self.plans)

    async def add_review(self, document_id: int, reason: str, summary: str) -> None:
        self.reviews = [item for item in self.reviews if item["document_id"] != document_id]
        self.reviews.append(
            {"document_id": document_id, "reason": reason, "summary": summary, "open": True}
        )

    async def close_review(self, document_id: int) -> None:
        for item in self.reviews:
            if item["document_id"] == document_id:
                item["open"] = False

    async def open_reviews(self) -> list[dict]:
        return [item for item in self.reviews if item["open"]]

    async def add_journal(self, actor: str, action: str, obj: str, details: str) -> None:
        self.journal.append({"actor": actor, "action": action, "object": obj, "details": details})
