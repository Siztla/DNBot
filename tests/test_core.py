import sys
import tempfile
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.ai.heuristic import extract_heuristic
from app.ai.llm import from_payload
from app.appscript import row_key
from app.domain.calendar import nearest_payment_day, next_month_day, shift_days
from app.domain.companies import match_company
from app.domain.grounding import apply_threshold, ground
from app.domain.inn import is_valid_inn
from app.domain.models import ST_DUP, ST_PAY, ST_REVIEW, Company, Extracted, Incoming, Supplier
from app.domain.reports import build_report, filter_plans
from app.pipeline import Pipeline
from app.storage.memory import MemoryLedger

PAYER = Company(1, "ООО «ПокерСпот»", "7736050003", "773601001", 10, True, "01.01.2026", "тест")
SUPPLIER = Supplier(1, "ООО «Поставка»", "продукты", "Кухня", "10 дней", "days", 10, None, None, True)
BILL = """Счёт на оплату № 45 от 12.11.2026
Поставщик: ООО «Поставка»
ИНН 7707083893 КПП 770701001
Покупатель: ООО «ПокерСпот»
ИНН 7736050003 КПП 773601001
Всего к оплате: 15 430,50 руб.
В том числе НДС: 2 571,75
Оплатить до 20.11.2026
р/с 40702810900000000001 БИК 044525225
"""
DELIVERY = BILL.replace("Счёт на оплату", "Накладная")


def _incoming(folder: Path, name: str, text: str, message_id: int, when: datetime) -> tuple[Incoming, str]:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    incoming = Incoming(when, "Анна", 10, -100, message_id, name, str(path), "")
    return incoming, text


