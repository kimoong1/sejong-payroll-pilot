"""가상 자료와 임시 DB만 쓰는 단일 PC 실행기 연동 시험."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.cookies import SimpleCookie
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.parse import urlsplit

import app
import service


class TestDesktop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "시험 원장"
        self.command = [sys.executable, "-B", "-I", str(Path(app.__file__).resolve()),
                        "--desktop", "--data", str(self.home)]
        self.flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def start_server(self, desktop=True):
        server = app.LocalServer(service.Service(self.home), desktop=desktop)
        self.addCleanup(server.server_close)
        worker = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        return server

    def read_info(self, raw):
        # 실패 메시지에도 접속 코드와 일회용 값은 출력하지 않는다.
        self.assertTrue(raw.isascii() and len(raw.splitlines()) == 1)
        info = json.loads(raw)
        self.assertEqual(set(info), {"url", "editor", "approver", "ticket"})
        self.assertTrue(re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}", info["url"]))
        for role in ("editor", "approver"):
            self.assertTrue(re.fullmatch(r"[0-9]{8}", info[role]))
        self.assertTrue(info["editor"] != info["approver"])
        self.assertTrue(re.fullmatch(r"[0-9a-f]{64}", info["ticket"]))
        return info

    def request(self, url, op="launch", body=None, *, status=200, override=None, method="POST"):
        fields = {"Origin": url, "Content-Type": "application/json"}
        for k, v in (override or {}).items():
            if v is None:
                fields.pop(k, None)
            else:
                fields[k] = v
        conn = HTTPConnection("127.0.0.1", urlsplit(url).port, timeout=8)
        try:
            conn.request(method, "/api/" + op,
                         json.dumps(body).encode() if method == "POST" else None, fields)
            response = conn.getresponse()
            data = json.loads(response.read())
            self.assertIn(response.status, status if isinstance(status, tuple) else (status,))
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            cookie = response.getheader("Set-Cookie")
            if response.status != 200:
                self.assertEqual(set(data), {"error"})
                self.assertFalse(cookie)
            return response.status, data, cookie
        finally:
            conn.close()

    def test_desktop_launcher_cookie_stop(self):
        # 실제 실행기처럼 먼저 준비 신호를 읽고, 브라우저 대신 로컬 HTTP로만 검증한다.
        with subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, creationflags=self.flags) as proc:
            try:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    try:
                        line = pool.submit(proc.stdout.readline).result(timeout=15)
                    except Exception:
                        proc.kill()
                        raise
                info = self.read_info(line)
                url = info["url"]
                ticket = {"ticket": info["ticket"]}
                _, login, cookie = self.request(url, body=ticket)
                self.assertEqual(set(login), {"csrf"})
                session = SimpleCookie(cookie)[app.COOKIE]
                self.assertTrue(session["httponly"] and session["samesite"] == "Strict")
                self.assertTrue(login["csrf"] != info["ticket"] and session.value != info["ticket"])
                auth = {"Cookie": app.COOKIE+"="+session.value, "X-CSRF-Token": login["csrf"]}
                _, current, _ = self.request(url, "status", method="GET", override=auth)
                self.assertEqual(current["role"], "editor")
                self.assertTrue(current["csrf"] == login["csrf"])
                self.request(url, "approve", {}, override=auth, status=403)
                self.request(url, body=ticket, status=401)
                self.request(url, "logout", {}, override=auth)
                self.request(url, "status", method="GET", override=auth, status=401)
                _, manual, _ = self.request(url, "login", {"role":"approver", "pin":info["approver"]})
                self.assertEqual(set(manual), {"csrf"})
                proc.stdin.write(b"STOP\r\n")
                proc.stdin.flush()
                self.assertEqual(proc.wait(timeout=10), 0)
                self.assertFalse(proc.stdout.read() or proc.stderr.read())
                self.assertFalse(info["ticket"].encode("ascii") in (self.home/"demo.sqlite3").read_bytes())
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=10)

    def test_desktop_launcher_eof(self):
        result = subprocess.run(self.command + ["--no-browser"], input=b"", capture_output=True,
                                timeout=15, creationflags=self.flags)
        self.assertEqual(result.returncode, 0)
        self.assertFalse(result.stderr)
        self.read_info(result.stdout)

    def test_desktop_disabled_by_default(self):
        server = self.start_server(desktop=False)
        with self.assertRaises(service.Problem):
            server.desktop_info()
        self.request(server.url, body={"ticket":"0"*64}, status=404)
        self.assertFalse(server.sessions)

    def test_desktop_origin_format_and_role(self):
        server = self.start_server()
        ticket = server.desktop_info()["ticket"]
        launch = {"ticket":ticket}
        self.request(server.url, method="GET", status=404)
        for headers, status in (({"Origin":None}, 403), ({"Origin":"null"}, 403),
                                ({"Origin":"http://other.invalid"}, 403),
                                ({"Host":"other.invalid"}, 403),
                                ({"Content-Type":"text/plain"}, 415)):
            self.request(server.url, body=launch, override=headers, status=status)
        for body in ({}, {"ticket":None}, {"ticket":0}, {"ticket":"가"*64}, {"ticket":"0"*64},
                     dict(launch, role="approver"), {"pin":server.pins["editor"]}):
            _, data, _ = self.request(server.url, body=body, status=401)
            self.assertFalse(ticket in data["error"])
        self.request(server.url, body=[], status=400)
        self.request(server.url, body={"ticket":"a"*1024}, status=413)
        self.assertFalse(server.sessions)
        self.request(server.url, body=launch)
        self.assertEqual([s[0].public() for s in server.sessions.values()],
                         [{"role":"editor","org":"S01","userId":"U01"}])

    def test_desktop_ticket_expiry(self):
        server = self.start_server()
        info = server.desktop_info()
        self.assertEqual(app.LAUNCH_TTL, 60)
        with server.guard:
            server._launch_deadline -= app.LAUNCH_TTL
        self.request(server.url, body={"ticket":info["ticket"]}, status=401)
        with self.assertRaises(service.Problem):
            server.desktop_info()
        self.assertFalse(server.sessions)
        self.assertIsNone(server._launch_digest)

    def test_desktop_single_use_concurrent(self):
        server = self.start_server()
        info = server.desktop_info()
        barrier = threading.Barrier(2, timeout=8)

        def attempt(_):
            barrier.wait()
            return self.request(server.url, body={"ticket":info["ticket"]}, status=(200, 401))[0]

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(attempt, range(2))), [200, 401])
        self.assertEqual(len(server.sessions), 1)
        self.assertIsNone(server._launch_digest)
        with self.assertRaises(service.Problem):
            server.desktop_info()


if __name__ == "__main__":
    unittest.main()
