"""P34. EXE와 같은 입력 경계·검산·개별 승인 절차를 가상 DB에서 검증."""
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import uuid4
import service

if __package__:
    from . import test_ledger as ledger, test_http as http
else:
    import test_ledger as ledger, test_http as http


def shuffled():
    a,b=service.sample("A01")
    c,d=service.sample("C01")
    return [d,a,c,b]


def encoded(files):
    return list(map(ledger.encoded,files))


class TestBulk(unittest.TestCase):
    setUp=ledger.TestLedger.setUp
    upload=ledger.TestLedger.upload
    first_revision=ledger.TestLedger.first_revision
    rejected=ledger.TestLedger.rejected

    def dump(self):
        with self.app.tx(False) as db:
            self.app.verify(db)
            return service.sha("\n".join(db.iterdump()))

    def preview(self,files=None):
        return self.app.bulk("editor","bulk-preview",dict(files=encoded(files or shuffled())))

    def prepare(self,files=None):
        view=self.preview(files)
        self.assertTrue(view["ok"],view["errors"])
        self.assertRegex(view["snapshot"],"^[0-9a-f]{64}$")
        return dict(snapshot=view["snapshot"],request=uuid4().hex,files=encoded(files or shuffled()))

    def submit(self,q):
        return self.app.bulk("editor","bulk-submit",q)["ids"]

    def test_shuffled_sources_keep_pair_order_and_independent_approvals(self):
        original=self.dump()
        v=self.preview()
        self.assertTrue(v["ok"])
        self.assertEqual([(r["contract"],r["attendance"],r["allowance"],r["job"]) for r in v["pairs"]],
                         [("A01",2,4,service.CODES["A01"]),("C01",3,1,service.CODES["C01"])])
        q=self.prepare()
        self.assertEqual(original,self.dump())
        ids=self.submit(q)
        self.assertEqual(ids,{"A01":1,"C01":2})
        # Individual intake canonicalizes each table by its row IDs. Compare
        # the persisted representation, including all days and insurance rows.
        with TemporaryDirectory() as home:
            single=PilotFixture(home)
            for code in ids:
                att,pay=encoded(service.sample(code))
                single.change("editor","upload",ledger.body(code,attendance=att,allowance=pay))
            with single.tx(False) as other:
                expected={r["contract"]:(r["facts"],r["result"],r["digest"])
                          for r in other.execute("SELECT * FROM batches")}
        with self.app.tx(False) as db:
            self.app.verify(db)
            for row in db.execute("SELECT * FROM batches"):
                contract=row["contract"]
                self.assertEqual(json.loads(row["sources"]),list(map(service.sha,service.sample(contract))))
                self.assertEqual(row["origin"],"엑셀 일괄 접수")
                self.assertEqual((row["facts"],row["result"],row["digest"]),expected[contract])
                self.assertEqual(row["base"],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM requests").fetchone()[0],2)
        def totals():
            t=self.app.status("approver")["school"]["totals"]
            return t["approved"],t["pending"],t["total"],t["employer"]
        self.assertEqual(totals(),(0,2,0,0))
        with self.rejected(403):
            self.app.change("editor","approve",ledger.body("C01",id=ids["C01"]))
        self.app.change("approver","approve",ledger.body("C01",id=ids["C01"]))
        self.assertEqual(totals(),(1,1,3329210,345820))
        self.app.change("approver","approve",ledger.body("A01",id=ids["A01"]))
        self.assertEqual(totals(),(2,0,6603817,691640))
        approved=self.dump()
        self.assertEqual(self.submit(q),ids)
        self.assertEqual(self.dump(),approved)

    def test_edited_time_and_allowances_change_only_one_contract(self):
        d,a,c,b=shuffled()
        before=self.prepare()
        att=ledger.change(a,{"E29":46363+19/24},"xl/worksheets/sheet2.xml")
        pay=ledger.change(b,{"G14":26609,"G15":13305})
        self.assertFalse(self.preview([d,att,c,b])["ok"])
        after=self.prepare([d,att,c,pay])
        self.assertNotEqual(before["snapshot"],after["snapshot"])
        with self.rejected(409):
            self.submit(dict(after,snapshot=before["snapshot"]))
        self.assertEqual(self.submit(after),{"A01":1,"C01":2})
        amounts={r["contract"]:r["result"]["total"] for r in self.app.status("editor")["history"]}
        self.assertEqual(amounts,{"A01":3284585,"C01":3329210})

    def test_one_new_contract_does_not_require_other_to_be_empty(self):
        self.first_revision("A01")
        files=list(reversed(service.sample("C01")))
        self.assertEqual(self.submit(self.prepare(files)),{"C01":2})
        state=self.app.status("editor")
        self.assertEqual(state["school"]["totals"]["total"],3274607)
        self.assertEqual(state["profiles"]["A01"]["revision"],1)
        self.assertEqual(state["profiles"]["C01"]["revision"],0)

    def test_one_invalid_member_prevents_even_the_valid_pair(self):
        original=self.dump()
        q=self.prepare()
        d,a,c,b=shuffled()
        for files in ([d,a],[d,a,c],[b,a,b,b],[a,b,c,b"bad"],[d,d],[a,b,d,a]):
            v=self.preview(files)
            self.assertFalse(v["ok"])
            self.assertIsNone(v["snapshot"])
            self.assertTrue(v["errors"])
            with self.rejected(409):
                self.submit(dict(q,files=encoded(files)))
            self.assertEqual(original,self.dump())

    def test_both_pay_discrepancies_and_missing_insurance_are_reported_together(self):
        d,a,c,b=shuffled()
        d=ledger.change(d,{"G10":1})
        b=ledger.change(b,{"G10":2})
        b=ledger.change(b,{"H14":None},"xl/worksheets/sheet2.xml")
        original=self.dump()
        v=self.preview([d,a,c,b])
        self.assertFalse(v["ok"])
        self.assertIsNone(v["snapshot"])
        self.assertEqual({e["contract"] for e in v["errors"]},{"A01","C01"})
        self.assertGreaterEqual(sum("명세 차이" in e["message"] for e in v["errors"]),2)
        self.assertTrue(any("고지액" in e["message"] for e in v["errors"]))
        self.assertEqual(self.dump(),original)

    def test_protected_profile_and_blocked_criteria_remain_enforced(self):
        d,a,c,b=shuffled()
        v=self.preview([d,a,c,ledger.change(b,{"G10":100000000})])
        self.assertFalse(v["ok"])
        self.assertIsNone(v["snapshot"])
        q=self.prepare()
        with patch.dict(self.app.policy,{"C01":"0"*64}):
            v=self.preview()
            self.assertFalse(v["ok"])
            self.assertIn("C01",{e["contract"] for e in v["errors"]})
            with self.rejected(409):
                self.submit(q)
        with patch.object(service,"INTAKE_HASH","0"*64):
            with self.rejected(412):
                self.preview()
            with self.rejected(412):
                self.submit(q)
        self.assertFalse(self.app.status("editor")["history"])

    def test_limits_and_untrusted_request_fields(self):
        original=self.dump()
        for files in ([],["x"],[None]*5,["?",1],[True,{}],["",""],["A"*2800000,"AAA="]):
            with self.rejected(422):
                self.app.bulk("editor","bulk-preview",dict(files=files))
        with self.rejected(413):
            self.preview([bytes(service.LIMIT),bytes(service.LIMIT),b"x",b"y"])
        q=self.prepare()
        for field in ("contract","pairs","ids","approval","basis","amount","source","filename"):
            with self.rejected(422):
                self.submit(dict(q,**{field:True}))
        for token in (None,1,{},[],"가"*64,"0"*64):
            with self.rejected(409):
                self.submit(dict(q,snapshot=token))
        with self.rejected(422):
            self.submit(dict(q,request=""))
        self.assertEqual(self.dump(),original)

    def test_snapshot_binds_order_files_selected_contracts_and_ledger(self):
        files=shuffled()
        q=self.prepare()
        original=self.dump()
        for other in [files[::-1],list(service.sample("A01")),files[:3]+[ledger.change(files[3],{"G10":1})]]:
            with self.rejected(409):
                self.submit(dict(q,files=encoded(other)))
        # Another valid ledger cannot reuse this preview. A wrong local key
        # now blocks the recovery check even before any preview is accepted.
        with TemporaryDirectory() as home:
            other=PilotFixture(home)
            with self.rejected(409):
                other.bulk("editor","bulk-submit",q)
        with patch.object(self.app,"secret",b"0"*32):
            with self.rejected(503):
                self.submit(q)
        self.assertEqual(self.dump(),original)

    def test_pending_approved_and_closed_are_never_replaced(self):
        q=self.prepare()
        first=self.upload("C01")
        for action,word in [("","접수"),("approve","승인"),("close","마감")]:
            if action:
                request = ledger.body("C01",int(action=="close"),id=first)
                if action == "close":
                    request = ledger.for_close(self.app, request)
                self.app.change("approver", action, request)
            before=self.dump()
            v=self.preview()
            self.assertFalse(v["ok"])
            self.assertTrue(any(r["contract"]=="C01" and word in r["message"] for r in v["errors"]))
            with self.rejected(409):
                self.submit(q)
            self.assertEqual(self.dump(),before)
            self.assertIsNone(self.app.status("editor")["profiles"]["A01"]["cursor"])

    def test_failure_after_second_insert_rolls_back_batches_events_and_request_keys(self):
        q=self.prepare()
        initial=self.dump()
        insert=self.app.insert
        seen=[]
        def fail(db,code,*args):
            seen.append(code)
            bid=insert(db,code,*args)
            if code=="C01":
                raise sqlite3.OperationalError("simulated write failure")
            return bid
        with patch.object(self.app,"insert",fail),self.assertRaises(sqlite3.OperationalError):
            self.submit(q)
        self.assertEqual(seen,["A01","C01"])
        self.assertEqual(initial,self.dump())
        self.assertEqual(self.submit(q),{"A01":1,"C01":2})

    def test_request_key_shared_by_single_and_bulk_is_not_reusable(self):
        q=self.prepare(service.sample("A01"))
        self.app.change("editor","sample",dict(ledger.body("C01"),request=q["request"]))
        before=self.dump()
        with self.rejected(409):
            self.submit(q)
        self.assertEqual(before,self.dump())

    def test_same_request_retried_concurrently_returns_identical_ids(self):
        q=self.prepare()
        gate=Barrier(2)
        def send():
            gate.wait(5)
            return self.submit(q)
        with ThreadPoolExecutor(2) as pool:
            futures=[pool.submit(send) for _ in range(2)]
            self.assertEqual([f.result(15) for f in futures],[{"A01":1,"C01":2}]*2)
        with self.rejected(409):
            self.submit(dict(q,files=q["files"][::-1]))
        self.assertEqual(len(self.app.status("editor")["history"]),2)

    def test_distinct_requests_racing_to_accept_have_one_winner(self):
        q=self.prepare()
        gate=Barrier(2)
        def send():
            gate.wait(5)
            try:
                self.submit(dict(q,request=uuid4().hex))
                return 200
            except service.Problem as exc:
                return exc.status
        with ThreadPoolExecutor(2) as pool:
            futures=[pool.submit(send) for _ in range(2)]
            self.assertEqual(sorted(f.result(15) for f in futures),[200,409])
        self.assertEqual(len(self.app.status("editor")["history"]),2)


class TestBulkHTTP(unittest.TestCase):
    setUp=http.TestHTTP.setUp
    call=http.TestHTTP.call
    login=http.TestHTTP.login
    status=http.TestHTTP.status

    def test_endpoints_require_editor_session_origin_and_csrf(self):
        for op in ("bulk-preview","bulk-submit"):
            self.call(op,status=401)
        editor,approver=self.login(),self.login("approver")
        q=dict(files=encoded(shuffled()))
        for op in ("bulk-preview","bulk-submit"):
            self.call(op,approver,q,status=403)
            self.call(op,editor,q,headers={"X-CSRF-Token":"wrong"},status=403)
            self.call(op,editor,q,headers={"Origin":"https://example.invalid"},status=403)
        self.call("bulk-preview",editor,dict(q,request="extra"),status=422)
        self.call("bulk-submit",editor,q,status=422)
        self.assertFalse(self.status(editor)["history"])

    def test_real_http_preview_errors_then_atomic_commit(self):
        session=self.login()
        d,a,c,b=shuffled()
        before=self.status(session)["count"]
        bad=self.call("bulk-preview",session,dict(files=encoded([a,d])))[0]
        self.assertTrue(bad["errors"])
        self.assertIsNone(bad["snapshot"])
        v=self.call("bulk-preview",session,dict(files=encoded([a,d,c,b])))[0]
        self.assertTrue(v["ok"])
        self.assertEqual(before,self.status(session)["count"])
        q=dict(files=encoded([a,d,c,b]),snapshot=v["snapshot"],request=uuid4().hex)
        self.assertEqual(self.call("bulk-submit",session,q)[0],{"ids":{"A01":1,"C01":2}})
        self.assertEqual(self.status(session)["school"]["totals"]["pending"],2)
        self.call("bulk-submit",session,dict(q,request=uuid4().hex),status=409)
        self.assertEqual(len(self.status(session)["history"]),2)
