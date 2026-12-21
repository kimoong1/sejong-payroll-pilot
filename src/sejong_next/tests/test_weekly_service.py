"""주휴 달력과 선택한 검산판의 시간·수당, 발행 기록과 원장 보존을 검사한다."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date, timedelta
from hashlib import sha256
from io import BytesIO
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import service
if __package__:
    from . import test_ledger as ledger
else:
    import test_ledger as ledger


def query(job, batch, revision=1):
    return dict(contract=job, id=batch, revision=revision)


class TestWeeklyService(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    edit = ledger.TestLedger.edit
    current = ledger.TestLedger.current
    rejected = ledger.TestLedger.rejected

    def snapshot(self, audit=True):
        with self.app.tx(False) as db:
            rows = (line for line in db.iterdump()
                    if audit or not line.startswith('INSERT INTO "events"'))
            return sha256("\n".join(rows).encode()).hexdigest()

    def blocked(self, role, q, status):
        with self.rejected(status):
            self.app.weekly(role, q)
        with self.rejected(status):
            self.app.export(role, "weekly-export", q)

    def check_calendar(self, q, result, revised=False):
        job = q["contract"]
        self.assertEqual({k: result[k] for k in q}, q)
        self.assertEqual(result["job"], self.app.seed[job]["job"])
        self.assertEqual((result["month"], result["version"]), ("2026-12", "S01-WEEK-01"))
        self.assertIs(result["readOnly"], True)
        self.assertTrue(result["notes"] and all(n.strip() for n in result["notes"]))
        self.assertEqual((result["threshold"], result["limit"]), (2400, 720))
        if job == "A01":
            early, late, premium = (39_914 if revised else 29_936), 226_171, 79_825
        else:
            early, late, premium = (40_631 if revised else 30_473), 230_237, 81_260
        weeks = result["weeks"]
        self.assertEqual(len(weeks), 5)
        days = [day for w in weeks for day in w["days"]]
        self.assertEqual([d["date"] for d in days],
                         [(date(2026, 11, 30) + timedelta(days=n)).isoformat() for n in range(35)])
        self.assertEqual([d["date"] for d in days if not d["inMonth"]],
                         ["2026-11-30", "2027-01-01", "2027-01-02", "2027-01-03"])
        self.assertEqual([w["minutes"] for w in weeks], [2250, 2370 if revised else 2340, 2250, 2400, 1800])
        self.assertEqual([w["paidBreak"] for w in weeks], [150, 150, 150, 120, 120])
        self.assertEqual([w["unpaidBreak"] for w in weeks], [0, 30, 0, 60, 0])
        self.assertEqual([w["scheduled"] for w in weeks], [5, 5, 5, 4, 4])
        self.assertEqual([w["restStatus"] for w in weeks], ["ASSUMED"]*4 + ["REVIEW"])
        self.assertEqual([w["restLabel"] for w in weeks], ["유급 가정"]*4 + ["확인 필요"])
        self.assertEqual([w["additional"] for w in weeks], [0, early, 0, late, 0])
        fields = ("minutes", "paidBreak", "unpaidBreak", "holiday", "night", "additional", "holidayPremium")
        for w in weeks:
            rows = w["days"]
            self.assertEqual(len(rows), 7)
            self.assertEqual((w["start"], w["end"]), (rows[0]["date"], rows[6]["date"]))
            self.assertEqual(rows[-1]["kind"], "주휴예정")
            self.assertEqual(w["scheduled"], w["attended"])
            self.assertTrue(w["restReason"].strip())
            self.assertEqual((w["excess"], w["limitOver"]), (0, 0))
            self.assertEqual(w["monthMinutes"], sum(d["minutes"] for d in rows if d["inMonth"]))
            for key in fields:
                self.assertEqual(w[key], sum(d[key] for d in rows), (w["start"], key))
        monthly = (10620 if revised else 10590, 660, 90, 600, 120, early+late, premium)
        for key, expected in zip(fields, monthly, strict=True):
            self.assertEqual(result[key], expected, key)
            self.assertEqual(sum(d[key] for d in days if d["inMonth"]), expected, key)
        self.assertEqual(sum(w["minutes"] for w in weeks), result["minutes"] + 450)
        self.assertEqual(sum(w["monthMinutes"] for w in weeks), result["minutes"])
        self.assertTrue(all(d["additional"] == d["holidayPremium"] == 0 for d in days if not d["inMonth"]))
        self.assertEqual((days[0]["minutes"], days[0]["paidBreak"], weeks[0]["monthMinutes"]), (450, 30, 1800))
        self.assertEqual((days[7]["date"], days[7]["extra"]), ("2026-12-07", 120 if revised else 90))
        holiday = days[25]
        self.assertEqual((holiday["date"], holiday["kind"], holiday["minutes"], holiday["night"]),
                         ("2026-12-25", "공휴일", 600, 120))
        self.assertEqual((holiday["additional"], holiday["holidayPremium"]), (late, premium))
        self.assertEqual(days[26]["minutes"], 0)
        self.assertTrue(holiday["flags"] and days[7]["flags"])
        self.assertEqual(days[32]["kind"], "공휴일")

    def test_pending_and_first_approval_are_pure_read_only_views_for_both_roles(self):
        for job in ("A01", "C01"):
            batch = self.upload(job)
            before = self.snapshot()
            self.assertIs(self.current(job)["weeklyReady"], True)
            draft = query(job, batch, 0)
            self.blocked("approver", query(job, batch), 409)
            first = self.app.weekly("editor", draft)
            self.check_calendar(draft, first)
            self.assertEqual(self.app.weekly("approver", draft), first)
            self.assertEqual(self.snapshot(), before)
            self.app.change("approver", "approve", ledger.body(job, id=batch))
            before = self.snapshot()
            self.blocked("editor", draft, 409)
            q = query(job, batch)
            approved = self.app.weekly("approver", q)
            self.check_calendar(q, approved)
            self.assertEqual(self.app.weekly("editor", q), approved)
            self.assertEqual(self.snapshot(), before)

    def test_historical_weeks_survive_correction_closing_and_restart(self):
        for job in ("A01", "C01"):
            q1 = query(job, self.first_revision(job))
            original = self.app.weekly("editor", q1)
            second = self.app.change("editor", "correct", ledger.correction(job, self.edit(job)))
            draft, q2 = query(job, second, 0), query(job, second, 2)
            self.check_calendar(draft, self.app.weekly("editor", draft), revised=True)
            self.blocked("approver", q2, 409)
            self.app.change("approver", "approve", ledger.body(job, 1, id=second))
            latest = self.app.weekly("editor", q2)
            self.check_calendar(q2, latest, revised=True)
            self.assertEqual([w["start"] for w, prior in zip(latest["weeks"], original["weeks"]) if w != prior],
                             ["2026-12-07"])
            self.app.change("approver", "close", ledger.for_close(self.app, ledger.body(job, 2, id=second, cursor=second)))
            before = self.snapshot()
            self.app = PilotFixture(self.home)
            self.assertIs(self.current(job)["closed"], True)
            self.blocked("approver", draft, 409)
            self.assertEqual(self.app.weekly("editor", q1), original)
            self.assertEqual(self.app.weekly("approver", q2), latest)
            self.assertEqual(self.snapshot(), before)

    def test_held_late_shift_separates_weekly_excess_night_and_rounding(self):
        # 23시 30분 종료는 주 44시간이다. 두 날짜의 야간 가산을 일별로 올리면 1원 차이가 난다.
        original = query("A01", self.first_revision())
        changed = ledger.change(self.edit(), {"E10": "2026-12-07 23:30"})
        batch = self.app.change("editor", "correct", ledger.body(base=1, reason="시간 정정",
                                                               workbook=ledger.encoded(changed)))
        q = query("A01", batch, 0)
        before = self.snapshot()
        view = self.app.weekly("approver", q)
        monday = view["weeks"][1]
        self.assertEqual((monday["minutes"], monday["excess"], monday["limitOver"]), (2640, 240, 0))
        self.assertEqual((monday["night"], monday["days"][0]["extra"], view["night"]), (90, 390, 210))
        self.assertEqual((view["minutes"], view["additional"], view["holidayPremium"]), (10890, 365_865, 79_825))
        self.assertEqual([w["additional"] for w in view["weeks"]], [0, 139_695, 0, 226_170, 0])
        self.assertFalse(self.app.status("editor")["history"][0]["eligible"])
        with self.rejected(422):
            self.app.change("approver", "approve", ledger.body(base=1, id=batch))
        self.assertEqual(before, self.snapshot())
        self.app.change("approver", "reject", ledger.body(base=1, id=batch, reason="근태 재확인"))
        self.assertEqual(self.current()["batch"], original["id"])
        self.assertEqual(self.app.weekly("editor", q), view)
        self.check_calendar(original, self.app.weekly("editor", original))

    def test_overlapping_records_inside_or_outside_month_do_not_create_a_batch(self):
        attendance, allowance = service.sample("A01")
        before = self.snapshot()
        for cell, value in (("D11", "2026-11-30 11:59"), ("D29", "2026-12-07 16:59"),
                            ("D73", "2026-12-25 21:59"), ("B73", "E1225-03")):
            changed = ledger.change(attendance, {cell: value}, "xl/worksheets/sheet2.xml")
            request = ledger.body(attendance=ledger.encoded(changed), allowance=ledger.encoded(allowance))
            with self.subTest(cell=cell), self.assertRaises(ValueError):
                self.app.change("editor", "upload", request)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.app.status("editor")["history"], [])

    def test_only_exact_contract_id_revision_allowed(self):
        q = query("A01", self.first_revision())
        other = self.first_revision("C01")
        before = self.snapshot()
        self.blocked("guest", q, 403)
        for invalid in (None, [], "A01", dict(contract="A01"), dict(q, contract="A02"), dict(q, contract=[]),
                        dict(q, id=0), dict(q, id=True), dict(q, id=2**63), dict(q, id=1.0),
                        dict(q, revision=False), dict(q, revision="1"), dict(q, revision=-1),
                        dict(q, revision=2**63), dict(q, threshold=1), dict(q, limit=1),
                        dict(q, restStatus="ASSUMED"), dict(q, weeks=[]), dict(q, readOnly=False)):
            with self.subTest(body=invalid):
                self.blocked("editor", invalid, 422)
        for mismatch in (dict(q, contract="C01"), dict(q, id=other), dict(q, id=9999), dict(q, revision=2)):
            self.blocked("approver", mismatch, 409)
        self.assertEqual(self.snapshot(), before)

    def test_calendar_cannot_supply_approval_or_closing_instructions(self):
        bid = self.upload()
        view = self.app.weekly("editor", query("A01", bid, 0))
        fields = {k: view["weeks"][0][k] for k in ("restStatus", "restLabel", "holidayPremium", "limitOver",
                                                  "monthMinutes")}
        fields.update(weekly=view, weeks=view["weeks"], flags=[])
        for op, base in (("approve", 0), ("close", 1)):
            before = self.snapshot()
            for name, value in fields.items():
                with self.subTest(op=op, field=name), self.rejected(422):
                    self.app.change("approver", op, ledger.body(base=base, id=bid, cursor=bid, **{name: value}))
            self.assertEqual(before, self.snapshot())
            request = ledger.body(base=base, id=bid, cursor=bid)
            if op == "close":
                request = ledger.for_close(self.app, request)
            self.app.change("approver", op, request)

    def test_dependency_failure_stops_both_routes_without_audit(self):
        q = query("A01", self.first_revision())
        before = self.snapshot()
        for damaged in (patch.object(service, "WEEKLY_HASH", "0"*64),
                        patch.object(service, "SETTLEMENT_HASH", "0"*64),
                        patch.object(service.basis, "INDEX_SHA256", "0"*64),
                        patch.dict(self.app.policy, A01="0"*64)):
            with damaged:
                self.assertIs(self.current()["weeklyReady"], False)
                self.blocked("editor", q, 412)
        self.assertIs(self.current()["weeklyReady"], True)
        self.assertEqual(before, self.snapshot())

    def test_one_minute_weekly_discrepancy_stops_reproduction(self):
        q = query("A01", self.first_revision())
        before = self.snapshot()
        calculate = service.payroll.calculate

        def mismatch(*args, **kwargs):
            output = calculate(*args, **kwargs)
            output["weeks"][0]["minutes"] += 1
            return output

        with patch.object(service.payroll, "calculate", mismatch):
            self.blocked("approver", q, 412)
        self.assertEqual(before, self.snapshot())

    def test_each_issue_records_one_event_and_does_not_consume_edit_ticket(self):
        job = "C01"
        q = query(job, self.first_revision(job))
        signed = self.edit(job)
        for role in ("editor", "approver"):
            before = self.snapshot(audit=False)
            events = self.app.status(role)["events"]
            data = self.app.export(role, "weekly-export", q)
            with ZipFile(BytesIO(data)) as book:
                self.assertIsNone(book.testzip())
                self.assertIn("xl/workbook.xml", book.namelist())
            after = self.app.status(role)["events"]
            self.assertEqual(after[1:], events)
            self.assertEqual((after[0]["actor"], after[0]["action"], after[0]["subject"]),
                             (role, "주간 근태표 발행", str(q["id"])))
            self.assertEqual(before, self.snapshot(audit=False))
        self.app = PilotFixture(self.home)
        bid = self.app.change("editor", "correct", ledger.correction(job, signed))
        self.assertEqual(self.current(job)["batch"], q["id"])
        self.assertGreater(bid, q["id"])

    def test_parallel_views_and_case_examples_cannot_modify_ledger_or_results(self):
        requests = []
        for job in ("A01", "C01"):
            requests.append(query(job, self.first_revision(job)))
            bid = self.app.change("editor", "correct", ledger.correction(job, self.edit(job)))
            requests.append(query(job, bid, 0))
        before = self.snapshot()
        reference = [self.app.weekly("editor", q) for q in requests]
        seeds = deepcopy(self.app.seed)
        # 가상 방학·휴가 사례를 열어도 월 검산의 학기 중 가정은 유지된다.
        for job in ("C01", "A01"):
            self.app.leave("editor", dict(contract=job))
        self.app.weekly("editor", requests[0])["weeks"][0]["days"].clear()
        with ThreadPoolExecutor(max_workers=4) as pool:
            actual = list(pool.map(lambda q: self.app.weekly("approver", q), requests * 2))
        self.assertEqual(actual, reference * 2)
        self.assertEqual(self.app.seed, seeds)
        self.assertEqual(before, self.snapshot())


if __name__ == "__main__":
    unittest.main()
