"""P27 산정 근거가 미확정인 계약의 요청을 별도 임시 원장에서 검증한다."""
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


HOLD = "산정 기준을 확인하세요."


class TestBasisService(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    edit = ledger.TestLedger.edit
    current = ledger.TestLedger.current
    rejected = ledger.TestLedger.rejected

    def hold(self, contract):
        assess = service.basis.assess

        def assess_one(seed, policy):
            view = assess(seed, policy)
            if seed["contract_id"] == contract:
                return dict(view, ok=False, reason=HOLD)
            return view

        return patch("service.basis.assess", side_effect=assess_one)

    def snapshot(self):
        # 상태 화면에 나타나지 않는 요청 키, 정정본 사용 여부와 원장 서명까지 비교한다.
        with self.app.tx(False) as db:
            return sha256("\n".join(db.iterdump()).encode()).hexdigest()

    def test_both_roles_can_inspect_sources_and_period_before_any_submission(self):
        original = self.snapshot()
        for job in ("A01", "C01"):
            with self.subTest(contract=job):
                seed = self.app.seed[job]
                view = self.app.status("editor")["profiles"][job]["basis"]
                self.assertEqual(view, self.current(job)["basis"])
                self.assertIs(view["ok"], True)
                self.assertEqual(view["reason"], "")
                self.assertEqual(view["version"], seed["versions"]["rules"])
                self.assertEqual(view["insurance"], seed["versions"]["insurance"])
                self.assertEqual(view["profile"], seed["profile"])
                self.assertIn(seed["job"].split("(")[0], view["target"])
                self.assertEqual(view["month"], seed["month"])
                self.assertEqual(view["period"]["start"], "2026-12-01")
                self.assertEqual(view["period"]["end"], "2026-12-31")
                agreement = view["agreement"]
                self.assertEqual(agreement["signed"], seed["agreement"]["signed"])
                self.assertEqual(agreement["end"], seed["agreement"]["initial_end"])
                self.assertIn("가정", agreement["successor"])
                self.assertTrue(agreement["review"])
                self.assertTrue(view["review"])
                self.assertTrue(view["assumptions"])
                self.assertTrue(all(isinstance(x, str) and x for x in view["assumptions"]))
                for item in view["fingerprints"]:
                    self.assertTrue(item["source"] and item["label"] and item["kind"])
                    self.assertRegex(item["sha256"], r"^[a-f0-9]{64}$")
                hashes = {item["sha256"] for item in view["fingerprints"]}
                self.assertIn(seed["agreement"]["source_sha256"], hashes)
                self.assertIn(sha256((service.ROOT/"payroll.py").read_bytes()).hexdigest(), hashes)
        self.assertEqual(self.snapshot(), original)

    def test_unresolved_at_start_blocks_sample_and_upload_only_for_affected_contract(self):
        pair = service.sample("A01")
        request = ledger.body(attendance=ledger.encoded(pair[0]), allowance=ledger.encoded(pair[1]))
        with self.hold("A01"):
            self.app = PilotFixture(self.home)
            for role in ("editor", "approver"):
                profiles = self.app.status(role)["profiles"]
                self.assertIs(profiles["A01"]["basis"]["ok"], False)
                self.assertEqual(profiles["A01"]["basis"]["reason"], HOLD)
                self.assertIsNone(profiles["A01"]["preview"])
                self.assertIs(profiles["C01"]["basis"]["ok"], True)
                self.assertTrue(profiles["C01"]["preview"]["fixed"])
            original = self.snapshot()
            for op, payload in (("sample", ledger.body()), ("upload", request)):
                with self.subTest(op=op), self.rejected(412):
                    self.app.change("editor", op, payload)
            self.assertEqual(self.snapshot(), original)
            self.first_revision("C01")
            self.assertEqual(self.current("C01")["revision"], 1)
            self.assertEqual(self.current("A01")["revision"], 0)
        self.assertTrue(self.current("A01")["preview"]["fixed"])
        batch = self.app.change("editor", "upload", request)
        self.assertEqual(self.app.change("approver", "approve", ledger.body(id=batch)), batch)

    def test_recheck_at_approval_ignores_stale_client_verdict_and_allows_retry(self):
        batch = self.upload("C01")
        approve = ledger.body("C01", id=batch)
        previous = self.current("C01")["basis"]
        self.assertTrue(self.app.status("approver")["history"][0]["eligible"])
        original = self.snapshot()
        with self.hold("C01"):
            self.assertFalse(self.app.status("approver")["history"][0]["eligible"])
            self.assertIsNone(self.current("C01")["preview"])
            with self.rejected(412):
                self.app.change("approver", "approve", approve)
            # 승인을 요청한 화면에 표시됐던 정상 판정을 보내도 서버가 다시 판정한다.
            with self.rejected(412):
                self.app.change("approver", "approve", dict(approve, basis=previous))
            self.assertEqual(self.snapshot(), original)
        self.assertEqual(self.app.change("approver", "approve", approve), batch)
        self.assertEqual(self.current("C01")["revision"], 1)

    def test_unresolved_blocks_issuance_correction_notice_and_closing_without_consuming_ticket(self):
        batch = self.first_revision()
        signed = self.edit()
        corrected = ledger.correction("A01", signed)
        profile = self.app.status("editor")["profiles"]["A01"]
        source = next(s for s in profile["noticeLedger"]["choices"] if s["ref"] == "A01-N02-202612-2")
        target = ledger.body(base=1, id=batch, cursor=batch)
        notice = ledger.body(base=1, id=batch, cursor=batch, notice=source)
        original = self.snapshot()
        with self.hold("A01"):
            self.assertFalse(self.app.status("editor")["profiles"]["A01"]["noticeLedger"]["canRegister"])
            with self.rejected(412):
                self.edit()
            with self.rejected(403):
                self.app.export("approver", "edit", target)
            for role, op, payload in (("editor", "correct", corrected), ("editor", "notice", notice),
                                      ("approver", "close", target)):
                with self.subTest(op=op), self.rejected(412):
                    self.app.change(role, op, payload)
            self.assertEqual(self.snapshot(), original)
            self.assertFalse(self.current()["closed"])
        # 발행 때의 원장과 산정판이 그대로면 기존 서명 정정본을 다시 쓸 수 있다.
        self.app = PilotFixture(self.home)
        draft = self.app.change("editor", "correct", corrected)
        self.assertGreater(draft, batch)
        self.assertTrue(self.app.status("approver")["history"][0]["eligible"])

    def test_history_and_resolution_remain_available_without_revising_signed_pay(self):
        for job, actor, op, reason in (("A01", "editor", "withdraw", "입력 오류"),
                                       ("C01", "approver", "reject", "증빙 보완")):
            with self.subTest(job=job, op=op):
                approved = self.first_revision(job)
                signed_result = self.app.status("approver")["history"][0]["result"]
                draft = self.app.change("editor", "correct", ledger.correction(job, self.edit(job)))
                with self.hold(job):
                    self.app = PilotFixture(self.home)
                    pending = self.app.status(actor)["history"][0]
                    self.assertFalse(pending["eligible"])
                    self.assertTrue(pending["canResolve"])
                    for role in ("editor", "approver"):
                        for export, sheet in (("report", "적용근거"), ("notice-export", "통지근거")):
                            raw = self.app.export(role, export, ledger.body(job, id=approved))
                            with ZipFile(BytesIO(raw)) as book:
                                self.assertIn(sheet, book.read("xl/workbook.xml").decode())
                    result = self.app.change(actor, op, ledger.body(job, 1, id=draft, reason=reason))
                    self.assertEqual(result, approved)
                    state = self.app.status(actor)
                    self.assertEqual(state["profiles"][job]["revision"], 1)
                    self.assertEqual(state["profiles"][job]["batch"], approved)
                    self.assertEqual(state["history"][0]["decision"]["op"], op)
                    self.assertEqual(state["history"][1]["result"], signed_result)
                    close = ledger.body(job, 1, id=approved, cursor=draft)
                    with self.rejected(412):
                        self.app.change("approver", "close", close)
                self.app.change("approver", "close", ledger.for_close(self.app, close))
                self.assertTrue(self.current(job)["closed"])


if __name__ == "__main__":
    unittest.main()
