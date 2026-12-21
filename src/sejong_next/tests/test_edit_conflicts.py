"""P22 정정본의 발행 시점, 실제 변경 사유와 재전송을 임시 원장에서 검증한다."""

if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from tempfile import TemporaryDirectory
import unittest



if __package__:
    from . import test_ledger as ledger
    from .test_excel import change
else:
    import test_ledger as ledger
    from test_excel import change


def edited(job, book, cells, reason, base=1):
    return ledger.body(job, base, workbook=ledger.encoded(change(book, cells)), reason=reason)


class TestEditConflicts(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name
        self.app = PilotFixture(self.home)

    # 기존 발행·승인 절차와 동시 시작 방식은 원장 통합시험과 공유한다.
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    edit = ledger.TestLedger.edit
    rejected = ledger.TestLedger.rejected
    run_pair = ledger.TestLedger.run_pair
    current = ledger.TestLedger.current

    def submit(self, request):
        return self.app.change("editor", "correct", request)

    def approve_second(self, job, batch):
        self.app.change("approver", "approve", ledger.body(job, 1, id=batch))
        profile = self.current(job)
        self.assertEqual((profile["revision"], profile["batch"]), (2, batch))

    def history(self, job):
        return [r for r in self.app.status("editor")["history"] if r["contract"] == job]

    def test_held_edit_invalidates_sibling_until_fresh_issue(self):
        for job, total in (("A01", 3284585), ("C01", 3339368)):
            with self.subTest(job=job):
                initial = self.first_revision(job)
                time_only = ledger.correction(job, self.edit(job), balance=False)
                sibling = ledger.correction(job, self.edit(job))
                held = self.submit(time_only)
                self.assertEqual(self.current(job)["batch"], initial)
                self.assertFalse(self.history(job)[0]["eligible"])
                before = self.app.status("approver")
                with self.rejected(409):
                    self.submit(sibling)
                self.assertEqual(self.app.status("approver"), before)
                fresh = self.submit(ledger.correction(job, self.edit(job)))
                self.approve_second(job, fresh)
                history = self.history(job)
                self.assertEqual([r["id"] for r in history], [fresh, held, initial])
                self.assertEqual(history[0]["result"]["total"], total)
                self.assertEqual(history[0]["changes"]["base"], 1)
                self.assertEqual(len(history[0]["changes"]["inputs"]), 3)

    def test_changed_approval_takes_precedence_over_edit_conflict(self):
        self.first_revision()
        old = self.edit()
        final = self.submit(ledger.correction("A01", self.edit()))
        self.approve_second("A01", final)
        before = self.app.status("editor")
        # 요청 본문의 판을 최신 번호로 바꿔도 원래 서명은 승인 1판에 묶여 있다.
        for base in (1, 2):
            with self.subTest(base=base), self.rejected(412):
                self.submit(ledger.correction("A01", old, balance=False, base=base))
        self.assertEqual(self.app.status("editor"), before)

    def test_reason_matches_changed_fields_and_rejected_ticket_can_retry(self):
        for job, cell, original in (("A01", "E15", 19957), ("C01", "E16", 20315)):
            self.first_revision(job)
            cases = {
                "시간 정정": ({"E10": "2026-12-07 19:00", cell: original}, {"종료일시"}),
                "명세 보완": ({"E10": "2026-12-07 18:30", cell: original+1}, {"명세액"}),
                "시간과 명세 정정": ({"E10": "2026-12-07 19:00", cell: original+1}, {"종료일시", "명세액"}),
            }
            for reason, (cells, fields) in cases.items():
                with self.subTest(job=job, reason=reason):
                    valid = edited(job, self.edit(job), cells, reason)
                    before = self.app.status("editor")
                    for wrong in cases.keys() - {reason}:
                        with self.subTest(wrong=wrong), self.rejected(422):
                            self.submit({**valid, "reason": wrong})
                    self.assertEqual(self.app.status("editor"), before)
                    # 파일과 요청 키를 그대로 두고 사유만 고친다.
                    batch = self.submit(valid)
                    row = self.history(job)[0]
                    self.assertEqual((row["id"], row["origin"]), (batch, reason))
                    self.assertCountEqual([v["field"] for v in row["changes"]["inputs"]], fields)

    def test_same_values_do_not_use_up_issued_file(self):
        self.first_revision("C01")
        issued = self.edit("C01")
        same = edited("C01", issued, {"E10": "2026-12-07 18:30", "E16": 20315, "E17": 10158},
                      "시간과 명세 정정")
        before = self.app.status("editor")
        with self.rejected(422):
            self.submit(same)
        self.assertEqual(self.app.status("editor"), before)
        final = self.submit(ledger.correction("C01", issued))
        self.approve_second("C01", final)

    def test_concurrent_distinct_edits_accept_exactly_one(self):
        for job in ("A01", "C01"):
            with self.subTest(job=job):
                first = self.first_revision(job)
                times = ("2026-12-07 18:45", "2026-12-07 19:00")
                requests = [edited(job, self.edit(job), {"E10": value}, "시간 정정") for value in times]
                outcomes = self.run_pair(*[("editor", "correct", req) for req in requests])
                self.assertCountEqual(outcomes, [200, 409])
                history = self.history(job)
                self.assertEqual(len(history), 2)
                self.assertEqual(self.current(job)["batch"], first)
                changes = history[0]["changes"]["inputs"]
                self.assertEqual(len(changes), 1)
                self.assertEqual(changes[0]["after"], times[outcomes.index(200)].replace(" ", "T"))
                before = self.app.status("editor")
                self.assertEqual(self.submit(requests[outcomes.index(200)]), history[0]["id"])
                with self.rejected(409):
                    self.submit(requests[outcomes.index(409)])
                self.assertEqual(self.app.status("editor"), before)

    def test_different_contract_does_not_invalidate_issue(self):
        self.first_revision("A01")
        self.first_revision("C01")
        office = ledger.correction("A01", self.edit("A01"))
        kitchen = ledger.correction("C01", self.edit("C01"), balance=False)
        self.submit(kitchen)
        kitchen_fresh = ledger.correction("C01", self.edit("C01"))
        self.approve_second("A01", self.submit(office))
        self.approve_second("C01", self.submit(kitchen_fresh))
        self.assertEqual([len(self.history(k)) for k in ("A01", "C01")], [2, 3])

    def test_restart_preserves_pending_conflict_and_successful_request_ids(self):
        self.first_revision()
        request = ledger.correction("A01", self.edit(), balance=False)
        stale = ledger.correction("A01", self.edit())
        held = self.submit(request)
        valid = ledger.correction("A01", self.edit())
        self.app = PilotFixture(self.home)
        before = self.app.status("editor")
        self.assertEqual(self.submit(request), held)
        with self.rejected(409):
            self.submit(stale)
        with self.rejected(409):
            self.submit({**valid, "request": request["request"]})
        self.assertEqual(self.app.status("editor"), before)
        final = self.submit(valid)
        self.approve_second("A01", final)
        self.app = PilotFixture(self.home)
        approved = self.app.status("editor")
        self.assertEqual(self.submit(request), held)
        self.assertEqual(self.submit(valid), final)
        self.assertEqual(self.app.status("editor"), approved)


if __name__ == "__main__":
    unittest.main()
