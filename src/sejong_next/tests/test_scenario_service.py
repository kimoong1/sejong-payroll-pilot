"""P28 승인 원장과 분리된 가상 기준 비교의 서비스 경계 시험."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import service
if __package__:
    from . import test_ledger as ledger
else:
    import test_ledger as ledger


MEAL = "SIM-MEAL-01"
STEP = "SIM-STEP-01"
# 고정분, 승인액, 급식비 가정, 근속 급간 가정. 정정 2판은 12월 7일 퇴근이 19시다.
EXPECTED = {
    ("A01", 1): (2518500, 3274607, 3285525, 3278973),
    ("A01", 2): (2518500, 3284585, 3295539, 3288966),
    ("C01", 1): (2568500, 3329210, 3340132, 3333579),
    ("C01", 2): (2568500, 3339368, 3350326, 3343751),
}


def request(job, batch, revision=1, scenario=MEAL):
    return dict(contract=job, id=batch, revision=revision, scenario=scenario)


class TestScenarioService(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    edit = ledger.TestLedger.edit
    current = ledger.TestLedger.current
    rejected = ledger.TestLedger.rejected

    def snapshot(self, *, audit=True):
        # 서명, 소비된 정정본과 요청 키까지 포함해 논리 원장을 대조한다.
        with self.app.tx(False) as db:
            lines = (line for line in db.iterdump()
                     if audit or not line.startswith('INSERT INTO "events"'))
            return sha256("\n".join(lines).encode()).hexdigest()

    def check_result(self, query, result):
        job, rev = query["contract"], query["revision"]
        monthly, before, meal, step = EXPECTED[job, rev]
        code, unit, value, count, after = (
            ("MEAL", 160000, 170000, 1, meal) if query["scenario"] == MEAL
            else ("SERVICE", 41000, 42000, 4, step)
        )
        self.assertEqual({k:result[k] for k in query},query)
        self.assertIs(result["simulation"],True)
        self.assertEqual(result["version"],self.app.seed[job]["versions"]["rules"])
        self.assertEqual(result["trialVersion"],query["scenario"])
        self.assertEqual(result["approvedHash"],self.app.policy[job])
        self.assertRegex(result["trialHash"],r"^[0-9a-f]{64}$")
        self.assertNotEqual(result["trialHash"],result["approvedHash"])
        self.assertTrue(result["label"] and result["reason"] and result["assumptions"])
        self.assertEqual(result["month"],"2026-12")
        self.assertEqual((result["employee"],result["employer"]),(291520,345820))
        self.assertEqual((result["before"],result["after"],result["delta"]),(before,after,after-before))
        self.assertEqual((result["code"],result["beforeUnit"],result["afterUnit"],result["units"]),
                         (code,unit,value,count))
        self.assertEqual((result["beforeMonthly"],result["afterMonthly"]),
                         (monthly,monthly+(value-unit)*count))
        self.assertGreater(float(result["afterHourly"]),float(result["beforeHourly"]))
        rows = {r["code"]:r for r in result["items"]}
        self.assertEqual(len(rows),len(result["items"]))
        self.assertEqual(sum(r["before"] for r in rows.values()),before)
        self.assertEqual(sum(r["after"] for r in rows.values()),after)
        self.assertEqual(rows[code]["delta"],(value-unit)*count)
        self.assertEqual({k for k,r in rows.items() if r["delta"]},
                         {code,"EXTRA","OT","HOL_BASE","HOL_ADD","NIGHT"})
        for row in rows.values():
            self.assertEqual(row["delta"],row["after"]-row["before"])
            if row["delta"]:
                self.assertTrue(row["reason"])

    def test_both_jobs_roles_and_versions_are_read_only(self):
        queries = []
        for job in ("A01","C01"):
            first = self.first_revision(job)
            choices = self.current(job)["scenarios"]
            self.assertCountEqual([x["id"] for x in choices],[MEAL,STEP])
            self.assertTrue(all(x["label"] for x in choices))
            queries.extend(request(job,first,scenario=s) for s in (MEAL,STEP))
        original = self.snapshot()
        seeds = deepcopy(self.app.seed)
        seen = set()
        for query in queries:
            with self.subTest(**query):
                copied = query.copy()
                result = self.app.compare("editor",query)
                self.assertEqual(query,copied)
                self.assertEqual(self.app.compare("approver",query),result)
                self.check_result(query,result)
                seen.add(result["trialHash"])
        self.assertEqual(len(seen),4)
        self.assertEqual(self.app.seed,seeds)
        self.assertEqual(self.snapshot(),original)

    def test_missing_extra_and_misbound_input_cannot_choose_another_basis(self):
        first = self.first_revision()
        other = self.first_revision("C01")
        q = request("A01",first)
        before = self.snapshot()
        for bad in [{k:v for k,v in q.items() if k != field} for field in q] + [
            dict(q,id=True),dict(q,revision=True),dict(q,id=1.0),dict(q,revision="1"),
            dict(q,id=2**63),dict(q,revision=0),dict(q,revision=2**63),
            dict(q,scenario="SIM-UNLISTED"),dict(q,scenario=None),dict(q,scenario=[MEAL]),
            dict(q,afterUnit=999999),dict(q,basis={"ok":True}),dict(q,trialHash="0"*64),
            dict(q,policy=self.app.policy["A01"]),dict(q,simulation=False),dict(q,approve=True)
        ]:
            with self.subTest(bad=bad), self.rejected(422):
                self.app.compare("editor",bad)
        for bad in (dict(q,id=other),dict(q,contract="C01"),dict(q,revision=2),dict(q,id=99999)):
            with self.subTest(bad=bad), self.rejected(409):
                self.app.compare("approver",bad)
        with self.rejected(403):
            self.app.compare("guest",q)
        with self.rejected(403):
            self.app.export("guest","compare-export",q)
        with self.rejected(422):
            self.app.export("editor","compare-export",dict(q,after=0))
        with self.rejected(409):
            self.app.export("approver","compare-export",dict(q,id=other))
        self.assertEqual(self.snapshot(),before)

    def test_unapproved_held_and_rejected_rows_are_not_simulation_sources(self):
        first = self.upload()
        q = request("A01",first)
        original = self.snapshot()
        with self.rejected(409):
            self.app.compare("editor",q)
        self.assertEqual(self.snapshot(),original)
        self.app.change("approver","approve",ledger.body(id=first))
        baseline = self.app.compare("editor",q)
        held = self.app.change("editor","correct",ledger.correction("A01",self.edit(),balance=False))
        target = request("A01",held,2)
        before = self.snapshot()
        with self.rejected(409):
            self.app.compare("approver",target)
        with self.rejected(409):
            self.app.export("editor","compare-export",target)
        self.assertEqual(self.app.compare("approver",q),baseline)
        self.assertEqual(self.snapshot(),before)
        self.app.change("approver","reject",ledger.body("A01",1,id=held,reason="증빙 보완"))
        before = self.snapshot()
        with self.rejected(409):
            self.app.compare("editor",target)
        self.assertEqual(self.app.compare("editor",q),baseline)
        self.assertEqual(self.snapshot(),before)

    def test_pending_revision_reapproval_close_and_restart_preserve_each_source(self):
        for job in ("A01","C01"):
            first = self.first_revision(job)
            old = request(job,first)
            ticket = self.edit(job)
            baseline = self.app.compare("editor",old)
            draft = self.app.change("editor","correct",ledger.correction(job,ticket))
            new = request(job,draft,2)
            before = self.snapshot()
            with self.rejected(409):
                self.app.compare("approver",new)
            self.assertEqual(self.app.compare("approver",old),baseline)
            self.assertEqual(self.snapshot(),before)
            self.assertEqual(self.current(job)["revision"],1)
            self.app.change("approver","approve",ledger.body(job,1,id=draft))
            self.app.change("approver","close",ledger.for_close(self.app, ledger.body(job,2,id=draft,cursor=draft)))
            before = self.snapshot()
            self.app = PilotFixture(self.home)
            self.assertTrue(self.current(job)["closed"])
            self.assertEqual(self.app.compare("approver",old),baseline)
            for rev,bid in ((1,first),(2,draft)):
                for trial in (MEAL,STEP):
                    q = request(job,bid,rev,trial)
                    self.check_result(q,self.app.compare("editor",q))
            with self.rejected(409):
                self.app.compare("approver",dict(new,id=first))
            self.assertEqual(self.snapshot(),before)

    def test_export_appends_audit_only_and_preserves_signed_edit(self):
        first = self.first_revision()
        signed = self.edit()
        for role, trial in (("editor",MEAL),("approver",STEP)):
            q = request("A01",first,scenario=trial)
            before = self.snapshot(audit=False)
            events = self.app.status(role)["events"]
            book = self.app.export(role,"compare-export",q)
            with ZipFile(BytesIO(book)) as archive:
                self.assertIsNone(archive.testzip())
                self.assertIn("xl/workbook.xml",archive.namelist())
            self.assertEqual(self.snapshot(audit=False),before)
            after = self.app.status(role)["events"]
            self.assertEqual(after[1:],events)
            self.assertEqual(after[0]["actor"],role)
            self.assertEqual(after[0]["action"],"기준 비교표 발행")
            self.assertIn(trial,after[0]["subject"])
        self.app = PilotFixture(self.home)
        draft = self.app.change("editor","correct",ledger.correction("A01",signed))
        self.assertGreater(draft,first)
        self.assertEqual(self.current()["batch"],first)
        self.assertEqual(self.current()["revision"],1)

    def test_live_basis_recheck_blocks_trial_and_export_then_recovers(self):
        batch = self.first_revision()
        q = request("A01",batch)
        baseline = self.app.compare("editor",q)
        before = self.snapshot()
        for changed in (patch.object(service,"SCENARIO_HASH","0"*64),
                        patch.object(service.basis,"INDEX_SHA256","0"*64),
                        patch.dict(self.app.policy,A01="0"*64)):
            with changed:
                self.assertEqual(self.current()["scenarios"],[])
                for role in ("approver","editor"):
                    with self.rejected(412):
                        self.app.compare(role,q)
                    with self.rejected(412):
                        self.app.export(role,"compare-export",q)
        # 원장의 기존 총액과 현재 산정 결과가 1원이라도 다르면 시험액을 만들 수 없다.
        saved = self.app.status("approver")["history"][0]["result"]
        with patch.object(service.payroll,"calculate",return_value=dict(saved,total=saved["total"]+1)):
            with self.rejected(412):
                self.app.compare("editor",q)
            with self.rejected(412):
                self.app.export("approver","compare-export",q)
        self.assertEqual(self.app.compare("editor",q),baseline)
        self.assertEqual(self.snapshot(),before)

    def test_parallel_trials_keep_contracts_and_calculation_inputs_separate(self):
        jobs = [(job,self.first_revision(job)) for job in ("A01","C01")]
        queries = [request(job,batch,scenario=trial) for job,batch in jobs for trial in (MEAL,STEP)]
        baseline = self.snapshot()
        expected = [self.app.compare("editor",q) for q in queries]
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(lambda q:self.app.compare("approver",q),queries*3))
        self.assertEqual(replies,expected*3)
        self.assertEqual(self.snapshot(),baseline)


if __name__ == "__main__":
    unittest.main()
