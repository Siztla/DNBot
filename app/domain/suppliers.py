"""Отсрочка поставщика из платёжного календаря PokerSpot."""

from __future__ import annotations

import re

from app.domain.companies import normalize_name
from app.domain.models import Supplier

# name, product, section, terms as in the calendar
CALENDAR = (
    ("ООО ТДК", "табак", "Табак", "предоплата"),
    ("ООО БигСмоук", "табак", "Табак", "предоплата"),
    ("ИП Восканян Р.С.", "уголь", "Табак", ""),
    ("ООО ЦДМ", "табак", "Табак", "предоплата"),
    ("ООО АГРОБАР", "сироп, пюре", "Бар", "14 дней"),
    ("ООО ОнТап", "сироп, пюре", "Бар", "14 дней/70 тыс."),
    ("ООО Меридиан Лайн", "соки", "Бар", "14 дней"),
    ("ООО Метро", "продукты", "Кухня", "14 дней/150 тыс."),
    ("ООО Булошная", "выпечка", "Кухня", "10 дней"),
    ("ООО Лима", "продукты, овощи", "Кухня", "14 дней/100 тыс."),
    ("ИП Болотников", "вывоз ТБО", "Кухня", ""),
    ("ИП Косорукова А.М.", "хоз. товары", "Зал", ""),
    ("ООО КЛЕН", "посуда", "Зал", ""),
    ("ООО ТРЕЙДСИБИРЬ", "посуда", "Зал", ""),
    ("ООО Технологии безопасности", "", "Зал", ""),
    ("ООО Лидер", "хоз. товары", "Зал", "14 дней"),
    ("ООО ТД Витком", "хоз. товары", "Зал", "14 дней"),
    ("АО Айко лицензия", "pos-система", "Зал", "раз в месяц"),
    ("ProfitM", "поддержка iiko", "Зал", "раз в месяц"),
    ("Экодар", "аппарат подачи воды", "Зал", "5 числа текущего месяца"),
    ("Москомнет", "интернет", "Зал", "раз в месяц"),
    ("ООО Музыкальное Решение", "РАО Воис", "Зал", ""),
    ("Аренда кофемашины", "аренда кофемашины", "Зал", ""),
)


def parse_deferral(terms: str) -> tuple[str, int | None, int | None, int | None]:
    """Возвращает schedule, days, limit_rub, fixed_day."""
    raw = (terms or "").strip().lower().replace("ё", "е")
    if not raw:
        return "unknown", None, None, None
    if "предоплат" in raw:
        return "days", 0, None, None
    if "числа" in raw:
        found = re.search(r"(\d+)", raw)
        return "fixed_day", None, None, int(found.group(1)) if found else None
    if "раз в месяц" in raw or "ежемесяч" in raw:
        return "monthly", None, None, None
    days_match = re.search(r"(\d+)\s*дн", raw)
    limit_match = re.search(r"(\d+)\s*тыс", raw)
    limit = int(limit_match.group(1)) * 1000 if limit_match else None
    if days_match:
        return "days", int(days_match.group(1)), limit, None
    return "unknown", None, limit, None


def seed_suppliers() -> list[Supplier]:
    items = []
    for index, (name, product, section, terms) in enumerate(CALENDAR, start=1):
        schedule, days, limit_rub, fixed_day = parse_deferral(terms)
        items.append(
            Supplier(
                id=index,
                name=name,
                product=product,
                section=section,
                terms=terms,
                schedule=schedule,
                days=days,
                limit_rub=limit_rub,
                fixed_day=fixed_day,
            )
        )
    return items


def match_supplier(suppliers: list[Supplier], name: str | None) -> Supplier | None:
    wanted = normalize_name(name)
    if not wanted:
        return None
    hits = []
    for supplier in suppliers:
        if not supplier.active:
            continue
        current = normalize_name(supplier.name)
        if not current:
            continue
        if current == wanted or current in wanted or wanted in current:
            hits.append(supplier)
    if not hits:
        return None
    hits.sort(key=lambda item: len(normalize_name(item.name)), reverse=True)
    best = hits[0]
    best_name = normalize_name(best.name)
    equally_long = [item for item in hits if len(normalize_name(item.name)) == len(best_name)]
    if len(equally_long) > 1 and best_name != wanted:
        return None
    return best
