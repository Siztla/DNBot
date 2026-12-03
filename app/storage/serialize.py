from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal

from app.domain.models import Document, Extracted, Plan


def _pack(value):
    if isinstance(value, datetime):
        return {"__dt": value.isoformat()}
    if isinstance(value, date):
        return {"__d": value.isoformat()}
    if isinstance(value, Decimal):
        return {"__dec": format(value, "f")}
    if isinstance(value, dict):
        return {key: _pack(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_pack(item) for item in value]
    return value


def _unpack(value):
    if isinstance(value, list):
        return [_unpack(item) for item in value]
    if not isinstance(value, dict):
        return value
    if set(value) == {"__dt"}:
        return datetime.fromisoformat(value["__dt"])
    if set(value) == {"__d"}:
        return date.fromisoformat(value["__d"])
    if set(value) == {"__dec"}:
        return Decimal(value["__dec"])
    return {key: _unpack(item) for key, item in value.items()}


def dump_document(document: Document) -> str:
    return json.dumps(_pack(asdict(document)), ensure_ascii=False)


def load_document(payload: str) -> Document:
    raw = _unpack(json.loads(payload))
    raw["extracted"] = Extracted(**raw["extracted"])
    return Document(**raw)


def dump_plan(plan: Plan) -> str:
    return json.dumps(_pack(asdict(plan)), ensure_ascii=False)


def load_plan(payload: str) -> Plan:
    return Plan(**_unpack(json.loads(payload)))
