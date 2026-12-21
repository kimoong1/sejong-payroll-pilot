"""실제 Excel을 실행하지 않고 검증 도구의 HTTP·원장·결과서 연결을 시험한다."""
from hashlib import sha256
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import app
import excel_verify
import service

if __package__:
    from .test_excel import change
else:
    from test_excel import change


class TestVerifier(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.server = app.LocalServer(service.Service(self.home / "ledger"), port=0)
        self.addCleanup(self.server.server_close)
        worker = Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)
        blocked = patch("excel_verify.subprocess.run", side_effect=AssertionError("외부 프로그램 실행 금지"))
        blocked.start()
        self.addCleanup(blocked.stop)

    def driver(self, folder, job, mode, *, error=0):
        if mode == "Edit":
            cells = ({"E15": 26609, "E16": 13305 + error} if job == "A01"
                     else {"E16": 27087, "E17": 13544 + error})
            cells["E10"] = "2026-12-07 19:00"
            issued = (folder / "issued.xlsx").read_bytes()
            (folder / "returned.xlsx").write_bytes(change(issued, cells))
        else:
            self.assertEqual(mode, "Verify")
            with ZipFile(folder / "result.xlsx") as wb:
                summary = ET.fromstring(wb.read("xl/worksheets/sheet1.xml"))
                total = int(summary.findtext(".//{*}c[@r='C8']/{*}v"))
                self.assertEqual(total, 3284585 if job == "A01" else 3339368)
                self.assertIn("승인판 2", "".join(summary.itertext()))
        return "가상 시험 " + mode

    def test_both_jobs_produce_verifiable_evidence(self):
        for job, before, after in (("A01", 3274607, 3284585), ("C01", 3329210, 3339368)):
            with self.subTest(job=job):
                proof = excel_verify.trial(self.server, job, self.home, driver=self.driver)
                folder = self.home / job
                self.assertEqual(json.loads((folder / "evidence.json").read_text("utf8")), proof)
                self.assertEqual((proof["editor"], proof["reader"]), ("가상 시험 Edit", "가상 시험 Verify"))
                self.assertEqual((proof["contract"], proof["approvals"]), (job, [1, 2]))
                self.assertEqual((proof["before"], proof["after"], proof["delta"], proof["difference"]),
                                 (before, after, after - before, 0))
                self.assertEqual(proof["comparison"], dict(sheet="정정대조", previous=1, current=2,
                                                          net_won=after-before, minutes_delta=30))
                self.assertEqual(proof["closing_time"], "2026-12-07T19:00")
                self.assertEqual((proof["insured"], proof["institution"]), (291520, 345820))
                self.assertEqual(proof["input_hashes"], [sha256(b).hexdigest() for b in service.sample(job)])
                for field, name in (("edit_hash", "returned.xlsx"), ("report_hash", "result.xlsx")):
                    self.assertEqual(proof[field], sha256((folder / name).read_bytes()).hexdigest())

    def test_one_won_mismatch_cannot_produce_evidence(self):
        def mismatch(folder, job, mode):
            self.assertEqual(mode, "Edit")
            return self.driver(folder, job, mode, error=1)

        for job in ("A01", "C01"):
            with self.subTest(job=job):
                with self.assertRaisesRegex(RuntimeError, "approve.*HTTP 422"):
                    excel_verify.trial(self.server, job, self.home, driver=mismatch)
                state = self.server.store.status(app.access.GRANTS["approver"])
                self.assertEqual(state["profiles"][job]["revision"], 1)
                held = state["history"][0]
                self.assertEqual((held["contract"], held["result"]["diff"]), (job, -1))
                self.assertFalse(held["eligible"])
                self.assertTrue(held["result"]["issues"])
                for name in ("result.xlsx", "evidence.json"):
                    self.assertFalse((self.home / job / name).exists())

    def test_cached_values_without_comparison_formulas_cannot_pass(self):
        original = service.excelio.report
        for job, cell, value in (("A01", "G6", 9978), ("C01", "G9", 30)):
            def strip_formula(*args, **kwargs):
                return change(original(*args, **kwargs), {cell: value}, "xl/worksheets/sheet7.xml")
            with self.subTest(job=job), patch.object(service.excelio, "report", side_effect=strip_formula):
                with self.assertRaisesRegex(RuntimeError, "정정대조"):
                    excel_verify.trial(self.server, job, self.home, driver=self.driver)
                self.assertFalse((self.home / job / "evidence.json").exists())

    def test_real_excel_driver_requires_live_recalculation_probe(self):
        version = b"Microsoft Excel 16.0\n"
        probe = b"Comparison sheet verified, one-won dependency probe matched\n"
        for mode, success in (("Verify", b"Native Excel recalculation matched"),
                              ("Offset", b"Native Excel offset recalculation matched")):
            with self.subTest(mode=mode), patch("excel_verify.os.name", "nt"), patch("excel_verify.subprocess.run") as run:
                run.return_value = CompletedProcess([], 0, stdout=version + success)
                with self.assertRaisesRegex(RuntimeError, "Excel 호출"):
                    excel_verify.native(self.home, "A01", mode)
                run.return_value = CompletedProcess([], 0, stdout=version + probe + success)
                self.assertEqual(excel_verify.native(self.home, "A01", mode), "Microsoft Excel 16.0")


if __name__ == "__main__":
    unittest.main()
