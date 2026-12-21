"""P25 고지액의 셀 매핑과 서명 범위를 두 가상 계약에서 점검한다."""
from io import BytesIO
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile
import excelio
if __package__:
    from .test_excel import books, change, rewrite, SHEET, NS, KEY, TOKEN
    from .test_excel_edges import _with_shared_strings
else:
    from test_excel import books, change, rewrite, SHEET, NS, KEY, TOKEN
    from test_excel_edges import _with_shared_strings


class TestNoticeForm(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = excelio.read_pair(*books())
        cls.form = excelio.make_edit(cls.data, TOKEN, KEY, base=1, latest=4)

    def test_only_editable_notices_and_wages_are_unlocked(self):
        for kitchen in (False, True):
            data = excelio.read_pair(*books(kitchen))
            form = excelio.make_edit(data, TOKEN, KEY, base=1, latest=4)
            with ZipFile(BytesIO(form)) as zipfile:
                styles = ET.fromstring(zipfile.read("xl/styles.xml")).findall("./{*}cellXfs/{*}xf")
                sheet = ET.fromstring(zipfile.read(SHEET))
            unlocked = {c.get("r") for c in sheet.findall(".//{*}c")
                        if styles[int(c.get("s"))].find("{*}protection[@locked='0']") is not None}
            self.assertEqual(unlocked, {f"E{r}" for r in range(10, 22 if kitchen else 21)}
                             | {f"{col}{r}" for col in "EG" for r in range(25, 30)})
            self.assertEqual(excelio.read_edit_context(_with_shared_strings(form), KEY), (TOKEN, {}, 1, 4))
            modified = _with_shared_strings(change(form, {"E25": 0, "G25": "미고지", "E29": 0, "G29": 99999999}))
            token, patch, base, latest = excelio.read_edit_context(modified, KEY)
            self.assertEqual((token, base, latest), (TOKEN, 1, 4))
            result = excelio.apply_edit(data, patch)
            self.assertEqual((result["보험고지"][0]["본인고지액"],result["보험고지"][0]["기관고지액"]), (0, None))
            self.assertEqual(result["보험고지"][-1]["기관고지액"], 99999999)
            self.assertEqual(data["보험고지"][0]["기관고지액"], 142500)

    def test_bad_amounts_and_fixed_fields(self):
        for value in (-1, 1.01, 100000000, "1,000", "=2+3", "000000-0000000", "없음", "0원", "미고지 "):
            with self.subTest(value=value), self.assertRaises(ValueError):
                excelio.read_edit(change(self.form, {"E25": value}), KEY)
        for address in ("B23", "E24", "G24", "B25", "C27", "D28", "F29", "B30"):
            with self.subTest(address=address), self.assertRaises(ValueError):
                excelio.read_edit(change(self.form, {address: "수정", "G28": 1}), KEY)
        for key in (("N01","차수"), ("N01","보험코드"), ("N06","기관고지액"), "N01"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                excelio.apply_edit(self.data, {key: 100})

    def test_unsigned_extension_formula_and_extra_row_rejected(self):
        def foreign(xml, mode):
            root = ET.fromstring(xml)
            if mode == "row":
                row = root.find(".//{*}row[@r='21']")
                cell = ET.SubElement(row, NS+"c", r="E21")
                ET.SubElement(cell, NS+"v").text = "100"
            elif mode == "formula":
                cell = root.find(".//{*}c[@r='G29']")
                ET.SubElement(cell, NS+"f").text = "1+1"
                ET.SubElement(cell, NS+"v").text = "2"
            else:
                head = root.find(".//{*}c[@r='B23']")
                head.clear()
                head.set("r", "B23")
            return ET.tostring(root, encoding="utf-8")
        for mode in ("row","formula","guide"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                excelio.read_edit(rewrite(self.form, SHEET, lambda xml: foreign(xml, mode)), KEY)
