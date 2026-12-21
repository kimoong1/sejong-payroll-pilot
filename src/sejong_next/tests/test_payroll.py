"""입력과 기대값을 별도로 작성한 급여 계산 회귀시험. 실제 인적 자료를 사용하지 않는다."""

from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
import unittest

from payroll import calculate


def sample(contract="A01"):
    seed = json.loads((Path(__file__).resolve().parents[1] / "data" / (contract + ".json"))
                      .read_text(encoding="utf-8-sig"))
    data = {"meta": ["S01", contract, "2026-12", seed["versions"]["batch"], seed["versions"]["template"]],
            "근무계획": [], "실제기록": [], "지급항목": [], "보험고지": []}
    for i in range(35):
        day = date(2026, 11, 30) + timedelta(days=i)
        key = day.strftime("%m%d")
        stamp = day.isoformat() + "T"
        intervals = []
        kind, planned, rest, approval = "공휴일", 0, 0, "NONE"
        if key == "1225":
            planned, approval = 600, "AP-25"
            intervals = [("13:00", "17:00", "휴일근로"), ("17:00", "17:30", "무급휴게"),
                         ("17:30", "21:30", "휴일근로"), ("21:30", "22:00", "무급휴게"),
                         ("22:00", "24:00", "휴일근로")]
        elif day.weekday() >= 5:
            kind = "휴무일" if day.weekday() == 5 else "주휴예정"
        elif key != "0101":
            kind, planned, rest, approval = "근무일", 450, 30, "AP-N"
            intervals = [("08:30", "12:00", "근로"), ("12:00", "12:30", "유급휴게"),
                         ("12:30", "16:30", "근로")]
            if key == "1207":
                approval = "AP-07"
                intervals += [("16:30", "17:00", "무급휴게"), ("17:00", "18:30", "추가근로")]
        data["근무계획"].append({
            "계획ID": "P"+key, "날짜": day.isoformat(), "요일": "월화수목금토일"[day.weekday()],
            "일구분": kind, "예정시작": stamp + intervals[0][0] if intervals else None,
            "예정종료": ("2026-12-26T00:00" if key == "1225" else stamp + "16:30") if intervals else None,
            "예정근로분": planned, "유급휴게분": rest, "승인참조": approval,
            "확인상태": "근무확인" if intervals else "무근무확인"})
        for j, (a, b, category) in enumerate(intervals, 1):
            data["실제기록"].append({
                "기록ID": f"E{key}-{j:02}", "계획ID": "P"+key, "시작일시": stamp+a,
                "종료일시": "2026-12-26T00:00" if b == "24:00" else stamp+b,
                "구간종류": category, "유급": "N" if category == "무급휴게" else "Y",
                "자유이용": "Y" if "휴게" in category else "해당없음", "승인참조": approval})
    lines = [("BASE", "기본급", 2144500), ("SERVICE", "근속수당", 164000)]
    if contract == "A01":
        lines.append(("ADMIN", "특수업무수당", 50000))
    else:
        lines += [("RISK", "위험수당", 70000), ("HYGIENE", "위생수당", 30000)]
    rates = ((19957, 9979, 133041, 79825, 13305) if contract == "A01"
             else (20315, 10158, 135433, 81260, 13544))
    lines += [("MEAL", "정액급식비", 160000), ("EXTRA", "평일 추가 기본분", rates[0]),
              ("OT", "평일 연장 가산", rates[1]), ("HOL_BASE", "휴일 근로대가", rates[2]),
              ("HOL_ADD", "휴일 가산", rates[3]), ("NIGHT", "야간 가산", rates[4]),
              ("BONUS", "상여금", 500000)]
    for i, (code, name, amount) in enumerate(lines, 1):
        plan = "P1207" if code in ("OT", "EXTRA") else "P1225" if code in ("HOL_BASE", "HOL_ADD", "NIGHT") else None
        data["지급항목"].append({"지급행ID": f"L{i:02}", "항목코드": code, "항목명": name, "명세 사유": "",
                              "계획ID": plan, "명세액": amount, "기지급액": 0, "원지급ID": None})
    notices = [("NPS", "국민연금", 142500, 142500), ("NHIS", "건강보험", 107850, 107850),
               ("LTC", "장기요양", 14170, 14170), ("EI", "고용보험", 27000, 52500),
               ("WCI", "산재보험", 0, 28800)]
    for i, (code, name, employee, employer) in enumerate(notices, 1):
        data["보험고지"].append({"고지ID": f"N{i:02}", "보험코드": code, "보험명": name,
                              "귀속월": "2026-12", "종류": "당월", "차수": 1,
                              "본인고지액": employee, "기관고지액": employer})
    return data, seed


