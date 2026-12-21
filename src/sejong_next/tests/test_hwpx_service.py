"""P35. 배포용 가상 서식과 임시 원장으로 한글 명세서 접수 경계를 검사한다."""
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import uuid4

import service

if __package__:
    from . import test_excel as excel, test_http as http, test_ledger as ledger
else:
    import test_excel as excel, test_http as http, test_ledger as ledger


def form(contract):
    folder = service.ROOT / "samples"
    if contract == "C01":
        folder /= "kitchen"
    source, = folder.glob("03_*.hwpx")
    return source.read_bytes()


def inputs(contract="A01"):
    return dict(contract=contract, attendance=ledger.encoded(service.sample(contract)[0]),
                allowance=ledger.encoded(form(contract)))


class TestHwpxService(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    rejected = ledger.TestLedger.rejected
    upload = ledger.TestLedger.upload
    edit = ledger.TestLedger.edit

    def fingerprint(self):
        with self.app.tx(False) as db:
            self.app.verify(db)
            return service.sha("\n".join(db.iterdump()))

    def preview(self, data):
        return self.app.hwpx("editor", "hwpx-preview", data)

    def prepare(self, contract="A01"):
        data = inputs(contract)
        view = self.preview(data)
        self.assertTrue(view["ok"], view["issues"])
        self.assertRegex(view["snapshot"], r"^[0-9a-f]{64}$")
        return dict(data, snapshot=view["snapshot"], request=uuid4().hex)

    def submit(self, data):
        return self.app.hwpx("editor", "hwpx-submit", data)["id"]

    def test_preview_has_only_selected_job_and_does_not_write(self):
        original = self.fingerprint()
        for code, count, total in (("A01", 10, 3274607), ("C01", 11, 3329210)):
            with self.subTest(contract=code):
                view = self.preview(inputs(code))
                self.assertTrue(view["ok"])
                self.assertEqual(view["issues"], [])
                self.assertEqual((view["contract"], view["job"], view["month"]),
                                 (code, service.CODES[code], "2026-12"))
                self.assertEqual((view["items"], view["notices"]), (count, 5))
                self.assertEqual((view["total"], view["employee"], view["employer"]),
                                 (total, 291520, 345820))
                self.assertFalse({"attendance", "allowance", "facts", "sources"} & view.keys())
        self.assertEqual(original, self.fingerprint())

    def test_same_facts_results_approval_and_ledger_totals_as_excel(self):
        with TemporaryDirectory() as directory:
            normal = PilotFixture(directory)
            for code in ("A01", "C01"):
                att, pay = service.sample(code)
                plain = ledger.body(code, attendance=ledger.encoded(att), allowance=ledger.encoded(pay))
                expected = normal.change("editor", "upload", plain)
                bid = self.submit(self.prepare(code))
                with normal.tx(False) as other, self.app.tx(False) as db:
                    self.app.verify(db)
                    reference = other.execute("SELECT * FROM batches WHERE id=?", (expected,)).fetchone()
                    actual = db.execute("SELECT * FROM batches WHERE id=?", (bid,)).fetchone()
                    for column in ("contract", "base", "policy", "facts", "result", "digest"):
                        self.assertEqual(actual[column], reference[column], (code, column))
                    self.assertEqual(actual["origin"], "한글 명세서 접수")
                    self.assertEqual(json.loads(actual["sources"]), [service.sha(att), service.sha(form(code))])
                    self.assertIs(json.loads(actual["result"])["real_payroll_enabled"], False)
                pending = self.app.status("approver")["school"]["totals"]
                self.assertEqual((pending["pending"], pending["total"]), (1, 0 if code == "A01" else 3274607))
                with self.rejected(403):
                    self.app.change("editor", "approve", ledger.body(code, id=bid))
                for app, number in ((self.app, bid), (normal, expected)):
                    app.change("approver", "approve", ledger.body(code, id=number))
                totals = self.app.status("editor")["school"]["totals"]
                self.assertEqual(totals, normal.status("editor")["school"]["totals"])
            self.assertEqual((totals["approved"], totals["pending"], totals["total"], totals["cost"]),
                             (2, 0, 6603817, 7295457))

    def test_signed_excel_correction_follows_first_hwpx_approval(self):
        first = self.submit(self.prepare())
        self.app.change("approver", "approve", ledger.body(id=first))
        second = self.app.change("editor", "correct", ledger.correction("A01", self.edit()))
        self.assertEqual(self.app.status("editor")["school"]["totals"]["total"], 3274607)
        self.app.change("approver", "approve", ledger.body("A01", 1, id=second))
        state = self.app.status("editor")
        self.assertEqual(state["profiles"]["A01"]["revision"], 2)
        self.assertEqual(state["school"]["totals"]["total"], 3284585)
        self.assertEqual([row["id"] for row in state["history"]], [second, first])

    def test_time_edit_without_matching_pay_is_held_and_has_no_receipt(self):
        original = self.fingerprint()
        # 12월 7일의 실제 종료 시각만 18시 30분에서 19시로 바꾼다.
        att = ledger.change(service.sample("A01")[0], {"E29": 46363 + 19/24}, "xl/worksheets/sheet2.xml")
        view = self.preview(dict(inputs(), attendance=ledger.encoded(att)))
        self.assertFalse(view["ok"])
        self.assertIsNone(view["snapshot"])
        self.assertTrue(any("명세 차이" in message for message in view["issues"]))
        self.assertEqual(original, self.fingerprint())

    def test_crossed_contract_and_disguised_or_malformed_files_rejected(self):
        original = self.fingerprint()
        a, c = inputs(), inputs("C01")
        cases = [
            dict(a, contract="C01"), dict(a, attendance=c["attendance"]), dict(a, allowance=c["allowance"]),
            dict(a, allowance=ledger.encoded(service.sample("A01")[1])), dict(a, attendance=a["allowance"]),
            dict(a, attendance="!"), dict(a, allowance=[]), dict(a, allowance=""),
            dict(a, allowance=ledger.encoded(bytes(service.LIMIT + 1))),
        ]
        for index, data in enumerate(cases):
            with self.subTest(case=index), self.rejected(422):
                self.preview(data)
        self.assertEqual(original, self.fingerprint())

    def test_only_server_calculated_fields_and_supported_contracts(self):
        q = self.prepare()
        original = self.fingerprint()
        for code in ("unknown", "../C01", None, True, []):
            with self.rejected(422):
                self.app.hwpx("editor", "hwpx-form", {"contract": code})
        with self.rejected(422):
            self.app.hwpx("editor", "hwpx-form", {"contract": "A01", "filename": "user.hwpx"})
        with self.rejected(422):
            self.preview(q)
        for field in ("id", "basis", "total", "employee", "approval", "facts", "filename", "paymentDate"):
            with self.subTest(field=field), self.rejected(422):
                self.submit(dict(q, **{field: 1}))
        with self.rejected(422):
            self.submit(dict(q, request="bad-key"))
        self.assertEqual(original, self.fingerprint())

    def test_snapshot_binds_exact_files_contract_and_issuing_ledger(self):
        q = self.prepare()
        original = self.fingerprint()
        # The XML remains semantically identical, but its source digest changes.
        att = service.sample("A01")[0]
        changed = excel.rewrite(att, excel.SHEET, lambda xml: xml + b"\n")
        alternate = dict(inputs(), attendance=ledger.encoded(changed))
        self.assertNotEqual(q["snapshot"], self.preview(alternate)["snapshot"])
        for data in (dict(q, **alternate), dict(q, **inputs("C01")), dict(q, snapshot="0"*64)):
            with self.rejected(409):
                self.submit(data)
        with TemporaryDirectory() as directory:
            other = PilotFixture(directory)
            with self.rejected(409):
                other.hwpx("editor", "hwpx-submit", q)
            self.assertFalse(other.status("editor")["history"])
        self.assertEqual(original, self.fingerprint())

    def test_basis_and_parser_are_checked_again_on_commit(self):
        original = self.fingerprint()
        q = self.prepare()
        for guard in (patch.dict(self.app.policy, {"A01": "0"*64}),
                      patch.object(service, "HWPX_HASH", "0"*64)):
            with guard:
                with self.rejected(412):
                    self.preview(inputs())
                with self.rejected(412):
                    self.submit(q)
        self.assertEqual(original, self.fingerprint())

    def test_excel_receipt_between_preview_and_commit_cannot_be_overwritten(self):
        q = self.prepare()
        first = self.upload()
        for action in (None, "approve", "close"):
            if action:
                request = ledger.body("A01", int(action == "close"), id=first)
                if action == "close":
                    request = ledger.for_close(self.app, request)
                self.app.change("approver", action, request)
            original = self.fingerprint()
            with self.rejected(409):
                self.preview(inputs())
            with self.rejected(409):
                self.submit(q)
            self.assertEqual(original, self.fingerprint())

    def test_error_after_batch_and_event_insert_rolls_back_then_allows_retry(self):
        q = self.prepare()
        original = self.fingerprint()
        insert = self.app.insert

        def fail_after_insert(*args, **kwargs):
            insert(*args, **kwargs)
            raise sqlite3.OperationalError("simulated write failure")

        with patch.object(self.app, "insert", fail_after_insert), self.assertRaises(sqlite3.OperationalError):
            self.submit(q)
        self.assertEqual(original, self.fingerprint())
        self.assertEqual(self.submit(q), 1)

    def test_concurrent_requests_commit_once_and_same_key_is_idempotent(self):
        q = self.prepare()
        gate = Barrier(2)

        def send(data):
            gate.wait(5)
            try:
                return self.submit(data)
            except service.Problem as exc:
                return exc.status

        requests = (q, dict(q, request=uuid4().hex))
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(send, data) for data in requests]
            results = [future.result(15) for future in futures]
        self.assertEqual(sorted(results), [1, 409])
        winner = requests[results.index(1)]
        original = self.fingerprint()
        self.assertEqual(self.submit(winner), 1)
        with self.rejected(409):
            self.submit(dict(self.prepare("C01"), request=winner["request"]))
        self.assertEqual(original, self.fingerprint())
        self.assertEqual(len(self.app.status("editor")["history"]), 1)


