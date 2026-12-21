"""가상 엑셀에서 시작해 지급일 정산의 판별 재현성과 원장 불변성을 검사한다."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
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


class TestSettlementService(unittest.TestCase):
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

    def check_result(self, q, result, corrected=False, paid=0):
        # 기준표와 정정 엑셀의 명시 금액을 사용한다. 지급일 후 검토분은 총액의 일부다.
        job = q["contract"]
        if job == "A01":
            fixed, start, holiday = 3_018_500, 5, (133_041, 79_825, 13_305)
            extra = (26_609, 13_305) if corrected else (19_957, 9_979)
        else:
            fixed, start, holiday = 3_068_500, 6, (135_433, 81_260, 13_544)
            extra = (27_087, 13_544) if corrected else (20_315, 10_158)
        self.assertEqual({k: result[k] for k in q}, q)
        self.assertEqual(result["job"], "사무행정실무원(월급제)" if job == "A01" else "조리실무사")
        self.assertIs(result["readOnly"], True)
        self.assertEqual(len(result["notes"]), 3)
        self.assertTrue(all(isinstance(note, str) and note.strip() for note in result["notes"]))
        self.assertEqual((result["version"], result["month"]), ("S01-SETTLE-01", "2026-12"))
        self.assertEqual((result["payday"], result["reviewDate"], result["paymentDate"]),
                         ("2026-12-17", "2026-12-31", None))
        self.assertEqual((result["fixed"], result["before"], result["onDate"], result["after"]),
                         (fixed, sum(extra), 0, sum(holiday)))
        self.assertEqual((result["review"], result["total"], result["reportedPaid"]),
                         (sum(holiday), fixed + sum(extra) + sum(holiday), paid))
        self.assertEqual([r["date"] for r in result["days"]], ["2026-12-07", "2026-12-25"])
        early, late = result["days"]
        self.assertEqual((early["category"], early["label"], early["reviewDate"]),
                         ("BEFORE", "지급일 전", None))
        self.assertEqual((late["category"], late["label"], late["reviewDate"]),
                         ("AFTER", "지급일 후", "2026-12-31"))
        minutes = 120 if corrected else 90
        self.assertEqual((early["minutes"], early["nightMinutes"], early["amount"]),
                         (450 + minutes, 0, sum(extra)))
        self.assertEqual((late["minutes"], late["nightMinutes"], late["amount"]),
                         (600, 120, sum(holiday)))
        expected = [
            (early, "P1207", [("EXTRA", minutes * 2, extra[0]), ("OT", minutes, extra[1])]),
            (late, "P1225", [("HOL_BASE", 1200, holiday[0]), ("HOL_ADD", 720, holiday[1]),
                             ("NIGHT", 120, holiday[2])]),
        ]
        for day, plan, items in expected:
            self.assertEqual(day["plan"], plan)
            self.assertCountEqual(day["records"], [f"E{plan[1:]}-0{n}" for n in (1, 3, 5)])
            self.assertCountEqual([i["code"] for i in day["items"]], [i[0] for i in items])
            for code, units, won in items:
                row = next(i for i in day["items"] if i["code"] == code)
                self.assertEqual((row["line"], row["units"], row["amount"], row["key"]),
                                 (f"L{start:02}", units, won, f"S01/{job}/{day['date']}/{code}"))
                start += 1

    def test_upload_and_first_approval_require_exact_revision_without_writes(self):
        for job in ("A01", "C01"):
            batch = self.upload(job)
            seeds = deepcopy(self.app.seed)
            self.assertIs(self.current(job)["settlementReady"], True)
            for rev in (0, 1):
                if rev:
                    self.app.change("approver", "approve", ledger.body(job, id=batch))
                q = query(job, batch, rev)
                with self.subTest(**q):
                    before = self.snapshot()
                    result = self.app.settlement("editor", q)
                    self.assertEqual(q, query(job, batch, rev))
                    self.check_result(q, result)
                    self.assertEqual(self.app.settlement("approver", q), result)
                    with self.rejected(409):
                        self.app.settlement("editor", dict(q, revision=1-rev))
                    self.assertEqual(self.app.seed, seeds)
                    self.assertEqual(self.snapshot(), before)

    def test_correction_history_and_closed_approval_survive_restart(self):
        for job in ("A01", "C01"):
            original = query(job, self.first_revision(job))
            initial = self.app.settlement("approver", original)
            batch = self.app.change("editor", "correct", ledger.correction(job, self.edit(job)))
            draft = query(job, batch, 0)
            final = query(job, batch, 2)
            before = self.snapshot()
            self.check_result(draft, self.app.settlement("editor", draft), corrected=True)
            with self.rejected(409):
                self.app.settlement("approver", final)
            self.assertEqual(self.snapshot(), before)
            self.app.change("approver", "approve", ledger.body(job, 1, id=batch))
            self.app.change("approver", "close", ledger.for_close(self.app, ledger.body(job, 2, id=batch, cursor=batch)))
            before = self.snapshot()
            self.app = PilotFixture(self.home)
            self.assertIs(self.current(job)["closed"], True)
            self.assertEqual(self.app.settlement("editor", original), initial)
            self.check_result(final, self.app.settlement("approver", final), corrected=True)
            with self.rejected(409):
                self.app.export("editor", "settlement-export", draft)
            self.assertEqual(self.snapshot(), before)

    def test_held_and_resolved_corrections_retain_their_own_amounts(self):
        for job, role, op, reason in (("A01", "approver", "reject", "증빙 보완"),
                                      ("C01", "editor", "withdraw", "입력 오류")):
            first = self.first_revision(job)
            request = ledger.correction(job, self.edit(job), balance=False)
            held = self.app.change("editor", "correct", request)
            q = query(job, held, 0)
            before = self.snapshot()
            result = self.app.settlement(role, q)
            self.check_result(q, result, corrected=True)
            self.assertFalse(self.app.status(role)["history"][0]["eligible"])
            self.assertEqual(self.snapshot(), before)
            self.app.change(role, op, ledger.body(job, 1, id=held, reason=reason))
            before = self.snapshot()
            self.assertEqual(self.app.settlement("editor", q), result)
            self.assertEqual(self.current(job)["batch"], first)
            self.assertEqual(self.snapshot(), before)

    def test_paid_amount_is_separate_and_never_clears_hold(self):
        attendance, allowance = service.sample("A01")
        # 기본급과 휴일근로 기본분에 이미 입력된 금액이 있어도 실제 지급일은 미정이다.
        allowance = ledger.change(allowance, {"H10": 75_000, "H16": 45_000})
        request = ledger.body(attendance=ledger.encoded(attendance), allowance=ledger.encoded(allowance))
        batch = self.app.change("editor", "upload", request)
        q = query("A01", batch, 0)
        before = self.snapshot()
        self.check_result(q, self.app.settlement("approver", q), paid=120_000)
        with self.rejected(422):
            self.app.change("approver", "approve", ledger.body(id=batch))
        self.assertEqual(self.snapshot(), before)

    def test_invalid_queries_cannot_select_another_batch_or_inject_payment_values(self):
        q = query("A01", self.first_revision())
        other = self.first_revision("C01")
        before = self.snapshot()
        cases = [("guest", q, 403)]
        for bad in (None, [], "A01", {"id": 1, "revision": 1}, dict(q, contract=[]),
                    dict(q, contract="A02"), {"contract": "A01", "id": q["id"]},
                    {"contract": "A01", "revision": 1},
                    dict(q, id=0), dict(q, id=True), dict(q, id=1.0), dict(q, id=2**63),
                    dict(q, revision=False), dict(q, revision="1"), dict(q, revision=-1),
                    dict(q, revision=2**63), dict(q, payday="2026-12-25"),
                    dict(q, paymentDate="2026-12-31"), dict(q, reviewDate="2026-12-25"),
                    dict(q, days=[]), dict(q, reportedPaid=123), dict(q, readOnly=False)):
            cases.append(("editor", bad, 422))
        for bad in (dict(q, id=other), dict(q, contract="C01"), dict(q, id=99999), dict(q, revision=2)):
            cases.append(("approver", bad, 409))
        for role, body, status in cases:
            with self.subTest(role=role, body=body):
                with self.rejected(status):
                    self.app.settlement(role, body)
                with self.rejected(status):
                    self.app.export(role, "settlement-export", body)
        self.assertEqual(self.snapshot(), before)

    def test_settlement_fields_cannot_be_used_as_approval_instructions(self):
        batch = self.upload()
        result = self.app.settlement("editor", query("A01", batch, 0))
        before = self.snapshot()
        fields = {k: result[k] for k in ("payday", "reviewDate", "paymentDate", "reportedPaid",
                                         "review", "before", "onDate", "after", "days")}
        fields.update(settlement=result, settlementKey=result["days"][0]["items"][0]["key"])
        for name, value in fields.items():
            request = ledger.body(id=batch, **{name: value})
            with self.subTest(field=name), self.rejected(422):
                self.app.change("approver", "approve", request)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.app.change("approver", "approve", ledger.body(id=batch)), batch)

    def test_damaged_basis_or_module_blocks_view_and_export_without_audit(self):
        q = query("A01", self.first_revision())
        result = self.app.settlement("approver", q)
        before = self.snapshot()
        for damaged in (patch.object(service, "SETTLEMENT_HASH", "0"*64),
                        patch.object(service.basis, "INDEX_SHA256", "0"*64),
                        patch.dict(self.app.policy, A01="0"*64)):
            with damaged:
                self.assertIs(self.current()["settlementReady"], False)
                with self.rejected(412):
                    self.app.settlement("editor", q)
                with self.rejected(412):
                    self.app.export("approver", "settlement-export", q)
        self.assertEqual(self.app.settlement("editor", q), result)
        self.assertEqual(self.snapshot(), before)

    def test_reproduction_mismatch_aborts_before_view_or_issue(self):
        q = query("A01", self.first_revision())
        before = self.snapshot()
        calculate = service.payroll.calculate

        def changed(*args, **kwargs):
            computed = calculate(*args, **kwargs)
            computed["total"] += 1
            return computed

        with patch.object(service.payroll, "calculate", changed):
            with self.rejected(412):
                self.app.settlement("editor", q)
            with self.rejected(412):
                self.app.export("approver", "settlement-export", q)
        self.assertEqual(self.snapshot(), before)

    def test_each_export_logs_one_event_and_preserves_signed_correction(self):
        job = "C01"
        batch = self.first_revision(job)
        signed = self.edit(job)
        for role in ("editor", "approver"):
            before = self.snapshot(audit=False)
            events = self.app.status(role)["events"]
            data = self.app.export(role, "settlement-export", query(job, batch))
            with ZipFile(BytesIO(data)) as book:
                self.assertIsNone(book.testzip())
                self.assertIn("xl/workbook.xml", book.namelist())
            self.assertEqual(self.snapshot(audit=False), before)
            after = self.app.status(role)["events"]
            self.assertEqual(after[1:], events)
            self.assertEqual((after[0]["actor"], after[0]["action"], after[0]["subject"]),
                             (role, "지급일 정산표 발행", str(batch)))
        self.app = PilotFixture(self.home)
        draft = self.app.change("editor", "correct", ledger.correction(job, signed))
        self.assertGreater(draft, batch)
        self.assertEqual(self.current(job)["batch"], batch)
        q = query(job, draft, 0)
        self.check_result(q, self.app.settlement("editor", q), corrected=True)

    def test_duplicate_parallel_reads_isolate_contracts_and_revisions(self):
        queries = []
        for job in ("A01", "C01"):
            queries.append(query(job, self.first_revision(job)))
            draft = self.app.change("editor", "correct", ledger.correction(job, self.edit(job)))
            queries.append(query(job, draft, 0))
        before = self.snapshot()
        expected = [self.app.settlement("editor", q) for q in queries]
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda q: self.app.settlement("approver", q), queries * 3))
        self.assertEqual(results, expected * 3)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