class DomainTests(unittest.TestCase):
    def test_inn_checksum(self):
        self.assertTrue(is_valid_inn("7707083893"))
        self.assertTrue(is_valid_inn("7736050003"))
        self.assertFalse(is_valid_inn("7701234567"))
        self.assertFalse(is_valid_inn("123"))

    def test_heuristic_bill(self):
        parsed = extract_heuristic(BILL)
        self.assertEqual(parsed.doc_type, "Счёт на оплату")
        self.assertEqual(parsed.number, "45")
        self.assertEqual(parsed.doc_date, date(2026, 11, 12))
        self.assertEqual(parsed.amount, Decimal("15430.50"))
        self.assertEqual(parsed.vat, Decimal("2571.75"))
        self.assertEqual(parsed.currency, "RUB")
        self.assertEqual(parsed.supplier_inn, "7707083893")
        self.assertEqual(parsed.payer_inn, "7736050003")
        self.assertEqual(parsed.supplier_kpp, "770701001")
        self.assertEqual(parsed.payer_kpp, "773601001")
        self.assertIn("Поставка", parsed.supplier_name)
        self.assertIn("ПокерСпот", parsed.payer_name)
        self.assertEqual(parsed.due_date, date(2026, 11, 20))
        self.assertIn("БИК", parsed.bank_details)

    def test_grounding_drops_invented_inn(self):
        parsed = Extracted(payer_inn="7707083893", amount=Decimal("10.00"), confidence={"payer_inn": 0.99, "amount": 0.99})
        cleaned = ground(parsed, "Счёт без реквизитов")
        self.assertIsNone(cleaned.payer_inn)
        self.assertIsNone(cleaned.amount)

    def test_threshold_blocks_weak_fields(self):
        parsed = extract_heuristic("просто письмо без реквизитов")
        gated = apply_threshold(parsed, 0.75)
        self.assertIsNone(gated.doc_type)

    def test_llm_payload_nulls_stay_empty(self):
        parsed = from_payload({"doc_type": "Накладная", "supplier_inn": None, "amount": None, "confidence": {"doc_type": 0.9}})
        self.assertEqual(parsed.doc_type, "Накладная")
        self.assertIsNone(parsed.supplier_inn)
        self.assertIsNone(parsed.amount)

    def test_match_rules(self):
        self.assertIsNone(match_company([PAYER], "7736050003", "ООО ПокерСпот", "773601001").reason)
        self.assertEqual(match_company([PAYER], "5024002119", None, None).reason, "not_found")
        self.assertEqual(match_company([PAYER], None, "ООО ПокерСпот", None).reason, "no_inn")
        renamed = Company(1, "ООО «Другая»", "7736050003", "773601001", 10, True, "", "")
        self.assertEqual(match_company([renamed], "7736050003", "ООО ПокерСпот", None).reason, "name_mismatch")
        wrong_kpp = match_company([PAYER], "7736050003", "ООО ПокерСпот", "773601002")
        self.assertEqual(wrong_kpp.reason, "kpp_mismatch")
        inactive = Company(1, "ООО «ПокерСпот»", "7736050003", "", 10, False, "", "")
        self.assertEqual(match_company([inactive], "7736050003", None, None).reason, "inactive")

    def test_calendar(self):
        self.assertEqual(shift_days(date(2026, 11, 12), 10), date(2026, 11, 22))
        self.assertEqual(next_month_day(date(2026, 12, 3), 5), date(2026, 12, 5))
        self.assertEqual(row_key("ООО Метро"), "metro")
        self.assertEqual(row_key("ИП Восканян Р.С."), "voskanyan")
        self.assertIsNone(row_key("АО Айко лицензия"))
        self.assertEqual(next_month_day(date(2026, 12, 6), 5), date(2027, 1, 5))
        self.assertEqual(nearest_payment_day(date(2026, 11, 25), {1, 4}), date(2026, 11, 26))
        self.assertEqual(nearest_payment_day(date(2026, 11, 26), {4}), date(2026, 11, 26))


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_delivery_enters_plan_by_company_terms(self):
        text = "\n".join(line for line in DELIVERY.splitlines() if "Оплатить до" not in line)
        with tempfile.TemporaryDirectory() as folder:
            incoming, body = _incoming(Path(folder), "nakladnaya.txt", text, 1, datetime(2026, 11, 12, 12, 0))
            ledger = MemoryLedger([PAYER], suppliers=[SUPPLIER])
            outcome = await Pipeline(ledger, "Europe/Moscow").handle(incoming, body)
        self.assertEqual(outcome.document.status, ST_PAY)
        self.assertEqual(outcome.document.pay_date, date(2026, 11, 22))
        self.assertEqual(len(ledger.plans), 1)
        self.assertFalse(outcome.notify_manager)

    async def test_due_conflict_goes_to_manager(self):
        with tempfile.TemporaryDirectory() as folder:
            incoming, body = _incoming(Path(folder), "nakladnaya.txt", DELIVERY, 1, datetime(2026, 11, 12, 12, 0))
            ledger = MemoryLedger([PAYER], suppliers=[SUPPLIER])
            outcome = await Pipeline(ledger, "Europe/Moscow").handle(incoming, body)
        self.assertEqual(outcome.document.status, ST_REVIEW)
        self.assertEqual(outcome.document.review_reason, "due_conflict")
        self.assertEqual(ledger.plans, [])
        self.assertTrue(outcome.notify_manager)

    async def test_bill_uses_supplier_deferral(self):
        text = "\n".join(line for line in BILL.splitlines() if "Оплатить до" not in line)
        with tempfile.TemporaryDirectory() as folder:
            incoming, body = _incoming(Path(folder), "schet.txt", text, 2, datetime(2026, 11, 25, 9, 0))
            ledger = MemoryLedger([PAYER], suppliers=[SUPPLIER])
            outcome = await Pipeline(ledger, "Europe/Moscow").handle(incoming, body)
        self.assertEqual(outcome.document.status, ST_PAY)
        self.assertEqual(outcome.document.pay_date, date(2026, 11, 22))

    async def test_unknown_supplier_is_not_guessed(self):
        text = BILL.replace("ООО «Поставка»", "ООО «Неизвестный»")
        with tempfile.TemporaryDirectory() as folder:
            incoming, body = _incoming(Path(folder), "schet.txt", text, 3, datetime(2026, 11, 25, 9, 0))
            ledger = MemoryLedger([PAYER], suppliers=[SUPPLIER])
            outcome = await Pipeline(ledger, "Europe/Moscow").handle(incoming, body)
        self.assertEqual(outcome.document.review_reason, "supplier_not_found")
        self.assertIsNone(outcome.document.pay_date)
        self.assertNotIn("Добавить новое юридическое лицо?", outcome.manager_text)
        self.assertEqual(ledger.plans, [])

    async def test_directory_down_does_not_offer_a_new_company(self):
        with tempfile.TemporaryDirectory() as folder:
            incoming, body = _incoming(Path(folder), "schet.txt", BILL, 4, datetime(2026, 11, 25, 9, 0))
            ledger = MemoryLedger([PAYER], available=False, suppliers=[SUPPLIER])
            outcome = await Pipeline(ledger, "Europe/Moscow").handle(incoming, body)
        self.assertEqual(outcome.document.review_reason, "directory_unavailable")
        self.assertNotIn("Добавить новое юридическое лицо?", outcome.manager_text)

    async def test_same_file_is_duplicate_but_bill_and_delivery_are_not(self):
        delivery = "\n".join(line for line in DELIVERY.splitlines() if "Оплатить до" not in line)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first, first_text = _incoming(root, "one.txt", delivery, 1, datetime(2026, 11, 12, 12, 0))
            bill_text = "\n".join(line for line in BILL.splitlines() if "Оплатить до" not in line)
            second, second_text = _incoming(root, "two.txt", bill_text, 2, datetime(2026, 11, 25, 9, 0))
            again, again_text = _incoming(root, "one-copy.txt", delivery, 3, datetime(2026, 11, 12, 13, 0))
            again.local_path = first.local_path
            ledger = MemoryLedger([PAYER], suppliers=[SUPPLIER])
            pipeline = Pipeline(ledger, "Europe/Moscow")
            await pipeline.handle(first, first_text)
            bill = await pipeline.handle(second, second_text)
            duplicate = await pipeline.handle(again, again_text)
        self.assertEqual(bill.document.status, ST_PAY)
        self.assertEqual(duplicate.document.status, ST_DUP)
        self.assertEqual(len([plan for plan in ledger.plans if plan.status == ST_PAY]), 2)

    async def test_repeated_message_is_not_processed_twice(self):
        text = "\n".join(line for line in DELIVERY.splitlines() if "Оплатить до" not in line)
        with tempfile.TemporaryDirectory() as folder:
            incoming, body = _incoming(Path(folder), "nakladnaya.txt", text, 1, datetime(2026, 11, 12, 12, 0))
            ledger = MemoryLedger([PAYER], suppliers=[SUPPLIER])
            pipeline = Pipeline(ledger, "Europe/Moscow")
            await pipeline.handle(incoming, body)
            second = await pipeline.handle(incoming, body)
        self.assertEqual(len(ledger.documents), 1)
        self.assertIn("уже обработан", second.chat_text)

    def test_report_splits_currencies(self):
        from app.domain.models import Plan

        plans = [
            Plan(1, date(2026, 11, 24), "А", "Б", "Счёт на оплату", "1", Decimal("10.00"), "RUB", ST_PAY, ""),
            Plan(2, date(2026, 11, 24), "А", "Б", "Счёт на оплату", "2", Decimal("3.00"), "USD", ST_PAY, ""),
            Plan(3, date(2026, 11, 20), "А", "Б", "Счёт на оплату", "3", Decimal("5.00"), "RUB", ST_PAY, ""),
        ]
        text = build_report(today=date(2026, 11, 24), received_today=[], plans=plans, open_reviews=2)
        self.assertIn("Ожидают проверки: 2", text)
        self.assertIn("Просрочено: 1", text)
        today = filter_plans(plans, today=date(2026, 11, 24), start=date(2026, 11, 24), end=date(2026, 11, 24))
        self.assertEqual([plan.document_id for plan in today], [1, 2])


