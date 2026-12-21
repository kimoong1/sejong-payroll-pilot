"""가상 OOXML 부품을 메모리에서 바꿔 재저장 형태와 입력 차단 기준을 검사한다.

실제 Microsoft Excel의 열기·저장 시험은 별도로 수행한다.
"""
from decimal import Decimal
from io import BytesIO
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

import excelio

if __package__:
    from .test_excel import KEY, NS, SHEET, books, change, rewrite
else:
    from test_excel import KEY, NS, SHEET, books, change, rewrite


def _xml(root):
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _with_shared_strings(blob):
    """고정 셀 값을 보존하며 inlineStr을 공유 문자열 참조로 바꾼다."""
    with ZipFile(BytesIO(blob)) as book:
        parts = {n: book.read(n) for n in book.namelist()}
    tree = ET.fromstring(parts[SHEET])
    table = ET.Element(NS + "sst")
    mapping = {}
    count = 0
    for row in tree.findall(".//{*}row"):
        for cell in row.findall("{*}c"):
            if not len(cell):
                row.remove(cell)
                continue
            if cell.get("t") != "inlineStr":
                continue
            count += 1
            text = cell.findtext("{*}is/{*}t")
            if text not in mapping:
                mapping[text] = len(mapping)
                item = ET.SubElement(table, NS + "si")
                if cell.get("r") == "B6":
                    for piece in (text[:8], text[8:]):
                        run = ET.SubElement(item, NS + "r")
                        ET.SubElement(run, NS + "t", {"{http://www.w3.org/XML/1998/namespace}space": "preserve"}).text = piece
                else:
                    ET.SubElement(item, NS + "t").text = text
            cell.remove(cell.find("{*}is"))
            cell.set("t", "s")
            ET.SubElement(cell, NS + "v").text = str(mapping[text])
    table.set("count", str(count))
    table.set("uniqueCount", str(len(mapping)))
    parts["xl/sharedStrings.xml"] = _xml(table)
    parts[SHEET] = _xml(tree)
    rels = "xl/_rels/workbook.xml.rels"
    links = ET.fromstring(parts[rels])
    ET.SubElement(links, links[0].tag, Id="rSharedStrings",
                  Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings",
                  Target="sharedStrings.xml")
    parts[rels] = _xml(links)
    types = ET.fromstring(parts["[Content_Types].xml"])
    ET.SubElement(types, types[0].tag.replace("Default", "Override"), PartName="/xl/sharedStrings.xml",
                  ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml")
    parts["[Content_Types].xml"] = _xml(types)
    out = BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as book:
        for name, content in parts.items():
            book.writestr(name, content)
    return out.getvalue()


def _date_system(payload, value):
    workbook = ET.fromstring(payload)
    props = workbook.find("{*}workbookPr")
    if props is None:
        props = ET.Element(NS + "workbookPr")
        workbook.insert(0, props)
    props.set("date1904", value)
    return _xml(workbook)


class TestExcelEdges(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 발행 번호에 숫자 13개가 연속돼도 서명 검증을 통과하는 고정값은 보존한다.
        cls.token = "a" * 18 + "1234567890123b"
        cls.form = excelio.make_edit(excelio.read_pair(*books()), cls.token, KEY)

    def test_shared_strings_rich_text_and_omitted_empty_cells(self):
        same = _with_shared_strings(self.form)
        self.assertEqual(excelio.read_edit(same, KEY), (self.token, {}))
        changed = _with_shared_strings(change(self.form, {"E10": Decimal("46363.791666666664"),
                                                           "E15": 26609, "E16": 13305}))
        self.assertEqual(excelio.read_edit(changed, KEY),
                         (self.token, {"E1207-05": "2026-12-07T19:00", "L05": 26609, "L06": 13305}))
        with self.assertRaises(ValueError):
            excelio.read_edit(_with_shared_strings(change(self.form, {"C12": "L11"})), KEY)
        with self.assertRaises(ValueError):
            excelio.read_edit(_with_shared_strings(change(self.form, {"D20": 0})), KEY)

    def test_serial_dates_and_text_minute(self):
        for value in (Decimal("46363.7916666667"), Decimal("46363.791666666664"),
                      "2026-12-07 19:00", "2026-12-07T19:00:00+09:00"):
            with self.subTest(value=value):
                self.assertEqual(excelio.read_edit(change(self.form, {"E10": value}), KEY)[1],
                                 {"E1207-05": "2026-12-07T19:00"})
        for value in (Decimal("46363.7916782407"), "2026-12-07 19:00:01", "2026-12-07T19:00:00+08:00"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                excelio.read_edit(change(self.form, {"E10": value}), KEY)

    def test_date_system_guard(self):
        for setting in ("0", "false", "1", "true"):
            with self.subTest(setting=setting):
                blob = rewrite(self.form, "xl/workbook.xml", lambda xml: _date_system(xml, setting))
                if setting in ("0", "false"):
                    self.assertEqual(excelio.read_edit(blob, KEY), (self.token, {}))
                else:
                    with self.assertRaises(ValueError):
                        excelio.read_edit(blob, KEY)

    def test_thirteen_fraction_digits_are_only_a_date_serial(self):
        value = Decimal("46363.7916666666667")
        correction = change(self.form, {"E10": value})
        # Excel 숫자 셀에서 t 속성 생략과 t="n"은 같은 형식이다.
        without_type = rewrite(correction, SHEET, lambda xml: xml.replace(b' t="n"', b""))
        for blob in (correction, without_type):
            self.assertEqual(excelio.read_edit(blob, KEY)[1], {"E1207-05": "2026-12-07T19:00"})
        att, pay = books()
        actual = change(att, {"E29": value}, "xl/worksheets/sheet2.xml")
        changed = excelio.read_pair(actual, pay)
        event = next(e for e in changed["실제기록"] if e["기록ID"] == "E1207-05")
        self.assertEqual(event["종료일시"], "2026-12-07T19:00")
        with self.assertRaises(ValueError):
            excelio.read_pair(att, change(pay, {"E10": value}))
        with self.assertRaises(ValueError):
            excelio.read_edit(change(self.form, {"E10": Decimal("46363.7916782407407")}), KEY)

    def test_macro_container_and_extra_binary_are_blocked(self):
        marked = rewrite(self.form, "[Content_Types].xml", lambda xml: xml.replace(
            b"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
            b"application/vnd.ms-excel.sheet.macroEnabled.main+xml"))
        extra = BytesIO(self.form)
        with ZipFile(extra, "a", ZIP_DEFLATED) as book:
            book.writestr("xl/vbaProject.bin", b"test-only")
        for blob in (marked, extra.getvalue()):
            with self.assertRaises(ValueError):
                excelio.read_edit(blob, KEY)

    def test_identifiers_are_rejected_in_text_and_number_cells(self):
        att, pay = books()
        for text in ("000000 0000000", "000000-0000000", "0000000000000", 1234567890123):
            with self.subTest(value=text), self.assertRaises(ValueError):
                excelio.read_pair(att, change(pay, {"E10": text}))
            with self.assertRaises(ValueError):
                excelio.read_edit(change(self.form, {"E10": text}), KEY)


if __name__ == "__main__":
    unittest.main()

