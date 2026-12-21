"""월 산정 결과와 근무일별 정산의 독립 대조."""
from copy import deepcopy
from datetime import date
from fractions import Fraction
from math import ceil
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from tempfile import TemporaryDirectory
import unittest

import payroll
import service
import settlement


class TestSettlementMath(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.app = PilotFixture(temp.name)

    def setUp(self):
        self.seed = deepcopy(self.app.seed["A01"])
        self.facts = deepcopy(self.app.fixtures["A01"])
        self.result = payroll.calculate(self.facts, self.seed)

    def view(self):
        return settlement.analyze(self.seed, self.facts, self.result, 3, 0)

    def test_work_date_boundary_and_review_only(self):
        self.assertEqual(date.fromisoformat(settlement.PAYDAY).weekday(), 3)
        for d, category in ((16, "BEFORE"), (17, "ON_DATE"), (18, "AFTER")):
            key, _, review = settlement._bucket(f"2026-12-{d}")
            self.assertEqual((key, review), (category, None if d < 17 else "2026-12-31"))
        early, late = self.view()["days"]
        self.assertEqual(early["date"], "2026-12-07")
        self.assertEqual(late["date"], "2026-12-25")
        self.assertEqual(late["minutes"], 600)
        self.assertEqual(late["nightMinutes"], 120)
        self.assertEqual([i["units"] for i in late["items"]], [1200, 720, 120])
        self.assertEqual(late["records"], ["E1225-01", "E1225-03", "E1225-05"])

    def test_month_rounds_once_even_with_three_work_dates_and_same_day_review(self):
        for day in ("17", "18"):
            source = next(x for x in self.facts["실제기록"] if x["기록ID"] == f"E12{day}-03")
            self.facts["실제기록"].append(dict(source, 기록ID=f"E12{day}-04", 구간종류="추가근로",
                시작일시=source["종료일시"], 종료일시=f"2026-12-{day}T16:31"))
        self.result = payroll.calculate(self.facts, self.seed)
        view = self.view()
        early, same, after, late = view["days"]
        self.assertEqual(same["category"], "ON_DATE")
        self.assertEqual(same["reviewDate"], "2026-12-31")
        self.assertEqual(view["onDate"], same["amount"])
        self.assertEqual(view["review"], same["amount"] + after["amount"] + late["amount"])
        self.assertEqual(view["total"], view["fixed"] + early["amount"] + view["review"])
        rate = Fraction(self.result["annual_ordinary"], 209*12*60)
        for pos, weight in enumerate((rate, rate/2)):
            amounts = [d["items"][pos]["amount"] for d in (early, same, after)]
            self.assertEqual(sum(amounts), ceil(weight*92))
            self.assertEqual(sum(amounts[:2]), ceil(weight*91))
        self.assertLess(view["onDate"] + after["amount"], 2*(ceil(rate)+ceil(rate/2)))

    def test_reordering_sources_cannot_change_attribution(self):
        original = self.view()
        for k in ("근무계획", "실제기록", "지급항목"):
            self.facts[k].reverse()
        self.result["days"].reverse()
        self.result["items"].reverse()
        self.assertEqual(self.view(), original)
        keys = [i["key"] for day in original["days"] for i in day["items"]]
        self.assertEqual(len(set(keys)), 5)

    def test_duplicate_record_or_overlap_with_different_id(self):
        rows = self.facts["실제기록"]
        original = next(row for row in rows if row["기록ID"] == "E1225-05")
        for duplicate in (original, dict(original, 기록ID="E1225-09"),
                          dict(original, 기록ID="E1225-08", 시작일시="2026-12-25T23:59")):
            rows.append(duplicate)
            with self.assertRaises(ValueError):
                self.view()
            rows.pop()

    def test_duplicate_plans_days_and_lines(self):
        for rows in (self.facts["근무계획"], self.facts["지급항목"], self.result["items"], self.result["days"]):
            rows.append(deepcopy(rows[0]))
            with self.assertRaises(ValueError):
                self.view()
            rows.pop()

    def test_offsetting_errors_even_with_correct_total(self):
        items = {x["code"]: x for x in self.result["items"]}
        items["NIGHT"]["amount"] -= 1
        items["HOL_ADD"]["amount"] += 1
        with self.assertRaises(ValueError):
            self.view()

    def test_different_month_or_work_duration_fails_reconciliation(self):
        self.facts["meta"][2] = "2027-01"
        with self.assertRaises(ValueError):
            self.view()
        self.facts["meta"][2] = "2026-12"
        next(x for x in self.result["days"] if x["date"] == "2026-12-25")["minutes"] += 1
        with self.assertRaises(ValueError):
            self.view()