class StorageTests(unittest.IsolatedAsyncioTestCase):
    async def test_sqlite_roundtrip_and_confirm(self):
        from app.actions import confirm_document
        from app.storage.service import ServiceLedger
        from app.storage.sqlite_store import SqliteStore

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            incoming, body = _incoming(root, "nakladnaya.txt", DELIVERY, 9, datetime(2026, 11, 12, 12, 0))
            ledger = MemoryLedger([PAYER], suppliers=[SUPPLIER])
            outcome = await Pipeline(ledger, "Europe/Moscow").handle(incoming, body)
            self.assertEqual(outcome.document.review_reason, "due_conflict")
            text = await confirm_document(ledger, outcome.document.id, "тест", "Europe/Moscow")
            self.assertIn("включён в план", text)
            self.assertEqual(len(ledger.plans), 1)

            store = SqliteStore(str(root / "bot.sqlite"), "Europe/Moscow")
            service = ServiceLedger(store, None)
            await service.save_document(outcome.document, remote=False)
            loaded = await service.by_id(outcome.document.id)
            self.assertEqual(loaded.extracted.amount, outcome.document.extracted.amount)
            self.assertEqual(loaded.pay_date, outcome.document.pay_date)

    async def test_calendar_supplier_deferral_is_applied(self):
        from app.domain.suppliers import parse_deferral
        from app.storage.service import ServiceLedger
        from app.storage.sqlite_store import SqliteStore

        self.assertEqual(parse_deferral("14 дней/70 тыс."), ("days", 14, 70000, None))
        self.assertEqual(parse_deferral("предоплата"), ("days", 0, None, None))
        self.assertEqual(parse_deferral("5 числа текущего месяца")[0], "fixed_day")
        text = "\n".join(
            line for line in BILL.replace("ООО «Поставка»", "ООО «Метро»").splitlines() if "Оплатить до" not in line
        )
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            store = SqliteStore(str(root / "bot.sqlite"), "Europe/Moscow")
            service = ServiceLedger(store, None)
            incoming, body = _incoming(root, "schet.txt", text, 2, datetime(2026, 11, 25, 9, 0))
            outcome = await Pipeline(service, "Europe/Moscow").handle(incoming, body)
        self.assertEqual(outcome.document.status, ST_PAY)
        self.assertEqual(outcome.document.company_name, "ООО Метро")
        self.assertEqual(outcome.document.pay_date, date(2026, 11, 26))

    async def test_company_directory_lives_in_sqlite(self):
        from app.actions import add_company
        from app.storage.service import ServiceLedger
        from app.storage.sqlite_store import SqliteStore

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            store = SqliteStore(str(root / "bot.sqlite"), "Europe/Moscow")
            service = ServiceLedger(store, None)
            await add_company(service, None, PAYER.name, PAYER.inn, PAYER.kpp, PAYER.payment_days, "тест", "Europe/Moscow")
            incoming, body = _incoming(root, "schet.txt", BILL, 2, datetime(2026, 11, 25, 9, 0))
            outcome = await Pipeline(service, "Europe/Moscow").handle(incoming, body)
            plans = await service.list_plans()
        self.assertEqual(outcome.document.review_reason, "supplier_not_found")
        self.assertEqual(plans, [])


if __name__ == "__main__":
    unittest.main()
