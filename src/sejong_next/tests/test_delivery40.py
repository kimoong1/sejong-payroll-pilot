"""P40. Local release provenance and clean-process startup on isolated fixtures only."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import app
import delivery
import evidence
import proofgen
if __package__:
    from . import test_evidence39 as base
    from . import test_http
else:
    import test_evidence39 as base
    import test_http

class DeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        files,ids=base.inputs()
        cls.record=base.build(files,ids,"P40")
        cls.bundle=proofgen.dossier(cls.record)

    def inspect_record(self,record):
        # A controlled mock of the bounded file reader, not a change to an installation.
        out=BytesIO()
        with ZipFile(out,"w") as z:
            z.writestr(evidence.PARTS[2],json.dumps(record))
        with patch.object(evidence,"EXPECTED","0"*64),patch.object(evidence,"read",return_value=out.getvalue()):
            return delivery.inspect()

    def test_report_summary_only_and_consistent(self):
        public=self.inspect_record(self.record)
        self.assertEqual(public,dict(stage="P40",status="verified",files=len(evidence.CORE),
                                    tests=self.record["testsPassed"],linked=52,pending=11))
        self.assertIn("delivery.py",evidence.CORE)
        self.assertEqual(len(evidence.CORE),len(set(evidence.CORE)))
        self.assertNotIn("files/",json.dumps(public))

    def test_development_tree_never_claims_verified(self):
        with patch.object(evidence,"EXPECTED",""),patch.object(evidence,"read") as reader:
            self.assertEqual(delivery.inspect(),dict(stage="P40",status="source"))
            self.assertTrue(delivery.ready())
            self.assertFalse(delivery.ready(True))
            reader.assert_not_called()

    def test_pinned_release_requires_matching_evidence(self):
        if not evidence.EXPECTED:
            self.assertFalse(delivery.ready(True))
            return
        self.assertTrue(delivery.ready(True))
        status=delivery.inspect()
        self.assertGreater(status["tests"],419)
        self.assertEqual(status["linked"],52)
        self.assertEqual(status["files"],len(evidence.CORE))
        self.assertEqual(status["pending"],11)

    def test_declared_stage_and_institutional_decision(self):
        for key,value in [("stage","P39"),("schema","other"),("officialApproval",True),
                          ("officialApproval",0),("decision","승인"),("pendingReviews",10),
                          ("testsPassed",True),("testsPassed",0),("linkedRows",19),
                          ("linkedTests",53),("testListSHA256","unknown")]:
            with self.subTest(field=key):
                self.assertEqual(self.inspect_record({**self.record,key:value}),delivery.UNAVAILABLE)

    def test_no_control_gaps_duplicates_or_automatic_approval(self):
        for mode in range(7):
            record=deepcopy(self.record)
            rows=record["controls"]
            if mode==0:rows.pop()
            if mode==1:rows[1]=rows[0]
            if mode==2:rows[-1]["tests"]=rows[0]["tests"]
            if mode==3:rows[-1]["status"]="연결 시험 통과"
            if mode==4:rows[0]["tests"]=[]
            if mode==5:rows[1]["remaining"]=" "
            if mode==6:rows[0]["tests"]*=2
            self.assertEqual(self.inspect_record(record),delivery.UNAVAILABLE)

    def test_missing_files_and_dangling_references_rejected(self):
        for key in ("delivery.py","app.py","web/ui.js","tests/test_evidence39.py"):
            record=deepcopy(self.record)
            del record["files"][key]
            self.assertEqual(self.inspect_record(record),delivery.UNAVAILABLE)
        record=deepcopy(self.record)
        record["files"]["web/ui.js"]="x"*64
        self.assertEqual(self.inspect_record(record),delivery.UNAVAILABLE)

    def test_unavailable_is_anonymous_and_never_reuses_prior_success(self):
        with patch.object(evidence,"EXPECTED","0"*64),patch.object(evidence,"read",side_effect=[
                self.bundle,evidence.Unavailable("fixture-private-name"),b"broken"]):
            self.assertEqual(delivery.inspect()["status"],"verified")
            self.assertEqual(delivery.inspect(),{"stage":"P40","status":"unavailable"})
            self.assertFalse(delivery.ready(True))

    def test_required_release_stops_before_creating_ledger(self):
        # Standalone copy containing program files only. No evidence, no key and no DB.
        with TemporaryDirectory() as temp:
            root=Path(temp)
            for name in (*evidence.CORE,"evidence.py"):
                path=root/name
                path.parent.mkdir(exist_ok=True,parents=True)
                path.write_bytes((app.BASE/name).read_bytes())
            folder=root/"isolated"/"instance"
            result=subprocess.run([sys.executable,"-I","-B","-X","utf8",str(root/"app.py"),
                                   "--desktop","--require-release","--data",str(folder)],
                                  capture_output=True,input=b"STOP\n",timeout=20,cwd=root,
                                  creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            self.assertNotEqual(result.returncode,0)
            self.assertEqual(json.loads(result.stdout),{"release":"unavailable"})
            self.assertFalse(result.stderr)
            self.assertFalse(folder.parent.exists())

class DeliveryHTTP(unittest.TestCase):
    setUp=test_http.TestHTTP.setUp
    call=test_http.TestHTTP.call
    login=test_http.TestHTTP.login
    status=test_http.TestHTTP.status

    def test_no_release_state_before_authentication(self):
        with patch.object(delivery,"inspect") as inspector:
            self.call("/api/status",status=401)
            inspector.assert_not_called()

    def test_both_roles_share_release_only_no_ledger_mutation(self):
        editor=self.login()
        approver=self.login("approver")
        before=self.status(editor)
        view=self.status(approver)
        after=self.status(editor)
        self.assertEqual(before,after)
        self.assertEqual(before["release"],view["release"])
        self.assertEqual(view["release"],delivery.inspect())
        self.assertFalse(view["closing"]["realPay"])

    def test_release_info_does_not_grant_download_or_write_rights(self):
        editor=self.login()
        self.call("evidence",editor,status=403)
        approver=self.login("approver")
        self.call("evidence",approver,{"release":{"status":"verified"}},status=400)
        with patch.object(evidence,"EXPECTED","1"*64):
            self.assertEqual(self.status(approver)["release"],delivery.UNAVAILABLE)
            self.call("evidence",approver,status=503)
        self.assertEqual(self.status(editor)["school"]["totals"]["total"],0)
