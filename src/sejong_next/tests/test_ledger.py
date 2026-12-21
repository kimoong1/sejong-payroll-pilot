"""배포된 두 직종 예제로만 서비스와 임시 원장을 통합 검사한다."""
import base64
from concurrent.futures import ThreadPoolExecutor
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from contextlib import contextmanager, closing
from io import BytesIO
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from service import Problem, sample
if __package__:
    from .test_excel import change
else:
    from test_excel import change


def body(contract="A01", base=0, **values):
    return dict(contract=contract, base=base, request=uuid4().hex, **values)


def for_close(app, request):
    """A close must carry the exact checklist shown to the approving client."""
    view = app.status("approver")["closing"]
    row = next(r for r in view["rows"] if r["contract"] == request["contract"])
    assert row["canClose"] and row["snapshot"]
    return dict(request, cursor=request.get("cursor", row["cursor"]), closingSnapshot=row["snapshot"])


def encoded(blob):
    return base64.b64encode(blob).decode("ascii")


def correction(contract, book, *, balance=True, base=1):
    cells = {"E10": "2026-12-07 19:00"}
    if balance:
        cells.update({"E15": 26609, "E16": 13305} if contract == "A01" else {"E16": 27087, "E17": 13544})
    return body(contract, base, workbook=encoded(change(book, cells)),
                reason="시간과 명세 정정" if balance else "시간 정정")


