"""P37. 임시 학교 원장과 로컬 HTTP 서버에서 사용자 귀속과 세션 수명을 확인한다."""
from functools import partial
from http.cookies import SimpleCookie
import json
import unittest
from unittest.mock import Mock, patch

import app

if __package__:
    from . import test_http as http
else:
    import test_http as http


class TestSessions37(unittest.TestCase):
    call = http.TestHTTP.call
    login = http.TestHTTP.login
    status = http.TestHTTP.status
    download = http.TestHTTP.download

    def setUp(self):
        # 실제 실행기와 같은 일회용 접속권을 임시 서버에서만 발행한다.
        with patch.object(app, "LocalServer", partial(app.LocalServer, desktop=True)):
            http.TestHTTP.setUp(self)
        # 프로세스 전체의 time이나 HTTP 연결 제한 시간을 바꾸지 않는다.
        self.clock = Mock(wraps=app.time)
        self.at(0)
        clock_patch = patch.object(app, "time", self.clock)
        clock_patch.start()
        self.addCleanup(clock_patch.stop)

    def at(self, elapsed):
        self.clock.monotonic.return_value = 100_000 + elapsed

    def identity(self, session, role):
        state = self.status(session)
        self.assertEqual(state["role"], role)
        self.assertEqual(state["identity"], {
            "role":role, "org":"S01", "userId":{"editor":"U01", "approver":"U02"}[role]
        })
        return state

    def denied(self, session):
        self.call("/api/status", session, status=401)
        self.call("sample", session, http.payload(), status=401)
        self.call("attendance", session, {"contract":"A01"}, status=401)

    def test_submission_and_approval_keep_two_user_ids_and_school(self):
        editor, approver = self.login(), self.login("approver")
        self.assertFalse(self.identity(editor, "editor")["history"])
        self.assertFalse(self.identity(approver, "approver")["history"])
        request = http.payload()
        self.call("sample", approver, request, status=403)
        batch = self.call("sample", editor, request)[0]["id"]
        pending = self.identity(approver, "approver")["history"][0]
        self.assertEqual(pending["submittedBy"], "U01")
        self.assertIsNone(pending["approvedBy"])
        approval = http.payload(id=batch)
        self.call("approve", editor, approval, status=403)
        self.assertEqual(self.status(editor)["history"], [pending])
        self.call("approve", approver, approval)
        self.call("approve", approver, approval)
        result = self.status(editor)
        item, = result["history"]
        self.assertEqual((item["id"], item["submittedBy"], item["approvedBy"]), (batch,"U01","U02"))
        self.assertEqual(self.status(approver)["history"], [item])
        for action, role, user in (("예제 검산", "editor", "U01"), ("검산 승인", "approver", "U02")):
            event, = [r for r in result["events"] if r["action"] == action]
            self.assertEqual((event["actor"],event["userId"],event["org"]), (role,user,"S01"))

    def test_login_rejects_identity_overrides_without_replacing_session(self):
        editor = self.login()
        login = {"role":"approver", "pin":self.server.pins["approver"]}
        for field, value in (("org","S02"), ("userId","U01")):
            with self.subTest(field=field):
                _, headers, _ = self.call("login", editor, dict(login, **{field:value}), status=401)
                self.assertIsNone(headers.get("Set-Cookie"))
                self.identity(editor, "editor")
        self.assertEqual(len(self.server.sessions), 1)

    def test_forged_school_and_user_on_data_and_download_routes(self):
        editor = self.login()
        initial = self.identity(editor, "editor")
        for field, value in (("org", "S02"), ("userId", "U02")):
            for op, data in (("sample",http.payload()), ("attendance",{"contract":"C01"}),
                             ("leave",{"contract":"C01"}),
                             ("school-export",{"snapshot":initial["school"]["snapshot"]}),
                             ("closing-export",{"snapshot":initial["closing"]["snapshot"]})):
                with self.subTest(field=field, op=op):
                    self.call(op, editor, dict(data, **{field:value}), status=403)
        after = self.identity(editor, "editor")
        for key in ("history","school","closing","profiles"):
            self.assertEqual(after[key], initial[key])
        self.download("attendance", editor, contract="C01")

    def test_valid_activity_renews_idle_window_but_boundary_is_exclusive(self):
        self.assertEqual(app.TTL, 900)
        editor = self.login()
        self.at(899)
        self.identity(editor, "editor")
        self.at(899 + 899)
        self.download("attendance", editor, contract="A01")
        self.at(899 + 899 + 900)
        self.denied(editor)
        self.at(899 + 899 + 899)
        self.denied(editor)
        self.assertFalse(self.status(self.login("approver"))["history"])

    def test_expired_approval_cannot_change_pending_record_even_after_clock_rollback(self):
        editor, approver = self.login(), self.login("approver")
        bid = self.call("sample", editor, http.payload())[0]["id"]
        self.at(600)
        before = self.status(editor)
        self.at(900)
        approval = http.payload(id=bid)
        self.call("approve", approver, approval, status=401)
        self.at(899)
        self.call("approve", approver, approval, status=401)
        self.assertEqual(self.status(editor)["history"], before["history"])
        self.call("approve", self.login("approver"), approval)
        self.assertEqual(self.status(editor)["history"][0]["approvedBy"], "U02")

    def test_expired_export_does_not_issue_file_or_renew_session(self):
        editor = self.login()
        stamp = self.status(editor)["closing"]["snapshot"]
        self.at(900)
        self.call("closing-export", editor, {"snapshot":stamp}, status=401)
        self.at(899)
        self.denied(editor)
        view = self.status(self.login("approver"))
        self.assertFalse(any(e["action"]=="마감 점검표 발행" for e in view["events"]))
        self.assertEqual(view["closing"]["snapshot"], stamp)

    def test_wrong_csrf_does_not_renew_idle_timeout(self):
        editor, approver = self.login(), self.login("approver")
        self.at(899)
        self.call("sample", editor, http.payload(), headers={"X-CSRF-Token":approver["csrf"]}, status=403)
        self.at(900)
        self.denied(editor)
        self.assertFalse(self.status(self.login())["history"])

    def test_same_user_sessions_expire_independently(self):
        first, second = self.login(), self.login()
        self.at(899)
        self.identity(second, "editor")
        self.at(900)
        self.denied(first)
        self.identity(second, "editor")
        self.call("sample", second, http.payload(), headers={"X-CSRF-Token":first["csrf"]}, status=403)
        self.assertFalse(self.status(second)["history"])
        self.call("sample", second, http.payload())
        self.assertEqual(self.status(second)["history"][0]["submittedBy"], "U01")

    def test_desktop_launch_relogin_logout_and_audit_redaction(self):
        launch = {"ticket": self.server.desktop_info()["ticket"]}
        body, info, _ = self.call("launch", data=launch)
        cookie = SimpleCookie(info["Set-Cookie"])[app.COOKIE]
        editor = {"cookie":app.COOKIE+"="+cookie.value, "csrf":body["csrf"]}
        self.identity(editor, "editor")
        self.call("launch", data=launch, status=401)
        approver = self.login("approver", previous=editor)
        self.assertTrue(editor["csrf"] != approver["csrf"] and editor["cookie"] != approver["cookie"])
        self.denied(editor)
        self.identity(approver, "approver")
        self.call("logout", approver, {})
        self.denied(approver)
        reader = self.login()
        events = self.identity(reader, "editor")["events"]
        self.assertTrue(any(r["action"]=="접속 종료" and r["userId"]=="U02" for r in events))
        # 실패해도 임시 인증값이나 세션 원문을 로그에 남기지 않는다.
        private = [launch["ticket"], *self.server.pins.values()]
        for session in (editor,approver,reader):
            private.extend((session["csrf"], session["cookie"].split("=",1)[1]))
        serialized = json.dumps(events, ensure_ascii=False)
        self.assertFalse(any(value in serialized for value in private))

    def test_expired_launch_ticket_stays_consumed_after_clock_rollback(self):
        launch = {"ticket": self.server.desktop_info()["ticket"]}
        self.at(app.LAUNCH_TTL)
        self.call("launch", data=launch, status=401)
        self.at(0)
        self.call("launch", data=launch, status=401)
        self.assertFalse(self.server.sessions)
        self.identity(self.login(), "editor")

    def test_expiry_while_request_body_is_in_transit(self):
        editor=self.login()
        self.at(899)
        check=self.server.authenticate
        def elapsed(*args,**kwargs):
            result=check(*args,**kwargs)
            if not kwargs.get("renew",True):
                self.at(900)
            return result
        with patch.object(self.server,"authenticate",side_effect=elapsed):
            self.call("sample",editor,http.payload(),status=401)
        self.assertFalse(self.status(self.login("approver"))["history"])

    def test_logout_before_dispatch_blocks_inflight_submission(self):
        editor=self.login()
        check=self.server.authenticate
        def ended(*args,**kwargs):
            result=check(*args,**kwargs)
            if not kwargs.get("renew",True):
                with self.server.guard:
                    self.server.sessions.pop(args[0])
            return result
        with patch.object(self.server,"authenticate",side_effect=ended):
            self.call("sample",editor,http.payload(),status=401)
        self.assertFalse(self.status(self.login("approver"))["history"])

    def test_entitlement_removed_during_session_does_not_revive(self):
        editor=self.login()
        approver=self.login("approver")
        with patch.object(app.access,"GRANTS",{"approver":app.access.GRANTS["approver"]}):
            self.call("/api/status",editor,status=401)
            self.identity(approver,"approver")
        self.denied(editor)
        self.assertFalse(self.status(approver)["history"])
