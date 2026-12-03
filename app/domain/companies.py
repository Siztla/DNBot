from __future__ import annotations

import re
from dataclasses import dataclass

from app.domain.inn import is_valid_inn
from app.domain.models import Company

_LEGAL_FORMS = (
    "общество с ограниченной ответственностью",
    "индивидуальный предприниматель",
    "ооо",
    "ип",
    "пао",
    "зао",
    "ао",
    "оао",
)


@dataclass(frozen=True)
class CompanyMatch:
    company: Company | None
    reason: str | None
    candidate_ids: tuple[int, ...] = ()


def normalize_name(value: str | None) -> str:
    text = (value or "").lower().replace("ё", "е")
    for form in _LEGAL_FORMS:
        text = text.replace(form, " ")
    text = re.sub(r"[^a-zа-я0-9]+", " ", text)
    return " ".join(text.split())


def names_compatible(left: str | None, right: str | None) -> bool:
    a, b = normalize_name(left), normalize_name(right)
    if not a or not b:
        return True
    return a == b or a in b or b in a


def match_company(
    companies: list[Company],
    inn: str | None,
    name: str | None,
    kpp: str | None,
) -> CompanyMatch:
    if not inn:
        return CompanyMatch(None, "no_inn")
    if not is_valid_inn(inn):
        return CompanyMatch(None, "invalid_inn")
    same = [company for company in companies if company.inn == inn]
    if not same:
        return CompanyMatch(None, "not_found")
    invalid = [company for company in same if not is_valid_inn(company.inn)]
    if invalid:
        return CompanyMatch(None, "bad_directory", tuple(company.id for company in invalid))
    active = [company for company in same if company.active]
    if not active:
        return CompanyMatch(None, "inactive", tuple(company.id for company in same))
    if len(active) > 1:
        return CompanyMatch(None, "ambiguous", tuple(company.id for company in active))
    company = active[0]
    if kpp and company.kpp and kpp != company.kpp:
        return CompanyMatch(None, "kpp_mismatch", (company.id,))
    if not names_compatible(name, company.name):
        return CompanyMatch(None, "name_mismatch", (company.id,))
    return CompanyMatch(company, None)
