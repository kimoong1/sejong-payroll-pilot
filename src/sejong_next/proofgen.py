"""Generate an offline review dossier only from fixed public templates and a completed test run.
No unfiltered log text, environment variables, accounts or ledger paths are serialized.
"""
import csv
from datetime import date
from html import escape
import io
import json
import re
from zipfile import ZIP_DEFLATED,ZipFile,ZipInfo
from evidence import CORE,PARTS,sha

SOURCE="docs/보안통제_검증표.csv"
MAP="docs/증빙연결.csv"
TEMPLATES={SOURCE:"e5c93863f7aeea2e88a7655dd57132a78668bc7b10e8203e03df1aba6cd6f96f",
           MAP:"baec9bc709c261ce35f0c70848d1df6ee545cd79d54f17a378deac1d3f2bd945"}
DEMO=tuple(f"D{i:02d}" for i in range(1,21))
GATES=tuple(f"G{i:02d}" for i in range(1,12))
FORMAT=r"test_[A-Za-z0-9_]+\.[A-Za-z0-9_]+\.test_[A-Za-z0-9_]+"
LINE=re.compile(r"(test_\w+) \(("+FORMAT+r")\) \.\.\. ok",re.ASCII)
def check(ok):
    if not ok:
        raise ValueError("검증표·시험 목록 또는 근거 파일 대조 실패")

def canonical(data):
    return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()

def accepted(log,manifest_count):
    """Reject incomplete summaries, duplicate cases, skips, failures and unrecognized lines."""
    lines=[line for line in log.splitlines() if line]
    check(len(lines)>=6 and lines[0]==f"배포 파일 {manifest_count}개 SHA-256 대조 완료")
    check(lines[-4]=="-"*70 and lines[-2:]==["OK","시험 결과 정상"])
    summary=re.fullmatch(r"Ran ([0-9]+) tests in [0-9]+\.[0-9]+s",lines[-3])
    ids=set()
    for line in lines[1:-4]:
        match=LINE.fullmatch(line)
        check(match and match[2].split(".")[-1]==match[1] and match[2] not in ids)
        ids.add(match[2])
    check(summary and len(ids)>0 and len(ids)==int(summary[1]))
    return ids

def templates(files):
    for name,digest in TEMPLATES.items():
        check(name in files and sha(files[name])==digest)
    def rows(name):
        return list(csv.reader(io.StringIO(files[name].decode("utf-8-sig")),strict=True))
    header,*table=rows(SOURCE)
    names,*mapping=rows(MAP)
    check(len(header)==18 and names==["id","scope","remaining","tests","files"])
    check(all(len(r)==18 and not any(r[10:17]) for r in table))
    check(tuple(r[0] for r in table)==DEMO+GATES)
    check(all(len(r)==5 and r[1] and r[2] and r[4] for r in mapping))
    check(tuple(r[0] for r in mapping)==DEMO)
    return table,{r[0]:r[1:] for r in mapping}

def refs(field):
    values=field.split("|") if field else []
    check(len(set(values))==len(values) and all(v and v.strip()==v for v in values))
    return values

