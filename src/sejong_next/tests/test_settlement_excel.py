"""정산요약의 금액·가상 검토일·근무일별 연결을 두 직종의 임시 원장으로 확인한다."""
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


SAMPLES = {
    ("A01", 1): (3018500, 19957, 9979, 133041, 79825, 13305, 3274607),
    ("A01", 2): (3018500, 26609, 13305, 133041, 79825, 13305, 3284585),
    ("C01", 1): (3068500, 20315, 10158, 135433, 81260, 13544, 3329210),
    ("C01", 2): (3068500, 27087, 13544, 135433, 81260, 13544, 3339368),
}


class TestSettlementExcel(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    edit = ledger.TestLedger.edit
    rejected = ledger.TestLedger.rejected

    def read(self, raw):
        with ZipFile(BytesIO(raw)) as book:
            self.assertIsNone(book.testzip())
            tabs = ET.fromstring(book.read("xl/workbook.xml")).findall("./{*}sheets/{*}sheet")
            self.assertEqual([t.get("name") for t in tabs], ["정산요약", "근무근거"])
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
                    ref = cell.get("r")
                    self.assertNotIn(cell.get("s"), ("7", "8"))
                    number = cell.findtext("{*}v")
                    values[ref] = int(number) if number is not None else cell.findtext("{*}is/{*}t")
                    formula = cell.findtext("{*}f")
                    if formula is not None:
                        self.assertIsNotNone(number)
                        self.assertNotRegex(formula, r"\[|\]|https?:|\\|\||#REF!|#DIV/0!")
                        formulas[ref] = formula
                output.append((values, formulas))
            return output

    def verify_sample(self, query, report):
        job, revision = query["contract"], query["revision"]
        fixed, extra, ot, holiday, premium, night, gross = SAMPLES[(job, revision)]
        before, after = extra + ot, holiday + premium + night
        (s, f), (b, bf) = report
        self.assertEqual(bf, {})
        self.assertEqual(s["B3"], b["B3"])
        self.assertIn(f"승인 {revision}판", s["B3"])
        self.assertIn(job, s["B3"])
        self.assertIn("2026-12-17", s["B4"])
        self.assertIn("2026-12-31 (가상 검토일)", s["B4"])
        self.assertIn("실제 지급일 미확정", s["B4"])
        self.assertIn("월 급여에 포함", s["G11"])
        self.assertEqual([b[f"B{r}"] for r in range(6, 11)], ["2026-12-07"]*2 + ["2026-12-25"]*3)
        self.assertEqual([b[f"C{r}"] for r in range(6, 11)], ["지급일 전"]*2 + ["지급일 후"]*3)
        self.assertEqual([b[f"D{r}"] for r in range(6, 11)], ["EXTRA", "OT", "HOL_BASE", "HOL_ADD", "NIGHT"])
        self.assertEqual([b[f"F{r}"] for r in range(6, 13)], [extra, ot, holiday, premium, night, fixed, 0])
        self.assertEqual([s["B14"], s["B15"]], ["2026-12-07", "2026-12-25"])
        self.assertIn("E1207-", b["B15"])
        self.assertIn("E1225-", b["B17"])
        expected = [fixed, before, 0, after, gross, after, 0, before, after, extra, ot, holiday, premium, night]
        rows = [6, 7, 8, 9, 10, 11, 12, 14, 15, 17, 18, 19, 20, 21]
        for row, amount in zip(rows, expected, strict=True):
            self.assertEqual([s[f"{c}{row}"] for c in "DEF"], [amount, amount, 0])
            self.assertEqual(f[f"F{row}"], f"E{row}-D{row}")
        self.assertEqual(f["E6"], "'근무근거'!F11")
        self.assertEqual(f["E10"], "SUM(E6:E9)")
        self.assertEqual(f["E11"], "SUM(E8:E9)")
        self.assertEqual(f["E12"], "'근무근거'!F12")
        for column, group in (("C", range(7, 10)), ("B", (14, 15)), ("D", range(17, 22))):
            for row in group:
                self.assertEqual(f[f"E{row}"], f"SUMPRODUCT(--('근무근거'!${column}$6:${column}$10=B{row}),"
                                               "'근무근거'!$F$6:$F$10)")
        self.assertEqual(len(f), 2*len(rows))

    def test_both_jobs_revisions_and_immutable_snapshots(self):
        for job in ("A01", "C01"):
            with self.subTest(job=job):
                query = dict(contract=job, id=self.first_revision(job), revision=1)
                saved = self.read(self.app.export("editor", "settlement-export", query))
                self.verify_sample(query, saved)
                draft = self.app.change("editor", "correct", ledger.correction(job, self.edit(job)))
                pending = dict(query, id=draft, revision=0)
                preview = self.read(self.app.export("approver", "settlement-export", pending))
                self.assertIn("미승인", preview[0][0]["B3"])
                self.app.change("approver", "approve", ledger.body(job, 1, id=draft))
                self.app.change("approver", "close", ledger.for_close(self.app, ledger.body(job, 2, id=draft)))
                with self.rejected(409):
                    self.app.export("editor", "settlement-export", pending)
                latest = dict(pending, revision=2)
                self.verify_sample(latest, self.read(self.app.export("editor", "settlement-export", latest)))
                self.assertEqual(saved, self.read(self.app.export("approver", "settlement-export", query)))

    def test_report_cannot_be_imported_as_input_or_correction(self):
        query = dict(contract="A01", id=self.first_revision(), revision=1)
        original = self.app.status("editor")["history"]
        raw = self.app.export("editor", "settlement-export", query)
        with self.assertRaises(ValueError):
            excelio.read_edit(raw, self.app.editkey)
        with self.assertRaises(ValueError):
            excelio.read_pair(raw, raw)
        self.assertEqual(original, self.app.status("editor")["history"])

    def analysis(self):
        return self.app.settlement("editor", dict(contract="A01", id=self.first_revision(), revision=1))

    def test_same_day_review_and_paid_disclosure_never_count_twice(self):
        a = self.analysis()
        d = a["days"][0]
        d.update(date="2026-12-17", plan="P1217", category="ON_DATE", label="지급일 당일",
                 reviewDate=a["reviewDate"], records=["E1217-01"])
        for item in d["items"]:
            item["key"] = item["key"].replace("12-07", "12-17")
        a.update(before=0, onDate=d["amount"], review=a["review"]+d["amount"], reportedPaid=1234)
        (s, f), (b, _) = self.read(excelio.settlement_report(a))
        self.assertEqual([s[f"E{r}"] for r in range(7, 13)], [0, 29936, 226171, 3274607, 256107, 1234])
        self.assertEqual([f["E10"], f["E11"]], ["SUM(E6:E9)", "SUM(E8:E9)"])
        self.assertEqual(b["C6"], "지급일 당일")
        self.assertIn("증빙 확인", s["G12"])

    def test_no_time_earnings_avoids_inverted_ranges(self):
        a = self.analysis()
        a.update(days=[], before=0, after=0, review=0, total=a["fixed"])
        (s, f), _ = self.read(excelio.settlement_report(a))
        self.assertEqual(s["E10"], a["fixed"])
        self.assertEqual(s["E11"], 0)
        self.assertFalse(any("SUMPRODUCT" in formula for formula in f.values()))
        self.assertEqual(f["E6"], "'근무근거'!F6")

    def test_reject_mismatches_duplicates_and_formula_injection(self):
        a = self.analysis()
        for change in (dict(readOnly=False), dict(payday="2026-12-18"), dict(reviewDate="2026-12-30"),
                       dict(paymentDate="2026-12-31"), dict(total=0), dict(review=0), dict(before=100),
                       dict(after=True), dict(reportedPaid=-1), dict(days=a["days"]*2)):
            with self.assertRaises(ValueError):
                excelio.settlement_report(dict(a, **change))
        for change in (dict(category="BEFORE"), dict(amount=1),
                       dict(reviewDate=None), dict(plan="P1207"), dict(records=["=1+2"])):
            bad = deepcopy(a)
            bad["days"][1].update(change)
            with self.assertRaises(ValueError):
                excelio.settlement_report(bad)
        for change in (dict(amount="1+1"), dict(units=True), dict(code="OTHER"),
                       dict(key="wrong"), dict(line="L01"), dict(label="=1+2")):
            bad = deepcopy(a)
            bad["days"][0]["items"][0].update(change)
            with self.assertRaises(ValueError):
                excelio.settlement_report(bad)
        duplicate = deepcopy(a)
        d = duplicate["days"][0]
        d["items"].append(d["items"][0])
        d["amount"] += d["items"][0]["amount"]
        duplicate["before"] = d["amount"]
        duplicate["total"] += d["items"][0]["amount"]
        with self.assertRaises(ValueError):
            excelio.settlement_report(duplicate)
