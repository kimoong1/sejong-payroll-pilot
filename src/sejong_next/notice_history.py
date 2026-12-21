"""S01 보험 통지 대장. 가상 통지 근거와 검산용 엑셀 입력을 구분한다.

12월 원통지는 최초 승인판에서 읽는다. 이후 통지는 서버의 고정된 가상 문서와
대조한다. 이전 달의 금액과 변동액은 시나리오 값이며 급여나 보험 요율이 아니다.
"""
import json
import hmac

ACTION = "가상 고지 등록"
MONTH = "2026-12"
PRIOR = "2026-11"
# 11월 예시 원통지 본인·기관, 12월에 받은 11월분 정정통지의 본인·기관 증감
NOVEMBER = {
    "N01": (142500, 142500, 500, 300),
    "N02": (107850, 107850, 80, 80),
    "N03": (14170, 14170, 20, 20),
    "N04": (27000, 52500, -90, -140),
    "N05": (0, 28800, 0, 200),
}
FIELDS = ("ref","code","label","period","applied","seq","root","previous","employee","employer","reason","proof")
SQL = """
CREATE TABLE IF NOT EXISTS notice_events (
 event INTEGER PRIMARY KEY REFERENCES events(id),
 contract TEXT NOT NULL CHECK(contract IN ('A01','C01')),
 batch INTEGER NOT NULL REFERENCES approvals(batch),
 made TEXT NOT NULL, ref TEXT UNIQUE NOT NULL, code TEXT NOT NULL, label TEXT NOT NULL,
 period TEXT NOT NULL, applied TEXT NOT NULL, seq INTEGER NOT NULL CHECK(seq BETWEEN 1 AND 3),
 root TEXT NOT NULL, previous TEXT, employee INTEGER NOT NULL CHECK(employee >= 0),
 employer INTEGER NOT NULL CHECK(employer >= 0), reason TEXT NOT NULL, proof TEXT UNIQUE NOT NULL,
 seal TEXT NOT NULL, UNIQUE(contract,code,period,seq))
"""


def reference(job, code, month, seq):
    return f"{job}-{code}-{month.replace('-', '')}-{seq}"


def _source(job, original, month, seq, first_batch):
    """노출한 선택지와 저장할 내용을 같은 예시 문서로 재구성한다."""
    code = original["고지ID"]
    ref = reference(job, code, month, seq)
    root = reference(job, code, month, 1)
    previous = reference(job, code, month, seq-1) if seq > 1 else None
    proof = "S01-" + ref
    if month == MONTH:
        employee, employer = original["본인고지액"], original["기관고지액"]
        if seq == 1:
            reason, proof = "최초 승인 고지", f"검산 #{first_batch} · {code}"
        elif seq == 2:
            employee += 0 if code == "N05" else 10
            employer += 10
            reason = "당월 고지액 변경"
        else:
            reason = "당월 고지액 재확인"
    else:
        employee, employer, own, org = NOVEMBER[code]
        reason = {1:"전월 원통지 확인", 2:"전월 고지액 소급 정정", 3:"전월 소급 정정 취소"}[seq]
        if seq == 2:
            employee += own
            employer += org
    return dict(ref=ref, code=code, label=original["보험명"], period=month,
                applied=month if seq == 1 else MONTH, seq=seq, root=root, previous=previous,
                employee=employee, employer=employer, reason=reason, proof=proof)


def _initial(db, job):
    return db.execute("""SELECT a.batch,a.made,b.facts FROM approvals a
        JOIN batches b ON b.id=a.batch AND b.contract=a.contract
        WHERE a.contract=? AND a.revision=1""",(job,)).fetchone()


def _catalog(first):
    if first is None:
        return {}
    rows = json.loads(first["facts"])["보험고지"]
    return {r["고지ID"]:r for r in rows}


def _next(job, origins, latest, first_id, code, month):
    if month not in (MONTH, PRIOR) or code not in origins:
        return None
    prev = latest.get((code,month))
    seq = prev["seq"]+1 if prev else 1
    if seq > 3:
        return None
    return _source(job, origins[code], month, seq, first_id)


def _append(rows, latest, source, batch, made):
    key = source["code"], source["period"]
    previous = latest.get(key, source)
    record = dict(source, batch=batch, made=made,
                  deltaEmployee=source["employee"]-previous["employee"],
                  deltaEmployer=source["employer"]-previous["employer"])
    rows.append(record)
    latest[key] = record


def _initial_rows(job, first, origins):
    rows, latest = [], {}
    for code in sorted(origins):
        _append(rows, latest, _source(job,origins[code],MONTH,1,first["batch"]),
                first["batch"], first["made"])
    return rows, latest


def valid(db, job, tag, audit):
    """검증 전용 경로. 등록 순서대로 원통지와 직전 통지를 다시 찾는다."""
    first = _initial(db,job)
    origins = _catalog(first)
    if first and (set(origins)!=set(NOVEMBER) or any(
            r["귀속월"]!=MONTH or r["차수"]!=1 or r["종류"]!="당월"
            for r in origins.values())):
        return False
    _, latest = _initial_rows(job, first, origins)
    for row in db.execute("""SELECT n.* FROM notice_events n
                          WHERE n.contract=? ORDER BY n.event""", (job,)):
        if not first or not hmac.compare_digest(row["seal"],tag("notice_events",*tuple(row)[:-1])):
            return False
        if audit.pop(row["event"],None)!=("editor",row["made"],row["ref"]):
            return False
        approved = db.execute("SELECT 1 FROM approvals WHERE contract=? AND batch=?",
                              (job,row["batch"])).fetchone()
        expected = _next(job,origins,latest,first["batch"],row["code"],row["period"])
        if not approved or not expected or any(row[k]!=expected[k] for k in FIELDS):
            return False
        latest[(row["code"],row["period"])] = expected
    return True


def view(db, job, approved_id, can_register):
    first = _initial(db,job)
    origins = _catalog(first)
    rows, latest = _initial_rows(job, first, origins)
    for r in db.execute("SELECT * FROM notice_events WHERE contract=? ORDER BY event",(job,)):
        _append(rows,latest,{k:r[k] for k in FIELDS},r["batch"],r["made"])
    choices = []
    if can_register and first:
        for month in (MONTH, PRIOR):
            for code in sorted(origins):
                candidate = _next(job,origins,latest,first["batch"],code,month)
                if candidate:
                    choices.append(candidate)
    mismatch = []
    if approved_id:
        facts = db.execute("SELECT facts FROM batches WHERE id=? AND contract=?",(approved_id,job)).fetchone()
        for line in json.loads(facts[0])["보험고지"]:
            current = latest[line["고지ID"],MONTH]
            if (current["employee"],current["employer"]) != (line["본인고지액"],line["기관고지액"]):
                mismatch.append(line["보험명"])
    retro = [r for r in rows if r["period"]==PRIOR and r["applied"]==MONTH]
    return dict(rows=rows,choices=choices,mismatch=mismatch,
                retroEmployee=sum(r["deltaEmployee"] for r in retro),
                retroEmployer=sum(r["deltaEmployer"] for r in retro),
                canRegister=bool(choices))


def append(db, job, batch, source, log, tag):
    """호출자가 대조한 서버 측 문서만 입력한다. 감사 이벤트와 같은 트랜잭션이다."""
    event, made = log(db,"editor",ACTION,source["ref"])
    values = (event,job,batch,made,*(source[k] for k in FIELDS))
    db.execute("INSERT INTO notice_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (*values,tag("notice_events",*values)))
