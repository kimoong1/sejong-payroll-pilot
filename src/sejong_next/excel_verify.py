"""Run a real Excel transaction on synthetic data, with no access to the normal instance."""
from pathlib import Path
import base64
from datetime import datetime
from http.client import HTTPConnection
from io import BytesIO
import json
import os
import secrets
import subprocess
import tempfile
import threading
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import app
import service

ROOT = Path(__file__).resolve().parent
PROFILES = {"A01":(3274607,3284585,26609,13305),"C01":(3329210,3339368,27087,13544)}

def require(condition, text):
    if not condition:
        raise RuntimeError(text)

def native(folder, contract, mode):
    require(os.name=="nt", "Windows에서만 Microsoft Excel 시험을 실행할 수 있습니다.")
    executable=ROOT/'NativeExcel.exe'
    run=subprocess.run([str(executable),contract,mode],
                       cwd=folder,timeout=90,capture_output=True)
    log=run.stdout.decode("ascii",errors="replace")
    if run.returncode!=0:
        print(log[:300])
    require(run.returncode==0 and "Microsoft Excel " in log and
            {"Pair":"pair saved","Edit":"SaveAs completed","Verify":"Native Excel recalculation matched",
             "Offset":"Native Excel offset recalculation matched",
             "Notice":"Native Excel Notice SaveAs completed",
             "RestoreNotice":"Native Excel RestoreNotice SaveAs completed",
             "VerifyNotice":"Native Excel notice recalculation matched",
             "VerifyLedger":"Native Excel ledger recalculation matched"}[mode] in log and
            (mode not in ("Verify","Offset","VerifyNotice") or "Comparison sheet verified, one-won dependency probe matched" in log)
            and (mode!="VerifyNotice" or "Notice one-won dependency probe matched" in log)
            and (mode!="VerifyLedger" or "Ledger predecessor and retro total dependency probe matched" in log),
            "Excel 호출이 중단됐습니다. 라이선스·편집 권한·기관 실행 정책을 확인하세요. 동의나 우회를 자동으로 처리하지 않습니다.")
    return log.splitlines()[0]

def b64(data):
    return base64.b64encode(data).decode("ascii")

def approved_comparison(book, expected, original):
    """실제 Excel을 열기 전 승인 2판의 표시값과 수식 연결을 함께 확인한다."""
    names=[s.get("name") for s in ET.fromstring(book.read("xl/workbook.xml")).findall("./{*}sheets/{*}sheet")]
    require(names==["검산요약","수당검산","보험대조","일별근거","보류목록","적용근거","정정대조"]
            and "xl/worksheets/sheet7.xml" in book.namelist(),"정정대조를 포함한 검산표 구성이 다릅니다.")
    cells={c.get("r"):c for c in ET.fromstring(book.read("xl/worksheets/sheet7.xml")).findall(".//{*}c")}
    def read(addr,element):
        require(addr in cells,"정정대조 셀이 없습니다. "+addr)
        return cells[addr].findtext(element,"")
    def label(addr):
        return read(addr,"{*}is/{*}t")
    def number(addr):
        try:
            return int(read(addr,"{*}v"))
        except ValueError as error:
            raise RuntimeError("정정대조 표시값이 다릅니다. "+addr) from error
    def timestamp(addr,hour,minute):
        expected_time=(datetime(2026,12,7,hour,minute)-datetime(1899,12,30)).total_seconds()/86400
        try:
            return abs(float(read(addr,"{*}v"))-expected_time)<1e-8
        except ValueError:
            return False
    def delta(row):
        require(read(f"G{row}","{*}f")==f"F{row}-E{row}","정정대조 증감식이 다릅니다.")
        value=number(f"G{row}")
        require(value==number(f"F{row}")-number(f"E{row}"),"정정대조 증감액이 다릅니다.")
        return value
    before,after,base,extra=expected
    require("승인 1판" in label("B4") and "승인 2판" in label("B4") and label("C6")=="지급 항목 합계",
            "정정대조의 승인판이나 기준 항목이 다릅니다.")
    require(read("F6","{*}f").replace("'","").replace("$","")=="검산요약!C8"
            and (number("E6"),number("F6"))==(before,after),"정정대조의 합계 연결이 다릅니다.")
    net=delta(6)
    initial={item["code"]: item["amount"] for item in original["items"]}
    require(timestamp("E9",18,30) and timestamp("F9",19,0)
            and read("G9","{*}f")=="ROUND((F9-E9)*1440,0)" and number("G9")==30
            and (number("E10"),number("E11"))==(initial["EXTRA"],initial["OT"])
            and (number("F10"),number("F11"))==(base,extra) and delta(10)+delta(11)==net,
            "정정대조의 입력 전후 값이 다릅니다.")
    minutes=delta(14)
    require(label("C14")=="실근로" and number("E14")==original["minutes"] and minutes==30
            and delta(15)==delta(16)==net and (number("E17"),number("E18"))==(initial["EXTRA"],initial["OT"])
            and (number("F17"),number("F18"))==(base,extra) and delta(17)+delta(18)==net,
            "정정대조의 근로시간이나 항목별 산출액이 다릅니다.")
    return dict(sheet=names[-1],previous=1,current=2,net_won=net,minutes_delta=minutes)

