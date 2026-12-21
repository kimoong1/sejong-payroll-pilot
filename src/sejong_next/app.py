"""Run the offline pilot with python -I app.py. The listener is always loopback-only."""
import sys
from pathlib import Path
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import argparse
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import hmac
import json
import secrets
import threading
import time
import webbrowser
import access
import delivery
from service import Service, Problem, RecoveryProblem, need, dump, ROLES

STATIC = {"/":("index.html","text/html; charset=utf-8"),"/ui.css":("ui.css","text/css; charset=utf-8"),
          "/ui.js":("ui.js","text/javascript; charset=utf-8"),"/sejong.png":("sejong.png","image/png")}
MAX_BODY = 6_000_000
COOKIE = "sj_demo_p80"
TTL = 900
LAUNCH_TTL = 60


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, store, port=0, *, desktop=False):
        self.store=store
        # Only the original test harness constructs the bare development Service.
        self.protected=type(store) is not Service
        self.desktop=desktop
        self._launch_digest=None
        self._launch_deadline=None
        self.pins={role:f"{secrets.randbelow(10**8):08d}" for role in ROLES}
        while self.pins["editor"]==self.pins["approver"]:
            self.pins["approver"]=f"{secrets.randbelow(10**8):08d}"
        self.sessions={}
        self.errors=[]
        self.guard=threading.Lock()
        self.slots=threading.BoundedSemaphore(6)
        super().__init__(("127.0.0.1",port),Handler)
        self.host=f"127.0.0.1:{self.server_port}"
        self.url="http://"+self.host

    def desktop_info(self):
        """실행기에 한 번만 전달한다. 서버는 접속권 원문을 보관하지 않는다."""
        with self.guard:
            need(self.desktop and self._launch_deadline is None,"자동 접속을 시작할 수 없습니다.",403)
            ticket=secrets.token_hex(32)
            self._launch_digest=hashlib.sha256(ticket.encode("ascii")).digest()
            self._launch_deadline=time.monotonic()+LAUNCH_TTL
            return dict(url=self.url,editor=self.pins["editor"],approver=self.pins["approver"],ticket=ticket)

    def issue(self, body, previous, *, launch=False):
        role=body.get("role")
        pin=body.get("pin")
        with self.guard:
            t=time.monotonic()
            if launch:
                need(self.desktop,"경로를 확인하세요.",404)
                ticket=body.get("ticket")
                if self._launch_deadline is not None and t>=self._launch_deadline:
                    self._launch_digest=None
                need(self._launch_digest is not None and set(body)=={"ticket"}
                     and isinstance(ticket,str) and len(ticket)==64 and ticket.isascii()
                     and hmac.compare_digest(hashlib.sha256(ticket.encode("ascii")).digest(),self._launch_digest),
                     "자동 접속이 유효하지 않습니다. 접속 코드를 사용하세요.",401)
                self._launch_digest=None
                role="editor"
            else:
                self.errors=[i for i in self.errors if t-i<60]
                need(len(self.errors)<5,"시도가 많습니다. 1분 후 다시 접속하세요.",429)
                if not (set(body)=={"role","pin"} and type(role) is str and role in ROLES
                        and type(pin) is str and len(pin)==8 and pin.isascii()
                        and hmac.compare_digest(pin,self.pins[role])):
                    self.errors.append(t)
                    raise Problem("역할과 8자리 접속 코드를 다시 확인하세요.",401)
            actor=access.GRANTS.get(role)
            need(access.allowed(actor) and actor.role==role,"사용자 배정 정보를 확인하세요.",403)
            self.sessions={k:v for k,v in self.sessions.items() if k!=previous and 0<=t-v[2]<TTL
                           and access.allowed(v[0])}
            need(len(self.sessions)<24,"열린 세션을 종료하세요.",429)
            sid,csrf=secrets.token_hex(32),secrets.token_hex(32)
            self.store.record(actor,"접속")
            self.sessions[sid]=[actor,csrf,t]
        return sid,csrf

    def authenticate(self,sid,csrf=None,*,renew=True):
        with self.guard:
            row=self.sessions.get(sid)
            t=time.monotonic()
            if not row or not 0<=t-row[2]<TTL or not access.allowed(row[0]):
                self.sessions.pop(sid,None)
                raise Problem("접속 코드로 로그인하세요.",401)
            if csrf is not None:
                need(type(csrf) is str and csrf.isascii() and hmac.compare_digest(csrf,row[1]),
                     "접속 정보가 바뀌었습니다. 새로고침하세요.",403)
            if renew:
                row[2]=t
            return row[0],row[1]


