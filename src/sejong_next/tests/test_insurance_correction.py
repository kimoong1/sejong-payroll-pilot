"""가상 계약의 승인판, 보험 고지 정정본, 재입력과 결과표를 임시 원장에서 검증한다."""
from io import BytesIO
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile



if __package__:
    from . import test_ledger as ledger
    from .test_excel import change
else:
    import test_ledger as ledger
    from test_excel import change


NOTICE = "보험 고지 정정"
BAD = {"E25": 0, "G26": 107860, "E29": "미고지", "G29": 0}
RESTORE = {"E25": 142500, "G26": 107850, "E29": 0, "G29": 28800}
JOBS = ("A01", "C01")


class TestInsuranceCorrection(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    edit = ledger.TestLedger.edit
    current = ledger.TestLedger.current
    rejected = ledger.TestLedger.rejected
    run_pair = ledger.TestLedger.run_pair

    def request(self, job, book, cells, reason=NOTICE):
        return ledger.body(job, 1, workbook=ledger.encoded(change(book, cells)), reason=reason)

    def submit(self, job, cells, reason=NOTICE):
        return self.app.change("editor", "correct", self.request(job, self.edit(job), cells, reason))

    def entry(self, batch):
        return next(row for row in self.app.status("approver")["history"] if row["id"] == batch)

    def report(self, job, batch):
        data = self.app.export("approver", "report", ledger.body(job, id=batch))
        with ZipFile(BytesIO(data)) as book:
            def sheet(n):
                xml = ET.fromstring(book.read(f"xl/worksheets/sheet{n}.xml"))
                return {cell.get("r"): cell.findtext("{*}v") or cell.findtext("{*}is/{*}t")
                        for cell in xml.findall(".//{*}c")}
            return sheet(3), sheet(7)

    def test_missing_explicit_zero_and_mismatch_hold_both_jobs(self):
        for job in JOBS:
            with self.subTest(job=job):
                approved = self.first_revision(job)
                original = self.entry(approved)["result"]
                held = self.submit(job, BAD)
                row = self.entry(held)
                self.assertEqual(row["origin"], NOTICE)
                self.assertFalse(row["eligible"])
                self.assertEqual(len(row["result"]["issues"]), 4)
                for key in ("employee", "employer", "total", "declared", "items", "minutes"):
                    self.assertEqual(row["result"][key], original[key])
                self.assertFalse(row["result"]["real_payroll_enabled"])
                inputs = row["changes"]["inputs"]
                self.assertEqual([(v["key"], v["field"], v["before"], v["after"]) for v in inputs], [
                    ("N01", "본인고지액", 142500, 0), ("N02", "기관고지액", 107850, 107860),
                    ("N05", "본인고지액", 0, None), ("N05", "기관고지액", 28800, 0)])
                self.assertTrue(all(v["group"] == "보험" and v["unit"] == "원" for v in inputs))
                with self.rejected(422):
                    self.app.change("approver", "approve", ledger.body(job, 1, id=held))
                with self.rejected(409):
                    self.app.change("approver", "close", ledger.body(job, 1, id=approved, cursor=held))
                self.assertEqual(self.current(job)["batch"], approved)
                policy, comparison = self.report(job, held)
                self.assertEqual([policy[a] for a in ("F6", "G6", "J7", "K7", "F10", "G10", "J10", "K10")],
                                 ["0", "142500", "107860", "-10", "미고지", "미대조", "0", "28800"])
                self.assertEqual([policy[a] for a in ("F11", "G11", "J11", "K11")],
                                 ["미고지", "미대조", "317030", "28790"])
                self.assertIn("보류 4건", comparison["B4"])
                self.assertEqual([comparison[a] for a in ("G6", "G9", "G10", "E11", "F11", "G11", "G12")],
                                 ["0", "-142500", "10", "0", "미고지", "미대조", "-28800"])
                self.assertEqual(self.entry(approved)["result"], original)

    def test_retry_requires_explicit_reentry_of_every_held_cell_and_separate_approval(self):
        for job in JOBS:
            with self.subTest(job=job):
                first = self.first_revision(job)
                held = self.submit(job, BAD)
                book = self.edit(job)
                self.app = PilotFixture(self.home)
                snapshot = self.app.status("editor")
                # 누락한 셀의 승인값이 0원이더라도 빈칸은 0원을 재확인한 것이 아니다.
                for omitted in RESTORE:
                    cells = {key: value for key, value in RESTORE.items() if key != omitted}
                    with self.subTest(omitted=omitted), self.rejected(422):
                        self.app.change("editor", "correct", self.request(job, book, cells))
                for cells, reason in (({}, NOTICE), ({"G25": 142500}, NOTICE),
                                      (RESTORE, "명세 보완"), (RESTORE, "보험 고지 재확인")):
                    with self.rejected(422):
                        self.app.change("editor", "correct", self.request(job, book, cells, reason))
                self.assertEqual(self.app.status("editor"), snapshot)
                request = self.request(job, book, RESTORE)
                new = self.app.change("editor", "correct", request)
                after = self.app.status("approver")
                self.assertEqual(self.app.change("editor", "correct", request), new)
                with self.rejected(409):
                    altered = self.request(job, book, BAD)
                    self.app.change("editor", "correct", dict(altered, request=request["request"]))
                with self.rejected(409):
                    self.app.change("editor", "correct", self.request(job, book, RESTORE))
                self.assertEqual(self.app.status("approver"), after)
                row = self.entry(new)
                self.assertEqual((row["origin"], row["revision"], row["base"]), ("보험 고지 재확인", None, 1))
                self.assertTrue(row["eligible"])
                self.assertFalse(row["changes"]["inputs"])
                self.assertEqual(row["result"], self.entry(first)["result"])
                self.assertEqual(self.current(job)["batch"], first)
                self.assertFalse(self.entry(held)["latest"])
                with self.rejected(403):
                    self.app.change("editor", "approve", ledger.body(job, 1, id=new))
                with self.rejected(409):
                    self.app.change("approver", "approve", ledger.body(job, 1, id=held))
                self.app.change("approver", "approve", ledger.body(job, 1, id=new))
                self.app.change("approver", "close", ledger.for_close(self.app, ledger.body(job, 2, id=new, cursor=new)))
                self.app = PilotFixture(self.home)
                self.assertEqual(self.current(job)["revision"], 2)
                self.assertTrue(self.current(job)["closed"])
                self.assertEqual(self.report(job, held)[0]["F10"], "미고지")
                policy, comparison = self.report(job, new)
                self.assertEqual([policy[a] for a in ("F10", "G10", "F11", "G11", "J11", "K11")],
                                 ["0", "0", "291520", "0", "345820", "0"])
                self.assertIn("보험 고지 재확인", comparison["B4"])
                self.assertEqual(comparison["G6"], "0")

    def test_ten_amounts_are_mapped_by_notice_and_side(self):
        for job in JOBS:
            with self.subTest(job=job):
                initial = self.first_revision(job)
                cells = {f"{col}{n}": n * 100 + side for n in range(25, 30)
                         for side, col in enumerate(("E", "G"), 1)}
                batch = self.submit(job, cells)
                self.app = PilotFixture(self.home)
                row = self.entry(batch)
                self.assertEqual(len(row["result"]["issues"]), 10)
                self.assertFalse(row["eligible"])
                self.assertEqual([(i["key"], i["field"], i["after"]) for i in row["changes"]["inputs"]],
                                 [(f"N{n-24:02d}", field, cells[f"{col}{n}"]) for n in range(25, 30)
                                  for field, col in (("본인고지액", "E"), ("기관고지액", "G"))])
                original = self.entry(initial)["result"]["insurance"]
                for n, line in enumerate(row["result"]["insurance"], 25):
                    expected = dict(original[n - 25], notice_employee=cells[f"E{n}"], notice_employer=cells[f"G{n}"])
                    self.assertEqual(line, expected)

    def test_role_contract_stale_form_and_reentry_after_withdrawal(self):
        for job in JOBS:
            self.first_revision(job)
        book, sibling = self.edit(), self.edit()
        request = self.request("A01", book, BAD)
        before = self.app.status("editor")
        with self.rejected(403):
            self.app.change("approver", "correct", request)
        with self.rejected(403):
            self.app.change("editor", "correct", dict(request, contract="C01"))
        for cells in ({}, {"E29": 0}, RESTORE):
            with self.rejected(422):
                self.app.change("editor", "correct", self.request("A01", book, cells))
        self.assertEqual(self.app.status("editor"), before)
        held = self.app.change("editor", "correct", request)
        with self.rejected(409):
            self.app.change("editor", "correct", self.request("A01", sibling, RESTORE))
        signed = self.edit()
        self.app.change("editor", "withdraw", ledger.body(base=1, id=held, reason="입력 오류"))
        with self.rejected(409):
            self.app.change("editor", "correct", self.request("A01", signed, RESTORE))
        with self.rejected(422):
            self.submit("A01", RESTORE)
        self.assertEqual(self.current("C01")["revision"], 1)

    def test_reentry_and_rejection_cannot_both_commit(self):
        first = self.first_revision()
        held = self.submit("A01", BAD)
        restore = self.request("A01", self.edit(), RESTORE)
        reject = ledger.body(base=1, id=held, cursor=held, reason="증빙 보완")
        results = self.run_pair(("editor", "correct", restore), ("approver", "reject", reject))
        self.assertCountEqual(results, [200, 409])
        self.app = PilotFixture(self.home)
        self.assertEqual(self.current()["batch"], first)
        history = self.app.status("editor")["history"]
        if results[0] == 200:
            self.assertEqual(len(history), 3)
            self.assertIsNone(self.entry(held)["decision"])
            self.assertTrue(history[0]["eligible"])
            self.assertEqual(history[0]["origin"], "보험 고지 재확인")
        else:
            self.assertEqual(len(history), 2)
            self.assertEqual(self.entry(held)["decision"]["op"], "reject")
            self.assertTrue(self.entry(first)["latest"])
            with self.rejected(422):
                self.submit("A01", RESTORE)

    def test_changed_groups_set_reason_and_new_file_never_copies_pending_changes(self):
        self.first_revision()
        t, w, i = {"E10": "2026-12-07 19:00"}, {"E15": 26609, "E16": 13305}, {"E25": 0}
        same = {"E29": 0, "G26": 107850}
        cases = [
            (NOTICE, i, {"보험"}),
            ("시간과 보험 정정", {**t, **i}, {"근태", "보험"}),
            ("명세와 보험 정정", {**w, **i}, {"수당", "보험"}),
            ("시간·명세·보험 정정", {**t, **w, **i}, {"근태", "수당", "보험"}),
            ("시간 정정", {**t, **same}, {"근태"}),
            ("명세 보완", {**w, **same}, {"수당"}),
            ("시간과 명세 정정", {**t, **w, **same}, {"근태", "수당"}),
        ]
        for reason, cells, groups in cases:
            with self.subTest(reason=reason):
                request = self.request("A01", self.edit(), cells, reason)
                snapshot = self.app.status("editor")
                with self.rejected(422):
                    wrong = "시간과 명세 정정" if "보험" in groups else NOTICE
                    self.app.change("editor", "correct", dict(request, reason=wrong))
                self.assertEqual(self.app.status("editor"), snapshot)
                row = self.entry(self.app.change("editor", "correct", request))
                self.assertEqual(row["origin"], reason)
                self.assertEqual({c["group"] for c in row["changes"]["inputs"]}, groups)
                self.assertEqual(row["eligible"], reason == "시간과 명세 정정")
                if "보험" not in groups:
                    self.assertEqual(row["result"]["insurance"][0]["notice_employee"], 142500)
                if len(groups) > 1 and "보험" in groups:
                    with self.rejected(422):
                        self.submit("A01", {"E25": 142500})

    def test_opposite_differences_and_missing_organization_are_not_net_approved(self):
        self.first_revision()
        held = self.submit("A01", {"E25": 142490, "E26": 107860, "G27": "미고지"})
        result = self.entry(held)
        self.assertEqual(len(result["result"]["issues"]), 3)
        self.assertFalse(result["eligible"])
        policy, _ = self.report("A01", held)
        self.assertEqual([policy[a] for a in ("G6", "G7", "G11", "J8", "K8", "J11", "K11")],
                         ["10", "-10", "0", "미고지", "미대조", "미고지", "미대조"])
        with self.rejected(422):
            self.app.change("approver", "approve", ledger.body(base=1, id=held))


if __name__ == "__main__":
    unittest.main()
