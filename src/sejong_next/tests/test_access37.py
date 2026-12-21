"""P37. Direct entry points always require a school-bound principal, even outside HTTP."""
from contextlib import contextmanager
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import access
import maintenance
import recovery
from contextlib import closing
import sqlite3
import service
if __package__:
    from .test_ledger import body,correction,encoded
else:
    from test_ledger import body,correction,encoded


INPUT=access.GRANTS["editor"]
REVIEW=access.GRANTS["approver"]


@contextmanager
def reassigned(person):
    # The test directory can model the same person moving from entry to review.
    with patch.object(access,"GRANTS",{**access.GRANTS,person.role:person}), \
         patch.object(access,"RECORDS",{**access.RECORDS,person.key:person}):
        yield person


class TestBoundUsers(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=tmp.name
        self.db=service.Service(self.home)

    def rows(self):
        with self.db.tx(False) as db:
            self.db.verify(db)
            return tuple(db.iterdump())

    @contextmanager
    def refused(self,code=403):
        before=self.rows()
        with self.assertRaises(service.Problem) as caught:
            yield
        self.assertEqual(caught.exception.status,code)
        self.assertEqual(self.rows(),before)

    def submit(self):
        return self.db.change(INPUT,"sample",body())

    def approve(self):
        n=self.submit()
        self.db.change(REVIEW,"approve",body(id=n))
        return n

    def test_all_data_services_check_account_before_parsing(self):
        cross=access.Principal("U01","editor","S02")
        calls=[(self.db.status,()), (self.db.change,("sample",body())),
               (self.db.hwpx,("hwpx-form",{"contract":"A01"})),
               (self.db.bulk,("bulk-preview",{})),
               (self.db.export,("attendance",{"contract":"C01"})),
               (self.db.export,("school-export",{})),(self.db.export,("closing-export",{}))]
        calls.extend((getattr(self.db,name),({},)) for name in
                     ["weekly","rounding","compare","settlement","leave"])
        for fn,args in calls:
            for identity in (None,"editor","approver",INPUT.public(),cross,
                             access.Principal("U02","editor","S01"),
                             access.Principal("U03","approver","S01")):
                with self.subTest(f=fn.__name__,who=identity),self.refused():
                    fn(identity,*args)

    def test_valid_grant_for_wrong_school_denied_even_when_directory_changed(self):
        with reassigned(access.Principal("U01","editor","S02")) as other:
            with self.refused():
                self.db.status(other)
            with self.refused():
                self.db.change(other,"sample",body())
        with patch.dict(self.db.seed["C01"],org_id="S02"):
            with self.refused():
                self.db.status(REVIEW)
            with self.refused():
                self.db.export(INPUT,"attendance",{"contract":"C01"})

    def test_directory_unavailable_blocks_data(self):
        with patch.object(service,"ACCESS_HASH","f"*64):
            with self.refused(503):
                self.db.status(INPUT)
            with self.refused(503):
                self.submit()

    def test_author_cannot_approve_even_with_valid_new_role_and_same_request(self):
        n=self.submit()
        q=body(id=n)
        with reassigned(access.Principal(INPUT.userId,"approver","S01")) as same:
            self.assertTrue(access.allowed(same))
            with self.refused():
                self.db.change(same,"approve",q)
            self.assertEqual(self.db.status(same)["profiles"]["A01"]["revision"],0)
        self.assertEqual(self.db.change(REVIEW,"approve",q),n)
        with reassigned(access.Principal(INPUT.userId,"approver","S01")) as same:
            with self.refused(412):
                self.db.change(same,"approve",q)
        with self.db.tx(False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM approvals").fetchone()[0],1)

    def test_own_correction_cannot_be_approved_or_rejected_by_changing_roles(self):
        self.approve()
        book=self.db.export(INPUT,"edit",body(base=1))
        draft=self.db.change(INPUT,"correct",correction("A01",book))
        with reassigned(access.Principal("U01","approver","S01")) as other:
            with self.refused():
                self.db.change(other,"approve",body(base=1,id=draft))
            with self.refused():
                self.db.change(other,"reject",body(base=1,id=draft,reason="근태 재확인"))
        self.db.change(REVIEW,"reject",body(base=1,id=draft,reason="근태 재확인"))
        self.assertEqual(self.db.status(INPUT)["history"][0]["decision"]["actor"],"approver")

    def test_own_approved_work_cannot_be_closed_by_switching_roles(self):
        original=self.approve()
        row=self.db.status(REVIEW)["closing"]["rows"][0]
        q=body(base=1,id=original,cursor=original,closingSnapshot=row["snapshot"])
        with reassigned(access.Principal("U01","approver","S01")) as same:
            with self.refused():
                self.db.change(same,"close",q)
        self.db.change(REVIEW,"close",q)
        self.assertTrue(self.db.status(INPUT)["profiles"]["A01"]["closed"])

    def test_workbook_and_pending_withdrawal_are_bound_to_submitter(self):
        self.approve()
        book=self.db.export(INPUT,"edit",body(base=1))
        req=correction("A01",book)
        alternate=access.Principal("U03","editor","S01")
        with reassigned(alternate),self.refused():
            self.db.change(alternate,"correct",req)
        draft=self.db.change(INPUT,"correct",req)
        self.assertEqual(self.db.change(INPUT,"correct",req),draft)
        cancel=body(base=1,id=draft,reason="입력 오류")
        with reassigned(alternate),self.refused():
            self.db.change(alternate,"withdraw",cancel)
        self.db.change(INPUT,"withdraw",cancel)
        self.assertEqual(self.db.status(REVIEW)["history"][0]["decision"]["op"],"withdraw")

    def test_bulk_and_hancom_previews_cannot_cross_users(self):
        att,allow=service.sample("A01")
        files={"files":[encoded(att),encoded(allow)]}
        form=self.db.hwpx(INPUT,"hwpx-form",{"contract":"A01"})
        pair=dict(contract="A01",attendance=encoded(att),allowance=encoded(form))
        for fn,prefix,data in ((self.db.bulk,"bulk",files),(self.db.hwpx,"hwpx",pair)):
            stamp=fn(INPUT,prefix+"-preview",data)["snapshot"]
            req=dict(data,snapshot=stamp,request=body()["request"])
            with reassigned(access.Principal("U03","editor","S01")) as other,self.refused(409):
                fn(other,prefix+"-submit",req)
        self.assertFalse(self.db.status(REVIEW)["history"])

    def test_immutable_attribution_survives_reopen_for_history_notices_and_reports(self):
        bid=self.approve()
        notice=self.db.status(INPUT)["profiles"]["A01"]["noticeLedger"]["choices"][0]
        self.db.change(INPUT,"notice",body(base=1,id=bid,cursor=bid,notice=notice))
        self.db.export(REVIEW,"notice-export",dict(contract="A01"))
        with self.db.tx(False) as db:
            self.assertEqual(db.execute("SELECT actor FROM batches").fetchone()[0],INPUT.key)
            self.assertEqual(db.execute("SELECT actor FROM approvals").fetchone()[0],REVIEW.key)
            self.assertEqual({r[0] for r in db.execute("SELECT actor FROM requests")},{INPUT.key,REVIEW.key})
        data=service.Service(self.home).status(INPUT)
        self.assertEqual([r["userId"] for r in data["events"]],["U02","U01","U02","U01"])
        self.assertEqual([(r["submittedBy"],r["approvedBy"]) for r in data["history"]],[("U01","U02")])
        self.assertTrue(all(r["org"]=="S01" for r in data["events"]))

    def test_cannot_inject_identity_fields_directly(self):
        for key in access.SCOPE_FIELDS:
            with self.refused():
                self.db.change(INPUT,"sample",dict(body(),**{key:"S02"}))
            with self.refused():
                self.db.export(REVIEW,"attendance",{"contract":"A01",key:"U01"})

    def test_v3_backup_failure_leaves_old_ledger_untouched_then_converts_once(self):
        ref=recovery.location(self.home)
        ref.rename(ref.with_suffix(".pretest"))
        with closing(sqlite3.connect(self.db.dbfile)) as conn:
            conn.execute("PRAGMA user_version=3")
        before=self.db.dbfile.read_bytes()
        with patch.object(maintenance,"_restore_test",side_effect=OSError("test only")):
            with self.assertRaises(OSError):
                service.Service(self.home)
        self.assertEqual(self.db.dbfile.read_bytes(),before)
        for _ in range(2):
            current=service.Service(self.home)
            with current.tx(False) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0],5)
        self.assertEqual(len(list((current.home/"backups").glob("*.sqlite3"))),1)
        _,old,matched=maintenance.run("check",self.home)
        self.assertTrue(matched)
        with closing(sqlite3.connect(old)) as previous:
            self.assertEqual(previous.execute("PRAGMA user_version").fetchone()[0],3)