class TestHwpxHTTP(unittest.TestCase):
    setUp = http.TestHTTP.setUp
    call = http.TestHTTP.call
    login = http.TestHTTP.login
    status = http.TestHTTP.status

    def test_all_routes_require_editor_origin_and_csrf(self):
        editor, approver = self.login(), self.login("approver")
        data = inputs()
        view = self.call("hwpx-preview", editor, data)[0]
        submit = dict(data, request=uuid4().hex, snapshot=view["snapshot"])
        for op, body in (("hwpx-form", {"contract": "A01"}), ("hwpx-preview", data), ("hwpx-submit", submit)):
            self.call(op, data=body, status=401)
            self.call(op, approver, body, status=403)
            self.call(op, editor, body, headers={"Origin": "https://example.invalid"}, status=403)
            self.call(op, editor, body, headers={"X-CSRF-Token": "wrong"}, status=403)
        self.assertFalse(self.status(editor)["history"])

    def test_download_preview_and_submission_over_loopback(self):
        editor = self.login()
        for code in ("A01", "C01"):
            data, headers, _ = self.call("hwpx-form", editor, {"contract": code})
            self.assertEqual(headers.get_content_type(), "application/hwp+zip")
            self.assertEqual(headers["Content-Disposition"], 'attachment; filename="allowance.hwpx"')
            self.assertEqual(data, form(code))
            q = dict(inputs(code), allowance=ledger.encoded(data))
            view = self.call("hwpx-preview", editor, q)[0]
            self.assertTrue(view["ok"])
            q.update(snapshot=view["snapshot"], request=uuid4().hex)
            result = self.call("hwpx-submit", editor, q)[0]
            self.assertEqual(result, self.call("hwpx-submit", editor, q)[0])
            self.assertEqual(self.status(editor)["profiles"][code]["cursor"], result["id"])
        status = self.status(editor)
        self.assertEqual(len(status["history"]), 2)
        self.assertEqual(status["school"]["totals"]["pending"], 2)
        self.assertEqual(status["school"]["totals"]["total"], 0)
