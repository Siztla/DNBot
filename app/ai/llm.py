"""Сменный ИИ-разбор. Подключается только если задан LLM_API_KEY."""

from __future__ import annotations

import json
import logging
from datetime import date
from decimal import Decimal

import httpx

from app.domain.models import DOC_TYPES, Extracted
from app.domain.money import parse_money

logger = logging.getLogger(__name__)

_PROMPT = """Извлеки реквизиты финансового документа из текста.
Верни только JSON-объект без пояснений.
Если значения нет в тексте, ставь null. Не достраивай и не исправляй реквизиты.
Ключи:
doc_type (одно из: "Накладная", "Счёт на оплату", "УПД", "Акт выполненных работ", "Договор", "Другой документ" или null),
supplier_name, supplier_inn, supplier_kpp, number, doc_date (YYYY-MM-DD),
amount (число), vat (число), currency (RUB, USD, EUR или null),
bank_details, payer_name, payer_inn, payer_kpp, due_date (YYYY-MM-DD),
confidence (объект чисел от 0 до 1 по каждому ключу, кроме confidence).
Текст документа:
"""


def _date(value) -> date | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _decimal(value) -> Decimal | None:
    if value is None or value == "":
        return None
    return parse_money(str(value))


def from_payload(payload: dict) -> Extracted:
    doc_type = payload.get("doc_type")
    if doc_type not in DOC_TYPES:
        doc_type = None
    confidence = payload.get("confidence") or {}
    if not isinstance(confidence, dict):
        confidence = {}
    clean_confidence = {}
    for key, value in confidence.items():
        try:
            clean_confidence[str(key)] = max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            continue
    amount = payload.get("amount")
    vat = payload.get("vat")
    return Extracted(
        doc_type=doc_type,
        supplier_name=payload.get("supplier_name") or None,
        supplier_inn=str(payload["supplier_inn"]) if payload.get("supplier_inn") else None,
        supplier_kpp=str(payload["supplier_kpp"]) if payload.get("supplier_kpp") else None,
        number=str(payload["number"]) if payload.get("number") else None,
        doc_date=_date(payload.get("doc_date")),
        amount=_decimal(amount) if amount is not None else None,
        vat=_decimal(vat) if vat is not None else None,
        currency=payload.get("currency") or None,
        bank_details=payload.get("bank_details") or None,
        payer_name=payload.get("payer_name") or None,
        payer_inn=str(payload["payer_inn"]) if payload.get("payer_inn") else None,
        payer_kpp=str(payload["payer_kpp"]) if payload.get("payer_kpp") else None,
        due_date=_date(payload.get("due_date")),
        confidence=clean_confidence,
    )


class LlmExtractor:
    def __init__(self, api_key: str, base_url: str, model: str) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model

    async def extract(self, text: str) -> Extracted:
        clipped = (text or "")[:12000]
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": "Ты извлекаешь реквизиты и не заполняешь то, чего нет в тексте."},
                        {"role": "user", "content": _PROMPT + clipped},
                    ],
                },
            )
            response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        content = content.strip()
        if content.startswith("```"):
            content = content.split("\n", 1)[-1].rsplit("```", 1)[0]
        payload = json.loads(content)
        if not isinstance(payload, dict):
            raise ValueError("ИИ вернул не объект JSON")
        return from_payload(payload)


async def try_llm(text: str, api_key: str, base_url: str, model: str) -> Extracted | None:
    if not api_key:
        return None
    try:
        return await LlmExtractor(api_key, base_url, model).extract(text)
    except Exception:
        logger.exception("ИИ-разбор не удался, используется консервативный разбор")
        return None
