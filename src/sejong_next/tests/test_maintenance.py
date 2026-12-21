"""실제 instance를 열지 않고 별도의 일회용 원장으로 점검한다."""
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import maintenance
from service import Problem, Service


class TestMaintenance(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / "학교 시범"
        self.app = PilotFixture(self.home)
        self.key = self.home / "integrity.key"
        self.backups = self.home / "backups"

    def approve(self, contract):
        batch = self.app.change("editor", "sample", dict(request=uuid4().hex, contract=contract, base=0))
        self.app.change("approver", "approve", dict(request=uuid4().hex, contract=contract, base=0, id=batch))

    def test_restore_both_contracts_no_key_copy_no_change(self):
        for code in ("A01", "C01"):
            self.approve(code)
        self.app.export("editor", "edit", dict(contract="C01", base=1))
        state = self.app.status("approver")
        original = self.app.dbfile.read_bytes(), self.key.read_bytes()
        with patch.object(Service, "__init__", side_effect=AssertionError("서비스 초기화 금지")):
            summary, archive, match = maintenance.run("backup", self.home)
            self.assertEqual(maintenance.run("check", self.home), (summary, archive, True))
        self.assertTrue(match)
        self.assertEqual(summary.total, sum(x["result"]["total"] for x in state["history"]))
        self.assertEqual(summary.total, 6603817)
        self.assertCountEqual(summary.heads, [("A01", 1, 3274607), ("C01", 1, 3329210)])
        self.assertEqual((summary.approvals, summary.batches, summary.events), (2, 2, state["count"]))
        self.assertEqual(list(self.backups.iterdir()), [archive])
        self.assertNotIn(original[1], archive.read_bytes())
        self.assertEqual((self.app.dbfile.read_bytes(), self.key.read_bytes()), original)
        self.assertEqual(self.app.status("approver"), state)

    def test_newer_ledger_is_reported_and_first_backup_stays_intact(self):
        self.approve("A01")
        _, first, _ = maintenance.run("backup", self.home)
        original = first.read_bytes()
        self.app.record("editor", "접속")
        live, archive, same = maintenance.run("check", self.home)
        self.assertEqual(archive, first)
        self.assertFalse(same)
        _, second, _ = maintenance.run("backup", self.home)
        self.assertNotEqual(first, second)
        self.assertEqual(maintenance.run("check", self.home), (live, second, True))
        self.assertEqual(first.read_bytes(), original)

    def test_read_only_check_and_missing_key(self):
        summary, archive, same = maintenance.run("check", self.home)
        self.assertEqual((summary.total, archive, same), (0, None, None))
        self.assertFalse(self.backups.exists())
        empty = self.home / "unused"
        with self.assertRaises(Problem):
            maintenance.run("backup", empty)
        self.assertFalse(empty.exists())
        self.key.rename(self.home / "reserved.key")
        with self.assertRaises(Problem):
            maintenance.run("backup", self.home)
        self.assertFalse(self.key.exists())
        self.assertFalse(self.backups.exists())

    def test_wrong_key_or_broken_request_seal_blocks_capture(self):
        self.approve("A01")
        original = self.key.read_bytes()
        self.key.write_bytes(bytes(32))
        with self.assertRaises(Problem):
            maintenance.run("backup", self.home)
        self.key.write_bytes(original)
        with closing(sqlite3.connect(self.app.dbfile,isolation_level=None)) as db:
            db.execute("INSERT INTO requests VALUES(?,?,?,?,?)",
                       ("editor", uuid4().hex, "untrusted", 1, "bad"))
        with self.assertRaises(Problem):
            maintenance.run("backup", self.home)
        self.assertFalse(list(self.backups.glob("*.sqlite3")))

    def test_damaged_archive_does_not_replace_current_ledger(self):
        self.approve("C01")
        _, archive, _ = maintenance.run("backup", self.home)
        data = self.app.dbfile.read_bytes()
        with closing(sqlite3.connect(archive)) as db:
            db.execute("INSERT INTO events SELECT id+1,made,actor,action,subject,seal,seal "
                       "FROM events ORDER BY id DESC LIMIT 1")
            db.commit()
        with self.assertRaises(Problem):
            maintenance.run("check", self.home)
        self.assertEqual(self.app.dbfile.read_bytes(), data)
        self.assertTrue(self.app.status("approver")["integrity"])

    def test_isolated_cli(self):
        self.approve("A01")
        for action in ("backup", "check"):
            command = [sys.executable, "-B", "-I", str(maintenance.BASE / "maintenance.py"),
                       action, "--data", str(self.home)]
            result = subprocess.run(command, cwd=self.home, capture_output=True, timeout=25)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(list(self.backups.glob("*.sqlite3"))), 1)


if __name__ == "__main__":
    unittest.main()

