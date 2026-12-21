"""가상 근태 판정표의 건수·사례·증빙 연결과 읽기 전용 출력을 확인한다."""
from copy import deepcopy
from io import BytesIO
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import excelio
if __package__:
    from . import test_ledger as ledger
else:
    import test_ledger as ledger


class TestLeaveExcel(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    first_revision = ledger.TestLedger.first_revision
    upload = ledger.TestLedger.upload

    def read(self, raw):
        with ZipFile(BytesIO(raw)) as book:
            self.assertIsNone(book.testzip())
            wb = ET.fromstring(book.read("xl/workbook.xml"))
            self.assertEqual([s.get("name") for s in wb.findall(".//{*}sheet")], ["근태사례", "판정근거"])
            self.assertEqual(wb.find("{*}calcPr").get("fullCalcOnLoad"), "1")
            for name in book.namelist():
                self.assertNotRegex(name, r"vbaProject|externalLinks|embeddings|connections|docProps")
                if name.endswith(".rels"):
                    for rel in ET.fromstring(book.read(name)):
                        self.assertNotEqual(rel.get("TargetMode"), "External")
            output = []
            for n in (1, 2):
                xml = ET.fromstring(book.read(f"xl/worksheets/sheet{n}.xml"))
                self.assertEqual(xml.find("{*}sheetProtection").get("sheet"), "1")
                self.assertEqual(xml.find("{*}pageSetup").get("fitToWidth"), "1")
                values, formulas = {}, {}
                for cell in xml.findall(".//{*}c"):
                    address = cell.get("r")
                    self.assertNotIn(cell.get("s"), ("7", "8"))
                    number = cell.findtext("{*}v")
                    if number is not None:
                        self.assertEqual(n, 1)
                        self.assertRegex(address, r"^[CDE][6-9]$")
                        values[address] = int(number)
                    else:
                        values[address] = cell.findtext("{*}is/{*}t")
                    formula = cell.findtext("{*}f")
                    if formula:
                        self.assertIsNotNone(number)
                        formulas[address] = formula
                output.append((values, formulas))
            return output

    def test_summary_formulas_recount_only_case_rows_and_match_both_jobs(self):
        for job, expected in (("A01", [3, 2, 3, 8]), ("C01", [2, 3, 3, 8])):
            with self.subTest(job=job):
                raw = self.app.export("editor", "leave-export", dict(contract=job))
                (s, f), (b, bf) = self.read(raw)
                self.assertEqual(s["B3"], b["B3"])
                for tag in (job, "2026-12", "가상", "S01-LEAVE-01"):
                    self.assertIn(tag, s["B3"])
                self.assertEqual([s["B"+str(row)] for row in range(6, 10)], ["유급", "무급", "미정", "전체"])
                for col in ("C", "D"):
                    self.assertEqual([s[col+str(n)] for n in range(6, 10)], expected)
                self.assertEqual([s["E"+str(n)] for n in range(6, 10)], [0]*4)
                formulas = {f"D{i}": f"COUNTIFS($E$11:$E$18,$B{i})" for i in range(6, 9)}
                formulas.update({f"E{i}": f"D{i}-C{i}" for i in range(6, 10)})
                formulas.update(C9="SUM(C6:C8)", D9="SUM(D6:D8)")
                self.assertEqual(f, formulas)
                self.assertEqual(bf, {})

    def test_every_case_has_its_own_reason_sources_and_missing_documents(self):
        for job in ("A01", "C01"):
            with self.subTest(job=job):
                result = self.app.leave("approver", dict(contract=job))
                original = deepcopy(result)
                (s, _), (b, _) = self.read(excelio.leave_report(result))
                self.assertEqual(result, original)
                self.assertEqual(s["B4"], result["calendar"])
                labels = ["유급" if job == "A01" else "무급", "유급", "미정", "유급", "무급", "미정", "무급", "미정"]
                self.assertEqual([s[f"E{i}"] for i in range(11, 19)], labels)
                for n, case in enumerate(result["cases"], 11):
                    self.assertEqual([s[f"{c}{n}"] for c in "BCDEFG"],
                                     [case[k] for k in ("date", "groupLabel", "id", "label", "title", "reason")])
                    self.assertEqual(s[f"D{n}"], b[f"B{n-5}"])
                    for col, field in zip("CDEF", ["facts", "basis", "checks", "missing"], strict=True):
                        self.assertEqual(b[f"{col}{n-5}"], "\n".join(case[field]) or "해당 없음")
                    self.assertEqual(b[f"F{n-5}"] != "해당 없음", labels[n-11] == "미정")
                for n, note in enumerate(result["notes"], 19):
                    self.assertEqual(s[f"B{n}"], note)

    def test_no_association_with_payroll_approval_or_reimport(self):
        query = {"contract": "A01"}
        before = self.app.export("editor", "leave-export", query)
        self.assertEqual(self.app.status("editor")["history"], [])
        bid = self.first_revision()
        self.app.change("approver", "close", ledger.for_close(self.app, ledger.body(base=1, id=bid)))
        saved = self.app.status("editor")["history"]
        after = self.app.export("approver", "leave-export", query)
        self.assertEqual(self.read(before), self.read(after))
        with self.assertRaises(ValueError):
            excelio.read_edit(after, self.app.editkey)
        with self.assertRaises(ValueError):
            excelio.read_pair(after, after)
        self.assertEqual(self.app.status("editor")["history"], saved)

    def test_inconsistent_counts_duplicates_and_payment_flags_fail_closed(self):
        result = self.app.leave("editor", {"contract": "C01"})
        for change in (dict(readOnly=False), dict(autoPay=True), dict(month="2027-01"), dict(version="X"),
                       dict(counts=dict(result["counts"], REVIEW=0)), dict(counts={"REVIEW": 3}),
                       dict(cases=result["cases"][1:]), dict(cases=result["cases"][:7]+result["cases"][:1])):
            with self.assertRaises(ValueError):
                excelio.leave_report(dict(result, **change))
        for change in (dict(autoPay=True), dict(amount=0), dict(amount=1), dict(missing=[]),
                       dict(status="PAID", label="유급"), dict(label="무급"), dict(group="LEAVE"),
                       dict(date="2026-12-32"), dict(basis=[]), dict(checks=[])):
            wrong = deepcopy(result)
            wrong["cases"][2].update(change)
            with self.assertRaises(ValueError):
                excelio.leave_report(wrong)

    def test_formula_like_and_structured_payloads_cannot_become_cells(self):
        result = self.app.leave("editor", {"contract": "A01"})
        for field in ("facts", "basis", "checks", "missing", "title", "reason"):
            for payload in (" =1+1", ("2+3", 5), "@SUM(A1)", "\x01"):
                broken = deepcopy(result)
                broken["cases"][2][field] = payload if field in ("title", "reason") else [payload]
                with self.assertRaises(ValueError):
                    excelio.leave_report(broken)
