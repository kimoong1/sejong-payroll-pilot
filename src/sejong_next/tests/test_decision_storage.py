"""P23 storage tests. All ledgers and old-schema simulations are disposable."""
import sqlite3
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch
from pathlib import Path
from contextlib import closing

import maintenance
import recovery
from service import Problem
if __package__:
    from .test_ledger import body, correction
else:
    from test_ledger import body, correction


class TestDecisionStorage(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)
        self.app=PilotFixture(self.home)
        self.first=self.app.change("editor","sample",body())
        self.app.change("approver","approve",body(id=self.first))
        self.file=self.app.export("editor","edit",body(base=1))
        self.sql=self.app.dbfile

    def legacy(self):
        # v1 has exactly the pre-decision tables, no decision events.
        ref=recovery.location(self.home)
        ref.rename(ref.with_suffix(".pretest"))
        with closing(sqlite3.connect(self.sql)) as db:
            db.execute("DROP TABLE notice_events")
            db.execute("DROP TABLE decisions")
            db.execute("PRAGMA user_version=1")

    def reject(self):
        draft=self.app.change("editor","correct",correction("A01",self.file))
        self.app.change("approver","reject",body(base=1,id=draft,reason="근태 재확인"))

    def test_upgrade_only_after_restore_and_keep_legacy_rows(self):
        self.legacy()
        original=self.sql.read_bytes()
        with patch.object(maintenance,"_restore_test",side_effect=OSError("copy failure")):
            with self.assertRaises(OSError):
                PilotFixture(self.home)
        self.assertEqual(original,self.sql.read_bytes())
        self.app=PilotFixture(self.home)
        snap,archive,match=maintenance.run("check",self.home)
        self.assertTrue(match)
        self.assertEqual(snap.total,3274607)
        with closing(sqlite3.connect(archive)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],1)
        self.reject()
        self.app=PilotFixture(self.home)
        self.assertEqual(len(list((self.home/"backups").glob("*.sqlite3"))),1)
        self.assertFalse(maintenance.run("check",self.home)[2])
        snap,_,same=maintenance.run("backup",self.home)
        self.assertTrue(same)
        self.assertEqual(snap.total,3274607)
        self.assertTrue(maintenance.run("check",self.home)[2])

    def test_decision_is_immutable_and_tampering_detected_on_restore(self):
        self.reject()
        _,backup,_=maintenance.run("backup",self.home)
        with closing(sqlite3.connect(backup)) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE decisions SET reason='증빙 보완'")
            db.rollback()
            db.execute("DROP TRIGGER guard_decisions_UPDATE")
            db.execute("UPDATE decisions SET reason='증빙 보완'")
            db.commit()
        with self.assertRaises(Problem):
            maintenance.run("check",self.home)

    def test_deleted_decision_cannot_reopen_a_rejected_draft(self):
        self.reject()
        with closing(sqlite3.connect(self.sql)) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM decisions")
            db.rollback()
            db.execute("DROP TRIGGER guard_decisions_DELETE")
            db.execute("DELETE FROM decisions")
            db.commit()
        with self.assertRaises(Problem):
            self.app.status("editor")
        with self.assertRaises(Problem):
            PilotFixture(self.home)

    def test_invalid_legacy_source_remains_unchanged(self):
        self.legacy()
        with closing(sqlite3.connect(self.sql)) as db:
            db.execute("UPDATE exports SET consumed=1")
            db.commit()
        original=self.sql.read_bytes()
        with self.assertRaises(Problem):
            PilotFixture(self.home)
        self.assertEqual(original,self.sql.read_bytes())
        self.assertFalse((self.home/"backups").exists())
