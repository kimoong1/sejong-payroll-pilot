"""P28 승인판·시험판 비교표의 수식과 표시값을 별도 가상 원장에서 검사한다."""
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


MEAL, STEP = "SIM-MEAL-01", "SIM-STEP-01"
EXAMPLES = {
    "A01": (3274607, {MEAL: 3285525, STEP: 3278973}),
    "C01": (3329210, {MEAL: 3340132, STEP: 3333579}),
}


class TestScenarioExcel(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    edit = ledger.TestLedger.edit

    def read(self, raw):
        with ZipFile(BytesIO(raw)) as z:
            self.assertIsNone(z.testzip())
            sheets = ET.fromstring(z.read("xl/workbook.xml")).findall("./{*}sheets/{*}sheet")
            self.assertEqual([s.get("name") for s in sheets], ["기준비교", "시험근거"])
            for name in z.namelist():
                self.assertNotRegex(name, r"vbaProject|externalLinks|embeddings|connections|docProps")
                if name.endswith(".rels"):
                    for link in ET.fromstring(z.read(name)):
                        self.assertNotEqual(link.get("TargetMode"), "External")
            out = []
            for i in (1, 2):
                xml = ET.fromstring(z.read(f"xl/worksheets/sheet{i}.xml"))
                self.assertEqual(xml.find("{*}sheetProtection").get("sheet"), "1")
                self.assertEqual(xml.find("{*}pageSetup").get("fitToWidth"), "1")
                values, formulas = {}, {}
                for cell in xml.findall(".//{*}c"):
                    addr = cell.get("r")
                    self.assertNotIn(cell.get("s"), ("7", "8"))
                    v = cell.findtext("{*}v")
                    f = cell.findtext("{*}f")
                    values[addr] = cell.findtext("{*}is/{*}t") if v is None else Decimal(v)
                    if f is not None:
                        self.assertIsNotNone(v)
                        self.assertNotRegex(f, r"\[|\]|https?:|\\|\||#REF!|#DIV/0!")
                        formulas[addr] = f
                out.append((values, formulas))
            return out

    def test_both_versions_rates_delta_and_annual_link(self):
        for job, (source, projections) in EXAMPLES.items():
            bid = self.first_revision(job)
            for scenario, expected in projections.items():
                with self.subTest(job=job, scenario=scenario):
                    params = dict(contract=job, id=bid, revision=1, scenario=scenario)
                    comparison = self.app.compare("editor", params)
                    raw = self.app.export("approver", "compare-export", params)
                    (s, sf), (b, bf) = self.read(raw)
                    self.assertIn("승인 1판", s["B3"])
                    self.assertIn(scenario, s["B3"])
                    self.assertEqual(b["B3"], s["B3"])
                    self.assertEqual([s[a] for a in ("C6", "D6", "E6")], [source, expected, expected-source])
                    last = 16 if job == "A01" else 17
                    for col in ("C", "D"):
                        self.assertEqual(sf[col+"6"], f"SUM({col}7:{col}{last})")
                        self.assertEqual(sum(s[f"{col}{n}"] for n in range(7, last+1)), s[col+"6"])
                    self.assertEqual(sf["E6"], "D6-C6")
                    for n, item in enumerate(comparison["items"], 7):
                        self.assertEqual([s[c+str(n)] for c in "BCDEF"],
                                         [item[k] for k in ("label", "before", "after", "delta", "reason")])
                        self.assertEqual(sf[f"E{n}"], f"D{n}-C{n}")
                        formula = sf[f"D{n}"]
                        if item["code"] == comparison["code"]:
                            self.assertEqual(formula, "'시험근거'!D8")
                        elif item["premiumUnits"]:
                            self.assertIn(f"'시험근거'!D10*{item['premiumUnits']}+", formula)
                            self.assertIn("('시험근거'!D11*120)", formula)
                            self.assertTrue(formula.startswith("INT("))
                        else:
                            self.assertEqual(formula, f"C{n}")
                        self.assertNotIn(f"C{n}", sf)
                    self.assertEqual([bf[a] for a in ("D8", "D9", "D10", "D12")],
                                     ["D6*D7", "C9+E8", "C10+E8*12", "D10/D11"])
                    direct = 10000 if scenario == MEAL else 4000
                    self.assertEqual((b["D6"]-b["C6"])*b["D7"], direct)
                    self.assertEqual([b[a] for a in ("E8", "E9", "E10")], [direct, direct, direct*12])
                    self.assertEqual(b["D12"], b["D10"]/b["D11"])
                    self.assertEqual([b[a] for a in ("D13", "D14", "E13", "E14")], [291520, 345820, 0, 0])
                    self.assertEqual([b["B15"], b["B16"]], comparison["assumptions"])
                    self.assertEqual(b["B19"], comparison["approvedHash"])
                    self.assertEqual(b["B21"], comparison["trialHash"])
                    self.assertNotEqual(b["B19"], b["B21"])

    def test_projection_cannot_be_reused_as_input(self):
        bid = self.first_revision()
        params = dict(contract="A01", id=bid, revision=1, scenario=MEAL)
        raw = self.app.export("editor", "compare-export", params)
        with self.assertRaises(ValueError):
            excelio.read_edit(raw, self.app.editkey)
        with self.assertRaises(ValueError):
            excelio.read_pair(raw, raw)
        view = self.app.status("editor")
        self.assertEqual((len(view["history"]), view["profiles"]["A01"]["revision"]), (1, 1))

    def test_historical_comparison_after_correction_and_closure(self):
        bid = self.first_revision()
        old = dict(contract="A01", id=bid, revision=1, scenario=STEP)
        previous = self.read(self.app.export("editor", "compare-export", old))
        new = self.app.change("editor", "correct", ledger.correction("A01", self.edit()))
        self.app.change("approver", "approve", ledger.body(base=1, id=new))
        self.app.change("approver", "close", ledger.for_close(self.app, ledger.body(base=2, id=new)))
        self.assertEqual(previous, self.read(self.app.export("approver", "compare-export", old)))
        request = dict(old, revision=2, id=new)
        (s, formulas), (b, _) = self.read(self.app.export("editor", "compare-export", request))
        self.assertIn("승인 2판", s["B3"])
        self.assertEqual(s["C6"], 3284585)
        self.assertIn("D10*240+", formulas["D11"])
        self.assertEqual(b["B21"], previous[1][0]["B21"])

    def test_inconsistent_amounts_and_untrusted_formula_factors_are_rejected(self):
        bid = self.first_revision()
        params = dict(contract="A01", id=bid, revision=1, scenario=MEAL)
        result = self.app.compare("editor", params)
        for change in [dict(simulation=False), dict(delta=0), dict(trialHash=result["approvedHash"]),
                       dict(afterAnnual=1), dict(units=2), dict(afterMonthly=0)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                excelio.scenario_report(dict(result, **change))
        for value in (1, True, "1+1", -1):
            corrupted = deepcopy(result)
            corrupted["items"][4]["premiumUnits"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                excelio.scenario_report(corrupted)