def make_report(files,manifest,log,stage,day):
    check(re.fullmatch("P(?:39|40)",stage) and date.fromisoformat(day).isoformat()==day)
    check(set(files)==set(manifest) and all(sha(v)==manifest[k] for k,v in files.items()))
    checked=accepted(log,len(manifest))
    table,mapping=templates(files)
    linked=set()
    required=set(CORE)|set(TEMPLATES)|{"proofgen.py","docs/N2SF_검토.md","docs/증빙안내.md"}
    items=[]
    for row in table:
        code=row[0]
        check(row[9]==("미점검" if code in DEMO else "심사 전"))
        if code in DEMO:
            scope,remaining,tests,paths=mapping[code]
            tests=refs(tests)
            check(set(tests)<=checked)
            linked.update(tests)
            paths=refs(paths)+["tests/"+name.split(".")[0]+".py" for name in tests]
            status="연결 시험 통과" if tests else "자동시험 미연결"
        else:
            scope="기관이 별도 심사할 항목"
            remaining=row[6]
            tests=[]
            paths=["docs/N2SF_검토.md"]
            status="기관 심사 전"
        paths=sorted(set(paths)|{SOURCE})
        required.update(paths)
        items.append(dict(id=code,topic=row[3],owner=row[5],reference=row[4],original=row[9],
                          status=status,scope=scope,remaining=remaining,expected=row[7],
                          record=row[8],tests=tests,files=paths))
    check(required<=set(manifest))
    check(all(re.fullmatch(r"(?:[A-Za-z0-9가-힣_-]+/)*[A-Za-z0-9가-힣_-]+\.(?:py|cs|md|csv|json|js|html|css|png|hwpx|xlsx|exe|cmd)",k)
              and k not in ("evidence.py","review.zip") for k in required))
    return dict(schema="N2SF-review-1",stage=stage,date=day,scope="가상 자료 · 단일 PC 배포 시험",
                decision="기관 심사 전 · 운영 전환 보류",officialApproval=False,
                testsPassed=len(checked),linkedTests=len(linked),linkedRows=sum(bool(r["tests"]) for r in items),
                pendingReviews=len(GATES),testListSHA256=sha(canonical(sorted(checked))),
                files={n:manifest[n] for n in sorted(required)},controls=items)

def sheet(report):
    output=io.StringIO(newline="")
    writer=csv.writer(output,quoting=csv.QUOTE_ALL)
    writer.writerow(["배포판","시험일","내부 번호","점검 주제","담당 역할","통제 후보·근거","원표 판정",
                     "증빙 상태","시험 범위","남은 확인","통과 조건","필요 증빙","통과한 시험 ID","근거 파일","SHA-256 (파일 순서)"])
    for row in report["controls"]:
        cells=[report["stage"],report["date"]]+[row[k] for k in (
               "id","topic","owner","reference","original","status","scope","remaining","expected","record")]
        cells+=["\n".join(row["tests"]),"\n".join(row["files"]),"\n".join(report["files"][k] for k in row["files"])]
        check(all(all(not part.lstrip().startswith(("=","+","-","@")) and "\t" not in part
                      for part in v.splitlines()) for v in cells))
        writer.writerow(cells)
    return output.getvalue().encode("utf-8-sig")

def dossier(report):
    parts={PARTS[0]:page(report).encode(),PARTS[1]:sheet(report),
           PARTS[2]:json.dumps(report,indent=2,ensure_ascii=False).encode()}
    parts[PARTS[3]]="".join(sha(value)+"  "+name+"\n" for name,value in parts.items()).encode()
    out=io.BytesIO()
    with ZipFile(out,"w") as target:
        for name,content in parts.items():
            info=ZipInfo(name,(2000,1,1,0,0,0))
            info.create_system=0
            info.external_attr=32
            target.writestr(info,content,compress_type=ZIP_DEFLATED)
    return out.getvalue()

