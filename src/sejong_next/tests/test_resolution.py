"""P23 미승인 정정안의 철회·반려와 승인 원장 복귀를 임시 DB에서 시험한다."""

from datetime import datetime
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import excelio
from service import Problem

if __package__:
    from . import test_ledger as ledger
else:
    import test_ledger as ledger


WITHDRAW = ("editor", "withdraw", "입력 오류")
REJECT = ("approver", "reject", "증빙 보완")


def action(decision, target, job="A01", base=1):
    actor, op, reason = decision
    return actor, op, ledger.body(job, base, id=target, reason=reason)


class TestResolution(unittest.TestCase):
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    edit = ledger.TestLedger.edit
    current = ledger.TestLedger.current
    rejected = ledger.TestLedger.rejected
    run_pair = ledger.TestLedger.run_pair

    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name
        self.app = PilotFixture(self.home)

    def submit(self, job="A01", balanced=False, book=None, base=1):
        source = self.edit(job, base) if book is None else book
        return self.app.change("editor", "correct", ledger.correction(job, source, balance=balanced, base=base))

    def history(self, job="A01", actor="approver"):
        return [r for r in self.app.status(actor)["history"] if r["contract"] == job]

    def check_decision(self, row, decision):
        actor, op, reason = decision
        record = row["decision"]
        self.assertEqual(set(record), {"actor", "op", "reason", "made"})
        self.assertEqual((record["actor"], record["op"], record["reason"]), (actor, op, reason))
        self.assertTrue(datetime.fromisoformat(record["made"]))
        self.assertFalse(row["latest"])
        self.assertFalse(row["eligible"])
        self.assertFalse(row["canResolve"])
        self.assertIsNone(row["revision"])

    def test_held_withdrawal_and_balanced_rejection_return_to_approved_row(self):
        for job, decision, balanced in (("A01", WITHDRAW, False), ("C01", REJECT, True)):
            with self.subTest(job=job):
                approved = self.first_revision(job)
                pending = self.submit(job, balanced)
                top = self.history(job, decision[0])[0]
                self.assertTrue(top["latest"] and top["canResolve"])
                self.assertIs(top["eligible"], balanced)
                self.assertIsNone(top["decision"])
                returned = self.app.change(*action(decision, pending, job))
                self.assertEqual(returned, approved)
                profile = self.current(job)
                self.assertEqual((profile["revision"], profile["batch"], profile["cursor"]), (1, approved, pending))
                for role in ("editor", "approver"):
                    resolved, original = self.history(job, role)
                    self.assertEqual((resolved["id"], original["id"]), (pending, approved))
                    self.check_decision(resolved, decision)
                    self.assertEqual(resolved["result"], top["result"])
                    self.assertEqual(resolved["changes"], top["changes"])
                    self.assertTrue(original["latest"])
                    self.assertFalse(original["canResolve"])
                    self.assertIsNone(original["decision"])
                with self.rejected(409):
                    self.app.change("approver", "close", ledger.body(job, 1, id=approved, cursor=approved))
                self.app.change("approver", "close", ledger.for_close(self.app, ledger.body(job, 1, id=approved, cursor=pending)))
                self.assertTrue(self.current(job)["closed"])
                with self.rejected(409):
                    self.app.change(*action(decision, pending, job))
                with self.rejected(409):
                    self.edit(job)

    def test_previous_drafts_stay_in_history_without_becoming_active_again(self):
        original = self.first_revision()
        earlier = self.submit(balanced=True)
        latest = self.submit()
        self.assertFalse(self.history()[1]["canResolve"])
        with self.rejected(409):
            self.app.change(*action(REJECT, earlier))
        self.assertEqual(self.app.change(*action(WITHDRAW, latest)), original)
        self.app = PilotFixture(self.home)
        rows = self.history()
        self.assertEqual([r["id"] for r in rows], [latest, earlier, original])
        self.assertEqual([r["id"] for r in rows if r["latest"]], [original])
        self.assertFalse(any(r["canResolve"] or r["eligible"] for r in rows))
        self.assertIsNone(rows[1]["decision"])
        self.check_decision(rows[0], WITHDRAW)
        for target in (earlier, latest, original):
            with self.subTest(target=target), self.rejected(409):
                self.app.change(*action(REJECT, target))
        with self.rejected(409):
            self.app.change("approver", "approve", ledger.body(base=1, id=earlier))
        self.assertEqual(self.history(), rows)

    def test_old_files_expire_and_fresh_issue_accepts_same_values(self):
        original = self.first_revision()
        other = self.first_revision("C01")
        other_file = self.edit("C01")
        prior_file = self.edit()
        pending = self.submit(balanced=True)
        during_review = self.edit()
        self.assertEqual(self.app.change(*action(REJECT, pending)), original)
        self.app = PilotFixture(self.home)
        before = self.app.status("editor")
        # 결정 직전에 발행한 파일은 원시 접수 번호가 같아도 만료되어야 한다.
        for book in (prior_file, during_review):
            with self.rejected(409):
                self.submit(book=book)
        self.assertEqual(self.app.status("editor"), before)
        self.assertEqual(self.current("C01")["batch"], other)
        self.submit("C01", book=other_file)
        with self.rejected(409):
            self.app.export("editor", "edit", ledger.body(base=1, id=original, cursor=original))
        issued = self.app.export("editor", "edit", ledger.body(base=1, id=original, cursor=pending))
        self.assertEqual(excelio.read_edit_context(issued, self.app.editkey)[2:], (1, pending))
        fresh = self.submit(balanced=True, book=issued)
        active, rejected, _ = self.history()
        self.assertNotEqual(fresh, pending)
        self.assertTrue(active["eligible"])
        self.assertEqual(active["changes"], rejected["changes"])
        self.assertEqual(active["result"], rejected["result"])
        self.app.change("approver", "approve", ledger.body(base=1, id=fresh))
        self.assertEqual(self.current()["revision"], 2)
        self.assertEqual(self.current()["batch"], fresh)
        self.assertTrue(self.history("C01")[0]["canResolve"])

    def test_later_revision_returns_to_its_own_approval(self):
        first = self.first_revision()
        second = self.submit(balanced=True)
        self.app.change("approver", "approve", ledger.body(base=1, id=second))
        signed = self.edit(base=2)
        revised = ledger.change(signed, {"E10": "2026-12-07 18:30"})
        draft = self.app.change("editor", "correct", ledger.body(
            base=2, workbook=ledger.encoded(revised), reason="시간 정정"))
        self.assertEqual(self.app.change(*action(REJECT, draft, base=2)), second)
        self.app = PilotFixture(self.home)
        status = self.current()
        self.assertEqual((status["batch"], status["revision"], status["cursor"]), (second, 2, draft))
        rejected, restored, original = self.history()
        self.check_decision(rejected, REJECT)
        self.assertEqual(rejected["changes"]["base"], 2)
        self.assertEqual([restored["id"], original["id"]], [second, first])
        self.assertTrue(restored["latest"])
        self.assertFalse(original["latest"])
        self.assertEqual(restored["result"]["total"], 3284585)
        self.assertEqual(original["result"]["total"], 3274607)

    def test_reason_role_scope_and_approved_target_are_checked(self):
        unsigned = self.upload()
        with self.rejected(409):
            self.app.change(*action(REJECT, unsigned, base=0))
        self.app.change("approver", "approve", ledger.body(id=unsigned))
        for decision in (WITHDRAW, REJECT):
            with self.rejected(409):
                self.app.change(*action(decision, unsigned))
        self.first_revision("C01")
        pending = self.submit()
        before = self.app.status("editor")
        for decision, wrong in ((WITHDRAW, "approver"), (REJECT, "editor")):
            actor, op, request = action(decision, pending)
            with self.subTest(op=op), self.rejected(403):
                self.app.change(wrong, op, request)
            with self.rejected(409):
                self.app.change(*action(decision, pending, "C01"))
            for reason in (None, "", " ", "임의입력_비공개", "입력 오류\n증빙 보완", ["증빙 보완"]):
                with self.subTest(op=op, reason=reason), self.assertRaises(Problem) as error:
                    self.app.change(actor, op, {**request, "reason": reason})
                self.assertEqual(error.exception.status, 422)
                self.assertNotIn("임의입력_비공개", str(error.exception))
            with self.rejected(422):
                self.app.change(actor, op, ledger.body(base=1, id=pending))
        self.assertEqual(self.app.status("editor"), before)
        self.assertEqual(self.app.change(*action(REJECT, pending)), unsigned)

    def test_competing_withdrawal_and_rejection_record_one_decision(self):
        original = self.first_revision("C01")
        pending = self.submit("C01")
        choices = (WITHDRAW, REJECT)
        calls = [action(d, pending, "C01") for d in choices]
        outcomes = self.run_pair(*calls)
        self.assertCountEqual(outcomes, (200, 409))
        winner = outcomes.index(200)
        self.check_decision(self.history("C01")[0], choices[winner])
        saved = self.app.status("approver")
        self.assertEqual(self.app.change(*calls[winner]), original)
        with self.rejected(409):
            self.app.change(*calls[1-winner])
        self.assertEqual(self.app.status("approver"), saved)

    def test_approval_racing_with_withdrawal_has_only_one_winner(self):
        original = self.first_revision()
        pending = self.submit(balanced=True)
        approve = ("approver", "approve", ledger.body(base=1, id=pending))
        approval, withdrawal = self.run_pair(approve, action(WITHDRAW, pending))
        latest, first = self.history()
        if approval == 200:
            self.assertIn(withdrawal, (409, 412))
            self.assertEqual(self.current()["batch"], pending)
            self.assertIsNone(latest["decision"])
            self.assertEqual(latest["revision"], 2)
            self.assertTrue(latest["latest"])
            self.assertFalse(first["latest"])
        else:
            self.assertEqual((approval, withdrawal), (409, 200))
            self.check_decision(latest, WITHDRAW)
            self.assertEqual(self.current()["batch"], original)
            self.assertTrue(first["latest"])
        self.assertFalse(latest["canResolve"])

    def test_log_failure_rolls_back_decision_and_ticket_invalidation(self):
        self.first_revision()
        pending = self.submit()
        signed = self.edit()
        before = self.app.status("editor")
        original_log = self.app.log

        def interrupted(*args, **kwargs):
            original_log(*args, **kwargs)
            raise RuntimeError("감사 기록 직후 시험 중단")

        with patch.object(self.app, "log", side_effect=interrupted), self.assertRaises(RuntimeError):
            self.app.change(*action(REJECT, pending))
        self.app = PilotFixture(self.home)
        self.assertEqual(self.app.status("editor"), before)
        self.assertTrue(self.history()[0]["canResolve"])
        self.assertIsNone(self.history()[0]["decision"])
        fresh = self.submit(balanced=True, book=signed)
        self.assertTrue(fresh > pending)

    def test_decision_replay_after_restart_preserves_later_pending_edit(self):
        original = self.first_revision()
        pending = self.submit()
        request = action(WITHDRAW, pending)
        self.assertEqual(self.app.change(*request), original)
        self.app = PilotFixture(self.home)
        self.check_decision(self.history()[0], WITHDRAW)
        new_pending = self.submit(balanced=True)
        self.app = PilotFixture(self.home)
        saved = self.app.status("editor")
        self.assertEqual(self.app.change(*request), original)
        actor, op, payload = request
        with self.rejected(409):
            self.app.change(actor, op, {**payload, "id": new_pending})
        self.assertEqual(self.app.status("editor"), saved)
        self.assertEqual(self.current()["cursor"], new_pending)
        self.assertTrue(self.history()[0]["canResolve"])


if __name__ == "__main__":
    unittest.main()
