"""가상 원본을 바이트로만 수정해 XLSX 입출력 및 보류 조건을 확인한다."""
import hmac
import io
import json
from decimal import Decimal
from fractions import Fraction
from math import ceil
from pathlib import Path
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

import excelio
import payroll


ROOT = Path(__file__).resolve().parents[1]
KEY = b"unit-test-key-only"
TOKEN = "b1234567890abcdef1234567890abcde"
SHEET = "xl/worksheets/sheet1.xml"
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def books(kitchen=False):
    folder = ROOT / "samples"
    if kitchen:
        folder /= "kitchen"
    return tuple(next(folder.glob(pat)).read_bytes() for pat in ("01_*.xlsx", "02_*.xlsx"))


def rewrite(blob, name, fn):
    out = io.BytesIO()
    with ZipFile(io.BytesIO(blob)) as original, ZipFile(out, "w", ZIP_DEFLATED) as changed:
        for part in original.namelist():
            body = original.read(part)
            changed.writestr(part, fn(body) if part == name else body)
    return out.getvalue()


def change(blob, cells, part=SHEET):
    def edit(payload):
        tree = ET.fromstring(payload)
        for addr, value in cells.items():
            cell = tree.find(f".//{{*}}c[@r='{addr}']")
            if cell is None:
                raise AssertionError("셀 위치 누락 " + addr)
            for el in list(cell):
                cell.remove(el)
            if isinstance(value, str):
                cell.set("t", "inlineStr")
                inline = ET.SubElement(cell, NS + "is")
                ET.SubElement(inline, NS + "t").text = value
            else:
                cell.set("t", "n")
                if value is not None:
                    ET.SubElement(cell, NS + "v").text = str(value)
        return ET.tostring(tree, encoding="utf-8")
    return rewrite(blob, part, edit)