def page(report):
    out=["""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none';form-action 'none'">
<title>세종 급여검산 · N²SF 검토 증빙</title><style>
*{box-sizing:border-box}body{margin:0;background:#f2f6fa;color:#162f46;word-break:keep-all;overflow-wrap:anywhere;font:16px/1.65 "Malgun Gothic",sans-serif}
main{max-width:1032px;margin:auto;padding:36px 28px 60px}header{background:#10375b;color:white;border-radius:20px;padding:32px 36px}
header small{color:#a3f4df;font-weight:bold;letter-spacing:.05em}h1{margin:10px 0;font-size:clamp(1.65rem,4vw,2.5rem);line-height:1.3;letter-spacing:-.04em}
h2{margin:36px 0 12px;font-size:1.38rem}p{margin:8px 0}nav{display:flex;gap:16px;flex-wrap:wrap;margin:14px 0 24px}
a{color:#145386;text-decoration-thickness:1px;text-underline-offset:4px}nav a{font-weight:bold}
section,article{border:1px solid #d5e1eb;background:white;border-radius:14px;margin:12px 0;padding:19px 22px}
section{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px}
strong{display:block;font-size:1.5rem;color:#0d5868}h3{margin:0 0 7px;font-size:1.14rem}
b{font-weight:bold;color:#0a6462;margin-right:8px}small{font-size:.89rem;color:#475f75}
.note{background:#fff4df;color:#71410b;border-radius:8px;padding:10px 14px}
details{margin:12px 0 0}summary{cursor:pointer;color:#114e82;font-weight:bold}
code{font:13px/1.45 Consolas,monospace;word-break:break-all;white-space:normal}
li{margin:5px 0}ul{padding-left:20px}dt{font-weight:bold;margin-top:8px}dd{margin:0}dt:target{background:#ffedb8}
@media(max-width:600px){main{padding:16px 12px}header,section,article{padding:16px}section{grid-template-columns:1fr;gap:6px}strong{display:inline;font-size:1.22rem;margin-right:8px}}
@media print{main{padding:0}nav{display:none}article{break-inside:avoid}header,header small{color:#163350;background:white}h2,h3{break-after:avoid}}
</style></head><body><main id="top"><header><small>세종특별자치시교육청 업무 시범판　/　가상 자료</small>
<h1>N²SF 검토 증빙</h1>"""]
    out.append(f'<p>{escape(report["stage"])} · {escape(report["date"])} · 단일 PC 배포 시험</p></header>')
    out.append(f"""<nav><a href="#demo">자체 점검 20</a><a href="#gates">기관 심사 11</a><a href="#files">근거 파일 지문</a></nav>
<section><div><strong>{report["testsPassed"]}건</strong>전체 자동시험 통과</div>
<div><strong>{report["linkedTests"]}건</strong>검증표에 연결한 시험</div>
<div><strong>{report["pendingReviews"]}개</strong>기관 심사 전</div></section>
<p class="note"><b>운영 전환 보류</b> 가상 자료로 실행한 자동시험의 결과입니다. 기관의 통제 충족 여부와 적용 승인은 별도 심사에 남겨 두었습니다.</p>
<p>각 항목에서 남은 확인 사항을 살피고 <b>시험과 근거 보기</b>를 펼치세요. D·G 번호는 내부 검증표의 행 번호입니다. 같은 시험을 여러 행에 연결한 경우 위 집계에는 한 번만 셌습니다.</p>
<h2 id="demo">01　단일 PC 자체 점검</h2><p>{report["linkedRows"]}개 항목에 자동시험을 연결했습니다. 원본 검증표의 판정은 그대로 두었습니다.</p>""")
    anchors={name:"f"+str(i) for i,name in enumerate(report["files"],1)}
    for r in report["controls"]:
        if r["id"]=="G01":
            out.append('<h2 id="gates">02　기관 심사 전</h2><p>기관이 직접 확인할 조건과 준비할 기록입니다. 자동시험 결과로 판정하지 않습니다.</p>')
        v={k:escape(t) for k,t in r.items() if isinstance(t,str)}
        out.append('<article><h3><b>{id}</b> {topic}</h3><small>{owner} · {reference} · 원표 {original}</small>'.format(**v))
        if r["tests"]:
            out.append('<p><b>{status}</b>{scope}</p>'.format(**v))
        out.append('<p class="note"><b>남은 확인</b>{remaining}</p><details><summary>시험과 근거 보기</summary><p>판정 조건　{expected}</p><p>필요 기록　{record}</p>'.format(**v))
        if r["tests"]:
            out.append('<ul>'+''.join('<li><code>'+escape(t)+'</code></li>' for t in r["tests"])+'</ul>')
        out.append(' · '.join('<a href="#'+anchors[k]+'">'+escape(k)+'</a>' for k in r["files"])+'</details></article>')
    out.append('<h2 id="files">03　근거 파일 지문</h2><p>개발자 ZIP의 SejongPilot 폴더를 기준으로 한 상대 경로와 SHA-256입니다. 시험 당시 파일과 대조할 때 사용하세요.</p><article><dl>')
    for name,digest in report["files"].items():
        out.append('<dt id="'+anchors[name]+'">'+escape(name)+'</dt><dd><code>'+escape(digest)+'</code></dd>')
    out.append('</dl></article><a href="#top">처음으로 돌아가기</a></main></body></html>')
    return ''.join(out)