def event(data, key):
    return next(r for r in data["실제기록"] if r["기록ID"] == key)


def item(result, code):
    return next(r for r in result["items"] if r["code"] == code)


def expected_amount(annual, minutes, half_units=2):
    """십진 시급과 독립적으로 정수 분수에서 항목별 원 단위 올림을 검증한다."""
    numerator = annual * minutes * half_units
    denominator = 12 * 209 * 60 * 2
    return (numerator + denominator - 1) // denominator


class PayrollTests(unittest.TestCase):
    def setUp(self):
        self.data, self.seed = sample()

    def test_both_contracts_reconciliation_and_correction(self):
        cases = (
            ("A01", 33366500, "13304.027113", (3274607, 103109, 256107),
             (3284585, 106435, 266085), {"L05": 6652, "L06": 3326}, (26609, 13305)),
            ("C01", 33966500, "13543.261563", (3329210, 104962, 260710),
             (3339368, 108348, 270868), {"L06": 6772, "L07": 3386}, (27087, 13544)),
        )
        for contract, annual, hourly, base, corrected, gaps, corrected_items in cases:
            with self.subTest(contract=contract):
                data, seed = sample(contract)
                original = deepcopy((data, seed))
                a = calculate(data, seed)
                self.assertEqual((data, seed), original)
                self.assertEqual((a["total"], a["declared"], a["issues"]), (base[0], base[0], []))
                self.assertEqual((a["minutes"], a["premium"], a["additional"]), (10590, *base[1:]))
                self.assertEqual((a["employee"], a["employer"]), (291520, 345820))
                self.assertEqual((a["hourly"], a["annual_ordinary"], a["margin"]), (hourly, annual, 151620))
                self.assertEqual((a["annual_hours"], a["annual_holiday"], a["included"]), (2508, 2144500, 2308500))
                self.assertEqual(a["monthly_regular"], 2518500 if contract == "A01" else 2568500)
                self.assertFalse(a["real_payroll_enabled"])
                self.assertEqual(a["agreement_digest"], seed["agreement"]["source_sha256"])
                self.assertEqual((a["statutory_ot_min"], a["school_ot_min"]), (60, 90))
                self.assertEqual(a["statutory_ot_won"], expected_amount(annual, 60, 1))
                self.assertEqual(a["school_ot_won"], expected_amount(annual, 90, 1))
                self.assertEqual(a["local_increment"], a["school_ot_won"] - a["statutory_ot_won"])
                self.assertEqual(a["holiday_overlap_review_won"], expected_amount(annual, 120, 1))
                self.assertEqual((a["items"][-1]["code"], a["items"][-1]["amount"]), ("BONUS", 500000))
                self.assertEqual(annual, (a["total"] - a["additional"] - 500000)*12 + 1000000 + 2144500)
                for name, minutes, half_units in (("EXTRA", 90, 2), ("OT", 90, 1), ("HOL_BASE", 600, 2),
                                                   ("HOL_ADD", 480 + 120*2, 1), ("NIGHT", 120, 1)):
                    self.assertEqual(item(a, name)["amount"], expected_amount(annual, minutes, half_units))
                self.assertEqual(json.loads(json.dumps(a)), a)
                for line in a["items"]:
                    if line["code"] in ("EXTRA", "OT", "HOL_BASE", "HOL_ADD", "NIGHT"):
                        self.assertRegex(line["formula"], r"^=ROUNDUP\([0-9.+*/() -]+,0\)$")
                    else:
                        self.assertRegex(line["formula"], r"^=[0-9.+*/() -]+$")
                self.assertIn("90/60", item(a, "OT")["formula"])
                event(data, "E1207-05")["종료일시"] = "2026-12-07T19:00"
                b = calculate(data, seed)
                self.assertEqual((b["minutes"], b["total"], b["premium"], b["additional"]), (10620, *corrected))
                self.assertEqual((b["statutory_ot_min"], b["school_ot_min"]), (90, 120))
                self.assertEqual({x["id"]: x["diff"] for x in b["items"] if x["diff"]}, gaps)
                self.assertEqual(len(b["issues"]), 2)
                self.assertEqual((item(b, "EXTRA")["amount"], item(b, "OT")["amount"]), corrected_items)
                for line in data["지급항목"]:
                    if line["항목코드"] in ("EXTRA", "OT"):
                        line["명세액"] = corrected_items[0 if line["항목코드"] == "EXTRA" else 1]
                c = calculate(data, seed)
                self.assertEqual((c["total"], c["diff"], c["issues"]), (corrected[0], 0, []))

    def test_day_and_week_boundaries(self):
        r = calculate(self.data, self.seed)
        self.assertEqual(len(r["days"]), 35)
        days = {d["date"]: d for d in r["days"] if d["in_month"]}
        self.assertEqual(len(days), 31)
        self.assertEqual(sum(d["kind"] == "근무일" for d in days.values()), 22)
        ordinary, special = days["2026-12-07"], days["2026-12-25"]
        self.assertEqual((ordinary["paid"], ordinary["minutes"], ordinary["extra"], ordinary["overtime"]),
                         (570, 540, 90, 60))
        self.assertEqual((special["minutes"], special["holiday"], special["night"], special["overtime"]),
                         (600, 600, 120, 0))
        self.assertEqual([w["minutes"] for w in r["weeks"]], [2250, 2340, 2250, 2400, 1800])
        self.assertEqual([item(r, k)["amount"] for k in ("HOL_BASE", "HOL_ADD", "NIGHT")],
                         [133041, 79825, 13305])

    def test_change_time_by_one_minute_and_shuffle(self):
        self.data["실제기록"].reverse()
        self.data["근무계획"].reverse()
        event(self.data, "E1207-05")["종료일시"] = "2026-12-07T18:31"
        r = calculate(self.data, self.seed)
        self.assertEqual((r["total"], r["diff"]), (3274938, 331))
        self.assertEqual(item(r, "OT")["amount"], 10089)
        self.assertEqual(item(r, "EXTRA")["amount"], 20178)

    def test_variable_shift_under_daily_threshold(self):
        for minutes in (1, 15, 29, 30, 31):
            with self.subTest(minutes=minutes):
                event(self.data, "E1207-05")["종료일시"] = f"2026-12-07T17:{minutes:02}"
                r = calculate(self.data, self.seed)
                self.assertEqual((r["statutory_ot_min"], r["school_ot_min"]), (max(0, minutes-30), minutes))
                self.assertEqual(item(r, "EXTRA")["amount"], expected_amount(33366500, minutes))
                self.assertEqual(item(r, "OT")["amount"], expected_amount(33366500, minutes, 1))

    def test_holiday_under_eight_hours(self):
        plan = next(x for x in self.data["근무계획"] if x["계획ID"] == "P1225")
        plan.update({"예정종료": "2026-12-25T21:00", "예정근로분": 450})
        event(self.data, "E1225-03")["종료일시"] = "2026-12-25T21:00"
        self.data["실제기록"] = [r for r in self.data["실제기록"] if r["기록ID"] not in ("E1225-04", "E1225-05")]
        r = calculate(self.data, self.seed)
        self.assertEqual([item(r, k)["amount"] for k in ("HOL_BASE", "HOL_ADD", "NIGHT")],
                         [99781, 49891, 0])
        self.assertEqual(r["holiday_overlap_review_won"], 0)

    def test_overlap_gap_and_invalid_dates(self):
        for key, value in (("시작일시", "2026-12-07T16:59"), ("시작일시", "2026-12-07T17:01"),
                           ("종료일시", "2026-12-07T17:00"), ("종료일시", "2026-12-07T18:30:10"),
                           ("종료일시", "2026-12-08T00:01"), ("종료일시", "2026-13-45T00:01"),
                           ("구간종류", "근로"), ("계획ID", "P1206"), ("승인참조", "NONE")):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                data = deepcopy(self.data)
                event(data, "E1207-05")[key] = value
                calculate(data, self.seed)

    def test_break_controls(self):
        event(self.data, "E1207-04")["종료일시"] = "2026-12-07T16:59"
        event(self.data, "E1207-05")["시작일시"] = "2026-12-07T16:59"
        self.assertTrue(any("휴게시간" in x for x in calculate(self.data, self.seed)["issues"]))
        event(self.data, "E1207-02")["자유이용"] = "N"
        with self.assertRaises(ValueError):
            calculate(self.data, self.seed)

    def test_weekly_limit_does_not_double_daily_premium(self):
        event(self.data, "E1207-05")["종료일시"] = "2026-12-07T23:00"
        for day in ("1208", "1209"):
            for index in ("04", "05"):
                row = deepcopy(event(self.data, "E1207-"+index))
                row.update({"계획ID": "P"+day, "기록ID": "E"+day+"-"+index, "승인참조": "AP-N"})
                for field in ("시작일시", "종료일시"):
                    row[field] = row[field].replace("-07T", "-"+day[-2:]+"T")
                self.data["실제기록"].append(row)
        r = calculate(self.data, self.seed)
        self.assertEqual(r["weeks"][1]["excess"], 930)
        self.assertEqual(sum(d["overtime"] for d in r["days"]), 990)
        self.assertEqual(item(r, "OT")["amount"], expected_amount(33366500, 1080, 1))
        self.assertTrue(any("주간 한도" in x for x in r["issues"]))

    def test_missing_or_repeated_inputs(self):
        for name in ("근무계획", "실제기록", "지급항목", "보험고지"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                data = deepcopy(self.data)
                data[name].append(data[name][0].copy())
                calculate(data, self.seed)
        for name in ("근무계획", "실제기록", "지급항목"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                data = deepcopy(self.data)
                data[name].pop(0)
                calculate(data, self.seed)

    def test_rate_limits_and_changed_basis(self):
        basis = self.seed["insurance"]["basis_won"]
        basis["NPS"] = 3000001
        with self.assertRaises(ValueError):
            calculate(self.data, self.seed)
        basis.update({"NPS": 1000, "NHIS": 1, "EI": 3200000, "WCI": 3100000})
        r = calculate(self.data, self.seed)
        self.assertEqual([i["employee"] for i in r["insurance"]], [19470, 10080, 1320, 28800, 0])
        self.assertEqual(r["insurance"][-1]["employer"], 29760)
        basis.update({"NPS": 10000000, "NHIS": 200000000})
        r = calculate(self.data, self.seed)
        self.assertEqual(r["insurance"][0]["employee"], 313020)
        self.assertEqual(r["insurance"][1]["employee"], 4591740)
        self.assertTrue(r["issues"])

    def test_insurance_unrounded_and_zero_vs_missing(self):
        r = calculate(self.data, self.seed)
        self.assertEqual(sum(Decimal(x["raw_employee"]) for x in r["insurance"]), Decimal("291521.49"))
        self.assertEqual(sum(Decimal(x["raw_employer"]) for x in r["insurance"]), Decimal("345821.49"))
        self.assertEqual(r["insurance"][-1]["notice_employee"], 0)
        self.data["보험고지"][-1]["본인고지액"] = None
        r = calculate(self.data, self.seed)
        self.assertEqual(len(r["issues"]), 1)
        self.assertIsNone(r["insurance"][-1]["notice_employee"])
        self.data["보험고지"].clear()
        r = calculate(self.data, self.seed)
        self.assertEqual((r["employee"], r["employer"]), (291520, 345820))
        self.assertTrue(r["issues"])
        self.assertTrue(all(i["notice_employer"] is None for i in r["insurance"]))

    def test_offsetting_discrepancies_remain_blocking(self):
        self.data["지급항목"][0]["명세액"] += 1
        self.data["지급항목"][1]["명세액"] -= 1
        self.data["보험고지"][0]["기관고지액"] += 1
        self.data["보험고지"][0]["본인고지액"] -= 1
        r = calculate(self.data, self.seed)
        self.assertEqual((r["diff"], len(r["issues"])), (0, 4))

    def test_prior_payment_separated(self):
        self.data["지급항목"][6].update({"기지급액": 45000, "원지급ID": "TEST"})
        r = calculate(self.data, self.seed)
        self.assertEqual((r["diff"], item(r, "HOL_BASE")["balance"]), (0, 88041))
        self.assertTrue(r["issues"])

    def test_price_change_and_step_cap(self):
        data, seed = sample("C01")
        for key, value in (("meal", 150000), ("risk", 50000), ("hygiene", 0)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                wrong = deepcopy(seed)
                wrong["wage"][key] = value
                calculate(data, wrong)
        # 가상 단가 자체의 변조와 명세서만 구 단가인 경우를 구분한다.
        data["지급항목"][4]["명세액"] = 150000
        r = calculate(data, seed)
        self.assertEqual((r["total"], r["diff"], len(r["issues"])), (3329210, 10000, 1))
        self.assertEqual(item(r, "MEAL")["diff"], 10000)
        self.seed["wage"]["approved_steps"] = 25
        r = calculate(self.data, self.seed)
        self.assertEqual((item(r, "SERVICE")["amount"], item(r, "ADMIN")["amount"]), (984000, 50000))
        self.assertEqual(r["annual_ordinary"], 43206500)
        self.assertEqual(item(r, "OT")["amount"], 12921)
        self.assertTrue(any("산입액" in msg for msg in r["issues"]))

    def test_reject_unsafe_contract_and_denominator(self):
        for field, value in (("production_enabled", True), ("hour_divisor", 0), ("risk", 50000),
                             ("full_month_ratio", [1, 2]), ("risk_eligible", True), ("admin", False),
                             ("admin", 40000), ("service_step", 40000), ("step_cap", 25),
                             ("monthly_basic", 2066000), ("annual_bonus", 0), ("annual_holiday", 1850000)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                seed = deepcopy(self.seed)
                seed["wage"][field] = value
                calculate(self.data, seed)
        for key in ("daily_extra", "holiday_first", "holiday_later", "night"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                seed = deepcopy(self.seed)
                seed["wage"]["premium_rates"][key] = "0.49"
                calculate(self.data, seed)
        for key in ("annual_bonus", "annual_holiday"):
            with self.subTest(missing=key), self.assertRaises(ValueError):
                seed = deepcopy(self.seed)
                del seed["wage"][key]
                calculate(self.data, seed)
        for key, value in (("signed", "2025-02-11"), ("initial_end", "2026-12-31"),
                           ("policy_month", "2026-11"), ("bonus_month", 7),
                           ("employment_at_signing", False), ("full_service_second_half", False),
                           ("coverage_confirmed_demo", False), ("budget_approved_demo", False),
                           ("school", False), ("renewal_basis", None), ("source_sha256", "0"*64)):
            with self.subTest(agreement=key), self.assertRaises(ValueError):
                seed = deepcopy(self.seed)
                seed["agreement"][key] = value
                calculate(self.data, seed)
        for key in ("full_service_second_half", "coverage_confirmed_demo"):
            with self.subTest(missing_confirmation=key), self.assertRaises(ValueError):
                seed = deepcopy(self.seed)
                del seed["agreement"][key]
                calculate(self.data, seed)
        for key, value in (("hire_date", "2026-02-12"), ("school_term_all_days", False),
                           ("full_month", False), ("active_through", "2026-12-16")):
            with self.subTest(contract=key), self.assertRaises(ValueError):
                seed = deepcopy(self.seed)
                seed[key] = value
                calculate(self.data, seed)
        self.data["meta"][1] = "C01"
        with self.assertRaises(ValueError):
            calculate(self.data, self.seed)

    def test_reject_invalid_amounts_and_do_not_echo_user_text(self):
        for value in (-1, None, 1.5, True, "민감자료"):
            with self.subTest(value=value), self.assertRaises(ValueError) as error:
                self.data["지급항목"][0]["명세액"] = value
                calculate(self.data, self.seed)
            self.assertNotIn("민감자료", str(error.exception))
        self.data["지급항목"][0].update({"명세액": 1, "항목명": "=민감자료"})
        with self.assertRaises(ValueError) as error:
            calculate(self.data, self.seed)
        self.assertNotIn("민감자료", str(error.exception))


if __name__ == "__main__":
    unittest.main()
