"""로컬 HTTP 인수시험. 가상 서식, 임시 원장, 임의 포트만 사용한다."""
import base64
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from io import BytesIO
import json
import secrets
import tempfile
import threading
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

import app
import service


def payload(contract="A01", base=0, **fields):
    return dict(contract=contract, base=base, request=secrets.token_hex(16), **fields)


def encoded(data):
    return base64.b64encode(data).decode("ascii")


def edit_cells(workbook, **values):
    """발행받은 가상 서식의 지정 셀만 바꾼다. 서버 키나 내부 계산 함수를 사용하지 않는다."""
    out = BytesIO()
    with ZipFile(BytesIO(workbook)) as src, ZipFile(out, "w", ZIP_DEFLATED) as dst:
        for part in src.namelist():
            data = src.read(part)
            if part == "xl/worksheets/sheet1.xml":
                sheet = ET.fromstring(data)
                ns = sheet.tag.split("}")[0] + "}"
                for address, value in values.items():
                    cell = sheet.find(f".//{{*}}c[@r='{address}']")
                    if cell is None:
                        raise AssertionError(f"시험 대상 셀 누락 {address}")
                    del cell[:]
                    if isinstance(value, str):
                        cell.set("t", "inlineStr")
                        ET.SubElement(ET.SubElement(cell, ns+"is"), ns+"t").text = value
                    else:
                        cell.set("t", "n")
                        ET.SubElement(cell, ns+"v").text = str(value)
                data = ET.tostring(sheet, encoding="utf-8")
            dst.writestr(part, data)
    return out.getvalue()


