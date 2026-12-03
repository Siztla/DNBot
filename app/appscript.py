"""Запись расхода в таблицу через веб-приложение Apps Script."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import date
from decimal import Decimal

import config

# Фрагмент названия поставщика и ключ строки в скрипте таблицы.
_KEYS = (
    ("профит", "profitm"),
    ("экодар", "ecodar"),
    ("болотников", "bolotnikov"),
    ("москомнет", "moscomnet"),
    ("музыкальн", "rao"),
    ("рао", "rao"),
    ("агробар", "agrobar"),
    ("онтап", "ontap"),
    ("меридиан", "meridian"),
    ("тдк", "tdk"),
    ("бигсмоук", "bigsmoke"),
    ("васканян", "voskanyan"),
    ("восканян", "voskanyan"),
    ("цдм", "cdm"),
    ("метро", "metro"),
    ("булошн", "buloshnaya"),
    ("лима", "lima"),
    ("лидер", "lider"),
    ("витком", "vitkom"),
)


def row_key(name: str | None) -> str | None:
    folded = (name or "").lower().replace("ё", "е")
    for fragment, key in _KEYS:
        if fragment in folded:
            return key
    return None


def push_payment(day: date, supplier_name: str, amount: Decimal | None) -> tuple[bool, str]:
    if amount is None:
        return False, "Суммы нет, в таблицу записывать нечего."
    key = row_key(supplier_name)
    if key is None:
        return False, f"В таблице нет строки для {supplier_name}. Сумма осталась в плане бота."
    error = _post(day, [{"key": key, "amount": -float(amount)}])
    if error:
        return False, error
    return True, "Сумма добавлена в таблицу."


class _StopRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read(url: str, body: bytes) -> str:
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(_StopRedirect)
    try:
        with opener.open(request, timeout=30) as response:
            return response.read().decode()
    except urllib.error.HTTPError as exc:
        if exc.code not in (301, 302, 303, 307, 308):
            raise
        follow = exc.headers.get("Location")
        if not follow:
            raise
        with urllib.request.urlopen(follow, timeout=30) as response:
            return response.read().decode()


def _post(day: date, entries: list[dict]) -> str | None:
    if not config.SHEETS_WEBHOOK_URL or not config.SHEETS_WEBHOOK_SECRET:
        return "Секрет таблицы не задан. Сумма осталась в плане бота."
    body = json.dumps(
        {"secret": config.SHEETS_WEBHOOK_SECRET, "date": day.isoformat(), "entries": entries},
        ensure_ascii=False,
    ).encode()
    try:
        raw = _read(config.SHEETS_WEBHOOK_URL, body)
    except urllib.error.HTTPError as exc:
        return f"Таблица не открылась: {exc.code}."
    except Exception as exc:
        return f"Таблица не открылась: {exc}"
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return "Таблица ответила не тем форматом. Сумма осталась в плане бота."
    if payload.get("ok"):
        return None
    return f"Таблица не записала сумму: {payload.get('error') or 'ошибка'}"
