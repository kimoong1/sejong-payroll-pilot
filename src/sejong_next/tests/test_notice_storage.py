"""고지 이력의 이전 원장 전환과 복원, 변경·누락 검출 시험."""
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import maintenance
import recovery
import service
if __package__:
    from .test_ledger import body
else:
    from test_ledger import body


class TestNoticeStorage(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.store = PilotFixture(self.home)
        self.bid = self.store.change("editor","sample",body())
        self.store.change("approver","approve",body(id=self.bid))
        self.path = self.store.dbfile

    def state(self):
        return self.store.status("editor")["profiles"]["A01"]["noticeLedger"]

    def add(self, suffix):
        source = next(r for r in self.state()["choices"] if r["ref"] == "A01-"+suffix)
        self.store.change("editor","notice",body(base=1,id=self.bid,cursor=self.bid,notice=source))

    def legacy(self):
        ref=recovery.location(self.home)
        ref.rename(ref.with_suffix(".pretest"))
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("DROP TABLE notice_events")
            db.execute("PRAGMA user_version=2")

    def test_legacy_conversion_is_atomic_and_restorable(self):
        self.legacy()
        before = self.path.read_bytes()
        with patch.object(maintenance,"_restore_test",side_effect=OSError("fixture failure")):
            with self.assertRaises(OSError):
                PilotFixture(self.home)
        self.assertEqual(self.path.read_bytes(),before)
        self.store = PilotFixture(self.home)
        snapshot, archive, equal = maintenance.run("check", self.home)
        self.assertTrue(equal)
        self.assertEqual(snapshot.total,3274607)
        for source,expected in ((archive,2),(self.path,5)):
            with closing(sqlite3.connect(source)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],expected)
        self.assertEqual(len(self.state()["rows"]),5)
        self.add("N01-202611-1")
        self.add("N01-202611-2")
        self.assertFalse(maintenance.run("check",self.home)[2])
        self.store = PilotFixture(self.home)
        self.assertEqual(len(list((self.home/"backups").glob("*.sqlite3"))),1)
        snap,backup,_ = maintenance.run("backup",self.home)
        self.assertEqual(maintenance.run("check",self.home),(snap,backup,True))
        self.assertEqual((self.state()["retroEmployee"],self.state()["retroEmployer"]),(500,300))

    def test_old_ledger_cannot_change_if_schema_creation_fails(self):
        self.legacy()
        with patch.object(service.notice_history,"SQL","invalid sql"):
            with self.assertRaises(sqlite3.DatabaseError):
                PilotFixture(self.home)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],2)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='notice_events'").fetchone())
        self.assertTrue(maintenance.run("check",self.home)[2])

    def test_history_cannot_be_deleted_and_missing_events_block_reopen(self):
        self.add("N02-202612-2")
        with closing(sqlite3.connect(self.path)) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM notice_events")
            db.rollback()
            db.execute("DROP TRIGGER guard_notice_events_DELETE")
            db.execute("DELETE FROM notice_events")
            db.commit()
        with self.assertRaises(service.Problem):
            self.store.status("editor")
        with self.assertRaises(service.Problem):
            PilotFixture(self.home)
        with self.assertRaises(service.Problem):
            maintenance.run("backup",self.home)

    def test_changed_backed_up_proof_fails_restore(self):
        self.add("N01-202611-1")
        self.add("N01-202611-2")
        _,backup,_ = maintenance.run("backup",self.home)
        with closing(sqlite3.connect(backup)) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE notice_events SET proof='other' WHERE seq=2")
            db.rollback()
            db.execute("DROP TRIGGER guard_notice_events_UPDATE")
            db.execute("UPDATE notice_events SET proof='other' WHERE seq=2")
            db.commit()
        with self.assertRaises(service.Problem):
            maintenance.run("check",self.home)
        self.assertEqual(self.state()["retroEmployee"],500)
