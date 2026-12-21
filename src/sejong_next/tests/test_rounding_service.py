"""임시 원장에서 시급·가산 표시와 판별 끝수 비교가 원본에 미치는 영향을 검증한다."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
from math import ceil, floor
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


METHODS = ("CEIL", "ITEM", "HOUR", "TOTAL")


def query(job, batch, revision=1, method="CEIL"):
    return dict(contract=job, id=batch, revision=revision, method=method)


def nearest(value):
    return floor(value + Fraction(1, 2))


def six_places(value):
    whole, fraction = divmod(round(value * 1_000_000), 1_000_000)
    return f"{whole}.{fraction:06d}"


class TestRoundingService(unittest.TestCase):
    setUp = ledger.TestLedger.setUp
    upload = ledger.TestLedger.upload
    first_revision = ledger.TestLedger.first_revision
    edit = ledger.TestLedger.edit
    current = ledger.TestLedger.current
    rejected = ledger.TestLedger.rejected

    def snapshot(self, audit=True):
        with self.app.tx(False) as db:
            rows = (line for line in db.iterdump()
                    if audit or not line.startswith('INSERT INTO "events"'))
            return sha256("\n".join(rows).encode()).hexdigest()

    def check_amounts(self, q, result, extra):
        # 실제 엔진에서 받은 분·단가·계산 결과를 기대값 계산에 재사용하지 않는다.
        monthly = 2_144_500 + 41_000 * 4 + 160_000 + (50_000 if q["contract"] == "A01" else 100_000)
        annual = monthly * 12 + 1_000_000 + 2_144_500
        hourly = Fraction(annual, 209 * 12)
        # 12월 7일의 추가 실근로 90분(정정 후 120분), 25일 휴일 600분과 야간 120분.
        factors = dict(EXTRA=extra*2, OT=extra, HOL_BASE=600*2, HOL_ADD=480+120*2, NIGHT=120)
        raw = {k:hourly * n / 120 for k,n in factors.items()}
        lines = {
            "CEIL": {k:ceil(x) for k,x in raw.items()},
            "ITEM": {k:nearest(x) for k,x in raw.items()},
            "HOUR": {k:nearest(Fraction(nearest(hourly)*n, 120)) for k,n in factors.items()},
        }
        sums = {m:sum(values.values()) for m,values in lines.items()}
        sums["TOTAL"] = nearest(sum(raw.values()))
        current, selected = sums["CEIL"], sums[q["method"]]
        statutory, school = ceil(hourly*(extra-30)/120), ceil(hourly*extra/120)
        self.assertEqual({k:result[k] for k in q},q)
        self.assertIs(result["readOnly"], True)
        self.assertEqual(result["month"], "2026-12")
        self.assertEqual(result["version"], "S01-ROUND-01")
        self.assertEqual((result["monthly"],result["annualBonus"],result["annualHoliday"]),
                         (monthly,1_000_000,2_144_500))
        self.assertEqual((result["annual"],result["hours"],result["hourly"],result["roundedHourly"]),
                         (annual,2508,six_places(hourly),nearest(hourly)))
        self.assertEqual((result["statutoryMinutes"],result["schoolMinutes"]),(extra-30,extra))
        self.assertEqual((result["statutoryWon"],result["schoolWon"],result["schoolDelta"]),
                         (statutory,school,school-statutory))
        self.assertEqual((result["holidayFirst"],result["holidayLater"],result["nightMinutes"],
                          result["overlapWon"]),(480,120,120,ceil(hourly)))
        # 학교 가산 한 번만 포함한다. 법정 비교액과 휴일 중복 검토액은 더하지 않는다.
        fixed = monthly + 500_000
        self.assertEqual((result["total"],result["alternative"],result["delta"]),
                         (fixed+current,fixed+selected,selected-current))
        self.assertEqual((result["additional"],result["alternativeAdditional"]),(current,selected))
        self.assertCountEqual([m["id"] for m in result["methods"]],METHODS)
        for method in result["methods"]:
            amount=sums[method["id"]]
            self.assertEqual((method["additional"],method["total"],method["delta"]),
                             (amount,fixed+amount,amount-current))
        self.assertCountEqual([r["code"] for r in result["items"]],list(factors))
        for row in result["items"]:
            code=row["code"]
            self.assertEqual((row["units"],row["raw"],row["before"]),
                             (factors[code],six_places(raw[code]),ceil(raw[code])))
            if q["method"]=="TOTAL":
                self.assertEqual((row["after"],row["delta"]),(None,None))
            else:
                after=lines[q["method"]][code]
                self.assertEqual((row["after"],row["delta"]),(after,after-row["before"]))

    def test_both_roles_can_inspect_unapproved_and_approved_without_writes(self):
        for job in ("A01","C01"):
            bid=self.upload(job)
            seeds=deepcopy(self.app.seed)
            choices=self.current(job)["roundingMethods"]
            self.assertCountEqual([m["id"] for m in choices],METHODS)
            self.assertTrue(all(m["label"] for m in choices))
            for revision in (0,1):
                if revision:
                    self.app.change("approver","approve",ledger.body(job,id=bid))
                before=self.snapshot()
                for method in METHODS:
                    q=query(job,bid,revision,method)
                    with self.subTest(**q):
                        copied=q.copy()
                        result=self.app.rounding("editor",q)
                        self.assertEqual(q,copied)
                        self.assertEqual(result,self.app.rounding("approver",q))
                        self.check_amounts(q,result,90)
                with self.rejected(409):
                    self.app.rounding("editor",query(job,bid,1-revision))
                self.assertEqual(self.app.seed,seeds)
                self.assertEqual(self.snapshot(),before)

    def test_draft_and_prior_approvals_are_bound_to_their_own_minutes(self):
        for job in ("A01","C01"):
            first=self.first_revision(job)
            old=query(job,first,1,"TOTAL")
            initial=self.app.rounding("approver",old)
            draft=self.app.change("editor","correct",ledger.correction(job,self.edit(job)))
            pending=query(job,draft,0,"HOUR")
            before=self.snapshot()
            self.check_amounts(pending,self.app.rounding("editor",pending),120)
            self.assertEqual(self.app.rounding("approver",old),initial)
            with self.rejected(409):
                self.app.rounding("editor",dict(pending,revision=2))
            self.assertEqual(self.snapshot(),before)
            self.app.change("approver","approve",ledger.body(job,1,id=draft))
            self.app.change("approver","close",ledger.for_close(self.app, ledger.body(job,2,id=draft,cursor=draft)))
            before=self.snapshot()
            self.app=PilotFixture(self.home)
            with self.rejected(409):
                self.app.rounding("editor",pending)
            self.assertEqual(self.app.rounding("approver",old),initial)
            for method in METHODS:
                q=query(job,draft,2,method)
                self.check_amounts(q,self.app.rounding("editor",q),120)
            self.assertTrue(self.current(job)["closed"])
            self.assertEqual(self.snapshot(),before)

    def test_held_and_rejected_rows_show_calculated_amount_not_old_declaration(self):
        first=self.first_revision()
        draft=self.app.change("editor","correct",ledger.correction("A01",self.edit(),balance=False))
        q=query("A01",draft,0,"ITEM")
        before=self.snapshot()
        held=self.app.rounding("editor",q)
        self.check_amounts(q,held,120)
        self.assertNotEqual(held["total"],self.app.rounding("editor",query("A01",first))["total"])
        self.assertEqual(self.snapshot(),before)
        self.app.change("approver","reject",ledger.body(base=1,id=draft,reason="증빙 보완"))
        before=self.snapshot()
        self.assertEqual(self.app.rounding("approver",q),held)
        self.assertEqual(self.current()["batch"],first)
        self.assertEqual(self.snapshot(),before)

    def test_invalid_inputs_and_misbound_batch_cannot_override_calculations(self):
        first=self.first_revision()
        other=self.first_revision("C01")
        q=query("A01",first)
        before=self.snapshot()
        for bad in [{k:v for k,v in q.items() if k!=field} for field in q]+[
            dict(q,id=True),dict(q,id=1.0),dict(q,id=0),dict(q,id=2**63),
            dict(q,revision=True),dict(q,revision="1"),dict(q,revision=-1),dict(q,revision=2**63),
            dict(q,method="HALF"),dict(q,method=["CEIL"]),dict(q,method=None),
            dict(q,annual=123),dict(q,hours=1),dict(q,overlapWon=1),dict(q,total=0),
            dict(q,readOnly=False),dict(q,basis={"ok":True}),dict(q,scenario="SIM-MEAL-01")
        ]:
            with self.subTest(bad=bad), self.rejected(422):
                self.app.rounding("editor",bad)
        for bad in (dict(q,id=other),dict(q,id=99999),dict(q,revision=2),dict(q,contract="C01")):
            with self.rejected(409):
                self.app.rounding("approver",bad)
        with self.rejected(403):
            self.app.rounding("guest",q)
        with self.rejected(403):
            self.app.export("guest","rounding-export",q)
        with self.rejected(409):
            self.app.export("editor","rounding-export",dict(q,id=other))
        with self.rejected(422):
            self.app.export("editor","rounding-export",dict(q,method="unlisted"))
        self.assertEqual(self.snapshot(),before)

    def test_basis_rechecked_for_view_and_download_then_can_recover(self):
        q=query("A01",self.first_revision())
        baseline=self.app.rounding("editor",q)
        before=self.snapshot()
        for damaged in (patch.object(service,"ROUNDING_HASH","0"*64),
                        patch.object(service.basis,"INDEX_SHA256","0"*64),
                        patch.dict(self.app.policy,A01="0"*64)):
            with damaged:
                self.assertEqual(self.current()["roundingMethods"],[])
                with self.rejected(412):
                    self.app.rounding("editor",q)
                with self.rejected(412):
                    self.app.export("approver","rounding-export",q)
        self.assertEqual(self.app.rounding("approver",q),baseline)
        self.assertEqual(self.snapshot(),before)

    def test_export_appends_one_event_without_consuming_issued_form(self):
        job="C01"
        first=self.first_revision(job)
        signed=self.edit(job)
        for role,method in (("editor","HOUR"),("approver","TOTAL")):
            before=self.snapshot(audit=False)
            events=self.app.status(role)["events"]
            data=self.app.export(role,"rounding-export",query(job,first,1,method))
            with ZipFile(BytesIO(data)) as book:
                self.assertIsNone(book.testzip())
                self.assertIn("xl/workbook.xml",book.namelist())
            self.assertEqual(self.snapshot(audit=False),before)
            after=self.app.status(role)["events"]
            self.assertEqual(after[1:],events)
            self.assertEqual((after[0]["actor"],after[0]["action"],after[0]["subject"]),
                             (role,"시급·가산표 발행",f"{first} · {method}"))
        self.app=PilotFixture(self.home)
        draft=self.app.change("editor","correct",ledger.correction(job,signed))
        self.assertGreater(draft,first)
        self.assertEqual(self.current(job)["batch"],first)

    def test_parallel_method_changes_never_cross_batches_or_accumulate(self):
        jobs=[(job,self.first_revision(job)) for job in ("A01","C01")]
        queries=[query(job,bid,1,m) for job,bid in jobs for m in METHODS]
        original=self.snapshot()
        expected=[self.app.rounding("editor",q) for q in queries]
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda q:self.app.rounding("approver",q),queries*2))
        self.assertEqual(results,expected*2)
        self.assertEqual(self.snapshot(),original)


if __name__ == "__main__":
    unittest.main()