def trial(server, job, directory, driver=native, *, resave=False):
    path=directory/job
    path.mkdir()
    expected=PROFILES[job]
    def http(op,auth=None,file=False,**values):
        conn=HTTPConnection("127.0.0.1",server.server_port,timeout=15)
        headers={'Origin':server.url,'Content-Type':'application/json'}
        if auth:headers.update(auth)
        if op!="login":values.update(request=secrets.token_hex(16),contract=job)
        try:
            conn.request('POST','/api/'+op,json.dumps(values),headers)
            resp=conn.getresponse()
            raw=resp.read()
            require(resp.status==200,f"{op} · HTTP {resp.status}. 이 실행에서 검산을 완료하지 못했습니다.")
            if file:return raw
            if op=="login":
                return {'Cookie':resp.getheader('Set-Cookie').split(';')[0],'X-CSRF-Token':json.loads(raw)['csrf']}
            return json.loads(raw)
        finally:
            conn.close()
    ed,ap=[http('login',role=role,pin=server.pins[role]) for role in ('editor','approver')]
    a,b=service.sample(job)
    originals=[service.sha(a),service.sha(b)]
    resaved=None
    if resave:
        (path/'attendance.xlsx').write_bytes(a)
        (path/'allowance.xlsx').write_bytes(b)
        resaved=driver(path,job,"Pair")
        a,b=(path/'attendance-saved.xlsx').read_bytes(),(path/'allowance-saved.xlsx').read_bytes()
        require(all(x!=y for x,y in zip(originals,[service.sha(a),service.sha(b)])),"재저장한 입력 파일이 없습니다.")
    bid=http("upload",ed,attendance=b64(a),allowance=b64(b),base=0)["id"]
    http("approve",ap,base=0,id=bid)
    raw=http("edit",ed,True,base=1)
    (path/'issued.xlsx').write_bytes(raw)
    editor=driver(path,job,"Edit")
    edited=(path/'returned.xlsx').read_bytes()
    require(raw!=edited,"정정본이 변경되지 않았습니다.")
    new=http("correct",ed,base=1,workbook=b64(edited),reason="시간과 명세 정정")["id"]
    http("approve",ap,base=1,id=new)
    with server.store.tx(False) as db:
        server.store.verify(db)
        rows=db.execute("SELECT a.revision,b.id,b.facts,b.result,b.sources FROM approvals a JOIN batches b ON a.batch=b.id WHERE a.contract=? ORDER BY revision",(job,)).fetchall()
        require([(r[0],r[1]) for r in rows]==[(1,bid),(2,new)],"원장 승인 순서가 다릅니다.")
        require(sorted(json.loads(rows[0][4]))==sorted([service.sha(a),service.sha(b)]),"업로드한 두 서식의 지문이 다릅니다.")
        previous=json.loads(rows[0][3])
        facts=json.loads(rows[1][2])
        result=json.loads(rows[1][3])
        require(service.sha(edited) in json.loads(rows[1][4]),"원본 지문이 다릅니다.")
        event=next(x for x in facts["실제기록"] if x["기록ID"]=="E1207-05")
        lines={l["항목코드"]:l["명세액"] for l in facts["지급항목"]}
        require(event["종료일시"]=="2026-12-07T19:00" and
                (previous["total"],result["total"],lines["EXTRA"],lines["OT"])==expected
                and result["diff"]==0 and not result["issues"],"DB의 종료일시·금액·명세 차이를 확인하세요.")
    report=http("report",ed,True,base=2,id=new)
    (path/'result.xlsx').write_bytes(report)
    with ZipFile(BytesIO(report)) as z:
        sheet=ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
        require(int(sheet.find(".//{*}c[@r='C8']/{*}v").text)==result['total'],"재출력 합계가 다릅니다.")
        comparison=approved_comparison(z,expected,previous)
    verifier=driver(path,job,"Verify")
    proof=dict(contract=job,editor=editor,reader=verifier,closing_time=event['종료일시'],
               input_editor=resaved,original_hashes=originals,db_amounts={key:lines[key] for key in ('EXTRA','OT')},
               rule_hash=server.store.policy[job],verified_at=datetime.now().astimezone().isoformat(timespec='seconds'),
               input_hashes=[service.sha(a),service.sha(b)],edit_hash=service.sha(edited),report_hash=service.sha(report),
               approvals=[1,2],before=expected[0],after=expected[1],delta=expected[1]-expected[0],comparison=comparison,
               difference=result["diff"],insured=result["employee"],institution=result["employer"])
    (path/'evidence.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),"utf8")
    return proof

def main():
    stamp=datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest=ROOT/"excel_checks"/stamp
    dest.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        server=app.LocalServer(service.Service(tmp))
        thread=threading.Thread(target=server.serve_forever,args=(0.04,),daemon=True)
        thread.start()
        try:
            for code in PROFILES:
                row=trial(server,code,dest,resave=True)
                print(f"{code}  {row['before']:,}원 → {row['after']:,}원 · 명세 차이 0원")
        except (OSError,RuntimeError,subprocess.SubprocessError) as exc:
            print("미완료",exc)
            return 1
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
    print("실제 Excel 저장·DB 반영·재출력·정정대조 수식 재계산 완료",dest)
    return 0

if __name__=="__main__":
    raise SystemExit(main())
