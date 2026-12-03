from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation


def parse_money(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    text = str(raw).strip().lower().replace("\u00a0", "").replace(" ", "")
    for token in ("₽", "руб.", "руб", "р.", "usd", "eur", "$", "€"):
        text = text.replace(token, "")
    text = text.strip()
    if not text or not re.fullmatch(r"[\d\.,]+", text):
        return None
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    elif text.count(".") > 1:
        text = text.replace(".", "")
    elif text.count(".") == 1:
        left, right = text.split(".")
        if len(right) == 3:
            text = left + right
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    if value < 0 or value > Decimal("1000000000"):
        return None
    return value.quantize(Decimal("0.01"))


def format_money(value: Decimal | None) -> str:
    if value is None:
        return "не распознано"
    sign = "−" if value < 0 else ""
    whole, frac = f"{abs(value):.2f}".split(".")
    groups: list[str] = []
    while whole:
        groups.append(whole[-3:])
        whole = whole[:-3]
    return f"{sign}{' '.join(reversed(groups))},{frac}"