class TestLedger(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = temp.name
        self.app = PilotFixture(self.home)

    @contextmanager
    def rejected(self, status):
        with self.assertRaises(Problem) as error:
            yield
        self.assertEqual(error.exception.status, status)

    def current(self, contract="A01"):
        return self.app.status("approver")["profiles"][contract]

    def upload(self, contract="A01"):
        attendance, allowance = sample(contract)
        request = body(contract, attendance=encoded(attendance), allowance=encoded(allowance))
        return self.app.change("editor", "upload", request)

    def first_revision(self, contract="A01"):
        batch = self.upload(contract)
        self.assertEqual(self.app.change("approver", "approve", body(contract, id=batch)), batch)
        return batch

    def edit(self, contract="A01", base=1):
        return self.app.export("editor", "edit", body(contract, base))

    def test_signed_round_trip_both_jobs(self):
        for contract, first, revised, gaps in (
            ("A01", 3274607, 3284585, {"L05": 6652, "L06": 3326}),
            ("C01", 3329210, 3339368, {"L06": 6772, "L07": 3386}),
        ):
            with self.subTest(contract=contract):
                initial = self.first_revision(contract)
                original = self.app.status("editor")["history"][0]["result"]
                self.assertEqual(original["minutes"], 10590)
                self.assertEqual((original["total"], original["declared"]), (first, first))
                self.assertEqual(original["annual_ordinary"], 33366500 if contract == "A01" else 33966500)
                self.assertEqual(original["annual_hours"], 2508)
                self.assertEqual((original["statutory_ot_min"], original["school_ot_min"]), (60, 90))
                self.assertEqual(original["school_ot_won"], 9979 if contract == "A01" else 10158)
                self.assertEqual(original["agreement_ref"], "CBA25-SJ-202612-v1.1")
                self.assertIs(original["real_payroll_enabled"], False)
                self.assertEqual(original["diff"], 0)
                self.assertFalse(original["issues"])
                # B의 시각 정정만 반영하면 두 줄이 어긋난다. 승인판은 A를 유지한다.
                draft = correction(contract, self.edit(contract), balance=False)
                held = self.app.change("editor", "correct", draft)
                info = self.app.status("approver")["history"][0]
                self.assertEqual(info["id"], held)
                self.assertFalse(info["eligible"])
                self.assertEqual(info["result"]["minutes"], 10620)
                self.assertEqual((info["result"]["total"], info["result"]["declared"]), (revised, first))
                self.assertEqual(info["result"]["diff"], revised - first)
                self.assertEqual({r["id"]: r["diff"] for r in info["result"]["items"] if r["diff"]}, gaps)
                with self.rejected(422):
                    self.app.change("approver", "approve", body(contract, 1, id=held))
                with self.rejected(409):
                    self.app.change("approver", "close", body(contract, 1, id=held))
                self.assertEqual(self.current(contract)["batch"], initial)
                # C는 승인판 A에서 다시 발행한 정정본에 일시와 두 명세액을 함께 넣는다.
                corrected = correction(contract, self.edit(contract))
                final = self.app.change("editor", "correct", corrected)
                info = self.app.status("approver")["history"][0]
                self.assertTrue(info["eligible"])
                self.assertEqual(info["result"]["total"], original["total"] + sum(gaps.values()))
                self.assertEqual((info["result"]["total"], info["result"]["declared"]), (revised, revised))
                self.assertEqual((info["result"]["statutory_ot_min"], info["result"]["school_ot_min"]), (90, 120))
                self.assertEqual(info["result"]["school_ot_won"], 13305 if contract == "A01" else 13544)
                self.assertEqual(info["result"]["agreement_digest"], original["agreement_digest"])
                self.assertEqual(info["result"]["diff"], 0)
                self.assertEqual([r["amount"] for r in info["result"]["items"] if r["code"] == "BONUS"], [500000])
                self.assertEqual((info["result"]["employee"], info["result"]["employer"]), (291520, 345820))
                with self.rejected(409):
                    self.app.change("approver", "approve", body(contract, 1, id=held))
                self.app.change("approver", "approve", body(contract, 1, id=final))
                self.assertEqual(self.current(contract)["revision"], 2)
                self.assertEqual(self.current(contract)["batch"], final)
                output = self.app.export("approver", "report", body(contract, id=final))
                with ZipFile(BytesIO(output)) as archive:
                    self.assertIn("승인판 2", archive.read("xl/worksheets/sheet1.xml").decode())
                    self.assertIn('name="적용근거"', archive.read("xl/workbook.xml").decode())
                self.app.change("approver", "close", for_close(self.app, body(contract, 2, id=final)))
                self.assertTrue(self.current(contract)["closed"])
                with self.rejected(409):
                    self.edit(contract, 2)
                with self.rejected(409):
                    self.app.change("editor", "sample", body(contract, 2))
        self.assertTrue(self.current("A01")["closed"])
        self.assertTrue(self.current("C01")["closed"])

    def test_role_separation_and_contract_binding(self):
        batch = self.upload()
        with self.rejected(403):
            self.app.change("editor", "approve", body(id=batch))
        with self.rejected(403):
            self.app.change("approver", "sample", body())
        with self.rejected(403):
            self.app.change("unknown", "close", body(id=batch))
        with self.rejected(403):
            self.app.export("approver", "edit", body())
        with self.rejected(404):
            self.app.export("approver", "report", body("C01", id=batch))
        self.app.change("approver", "approve", body(id=batch))
        self.first_revision("C01")
        request = correction("A01", self.edit())
        with self.rejected(403):
            self.app.change("editor", "correct", {**request, "contract": "C01"})
        self.assertEqual(self.current("C01")["revision"], 1)
        self.assertEqual(len(self.app.status("editor")["history"]), 2)

    def test_idempotency_token_consumption_and_stale_revision(self):
        first = body()
        batch = self.app.change("editor", "sample", first)
        self.assertEqual(self.app.change("editor", "sample", first), batch)
        with self.rejected(409):
            self.app.change("editor", "sample", {**first, "contract": "C01"})
        with self.rejected(409):
            self.app.change("editor", "sample", body())
        approved = body(id=batch)
        self.app.change("approver", "approve", approved)
        self.assertEqual(self.app.change("approver", "approve", approved), batch)
        stale = self.edit()
        request = correction("A01", self.edit())
        updated = self.app.change("editor", "correct", request)
        before = self.app.status("editor")
        self.assertEqual(self.app.change("editor", "correct", request), updated)
        with self.rejected(409):
            self.app.change("editor", "correct", {**request, "request": uuid4().hex})
        self.assertEqual(self.app.status("editor"), before)
        self.app.change("approver", "approve", body(base=1, id=updated))
        with self.rejected(412):
            self.app.change("editor", "correct", correction("A01", stale, base=2))
        with self.rejected(412):
            self.app.change("approver", "approve", body(base=1, id=updated))
        self.assertEqual(len(self.app.status("editor")["history"]), 2)

    def test_missing_change_expired_and_failed_transaction(self):
        self.first_revision()
        signed = self.edit()
        with self.rejected(422):
            self.app.change("editor", "correct", body(base=1, workbook=encoded(signed), reason="시간 정정"))
        request = correction("A01", signed)
        with patch("service.time.time", return_value=10**11), self.rejected(412):
            self.app.change("editor", "correct", request)
        before = self.app.status("editor")
        # 저장 직후 예외가 나도 미완료 접수와 이력 및 일회용 키 사용을 남기지 않는다.
        log = self.app.log
        def fail_after_logging(*args):
            log(*args)
            raise RuntimeError("시험 중단")
        with patch.object(self.app, "log", side_effect=fail_after_logging), self.assertRaises(RuntimeError):
            self.app.change("editor", "correct", request)
        self.assertEqual(self.app.status("editor"), before)
        self.app.change("editor", "correct", request)
        self.assertEqual(len(self.app.status("editor")["history"]), 2)

    def run_pair(self, first, second):
        gate = Barrier(2)
        def run(action):
            gate.wait(timeout=8)
            try:
                self.app.change(*action)
            except Problem as error:
                return error.status
            return 200
        with ThreadPoolExecutor(max_workers=2) as threads:
            return list(threads.map(run, (first, second)))

    def test_concurrent_approvers(self):
        batch = self.upload()
        results = self.run_pair(("approver", "approve", body(id=batch)),
                                ("approver", "approve", body(id=batch)))
        self.assertCountEqual(results, [200, 412])
        self.assertEqual(self.current()["revision"], 1)
        events = self.app.status("editor")["events"]
        self.assertEqual(sum(r["action"] == "검산 승인" for r in events), 1)

    def test_concurrent_close_or_correction(self):
        batch = self.first_revision()
        close = ("approver", "close", for_close(self.app, body(base=1, id=batch)))
        correct = ("editor", "correct", correction("A01", self.edit()))
        outcomes = self.run_pair(close, correct)
        self.assertCountEqual(outcomes, [200, 409])
        state = self.app.status("editor")
        self.assertEqual(state["profiles"]["A01"]["closed"], outcomes[0] == 200)
        self.assertEqual(len(state["history"]), 1 if outcomes[0] == 200 else 2)
        self.assertEqual(self.current()["batch"], batch)

    def test_restart_keeps_keys_records_requests_and_close(self):
        self.first_revision()
        request = correction("A01", self.edit())
        previous = self.app.status("editor")
        self.app = PilotFixture(self.home)
        self.assertEqual(previous, self.app.status("editor"))
        batch = self.app.change("editor", "correct", request)
        self.app.change("approver", "approve", body(base=1, id=batch))
        self.app.change("approver", "close", for_close(self.app, body(base=2, id=batch)))
        closed = self.app.status("approver")
        self.app = PilotFixture(self.home)
        self.assertEqual(self.app.change("editor", "correct", request), batch)
        self.assertEqual(closed, self.app.status("approver"))
        self.assertTrue(self.current()["closed"])

    def test_event_guard_and_invalid_chain_fail_closed(self):
        self.first_revision()
        with self.assertRaises(sqlite3.IntegrityError), self.app.tx() as conn:
            conn.execute("UPDATE events SET subject='changed' WHERE id=1")
        # 위·변조된 감사행을 임시 시험 DB에만 추가한다. 원래 행의 수정 금지는 유지한다.
        with closing(sqlite3.connect(self.app.dbfile,isolation_level=None)) as conn:
            conn.execute("""INSERT INTO events(id,made,actor,action,subject,previous,seal)
                            SELECT id+1,made,actor,action,subject,seal,seal FROM events ORDER BY id DESC LIMIT 1""")
        with self.rejected(503):
            self.app.status("editor")
        with self.rejected(503):
            self.app.change("editor", "sample", body("C01"))
        with self.rejected(503):
            PilotFixture(self.home)


if __name__ == "__main__":
    unittest.main()

