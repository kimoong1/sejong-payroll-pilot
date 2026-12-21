"""P31 가상 근태 사례의 기록 누락과 판정 범위."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import unittest
import leave


def seed(contract="A01"):
    return json.loads((Path(__file__).resolve().parents[1]/"data"/(contract+".json")).read_text("utf-8"))


class TestLeaveRules(unittest.TestCase):
    def test_all_cases_are_independent_of_actual_payroll_and_calendar(self):
        a, c = seed(), seed("C01")
        before = deepcopy((a,c))
        admin, kitchen = leave.analyze(a), leave.analyze(c)
        self.assertEqual(before, (a,c))
        self.assertEqual((admin["counts"],kitchen["counts"]),
                         (dict(PAID=3,UNPAID=2,REVIEW=3),dict(PAID=2,UNPAID=3,REVIEW=3)))
        for result, profile in ((admin,a),(kitchen,c)):
            leave.validate(result, profile)
            self.assertTrue(profile["school_term_all_days"])
            self.assertIn("가정",result["calendar"])
            self.assertEqual(len({case["id"] for case in result["cases"]}),8)
            self.assertNotIn("2026-12-25",[case["date"] for case in result["cases"]])
            self.assertNotIn(profile["person_key"],json.dumps(result))
            self.assertTrue(all(not case["autoPay"] and case["amount"] is None for case in result["cases"]))

    def test_missing_any_checked_record_requires_review_even_on_paid_or_unpaid_day(self):
        for code in ("A01","C01"):
            for e in leave._examples(code):
                for i,(doc,value) in enumerate(e.evidence):
                    if value is None:
                        continue
                    records=list(e.evidence)
                    records[i]=(doc,None)
                    case=leave._judge(replace(e,evidence=tuple(records)),code)
                    with self.subTest(job=code,case=e.id,missing=doc):
                        self.assertEqual(case["status"],"REVIEW")
                        self.assertIn(doc,case["missing"])
                        self.assertIsNone(case["amount"])
                        self.assertIs(case["autoPay"],False)

    def test_same_vacation_different_contract_and_agreed_work(self):
        for code,first in (("A01","PAID"),("C01","UNPAID")):
            base,work,unknown=leave.analyze(seed(code))["cases"][:3]
            self.assertEqual([x["status"] for x in (base,work,unknown)],[first,"PAID","REVIEW"])
            self.assertIn("실제 출퇴근 기록",unknown["missing"])
            self.assertIn("근무일 사전 합의",work["facts"])
            self.assertIn("지역협약 제60조",work["basis"][1])
        self.assertIn("결근으로 세지 않습니다",base["reason"])

    def test_statutes_and_supporting_materials_for_annual_leave_and_absence(self):
        annual,unpaid,request,absent,blank=leave.analyze(seed())["cases"][3:]
        self.assertIn("근로기준법 제60조",annual["basis"])
        self.assertIn("근로기준법 제73조",unpaid["basis"])
        self.assertIn("지역협약 제85조",unpaid["basis"])
        self.assertIn("연차 발생·잔여일 대장",request["missing"])
        self.assertEqual(absent["label"],"무급")
        self.assertEqual(blank["label"],"미정")
        self.assertIn("근무상황부·사후 승인",blank["missing"])

    def test_bad_dates_and_duplicate_or_empty_evidence_are_rejected(self):
        original=leave._examples("A01")[0]
        for e in (replace(original,day=25),replace(original,day=26),replace(original,day=23),
                  replace(original,kind="OFF"),replace(original,kind="ABSENT"),
                  replace(original,evidence=()),replace(original,evidence=(("근태",""),)),
                  replace(original,evidence=original.evidence*2)):
            with self.assertRaises(ValueError):
                leave._judge(e,"A01")

    def test_wrong_profile_or_month(self):
        profile=seed()
        for change in (dict(org_id="S02"),dict(contract_id="C01"),dict(contract_id="A02"),
                       dict(month="2027-01"),dict(vacation_work="미확인"),dict(school_term_all_days=False)):
            with self.assertRaises(ValueError):
                leave.analyze(dict(profile,**change))

    def test_review_disguised_as_paid_with_adjusted_totals(self):
        profile=seed()
        result=leave.analyze(profile)
        result["cases"][2].update(status="PAID",label="유급",missing=[])
        result["counts"].update(PAID=4,REVIEW=2)
        with self.assertRaises(ValueError):
            leave.validate(result,profile)

    def test_any_amount_including_zero_or_payment_flag_blocks_publication(self):
        profile=seed()
        for update in (dict(autoPay=True),dict(amount=0),dict(amount=1),dict(amount=-1),
                       dict(checks=[]),dict(basis=[]),dict(id="ABSENCE-DAY")):
            result=leave.analyze(profile)
            result["cases"][-1].update(update)
            with self.assertRaises(ValueError):
                leave.validate(result,profile)
