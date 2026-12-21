"""P36. 두 계약의 가상 마감 점검표와 금액 대조 수식을 메모리에서 검사한다."""
from copy import deepcopy
from io import BytesIO
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import excelio


CHECKS = (("data", "검산 자료"), ("basis", "산정 근거"), ("approval", "검산 승인"),
          ("notice", "고지 차이"), ("correction", "미결 정정"), ("settlement", "정산 대상"))


def record(contract, state="ready", *, post=True, on=0, after=None, paid=0):
    job = "사무행정실무원" if contract == "A01" else "조리실무사"
    if after is None:
        after = 226171 if contract == "A01" else 230237
    settlement = dict(payday="2026-12-17", reviewDate="2026-12-31", paymentDate=None,
                      onDate=on, after=after, review=on+after, reportedPaid=paid, days=int(bool(after))+int(bool(on)))
    checks = [dict(code=code, level="ok", label=label, detail="자료를 확인했습니다.") for code, label in CHECKS]
    if post:
        if on+after+paid:
            checks[-1].update(level="review", detail="승인된 수당과 기지급 증빙을 확인하세요.")
        if state == "blocked":
            checks[4].update(level="block", detail="미결 정정안을 먼저 검토하세요.")
    else:
        checks[0].update(level="block", detail="근태표와 수당명세서를 접수하세요.")
        checks[2].update(level="wait", detail="승인 대기 중입니다.")
        checks[-1].update(level="wait", detail="정산 근거를 확인하세요.")
    return dict(contract=contract, job=job, revision=int(post), batch=87654 if post else None, cursor=98765,
                state=state, canClose=state=="ready", closed=state=="closed", checks=checks,
                post=settlement if post else None, snapshot="f"*64)


def example(first=None, second=None):
    rows = [first or record("A01"), second or record("C01")]
    totals = {key:sum(r["state"] == key for r in rows) for key in ("ready", "blocked", "closed")}
    amounts = [r["post"]["review"] for r in rows if r["post"]]
    totals.update(review=sum(amounts), reviewContracts=sum(v > 0 for v in amounts))
    return dict(org="S01", month="2026-12", realPay=False, rows=rows, totals=totals, snapshot="b"*64)


