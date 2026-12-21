"""S01 근거 목록의 대상·기간과 원장 연결. 파일 변형은 임시 사본에서만 한다."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import shutil
if __package__:
    from .pilot_fixture import PilotFixture
else:
    from pilot_fixture import PilotFixture
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import basis
import service


class TestBasis(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.index = json.loads((basis.ROOT/basis.INDEX).read_bytes())
        for name in [basis.INDEX, *self.index["files"]]:
            (self.home/name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(basis.ROOT/name,self.home/name)
        self.seed = json.loads((self.home/"data/A01.json").read_bytes())
        self.record = self.index["periods"][0]
        self.policy = self.record["policy"]
        root = patch.object(basis,"ROOT",self.home)
        root.start()
        self.addCleanup(root.stop)

    def test_registered_fingerprints_and_legacy_identity(self):
        for row in self.index["periods"]:
            code = row["contract_id"]
            seed = json.loads((self.home/f"data/{code}.json").read_bytes())
            policy = service.sha(service.dump(seed)+service.sha((self.home/"payroll.py").read_bytes()))
            report = basis.assess(seed, policy)
            self.assertTrue(report["ok"])
            self.assertEqual(report["edition"], "SJ-202612-P27.1")
            self.assertEqual(len(report["fingerprints"]),11)
            for f in report["fingerprints"]:
                self.assertRegex(f["sha256"],"^[a-f0-9]{64}$")
            files = {f["source"]:f["sha256"] for f in report["fingerprints"] if f["kind"]=="내장 파일"}
            self.assertEqual(files.pop(report["edition"]),basis.INDEX_SHA256)
            self.assertEqual(len(files),4)
            for name, digest in files.items():
                self.assertEqual(sha256((self.home/name).read_bytes()).hexdigest(),digest)
            self.assertIn(seed["agreement"]["source_sha256"],[f["sha256"] for f in report["fingerprints"]])
            self.assertEqual(report["agreement"]["successor"],"미체결 가정")
            self.assertIn("미확인",report["agreement"]["review"])
            self.assertEqual(report["agreement"]["end"],"2026-08-31")

    def test_inclusive_month_ignores_outside_and_unrelated_records(self):
        row = self.record
        periods = [dict(row,start="2026-11-01",end="2026-11-30"), row,
                   dict(row,start="2027-01-01",end="2027-01-31"),self.index["periods"][1]]
        self.assertIs(basis.select_period(periods[::-1],self.seed),row)
        for key in ("org_id","contract_id","type","job","contract"):
            with self.subTest(field=key), self.assertRaisesRegex(basis.Hold,"적용할"):
                basis.select_period([dict(row,**{key:"다른 대상"})],self.seed)

    def test_month_start_end_and_middle_gaps(self):
        row = self.record
        for periods in [[dict(row,start="2026-12-02")],[dict(row,end="2026-12-30")],
                        [dict(row,end="2026-12-15"),dict(row,start="2026-12-17")], []]:
            with self.subTest(rows=len(periods)), self.assertRaisesRegex(basis.Hold,"없는|없습니다"):
                basis.select_period(periods,self.seed)

    def test_same_day_overlap_duplicate_and_split_month(self):
        r = self.record
        for periods in [[r,r],[dict(r,start="2026-12-16"),dict(r,end="2026-12-16")],
                        [dict(r,start="2026-12-31"),r]]:
            with self.assertRaisesRegex(basis.Hold,"중복"):
                basis.select_period(periods,self.seed)
        with self.assertRaisesRegex(basis.Hold,"월중"):
            basis.select_period([dict(r,end="2026-12-15"),dict(r,start="2026-12-16",rules="next")],self.seed)

    def test_invalid_effective_dates(self):
        for date in ("2026-12-32","20261201","2026-12-1",None,True,"2027-01-01"):
            with self.subTest(date=date), self.assertRaises(basis.Hold):
                basis.select_period([dict(self.record,start=date)],self.seed)

    def test_unreviewed_or_different_versions_and_scope_block(self):
        for key in ("review","coverage","rules","insurance","profile"):
            with self.subTest(field=key), self.assertRaises(basis.Hold):
                basis.select_period([dict(self.record,**{key:"PENDING"})],self.seed)

    def test_unknown_successor_and_missing_application_flags_block(self):
        for field in ("successor","actual_successor","initial_end","source_sha256"):
            index = deepcopy(self.index)
            index["agreement"][field]="REPLACED"
            with self.subTest(field=field), self.assertRaises(basis.Hold):
                basis._check_agreement(index,self.seed)
        for field in basis.AGREEMENT_FLAGS:
            seed=deepcopy(self.seed)
            seed["agreement"][field]=1
            self.assertFalse(basis.assess(seed,self.policy)["ok"])
        for key,value in (("renewal_basis","UNKNOWN"),("policy_month","2026-11")):
            seed = deepcopy(self.seed)
            seed["agreement"][key]=value
            self.assertFalse(basis.assess(seed,self.policy)["ok"])

    def test_unverified_files_never_reach_display(self):
        for name in (basis.INDEX,"payroll.py","docs/협약_노무대조.md","docs/보험_검토.md","data/A01.json"):
            path=self.home/name
            raw=path.read_bytes()
            try:
                path.write_bytes(raw+b"private-marker")
                result=basis.assess(self.seed,self.policy)
                self.assertFalse(result["ok"])
                self.assertIn("지문",result["reason"])
                self.assertEqual(result["fingerprints"],[])
                self.assertNotIn("private-marker",str(result))
                self.assertNotIn(str(self.home),str(result))
                path.unlink()
                self.assertFalse(basis.assess(self.seed,self.policy)["ok"])
            finally:
                path.write_bytes(raw)
            self.assertTrue(basis.assess(self.seed,self.policy)["ok"])

    def test_changed_runtime_contract_or_policy_does_not_match(self):
        self.assertFalse(basis.assess(self.seed,"0"*64)["ok"])
        for name in ("hire_date","profile","type","month","contract_id"):
            self.assertFalse(basis.assess(dict(self.seed,**{name:"unexpected"}),self.policy)["ok"])
        seed=deepcopy(self.seed)
        seed["wage"]["production_enabled"]=True
        self.assertFalse(basis.assess(seed,self.policy)["ok"])
        seed=deepcopy(self.seed)
        seed["agreement"]["bonus_month"]=12.0
        self.assertFalse(basis.assess(seed,self.policy)["ok"])

    def test_service_rechecks_real_gaps_overlaps_and_pending_coverage(self):
        # Use a separately pinned test fixture so each semantic guard is exercised.
        # No file in the installed distribution is modified.
        for reason, entries in (("없는 날짜",[dict(self.record,start="2026-12-02")]),
                                ("중복",[self.record,self.record]),
                                ("미확정",[dict(self.record,coverage="PENDING")])):
            index=dict(self.index,periods=entries+[self.index["periods"][1]])
            raw=json.dumps(index).encode()
            (self.home/basis.INDEX).write_bytes(raw)
            with patch.object(basis,"INDEX_SHA256",sha256(raw).hexdigest()):
                app=PilotFixture(self.home/"ledger")
                status=app.status("editor")
                a=status["profiles"]["A01"]
                self.assertIn(reason,a["basis"]["reason"])
                self.assertIsNone(a["preview"])
                self.assertTrue(status["profiles"]["C01"]["basis"]["ok"])
                with self.assertRaises(service.Problem) as caught:
                    app.change("editor","sample",dict(contract="A01",base=0,request="1"*32))
                self.assertEqual(caught.exception.status,412)
                self.assertEqual(app.status("editor")["count"],0)
