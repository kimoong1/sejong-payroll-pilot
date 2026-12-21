"""P78 security smoke test. Only isolated --desktop/--self-test, no installed state.
Run Python with -I -B. Supply --source path/to/app.py or --exe path/to/application.exe.
Only pass/fail, counts and a SHA-256 are printed. No persistent logs or browser sessions.
"""
import argparse
from contextlib import closing, contextmanager
import hashlib
from http.client import HTTPConnection
from http.cookies import SimpleCookie
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
from zipfile import ZipFile

def check(condition, key):
    if not condition:
        raise AssertionError(key)


@contextmanager
def isolated(executable, source, temp):
    if executable:
        target = temp / "pilot.exe"
        shutil.copyfile(executable, target)
        check(target.read_bytes() == executable.read_bytes(), "copy")
        cmd = [str(target), "--self-test"]
    else:
        cmd = [sys.executable, "-I", "-B", "-X", "utf8", "-u", str(source.resolve()),
               "--desktop", "--data", str(temp/"db")]
    env = dict(os.environ, TEMP=str(temp), TMP=str(temp))
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env=env, cwd=temp,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        lines=[]
        worker=Thread(target=lambda: lines.append(proc.stdout.readline(4096)), daemon=True)
        worker.start()
        try:
            worker.join(45)
            check(lines and lines[0], "startup")
            info=json.loads(lines[0])
            if executable:
                address, _, ticket=info["launch"].partition("/#launch=")
            else:
                address, ticket=info["url"], info["ticket"]
            check(re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}",address), "local-address")
            check(re.fullmatch("[a-f0-9]{64}",ticket), "launch-format")
            yield address, ticket, info["approver"]
        finally:
            if proc.poll() is None:
                try:
                    proc.communicate(b"STOP\n", timeout=35)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise AssertionError("shutdown-timeout")
            check(proc.returncode == 0, "shutdown")


def verify(executable, source, temp):
    checks={
        "Cache-Control":"no-store",
        "X-Content-Type-Options":"nosniff",
        "X-Frame-Options":"DENY",
        "Referrer-Policy":"no-referrer",
        "Cross-Origin-Resource-Policy":"same-origin",
        "Cross-Origin-Opener-Policy":"same-origin",
        "X-DNS-Prefetch-Control":"off",
    }
    calls=0
    with isolated(executable, source, temp) as (origin,ticket,pin):
        def request(path, data=None, session=None):
            nonlocal calls
            headers={}
            body=None
            if data is not None:
                body=json.dumps(data).encode()
                headers={"Origin": origin, "Content-Type":"application/json"}
            if session:
                headers["Cookie"]=session[0]
                if body is not None:
                    headers["X-CSRF-Token"]=session[1]
            with closing(HTTPConnection("127.0.0.1", int(origin.rsplit(":",1)[1]),timeout=20)) as conn:
                conn.request("POST" if body else "GET", path, body, headers)
                resp=conn.getresponse()
                payload=resp.read()
                h=resp.headers
                check(resp.status == 200, "status-"+path)
                for key, expected in checks.items():
                    check(h.get_all(key)==[expected], "header-"+key)
                check("Python" not in h.get("Server",""), "server-name")
                check("Access-Control-Allow-Origin" not in h, "no-cross-origin-grant")
                csp={s.strip() for s in h.get("Content-Security-Policy","").split(";")}
                check({"default-src 'none'","script-src 'self'","connect-src 'self'",
                       "frame-ancestors 'none'","base-uri 'none'"} <= csp, "csp")
                permissions=h.get("Permissions-Policy","").replace(" ","")
                check(all(k+"=()" in permissions for k in ("camera","microphone","geolocation")), "permissions")
                calls+=1
                return payload,h
        html,_=request("/")
        check(b"P78" in html, "ui-version")
        check(ticket.encode() not in html and pin.encode() not in html, "clean-start-page")
        for p in ("/ui.css","/ui.js","/sejong.png"):
            request(p)

        def start(role, path, data):
            b,h=request(path,data)
            cookie=SimpleCookie(h.get("Set-Cookie",""))
            check(set(cookie)=={"sj_demo_p78"}, "p78-cookie")
            k=cookie["sj_demo_p78"]
            check(k["httponly"] and k["samesite"].lower()=="strict" and k["path"]=="/"
                  and not k["domain"] and not k["expires"], "cookie-properties")
            csrf=json.loads(b)["csrf"]
            check(k.value and csrf and k.value!=csrf, "csrf")
            session=("sj_demo_p78="+k.value,csrf)
            status=json.loads(request("/api/status",session=session)[0])
            if executable:
                check(status["vault78"]=={"checked":True,"auditCount":status["count"]},"protected-storage")
            check(status["role"]==role and status["csrf"]==csrf, "role")
            check(status["integrity"] and status["history"]==[], "fresh-ledger")
            check(set(status["profiles"])=={"A01","C01"}, "fixtures")
            return session,status["release"]

        def stop(session):
            b,h=request("/api/logout",{},session)
            k=SimpleCookie(h["Set-Cookie"])["sj_demo_p78"]
            check(not k.value and k["max-age"]=="0" and json.loads(b)=={}, "logout")

        editor,release=start("editor","/api/launch",{"ticket":ticket})
        stop(editor)
        approver,recheck=start("approver","/api/login",{"role":"approver","pin":pin})
        check(editor[0]!=approver[0] and editor[1]!=approver[1], "separate-sessions")
        check(release==recheck, "release-consistency")
        audit=None
        if executable:
            check(release["status"]=="verified" and release["pending"]==11,"release-scope")
            content,h=request("/api/evidence",{},approver)
            check(h.get_content_type()=="application/zip" and h.get("Content-Disposition","").startswith("attachment;"),"evidence-attachment")
            with ZipFile(io.BytesIO(content)) as archive:
                check(archive.testzip() is None and len(archive.namelist())==4,"evidence-files")
                for name in archive.namelist():
                    d=archive.read(name)
                    check(all(s.encode() not in d for s in (ticket, editor[1],approver[1],editor[0].split("=")[1],approver[0].split("=")[1])),"evidence-sessions")
            audit=hashlib.sha256(content).hexdigest()
        stop(approver)
    return dict(ok=True, mode="self-test" if executable else "source", release=release["status"],
        headersCheckedOn=calls, p78SessionCookie=True, roles=["editor","approver"], logoutCount=2,
        freshSyntheticLedger=True, evidenceSHA256=audit, shutdown=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--exe",type=Path)
    group.add_argument("--source",type=Path)
    a=parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="qa-",dir=Path(__file__).resolve().parent) as root:
            result=verify(a.exe,a.source,Path(root))
        print(json.dumps(result))
    except Exception as ex:
        print(json.dumps(dict(ok=False, stage=str(ex) if isinstance(ex,AssertionError) else type(ex).__name__)))
        raise SystemExit(1)

if __name__=="__main__":
    main()