class TestExcelIO(unittest.TestCase):
    def setUp(self):
        self.att, self.pay = books()
        self.data = excelio.read_pair(self.att, self.pay)
        self.seed = json.loads((ROOT / "data" / "A01.json").read_text(encoding="utf-8-sig"))
        self.form = excelio.make_edit(self.data, TOKEN, KEY)

    def test_pair_types_and_agreement_layout(self):
        for kitchen, contract, n in ((False, "A01", 10), (True, "C01", 11)):
            with self.subTest(contract=contract):
                data = excelio.read_pair(*books(kitchen))
                self.assertEqual(data["meta"], ["S01", contract, "2026-12", "B202612A", "DEMO-1"])
                self.assertEqual([len(data[k]) for k in ("근무계획", "실제기록", "지급항목", "보험고지")],
                                 [35, 76, n, 5])
                self.assertEqual(data["근무계획"][0]["날짜"], "2026-11-30")
                self.assertIsNone(data["근무계획"][5]["예정시작"])
                self.assertEqual(data["실제기록"][63]["종료일시"], "2026-12-26T00:00")
                self.assertEqual(data["보험고지"][-1]["본인고지액"], 0)
                self.assertIsInstance(data["지급항목"][0]["명세액"], int)
                lines = data["지급항목"]
                self.assertEqual([x["지급행ID"] for x in lines], [f"L{i:02}" for i in range(1, n + 1)])
                self.assertEqual([x["항목코드"] for x in lines[-6:]],
                                 ["EXTRA", "OT", "HOL_BASE", "HOL_ADD", "NIGHT", "BONUS"])
                self.assertEqual(lines[-1]["명세액"], 500000)
                # 시범 협약의 450분 초과분, 휴일 8시간 경계와 야간분을 각각 마지막에 올림한다.
                unit = Fraction(33966500 if kitchen else 33366500, 2508 * 60)
                calculated = [ceil(unit * qty) for qty in (90, 45, 600, 480 // 2 + 120, 60)]
                self.assertEqual([x["명세액"] for x in lines[-6:-1]], calculated)
                self.assertEqual(sum(x["명세액"] for x in lines), 3329210 if kitchen else 3274607)

    def test_wrong_file_meta_header_duplicate_and_plan(self):
        for blob in (self.att, change(self.pay, {"C6": "C01"}), change(self.pay, {"D6": "2025-12"}),
                     change(self.pay, {"F6": "OTHER"}), change(self.pay, {"G9": "기타"}),
                     change(self.pay, {"B10": "L02"}), change(self.pay, {"F14": "P9999"}),
                     change(self.pay, {"G10": 100.25})):
            with self.assertRaises(ValueError):
                excelio.read_pair(self.att, blob)

    def test_unsafe_package_and_values(self):
        bad = [b"bad", b"PK\x03\x04" + bytes(2097152),
               rewrite(self.pay, "xl/workbook.xml", lambda x: x.replace(b'sheetId="1"', b'sheetId="1" state="veryHidden"')),
               rewrite(self.pay, "_rels/.rels", lambda x: x.replace(b'Target=', b'TargetMode="External" Target=')),
               rewrite(self.pay, SHEET, lambda x: b'<!DOCTYPE root>' + x),
               rewrite(self.pay, SHEET, lambda x: x.replace(b"<x:v>", b"<x:f>1+2</x:f><x:v>", 1)),
               change(self.pay, {"E10": "=1+1"}), change(self.pay, {"E10": "000000-0000000"})]
        for index, blob in enumerate(bad):
            with self.subTest(index=index), self.assertRaises(ValueError) as err:
                excelio.read_pair(self.att, blob)
            self.assertNotIn("000000-0000000", str(err.exception))

    def test_blank_notice_is_not_zero(self):
        pay = change(self.pay, {"H14": None}, "xl/worksheets/sheet2.xml")
        data = excelio.read_pair(self.att, pay)
        self.assertIsNone(data["보험고지"][-1]["본인고지액"])
        result = payroll.calculate(data, self.seed)
        self.assertTrue(result["issues"])
        with ZipFile(io.BytesIO(excelio.report(data, result, 0))) as book:
            self.assertIn("미대조", book.read("xl/worksheets/sheet3.xml").decode())

    def test_signed_edit_round_trip(self):
        with ZipFile(io.BytesIO(self.form)) as book:
            sheet = ET.fromstring(book.read(SHEET))
            text = "".join(sheet.itertext())
            self.assertIn("가상 자료 검산용", text)
            self.assertIn("E10에 추가근로 종료일시", text)
            self.assertIn("E11부터", text)
            self.assertNotRegex(text, "실명|주민등록번호|개인정보|입력 금지")
            self.assertEqual(sheet.find("{*}sheetProtection").get("sheet"), "1")
        self.assertEqual(excelio.read_edit(self.form, KEY), (TOKEN, {}))
        token, patch = excelio.read_edit(change(self.form, {"E10": "2026-12-07 19:00"}), KEY)
        self.assertEqual(token, TOKEN)
        self.assertEqual(patch, {"E1207-05": "2026-12-07T19:00"})
        intermediate = excelio.apply_edit(self.data, patch)
        self.assertEqual(payroll.calculate(intermediate, self.seed)["diff"], 9978)
        edited = change(self.form, {"E10": 46363 + 19/24, "E15": 26609, "E16": 13305})
        _, patch = excelio.read_edit(edited, KEY)
        self.assertEqual(patch, {"E1207-05": "2026-12-07T19:00", "L05": 26609, "L06": 13305})
        updated = excelio.apply_edit(self.data, patch)
        revised = payroll.calculate(updated, self.seed)
        self.assertFalse(revised["issues"])
        self.assertEqual((revised["declared"], revised["total"]), (3284585, 3284585))
        self.assertEqual(self.data["지급항목"][4]["명세액"], 19957)
        self.assertEqual(self.data["실제기록"][19]["종료일시"], "2026-12-07T18:30")

    def test_edit_context_round_trip_and_excel_resave(self):
        if __package__:
            from .test_excel_edges import _with_shared_strings
        else:
            from test_excel_edges import _with_shared_strings
        for kitchen, start, basic, premium in ((False, 15, 26609, 13305), (True, 16, 27087, 13544)):
            with self.subTest(kitchen=kitchen):
                data = excelio.read_pair(*books(kitchen))
                form = excelio.make_edit(data, TOKEN, KEY, base=1, latest=2)
                with ZipFile(io.BytesIO(form)) as book:
                    note = ET.fromstring(book.read(SHEET)).findtext(".//{*}c[@r='B7']/{*}is/{*}t")
                self.assertIn("승인 1판 · 발급 시점 검산 #2", note)
                self.assertIn(".xlsx", note)
                self.assertEqual(excelio.read_edit_context(form, KEY), (TOKEN, {}, 1, 2))
                updated = change(form, {"E10": Decimal("46363.7916666666667"),
                                        f"E{start}": basic, f"E{start + 1}": premium})
                patch = {"E1207-05": "2026-12-07T19:00", f"L{start - 10:02d}": basic,
                         f"L{start - 9:02d}": premium}
                for blob in (updated, _with_shared_strings(updated)):
                    self.assertEqual(excelio.read_edit_context(blob, KEY), (TOKEN, patch, 1, 2))
                    self.assertEqual(excelio.read_edit(blob, KEY), (TOKEN, patch))
        form = excelio.make_edit(self.data, TOKEN, KEY, base=1234567890123, latest=2234567890123)
        for blob in (form, _with_shared_strings(form)):
            self.assertEqual(excelio.read_edit_context(blob, KEY), (TOKEN, {}, 1234567890123, 2234567890123))
        with self.assertRaises(ValueError):
            excelio.read_edit_context(change(form, {"E11": "1234567890123"}), KEY)

    def test_edit_context_tampering(self):
        form = excelio.make_edit(self.data, TOKEN, KEY, base=1, latest=2)
        note = excelio._read(form, ["정정입력"])["정정입력"]["B7"]
        old = excelio._read(self.form, ["정정입력"])["정정입력"]["B7"]
        for read in (excelio.read_edit_context, excelio.read_edit):
            for replacement in (None, old, note.replace("1판", "2판"), note.replace("#2", "#3"),
                                note.replace(".xlsx", ".xls")):
                with self.subTest(replacement=replacement, read=read.__name__), self.assertRaises(ValueError):
                    read(change(form, {"B7": replacement}), KEY)
            with self.assertRaises(ValueError):
                read(change(self.form, {"B7": note}), KEY)
            with self.assertRaises(ValueError):
                read(form, b"different")

    def test_edit_context_legacy(self):
        self.assertEqual(excelio.read_edit_context(self.form, KEY), (TOKEN, {}, None, None))
        # 이전 안내와 직렬화 규칙으로 발행한 파일은 원장 번호를 추정하지 않는다.
        fixed = excelio._read(self.form, ["정정입력"])["정정입력"]
        sig_addr = f"B{max(int(k[1:]) for k in fixed)}"
        fixed.pop(sig_addr)

        def signed(guide):
            fixed["B7"] = guide
            raw = json.dumps(fixed, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
            sig = hmac.digest(KEY, b"SEJONG-XLSX-CORRECTION-1\0" + raw, "sha256").hex()
            return change(self.form, {"B7": guide, sig_addr: "검증 서명   " + sig, "E10": "2026-12-07 19:00"})

        legacy = signed("정정 사유는 앱에서 기록합니다. 행을 추가하거나 순서를 바꾸면 접수할 수 없습니다.")
        patch = {"E1207-05": "2026-12-07T19:00"}
        self.assertEqual(excelio.read_edit_context(legacy, KEY), (TOKEN, patch, None, None))
        self.assertEqual(excelio.read_edit(legacy, KEY), (TOKEN, patch))
        with self.assertRaises(ValueError):
            excelio.read_edit_context(signed("승인 1판 · 발급 시점 검산 #"), KEY)

    def test_edit_context_requires_two_positive_integer_keys(self):
        for base, latest in ((None, 2), (1, None), (0, 2), (1, -1), ("1", 2), (1, 2.0),
                             (True, 2), (1, False), (2**63, 2), (1, 2**63)):
            with self.subTest(base=base, latest=latest), self.assertRaises(ValueError):
                excelio.make_edit(self.data, TOKEN, KEY, base=base, latest=latest)

    def test_wrong_key_or_tampering(self):
        with self.assertRaises(ValueError):
            excelio.read_edit(self.form, b"different")
        for changes in ({"B6": "test"}, {"B8": "바꾼 안내"}, {"D11": 0}, {"C12": "L03"}, {"B10": None}, {"E15": -1},
                        {"E10": "2026-02-31 11:00"}, {"E10": "2026-12-07 19:00:01"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                excelio.read_edit(change(self.form, changes), KEY)
        with self.assertRaises(ValueError):
            excelio.apply_edit(self.data, {"E1207-01": "2026-12-07T11:00"})

    def test_report_has_formulas_and_cached_totals(self):
        for kitchen in (False, True):
            data = excelio.read_pair(*books(kitchen))
            seed = json.loads((ROOT / "data" / (data["meta"][1] + ".json")).read_text(encoding="utf-8-sig"))
            result = payroll.calculate(data, seed)
            with ZipFile(io.BytesIO(excelio.report(data, result, 2))) as book:
                sheets = ET.fromstring(book.read("xl/workbook.xml")).findall("./{*}sheets/{*}sheet")
                self.assertEqual([s.get("name") for s in sheets],
                                 ["검산요약", "수당검산", "보험대조", "일별근거", "보류목록", "적용근거", "정정대조"])
                evidence = ET.fromstring(book.read("xl/worksheets/sheet6.xml"))
                self.assertGreater(len(evidence.findall(".//{*}row")), 5)
                self.assertIn("협약", "".join(evidence.itertext()))
                basis = {c.get("r"): c.findtext("{*}is/{*}t") for c in evidence.findall(".//{*}c")}
                self.assertEqual(basis["C6"], "CBA25-SJ-202612-v1.1")
                self.assertIn("500,000원", basis["D9"])
                self.assertIn("33,966,500원" if kitchen else "33,366,500원", basis["D10"])
                self.assertIn("2,508시간", basis["D10"])
                self.assertTrue(basis["C11"].startswith("60분"))
                self.assertEqual(basis["C12"], "90분 · 10,158원" if kitchen else "90분 · 9,979원")
                self.assertEqual((basis["B15"], basis["C15"]), ("정산 검토", "추가 확인"))
                self.assertIn("17일 이후", basis["D15"])
                self.assertEqual(basis["D16"], seed["agreement"]["source_sha256"])
                self.assertIs(result["real_payroll_enabled"], False)
                for name in book.namelist():
                    sheet = ET.fromstring(book.read(name))
                    if name.startswith("xl/worksheets/sheet"):
                        text = "".join(sheet.itertext())
                        self.assertIn("가상 자료 검산용", text)
                        self.assertNotRegex(text, r"개인정보|주민등록번호|실명|금지|실지급|차단|실제 지급|사용할 수 없습니다")
                    if name == SHEET:
                        self.assertIn("세종특별자치시교육청", "".join(sheet.itertext()))
                        self.assertIn("승인판 2", "".join(sheet.itertext()))
                        self.assertEqual(int(sheet.find(".//{*}c[@r='C8']/{*}v").text), result["total"])
                    if name == "xl/worksheets/sheet2.xml":
                        start = 11 if kitchen else 10
                        amounts = ([20315, 10158, 135433, 81260, 13544] if kitchen
                                   else [19957, 9979, 133041, 79825, 13305])
                        for n, amount in enumerate(amounts, start):
                            cell = sheet.find(f".//{{*}}c[@r='F{n}']")
                            formula = cell.findtext("{*}f")
                            self.assertIn("ROUNDUP(", formula)
                            self.assertIn("33966500" if kitchen else "33366500", formula)
                            self.assertIn("2508", formula)
                            if n == start:
                                self.assertIn("90", formula)
                            self.assertEqual(int(cell.findtext("{*}v")), amount)
                    for cell in sheet.findall(".//{*}c"):
                        if cell.find("{*}f") is not None:
                            self.assertIsNotNone(cell.findtext("{*}v"))

    def test_report_blocks_non_arithmetic(self):
        result = payroll.calculate(self.data, self.seed)
        for text in ("=SUM(A1:A2)", "=ROUNDUP(B2,0)", "=ROUNDUP(100/3,2)"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                result["items"][0]["formula"] = text
                excelio.report(self.data, result, 0)


if __name__ == "__main__":
    unittest.main()