class TestClosingExcel(unittest.TestCase):
    def read(self, view):
        prior = deepcopy(view)
        raw = excelio.closing_report(view)
        self.assertEqual(prior, view)
        output = []
        with ZipFile(BytesIO(raw)) as book:
            self.assertIsNone(book.testzip())
            doc = ET.fromstring(book.read("xl/workbook.xml"))
            self.assertEqual([s.get("name") for s in doc.findall(".//{*}sheet")], ["마감점검", "항목별점검"])
            self.assertEqual(doc.find("{*}calcPr").get("fullCalcOnLoad"), "1")
            for name in book.namelist():
                self.assertNotRegex(name, "vbaProject|externalLinks|embeddings|connections|docProps")
                xml = book.read(name).decode("utf-8")
                self.assertNotRegex(xml, "f{12}|b{12}|87654|98765|snapshot|[Tt]argetMode=.External")
            for i in (1, 2):
                sheet = ET.fromstring(book.read(f"xl/worksheets/sheet{i}.xml"))
                self.assertEqual(sheet.find("{*}sheetProtection").get("sheet"), "1")
                self.assertEqual(sheet.find("{*}pageSetup").get("fitToWidth"), "1")
                heights = {int(r.get("r")):float(r.get("ht")) for r in sheet.findall(".//{*}row")}
                values, formulas = {}, {}
                for cell in sheet.findall(".//{*}c"):
                    addr = cell.get("r")
                    self.assertNotIn(cell.get("s"), ("7", "8"))
                    cached = cell.findtext("{*}v")
                    values[addr] = int(cached) if cached is not None else cell.findtext("{*}is/{*}t")
                    if cell.find("{*}f") is not None:
                        self.assertIsNotNone(cached)
                        formulas[addr] = cell.findtext("{*}f")
                output.append((values, formulas, heights))
        (s, _, _), (d, _, _) = output
        self.assertIn("조회 전용", s["B3"])
        self.assertIn("지급일은 미확정", s["B4"])
        self.assertEqual(s["B3"], d["B3"])
        self.assertEqual([s[f"E{n}"] for n in range(13,18)], [0]*5)
        self.assertEqual([s[f"C{n}"] for n in range(13,18)], [s[f"D{n}"] for n in range(13,18)])
        for n, row in enumerate(prior["rows"]):
            for k, (_, label) in enumerate(CHECKS):
                line = 6 + 6*n + k
                self.assertEqual((d[f"B{line}"], d[f"D{line}"]), (row["contract"], label))
            self.assertEqual(sum(s[col+str(13+n)] for col in "HIJK"), 6)
        return output

    def test_empty_origin_shows_no_per_contract_amounts(self):
        view = example(record("A01", "blocked", post=False), record("C01", "blocked", post=False))
        (s, formulas, _), (d, _, _) = self.read(view)
        for i in (6, 7):
            self.assertIsNone(s["D"+str(i)])
            self.assertEqual(s["E"+str(i)], "마감 보류")
            for col in "FGHIJK":
                self.assertIsNone(s[col+str(i)])
                self.assertNotIn(col+str(i), formulas)
        self.assertEqual([s[col+"8"] for col in "FGHIJK"], [0]*6)
        self.assertEqual([s[f"C{n}"] for n in range(13,18)], [0,2,0,0,0])
        self.assertEqual([d["E6"], d["E8"], d["E17"]], ["보류", "대기", "대기"])

    def test_ready_amounts_have_cached_formulas_and_source_bound_deltas(self):
        (s, f, _), (d, _, _) = self.read(example())
        self.assertEqual([s[k] for k in ("I6","I7","I8","J8","K8")], [226171,230237,456408,0,0])
        self.assertEqual([s[f"C{n}"] for n in range(13,18)], [2,0,0,2,456408])
        self.assertEqual([s[k+"15"] for k in "HIJK"], [10,0,2,0])
        self.assertEqual([d["E11"], d["E17"]], ["검토", "검토"])
        self.assertEqual(f["I6"], "G6+H6")
        self.assertEqual(f["K6"], "I6-H21")
        self.assertEqual(f["I8"], "SUM(I6:I7)")
        self.assertEqual(f["K8"], "I8-C17")
        self.assertEqual(f["D17"], "I8")
        self.assertEqual(f["E17"], "D17-C17")
        self.assertEqual(f["G21"], "H6-F21")
        self.assertEqual(f["K22"], "J7-J22")
        self.assertEqual(f["J13"], "COUNTIF('항목별점검'!E6:E11,\"검토\")")
        self.assertEqual(f["J14"], "COUNTIF('항목별점검'!E12:E17,\"검토\")")
        self.assertEqual(f["D16"], 'COUNTIF(I6:I7,">0")')

    def test_closed_and_pending_keep_approved_review_and_paid_separate(self):
        view = example(record("A01","closed",on=1000,paid=75000), record("C01","blocked",paid=45000))
        (s, _, _), (d, _, _) = self.read(view)
        self.assertEqual([s["E6"],s["E7"],d["E16"]], ["마감 완료","마감 보류","보류"])
        self.assertEqual([s[f"C{n}"] for n in range(13,18)], [0,1,1,2,457408])
        self.assertEqual([s[col+"8"] for col in "FGHIJK"], [3,1000,456408,457408,120000,0])
        self.assertEqual([s[k] for k in ("D21","F21","H21","J21")], [1000,226171,227171,75000])

    def test_zero_review_with_paid_differs_from_missing(self):
        view = example(record("A01","ready",after=0,paid=7000), record("C01","blocked",post=False))
        (s, f, _), _ = self.read(view)
        self.assertEqual([s[k] for k in ("I6","I7","I8","C16","J6","J8")], [0,None,0,0,7000,7000])
        self.assertIn("I6", f)
        self.assertNotIn("I7", f)

    def test_detail_line_breaks_and_long_reasons_are_preserved(self):
        view = example()
        long = "산정 근거와 적용일을 확인하세요.\n" + "가상 사례와 실제 조건을 대조합니다. "*8
        view["rows"][0]["checks"][1]["detail"] = long
        _, (d, _, heights) = self.read(view)
        self.assertEqual(d["F7"], long)
        self.assertGreater(heights[7], heights[6])
        self.assertLessEqual(heights[7], 409)

    def test_bad_amounts_status_or_detail_cannot_reach_cells(self):
        for fields in ({"review":0},{"after":-1},{"onDate":False},{"reportedPaid":1.5},{"days":16},
                       {"paymentDate":"2026-12-31"},{"payday":"2027-01-01"}):
            view = example()
            view["rows"][1]["post"].update(fields)
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                excelio.closing_report(view)
        for fields in ({"code":"basis"},{"level":"danger"},{"detail":" =1+2"},{"detail":"000000-0000000"},
                       {"label":("A1",123)},{"level":"block"},{"level":"wait"}):
            view = example()
            view["rows"][0]["checks"][0].update(fields)
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                excelio.closing_report(view)
        for key in example()["totals"]:
            view = example()
            view["totals"][key] += 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                excelio.closing_report(view)
        for fields in ({"realPay":True},{"month":"2027-01"},{"org":"S02"},{"rows":[record("C01")]*2}):
            with self.subTest(keys=list(fields)), self.assertRaises(ValueError):
                excelio.closing_report(dict(example(), **fields))

    def test_export_cannot_be_used_as_a_ledger_input(self):
        raw = excelio.closing_report(example())
        with self.assertRaises(ValueError):
            excelio.read_pair(raw,raw)
        with self.assertRaises(ValueError):
            excelio.read_edit(raw,b"local-demo-test")