class TestHTTP(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.server = app.LocalServer(service.Service(directory.name), port=0)
        self.addCleanup(self.server.server_close)
        worker = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def call(self, op, session=None, data=None, *, status=200, headers=None, raw=None):
        method = "GET" if op.startswith("/") else "POST"
        path = op if method == "GET" else "/api/" + op
        fields = {}
        if session:
            fields["Cookie"] = session["cookie"]
        if method == "POST":
            fields.update({"Content-Type": "application/json", "Origin": self.server.url})
            if session:
                fields["X-CSRF-Token"] = session["csrf"]
            if raw is None:
                raw = json.dumps({} if data is None else data).encode("utf-8")
        for k, v in (headers or {}).items():
            if v is None:
                fields.pop(k, None)
            else:
                fields[k] = v
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=12)
        try:
            conn.request(method, path, body=raw, headers=fields)
            response = conn.getresponse()
            body = response.read()
            info = response.headers
            self.assertIn(response.status, status if isinstance(status, tuple) else (status,), op)
            self.assertEqual(int(info["Content-Length"]), len(body))
            self.assertEqual(info["Cache-Control"], "no-store")
            self.assertEqual(info["X-Content-Type-Options"], "nosniff")
            self.assertIsNone(info.get("Access-Control-Allow-Origin"))
            if info.get_content_type() == "application/json":
                body = json.loads(body)
            if response.status >= 400:
                self.assertEqual(set(body), {"error"})
                self.assertTrue(body["error"])
                self.assertIsNone(info.get("Content-Disposition"))
            return body, info, response.status
        finally:
            conn.close()

    def login(self, role="editor", previous=None):
        body, info, _ = self.call("login", previous, {"role":role, "pin":self.server.pins[role]})
        self.assertEqual(set(body), {"csrf"})
        cookie = SimpleCookie(info["Set-Cookie"])[app.COOKIE]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"].lower(), "strict")
        self.assertEqual(cookie["path"], "/")
        self.assertTrue(cookie.value and body["csrf"] and cookie.value != body["csrf"])
        return {"cookie": app.COOKIE+"="+cookie.value, "csrf": body["csrf"]}

    def status(self, session):
        result = self.call("/api/status", session)[0]
        self.assertTrue(result["integrity"])
        self.assertTrue(result["csrf"] == session["csrf"])
        return result

    def close_request(self, approver, data):
        rows = self.status(approver)["closing"]["rows"]
        row = next(x for x in rows if x["contract"] == data["contract"])
        self.assertTrue(row["canClose"] and row["snapshot"])
        return dict(data, cursor=data.get("cursor", row["cursor"]), closingSnapshot=row["snapshot"])

    def download(self, op, session, **params):
        data, info, _ = self.call(op, session, params)
        self.assertEqual(info.get_content_type(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertEqual(info["Content-Disposition"], f'attachment; filename="{op}.xlsx"')
        with ZipFile(BytesIO(data)) as workbook:
            self.assertIsNone(workbook.testzip())
            self.assertIn("xl/workbook.xml", workbook.namelist())
            if op == "report":
                sheets = ET.fromstring(workbook.read("xl/workbook.xml")).findall("./{*}sheets/{*}sheet")
                self.assertEqual(len(sheets), 7)
                self.assertEqual(sheets[5].get("name"), "적용근거")
                self.assertIn("xl/worksheets/sheet6.xml", workbook.namelist())
                self.assertEqual(sheets[6].get("name"), "정정대조")
                self.assertIn("xl/worksheets/sheet7.xml", workbook.namelist())
        return data

    def test_loopback_host_and_headers(self):
        self.assertEqual(self.server.server_address, ("127.0.0.1", self.server.server_port))
        self.assertGreater(self.server.server_port, 0)
        self.call("/api/status", headers={"Host": "other.invalid"}, status=403)
        self.call("login", headers={"Host": "other.invalid"}, status=403)
        self.call("/data/A01.json", status=404)
        self.call("/instance/integrity.key", status=404)
        logo, info, _ = self.call("/sejong.png")
        self.assertTrue(logo.startswith(b"\x89PNG"))
        self.assertEqual(info["X-Frame-Options"], "DENY")
        self.assertEqual(info["Referrer-Policy"], "no-referrer")
        self.assertEqual(info["Cross-Origin-Resource-Policy"], "same-origin")
        for clause in ("default-src 'none'", "connect-src 'self'", "frame-ancestors 'none'"):
            self.assertIn(clause, info["Content-Security-Policy"])

    def test_guest_and_pin_cooldown(self):
        self.call("/api/status", status=401)
        for op in ("sample", "upload", "approve", "close", "report", "edit", "attendance", "allowance",
                   "withdraw", "reject"):
            self.call(op, status=401)
        self.assertTrue(self.server.pins["editor"] != self.server.pins["approver"])
        for _ in range(5):
            body, info, _ = self.call("login", data={"role":"editor", "pin":self.server.pins["approver"]}, status=401)
            self.assertIsNone(info.get("Set-Cookie"))
            self.assertFalse(any(pin in body["error"] for pin in self.server.pins.values()))
        self.call("login", data={"role":"editor", "pin":self.server.pins["editor"]}, status=429)
        self.assertFalse(self.server.sessions)

    def test_session_rotation_expiry_logout(self):
        first = self.login()
        second = self.login("approver", first)
        self.assertTrue(first["cookie"] != second["cookie"] and first["csrf"] != second["csrf"])
        self.call("/api/status", first, status=401)
        self.assertEqual(self.status(second)["role"], "approver")
        other = self.login()
        self.assertEqual(app.TTL, 900)
        # 실제 시간 경과를 기다리지 않고 임시 서버의 마지막 사용 시각만 이동한다.
        with self.server.guard:
            self.server.sessions[second["cookie"].split("=", 1)[1]][2] -= app.TTL + 1
        self.call("/api/status", second, status=401)
        self.call("approve", second, payload(id=1), status=401)
        self.assertEqual(self.status(other)["role"], "editor")
        _, info, _ = self.call("logout", other)
        self.assertEqual(SimpleCookie(info["Set-Cookie"])[app.COOKIE]["max-age"], "0")
        self.call("/api/status", other, status=401)
        self.call("sample", other, payload(), status=401)

    def test_origin_and_csrf(self):
        self.call("login", headers={"Origin": None}, status=403)
        editor = self.login()
        other = self.login("approver")
        request = payload()
        for field, value in (("Origin", None), ("Origin", "null"), ("Origin", "http://other.invalid"),
                             ("X-CSRF-Token", None), ("X-CSRF-Token", other["csrf"])):
            with self.subTest(field=field):
                self.call("sample", editor, request, headers={field:value}, status=403)
        self.assertEqual(self.status(editor)["history"], [])
        self.call("sample", editor, request)
        self.assertEqual(len(self.status(editor)["history"]), 1)

    def test_body_limits_and_redaction(self):
        self.assertEqual(app.MAX_BODY, 6_000_000)
        self.call("login", headers={"Content-Type":"text/plain"}, status=415)
        self.call("login", raw=b"", status=413)
        self.call("login", raw=b" " * 1024, status=413)
        self.call("login", data=[], status=400)
        # 검사할 길이만 알린다. 정상 한도를 초과한 본문 전송은 필요 없다.
        self.call("upload", raw=b"", headers={"Content-Length":str(app.MAX_BODY+1)}, status=413)
        self.call("upload", raw=b"", headers={"Content-Length":str(app.MAX_BODY)}, status=401)
        editor = self.login()
        marker = "SYNTHETIC-REDACT-ME"
        bad = self.call("upload", editor, raw=("{"+marker).encode(), status=400)[0]
        bad_contract = self.call("sample", editor, payload(marker), status=422)[0]
        final = self.status(editor)
        self.assertNotIn(marker, json.dumps([bad, bad_contract, final], ensure_ascii=False))
        self.assertEqual(final["history"], [])
        self.assertTrue(any(item["action"] == "요청 차단" for item in final["events"]))

    def test_file_size_and_wrong_pair(self):
        editor = self.login()
        self.assertEqual(service.LIMIT, 2 * 1024 * 1024)
        attendance = self.download("attendance", editor, contract="A01")
        allowance = self.download("allowance", editor, contract="C01")
        wrong_pair = payload(attendance=encoded(attendance), allowance=encoded(allowance))
        self.call("upload", editor, wrong_pair, status=422)
        for n in (service.LIMIT+1, service.LIMIT+3):
            over = payload(attendance=encoded(bytes(n)), allowance=encoded(allowance))
            self.call("upload", editor, over, status=(413, 422))
        self.assertFalse(self.status(editor)["history"])
        kitchen = self.download("attendance", editor, contract="C01")
        pair = payload("C01", attendance=encoded(kitchen), allowance=encoded(allowance))
        item = self.call("upload", editor, pair)[0]["id"]
        record = self.status(editor)["history"][0]
        self.assertEqual((record["id"], record["contract"], record["eligible"]), (item, "C01", True))
        self.assertEqual(record["result"]["total"], 3329210)
        self.call("report", editor, {"id":item, "contract":"A01"}, status=404)
        self.download("report", editor, id=item, contract="C01")

    def test_role_and_request_replay(self):
        editor = self.login()
        approver = self.login("approver")
        req = payload()
        self.call("sample", approver, req, status=403)
        batch = self.call("sample", editor, req)[0]["id"]
        self.assertEqual(self.call("sample", editor, req)[0]["id"], batch)
        self.call("sample", editor, dict(req, contract="C01"), status=409)
        self.assertEqual(len(self.status(approver)["history"]), 1)
        self.call("approve", editor, payload(id=batch), status=403)
        self.call("close", editor, payload(id=batch), status=403)
        self.call("edit", editor, payload(), status=409)
        self.assertEqual(self.status(approver)["profiles"]["A01"]["revision"], 0)
        approve = payload(id=batch)
        self.call("approve", approver, approve)
        self.call("approve", approver, approve)
        self.call("edit", approver, payload(base=1), status=403)
        self.assertEqual(self.status(editor)["profiles"]["A01"]["revision"], 1)
        self.download("report", approver, contract="A01", id=batch)

    def test_concurrent_approval_and_close(self):
        editor = self.login()
        approver = self.login("approver")
        batch = self.call("sample", editor, payload())[0]["id"]
        barrier = threading.Barrier(2, timeout=8)

        def approve(_):
            request = payload(id=batch)
            barrier.wait()
            return self.call("approve", approver, request, status=(200, 412))[2]

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(approve, range(2))), [200, 412])
        before = self.status(editor)
        self.assertEqual(before["profiles"]["A01"]["revision"], 1)
        self.assertEqual(sum(e["action"] == "검산 승인" for e in before["events"]), 1)
        self.call("close", approver, self.close_request(approver, payload(base=1, id=batch)))
        self.call("edit", editor, payload(base=1), status=409)
        self.call("approve", approver, payload(base=1, id=batch), status=409)
        after = self.status(editor)
        self.assertTrue(after["profiles"]["A01"]["closed"])
        self.assertFalse(after["profiles"]["C01"]["closed"])
        self.assertEqual(before["history"], after["history"])
        self.download("report", editor, contract="A01", id=batch)

    def first_approval(self):
        editor = self.login()
        approver = self.login("approver")
        batch = self.call("sample", editor, payload())[0]["id"]
        self.call("approve", approver, payload(id=batch))
        return editor, approver, batch

    def test_weekly_endpoints_require_role_exact_revision_and_origin(self):
        editor,approver,bid=self.first_approval()
        q=dict(contract="A01",id=bid,revision=1)
        self.call("/weekly.py",editor,status=404)
        self.call("/api/weekly",editor,status=404)
        for op in ("weekly","weekly-export"):
            self.call(op,None,q,status=401)
            self.call(op,editor,q,headers={"Origin":"https://other.invalid"},status=403)
            self.call(op,editor,q,headers={"X-CSRF-Token":None},status=403)
            for params in (dict(revision=0),dict(contract="C01")):
                self.call(op,editor,dict(q,**params),status=409)
            for params in (dict(restLabel="유급 가정"),dict(id=True),dict(monthMinutes=1),dict(weekly={})):
                self.call(op,approver,dict(q,**params),status=422)
        before=self.status(editor)
        data=self.call("weekly",editor,q)[0]
        self.assertEqual(data,self.call("weekly",approver,q)[0])
        self.assertTrue(data["readOnly"])
        self.assertEqual(len(data["weeks"]),5)
        self.assertEqual(data["weeks"][3]["holidayPremium"],79825)
        self.assertEqual(self.status(editor),before)
        self.call("close",approver,payload(base=1,id=bid,weekly=data),status=422)
        self.assertEqual(self.status(editor)["history"],before["history"])

    def test_weekly_original_persists_and_report_is_not_an_input(self):
        editor,approver=self.login(),self.login("approver")
        bid=self.call("sample",editor,payload("C01"))[0]["id"]
        q=dict(contract="C01",id=bid,revision=0)
        draft=self.call("weekly",editor,q)[0]
        self.call("approve",approver,payload("C01",id=bid))
        self.call("weekly-export",approver,q,status=409)
        q["revision"]=1
        before=self.status(editor)
        data=self.download("weekly-export",editor,**q)
        with ZipFile(BytesIO(data)) as book:
            xml=ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
            cells={c.get("r"):c for c in xml.findall(".//{*}c")}
            self.assertEqual([int(cells[f"D{n}"].findtext("{*}v")) for n in range(13,20)],
                             [10590,660,90,600,120,260710,81260])
            self.assertEqual([int(cells[k].findtext("{*}v")) for k in ("C6","D6")],[2250,1800])
        issued=self.status(approver)
        self.assertEqual(issued["count"],before["count"]+1)
        self.assertEqual(issued["events"][0]["action"],"주간 근태표 발행")
        self.call("correct",editor,payload("C01",1,workbook=encoded(data),reason="시간 정정"),status=422)
        self.call("upload",editor,payload("A01",attendance=encoded(data),allowance=encoded(data)),status=422)
        self.assertEqual(before["history"],self.status(editor)["history"])
        self.call("close",approver,self.close_request(approver, payload("C01",1,id=bid)))
        self.assertEqual(self.call("weekly",approver,q)[0],dict(draft,revision=1))

    def test_weekly_cross_checks_engine_basis_and_allocation(self):
        editor,approver,bid=self.first_approval()
        q=dict(contract="A01",id=bid,revision=1)
        for obj,key in ((service,"WEEKLY_HASH"),(service,"SETTLEMENT_HASH"),(service.basis,"INDEX_SHA256")):
            with patch.object(obj,key,"0"*64):
                profile=self.status(editor)["profiles"]["A01"]
                self.assertFalse(profile["weeklyReady"])
                self.call("weekly",editor,q,status=412)
                self.call("weekly-export",approver,q,status=412)
                self.download("report",editor,contract="A01",id=bid)
        self.assertFalse(any(e["action"]=="주간 근태표 발행" for e in self.status(editor)["events"]))
        self.assertTrue(self.status(editor)["profiles"]["A01"]["weeklyReady"])

    def test_leave_session_origin_and_exact_request(self):
        editor=self.login()
        q=dict(contract="A01")
        self.call("/leave.py",editor,status=404)
        self.call("/api/leave",editor,status=404)
        for op in ("leave","leave-export"):
            self.call(op,None,q,status=401)
            self.call(op,editor,q,headers={"Origin":"https://other.invalid"},status=403)
            self.call(op,editor,q,headers={"X-CSRF-Token":None},status=403)
            for extra in (dict(id=1),dict(revision=1),dict(amount=0),dict(autoPay=True),dict(cases=[])):
                self.call(op,editor,dict(q,**extra),status=422)
        baseline=self.status(editor)
        result=self.call("leave",editor,q)[0]
        self.assertEqual(self.status(editor),baseline)
        self.assertEqual(result["counts"],dict(PAID=3,UNPAID=2,REVIEW=3))
        self.assertIs(result["autoPay"],False)
        self.assertTrue(all(case["amount"] is None and case["autoPay"] is False for case in result["cases"]))
        self.assertEqual(self.call("leave",self.login("approver"),q)[0],result)

    def test_leave_report_cannot_become_attendance_or_payroll(self):
        editor,approver,bid=self.first_approval()
        before=self.status(editor)
        q=dict(contract="C01")
        data=self.download("leave-export",approver,**q)
        with ZipFile(BytesIO(data)) as book:
            xml=ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
            cells={c.get("r"):c for c in xml.findall(".//{*}c")}
            self.assertEqual([int(cells[f"D{n}"].findtext("{*}v")) for n in range(6,10)],[2,3,3,8])
            self.assertEqual(cells["E13"].findtext("{*}is/{*}t"),"미정")
        issued=self.status(editor)
        self.assertEqual(issued["count"],before["count"]+1)
        self.assertEqual(issued["events"][0]["action"],"근태 사례표 발행")
        self.call("upload",editor,payload("C01",attendance=encoded(data),allowance=encoded(data)),status=422)
        self.call("correct",editor,payload("A01",1,workbook=encoded(data),reason="시간 정정"),status=422)
        self.call("close",approver,payload("A01",1,id=bid,autoPay=True),status=422)
        self.call("sample",editor,payload("C01",leaveCase="ABSENCE-MISSING"),status=422)
        self.assertEqual(before["history"],self.status(editor)["history"])
        self.assertEqual(before["profiles"],self.status(editor)["profiles"])

    def test_leave_invalid_classification_or_fingerprint_stops_both_routes(self):
        editor=self.login()
        q=dict(contract="A01")
        result=self.call("leave",editor,q)[0]
        result["cases"][2]["amount"]=0
        for change in (patch.object(service,"LEAVE_HASH","0"*64),
                       patch.object(service.leave,"analyze",return_value=result),
                       patch.object(service.basis,"INDEX_SHA256","0"*64)):
            with change:
                self.call("leave",editor,q,status=412)
                self.call("leave-export",editor,q,status=412)
        self.assertFalse(any(e["action"]=="근태 사례표 발행" for e in self.status(editor)["events"]))
        self.assertIsNone(self.call("leave",editor,q)[0]["cases"][2]["amount"])

    def test_settlement_is_authenticated_and_read_only(self):
        editor,approver,bid=self.first_approval()
        q=dict(contract="A01",id=bid,revision=1)
        self.call("/settlement.py",editor,status=404)
        self.call("/api/settlement",editor,status=404)
        for op in ("settlement","settlement-export"):
            self.call(op,None,q,status=401)
            self.call(op,editor,q,headers={"Origin":"https://other.invalid"},status=403)
            self.call(op,editor,q,headers={"X-CSRF-Token":None},status=403)
            self.call(op,editor,dict(q,paymentDate="2026-12-17"),status=422)
            self.call(op,editor,dict(q,revision=0),status=409)
        before=self.status(editor)
        report=self.call("settlement",editor,q)[0]
        self.assertEqual(report,self.call("settlement",approver,q)[0])
        self.assertEqual([report[x] for x in ("total","review","paymentDate")],[3274607,226171,None])
        self.assertEqual(self.status(editor),before)
        self.call("close",approver,payload(base=1,id=bid,settlement=report),status=422)
        self.call("sample",editor,payload("C01",reportedPaid=226171),status=422)
        self.assertEqual(self.status(editor)["profiles"],before["profiles"])

    def test_settlement_sheet_is_bound_to_selected_revision_and_never_input(self):
        editor,approver=self.login(),self.login("approver")
        bid=self.call("sample",editor,payload("C01"))[0]["id"]
        q=dict(contract="C01",id=bid,revision=0)
        view=self.call("settlement",editor,q)[0]
        self.call("approve",approver,payload("C01",id=bid))
        self.call("settlement-export",approver,q,status=409)
        q.update(revision=1)
        initial=self.status(approver)
        workbook=self.download("settlement-export",editor,**q)
        with ZipFile(BytesIO(workbook)) as book:
            cells={c.get("r"):c for c in ET.fromstring(book.read("xl/worksheets/sheet1.xml")).findall(".//{*}c")}
            self.assertEqual([int(cells["D"+str(n)].findtext("{*}v")) for n in range(6,13)],
                             [3068500,30473,0,230237,3329210,230237,0])
        issued=self.status(approver)
        self.assertEqual(issued["count"],initial["count"]+1)
        self.assertEqual(issued["events"][0]["action"],"지급일 정산표 발행")
        self.call("correct",editor,payload("C01",1,workbook=encoded(workbook),reason="시간 정정"),status=422)
        self.call("upload",editor,payload(allowance=encoded(workbook),attendance=encoded(workbook)),status=422)
        self.assertEqual(initial["history"],self.status(approver)["history"])
        self.call("close",approver,self.close_request(approver, payload("C01",1,id=bid)))
        self.assertEqual(self.call("settlement",approver,q)[0],dict(view,revision=1))

    def test_settlement_guard_isolated_from_general_report(self):
        editor,approver,bid=self.first_approval()
        q=dict(contract="A01",id=bid,revision=1)
        with patch.object(service,"SETTLEMENT_HASH","0"*64):
            profile=self.status(editor)["profiles"]["A01"]
            self.assertFalse(profile["settlementReady"])
            self.assertTrue(profile["basis"]["ok"])
            self.call("settlement",editor,q,status=412)
            self.call("settlement-export",approver,q,status=412)
            self.download("report",editor,contract="A01",id=bid)
        self.assertEqual(self.call("settlement",editor,q)[0]["review"],226171)

    def test_rounding_is_authenticated_and_cannot_be_posted_back(self):
        editor,approver,bid=self.first_approval()
        q=dict(contract="A01",id=bid,revision=1,method="HOUR")
        self.call("/rounding.py",editor,status=404)
        self.call("/api/rounding",editor,status=404)
        for op in ("rounding","rounding-export"):
            self.call(op,None,q,status=401)
            self.call(op,editor,q,headers={"Origin":"https://other.invalid"},status=403)
            self.call(op,editor,q,headers={"X-CSRF-Token":None},status=403)
            self.call(op,editor,dict(q,schoolMinutes=1),status=422)
            self.call(op,editor,dict(q,revision=0),status=409)
        before=self.status(editor)
        report=self.call("rounding",editor,q)[0]
        self.assertEqual(report,self.call("rounding",approver,q)[0])
        self.assertTrue(report["readOnly"])
        self.assertEqual([report[x] for x in ("total","alternative","delta")],[3274607,3274602,-5])
        self.assertEqual(self.status(editor),before)
        self.call("close",approver,payload(base=1,id=bid,method="HOUR"),status=422)
        self.call("sample",editor,payload("C01",alternative=1),status=422)
        self.call("approve",approver,payload(base=1,id=bid,rounding=report),status=422)
        for field in ("history","profiles"):
            self.assertEqual(before[field],self.status(editor)[field])

    def test_rounding_export_and_pending_revision_transition(self):
        editor,approver=self.login(),self.login("approver")
        bid=self.call("sample",editor,payload("C01"))[0]["id"]
        q=dict(contract="C01",id=bid,revision=0,method="TOTAL")
        view=self.call("rounding",editor,q)[0]
        self.assertTrue(all(r["delta"] is None and r["after"] is None for r in view["items"]))
        self.assertEqual(view["alternative"],3329208)
        self.call("approve",approver,payload("C01",id=bid))
        self.call("rounding",editor,q,status=409)
        self.call("rounding-export",approver,q,status=409)
        q.update(revision=1)
        initial=self.status(approver)
        workbook=self.download("rounding-export",editor,**q)
        with ZipFile(BytesIO(workbook)) as book:
            cells={c.get("r"):c for c in ET.fromstring(book.read("xl/worksheets/sheet1.xml")).findall(".//{*}c")}
            self.assertEqual([int(cells["G"+str(n)].findtext("{*}v")) for n in range(15,19)],
                             [3329210,3329208,3329203,3329208])
        issued=self.status(approver)
        self.assertEqual(issued["count"],initial["count"]+1)
        self.assertEqual(issued["events"][0]["action"],"시급·가산표 발행")
        self.call("correct",editor,payload("C01",1,workbook=encoded(workbook),reason="시간 정정"),status=422)
        self.call("upload",editor,payload(allowance=encoded(workbook),attendance=encoded(workbook)),status=422)
        self.assertEqual(initial["history"],self.status(approver)["history"])
        self.call("close",approver,self.close_request(approver, payload("C01",1,id=bid)))
        self.assertEqual(self.call("rounding",approver,q)[0],dict(view,revision=1))

    def test_rounding_isolated_engine_hold_and_basis_hold(self):
        editor,approver,bid=self.first_approval()
        q=dict(contract="A01",id=bid,revision=1,method="CEIL")
        for key in ("ROUNDING_HASH","basis"):
            target=patch.object(service,key,"0"*64) if key!="basis" else patch.object(service.basis,"INDEX_SHA256","0"*64)
            with target:
                profile=self.status(editor)["profiles"]["A01"]
                self.assertEqual(profile["roundingMethods"],[])
                self.assertEqual(profile["basis"]["ok"],key!="basis")
                self.call("rounding",editor,q,status=412)
                self.call("rounding-export",approver,q,status=412)
                self.download("report",editor,contract="A01",id=bid)
        self.assertEqual(self.call("rounding",editor,q)[0]["delta"],0)

    def test_trial_access_and_payload_do_not_create_an_approval(self):
        editor,approver,bid=self.first_approval()
        q=dict(contract="A01",id=bid,revision=1,scenario="SIM-MEAL-01")
        for op in ("compare","compare-export"):
            self.call(op,None,q,status=401)
            self.call(op,editor,q,headers={"Origin":"https://other.invalid"},status=403)
            self.call(op,editor,q,headers={"X-CSRF-Token":None},status=403)
            self.call(op,editor,dict(q,afterUnit=1),status=422)
            self.call(op,editor,dict(q,revision=2),status=409)
        self.call("/api/compare",editor,status=404)
        self.call("/scenario.py",editor,status=404)
        original=self.status(editor)
        for role in (editor,approver):
            result=self.call("compare",role,q)[0]
            self.assertTrue(result["simulation"])
            self.assertEqual((result["before"],result["after"],result["delta"]),(3274607,3285525,10918))
        self.assertEqual(original,self.status(editor))
        self.call("close",approver,payload(base=1,id=bid,scenario=q["scenario"]),status=422)
        self.call("sample",editor,payload(contract="C01",comparison=result),status=422)
        self.call("approve",approver,payload(base=1,id=bid,trialHash=result["trialHash"]),status=422)
        after=self.status(editor)
        for field in ("profiles","history"):
            self.assertEqual(original[field],after[field])

    def test_trial_export_uses_signed_source_and_cannot_be_reimported(self):
        editor,approver,bid=self.first_approval()
        q=dict(contract="A01",id=bid,revision=1,scenario="SIM-STEP-01")
        original=self.status(approver)
        output=self.download("compare-export",editor,**q)
        with ZipFile(BytesIO(output)) as book:
            cells={c.get("r"):c for c in ET.fromstring(book.read("xl/worksheets/sheet1.xml")).findall(".//{*}c")}
            self.assertEqual([int(cells[col+"6"].findtext("{*}v")) for col in "CDE"],[3274607,3278973,4366])
        after=self.status(approver)
        self.assertEqual(after["count"],original["count"]+1)
        self.assertEqual(after["events"][0]["action"],"기준 비교표 발행")
        self.call("correct",editor,payload(base=1,workbook=encoded(output),reason="명세 보완"),status=422)
        self.call("upload",editor,payload(contract="C01",attendance=encoded(output),allowance=encoded(output)),status=422)
        self.assertEqual(original["history"],self.status(approver)["history"])
        self.call("close",approver,self.close_request(approver, payload(id=bid,base=1)))
        closed=self.status(editor)
        self.assertTrue(closed["profiles"]["A01"]["closed"])
        self.assertEqual(self.call("compare",editor,q)[0]["after"],3278973)
        self.download("compare-export",approver,**q)
        self.assertEqual(closed["history"],self.status(editor)["history"])

    def test_trial_engine_mismatch_keeps_approved_reports_accessible(self):
        editor,approver,bid=self.first_approval()
        q=dict(contract="A01",id=bid,revision=1,scenario="SIM-STEP-01")
        with patch.object(service,"SCENARIO_HASH","0"*64):
            state=self.status(editor)
            self.assertTrue(state["profiles"]["A01"]["basis"]["ok"])
            self.assertEqual(state["profiles"]["A01"]["scenarios"],[])
            self.call("compare",editor,q,status=412)
            self.call("compare-export",approver,q,status=412)
            self.download("report",editor,id=bid,contract="A01")
        self.assertEqual(len(self.status(editor)["profiles"]["A01"]["scenarios"]),2)
        self.assertEqual(self.call("compare",approver,q)[0]["delta"],4366)

    def test_basis_hold_cannot_be_overridden_from_browser(self):
        self.call("/data/basis.json",status=404)
        self.call("/docs/insurance.md",status=404)
        self.call("/api/status",status=401)
        editor,approver=self.login(),self.login("approver")
        before=self.status(editor)
        a=before["profiles"]["A01"]["basis"]
        self.assertTrue(a["ok"])
        self.assertEqual(a,self.status(approver)["profiles"]["A01"]["basis"])
        self.assertEqual(len(a["fingerprints"]),11)
        request=payload()
        first=self.call("sample",editor,request)[0]["id"]
        approval=payload(id=first)
        with patch.object(service.basis,"INDEX_SHA256","0"*64):
            state=self.status(approver)
            self.assertFalse(state["profiles"]["A01"]["basis"]["ok"])
            self.assertFalse(state["history"][0]["eligible"])
            self.call("approve",approver,dict(approval,basis=a),status=412)
            self.call("approve",approver,approval,status=412)
            self.call("sample",editor,payload("C01",basis=a),status=412)
            after=self.status(approver)
            self.assertEqual(state["profiles"],after["profiles"])
            self.assertEqual(state["history"],after["history"])
            self.assertEqual(after["count"],state["count"]+3)
            self.assertEqual([(e["action"],e["subject"]) for e in after["events"][:3]],
                             [("요청 차단","412")]*3)
            self.download("report",editor,contract="A01",id=first)
        self.assertTrue(self.status(approver)["history"][0]["eligible"])
        self.call("approve",approver,approval)
        self.assertEqual(self.status(editor)["profiles"]["A01"]["revision"],1)

    def test_notice_history_control_and_excel(self):
        editor, approver, first = self.first_approval()
        def ledger(session):
            return self.status(session)["profiles"]["A01"]["noticeLedger"]
        self.assertEqual(len(ledger(editor)["rows"]),5)
        self.assertFalse(ledger(approver)["canRegister"])
        self.call("notice-export",editor,payload("C01"),status=409)
        for n,ref in enumerate(("N02-202612-2","N02-202612-3","N01-202611-1","N01-202611-2"),6):
            record=next(x for x in ledger(editor)["choices"] if x["ref"]=="A01-"+ref)
            data=payload(base=1,id=first,cursor=first,notice=record)
            self.call("notice",approver,data,status=403)
            self.call("notice",editor,data,headers={"X-CSRF-Token":None},status=403)
            self.call("notice",editor,dict(data,notice=dict(record,proof="")),status=422)
            self.assertEqual(self.call("notice",editor,data)[0],{"id":first})
            self.assertEqual(self.call("notice",editor,data)[0],{"id":first})
            self.call("notice",editor,dict(data,request=secrets.token_hex(16)),status=409)
            self.assertEqual(len(ledger(approver)["rows"]),n)
            if n==6:
                self.call("close",approver,payload(base=1,id=first),status=409)
        self.assertEqual(ledger(editor)["rows"],ledger(approver)["rows"])
        self.assertFalse(self.status(editor)["profiles"]["C01"]["noticeLedger"]["rows"])
        self.call("close",approver,self.close_request(approver, payload(base=1,id=first)))
        for session in (editor,approver):
            self.assertFalse(ledger(session)["canRegister"])
            file=self.download("notice-export",session,contract="A01")
            with ZipFile(BytesIO(file)) as book:
                names=ET.fromstring(book.read("xl/workbook.xml")).findall("./{*}sheets/{*}sheet")
                self.assertEqual([s.get("name") for s in names],["고지이력","통지근거"])
                sheet=ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
                evidence=ET.fromstring(book.read("xl/worksheets/sheet2.xml"))
                cells={c.get("r"):c for c in sheet.findall(".//{*}c")}
                for addr,formula,number in (("I11","G11-G7",10),("J12","H12-H11",-10),
                                            ("I14","G14-G13",500),("J14","H14-H13",300)):
                    self.assertEqual(cells[addr].findtext("{*}f"),formula)
                    self.assertEqual(int(cells[addr].findtext("{*}v")),number)
                for col,amount in (("I",500),("J",300)):
                    self.assertIn("SUMIFS(",cells[col+"15"].findtext("{*}f"))
                    self.assertEqual(int(cells[col+"15"].findtext("{*}v")),amount)
                for addr,expected in (("D12","A01-N02-202612-1"),("E12","A01-N02-202612-2"),
                                      ("D14","A01-N01-202611-1"),("G14","S01-A01-N01-202611-2")):
                    self.assertEqual(evidence.findtext(f".//{{*}}c[@r='{addr}']/{{*}}is/{{*}}t"),expected)
                for name in book.namelist():
                    self.assertNotRegex(name,r"externalLinks|vbaProject|connections|embeddings|docProps")
                self.assertNotRegex("".join(evidence.itertext()),r"[a-f0-9]{32}|C01-|검증 서명|token_hash")

    def test_notice_workbook_http_round_trip(self):
        editor, approver, first = self.first_approval()
        form = self.download("edit", editor, contract="A01", base=1)
        def submit(file, status=200, reason="보험 고지 정정", **cells):
            data = payload(base=1, workbook=encoded(edit_cells(file, **cells)), reason=reason)
            return self.call("correct", editor, data, status=status)[0]

        original = self.status(editor)["history"]
        for cells in (dict(D25=1, E25=0), dict(F28=1, G28=0), dict(C25="N05", E25=0),
                      dict(E29=0), dict(G27="미수신"), dict(G28=-5), dict(E26=100000000)):
            submit(form, 422, **cells)
        self.assertEqual(self.status(editor)["history"], original)
        bad = dict(E25=0, G26=107860, E29="미고지", G29=0)
        self.assertIn("보험 고지 정정", submit(form, 422, "명세 보완", **bad)["error"])
        held = submit(form, **bad)["id"]
        self.call("approve", approver, payload(base=1, id=held), status=422)
        self.call("close", approver, payload(base=1, id=first, cursor=held), status=409)
        state = self.status(approver)
        self.assertEqual(state["profiles"]["A01"]["batch"], first)
        row = state["history"][0]
        self.assertEqual(len(row["result"]["issues"]), 4)
        self.assertFalse(row["eligible"])
        self.assertEqual([x["after"] for x in row["changes"]["inputs"]], [0, 107860, None, 0])
        book = self.download("report", approver, contract="A01", id=held)
        with ZipFile(BytesIO(book)) as z:
            compare = ET.fromstring(z.read("xl/worksheets/sheet7.xml"))
            for addr, formula in (("F9", "'보험대조'!F6"), ("F10", "'보험대조'!J7"), ("F12", "'보험대조'!J10")):
                self.assertEqual(compare.findtext(f".//{{*}}c[@r='{addr}']/{{*}}f"), formula)
            self.assertEqual(compare.findtext(".//{*}c[@r='G11']/{*}is/{*}t"), "미대조")
        restore = self.download("edit", editor, contract="A01", base=1, id=held)
        submit(restore, 422, E25=142500, G26=107850, G29=28800)
        corrected = submit(restore, E25=142500, G26=107850, E29=0, G29=28800)["id"]
        self.assertEqual(self.status(editor)["profiles"]["A01"]["batch"], first)
        self.call("approve", editor, payload(base=1, id=corrected), status=403)
        self.call("approve", approver, payload(base=1, id=corrected))
        self.assertEqual(self.status(editor)["profiles"]["A01"]["revision"], 2)

    def test_signed_edit_acceptance(self):
        editor, approver, batch = self.first_approval()
        report = self.download("report", editor, contract="A01", id=batch)
        form = self.download("edit", editor, contract="A01", base=1)
        stale = self.download("edit", editor, contract="A01", base=1)

        def correct(file, reason, status=200, base=1):
            data = payload(base=base, workbook=encoded(file), reason=reason)
            return self.call("correct", editor, data, status=status)[0]

        correct(report, "시간과 명세 정정", 422)
        correct(edit_cells(form, D11=0, E15=26609), "명세 보완", 422)
        original = self.status(editor)["history"]
        self.assertEqual(len(original), 1)
        self.assertEqual(original[0]["result"]["total"], 3274607)
        changed = edit_cells(form, E10="2026-12-07 19:00")
        held = correct(changed, "시간 정정")["id"]
        row = self.status(approver)["history"][0]
        self.assertFalse(row["eligible"])
        self.assertEqual(row["result"]["diff"], 9978)
        self.assertEqual((row["result"]["total"], row["result"]["declared"]), (3284585, 3274607))
        self.call("approve", approver, payload(base=1, id=held), status=422)
        correct(changed, "시간 정정", 409)
        replacement = self.download("edit", editor, contract="A01", base=1)
        revised = correct(edit_cells(replacement, E10="2026-12-07 19:00", E15=26609, E16=13305),
                          "시간과 명세 정정")["id"]
        self.call("approve", approver, payload(base=1, id=revised))
        correct(edit_cells(stale, E15=26609), "명세 보완", 412, base=2)
        latest = self.status(editor)
        self.assertEqual(latest["profiles"]["A01"]["revision"], 2)
        self.assertEqual([(h["id"], h["revision"]) for h in latest["history"]],
                         [(revised, 2), (held, None), (batch, 1)])
        self.assertEqual(latest["history"][0]["result"]["diff"], 0)
        self.assertEqual(latest["history"][0]["result"]["total"], 3284585)
        self.download("report", approver, contract="A01", id=revised)

    def test_two_editors_stale_after_hold_and_reissue(self):
        first, approver, approved = self.first_approval()
        second = self.login()
        self.assertTrue(first["cookie"] != second["cookie"] and first["csrf"] != second["csrf"])
        a = self.download("edit", first, contract="A01", base=1)
        b = self.download("edit", second, contract="A01", base=1)
        self.assertTrue(a != b)
        change = {"E10": "2026-12-07 19:00", "E15": 26609, "E16": 13305}
        held_request = payload(base=1, workbook=encoded(edit_cells(a, E10=change["E10"])), reason="시간 정정")
        ready = payload(base=1, workbook=encoded(edit_cells(b, **change)), reason="시간과 명세 정정")
        self.call("correct", first, held_request, headers={"X-CSRF-Token": second["csrf"]}, status=403)
        self.call("correct", approver, held_request, status=403)
        held = self.call("correct", first, held_request)[0]
        before = self.status(approver)
        head, original = before["history"]
        self.assertEqual((head["id"], head["result"]["diff"], head["eligible"]), (held["id"], 9978, False))
        self.assertEqual((original["id"], original["revision"]), (approved, 1))
        # 두 번째 발행본은 미사용이고 내용도 다르지만, 그 사이 새 보류 건이 생겼다.
        conflict = self.call("correct", second, ready, status=409)[0]
        self.assertIn(f"#{held['id']}", conflict["error"])
        self.call("correct", second, ready, status=409)
        self.call("edit", second, {"contract": "A01", "base": 1, "id": approved}, status=409)
        self.call("close", approver, payload(base=1, id=approved), status=409)
        after = self.status(second)
        for field in ("history", "profiles"):
            self.assertEqual(after[field], before[field])
        fresh = self.download("edit", second, contract="A01", base=1, id=held["id"])
        # 다른 발행본의 최신 검산 번호가 적힌 안내문을 옮겨도 기존 서명과 맞지 않는다.
        with ZipFile(BytesIO(fresh)) as workbook:
            sheet = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
            guide = sheet.findtext(".//{*}c[@r='B7']/{*}is/{*}t")
        self.assertIn(f"#{held['id']}", guide)
        altered = edit_cells(b, B7=guide, **change)
        self.call("correct", second, dict(ready, workbook=encoded(altered)), status=422)
        retry = dict(ready, workbook=encoded(edit_cells(fresh, **change)))
        done = self.call("correct", second, retry)[0]
        self.assertEqual(self.call("correct", second, retry)[0], done)
        self.assertEqual(self.call("correct", first, held_request)[0], held)
        self.call("correct", second, dict(retry, reason="시간 정정"), status=409)
        self.call("correct", second, dict(retry, request=secrets.token_hex(16)), status=409)
        latest = self.status(approver)
        self.assertEqual([row["id"] for row in latest["history"]], [done["id"], held["id"], approved])
        self.assertTrue(latest["history"][0]["eligible"])
        self.assertEqual(latest["profiles"]["A01"]["revision"], 1)
        self.call("approve", approver, payload(base=1, id=done["id"]))
        # 승인판까지 바뀌면 같은 승인판 안의 접수 충돌과 구별한다.
        stale = dict(ready, request=secrets.token_hex(16))
        self.call("correct", second, stale, status=412)
        self.call("correct", second, dict(stale, base=2), status=412)
        self.assertEqual(self.call("correct", second, retry)[0], done)
        final = self.status(first)
        self.assertEqual(final["profiles"]["A01"]["revision"], 2)
        self.assertEqual(len(final["history"]), 3)
        for action in ("시간 정정", "시간과 명세 정정"):
            self.assertEqual(sum(e["action"] == action for e in final["events"]), 1)

    def test_correction_reason_matches_actual_changes(self):
        editor, approver, approved = self.first_approval()
        # 원래 값과 같은 입력은 제외하고, 두 명세 차이가 상계돼도 실제 변경은 남는다.
        cases = {
            "시간 정정": (dict(E10="2026-12-07 19:00", E15=19957), ["근태"], False),
            "명세 보완": (dict(E10="2026-12-07 18:30", E15=20057, E16=9879), ["수당", "수당"], False),
            "시간과 명세 정정": (dict(E10="2026-12-07 19:00", E15=26609, E16=13305), ["근태", "수당", "수당"], True),
        }
        for reason, (values, groups, eligible) in cases.items():
            with self.subTest(reason=reason):
                form = self.download("edit", editor, contract="A01", base=1)
                before = self.status(approver)
                req = payload(base=1, workbook=encoded(edit_cells(form, **values)), reason=reason)
                for other in cases:
                    if other != reason:
                        mismatch = self.call("correct", editor, dict(req, reason=other), status=422)[0]
                        self.assertIn(reason, mismatch["error"])
                        self.assertEqual(self.status(approver)["history"], before["history"])
                # 사유 거절 때 발행본과 요청 키를 소진하지 않아야 한다.
                result = self.call("correct", editor, req)[0]
                self.assertEqual(self.call("correct", editor, req)[0], result)
                state = self.status(approver)
                self.assertEqual(len(state["history"]), len(before["history"]) + 1)
                self.assertEqual(state["profiles"]["A01"]["batch"], approved)
                row = state["history"][0]
                self.assertEqual((row["id"], row["origin"], row["eligible"]), (result["id"], reason, eligible))
                self.assertCountEqual([x["group"] for x in row["changes"]["inputs"]], groups)

    def test_concurrent_editors_only_one_correction(self):
        first, approver, approved = self.first_approval()
        second = self.login()
        barrier = threading.Barrier(2, timeout=8)
        submissions = []
        for editor, reason, cells in ((first, "시간 정정", dict(E10="2026-12-07 19:00")),
                                      (second, "명세 보완", dict(E15=26609))):
            form = self.download("edit", editor, contract="A01", base=1)
            submissions.append((editor, payload(base=1, workbook=encoded(edit_cells(form, **cells)), reason=reason)))

        def submit(pair):
            editor, req = pair
            barrier.wait()
            return self.call("correct", editor, req, status=(200, 409))[2]

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(submit, submissions))
        self.assertCountEqual(outcomes, [200, 409])
        state = self.status(approver)
        winner, original = state["history"]
        self.assertEqual(winner["origin"], submissions[outcomes.index(200)][1]["reason"])
        self.assertFalse(winner["eligible"])
        self.assertEqual((original["id"], state["profiles"]["A01"]["batch"]), (approved, approved))

    def test_correction_rollback_and_retry(self):
        editor, approver, _ = self.first_approval()
        form = self.download("edit", editor, contract="A01", base=1)
        req = payload(base=1, workbook=encoded(edit_cells(form, E15=26609)), reason="명세 보완")
        before = self.status(approver)
        original = self.server.store.log
        marker = "SYNTHETIC-ROLLBACK"

        def interrupt(db, actor, action, subject=""):
            original(db, actor, action, subject)
            if action == req["reason"]:
                raise RuntimeError(marker)

        with patch.object(self.server.store, "log", side_effect=interrupt):
            failed = self.call("correct", editor, req, status=500)[0]
        after = self.status(approver)
        self.assertNotIn(marker, json.dumps([failed, after], ensure_ascii=False))
        for field in ("history", "profiles"):
            self.assertEqual(after[field], before[field])
        self.assertFalse(any(e["action"] == req["reason"] for e in after["events"]))
        self.assertTrue(any(e["action"] == "요청 차단" and e["subject"] == "500" for e in after["events"]))
        result = self.call("correct", editor, req)[0]
        self.assertEqual(self.call("correct", editor, req)[0], result)
        final = self.status(approver)
        self.assertEqual(len(final["history"]), 2)
        self.assertEqual(sum(e["action"] == req["reason"] for e in final["events"]), 1)

    def submit_correction(self, editor, *, balanced):
        form = self.download("edit", editor, contract="A01", base=1)
        cells = {"E10": "2026-12-07 19:00"}
        if balanced:
            cells.update(E15=26609, E16=13305)
        req = payload(base=1, workbook=encoded(edit_cells(form, **cells)),
                      reason="시간과 명세 정정" if balanced else "시간 정정")
        return self.call("correct", editor, req)[0]["id"]

    def check_restored(self, state, approved, target, op, actor, reason):
        rows = state["history"]
        self.assertEqual([r["id"] for r in rows if r["latest"]], [approved])
        self.assertFalse(any(r["canResolve"] or r["eligible"] for r in rows))
        profile = state["profiles"]["A01"]
        self.assertEqual((profile["batch"], profile["revision"], profile["cursor"]), (approved, 1, target))
        item = next(r for r in rows if r["id"] == target)
        self.assertIsNone(item["revision"])
        decision = item["decision"]
        self.assertEqual(set(decision), {"op", "actor", "reason", "made"})
        self.assertEqual((decision["op"], decision["actor"], decision["reason"]), (op, actor, reason))
        self.assertTrue(decision["made"])
        actions = {"withdraw": "정정안 철회", "reject": "정정안 반려"}
        events = [e for e in state["events"] if e["action"] in actions.values() and e["subject"] == str(target)]
        self.assertEqual([(e["action"], e["actor"], e["made"]) for e in events],
                         [(actions[op], actor, decision["made"])])
        self.assertIsNone(next(r for r in rows if r["id"] == approved)["decision"])

    def test_withdraw_held_correction_replay_and_cursor(self):
        editor, approver, approved = self.first_approval()
        saved = dict(contract="A01", base=1, id=approved, cursor=approved)
        stale = self.download("edit", editor, **saved)
        held = self.submit_correction(editor, balanced=False)
        pending = self.download("edit", editor, contract="A01", base=1, id=held, cursor=held)
        before = self.status(approver)
        current, original = before["history"]
        self.assertTrue(current["canResolve"] and current["latest"])
        self.assertFalse(current["eligible"] or original["canResolve"])
        self.assertIsNone(current["decision"])
        self.assertEqual(before["profiles"]["A01"]["cursor"], held)
        req = payload(base=1, id=held, reason="잘못된 파일")
        self.assertEqual(self.call("withdraw", editor, req)[0], {"id": approved})
        after = self.status(approver)
        self.check_restored(after, approved, held, "withdraw", "editor", req["reason"])
        self.assertEqual(len(after["history"]), 2)
        for key in ("result", "changes", "origin"):
            self.assertEqual(after["history"][0][key], current[key])
        self.assertEqual(self.call("withdraw", editor, req)[0], {"id": approved})
        self.assertEqual(self.status(approver), after)
        self.call("withdraw", editor, dict(req, reason="정정 취소"), status=409)
        self.call("withdraw", editor, dict(req, request=secrets.token_hex(16)), status=409)
        self.call("approve", approver, payload(base=1, id=held), status=409)
        # 승인판과 표시 중인 검산 번호가 다시 같아져도 철회 전의 화면과 파일은 오래됐다.
        self.call("edit", editor, saved, status=409)
        self.call("close", approver, payload(**saved), status=409)
        # 보류 중에 발급한 파일은 접수번호가 여전히 같아도 철회와 함께 무효가 된다.
        for form in (stale, pending):
            old = payload(base=1, workbook=encoded(edit_cells(form, E15=26609)), reason="명세 보완")
            self.call("correct", editor, old, status=409)
        self.assertEqual(self.status(editor)["history"], after["history"])
        self.download("report", approver, contract="A01", id=held)
        refreshed = dict(saved, cursor=held)
        self.download("edit", editor, **refreshed)
        self.call("close", approver, self.close_request(approver, payload(**refreshed)))
        self.assertTrue(self.status(editor)["profiles"]["A01"]["closed"])
        self.assertEqual(self.call("withdraw", editor, req)[0], {"id": approved})

    def test_reject_ready_correction_does_not_revive_older_hold(self):
        editor, approver, approved = self.first_approval()
        held = self.submit_correction(editor, balanced=False)
        ready = self.submit_correction(editor, balanced=True)
        row, older, _ = self.status(approver)["history"]
        self.assertTrue(row["eligible"] and row["canResolve"])
        self.assertFalse(older["canResolve"])
        self.call("reject", approver, payload(base=1, id=held, reason="근태 재확인"), status=409)
        req = payload(base=1, id=ready, reason="증빙 보완")
        self.assertEqual(self.call("reject", approver, req)[0], {"id": approved})
        restored = self.status(editor)
        self.check_restored(restored, approved, ready, "reject", "approver", req["reason"])
        self.assertEqual([r["id"] for r in restored["history"]], [ready, held, approved])
        self.assertIsNone(restored["history"][1]["decision"])
        self.assertEqual(self.call("reject", approver, req)[0], {"id": approved})
        self.assertEqual(self.status(editor), restored)
        self.call("approve", approver, payload(base=1, id=ready), status=409)
        self.call("withdraw", editor, payload(base=1, id=held, reason="입력 오류"), status=409)
        # cursor가 없는 기존 클라이언트도 복귀한 승인판에서 다시 정정할 수 있다.
        fresh = self.download("edit", editor, contract="A01", base=1, id=approved)
        revised = payload(base=1, workbook=encoded(edit_cells(fresh, E15=26609)), reason="명세 보완")
        new_id = self.call("correct", editor, revised)[0]["id"]
        latest = self.status(approver)
        self.assertEqual(latest["profiles"]["A01"]["cursor"], new_id)
        self.assertEqual([r["id"] for r in latest["history"] if r["canResolve"]], [new_id])
        self.assertEqual(latest["history"][1]["decision"], restored["history"][0]["decision"])

    def test_decision_roles_reasons_and_session_boundaries(self):
        editor, approver = self.login(), self.login("approver")
        approved = self.call("sample", editor, payload())[0]["id"]
        initial = self.status(editor)["history"][0]
        self.assertFalse(initial["canResolve"])
        self.assertIsNone(initial["decision"])
        self.call("withdraw", editor, payload(id=approved, reason="입력 오류"), status=409)
        self.call("approve", approver, payload(id=approved))
        self.call("reject", approver, payload(base=1, id=approved, reason="증빙 보완"), status=409)
        held = self.submit_correction(editor, balanced=False)
        before = self.status(editor)
        expected = {"withdraw": ["입력 오류", "잘못된 파일", "정정 취소"],
                    "reject": ["근태 재확인", "명세 재확인", "증빙 보완"]}
        self.assertEqual(before["decisionReasons"], expected)
        self.assertEqual(self.status(approver)["decisionReasons"], expected)
        marker = "SYNTHETIC-DECISION-REDACT"
        for op, actor, wrong, other_op in (("withdraw", editor, approver, "reject"),
                                            ("reject", approver, editor, "withdraw")):
            with self.subTest(op=op):
                req = payload(base=1, id=held, reason=expected[op][0])
                self.call(op, wrong, req, status=403)
                self.call(op, actor, req, headers={"X-CSRF-Token": wrong["csrf"]}, status=403)
                self.call(op, actor, req, headers={"Origin": None}, status=403)
                self.call(op, actor, dict(req, base=0), status=412)
                self.call(op, actor, dict(req, id=approved), status=409)
                self.call(op, actor, payload(base=1, id=held), status=422)
                for reason in (expected[other_op][0], "", marker):
                    error = self.call(op, actor, dict(req, reason=reason), status=422)[0]
                    self.assertNotIn(marker, error["error"])
        after = self.status(editor)
        for field in ("history", "profiles"):
            self.assertEqual(after[field], before[field])
        self.assertNotIn(marker, json.dumps(after, ensure_ascii=False))
        self.assertEqual(self.call("reject", approver, payload(base=1, id=held, reason="명세 재확인"))[0],
                         {"id": approved})

    def test_concurrent_withdraw_or_reject(self):
        editor, approver, approved = self.first_approval()
        target = self.submit_correction(editor, balanced=True)
        options = (("withdraw", editor, "editor", "정정 취소"), ("reject", approver, "approver", "근태 재확인"))
        barrier = threading.Barrier(2, timeout=8)

        def decide(option):
            op, actor, _, reason = option
            req = payload(base=1, id=target, reason=reason)
            barrier.wait()
            body, _, code = self.call(op, actor, req, status=(200, 409))
            if code == 200:
                self.assertEqual(body, {"id": approved})
            return code

        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(decide, options))
        self.assertCountEqual(codes, [200, 409])
        op, _, actor, reason = options[codes.index(200)]
        state = self.status(editor)
        self.check_restored(state, approved, target, op, actor, reason)
        self.assertEqual(state["history"], self.status(approver)["history"])
        self.assertEqual(len(state["history"]), 2)


if __name__ == "__main__":
    unittest.main()
