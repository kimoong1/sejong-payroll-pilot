"""P39. Test the evidence builder and the local, authenticated download with synthetic fixtures."""
import csv
from copy import deepcopy
import io
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import access,app,evidence,proofgen,recovery,service
if __package__:
    from . import test_http
else:
    import test_http

ROOT=Path(__file__).resolve().parents[1]
MARKER="synthetic-unrelated-field-39"

def hashes(files):
    return {k:evidence.sha(v) for k,v in files.items()}

def inputs():
    raw={k:(ROOT/k).read_bytes() for k in proofgen.TEMPLATES}
    _,mapping=proofgen.templates(raw)
    paths=set(evidence.CORE)|{"proofgen.py","docs/N2SF_검토.md","docs/증빙안내.md"}
    tests=set()
    for _,_,ids,files in mapping.values():
        paths.update(proofgen.refs(files))
        tests.update(proofgen.refs(ids))
    paths.update("tests/"+t.split(".")[0]+".py" for t in tests)
    raw.update({k:(ROOT/k).read_bytes() for k in paths})
    raw["unused.txt"]=MARKER.encode()
    return raw,tests

def listing(files,ids):
    cases=[t.split(".")[-1]+" ("+t+") ... ok" for t in sorted(ids)]
    return "\n".join([f"배포 파일 {len(files)}개 SHA-256 대조 완료",*cases,"-"*70,
                      f"Ran {len(cases)} tests in 2.000s","","OK","","시험 결과 정상",""])

def build(files,ids,stage="P39"):
    return proofgen.make_report(files,hashes(files),listing(files,ids),stage,"2026-12-19")

class TestEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files,cls.ids=inputs()
        cls.report=build(cls.files,cls.ids)
        cls.bundle=proofgen.dossier(cls.report)

    def test_manifest_binding(self):
        self.assertGreaterEqual(len(self.ids),45)
        refs=self.report["files"]
        self.assertTrue(set(evidence.CORE)<=set(refs))
        self.assertNotIn("unused.txt",refs)
        for path,digest in refs.items():
            self.assertEqual(digest,evidence.sha((ROOT/path).read_bytes()))
        bad=hashes(self.files)
        bad["app.py"]="0"*64
        with self.assertRaises(ValueError):
            proofgen.make_report(self.files,bad,listing(self.files,self.ids),"P39","2026-12-19")

    def test_export_inventory(self):
        with ZipFile(io.BytesIO(self.bundle)) as z:
            self.assertEqual(tuple(z.namelist()),evidence.PARTS)
            self.assertIsNone(z.testzip())
            self.assertFalse(z.comment)
            for item in z.infolist():
                self.assertFalse(item.comment or item.extra)
                self.assertEqual(item.date_time,(2000,1,1,0,0,0))
                text=z.read(item).decode('utf-8-sig')
                self.assertNotIn(MARKER,text)
                self.assertNotRegex(text,r'(?i)(?:[a-z]:\\|file:/|https?://|\\users\\|\.sqlite3|integrity\.key|docprops|lastModifiedBy|<script|<form|<iframe)')
            self.assertEqual(z.read('SHA256.txt').decode(),''.join(evidence.sha(z.read(n))+"  "+n+"\n" for n in evidence.PARTS[:3]))
            self.assertEqual(json.loads(z.read(evidence.PARTS[2])),self.report)

    def test_reports_only_mapped_results_and_preserves_decisions(self):
        report=build(self.files,self.ids|{"test_extra.Example.test_unrelated"})
        self.assertEqual(report["testsPassed"],len(self.ids)+1)
        self.assertEqual(report["linkedTests"],len(self.ids))
        self.assertNotIn("test_unrelated",json.dumps(report))
        self.assertEqual(report["linkedRows"],20)
        self.assertFalse(report["officialApproval"])
        self.assertEqual(len(report["controls"]),31)
        for i,r in enumerate(report["controls"]):
            self.assertEqual(r["id"],(proofgen.DEMO+proofgen.GATES)[i])
            self.assertTrue(r["remaining"] and r["scope"])
            self.assertTrue(set(r["files"])<=set(report["files"]))
            if i<20:
                self.assertEqual(r["original"],"미점검")
                self.assertTrue(r["tests"] and set(r["tests"])<=self.ids)
            else:
                self.assertEqual((r["original"],r["tests"],r["status"]),("심사 전",[],"기관 심사 전"))

    def test_active_content_rejected_or_escaped(self):
        report=deepcopy(self.report)
        report["controls"][0]["topic"]="<script>test</script>"
        self.assertNotIn("<script>",proofgen.page(report))
        self.assertIn("&lt;script&gt;",proofgen.page(report))
        for topic in [" =1+2","+1","-1","@A1","A\n=9","\tq"]:
            report["controls"][0]["topic"]=topic
            with self.assertRaises(ValueError):
                proofgen.sheet(report)

    def test_csv_corresponds_to_json_and_html(self):
        rows=list(csv.reader(io.StringIO(proofgen.sheet(self.report).decode("utf-8-sig"))))
        self.assertEqual(len(rows),32)
        html=proofgen.page(self.report)
        self.assertFalse(set(re.findall('href="#([^"]+)"',html))-set(re.findall('id="([^"]+)"',html)))
        for row,ref in zip(rows[1:],self.report["controls"]):
            self.assertEqual(len(row),15)
            self.assertEqual(row[2],ref["id"])
            self.assertIn(ref["topic"],html)
            self.assertEqual(row[12].splitlines(),ref["tests"])
            self.assertEqual(row[13].splitlines(),ref["files"])
            self.assertEqual(row[14].splitlines(),[self.report["files"][k] for k in ref["files"]])

    def test_missing_test_or_file_rejected(self):
        with self.assertRaises(ValueError):
            build(self.files,self.ids-{min(self.ids)})
        files=self.files.copy()
        del files["tests/test_evidence39.py"]
        with self.assertRaises(ValueError):
            build(files,self.ids)

    def test_changed_source_or_personalized_review_rejected(self):
        for path in proofgen.TEMPLATES:
            files=self.files.copy()
            files[path]=files[path]+MARKER.encode()
            with self.assertRaises(ValueError):
                build(files,self.ids)

    def test_skips_duplicates_incomplete_output_and_untrusted_log_text_rejected(self):
        log=listing(self.files,self.ids)
        first=log.splitlines()[1]
        for edited in (log.replace(" ... ok"," ... skipped",1),log.replace(" ... ok"," ... FAIL",1),
                       log.replace(first,first+"\n"+first),log.replace("Ran ","Ran 99"),
                       log.replace("OK",""),log[:-5],MARKER+"\n"+log,log+MARKER):
            with self.assertRaises(ValueError):
                proofgen.accepted(edited,len(self.files))

    def test_reproducible_and_version_specific(self):
        self.assertEqual(self.bundle,proofgen.dossier(build(self.files,self.ids)))
        self.assertNotEqual(self.bundle,proofgen.dossier(build(self.files,self.ids,"P40")))
        with self.assertRaises(ValueError):
            build(self.files,self.ids,"P39/<user>")

    def test_bundled_pin_or_unreleased_tree(self):
        if evidence.EXPECTED:
            data=evidence.read()
            with ZipFile(io.BytesIO(data)) as z:
                doc=json.loads(z.read(evidence.PARTS[2]))
                self.assertEqual(doc["linkedTests"],len(self.ids))
                self.assertTrue(doc["testsPassed"]>=len(self.ids))
                self.assertEqual(doc["files"],self.report["files"])
            self.assertEqual(evidence.sha(data),evidence.EXPECTED)
        else:
            with self.assertRaises(evidence.Unavailable):
                evidence.read()

    def test_unavailable_when_zip_or_underlying_web_changed(self):
        with TemporaryDirectory() as tmp,patch.object(evidence,'ROOT',Path(tmp)),patch.object(evidence,'EXPECTED',evidence.sha(self.bundle)):
            root=Path(tmp)
            for f in evidence.CORE:
                (root/f).parent.mkdir(parents=True,exist_ok=True)
                (root/f).write_bytes(self.files[f])
            for data in (None,b'',self.bundle+b'!',b'y'*(1024*1024+1)):
                if data is not None:
                    (root/evidence.NAME).write_bytes(data)
                with self.assertRaises(evidence.Unavailable):
                    evidence.read()
            (root/evidence.NAME).write_bytes(self.bundle)
            self.assertEqual(evidence.read(),self.bundle)
            (root/'web/ui.js').write_text(MARKER,'utf8')
            with self.assertRaises(evidence.Unavailable):
                evidence.read()

