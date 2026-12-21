"""P33 학교 집계. 승인판 선택, 고지 차이, 세션과 원장 경합을 분리해 확인한다."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
import unittest

import service
if __package__:
    from . import test_ledger as ledger, test_http as http
else:
    import test_ledger as ledger, test_http as http


class TestSchool(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    edit = ledger.TestLedger.edit
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    rejected = ledger.TestLedger.rejected

    def read(self, role="editor"):
        return self.app.status(role)["school"]

    def export(self, data, role="editor"):
        return self.app.export(role, "school-export", {"snapshot":data["snapshot"]})

    def check(self, total, approved, pending, missing, held=0, closed=0, notice=0):
        view=self.read()
        self.assertEqual(view,self.read("approver"))
        self.assertEqual([x["contract"] for x in view["rows"]],["A01","C01"])
        self.assertEqual(view["totals"],dict(contracts=2,approved=approved,pending=pending,
            missing=missing,held=held,closed=closed,notice=notice,total=total,
            employee=approved*291520,employer=approved*345820,cost=total+approved*345820))
        self.assertRegex(view["snapshot"],"^[a-f0-9]{64}$")
        return view

    def test_empty_and_unapproved_are_not_monthly_amounts(self):
        initial=self.check(0,0,0,2)
        self.assertTrue(all(r["missing"] and not r["included"] for r in initial["rows"]))
        self.upload()
        self.upload("C01")
        view=self.check(0,0,2,0)
        for row in view["rows"]:
            self.assertTrue(row["pending"] and row["pendingId"])
            self.assertIsNone(row["batch"])
            self.assertEqual([row[k] for k in ("total","employee","employer","cost")],[0]*4)

    def test_approval_replaces_only_its_own_contract(self):
        first=self.first_revision()
        self.check(3274607,1,0,1)
        second=self.first_revision("C01")
        initial=self.check(6603817,2,0,0)
        for job,subtotal in (("A01",6613795),("C01",6623953)):
            pending=self.app.change("editor","correct",ledger.correction(job,self.edit(job)))
            wait=self.check(initial["totals"]["total"],2,1,0)
            row=next(x for x in wait["rows"] if x["contract"]==job)
            self.assertEqual((row["revision"],row["batch"],row["pendingId"]),
                             (1,first if job=="A01" else second,pending))
            self.app.change("approver","approve",ledger.body(job,1,id=pending))
            initial=self.check(subtotal,2,0,0)
            with self.rejected(409):
                self.export(wait)
        for n,job in enumerate(("A01","C01"),1):
            row=initial["rows"][n-1]
            self.app.change("approver","close",ledger.for_close(self.app, ledger.body(job,2,id=row["batch"])))
            latest=self.check(6623953,2,0,0,closed=n)
        self.assertTrue(all(r["closed"] and r["revision"]==2 for r in latest["rows"]))
        self.assertEqual(latest,PilotFixture(self.home).status("editor")["school"])

    def test_held_then_replaced_only_one_active_contract(self):
        self.first_revision()
        held=self.app.change("editor","correct",ledger.correction("A01",self.edit(),balance=False))
        v=self.check(3274607,1,1,1,held=1)
        self.assertEqual(v["rows"][0]["pendingId"],held)
        new=self.app.change("editor","correct",ledger.correction("A01",self.edit()))
        self.assertEqual(self.check(3274607,1,1,1)["rows"][0]["pendingId"],new)
        self.app.change("approver","reject",ledger.body("A01",1,id=new,reason="명세 재확인"))
        self.check(3274607,1,0,1)

    def test_withdrawal_clears_pending_and_expires_old_snapshot(self):
        self.first_revision()
        first=self.read()
        bid=self.app.change("editor","correct",ledger.correction("A01",self.edit()))
        self.app.change("editor","withdraw",ledger.body("A01",1,id=bid,reason="정정 취소"))
        now=self.check(3274607,1,0,1)
        self.assertEqual(now["rows"],first["rows"])
        self.assertNotEqual(now["snapshot"],first["snapshot"])
        with self.rejected(409):
            self.export(first)

    def test_notice_mismatch_is_separate_and_keeps_approved_totals(self):
        bid=self.first_revision()
        before=self.read()
        profile=self.app.status("editor")["profiles"]["A01"]
        item=next(x for x in profile["noticeLedger"]["choices"] if x["ref"]=="A01-N02-202612-2")
        self.app.change("editor","notice",ledger.body("A01",1,id=bid,cursor=bid,notice=item))
        after=self.check(3274607,1,0,1,notice=1)
        self.assertEqual(after["rows"][0]["notice"],1)
        with self.rejected(409):
            self.export(before)
        self.assertIn("고지",after["rows"][0]["reason"])

    def test_wrong_scope_unknown_keys_and_injected_amounts(self):
        view=self.read()
        with self.rejected(403):
            self.export(view,"guest")
        for invalid in (None,{},False,dict(snapshot=1),dict(snapshot="f"*65),
                        dict(snapshot=view["snapshot"],total=1),dict(snapshot=view["snapshot"],contract="C01")):
            with self.rejected(422):
                self.app.export("editor","school-export",invalid)
        with self.rejected(409):
            self.export({"snapshot":"a"*64})
        # The client cannot set school scope, even with the displayed summary.
        with self.rejected(403):
            self.app.change("editor","sample",ledger.body(school=view))

    def test_aggregate_is_unavailable_when_evidence_is_blocked(self):
        self.first_revision()
        view=self.read()
        for damage in (patch.object(service,"SCHOOL_HASH","0"*64),
                       patch.dict(self.app.policy,C01="f"*64),
                       patch.object(service.basis,"INDEX_SHA256","0"*64)):
            with damage:
                state=self.app.status("editor")
                self.assertIsNone(state["school"])
                self.assertEqual(len(state["history"]),1)
                with self.rejected(412):
                    self.export(view)
        self.assertEqual(self.read(),view)

    def test_recalculation_mismatch_is_not_a_partial_approval(self):
        self.first_revision()
        self.first_revision("C01")
        view=self.read()
        calculate=service.payroll.calculate
        def changed(facts,seed):
            r=calculate(facts,seed)
            if seed["contract_id"]=="C01":
                r["employer"]+=1
            return r
        with patch.object(service.payroll,"calculate",changed):
            self.assertIsNone(self.read())
            with self.rejected(412):
                self.export(view)

    def test_export_log_only_and_stable_snapshot(self):
        self.first_revision()
        v=self.read()
        a=self.app.status("editor")
        for role in ("editor","approver"):
            self.assertEqual(self.export(v,role)[:2],b"PK")
            self.assertEqual(self.read(),v)
        b=self.app.status("editor")
        self.assertEqual(a["history"],b["history"])
        self.assertEqual(b["count"],a["count"]+2)
        self.assertEqual([e["actor"] for e in b["events"][:2]],["approver","editor"])
        self.assertTrue(all(e["action"]=="학교 집계표 발행" for e in b["events"][:2]))

    def test_export_failure_rolls_back_without_approval(self):
        self.first_revision()
        before=self.app.status("editor")
        with patch.object(service.excelio,"school_report",side_effect=ValueError):
            with self.assertRaises(ValueError):
                self.export(before["school"])
        self.assertEqual(before,self.app.status("editor"))

    def test_concurrent_approval_invalidates_or_follows_consistent_export(self):
        self.first_revision()
        bid=self.upload("C01")
        view=self.read()
        gate=Barrier(2)
        observed=[]
        def report(s):
            observed.append(s["totals"])
            return b"test"
        def issue():
            gate.wait(5)
            try:
                return self.export(view)
            except service.Problem as e:
                return e.status
        def approve():
            gate.wait(5)
            return self.app.change("approver","approve",ledger.body("C01",id=bid))
        with patch.object(service.excelio,"school_report",report), ThreadPoolExecutor(2) as pool:
            exported,approval=pool.submit(issue),pool.submit(approve)
            self.assertEqual(approval.result(15),bid)
            result=exported.result(15)
        self.assertIn(result,(b"test",409))
        self.assertEqual(observed,[view["totals"]] if result==b"test" else [])
        self.check(6603817,2,0,0)


class TestSchoolHTTP(unittest.TestCase):
    setUp = http.TestHTTP.setUp
    call = http.TestHTTP.call
    login = http.TestHTTP.login
    status = http.TestHTTP.status
    download = http.TestHTTP.download

    def test_download_is_authenticated_and_snapshot_bound(self):
        op="school-export"
        self.call(op,status=401)
        editor=self.login()
        q={"snapshot":self.status(editor)["school"]["snapshot"]}
        self.call(op,editor,q,headers={"X-CSRF-Token":"bad"},status=403)
        self.call(op,editor,dict(q,id=1),status=422)
        self.download(op,editor,**q)
        self.call("sample",editor,http.payload())
        self.call(op,editor,q,status=409)
        approver=self.login("approver")
        view=self.status(approver)["school"]
        self.assertEqual(view["totals"]["pending"],1)
        self.download(op,approver,snapshot=view["snapshot"])
