"""가상 고지의 원통지 연결, 소급 차액과 검산 승인 경합을 임시 원장에서 검사한다."""
from datetime import datetime
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from service import Problem

if __package__:
    from . import test_ledger as ledger
else:
    import test_ledger as ledger


JOBS = ("A01", "C01")
ORIGINALS = [
    ("N01", "국민연금", 142500, 142500),
    ("N02", "건강보험", 107850, 107850),
    ("N03", "장기요양", 14170, 14170),
    ("N04", "고용보험", 27000, 52500),
    ("N05", "산재보험", 0, 28800),
]
FIELDS = {"ref", "code", "label", "period", "applied", "seq", "root", "previous",
          "employee", "employer", "reason", "proof"}


class TestNoticeHistory(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    edit = ledger.TestLedger.edit
    rejected = ledger.TestLedger.rejected
    run_pair = ledger.TestLedger.run_pair

    def approve_first(self, job="A01", app=None):
        app = app or self.app
        bid = app.change("editor", "sample", ledger.body(job))
        app.change("approver", "approve", ledger.body(job, id=bid))
        return bid

    def notices(self, job="A01", role="editor"):
        return self.app.status(role)["profiles"][job]["noticeLedger"]

    def choose(self, suffix="N02-202612-2", job="A01"):
        available = self.notices(job)["choices"]
        by_ref = {item["ref"]: item for item in available}
        self.assertEqual(len(by_ref), len(available))
        ref = job + "-" + suffix
        self.assertIn(ref, by_ref)
        self.assertEqual(set(by_ref[ref]), FIELDS)
        return by_ref[ref]

    def request(self, item, job="A01"):
        profile = self.app.status("editor")["profiles"][job]
        return ledger.body(job, profile["revision"], id=profile["batch"],
                           cursor=profile["cursor"], notice=item)

    def receive(self, suffix, job="A01"):
        item = self.choose(suffix, job)
        request = self.request(item, job)
        self.assertEqual(self.app.change("editor", "notice", request), request["id"])
        row = self.notices(job)["rows"][-1]
        self.assertEqual({k: row[k] for k in FIELDS}, item)
        self.assertEqual(row["batch"], request["id"])
        self.assertIsNotNone(datetime.fromisoformat(row["made"]).tzinfo)
        return row

    def invalid(self, request, app=None):
        with self.assertRaises(Problem) as caught:
            (app or self.app).change("editor", "notice", request)
        self.assertIn(caught.exception.status, (409, 422))

    def test_only_the_first_approval_establishes_five_current_originals(self):
        for job in JOBS:
            with self.subTest(job=job):
                bid = self.app.change("editor", "sample", ledger.body(job))
                self.assertEqual(self.notices(job)["rows"], [])
                self.assertFalse(self.notices(job)["canRegister"])
                self.app.change("approver", "approve", ledger.body(job, id=bid))
                data = self.notices(job)
                self.assertTrue(data["canRegister"])
                self.assertEqual(data["mismatch"], [])
                self.assertEqual((data["retroEmployee"], data["retroEmployer"]), (0, 0))
                self.assertEqual(len(data["rows"]), 5)
                self.assertEqual([(r["code"], r["label"], r["employee"], r["employer"])
                                  for r in data["rows"]], ORIGINALS)
                for row in data["rows"]:
                    self.assertEqual(row["ref"], f"{job}-{row['code']}-202612-1")
                    self.assertEqual((row["period"], row["applied"], row["seq"]),
                                     ("2026-12", "2026-12", 1))
                    self.assertEqual((row["root"], row["previous"], row["batch"]), (row["ref"], None, bid))
                    self.assertEqual((row["deltaEmployee"], row["deltaEmployer"]), (0, 0))
                self.assertCountEqual([item["ref"] for item in data["choices"]],
                                      [f"{job}-{code}-{tail}" for code, *_ in ORIGINALS
                                       for tail in ("202612-2", "202611-1")])
                self.assertEqual(self.notices(job, "approver")["rows"], data["rows"])

    def test_current_correction_and_reversal_preserve_approved_amounts(self):
        for job in JOBS:
            with self.subTest(job=job):
                first = self.approve_first(job)
                prior = self.app.status("editor")["history"]
                original = self.notices(job)["rows"][1]
                second = self.receive("N02-202612-2", job)
                self.assertEqual((second["deltaEmployee"], second["deltaEmployer"]), (10, 10))
                self.assertEqual((second["employee"], second["employer"]), (107860, 107860))
                self.assertEqual((second["root"], second["previous"]), (original["ref"], original["ref"]))
                self.assertEqual(self.notices(job)["mismatch"], ["건강보험"])
                with self.rejected(409):
                    self.app.change("approver", "close", ledger.body(job, 1, id=first, cursor=first))
                self.app = PilotFixture(self.home)
                third = self.receive("N02-202612-3", job)
                self.assertEqual((third["deltaEmployee"], third["deltaEmployer"]), (-10, -10))
                self.assertEqual((third["root"], third["previous"]), (original["ref"], second["ref"]))
                self.assertEqual(self.notices(job)["mismatch"], [])
                self.assertEqual(self.app.status("editor")["history"], prior)
                self.assertEqual((self.notices(job)["retroEmployee"], self.notices(job)["retroEmployer"]), (0, 0))

    def test_retro_requires_prior_record_and_counts_only_differences(self):
        for job in JOBS:
            with self.subTest(job=job):
                first = self.approve_first(job)
                initial = self.app.status("approver")["history"]
                source = self.receive("N01-202611-1", job)
                self.assertEqual((source["period"], source["applied"]), ("2026-11", "2026-11"))
                self.assertEqual((source["employee"], source["employer"]), (142500, 142500))
                self.assertEqual((self.notices(job)["retroEmployee"], self.notices(job)["retroEmployer"]), (0, 0))
                retro = self.choose("N01-202611-2", job)
                self.assertTrue(retro["reason"] and retro["proof"])
                # 다른 임시 원장에서 같은 계약과 같은 차수를 골라도 원통지 없이 소급할 수 없다.
                with TemporaryDirectory() as other:
                    app = PilotFixture(other)
                    bid = self.approve_first(job, app)
                    snapshot = app.status("editor")
                    self.invalid(ledger.body(job, 1, id=bid, cursor=bid, notice=retro), app)
                    self.assertEqual(app.status("editor"), snapshot)
                snapshot = self.app.status("editor")
                for field in ("root", "previous", "proof", "reason"):
                    with self.subTest(missing=field):
                        self.invalid(self.request({k: v for k, v in retro.items() if k != field}, job))
                        self.invalid(self.request(dict(retro, **{field: ""}), job))
                self.assertEqual(self.app.status("editor"), snapshot)
                corrected = self.receive("N01-202611-2", job)
                self.assertEqual((corrected["root"], corrected["previous"]), (source["ref"], source["ref"]))
                self.assertEqual((corrected["period"], corrected["applied"]), ("2026-11", "2026-12"))
                self.assertEqual((corrected["employee"], corrected["employer"]), (143000, 142800))
                self.assertEqual((corrected["deltaEmployee"], corrected["deltaEmployer"]), (500, 300))
                self.app = PilotFixture(self.home)
                state = self.notices(job)
                self.assertEqual((state["retroEmployee"], state["retroEmployer"]), (500, 300))
                self.assertEqual(state["mismatch"], [])
                self.assertEqual(self.app.status("approver")["history"], initial)
                self.app.change("approver", "close", ledger.for_close(self.app, ledger.body(job, 1, id=first, cursor=first)))
                self.assertFalse(self.notices(job)["canRegister"])
                self.assertEqual(self.notices(job)["rows"], state["rows"])
                with self.rejected(409):
                    self.app.change("editor", "notice", self.request(state["choices"][0], job))

    def test_interleaved_retro_reductions_zeroes_and_cancellations(self):
        self.approve_first()
        for code in ("N01", "N04", "N05"):
            self.receive(code+"-202611-1")
        for code, own, employer in (("N04", -90, -140), ("N01", 500, 300), ("N05", 0, 200)):
            row = self.receive(code+"-202611-2")
            self.assertEqual((row["deltaEmployee"], row["deltaEmployer"]), (own, employer))
            self.assertEqual(row["previous"], "A01-"+code+"-202611-1")
        self.assertEqual((self.notices()["retroEmployee"], self.notices()["retroEmployer"]), (410, 360))
        # 12월 원통지가 같은 보험에 있어도 11월 차수끼리만 상계한다.
        for code, own, employer in (("N01", -90, 60), ("N04", 0, 200), ("N05", 0, 0)):
            row = self.receive(code+"-202611-3")
            self.assertEqual(row["root"], "A01-"+code+"-202611-1")
            self.assertEqual(row["previous"], "A01-"+code+"-202611-2")
            data = self.notices()
            self.assertEqual((data["retroEmployee"], data["retroEmployer"]), (own, employer))
            self.assertFalse(any(c["period"] == "2026-11" and c["code"] == code for c in data["choices"]))
            self.assertFalse(data["mismatch"])

    def test_source_and_request_context_must_match_the_trusted_notice(self):
        bid = self.approve_first()
        self.approve_first("C01")
        data = self.choose()
        request = self.request(data)
        initial = self.app.status("editor")
        with self.rejected(403):
            self.app.change("approver", "notice", request)
        with self.rejected(412):
            self.app.change("editor", "notice", dict(request, base=0))
        self.invalid(self.request(data, "C01"))
        self.invalid(dict(request, cursor=bid+1))
        self.invalid(dict(request, id=bid+1))
        for key in ("notice", "id", "cursor"):
            self.invalid({k: v for k, v in request.items() if k != key})
        for field, value in (("employee", 107850), ("employer", 0), ("seq", 3), ("seq", 2.0),
                             ("code", "N01"), ("label", "다른 보험"), ("ref", "A01-N02-202612-3"),
                             ("period", "2026-10"), ("applied", "2027-01"), ("proof", "임의 근거"),
                             ("previous", "A01-N01-202612-1"), ("root", "C01-N02-202612-1"),
                             ("reason", "임의 사유"), ("extra", "허용하지 않은 필드")):
            with self.subTest(field=field, value=value):
                self.invalid(dict(request, notice=dict(data, **{field: value})))
        self.invalid(self.request(dict(self.choose("N01-202611-1"), seq=True)))
        self.assertEqual(self.app.status("editor"), initial)
        self.assertEqual(self.app.change("editor", "notice", request), bid)
        self.assertEqual(self.notices("C01")["rows"], initial["profiles"]["C01"]["noticeLedger"]["rows"])

    def test_idempotent_replay_and_stale_or_duplicate_notifications(self):
        bid = self.approve_first()
        second = self.choose()
        req = self.request(second)
        self.assertEqual(self.app.change("editor", "notice", req), bid)
        snapshot = self.app.status("editor")
        self.assertEqual(self.app.change("editor", "notice", req), bid)
        self.invalid(self.request(second))
        third = self.choose("N02-202612-3")
        with self.rejected(409):
            self.app.change("editor", "notice", dict(req, notice=third))
        self.assertEqual(self.app.status("editor"), snapshot)
        self.receive("N02-202612-3")
        self.app = PilotFixture(self.home)
        snapshot = self.app.status("editor")
        self.invalid(self.request(second))
        self.invalid(self.request(third))
        self.assertEqual(self.app.change("editor", "notice", req), bid)
        self.assertEqual(self.app.status("editor"), snapshot)

    def test_pending_payroll_and_unresolved_notice_cannot_bypass_each_other(self):
        first = self.approve_first()
        self.receive("N02-202612-2")
        third = self.choose("N02-202612-3")
        draft = self.app.change("editor", "correct", ledger.correction("A01", self.edit()))
        self.assertFalse(self.notices()["canRegister"])
        self.invalid(self.request(third))
        with self.rejected(409):
            self.app.change("approver", "approve", ledger.body(base=1, id=draft))
        self.app.change("editor", "withdraw", ledger.body(base=1, id=draft, reason="정정 취소"))
        self.invalid(ledger.body(base=1, id=first, cursor=first, notice=third))
        self.receive("N02-202612-3")
        old = self.request(self.choose("N01-202611-1"))
        amended = self.app.change("editor", "correct", ledger.correction("A01", self.edit()))
        self.app.change("approver", "approve", ledger.body(base=1, id=amended))
        with self.rejected(412):
            self.app.change("editor", "notice", old)
        prior = self.notices()["rows"]
        self.assertEqual(len(prior), 7)
        self.assertEqual({row["batch"] for row in prior}, {first})
        self.assertEqual(self.receive("N01-202611-1")["batch"], amended)

    def test_current_notice_expires_all_edits_for_its_own_contract_only(self):
        for job in JOBS:
            self.approve_first(job)
        old = [ledger.correction("A01", self.edit()) for _ in range(2)]
        other = ledger.correction("C01", self.edit("C01"))
        self.receive("N02-202612-2")
        for request in old:
            with self.rejected(409):
                self.app.change("editor", "correct", request)
        self.receive("N02-202612-3")
        # 복원 통지 뒤에도 이미 만료된 서식의 효력은 되살아나지 않는다.
        with self.rejected(409):
            self.app.change("editor", "correct", old[0])
        fresh = ledger.correction("A01", self.edit())
        self.receive("N01-202611-1")
        self.receive("N01-202611-2")
        for request in (other, fresh):
            bid = self.app.change("editor", "correct", request)
            self.assertEqual(self.app.status("editor")["history"][0]["id"], bid)

    def test_notice_and_audit_roll_back_if_expiring_an_edit_fails(self):
        self.approve_first()
        issued = ledger.correction("A01", self.edit())
        request = self.request(self.choose())
        before = self.app.status("editor")
        with patch.object(self.app, "consume", side_effect=RuntimeError("시험 중단")):
            with self.assertRaises(RuntimeError):
                self.app.change("editor", "notice", request)
        self.app = PilotFixture(self.home)
        self.assertEqual(self.app.status("editor"), before)
        self.app.change("editor", "correct", issued)

    def test_concurrent_registration_commits_each_unique_notice_once(self):
        self.approve_first()
        item = self.choose()
        actions = [("editor", "notice", self.request(item)) for _ in range(2)]
        self.assertCountEqual(self.run_pair(*actions), [200, 409])
        self.assertEqual(len(self.notices()["rows"]), 6)
        issue = ("editor", "notice", self.request(self.choose("N02-202612-3")))
        self.assertEqual(self.run_pair(issue, issue), [200, 200])
        self.app = PilotFixture(self.home)
        data = self.notices()
        self.assertEqual(len(data["rows"]), 7)
        self.assertFalse(data["mismatch"])

    def test_closing_and_registering_a_current_difference_are_mutually_exclusive(self):
        first = self.approve_first()
        notice = ("editor", "notice", self.request(self.choose()))
        close = ("approver", "close", ledger.for_close(self.app, ledger.body(base=1, id=first, cursor=first)))
        results = self.run_pair(notice, close)
        self.assertCountEqual(results, [200, 409])
        self.app = PilotFixture(self.home)
        profile = self.app.status("editor")["profiles"]["A01"]
        self.assertEqual(profile["closed"], results[1] == 200)
        self.assertEqual(profile["noticeLedger"]["mismatch"], ["건강보험"] if results[0] == 200 else [])
