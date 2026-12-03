from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from app.domain.models import ST_PAY, Document, Plan
from app.domain.money import format_money


def _sums(plans: list[Plan]) -> str:
    buckets: dict[str, Decimal] = {}
    for plan in plans:
        if plan.amount is None:
            continue
        key = plan.currency or "валюта не указана"
        buckets[key] = buckets.get(key, Decimal("0.00")) + plan.amount
    if not buckets:
        return "нет сумм"
    return "; ".join(f"{format_money(amount)} {code}" for code, amount in sorted(buckets.items()))


def build_report(
    *,
    today: date,
    received_today: list[Document],
    plans: list[Plan],
    open_reviews: int,
) -> str:
    open_plans = [plan for plan in plans if plan.status == ST_PAY and plan.pay_date]
    today_plans = [plan for plan in open_plans if plan.pay_date == today]
    week_end = today + timedelta(days=6)
    week_plans = [plan for plan in open_plans if today <= plan.pay_date <= week_end]
    month_end = today + timedelta(days=30)
    month_plans = [plan for plan in open_plans if today <= plan.pay_date <= month_end]
    overdue = [plan for plan in open_plans if plan.pay_date < today]
    received_sum = _sums(
        [
            Plan(0, None, "", "", "", "", doc.extracted.amount, doc.extracted.currency, "", "")
            for doc in received_today
        ]
    )
    lines = [
        "Сводка DNBot",
        f"Документов получено сегодня: {len(received_today)}",
        f"Сумма полученных документов: {received_sum}",
        f"К оплате сегодня: {len(today_plans)} ({_sums(today_plans)})",
        f"К оплате на 7 дней: {len(week_plans)} ({_sums(week_plans)})",
        f"К оплате на 30 дней: {len(month_plans)} ({_sums(month_plans)})",
        f"Ожидают проверки: {open_reviews}",
        f"Просрочено: {len(overdue)} ({_sums(overdue)})",
    ]
    return "\n".join(lines)


def filter_plans(plans: list[Plan], *, today: date, start: date, end: date | None) -> list[Plan]:
    chosen = []
    for plan in plans:
        if plan.status != ST_PAY or plan.pay_date is None:
            continue
        if end is None:
            if plan.pay_date < start:
                chosen.append(plan)
            continue
        if start <= plan.pay_date <= end:
            chosen.append(plan)
    return sorted(chosen, key=lambda plan: (plan.pay_date, plan.document_id))
