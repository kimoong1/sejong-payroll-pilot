"""독립 근태 사례를 조회·발행해도 가상 급여와 승인 상태가 유지되는지 검사한다."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from contextlib import closing
import sqlite3
from datetime import date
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


class TestLeaveService(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    edit = ledger.TestLedger.edit
    current = ledger.TestLedger.current
    rejected = ledger.TestLedger.rejected

    def snapshot(self, audit=True):
        # 화면에 나타나지 않는 정정본 사용권과 요청 키, 행 서명도 대조한다.
        with closing(sqlite3.connect(self.app.dbfile.as_uri()+"?mode=ro",uri=True)) as db:
            rows = (row for row in db.iterdump()
                    if audit or not row.startswith('INSERT INTO "events"'))
            return sha256("\n".join(rows).encode()).hexdigest()

    def blocked(self, role, body, status):
        with self.rejected(status):
            self.app.leave(role, body)
        with self.rejected(status):
            self.app.export(role, "leave-export", body)

    def check_cases(self, code, view):
        labels = {"PAID": "유급", "UNPAID": "무급", "REVIEW": "미정"}
        groups = {"BREAK": "방학", "LEAVE": "휴가", "ABSENCE": "결근"}
        expected = [
            ("BREAK-BASE", "PAID" if code == "A01" else "UNPAID"),
            ("BREAK-WORK", "PAID"), ("BREAK-MISSING", "REVIEW"),
            ("LEAVE-ANNUAL", "PAID"), ("LEAVE-UNPAID", "UNPAID"), ("LEAVE-MISSING", "REVIEW"),
            ("ABSENCE-DAY", "UNPAID"), ("ABSENCE-MISSING", "REVIEW"),
        ]
        self.assertEqual((view["contract"], view["job"]), (code, self.app.seed[code]["job"]))
        self.assertEqual((view["month"], view["version"]), ("2026-12", "S01-LEAVE-01"))
        self.assertIs(view["readOnly"], True)
        self.assertIs(view["autoPay"], False)
        self.assertTrue(view["calendar"].strip())
        self.assertTrue(view["notes"] and all(line.strip() for line in view["notes"]))
        self.assertEqual(view["counts"], {k: sum(s == k for _, s in expected) for k in labels})
        self.assertEqual([(x["id"], x["status"]) for x in view["cases"]], expected)
        for row in view["cases"]:
            with self.subTest(contract=code, case=row["id"]):
                group = row["id"].split("-")[0]
                self.assertEqual((row["group"], row["groupLabel"]), (group, groups[group]))
                self.assertEqual(row["label"], labels[row["status"]])
                self.assertEqual(date.fromisoformat(row["date"]).isoformat()[:7], "2026-12")
                self.assertTrue(row["title"].strip() and row["reason"].strip())
                for key in ("facts", "basis", "checks", "missing"):
                    self.assertIsInstance(row[key], list)
                    self.assertTrue(all(x.strip() for x in row[key]))
                    if key == "missing":
                        self.assertEqual(bool(row[key]), row["status"] == "REVIEW")
                    else:
                        self.assertTrue(row[key], key)
                self.assertIs(row["autoPay"], False)
                self.assertIsNone(row["amount"])

    def test_both_roles_before_any_submission_without_writes(self):
        before = self.snapshot()
        seeds, fixtures = deepcopy((self.app.seed, self.app.fixtures))
        for code in ("A01", "C01"):
            q = {"contract": code}
            self.assertIs(self.current(code)["leaveReady"], True)
            view = self.app.leave("editor", q)
            self.check_cases(code, view)
            self.assertEqual(self.app.leave("approver", q), view)
            self.assertEqual(q, {"contract": code})
        self.assertEqual(self.app.status("editor")["history"], [])
        self.assertEqual((self.app.seed, self.app.fixtures), (seeds, fixtures))
        self.assertEqual(self.snapshot(), before)

    def test_approval_correction_closure_and_restart_do_not_change_cases(self):
        for code, corrected in (("A01", 3_284_585), ("C01", 3_339_368)):
            q = {"contract": code}
            cases = self.app.leave("approver", q)
            first = self.upload(code)
            self.assertEqual(self.app.leave("editor", q), cases)
            self.app.change("approver", "approve", ledger.body(code, id=first))
            self.assertEqual(self.app.leave("approver", q), cases)
            second = self.app.change("editor", "correct", ledger.correction(code, self.edit(code)))
            self.assertEqual(self.app.leave("editor", q), cases)
            self.app.change("approver", "approve", ledger.body(code, 1, id=second))
            self.app.change("approver", "close", ledger.for_close(self.app, ledger.body(code, 2, id=second, cursor=second)))
            before = self.snapshot()
            self.app = PilotFixture(self.home)
            self.assertIs(self.current(code)["closed"], True)
            self.assertEqual(self.app.leave("approver", q), cases)
            approved = self.app.settlement("editor", dict(q, id=second, revision=2))
            self.assertEqual(approved["total"], corrected)
            self.assertEqual(self.snapshot(), before)

    def test_exact_contract_only_for_lookup_and_export(self):
        before = self.snapshot()
        q = {"contract": "A01"}
        for role in (None, "", "guest"):
            self.blocked(role, q, 403)
        for body in (None, [], "A01", {}, {"contract": None}, {"contract": []}, {"contract": True},
                     {"contract": "a01"}, {"contract": "A01 "}, {"contract": "A02"},
                     dict(q, id=1), dict(q, revision=0), dict(q, month="2026-12"),
                     dict(q, cases=[]), dict(q, leaveStatus="PAID"), dict(q, autoPay=True),
                     dict(q, amount=0), dict(q, readOnly=False)):
            with self.subTest(body=body):
                self.blocked("editor", body, 422)
        self.assertEqual(self.snapshot(), before)

    def test_case_data_cannot_instruct_approval_or_closure(self):
        batch = self.upload()
        view = self.app.leave("editor", {"contract": "A01"})
        pending = next(row for row in view["cases"] if row["status"] == "REVIEW")
        fields = dict(leave=view, leaveCase=pending["id"], leaveStatus="PAID", autoPay=True,
                      cases=view["cases"], amount=0, missing=[], checks=pending["checks"],
                      counts=view["counts"], calendar=view["calendar"])
        before = self.snapshot()
        for name, value in fields.items():
            with self.subTest(field=name), self.rejected(422):
                self.app.change("approver", "approve", ledger.body(id=batch, **{name: value}))
        self.assertEqual(self.snapshot(), before)
        self.app.change("approver", "approve", ledger.body(id=batch))
        before = self.snapshot()
        with self.rejected(422):
            self.app.change("approver", "close", ledger.body(base=1, id=batch, autoPay=False))
        self.assertEqual(self.snapshot(), before)

    def test_failed_checks_do_not_create_audit_or_disable_unaffected_contract(self):
        q = {"contract": "A01"}
        before = self.snapshot()
        for damaged in (patch.object(service, "LEAVE_HASH", "0"*64),
                        patch.object(service.basis, "INDEX_SHA256", "0"*64)):
            with damaged:
                self.assertIs(self.current()["leaveReady"], False)
                self.blocked("approver", q, 412)
        with patch.dict(self.app.policy, A01="0"*64):
            self.assertIs(self.current()["leaveReady"], False)
            self.blocked("editor", q, 412)
            self.assertIs(self.current("C01")["leaveReady"], True)
            self.check_cases("C01", self.app.leave("approver", {"contract": "C01"}))
        self.assertIs(self.current()["leaveReady"], True)
        self.assertEqual(self.snapshot(), before)

    def test_export_records_only_one_audit_and_preserves_correction_access(self):
        for role, code in (("editor", "A01"), ("approver", "C01")):
            self.first_revision(code)
            signed = self.edit(code)
            before = self.snapshot(audit=False)
            events = self.app.status(role)["events"]
            data = self.app.export(role, "leave-export", {"contract": code})
            with ZipFile(BytesIO(data)) as book:
                self.assertIsNone(book.testzip())
                self.assertIn("xl/workbook.xml", book.namelist())
            self.assertEqual(self.snapshot(audit=False), before)
            after = self.app.status(role)["events"]
            self.assertEqual(after[1:], events)
            self.assertEqual((after[0]["actor"], after[0]["action"], after[0]["subject"]),
                             (role, "근태 사례표 발행", code))
            self.app.change("editor", "correct", ledger.correction(code, signed))
            self.assertEqual(self.current(code)["revision"], 1)

    def test_export_before_upload_and_during_hold_cannot_clear_issues(self):
        q = {"contract": "C01"}
        self.app.export("editor", "leave-export", q)
        self.assertEqual(self.app.status("approver")["history"], [])
        first = self.first_revision("C01")
        request = ledger.correction("C01", self.edit("C01"), balance=False)
        before = self.snapshot()
        with self.rejected(422):
            self.app.change("editor", "correct", dict(request, leaveCase="ABSENCE-MISSING"))
        self.assertEqual(self.snapshot(), before)
        held = self.app.change("editor", "correct", request)
        initial = self.app.status("approver")["history"]
        self.assertFalse(initial[0]["eligible"])
        self.assertTrue(initial[0]["result"]["issues"])
        self.app.export("approver", "leave-export", q)
        with self.rejected(422):
            self.app.change("approver", "approve", ledger.body("C01", 1, id=held))
        self.assertEqual(self.app.status("approver")["history"], initial)
        self.assertEqual(self.current("C01")["batch"], first)

    def test_parallel_reads_and_client_changes_are_isolated(self):
        requests = [{"contract": code} for code in ("A01", "C01")] * 4
        before = self.snapshot()
        expected = [deepcopy(self.app.leave("editor", q)) for q in requests]
        with ThreadPoolExecutor(max_workers=4) as pool:
            views = list(pool.map(lambda q: self.app.leave("approver", q), requests))
        self.assertEqual(views, expected)
        views[0]["counts"]["REVIEW"] = 0
        views[0]["cases"][2]["missing"].clear()
        views[0]["cases"][2].update(status="PAID", autoPay=True, amount=1)
        self.assertEqual(views[1:], expected[1:])
        self.assertEqual(self.app.leave("editor", requests[0]), expected[0])
        self.assertEqual(self.snapshot(), before)

    def test_mismatched_audit_blocks_both_endpoints(self):
        self.first_revision()
        with closing(sqlite3.connect(self.app.dbfile,isolation_level=None)) as db:
            # 임시 원장 끝에 서명이 맞지 않는 한 행을 두고 검증한다.
            db.execute("""INSERT INTO events
                SELECT id+1, made, actor, action, subject, seal, 'invalid'
                FROM events ORDER BY id DESC LIMIT 1""")
        before = self.snapshot()
        self.blocked("editor", {"contract": "A01"}, 503)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
