from __future__ import annotations

import re

_INN10 = (2, 4, 10, 3, 5, 9, 4, 6, 8)
_INN12_11 = (7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
_INN12_12 = (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8)


def _digit_ok(value: str, coeffs: tuple[int, ...], check_index: int) -> bool:
    total = sum(int(value[i]) * coeffs[i] for i in range(len(coeffs)))
    return total % 11 % 10 == int(value[check_index])


def is_valid_inn(value: str | None) -> bool:
    if not value or not re.fullmatch(r"\d{10}|\d{12}", value):
        return False
    if len(value) == 10:
        return _digit_ok(value, _INN10, 9)
    return _digit_ok(value, _INN12_11, 10) and _digit_ok(value, _INN12_12, 11)


def is_valid_kpp(value: str | None) -> bool:
    return bool(value and re.fullmatch(r"\d{9}", value))


def find_valid_inns(text: str) -> list[str]:
    found: list[str] = []
    for match in re.finditer(r"(?<!\d)(\d{10}|\d{12})(?!\d)", text or ""):
        inn = match.group(1)
        if is_valid_inn(inn) and inn not in found:
            found.append(inn)
    return found
