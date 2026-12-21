"""P36. 계약별 승인판의 시범 마감과 별도 정산 검토를 가상 원장으로 대조한다."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
import unittest

import closing
import service

if __package__:
    from . import test_ledger as ledger, test_http as http, test_notice_history as history
else:
    import test_ledger as ledger, test_http as http, test_notice_history as history


def item(row,code):
    return next(x for x in row["checks"] if x["code"]==code)


class TestClosing(unittest.TestCase):
    setUp=ledger.TestLedger.setUp
    upload=ledger.TestLedger.upload
    first_revision=ledger.TestLedger.first_revision
    rejected=ledger.TestLedger.rejected
    edit=ledger.TestLedger.edit
    run_pair=ledger.TestLedger.run_pair
    notices=history.TestNoticeHistory.notices
    choose=history.TestNoticeHistory.choose
    request=history.TestNoticeHistory.request
    receive=history.TestNoticeHistory.receive

    def view(self):
        return self.app.status("approver")["closing"]

    def row(self,c="A01"):
        return next(row for row in self.view()["rows"] if row["contract"]==c)

    def stamp(self,c="A01"):
        row=self.row(c)
        self.assertTrue(row["canClose"])
        return ledger.body(c,row["revision"],id=row["batch"],cursor=row["cursor"],closingSnapshot=row["snapshot"])

    def close(self,request):
        return self.app.change("approver","close",request)

    def dump(self):
        with self.app.tx(False) as db:
            self.app.verify(db)
            return service.sha("\n".join(db.iterdump()))

    def export(self,view):
        return self.app.export("editor","closing-export",dict(snapshot=view["snapshot"]))

    def test_missing_pending_and_first_approval_have_distinct_results(self):
        prior=self.dump()
        view=self.view()
        self.assertEqual(view,self.app.status("editor")["closing"])
        self.assertIs(view["realPay"],False)
        self.assertEqual(view["totals"],dict(ready=0,blocked=2,closed=0,review=0,reviewContracts=0))
        self.assertRegex(view["snapshot"],"^[0-9a-f]{64}$")
        for row in view["rows"]:
            self.assertEqual([c["code"] for c in row["checks"]],list(closing.LABELS))
            self.assertEqual(item(row,"data")["level"],"block")
            self.assertIsNone(row["post"])
            self.assertIsNone(row["snapshot"])
            self.assertFalse(row["canClose"])
        self.assertEqual(prior,self.dump())
        a=self.upload()
        pending=self.row()
        self.assertEqual(item(pending,"data")["level"],"ok")
        self.assertEqual(item(pending,"approval")["level"],"block")
        self.assertIsNone(pending["post"])
        self.app.change("approver","approve",ledger.body(id=a))
        row=self.row()
        self.assertEqual((row["revision"],row["state"],row["canClose"]),(1,"ready",True))
        self.assertEqual(row["post"],dict(onDate=0,after=226171,review=226171,reportedPaid=0,
            days=1,payday="2026-12-17",reviewDate="2026-12-31",paymentDate=None))
        self.assertEqual(item(row,"settlement")["level"],"review")
        self.assertEqual(self.view()["totals"]["reviewContracts"],1)

    def test_two_approvals_review_survives_closure_without_payment(self):
        a=self.first_revision()
        stamp=self.stamp()
        self.first_revision("C01")
        self.assertEqual(self.view()["totals"],dict(ready=2,blocked=0,closed=0,review=456408,reviewContracts=2))
        self.assertEqual(self.close(stamp),a)  # change to the other job is independent
        closed=self.row()
        self.assertTrue(closed["closed"])
        self.assertIsNone(closed["snapshot"])
        self.assertEqual(closed["state"],"closed")
        self.assertIsNone(closed["post"]["paymentDate"])
        snapshot=self.dump()
        self.assertEqual(self.close(stamp),a)
        self.assertEqual(snapshot,self.dump())
        self.close(self.stamp("C01"))
        self.app=PilotFixture(self.home)
        view=self.view()
        self.assertEqual(view["totals"],dict(ready=0,blocked=0,closed=2,review=456408,reviewContracts=2))
        state=self.app.status("editor")
        self.assertEqual(state["school"]["totals"]["total"],6603817)
        self.assertTrue(all(not r["result"]["real_payroll_enabled"] for r in state["history"]))

    def test_missing_insurance_and_changed_amount_are_visible_before_approval(self):
        att,pay=service.sample("A01")
        altered=ledger.change(pay,{"H14":None,"I10":142600},"xl/worksheets/sheet2.xml")
        self.app.change("editor","upload",ledger.body(attendance=ledger.encoded(att),allowance=ledger.encoded(altered)))
        row=self.row()
        self.assertEqual(item(row,"data")["level"],"block")
        self.assertIn("누락",item(row,"data")["detail"])
        self.assertEqual(item(row,"notice")["level"],"block")
        self.assertIn("차이 1칸",item(row,"notice")["detail"])
        self.assertFalse(row["canClose"])
        self.assertEqual(self.view()["totals"]["review"],0)

    def test_pending_revision_does_not_replace_approved_settlement(self):
        first=self.first_revision()
        old=self.row()
        signed=self.edit()
        proposed=self.app.change("editor","correct",ledger.correction("A01",signed))
        pending=self.row()
        self.assertEqual((pending["batch"],pending["cursor"]),(first,proposed))
        self.assertEqual(item(pending,"correction")["level"],"block")
        self.assertEqual(old["post"],pending["post"])
        self.assertFalse(pending["canClose"])
        self.app.change("approver","approve",ledger.body(base=1,id=proposed))
        self.assertEqual((self.row()["revision"],self.row()["batch"]),(2,proposed))
        self.assertEqual(self.row()["post"]["review"],226171)
        self.assertTrue(self.row()["canClose"])

    def test_hold_reject_or_withdraw_restores_head_but_invalidates_previous_check(self):
        for c,op,role,reason in (("A01","reject","approver","근태 재확인"),("C01","withdraw","editor","입력 오류")):
            first=self.first_revision(c)
            old=self.stamp(c)
            before=self.view()
            draft=self.app.change("editor","correct",ledger.correction(c,self.edit(c),balance=False))
            row=self.row(c)
            self.assertEqual([item(row,k)["level"] for k in ("data","correction")],["block","block"])
            self.app.change(role,op,ledger.body(c,1,id=draft,reason=reason))
            fresh=self.row(c)
            self.assertEqual(fresh["batch"],first)
            self.assertNotEqual(fresh["snapshot"],old["closingSnapshot"])
            with self.rejected(409):
                self.close(dict(old,cursor=draft))
            with self.rejected(409):
                self.export(before)
            self.assertEqual(self.close(self.stamp(c)),first)

    def test_restored_and_retroactive_notices_invalidate_stale_check_even_if_money_is_same(self):
        self.first_revision()
        stamp=self.stamp()
        before=self.view()
        self.receive("N02-202612-2")
        held=self.row()
        self.assertEqual(item(held,"notice")["level"],"block")
        self.assertIn("건강보험",item(held,"notice")["detail"])
        self.assertIsNone(held["snapshot"])
        self.assertEqual(held["post"]["review"],226171)
        with self.rejected(409):
            self.close(stamp)
        self.receive("N02-202612-3")
        self.assertTrue(self.row()["canClose"])
        self.assertEqual(self.view()["totals"],before["totals"])
        with self.rejected(409):
            self.close(stamp)
        with self.rejected(409):
            self.export(before)
        new=self.stamp()
        self.receive("N01-202611-1")
        self.receive("N01-202611-2")
        self.assertEqual(item(self.row(),"notice")["level"],"review")
        self.assertTrue(self.row()["canClose"])
        with self.rejected(409):
            self.close(new)
        self.close(self.stamp())

    def test_invalid_basis_is_isolated_and_never_converted_to_an_approval(self):
        self.first_revision()
        self.first_revision("C01")
        requested=self.stamp()
        old=self.view()
        with patch.dict(self.app.policy,A01="0"*64):
            state=self.app.status("editor")
            self.assertIsNone(state["school"])
            view=state["closing"]
            a,c=view["rows"]
            self.assertFalse(a["canClose"])
            self.assertIsNone(a["post"])
            self.assertEqual(item(a,"basis")["level"],"block")
            self.assertTrue(c["canClose"])
            self.assertEqual(view["totals"]["review"],230237)
            with self.rejected(412):
                self.close(requested)
            with self.rejected(409):
                self.export(old)
            with ZipFile(BytesIO(self.export(view))) as z:
                self.assertIsNone(z.testzip())
        self.assertTrue(self.row()["canClose"])

    def test_damaged_modules_block_close_and_do_not_prevent_inspection(self):
        self.first_revision()
        q=self.stamp()
        original=self.dump()
        old=self.view()
        with patch.object(service,"CLOSING_HASH","0"*64):
            self.assertIsNone(self.view())
            self.assertTrue(self.app.status("editor")["history"])
            with self.rejected(412):
                self.export(old)
            with self.rejected(412):
                self.close(q)
        with patch.object(service,"SETTLEMENT_HASH","0"*64):
            self.assertEqual(item(self.row(),"settlement")["level"],"block")
            with self.rejected(412):
                self.close(q)
        self.assertEqual(original,self.dump())

    def test_report_must_match_approved_day_split_and_no_payment_date(self):
        self.first_revision()
        request=self.stamp()
        original=self.dump()
        report=self.app.settlement("approver",{"contract":"A01","id":1,"revision":1})
        for change in ({"review":1},{"after":0,"review":0},{"onDate":True},
                       {"paymentDate":"2026-12-31"},{"reportedPaid":1},{"id":9}):
            with self.subTest(change=change),patch.object(service.settlement,"analyze",return_value=dict(report,**change)):
                row=self.row()
                self.assertIsNone(row["post"])
                self.assertFalse(row["canClose"])
                with self.rejected(409):
                    self.close(request)
        self.assertEqual(original,self.dump())

    def test_on_payday_and_later_included_paid_not_subtracted(self):
        report=dict(contract="C01",month="2026-12",id=7,revision=1,readOnly=True,paymentDate=None,
            payday="2026-12-17",reviewDate="2026-12-31",onDate=1200,after=3300,review=4500,reportedPaid=1000,
            days=[dict(date="2026-12-17",amount=1200,category="ON_DATE",reviewDate="2026-12-31"),
                  dict(date="2026-12-18",amount=3300,category="AFTER",reviewDate="2026-12-31")])
        result=closing.settlement_summary(report,"C01",7,1)
        self.assertEqual((result["days"],result["review"],result["reportedPaid"]),(2,4500,1000))
        report["days"][1]["date"]="2026-12-17"
        with self.assertRaises(ValueError):
            closing.settlement_summary(report,"C01",7,1)

    def test_approval_and_old_closing_request_race_cannot_close_new_revision(self):
        self.first_revision()
        old=self.stamp()
        draft=self.app.change("editor","correct",ledger.correction("A01",self.edit()))
        statuses=self.run_pair(("approver","close",old),
                               ("approver","approve",ledger.body(base=1,id=draft)))
        self.assertIn(statuses[0],(409,412))
        self.assertEqual(statuses[1],200)
        self.assertEqual(self.row()["revision"],2)
        self.assertFalse(self.row()["closed"])
        self.assertEqual(self.view()["totals"]["review"],226171)
        self.close(self.stamp())

    def test_two_closures_have_one_winner_and_one_audit_event(self):
        self.first_revision()
        one,two=self.stamp(),self.stamp()
        outcomes=self.run_pair(("approver","close",one),("approver","close",two))
        self.assertCountEqual(outcomes,[200,409])
        self.assertEqual(sum(x["action"]=="계약 마감" for x in self.app.status("editor")["events"]),1)

    def test_snapshot_required_and_job_specific_and_no_payment_fields(self):
        self.first_revision()
        self.first_revision("C01")
        q=self.stamp()
        before=self.dump()
        with self.rejected(403):
            self.app.change("editor","close",q)
        for token in (None,"","0"*64,True,self.stamp("C01")["closingSnapshot"],self.view()["snapshot"]):
            with self.rejected(409):
                self.close(dict(q,closingSnapshot=token))
        for k in ("cursor","closingSnapshot"):
            with self.rejected(409):
                self.close({name:v for name,v in q.items() if name!=k})
        for key in ("settlement","paymentDate","cursorOverride","realPay","review","canClose","notice","workbook"):
            with self.rejected(422):
                self.close(dict(q,**{key:True}))
        with self.rejected(422):
            self.app.change("editor","sample",ledger.body(closingSnapshot=q["closingSnapshot"]))
        self.assertEqual(self.dump(),before)

    def test_changed_view_cannot_export_and_no_token_in_sheet(self):
        v=self.view()
        self.upload()
        original=self.dump()
        with self.rejected(409):
            self.export(v)
        self.assertEqual(original,self.dump())
        view=self.view()
        raw=self.export(view)
        with ZipFile(BytesIO(raw)) as z:
            self.assertTrue(all(view["snapshot"].encode() not in z.read(name) for name in z.namelist()))
        self.assertEqual(self.app.status("editor")["events"][0]["action"],"마감 점검표 발행")
        self.assertEqual(view,self.view())

    def test_simultaneous_export_and_approval_use_one_transaction(self):
        bid=self.upload()
        before=self.view()
        gate=Barrier(2)
        captured=[]
        def issue():
            gate.wait(8)
            try:
                return self.export(before)
            except service.Problem as e:
                return e.status
        def approve():
            gate.wait(8)
            return self.app.change("approver","approve",ledger.body(id=bid))
        def render(v):
            captured.append(v["totals"]["review"])
            return b"approved snapshot"
        with patch.object(service.excelio,"closing_report",render),ThreadPoolExecutor(2) as pool:
            a,b=pool.submit(issue),pool.submit(approve)
            self.assertEqual(b.result(12),bid)
            outcome=a.result(12)
        self.assertIn(outcome,(409,b"approved snapshot"))
        self.assertEqual(captured,[] if outcome==409 else [0])
        self.assertEqual(self.view()["totals"]["review"],226171)


class TestClosingHTTP(unittest.TestCase):
    setUp=http.TestHTTP.setUp
    call=http.TestHTTP.call
    login=http.TestHTTP.login
    status=http.TestHTTP.status
    download=http.TestHTTP.download

    def test_authorization_csrf_snapshot_and_spoofed_close(self):
        self.call("closing-export",status=401)
        editor,approver=self.login(),self.login("approver")
        view=self.status(editor)["closing"]
        q={"snapshot":view["snapshot"]}
        self.call("closing-export",editor,q,headers={"X-CSRF-Token":"bad"},status=403)
        self.call("closing-export",editor,q,headers={"Origin":"https://example.invalid"},status=403)
        self.call("closing-export",editor,dict(q,review=100),status=422)
        self.download("closing-export",editor,**q)
        bid=self.call("sample",editor,http.payload())[0]["id"]
        self.call("closing-export",approver,q,status=409)
        self.call("approve",approver,http.payload(id=bid))
        row=self.status(approver)["closing"]["rows"][0]
        request=http.payload(base=1,id=bid,cursor=bid)
        self.call("close",approver,request,status=409)
        request.update(closingSnapshot=row["snapshot"])
        self.call("close",editor,request,status=403)
        self.call("close",approver,dict(request,realPay=True),status=422)
        self.call("close",approver,request)
        self.assertEqual(self.call("close",approver,request)[0],{"id":bid})
        final=self.status(editor)["closing"]
        self.assertFalse(final["realPay"])
        self.assertTrue(final["rows"][0]["closed"])
        self.download("closing-export",approver,snapshot=final["snapshot"])
