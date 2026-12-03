from __future__ import annotations

from app.domain.models import Plan
from app.domain.money import format_money


def esc(value) -> str:
    return str(value or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def plan_lines(plans: list[Plan]) -> str:
    if not plans:
        return "Платежей со статусом «К оплате» в этом периоде нет."
    lines = []
    for plan in plans:
        when = plan.pay_date.strftime("%d.%m.%Y") if plan.pay_date else "без даты"
        lines.append(
            f"{when} · {esc(plan.company_name)} · {esc(plan.supplier_name)} · "
            f"{esc(plan.doc_type)} №{esc(plan.number)} · {esc(format_money(plan.amount))} {esc(plan.currency or '')}"
        )
    return "\n".join(lines)
