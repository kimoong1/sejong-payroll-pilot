"""P29 시간 수당 분석표의 캐시·수식과 원장 경계 검증."""
from copy import deepcopy
from decimal import Decimal
from io import BytesIO
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import excelio
if __package__:
    from . import test_ledger as ledger
else:
    import test_ledger as ledger


METHODS = ("CEIL", "ITEM", "HOUR", "TOTAL")
GROSS = {
    ("A01",1):(3274607,3274602,3274602,3274603),
    ("A01",2):(3284585,3284580,3284580,3284581),
    ("C01",1):(3329210,3329208,3329203,3329208),
    ("C01",2):(3339368,3339366,3339360,3339365),
}


class TestRoundingExcel(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    edit = ledger.TestLedger.edit
    rejected = ledger.TestLedger.rejected

    def read(self,raw):
        with ZipFile(BytesIO(raw)) as book:
            self.assertIsNone(book.testzip())
            tabs=ET.fromstring(book.read("xl/workbook.xml")).findall("./{*}sheets/{*}sheet")
            self.assertEqual([x.get("name") for x in tabs],["끝수비교","시급가산"])
            for name in book.namelist():
                self.assertNotRegex(name,r"vbaProject|externalLinks|embeddings|connections|docProps")
                if name.endswith(".rels"):
                    for rel in ET.fromstring(book.read(name)):
                        self.assertNotEqual(rel.get("TargetMode"),"External")
            output=[]
            for n in (1,2):
                xml=ET.fromstring(book.read(f"xl/worksheets/sheet{n}.xml"))
                self.assertEqual(xml.find("{*}sheetProtection").get("sheet"),"1")
                self.assertEqual(xml.find("{*}pageSetup").get("fitToWidth"),"1")
                values,formulas={},{}
                for cell in xml.findall(".//{*}c"):
                    ref=cell.get("r")
                    self.assertNotIn(cell.get("s"),("7","8"))
                    value=cell.findtext("{*}v")
                    values[ref]=cell.findtext("{*}is/{*}t") if value is None else Decimal(value)
                    formula=cell.findtext("{*}f")
                    if formula is not None:
                        self.assertIsNotNone(value)
                        self.assertNotRegex(formula,r"\[|\]|https?:|\\|\||#REF!|#DIV/0!")
                        formulas[ref]=formula
                output.append((values,formulas))
            return output

    def test_all_methods_both_jobs_and_precise_formula_links(self):
        for job in ("A01","C01"):
            batch=self.first_revision(job)
            for i,method in enumerate(METHODS):
                with self.subTest(job=job,method=method):
                    query=dict(contract=job,id=batch,revision=1,method=method)
                    view=self.app.rounding("editor",query)
                    (s,sf),(b,bf)=self.read(self.app.export("approver","rounding-export",query))
                    self.assertIn("승인 1판",s["B3"])
                    self.assertTrue(s["B3"].endswith(method))
                    self.assertEqual(s["B3"],b["B3"])
                    self.assertEqual(s["C"+str(15+i)],"선택")
                    self.assertEqual([s["G"+str(n)] for n in range(15,19)],list(GROSS[(job,1)]))
                    self.assertEqual([s["E"+str(n)] for n in range(15,19)],
                                     [v["additional"] for v in view["methods"]])
                    self.assertEqual([s["H"+str(n)] for n in range(15,19)],
                                     [v["delta"] for v in view["methods"]])
                    self.assertEqual(s["H11"],view["delta"])
                    self.assertEqual(sf["H11"],"H"+str(15+i))
                    for n,item in enumerate(view["items"],6):
                        self.assertEqual(s[f"B{n}"],item["label"])
                        self.assertEqual(s[f"C{n}"],item["units"])
                        self.assertEqual(s[f"E{n}"],item["before"])
                        self.assertEqual(s[f"H{n}"],item["delta"])
                        self.assertEqual(s[f"D{n}"],Decimal(view["annual"]*item["units"])/(2508*120))
                        if method=="TOTAL":
                            self.assertIsNone(s[f"H{n}"])
                            self.assertNotIn(f"H{n}",sf)
                        else:
                            self.assertEqual(s["EFG"[i]+str(n)],item["after"])
                        self.assertIn("'시급가산'!E9",sf[f"F{n}"])
                        self.assertIn("'시급가산'!E12",sf[f"G{n}"])
                    self.assertIn("C11",sf["E18"])
                    self.assertNotIn("SUM",sf["E18"])
                    for col in "CDEFG":
                        self.assertEqual(sf[col+"11"],f"SUM({col}6:{col}10)")
                    self.assertEqual([bf["E"+str(n)] for n in range(9,12)],
                                     ["SUM(E6:E8)","C10*D10","C11/D11"])
                    self.assertEqual([b["E"+str(n)] for n in range(9,13)],
                                     [view["annual"],2508,Decimal(view["annual"])/2508,view["roundedHourly"]])

    def test_school_and_statutory_premiums_are_independent_of_overlap_review(self):
        for job in ("A01", "C01"):
            batch=self.first_revision(job)
            query=dict(contract=job,id=batch,revision=1,method="TOTAL")
            (s,sf),(b,bf)=self.read(self.app.export("editor","rounding-export",query))
            self.assertEqual([b["C"+str(n)] for n in range(14,24)],
                             [90,60,90,30,480,120,600,600,120,120])
            self.assertEqual([b["E"+str(n)] for n in (15,16,17,20,23)],
                             [6653,9979,3326,79825,13305] if job=="A01" else [6772,10158,3386,81260,13544])
            self.assertEqual(bf["E17"],"E16-E15")
            self.assertIn("C18+C19*2",bf["E20"])
            self.assertEqual(bf["C23"],"C19")
            self.assertIn("합계 제외",b["F23"])
            self.assertEqual(sf["E7"],"'시급가산'!E16")
            self.assertEqual(sf["E9"],"'시급가산'!E20")
            self.assertFalse(any("'시급가산'!E23" in f or "'시급가산'!E15" in f for f in sf.values()))
            self.assertEqual(s["E11"],s["E15"])

    def test_hold_and_revised_history_remain_separate_after_close(self):
        for job in ("A01","C01"):
            first=self.first_revision(job)
            query=dict(contract=job,id=first,revision=1,method="HOUR")
            snapshot=self.read(self.app.export("editor","rounding-export",query))
            draft=self.app.change("editor","correct",ledger.correction(job,self.edit(job)))
            unapproved=dict(query,id=draft,revision=0)
            pending=self.read(self.app.export("approver","rounding-export",unapproved))[0][0]
            self.assertIn("미승인",pending["B3"])
            self.app.change("approver","approve",ledger.body(job,1,id=draft))
            self.app.change("approver","close",ledger.for_close(self.app, ledger.body(job,2,id=draft)))
            with self.rejected(409):
                self.app.export("editor","rounding-export",unapproved)
            (s,_),(b,_)=self.read(self.app.export("editor","rounding-export",dict(unapproved,revision=2)))
            self.assertEqual([s["G"+str(n)] for n in range(15,19)],list(GROSS[(job,2)]))
            self.assertEqual([b["C"+str(n)] for n in (14,15,16,17)],[120,90,120,30])
            self.assertEqual(snapshot,self.read(self.app.export("approver","rounding-export",query)))

    def test_read_only_export_is_not_an_edit_or_input(self):
        batch=self.first_revision()
        query=dict(contract="A01",id=batch,revision=1,method="TOTAL")
        original=self.app.status("editor")["history"]
        raw=self.app.export("editor","rounding-export",query)
        with self.assertRaises(ValueError):
            excelio.read_edit(raw,self.app.editkey)
        with self.assertRaises(ValueError):
            excelio.read_pair(raw,raw)
        self.assertEqual(original,self.app.status("editor")["history"])

    def test_reject_inconsistent_aggregates_and_non_numeric_formula_inputs(self):
        batch=self.first_revision()
        view=self.app.rounding("editor",dict(contract="A01",id=batch,revision=1,method="TOTAL"))
        for change in (dict(readOnly=False),dict(annual=1),dict(hours=0),dict(alternative=0),
                       dict(holidayFirst=481),dict(schoolWon=1),dict(overlapWon=0),dict(method="OTHER")):
            with self.assertRaises(ValueError):
                excelio.rounding_report(dict(view,**change))
        for change in (dict(units="180+1"),dict(units=True),dict(before=1),dict(after=0),dict(delta=0)):
            copy=deepcopy(view)
            copy["items"][0].update(change)
            with self.assertRaises(ValueError):
                excelio.rounding_report(copy)
