"""P38 backup candidate, transaction, desktop-start and session checks on isolated files."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import access
import maintenance
import recovery
import service
if __package__:
    from . import test_http as http
    from .test_ledger import body,correction
else:
    import test_http as http
    from test_ledger import body,correction

ED=access.GRANTS["editor"]
AP=access.GRANTS["approver"]


class TestRecoveryWrites(unittest.TestCase):
    def setUp(self):
        directory=TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home=Path(directory.name)/"가상 학교"/"instance"
        self.app=service.Service(self.home)
        self.ref=recovery.location(self.home)
        self.db=self.app.dbfile
        self.first=self.app.change(ED,"sample",body())

    def approve(self):
        return self.app.change(AP,"approve",body(id=self.first))

    def contents(self):
        return self.db.read_bytes(),self.ref.read_bytes()

    def test_candidate_diagnosis_uses_backup_without_rebinding(self):
        _,pending,_=maintenance.run("backup",self.home)
        self.approve()
        _,approved,_=maintenance.run("backup",self.home)
        self.app.record(ED,"접속")
        _,fresh,_=maintenance.run("backup",self.home)
        baseline=self.contents()
        for path,state in ((pending,"earlier"),(approved,"short"),(fresh,"match")):
            self.assertEqual(maintenance.assess_archive(self.home,path),state)
        self.assertTrue(baseline==self.contents())
        with self.assertRaises(service.Problem):
            maintenance.assess_archive(self.home,self.db)
        # A live rollback does not prevent an operator from checking a candidate.
        shutil.copyfile(pending,self.db)
        self.assertEqual(maintenance.assess_archive(self.home,fresh),"match")
        self.assertEqual(maintenance.assess_archive(self.home,pending),"earlier")
        self.assertTrue(self.db.read_bytes()==pending.read_bytes())

    def test_late_failure_after_reference_update_rolls_back_both_files(self):
        before=self.contents()
        publish=recovery.publish
        def fail(*args):
            publish(*args)
            raise recovery.Fault("storage")
        with patch.object(recovery,"publish",side_effect=fail):
            with self.assertRaises(service.RecoveryProblem) as exc:
                self.approve()
            self.assertEqual(exc.exception.kind,"storage")
        self.assertTrue(before==self.contents())
        self.assertEqual(service.Service(self.home).status(AP)["profiles"]["A01"]["revision"],0)
        self.approve()
        self.assertEqual(self.app.status(ED)["recovery"]["heads"][0]["revision"],1)

    def test_failed_first_publication_preserves_legacy_db_and_can_retry(self):
        self.ref.rename(self.home.parent/"unrelated.fixture")
        with closing(sqlite3.connect(self.db)) as con:
            con.execute("PRAGMA user_version=4")
        old=self.db.read_bytes()
        original=recovery.publish
        def fail(*args):
            original(*args)
            raise recovery.Fault("storage")
        with patch.object(recovery,"publish",side_effect=fail):
            with self.assertRaises(service.RecoveryProblem):
                service.Service(self.home)
        self.assertTrue(old==self.db.read_bytes())
        self.assertFalse(self.ref.exists())
        reopened=service.Service(self.home)
        self.assertEqual(reopened.status(ED)["recovery"]["state"],"match")

    def test_v4_restoration_cannot_reinitialize_an_existing_reference(self):
        self.approve()
        with closing(sqlite3.connect(self.db)) as con:
            con.execute("PRAGMA user_version=4")
        original=self.contents()
        for action in (lambda: service.Service(self.home),lambda: maintenance.run("check",self.home)):
            with self.assertRaises(service.RecoveryProblem) as exc:
                action()
            self.assertEqual(exc.exception.kind,"previous")
        self.assertTrue(original==self.contents())

    def test_missing_ledger_and_key_do_not_start_a_second_installation(self):
        self.approve()
        before=self.ref.read_bytes()
        self.db.rename(self.home/"held.ledger")
        (self.home/"integrity.key").rename(self.home/"held.key")
        with self.assertRaises(service.RecoveryProblem) as exc:
            service.Service(self.home)
        self.assertEqual(exc.exception.kind,"ledger")
        self.assertFalse(self.db.exists())
        self.assertFalse((self.home/"integrity.key").exists())
        self.assertTrue(before==self.ref.read_bytes())

    def test_report_and_unbound_template_access_stops_after_checkpoint_loss(self):
        self.approve()
        self.ref.rename(self.home.parent/"held.fixture")
        for op in ("attendance","allowance","report","edit"):
            with self.assertRaises(service.RecoveryProblem):
                self.app.export(ED,op,body(base=1,id=self.first))
        with self.assertRaises(service.RecoveryProblem):
            self.app.hwpx(ED,"hwpx-form",dict(contract="A01"))
        self.assertFalse(self.ref.exists())

    def test_desktop_block_sends_only_reason_and_no_credentials(self):
        _,old,_=maintenance.run("backup",self.home)
        self.approve()
        shutil.copyfile(old,self.db)
        for expected in ("earlier","missing"):
            if expected=="missing":
                self.ref.rename(self.home.parent/"held.fixture")
            process=subprocess.run([sys.executable,"-I","-B","-X","utf8",str(service.ROOT/"app.py"),
                    "--desktop","--data",str(self.home)],input=b"STOP\n",capture_output=True,
                    timeout=20,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            self.assertEqual(process.returncode,1)
            self.assertTrue(json.loads(process.stdout)=={"recovery":expected})
            self.assertFalse(process.stderr)

    def test_missing_or_unverified_module_blocks_all_ledger_updates(self):
        baseline=self.contents()
        with patch.object(service,"RECOVERY_HASH","0"*64):
            for action in [self.approve,lambda:self.app.status(ED),lambda:maintenance.run("backup",self.home)]:
                with self.assertRaises(service.RecoveryProblem):
                    action()
        self.assertTrue(baseline==self.contents())


class TestRecoveryHTTP(unittest.TestCase):
    setUp=http.TestHTTP.setUp
    call=http.TestHTTP.call
    status=http.TestHTTP.status
    login=http.TestHTTP.login

    def test_existing_browser_sessions_cannot_extend_a_restored_ledger(self):
        editor,approver=self.login(),self.login("approver")
        n=self.call("sample",editor,http.payload())[0]["id"]
        app=self.server.store
        _,old,_=maintenance.run("backup",app.home)
        self.call("approve",approver,http.payload(id=n))
        _,latest,_=maintenance.run("backup",app.home)
        ref=recovery.location(app.home)
        checkpoint=ref.read_bytes()
        shutil.copyfile(old,app.dbfile)
        for op,who,data in [("/api/status",editor,None),("attendance",editor,{"contract":"A01"}),
                            ("approve",approver,http.payload(id=n)),("sample",editor,http.payload("C01")),
                            ("login",None,{"role":"editor","pin":self.server.pins["editor"]})]:
            response,headers,_=self.call(op,who,data,status=503)
            self.assertNotIn("Set-Cookie",headers)
            self.assertTrue(response["error"].startswith("[복구 기준] 이전 승인판"))
            self.assertNotIn(str(app.home),response["error"])
        self.assertTrue(app.dbfile.read_bytes()==old.read_bytes() and checkpoint==ref.read_bytes())
        shutil.copyfile(latest,app.dbfile)
        self.assertEqual(self.status(approver)["profiles"]["A01"]["revision"],1)