class TestEvidenceAccess(unittest.TestCase):
    setUp=test_http.TestHTTP.setUp
    call=test_http.TestHTTP.call
    login=test_http.TestHTTP.login
    status=test_http.TestHTTP.status

    def test_denies_guest_editor_and_arbitrary_data(self):
        ed=self.login("editor")
        ap=self.login("approver")
        with patch.object(evidence,"read",side_effect=AssertionError("unexpected file read")) as reader:
            self.call("/api/evidence",ap,status=404)
            self.call("evidence",status=401)
            self.call("evidence",ed,status=403)
            self.call("evidence",ap,{"org":"S01"},status=403)
            self.call("evidence",ap,{"path":MARKER},status=400)
            self.call("evidence",ap,headers={"X-CSRF-Token":None},status=403)
            self.call("evidence",ap,headers={"Origin":None},status=403)
            reader.assert_not_called()

    def test_expired_and_logged_out_session_cannot_export(self):
        ap=self.login("approver")
        self.call("logout",ap)
        self.call("evidence",ap,status=401)
        ap=self.login("approver")
        with self.server.guard:
            for row in self.server.sessions.values():
                row[2]-=app.TTL+1
        self.call("evidence",ap,status=401)

    def test_direct_role_checks_precede_read(self):
        with patch.object(evidence,"read") as reader:
            for actor in ["approver",access.GRANTS["editor"],access.Principal("U02","approver","S02")]:
                with self.assertRaises(service.Problem) as result:
                    self.server.store.evidence(actor,{})
                self.assertEqual(result.exception.status,403)
            reader.assert_not_called()

    def test_read_only_post_and_valid_headers(self):
        ap=self.login("approver")
        before=self.status(ap)
        sample=b"PK\x03\x04synthetic"
        with patch.object(evidence,"read",return_value=sample):
            data,info,_=self.call("evidence",ap)
        self.assertEqual(data,sample)
        self.assertEqual(info.get_content_type(),"application/zip")
        self.assertEqual(info["Content-Disposition"],'attachment; filename="N2SF-review.zip"')
        self.assertEqual(before,self.status(ap))

    def test_integrity_error_no_attachment_or_raw_path(self):
        ap=self.login("approver")
        with patch.object(evidence,"read",side_effect=evidence.Unavailable(MARKER)):
            msg=self.call("evidence",ap,status=503)[0]["error"]
        self.assertNotIn(MARKER,msg)
        self.assertIn("검토 증빙",msg)

    def test_checkpoint_loss_stops_release_even_for_static_report(self):
        ap=self.login("approver")
        reference=recovery.location(self.server.store.home)
        moved=reference.with_name("fixture")
        reference.rename(moved)
        try:
            with patch.object(evidence,"read") as reader:
                info=self.call("evidence",ap,status=503)[0]
                self.assertIn("복구 기준",info["error"])
                reader.assert_not_called()
        finally:
            moved.rename(reference)
