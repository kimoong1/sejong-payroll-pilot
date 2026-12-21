"""월 경계 양쪽에 추가 근로를 심어 주 합계와 12월 귀속액을 독립 대조한다."""
from copy import deepcopy
from datetime import date, timedelta
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import payroll
import service
import weekly


class TestWeeklyMath(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.app = PilotFixture(temp.name)

    def setUp(self):
        self.seed = deepcopy(self.app.seed["A01"])
        self.facts = deepcopy(self.app.fixtures["A01"])
        self.original = payroll.calculate(self.facts,self.seed)

    def calculate(self):
        return weekly.analyze(self.seed,self.facts,payroll.calculate(self.facts,self.seed),1,0)

    def extend(self,mmdd,end):
        events=self.facts["실제기록"]
        normal=next(x for x in events if x["기록ID"]=="E"+mmdd+"-03")
        events.append(dict(normal,기록ID="E"+mmdd+"-04",시작일시=normal["종료일시"],
                           종료일시=normal["종료일시"][:11]+end,구간종류="추가근로"))

    def test_continuous_five_weeks_and_disjoint_amounts(self):
        report=self.calculate()
        days=[d for w in report["weeks"] for d in w["days"]]
        expected=[(date(2026,11,30)+timedelta(days=i)).isoformat() for i in range(35)]
        self.assertEqual([d["date"] for d in days],expected)
        self.assertEqual(sum(d["inMonth"] for d in days),31)
        self.assertEqual(sum(w["minutes"] for w in report["weeks"]),11040)
        self.assertEqual(sum(w["paidBreak"] for w in report["weeks"]),690)
        self.assertEqual([d["date"] for d in days if d["additional"]],["2026-12-07","2026-12-25"])
        for k,value in dict(minutes=10590,paidBreak=660,unpaidBreak=90,holiday=600,
                            night=120,additional=256107,holidayPremium=79825).items():
            self.assertEqual(report[k],value)
            self.assertEqual(sum(d[k] for d in days if d["inMonth"]),value)

    def test_previous_month_extra_and_next_month_holiday_do_not_create_december_pay(self):
        baseline=self.calculate()
        self.extend("1130","17:00")
        # 12월 25일과 같은 10시간 휴일 근로를 1월 1일에 추가한다.
        plans=self.facts["근무계획"]
        src=next(x for x in plans if x["계획ID"]=="P1225")
        jan=next(x for x in plans if x["계획ID"]=="P0101")
        for k in ("예정근로분","예정시작","예정종료","확인상태","승인참조"):
            jan[k]=(src[k].replace("2026-12-25","2027-01-01").replace("2026-12-26","2027-01-02")
                    if isinstance(src[k],str) else src[k])
        events=self.facts["실제기록"]
        holiday=[dict(e,계획ID="P0101",기록ID=e["기록ID"].replace("1225","0101"),
                      시작일시="2027-01-01"+e["시작일시"][10:],
                      종료일시=e["종료일시"].replace("2026-12-25","2027-01-01").replace("2026-12-26","2027-01-02"))
                 for e in events if e["계획ID"]=="P1225"]
        events.extend(holiday)
        report=self.calculate()
        first,last=report["weeks"][0],report["weeks"][-1]
        self.assertEqual((first["minutes"],last["minutes"],last["holiday"],last["night"]),(2280,2400,600,120))
        self.assertEqual((first["monthMinutes"],last["monthMinutes"]),(1800,1800))
        for day in (first["days"][0],last["days"][4]):
            self.assertFalse(day["inMonth"])
            self.assertEqual((day["additional"],day["holidayPremium"]),(0,0))
        for k in weekly.TOTALS:
            self.assertEqual(report[k],baseline[k])
        self.assertEqual(payroll.calculate(self.facts,self.seed)["total"],self.original["total"])

    def test_week_cap_exact_minute_boundaries_and_full_work_records(self):
        for total,excess,over in [(2399,0,0),(2400,0,0),(2401,1,0),(3119,719,0),(3120,720,0),(3121,721,1)]:
            self.assertEqual(weekly._limits(total,2400,720),(excess,over))
        # 4주차 2,400분에 수·목 각 360분, 이어 화요일 1분을 추가한다.
        for day in ("1223","1224"):
            self.extend(day,"22:30")
        exact=self.calculate()["weeks"][3]
        self.assertEqual((exact["minutes"],exact["limitOver"]),(3120,0))
        self.extend("1222","16:31")
        over=self.calculate()["weeks"][3]
        self.assertEqual((over["minutes"],over["excess"],over["limitOver"]),(3121,721,1))
        self.assertIn("휴게 확인",over["days"][2]["flags"])
        self.assertEqual(over["restStatus"],"REVIEW")

    def test_holiday_and_night_are_subsets_even_when_no_weekly_excess(self):
        holiday=self.calculate()["weeks"][3]
        self.assertEqual([holiday[k] for k in ("minutes","holiday","night","excess","scheduled","attended")],
                         [2400,600,120,0,4,4])
        friday=holiday["days"][4]
        self.assertEqual((friday["additional"],friday["holidayPremium"]),(226171,79825))
        self.assertTrue({"휴일근로","휴일 8시간 초과","야간 포함"}<=set(friday["flags"]))
        self.assertEqual((holiday["days"][5]["minutes"],holiday["days"][5]["additional"]),(0,0))

    def test_attendance_unknown_or_incomplete_contract_never_assumes_paid_rest(self):
        weeks=self.calculate()["weeks"]
        self.assertEqual(weeks[-1]["restStatus"],"REVIEW")
        days=weeks[0]["days"]
        for seed in (dict(self.seed,hire_date="2026-12-01"),dict(self.seed,active_through="2026-12-05")):
            self.assertEqual(weekly._rest(days,seed)["restStatus"],"REVIEW")
        days[0]["flags"].append("출근 확인")
        self.assertEqual(weekly._rest(days,self.seed)["attended"],4)
        self.assertEqual(weekly._rest(days,self.seed)["restStatus"],"REVIEW")

    def test_duplicate_plan_day_interval_and_alternate_id_overlap_are_blocked(self):
        for rows in (self.facts["근무계획"],self.facts["실제기록"],self.original["days"],self.original["weeks"]):
            rows.append(deepcopy(rows[0]))
            with self.assertRaises(ValueError):
                weekly.analyze(self.seed,self.facts,self.original,1,0)
            rows.pop()
        events=self.facts["실제기록"]
        events.append(dict(events[0],기록ID="E1130-09"))
        with self.assertRaises(ValueError):
            weekly.analyze(self.seed,self.facts,self.original,1,0)

    def test_order_is_irrelevant_but_missing_day_or_mismatched_total_stops_view(self):
        reference=self.calculate()
        for field in ("근무계획","실제기록","지급항목"):
            self.facts[field].reverse()
        self.assertEqual(self.calculate(),reference)
        for field in ("days","weeks"):
            incomplete=deepcopy(self.original)
            incomplete[field].pop()
            with self.assertRaises(ValueError):
                weekly.analyze(self.seed,self.facts,incomplete,1,0)
        self.original["weeks"][2]["minutes"]+=1
        with self.assertRaises(ValueError):
            weekly.analyze(self.seed,self.facts,self.original,1,0)

    def test_boundary_earning_injection_fails_before_any_netting(self):
        altered=weekly.settlement.analyze(self.seed,self.facts,self.original,1,0)
        altered["days"][0].update(date="2026-11-30",plan="P1130")
        with patch.object(weekly.settlement,"analyze",return_value=altered):
            with self.assertRaises(ValueError):
                self.calculate()
