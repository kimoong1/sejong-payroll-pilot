"""Run with the built SejongPilot/runtime/python.exe -I -B and its parent as argument."""
from pathlib import Path
import base64
import io
import secrets
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(sys.argv.pop(1)).resolve()))
import office80 as office
import olefile
import service


class Exchange(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = service.sample('A01')[0]
        cls.pw = 'T7!k' + secrets.token_hex(5)
        cls.cipher = office.encrypt(cls.raw, cls.pw)
        cls.file = base64.b64encode(cls.cipher).decode()
        cls.plain = base64.b64encode(cls.raw).decode()

    def test_no_fixed_or_weak_export(self):
        for pw in (None, [], 'A7!a','T7!k 1234567', 'aB!1'*4, 'aB1'*4, 'aB!'*4, 'AB!1'*3, 'ab!1'*3):
            with self.assertRaises(service.Problem):
                office.export_password(dict(xlsxPassword=pw))
        body = dict(contract='A01', xlsxPassword=self.pw)
        self.assertTrue(office.export_password(body) == self.pw and body == dict(contract='A01'))

    def test_fresh_envelope_and_verified_plaintext(self):
        self.assertTrue(self.cipher.startswith(office.CFB) and self.raw not in self.cipher)
        self.assertTrue(self.cipher != office.encrypt(self.raw, self.pw))
        self.assertTrue(self.raw == office.decrypt(self.cipher, self.pw))

    def test_no_plain_export_on_failure(self):
        with patch.object(office.OOXMLFile, 'encrypt', side_effect=ValueError):
            with self.assertRaises(service.Problem):
                office.encrypt(self.raw, self.pw)

    def test_wrong_password_or_unprotected_correction(self):
        for body in (dict(workbook=self.plain), dict(workbook=self.file),
                     dict(workbook=self.file, xlsxPasswords={'workbook':'incorrect'})):
            with self.assertRaises(service.Problem):
                office.unwrap('correct', body)

    def test_damaged_encrypted_package(self):
        stream = io.BytesIO(self.cipher)
        with olefile.OleFileIO(stream, write_mode=True) as ole:
            data = bytearray(ole.openstream('EncryptedPackage').read())
            data[-65] ^= 1
            ole.write_stream('EncryptedPackage', bytes(data))
        with self.assertRaises(service.Problem):
            office.decrypt(stream.getvalue(), self.pw)

    def test_encrypted_correction_to_existing_handler(self):
        body = dict(workbook=self.file, xlsxPasswords={'workbook':self.pw})
        office.unwrap('correct', body)
        self.assertTrue(body == dict(workbook=self.plain))

    def test_plain_templates_and_mixed_imports(self):
        for op in ('upload','hwpx-preview','hwpx-submit'):
            body = dict(attendance=self.file, allowance=self.plain, xlsxPasswords={'attendance':self.pw})
            office.unwrap(op, body)
            self.assertTrue(body == dict(attendance=self.plain, allowance=self.plain))
            office.unwrap(op, body)
            self.assertTrue(body['attendance'] == self.plain)

    def test_mixed_bulk_index_keys(self):
        for op in office.BULK:
            body = dict(files=[self.plain,self.file,self.plain,self.file],
                        xlsxPasswords={'1':self.pw,'3':self.pw})
            office.unwrap(op, body)
            self.assertTrue(body == dict(files=[self.plain]*4))

    def test_unexpected_key_rejected(self):
        with self.assertRaises(service.Problem):
            office.unwrap('upload',dict(attendance=self.plain, xlsxPasswords={'unknown':self.pw}))


if __name__ == '__main__':
    unittest.main(verbosity=2)
