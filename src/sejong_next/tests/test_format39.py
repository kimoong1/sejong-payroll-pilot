"""P39 · D07·D08 가상 XLSX 경계 양쪽과 거부 후의 원장을 검사한다."""
from io import BytesIO
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import excelio
import service
if __package__:
    from .pilot_fixture import PilotFixture
    from .test_excel import books, NS, SHEET, rewrite, TOKEN, KEY
    from .test_ledger import body, encoded
else:
    from pilot_fixture import PilotFixture
    from test_excel import books, NS, SHEET, rewrite, TOKEN, KEY
    from test_ledger import body, encoded


def repack(blob, count=None, pad=0):
    # Use uncompressed XML to obtain exact byte lengths without changing cell values.
    out = BytesIO()
    with ZipFile(BytesIO(blob)) as src, ZipFile(out, "w") as dest:
        for name in src.namelist():
            suffix = b" " * pad if name == "xl/styles.xml" else b""
            dest.writestr(name, src.read(name) + suffix)
        if count is not None:
            theme = src.read("xl/theme/theme1.xml")
            for i in range(count - len(src.infolist())):
                dest.writestr(f"xl/theme/theme{i+2}.xml", theme)
    return out.getvalue()


def altered_sheet(blob, *, row=None, hide=None, value=None):
    def alter(payload):
        root = ET.fromstring(payload)
        table = root.find("{*}sheetData")
        if row is not None:
            # Empty row isolates the row number guard from the required cell checks.
            ET.SubElement(table, NS + "row", r=str(row))
        if hide is not None:
            target = table.find("{*}row[@r='10']") if hide == "row" else root.find("{*}cols/{*}col[@min='2']")
            target.set("hidden", value)
        return ET.tostring(root, encoding="utf-8")
    return rewrite(blob, SHEET, alter)


class TestFormat39(unittest.TestCase):
    def setUp(self):
        self.att, self.pay = books()
        self.data = excelio.read_pair(self.att, self.pay)

    def verify_boundary(self, allowed, refused, message=None):
        self.assertEqual(excelio.read_pair(self.att, allowed), self.data)
        with self.assertRaises(excelio.FormError) as err:
            excelio.read_pair(self.att, refused)
        if message:
            self.assertIn(message, str(err.exception))
        with TemporaryDirectory() as home:
            ledger = PilotFixture(home)
            def upload(blob):
                q = body(attendance=encoded(self.att), allowance=encoded(blob))
                return ledger.change("editor", "upload", q)
            original = ledger.status("approver")
            expected = service.Problem if len(refused) > service.LIMIT else excelio.FormError
            with self.assertRaises(expected) as denied:
                upload(refused)
            if expected is service.Problem:
                self.assertIn(denied.exception.status, (413, 422))
            else:
                self.assertEqual(str(denied.exception), str(err.exception))
            self.assertEqual(ledger.status("approver"), original)
            number = upload(allowed)
            rows = ledger.status("approver")["history"]
            self.assertEqual([r["id"] for r in rows], [number])
            self.assertTrue(rows[0]["eligible"])
            self.assertEqual(rows[0]["result"]["total"], 3274607)

    def test_file_size_boundary(self):
        size = 2 * 1024 * 1024
        pad = size - len(repack(self.pay))
        ok, over = repack(self.pay, pad=pad), repack(self.pay, pad=pad+1)
        self.assertEqual((len(ok), len(over)), (size, size+1))
        self.verify_boundary(ok, over)

    def test_archive_entry_boundary(self):
        ok, over = repack(self.pay, count=48), repack(self.pay, count=49)
        with ZipFile(BytesIO(ok)) as a, ZipFile(BytesIO(over)) as b:
            self.assertEqual((len(a.infolist()), len(b.infolist())), (48, 49))
            self.assertEqual(a.namelist(), b.namelist()[:-1])
        self.verify_boundary(ok, over)

    def test_row_number_boundary(self):
        self.verify_boundary(altered_sheet(self.pay, row=1200), altered_sheet(self.pay, row=1201),
                             "입력 범위 초과")

    def test_hidden_row_column_original_and_edit(self):
        form = excelio.make_edit(self.data, TOKEN, KEY)
        for kind in ("row", "col"):
            with self.subTest(kind=kind):
                visible = altered_sheet(self.pay, hide=kind, value="0")
                hidden = altered_sheet(self.pay, hide=kind, value="1")
                self.verify_boundary(visible, hidden, "숨긴 행과 열")
                edit = altered_sheet(form, hide=kind, value="false")
                self.assertEqual(excelio.read_edit(edit, KEY), (TOKEN, {}))
                with self.assertRaisesRegex(excelio.FormError, "숨긴 행과 열"):
                    excelio.read_edit(altered_sheet(form, hide=kind, value="true"), KEY)


if __name__ == "__main__":
    unittest.main()