class Handler(BaseHTTPRequestHandler):
    server_version="LocalDemo"
    sys_version=""
    def log_message(self,*args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def respond(self,status,content,mime="application/json; charset=utf-8",cookie=None,download=None):
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(content)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Cross-Origin-Opener-Policy","same-origin")
        self.send_header("X-DNS-Prefetch-Control","off")
        self.send_header("Cross-Origin-Resource-Policy","same-origin")
        self.send_header("Permissions-Policy","camera=(), microphone=(), geolocation=()")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
        if cookie is not None:
            self.send_header("Set-Cookie",COOKIE+"="+cookie+"; HttpOnly; SameSite=Strict; Path=/"+("" if cookie else "; Max-Age=0"))
        if download:
            extension={"application/hwp+zip":".hwpx","application/zip":".zip"}.get(mime,".xlsx")
            self.send_header("Content-Disposition",'attachment; filename="'+download+extension+'"')
        self.end_headers()
        self.wfile.write(content)

    def reply(self,data,status=200,cookie=None):
        self.respond(status,dump(data).encode(),cookie=cookie)

    def sid(self):
        cookies=SimpleCookie()
        cookies.load(self.headers.get("Cookie",""))
        return cookies[COOKIE].value if COOKIE in cookies else ""

    def handle_api(self):
        s=self.server
        need(self.headers.get_all("Host")==[s.host],"로컬 접속 주소를 확인하세요.",403)
        if self.command=="GET":
            if self.path in STATIC:
                name,mime=STATIC[self.path]
                return self.respond(200,(BASE/"web"/name).read_bytes(),mime)
            need(self.path=="/api/status","경로를 확인하세요.",404)
            actor,csrf=s.authenticate(self.sid())
            return self.reply(dict(s.store.status(actor),csrf=csrf,release=delivery.inspect()))
        need(self.headers.get_all("Origin")==[s.url],"다른 출처에서 접근할 수 없습니다.",403)
        need(self.path.startswith("/api/") and self.headers.get_content_type()=="application/json","요청 형식을 확인하세요.",415)
        need(not self.headers.get("Transfer-Encoding") and len(self.headers.get_all("Content-Length",[]))==1,"전송 길이를 확인하세요.",400)
        size=int(self.headers["Content-Length"])
        need(0 < size <= MAX_BODY,"전송 한도를 초과했습니다.",413)
        op=self.path[5:]
        sid=self.sid()
        if op not in ("login","launch"):
            tokens=self.headers.get_all("X-CSRF-Token",[])
            csrf=tokens[0] if len(tokens)==1 else ""
            self.actor,_=s.authenticate(sid,csrf,renew=False)
        else:
            need(size<1024,"로그인 자료를 확인하세요.",413)
        obj=json.loads(self.rfile.read(size).decode("utf8"))
        need(type(obj) is dict,"요청 본문을 확인하세요.",400)
        if op in ("login","launch"):
            sid,csrf=s.issue(obj,sid,launch=op=="launch")
            return self.reply({"csrf":csrf},cookie=sid)
        # A slow upload must not survive logout, session rotation or expiry.
        self.actor,_=s.authenticate(sid,csrf)
        need(not access.SCOPE_FIELDS.intersection(obj),"사용자와 학교는 로그인 정보로 확인합니다.",403)
        if s.protected:
            import office80
            office80.unwrap(op,obj)
            s.authenticate(sid,csrf,renew=False)
        if op=="logout":
            need(not obj,"종료 요청을 확인하세요.")
            with s.guard:
                need(s.sessions.pop(sid,None),"접속 코드로 로그인하세요.",401)
            s.store.record(self.actor,"접속 종료")
            return self.reply({},cookie="")
        if op=="evidence":
            data=s.store.evidence(self.actor,obj)
            s.authenticate(sid,csrf,renew=False)
            return self.respond(200,data,"application/zip",download="N2SF-review")
        if op in ("hwpx-form","hwpx-preview","hwpx-submit"):
            result=s.store.hwpx(self.actor,op,obj)
            if op=="hwpx-form":
                return self.respond(200,result,"application/hwp+zip",download="allowance")
            return self.reply(result)
        if op in ("bulk-preview","bulk-submit"):
            return self.reply(s.store.bulk(self.actor,op,obj))
        if op=="weekly":
            return self.reply(s.store.weekly(self.actor,obj))
        if op=="leave":
            return self.reply(s.store.leave(self.actor,obj))
        if op=="settlement":
            return self.reply(s.store.settlement(self.actor,obj))
        if op=="rounding":
            return self.reply(s.store.rounding(self.actor,obj))
        if op=="compare":
            return self.reply(s.store.compare(self.actor,obj))
        if op in ("edit","report","attendance","allowance","notice-export","compare-export","rounding-export",
                  "settlement-export","leave-export","weekly-export","school-export","closing-export"):
            if s.protected:
                password=office80.export_password(obj)
            x=s.store.export(self.actor,op,obj)
            if s.protected:
                x=office80.encrypt(x,password)
                s.authenticate(sid,csrf,renew=False)
            return self.respond(200,x,"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",download=op)
        rid=s.store.change(self.actor,op,obj)
        return self.reply({"id":rid})

    def route(self):
        self.actor="guest"
        if not self.server.slots.acquire(False):
            return self.reply({"error":"잠시 후 다시 시도하세요."},503)
        try:
            self.handle_api()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception as exc:
            if isinstance(exc,Problem):
                code,msg=exc.status,str(exc)
            elif isinstance(exc,(json.JSONDecodeError,UnicodeError,TypeError,KeyError,OverflowError,RecursionError)):
                code,msg=400,"요청의 파일과 입력 형식을 확인하세요."
            elif isinstance(exc,ValueError):
                code,msg=422,"서식·항목·시간 값을 확인한 후 다시 접수하세요."
                if exc.__traceback__:
                    tb=exc.__traceback__
                    while tb.tb_next:
                        tb=tb.tb_next
                    if Path(tb.tb_frame.f_code.co_filename).name in ("excelio.py","payroll.py"):
                        msg=str(exc)[:150]
            else:
                code,msg=500,"처리할 수 없습니다. 원장과 백업을 확인하세요."
            if self.command=="POST" and code!=429:
                try:
                    self.server.store.record(self.actor,"요청 차단",code)
                except Exception:
                    pass
            self.reply({"error":msg},code)
        finally:
            self.server.slots.release()

    do_GET=route
    do_POST=route


def run_desktop(server):
    """실행기와 표준 입출력으로만 통신한다. 브라우저는 실행기가 연다."""
    worker=threading.Thread(target=server.serve_forever,args=(0.1,),daemon=True)
    worker.start()
    try:
        print(json.dumps(server.desktop_info(),ensure_ascii=True,separators=(",",":")),flush=True)
        if sys.stdin is not None:
            for line in sys.stdin:
                if line.strip()=="STOP":
                    break
    finally:
        server.shutdown()
        worker.join()


def main():
    ap=argparse.ArgumentParser(description="세종 가상 급여 검산")
    ap.add_argument("--no-browser",action="store_true")
    ap.add_argument("--desktop",action="store_true")
    ap.add_argument("--require-release",action="store_true",help=argparse.SUPPRESS)
    ap.add_argument("--synthetic", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--port",type=int,default=0)
    ap.add_argument("--data",type=Path,default=BASE/"instance")
    opt=ap.parse_args()
    if not delivery.ready(opt.require_release):
        if opt.desktop:
            print(json.dumps({"release":"unavailable"}),flush=True)
        else:
            print("배포 파일 대조 실패. 원본 배포 파일을 확인하세요.",file=sys.stderr)
        raise SystemExit(1)
    try:
        # Packaged launchers require release evidence. Legacy desktop contract is
        # reserved for the original isolated development regression harness.
        if opt.require_release or not opt.desktop or opt.data.parent.name.casefold()=="sejongpayrollpilotp80":
            from vault78 import VaultService
            if opt.synthetic:
                import re, tempfile
                if not (opt.desktop and opt.require_release and
                        re.fullmatch("SejongCheck-[0-9a-f]{32}",opt.data.parent.name)
                        and opt.data.parent.parent.resolve()==Path(tempfile.gettempdir()).resolve()
                        and not opt.data.exists()):
                    raise RecoveryProblem("storage")
            ledger=VaultService(opt.data,testing=opt.synthetic)
        else:
            if opt.synthetic or (opt.data/'ledger.p78').exists():
                raise RecoveryProblem("storage")
            ledger=Service(opt.data)
    except RecoveryProblem as exc:
        if opt.desktop:
            # Only a fixed reason code is given to the native launcher.
            print(json.dumps({"recovery":exc.kind}),flush=True)
        else:
            print(str(exc),file=sys.stderr)
        raise SystemExit(1) from None
    server=LocalServer(ledger,opt.port,desktop=opt.desktop)
    # Every actual CLI/desktop launch, including development runs, protects XLSX.
    server.protected=True
    if opt.desktop:
        try:
            with server:
                run_desktop(server)
        finally:
            if opt.synthetic:
                from g07_78 import cred_delete_test
                cred_delete_test(ledger.target)
        return
    print("\n    세종특별자치시교육청  |  비공식 급여 검산 시범\n")
    print("    브라우저 주소     "+server.url)
    print("    입력 담당자       "+server.pins["editor"])
    print("    승인 담당자       "+server.pins["approver"])
    print("\n    가상 자료 전용  ·  세션 15분  ·  종료 Ctrl+C")
    print("    이 창을 열어 두세요. 재시작하면 접속 코드가 바뀝니다.\n",flush=True)
    if not opt.no_browser:
        threading.Timer(0.6,webbrowser.open,args=(server.url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__=="__main__":
    main()
