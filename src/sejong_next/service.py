"""Single-school, synthetic payroll pilot. Only this layer writes the ledger."""
import base64
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import sqlite3
import time
import basis
import excelio
import notice_history
import payroll
import revision
import scenario
import rounding
import settlement
import leave
import weekly
import school
import intake
import hwpxio
import closing
import access
import recovery
import evidence

ROOT = Path(__file__).resolve().parent
RECOVERY_HASH = "e88ecea96cc1e128c8b7c5cd8a57a091f4770cc69b32b9b4243346ec38375da4"
ACCESS_HASH = "3ac3e2c4b9de60277bc7f54afa983f98dfe7a88badd6d97d5c9f16b043b02d8d"
CLOSING_HASH = "10e8bb44f94305cc0a152713a2d1a2b85300d958de10804324d34a5b34738b75"
HWPX_HASH = "272ce10edea7e39b818d35a1a4f1ead0ce72f0acdd1794cdece75c43c2c4913f"
FORM_HASH = {
    "A01":"7517ccb5f1bf951661d998c1a28d7b32bfe9b7ad970b8bd5d3d8c855c2534918",
    "C01":"e25e092f49c156d8089888305b2f38c9cc507189212b7fb18be75c7bb21ed9c0",
}
INTAKE_HASH = "cd79e19f6dbe585b65ee02b40754acd61c087338df67163d510f78a68dcc0b66"
SCHOOL_HASH = "d0f3191f5dcc347d2141121cda85db2c3f0c21ac3eae1622d08cb692d2a7f588"
WEEKLY_HASH = "ecf924f561b186ef9843e6236ff2423b969ad1c2395ec53e61415a33ef4cda45"
LEAVE_HASH = "02e11ee717e8607e46bae4266c033a87d38be015136d9d8d60579a1212c7a232"
SETTLEMENT_HASH = "10ca3e99e96fbb8199db1a91708caa3e44f06692e41fe008e7f8847d0b7221fd"
ROUNDING_HASH = "126484da24d5b8e15e913ef6f26343863b5b6e6d76e74858cea44f032098c5ae"
SCENARIO_HASH = "0db7ce97f5ebb0377c4edc218c098b9de19070c4caa6daa285fb16c767885d72"
CODES = {"A01": "사무행정실무원", "C01": "조리실무사"}
ROLES = {"editor": "입력 담당자", "approver": "승인 담당자"}
DECISION_REASONS = {"withdraw":("입력 오류","잘못된 파일","정정 취소"),
                    "reject":("근태 재확인","명세 재확인","증빙 보완")}
DECISION_ACTION = {"withdraw":"정정안 철회","reject":"정정안 반려"}
DECISION_ROLE = {"withdraw":"editor","reject":"approver"}
LIMIT = 2 * 1024 * 1024
KST = timezone(timedelta(hours=9))
SQL = """
CREATE TABLE IF NOT EXISTS batches (
 id INTEGER PRIMARY KEY, contract TEXT NOT NULL CHECK(contract IN ('A01','C01')),
 base INTEGER NOT NULL, actor TEXT NOT NULL, origin TEXT NOT NULL, made TEXT NOT NULL,
 policy TEXT NOT NULL, sources TEXT NOT NULL, facts TEXT NOT NULL, result TEXT NOT NULL,
 digest TEXT NOT NULL, seal TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS approvals (
 contract TEXT NOT NULL, revision INTEGER NOT NULL, batch INTEGER UNIQUE NOT NULL REFERENCES batches(id),
 actor TEXT NOT NULL, made TEXT NOT NULL, seal TEXT NOT NULL, PRIMARY KEY(contract,revision));
CREATE TABLE IF NOT EXISTS closed (
 contract TEXT PRIMARY KEY, revision INTEGER NOT NULL, made TEXT NOT NULL, seal TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS exports (
 token_hash TEXT PRIMARY KEY, contract TEXT NOT NULL, rev INTEGER NOT NULL, recipient TEXT NOT NULL,
 expires INTEGER NOT NULL, consumed INTEGER NOT NULL DEFAULT 0, seal TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS requests (
 actor TEXT, req TEXT, payload TEXT, batch INTEGER REFERENCES batches(id), seal TEXT NOT NULL, PRIMARY KEY(actor,req));
CREATE TABLE IF NOT EXISTS events (
 id INTEGER PRIMARY KEY, made TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
 subject TEXT NOT NULL, previous TEXT NOT NULL, seal TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decisions (
 batch INTEGER PRIMARY KEY REFERENCES batches(id),
 op TEXT NOT NULL CHECK(op IN ('withdraw','reject')),
 actor TEXT NOT NULL, reason TEXT NOT NULL, made TEXT NOT NULL,
 event INTEGER NOT NULL UNIQUE REFERENCES events(id), seal TEXT NOT NULL);
"""


class Problem(Exception):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


class RecoveryProblem(Problem):
    def __init__(self,kind):
        self.kind=kind
        super().__init__(str(recovery.Fault(kind)),503)


@contextmanager
def recovery_guard():
    if not _matches_module("recovery.py",RECOVERY_HASH):
        raise RecoveryProblem("invalid")
    try:
        yield
    except recovery.Fault as exc:
        raise RecoveryProblem(exc.kind) from None


def need(ok, message, status=422):
    if not ok:
        raise Problem(message, status)


def now():
    return datetime.now(KST).isoformat(timespec="seconds")


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def _matches_module(name, expected):
    try:
        return sha((ROOT/name).read_bytes())==expected
    except OSError:
        return False


def scenario_ready():
    return _matches_module("scenario.py",SCENARIO_HASH)


def rounding_ready():
    return _matches_module("rounding.py",ROUNDING_HASH)


def settlement_ready():
    return _matches_module("settlement.py",SETTLEMENT_HASH)


def leave_ready():
    return _matches_module("leave.py",LEAVE_HASH)


def weekly_ready():
    return settlement_ready() and _matches_module("weekly.py",WEEKLY_HASH)


def blob(v):
    need(isinstance(v, str) and 0 < len(v) <= (LIMIT+2)//3*4, "파일당 2MiB 이하의 엑셀을 선택하세요.")
    try:
        raw = base64.b64decode(v, validate=True)
    except (TypeError, ValueError):
        raise Problem("첨부한 파일을 다시 선택하세요.")
    need(0 < len(raw) <= LIMIT, "파일 크기를 확인하세요.")
    return raw


def sample(c):
    need(c in CODES, "가상 계약을 선택하세요.")
    d = ROOT / "samples"
    if c == "C01":
        d /= "kitchen"
    return tuple(next(d.glob(prefix + "*.xlsx")).read_bytes() for prefix in ("01_", "02_"))


def allowed_data(data, fixture):
    """Only numeric/date fields can differ from the public synthetic profile."""
    need(data["meta"] == fixture["meta"], "가상 기관·계약·귀속월·묶음·서식이 일치하지 않습니다.")
    for table, key, editable in (
        ("근무계획", "계획ID", set()),
        ("실제기록", "기록ID", {"시작일시", "종료일시"}),
        ("지급항목", "지급행ID", {"명세액", "기지급액"}),
        ("보험고지", "고지ID", {"본인고지액", "기관고지액"}),
    ):
        ref = {line[key]: line for line in fixture[table]}
        seen = set()
        for row in data[table]:
            rid = row[key]
            need(rid in ref and rid not in seen, table+"의 행 ID가 중복되었거나 일치하지 않습니다.")
            seen.add(rid)
            for k, v in row.items():
                if k not in editable:
                    need(v == ref[rid][k], table+"의 고정값에 변경이 있습니다. 가상 예제를 확인하세요.")
                elif k.endswith("일시"):
                    need(isinstance(v,str) and re.fullmatch(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}",v),
                         "날짜와 시각을 분 단위로 입력하세요.")
                else:
                    need((v is None and table == "보험고지") or (type(v) is int and 0 <= v < 100_000_000),
                         table+"의 가상 금액 범위를 확인하세요.")
        need(table == "보험고지" or seen == set(ref), table+"의 필수 행이 누락됐습니다.")
        data[table].sort(key=lambda r:r[key])


# Both the browser and the downloaded report read the signed approval referenced
# by this batch, even if later approvals or a closure exist for the same job.
COMPARISON_QUERY = """
    SELECT b.*, a.revision, a.actor AS reviewer, orig.facts AS base_facts, orig.result AS base_result,
           orig.policy AS base_policy, orig.id AS base_id
    FROM batches AS b
    LEFT JOIN approvals AS a ON a.batch=b.id AND a.contract=b.contract
    LEFT JOIN approvals AS ref ON ref.contract=b.contract AND ref.revision=b.base
    LEFT JOIN batches AS orig ON orig.id=ref.batch AND orig.contract=b.contract AND orig.id<b.id
"""


def batch_changes(row, result):
    if not row["base"]:
        return None
    need(row["base_facts"] and row["policy"]==row["base_policy"],
         "정정 기준 승인판의 계약과 산정 규칙을 확인하세요.",503)
    try:
        return revision.compare(row["base"],json.loads(row["base_facts"]),
            json.loads(row["facts"]),json.loads(row["base_result"]),result)
    except (ValueError,TypeError,KeyError,IndexError):
        raise Problem("승인판과 정정 내역을 비교할 수 없습니다. 원장을 확인하세요.",503) from None


CORRECTION_REASONS = {
    frozenset({"근태"}): "시간 정정",
    frozenset({"수당"}): "명세 보완",
    frozenset({"근태","수당"}): "시간과 명세 정정",
    frozenset({"보험"}): "보험 고지 정정",
    frozenset({"근태","보험"}): "시간과 보험 정정",
    frozenset({"수당","보험"}): "명세와 보험 정정",
    frozenset({"근태","수당","보험"}): "시간·명세·보험 정정",
}


def correction_reason(before, after):
    """Use the same actual field changes as the review screen, ignoring unchanged cells."""
    groups=frozenset(line["group"] for line in revision.input_changes(before,after))
    need(groups,"변경된 값이 없습니다. 정정입력의 노란 칸을 확인하세요.")
    need(groups in CORRECTION_REASONS,"정정할 수 있는 항목을 확인하세요.")
    return CORRECTION_REASONS[groups]


class Service:
    def __init__(self, directory):
        need(_matches_module("access.py",ACCESS_HASH),"담당자 기준 파일을 확인하세요.",503)
        self.home = Path(directory).resolve()
        self.home.mkdir(parents=True, exist_ok=True)
        self.dbfile = self.home/"demo.sqlite3"
        key = self.home/"integrity.key"
        with recovery_guard(),recovery.storage():
            fresh=not key.exists() and not self.dbfile.exists()
            if fresh:
                recovery.check(not recovery.present(self.home),"ledger")
                with key.open("xb") as f:
                    f.write(secrets.token_bytes(32))
            else:
                recovery.check(key.is_file() and self.dbfile.is_file()
                               and not key.is_symlink() and not self.dbfile.is_symlink(),"ledger")
            self.secret = key.read_bytes()
        need(len(self.secret)==32,"검증 키를 확인하세요.",503)
        self.editkey = hmac.digest(self.secret, b"workbook-v1", "sha256")
        self.seed = {c:json.loads((ROOT/"data"/(c+".json")).read_text("utf8")) for c in CODES}
        self.policy = {c:sha(dump(p)+sha((ROOT/"payroll.py").read_bytes())) for c,p in self.seed.items()}
        self.fixtures = {c:excelio.read_pair(*sample(c)) for c in CODES}
        for c,f in self.fixtures.items():
            need(f["meta"][:3] == ["S01",c,"2026-12"] and self.seed[c]["wage"]["production_enabled"] is False,
                 "승인된 가상 자료가 아닙니다.",503)
        self.preview={c:self._preview(c) for c in CODES if basis.assess(self.seed[c],self.policy[c])["ok"]}
        # Validate an older ledger before upgrading it. Keep DDL, the version
        # change and validation in a single transaction (no implicit commit).
        with self.tx(initial=True,fresh=fresh) as db:
            version=db.execute("PRAGMA user_version").fetchone()[0]
            if version==recovery.VERSION:
                return
            need((fresh and version==0) or (not fresh and version in (1,2,3,4)),"DB 판이 맞지 않습니다.",503)
            if version:
                self.verify(db)
                # Hold the writer reservation while the old schema is still
                # readable. A failed copy or restore check cancels the upgrade.
                import maintenance
                _,_,matched=maintenance.run("backup",self.home)
                need(matched,"이전 원장의 복원 검증을 확인하세요.",503)
            for statement in SQL.split(";"):
                if statement.strip():
                    db.execute(statement)
            db.execute(notice_history.SQL)
            for table in ("batches","approvals","events","closed","requests","decisions","notice_events"):
                for action in ("UPDATE","DELETE"):
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS guard_{table}_{action} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'immutable'); END;")
            db.execute("PRAGMA user_version=5")
            self.verify(db)

    @contextmanager
    def tx(self, write=True, *, initial=False, fresh=False):
        """Compare before access. Stage changes to the separate file in this same transaction."""
        with recovery_guard():
            with recovery.storage():
                recovery.check(not self.dbfile.is_symlink() and
                               (fresh or self.dbfile.is_file()),"ledger")
                mode="rwc" if fresh else "rw"
                con=sqlite3.connect(self.dbfile.as_uri()+"?mode="+mode,uri=True,
                                    timeout=6,isolation_level=None)
            con.row_factory=sqlite3.Row
            created=[]
            rolled_back=False
            try:
                con.execute("PRAGMA foreign_keys=ON")
                con.execute("PRAGMA trusted_schema=OFF")
                if not write:
                    con.execute("PRAGMA query_only=ON")
                con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                version=con.execute("PRAGMA user_version").fetchone()[0]
                initialize=version!=recovery.VERSION
                previous=None
                if initialize:
                    recovery.check(initial and not recovery.present(self.home),"previous")
                else:
                    recovery.open_reference(con,self.home,readonly=not write)
                    previous=recovery.require_match(con,self.tag)
                    self.verify(con)
                yield con
                if write and (initialize or con.total_changes):
                    self.verify(con)
                    if initialize:
                        recovery.open_reference(con,self.home,create=True,created=created)
                    recovery.publish(con,self.tag,previous)
                with recovery.storage():
                    con.commit()
            except BaseException:
                con.rollback()
                rolled_back=True
                raise
            finally:
                con.close()
                if rolled_back and created:
                    recovery.discard_empty(created)

    def tag(self, *args):
        return hmac.new(self.secret, dump(args).encode(), "sha256").hexdigest()

    def _account(self,actor,body=None):
        """Check the server's grant at every data boundary, including read-only requests."""
        need(_matches_module("access.py",ACCESS_HASH),"담당자 기준 파일을 확인하세요.",503)
        need(access.allowed(actor) and all(self.seed[c].get("org_id")==actor.org
             and self.fixtures[c]["meta"][0]==actor.org for c in CODES),
             "담당 학교와 사용자 권한을 확인하세요.",403)
        need(type(body) is not dict or not access.SCOPE_FIELDS.intersection(body),
             "사용자와 학교는 로그인 정보로 확인합니다.",403)
        return actor

    def log(self, db, actor, action, subject=""):
        actor="guest" if actor=="guest" else self._account(actor).key
        prev = db.execute("SELECT id,seal FROM events ORDER BY id DESC LIMIT 1").fetchone()
        fields = (prev[0]+1 if prev else 1, now(), actor, action, str(subject), prev[1] if prev else "0")
        db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?)",(*fields,self.tag("event",*fields)))
        return fields[:2]

    def record(self, actor, action, subject=""):
        with self.tx() as db:
            self.log(db,actor,action,subject)

    def verify(self, db):
        msg = "원장 또는 감사 기록의 무결성 검사 실패. 사용을 중단하고 백업을 확인하세요."
        previous = "0"
        decisions={}
        notices={}
        for idx,row in enumerate(db.execute("SELECT * FROM events ORDER BY id"),1):
            need(row["id"]==idx and row["previous"]==previous and
                 hmac.compare_digest(row["seal"],self.tag("event",*tuple(row)[:-1])),msg,503)
            need(access.recorded_role(row["actor"]),msg,503)
            previous=row["seal"]
            if row["action"] in DECISION_ACTION.values():
                decisions[idx]=(row["actor"],row["made"],row["action"],row["subject"])
            if row["action"]==notice_history.ACTION:
                notices[idx]=(access.recorded_role(row["actor"]),row["made"],row["subject"])
        for name in ("batches","approvals","closed","exports","requests"):
            for row in db.execute("SELECT * FROM "+name):
                need(hmac.compare_digest(row["seal"], self.tag(name,*tuple(row)[:-1])),msg,503)
                actor=row["recipient"] if name=="exports" else row["actor"] if name!="closed" else None
                if name!="closed":
                    permitted={"batches":("editor",),"approvals":("approver",),"exports":("editor",),
                               "requests":("editor","approver")}[name]
                    need(access.recorded_role(actor) in permitted,msg,503)
        for row in db.execute("""SELECT b.actor,a.actor FROM approvals a JOIN batches b ON b.id=a.batch"""):
            submit,approve=row
            legacy=submit=="editor" and approve=="approver"
            reviewer=access.RECORDS.get(approve)
            need(legacy or (reviewer and access.independent(submit,reviewer)),msg,503)
        need(not db.execute("PRAGMA foreign_key_check").fetchone(), msg,503)
        version=db.execute("PRAGMA user_version").fetchone()[0]
        exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='decisions'").fetchone()
        has_notices=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='notice_events'").fetchone()
        need(version in (1,2,3,4,5) and bool(exists)==(version>=2) and bool(has_notices)==(version>=3),msg,503)
        if version>=3:
            for contract in CODES:
                need(notice_history.valid(db,contract,self.tag,notices),msg,503)
        need(not notices,msg,503)
        if version>=2:
            for row in db.execute("SELECT * FROM decisions"):
                op=row["op"]
                need(op in DECISION_ROLE and access.recorded_role(row["actor"])==DECISION_ROLE[op]
                     and row["reason"] in DECISION_REASONS[op]
                     and hmac.compare_digest(row["seal"],self.tag("decisions",*tuple(row)[:-1]))
                     and decisions.pop(row["event"],None)==(row["actor"],row["made"],DECISION_ACTION[op],str(row["batch"])),msg,503)
            invalid=db.execute("""SELECT 1 FROM decisions d JOIN batches b ON b.id=d.batch
                LEFT JOIN approvals a ON a.batch=d.batch
                LEFT JOIN approvals src ON src.contract=b.contract AND src.revision=b.base
                WHERE a.batch IS NOT NULL OR b.base<=0 OR src.batch IS NULL OR src.batch>=b.id LIMIT 1""").fetchone()
            need(not invalid,msg,503)
        need(not decisions,msg,503)
        return True

    @staticmethod
    def head(db,c):
        row=db.execute("SELECT revision,batch FROM approvals WHERE contract=? ORDER BY revision DESC LIMIT 1",(c,)).fetchone()
        return tuple(row) if row else (0,None)

    @staticmethod
    def latest_id(db,c):
        # Both issuance and receipt read this inside BEGIN IMMEDIATE. A pending
        # or held submission advances this id even if the approval is unchanged.
        return db.execute("SELECT max(id) FROM batches WHERE contract=?",(c,)).fetchone()[0]

    @staticmethod
    def active_id(db,latest,approved):
        # A decision restores the approved head, never a superseded draft.
        if db.execute("SELECT 1 FROM decisions WHERE batch=?",(latest,)).fetchone():
            return approved
        return latest

    @staticmethod
    def check_cursor(body,latest):
        if "cursor" in body:
            need(type(body["cursor"]) is int and body["cursor"]==latest,
                 "검산 이력이 바뀌었습니다. 새로고침한 뒤 다시 확인하세요.",409)

    @staticmethod
    def locked(db,c):
        return bool(db.execute("SELECT 1 FROM closed WHERE contract=?",(c,)).fetchone())

    def _preview(self,c):
        calculated=payroll.calculate(self.fixtures[c],self.seed[c])
        fixed=[dict(label=line["label"],amount=line["amount"]) for line in calculated["items"]
               if line["code"] in {"BASE","MEAL","ADMIN","RISK","HYGIENE","SERVICE"}]
        need(sum(row["amount"] for row in fixed)==calculated["monthly_regular"],"월 고정액을 다시 확인하세요.",503)
        return {"fixed":fixed,"monthly":calculated["monthly_regular"]}

    def _require_basis(self,c):
        current=basis.assess(self.seed[c],self.policy[c])
        need(current["ok"] is True,current["reason"],412)

    def _school(self,db,criteria,ledgers):
        """Caller verifies the same open transaction used for the display/export."""
        need(_matches_module("school.py",SCHOOL_HASH),"학교 집계 모듈을 확인하세요.",412)
        rows,versions=[],[]
        for c,job in CODES.items():
            seed=self.seed[c]
            need(criteria[c]["ok"] and (seed["org_id"],seed["month"],seed["contract_id"])==
                 (school.ORG,school.MONTH,c),"학교와 계약별 적용 기준을 확인하세요.",412)
            revision_no,batch=self.head(db,c)
            latest=self.latest_id(db,c)
            active=self.active_id(db,latest,batch)
            pending_id=active if active!=batch else None
            approved=self._reproduce(db,c,batch,revision_no) if batch else None
            issues=0
            if pending_id is not None:
                base=db.execute("SELECT base FROM batches WHERE id=? AND contract=?",
                                (pending_id,c)).fetchone()
                need(base and base[0]==revision_no,"미결 검산의 기준판을 확인하세요.",412)
                issues=len(self._reproduce(db,c,pending_id,0)["issues"])
            notices=ledgers[c]
            try:
                rows.append(school.contract_row(c,job,revision_no,batch,approved,self.locked(db,c),
                                                pending_id,issues,len(notices["mismatch"])))
            except ValueError as exc:
                raise Problem(str(exc),412) from None
            # A rejection can restore exactly the former displayed totals. Keep
            # the latest submission and notice history in the export cursor too.
            versions.append((c,latest,self.policy[c],sha(dump(notices["rows"]))))
        result=school.summarize(rows)
        result["snapshot"]=self.tag("school-v1",SCHOOL_HASH,versions,result)
        return result

    def _closing_row(self,db,c,criterion,notices):
        """The caller owns a verified transaction. An unapproved draft cannot supply money."""
        rev,bid=self.head(db,c)
        latest=self.latest_id(db,c)
        active=self.active_id(db,latest,bid)
        locked=self.locked(db,c)
        seed=self.seed[c]
        basis_ok=(criterion["ok"] is True and
                  (seed.get("org_id"),seed.get("month"),seed.get("contract_id"))==(closing.ORG,closing.MONTH,c))
        live=post=None
        valid=settlement_ready()
        if basis_ok:
            try:
                if active and active!=bid:
                    base=db.execute("SELECT base FROM batches WHERE id=? AND contract=?",(active,c)).fetchone()
                    need(base and base[0]==rev,"미결 정정안의 기준 승인판을 확인하세요.",412)
                    live=self._reproduce(db,c,active,0)
                if bid:
                    approved=self._reproduce(db,c,bid,rev)
                    need(approved["real_payroll_enabled"] is False and approved["diff"]==0,
                         "시범 검산과 명세액을 확인하세요.",412)
                    if active==bid:
                        live=approved
                    if valid:
                        facts=json.loads(db.execute("SELECT facts FROM batches WHERE id=? AND contract=?",
                                                    (bid,c)).fetchone()[0])
                        detail=settlement.analyze(seed,facts,approved,bid,rev)
                        need(detail["total"]==approved["total"] and
                             detail["reportedPaid"]==sum(item["paid"] for item in approved["items"]),
                             "승인판과 정산표가 다릅니다.",412)
                        post=closing.settlement_summary(detail,c,bid,rev)
            except Problem as exc:
                if exc.status!=412:
                    raise
                valid=False
            except (ValueError,TypeError,KeyError,IndexError,ArithmeticError,AttributeError):
                valid=False
        try:
            row=closing.contract_row(c,CODES[c],rev,bid,latest,active,locked,basis_ok,valid,live,notices,post)
        except ValueError:
            raise Problem("계약별 점검 상태를 확인하세요.",412) from None
        # The same amount may reappear after a notice restoration or withdrawal.
        # Include their generation and the complete notice chain, not just totals.
        fingerprint=self.tag("closing-row-v1",CLOSING_HASH,SETTLEMENT_HASH,c,
                             self.policy[c],criterion,notices["rows"],active,row)
        if row["canClose"]:
            row["snapshot"]=fingerprint
        return row,fingerprint

    def _closing(self,db,criteria,ledgers):
        need(_matches_module("closing.py",CLOSING_HASH),"마감 점검 모듈을 확인하세요.",412)
        rows,versions=[],[]
        for c in CODES:
            row,stamp=self._closing_row(db,c,criteria[c],ledgers[c])
            rows.append(row)
            versions.append(stamp)
        result=closing.summarize(rows)
        result["snapshot"]=self.tag("closing-school-v1",versions,result)
        return result

    def _check_close(self,db,c,bid,body):
        need(_matches_module("closing.py",CLOSING_HASH) and settlement_ready(),
             "마감 점검과 지급일 정산 모듈을 확인하세요.",412)
        criterion=basis.assess(self.seed[c],self.policy[c])
        need(criterion["ok"],"산정 근거를 다시 확인하세요.",412)
        row,_=self._closing_row(db,c,criterion,notice_history.view(db,c,bid,False))
        need(row["canClose"],"마감 전 점검표의 보류 항목을 확인하세요.",409)
        token=body.get("closingSnapshot")
        need(type(body.get("cursor")) is int and type(token) is str and
             re.fullmatch("[0-9a-f]{64}",token) and hmac.compare_digest(row["snapshot"],token),
             "점검 이후 계약 상태가 바뀌었습니다. 마감 전 점검표를 다시 확인하세요.",409)

    def status(self, actor):
        actor=self._account(actor)
        role=actor.role
        with self.tx(False) as db:
            items=[]
            heads={c:self.head(db,c) for c in CODES}
            cursors={c:self.latest_id(db,c) for c in CODES}
            active={c:self.active_id(db,cursors[c],heads[c][1]) for c in CODES}
            locked={c:self.locked(db,c) for c in CODES}
            criteria={c:basis.assess(self.seed[c],self.policy[c]) for c in CODES}
            ledgers={}
            for code,(_,approved) in heads.items():
                editable=(criteria[code]["ok"] and role=="editor" and approved is not None and approved==active[code]
                          and not locked[code] and self._current_policy(db,code,approved))
                ledgers[code]=notice_history.view(db,code,approved,editable)
            decisions={r["batch"]:{k:r[k] for k in ("op","actor","reason","made")} for r in db.execute("SELECT * FROM decisions")}
            for decision in decisions.values():
                decision["actor"]=access.recorded_role(decision["actor"])
            for row in db.execute(COMPARISON_QUERY+" ORDER BY b.id DESC"):
                c=row["contract"]
                rev,_=heads[c]
                item={k:row[k] for k in ("id","contract","made","origin","revision","base")}
                item["result"]=json.loads(row["result"])
                item["changes"]=batch_changes(row,item["result"])
                item["current"]=row["policy"]==self.policy[c]
                item["decision"]=decisions.get(row["id"])
                item["latest"]=row["id"]==active[c]
                pending=item["latest"] and row["base"]==rev and not item["revision"] and not locked[c] and not item["decision"]
                item["submittedBy"]=access.recorded_user(row["actor"])
                item["approvedBy"]=access.recorded_user(row["reviewer"])
                item["legacyPending"]=bool(pending and not item["submittedBy"])
                item["canResolve"]=bool(pending and rev>0)
                item["eligible"]=bool(not item["legacyPending"] and criteria[c]["ok"] and pending and item["current"] and not item["result"]["issues"]
                                      and not ledgers[c]["mismatch"])
                items.append(item)
            profiles={}
            trial_ready=scenario_ready()
            methods_ready=rounding_ready()
            dates_ready=settlement_ready()
            examples_ready=leave_ready()
            calendar_ready=weekly_ready()
            for c,label in CODES.items():
                rev,bid=heads[c]
                preview=(self.preview.get(c) or self._preview(c)) if criteria[c]["ok"] else None
                profiles[c]=dict(label=label,revision=rev,batch=bid,cursor=cursors[c],closed=locked[c],policy=self.policy[c][:12],
                                 preview=preview,noticeLedger=ledgers[c],basis=criteria[c],
                                 settlementReady=criteria[c]["ok"] and dates_ready,
                                 leaveReady=criteria[c]["ok"] and examples_ready,
                                 weeklyReady=criteria[c]["ok"] and calendar_ready,
                                 scenarios=scenario.options() if criteria[c]["ok"] and trial_ready else [],
                                 roundingMethods=rounding.options() if criteria[c]["ok"] and methods_ready else [])
            events=[access.event(r) for r in db.execute("SELECT id, made,actor,action,subject FROM events ORDER BY id DESC LIMIT 80")]
            ok=db.execute("PRAGMA quick_check").fetchone()[0]=="ok"
            try:
                summary=self._school(db,criteria,ledgers)
            except Problem as exc:
                if exc.status!=412:
                    raise
                # A blocked basis must not prevent reading the historical ledger.
                summary=None
            try:
                checklist=self._closing(db,criteria,ledgers)
            except Problem as exc:
                if exc.status!=412:
                    raise
                checklist=None
            return dict(role=role,identity=actor.public(),recovery=recovery.public(db),profiles=profiles,history=items,events=events,integrity=ok,school=summary,closing=checklist,
                        decisionReasons={k:list(v) for k,v in DECISION_REASONS.items()},
                        count=db.execute("SELECT count(*) FROM events").fetchone()[0])

    def insert(self,db,c,data,origin,sources,rev,actor):
        need(self._account(actor).role=="editor","입력 담당자를 확인하세요.",403)
        allowed_data(data,self.fixtures[c])
        facts=dump(data)
        digest=sha(facts+self.policy[c])
        old=db.execute("""SELECT b.digest,d.batch,b.actor FROM batches b LEFT JOIN decisions d ON d.batch=b.id
                          WHERE b.contract=? AND b.base=? ORDER BY b.id DESC LIMIT 1""",(c,rev)).fetchone()
        need(not old or old[1] is not None or old[0]!=digest or (rev==0 and old[2]=="editor"),"이미 접수한 내용입니다. 검산 이력에서 확인하세요.",409)
        result=payroll.calculate(data,self.seed[c])
        next_id=db.execute("SELECT coalesce(max(id),0)+1 FROM batches").fetchone()[0]
        fields=(next_id,c,rev,actor.key,origin,now(),self.policy[c],dump(sources),facts,dump(result),digest)
        db.execute("INSERT INTO batches VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(*fields,self.tag("batches",*fields)))
        self.log(db,actor,origin,next_id)
        return next_id

    def hwpx(self,actor,op,body):
        """The only accepted Hancom form is paired with a validated Excel attendance."""
        actor=self._account(actor,body)
        role=actor.role
        need(role=="editor","입력 담당자로 접속하세요.",403)
        need(op in ("hwpx-form","hwpx-preview","hwpx-submit"),"작업을 확인하세요.",404)
        fields={"contract"}
        commit=op=="hwpx-submit"
        if op!="hwpx-form":
            fields.update(("attendance","allowance"))
        if commit:
            fields.update(("snapshot","request"))
        need(type(body) is dict and set(body)==fields,"한글 명세서 접수 항목을 확인하세요.")
        c=body["contract"]
        need(isinstance(c,str) and c in CODES,"가상 계약을 선택하세요.")
        need(_matches_module("hwpxio.py",HWPX_HASH),"한글 명세서 판독 모듈을 확인하세요.",412)
        folder=ROOT/"samples"/("kitchen" if c=="C01" else "")
        try:
            template=(folder/"03_가상수당명세서_2026-12.hwpx").read_bytes()
        except OSError:
            raise Problem("배포한 한글 서식을 확인하세요.",412) from None
        need(sha(template)==FORM_HASH[c],"한글 서식 기준 파일을 확인하세요.",412)
        if op=="hwpx-form":
            with self.tx(False) as db:
                self._require_basis(c)
            return template
        if commit:
            key,token=body["request"],body["snapshot"]
            need(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"요청 키를 확인하세요.")
            need(isinstance(token,str) and re.fullmatch("[a-f0-9]{64}",token),"미리보기를 다시 확인하세요.",409)
        att,pay=blob(body["attendance"]),blob(body["allowance"])
        sources=[sha(att),sha(pay)]
        try:
            attendance=excelio.read_input(att)
            allowance=hwpxio.read(pay,template,self.fixtures[c])
            data=excelio.join_inputs(attendance,allowance)
        except hwpxio.FormError as exc:
            raise Problem(str(exc)) from None
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError):
            raise Problem("선택한 직종의 엑셀 근태표와 한글 수당명세서를 확인하세요.") from None
        allowed_data(data,self.fixtures[c])
        with self.tx(commit) as db:
            if commit:
                payload=sha(dump((op,c,key,token,sources)))
                prior=db.execute("SELECT payload,batch FROM requests WHERE actor=? AND req=?",(actor.key,key)).fetchone()
                if prior:
                    need(prior[0]==payload,"다른 내용으로 사용한 요청 키입니다.",409)
                    return {"id":prior[1]}
            self._require_basis(c)
            need(not self.locked(db,c),"마감된 계약입니다. 처리 이력을 확인하세요.",409)
            need(self.head(db,c)==(0,None),"승인한 계약입니다. 엑셀 정정본을 발행해 주세요.",409)
            need(self.latest_id(db,c) is None,"이미 접수한 계약입니다. 처리 이력을 확인하세요.",409)
            try:
                result=payroll.calculate(data,self.seed[c])
            except ValueError:
                raise Problem("근태 기록과 수당·보험 입력값을 확인하세요.") from None
            issues=result["issues"]
            stamp=None if issues else self.tag("hwpx-v2",actor.key,c,HWPX_HASH,FORM_HASH[c],self.policy[c],sources,sha(dump(data)))
            if not commit:
                return dict(ok=not issues,contract=c,job=CODES[c],month=data["meta"][2],
                     items=len(data["지급항목"]),notices=len(data["보험고지"]),total=result["total"],
                     employee=result["employee"],employer=result["employer"],issues=issues,snapshot=stamp)
            need(stamp and hmac.compare_digest(stamp,token),"미리보기와 다른 자료입니다. 다시 검산하세요.",409)
            bid=self.insert(db,c,data,"한글 명세서 접수",sources,0,actor)
            values=(actor.key,key,payload,bid)
            db.execute("INSERT INTO requests VALUES(?,?,?,?,?)",(*values,self.tag("requests",*values)))
            return {"id":bid}

    def _bulk_check(self,db,view,jobs,digests,actor):
        """Check *all* pairs under one ledger snapshot. Never save a preview."""
        errors=view["errors"]
        versions=[]
        for pair in view["pairs"]:
            c=pair["contract"]
            pair["job"]=CODES[c]
            _,_,data=jobs[c]
            latest=self.latest_id(db,c)
            revision_no,batch=self.head(db,c)
            closed=self.locked(db,c)
            versions.append((c,self.policy[c],latest,revision_no,batch,closed))
            if closed:
                errors.append(dict(index=0,contract=c,message="이미 마감한 계약입니다. 검산 이력을 확인하세요."))
            elif batch is not None:
                errors.append(dict(index=0,contract=c,message="이미 승인한 계약입니다. 정정본을 발행해 주세요."))
            elif latest is not None:
                errors.append(dict(index=0,contract=c,message="이미 접수한 계약입니다. 검산 이력에서 확인하세요."))
            try:
                self._require_basis(c)
                allowed_data(data,self.fixtures[c])
                result=payroll.calculate(data,self.seed[c])
            except Problem as exc:
                errors.append(dict(index=0,contract=c,message=str(exc)))
            except ValueError:
                errors.append(dict(index=0,contract=c,message="근무 시간과 명세·고지의 입력 형식을 확인하세요."))
            else:
                errors.extend(dict(index=0,contract=c,message=issue) for issue in result["issues"])
        # Even a structurally valid pair must not leak through a partial parse.
        need(errors or (view["ok"] and len(jobs)*2==len(digests) and
             [r["contract"] for r in view["pairs"]]==sorted(jobs)),
             "파일의 계약별 짝을 다시 확인하세요.")
        view["ok"]=not errors
        view["snapshot"]=None if errors else self.tag("bulk-v2",actor.key,INTAKE_HASH,digests,versions)
        return view

    def bulk(self,actor,op,body):
        """Only initial submissions. Re-parse on commit and preserve individual approvals."""
        actor=self._account(actor,body)
        role=actor.role
        need(role=="editor","입력 담당자로 접속하세요.",403)
        need(op in ("bulk-preview","bulk-submit"),"작업을 확인하세요.",404)
        commit=op=="bulk-submit"
        fields={"files","request","snapshot"} if commit else {"files"}
        need(type(body) is dict and set(body)==fields and type(body["files"]) is list,
             "일괄 접수할 파일과 요청 항목을 확인하세요.")
        files=body["files"]
        need(2<=len(files)<=4,"근태표와 수당명세서를 한 쌍 또는 두 쌍 선택하세요.")
        if commit:
            key,token=body["request"],body["snapshot"]
            need(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"요청 키를 확인하세요.")
            need(isinstance(token,str) and re.fullmatch("[a-f0-9]{64}",token),"짝을 다시 확인하세요.",409)
        need(_matches_module("intake.py",INTAKE_HASH),"일괄 접수 모듈을 확인하세요.",412)
        raw=[blob(f) for f in files]
        need(sum(map(len,raw))<=2*LIMIT,"선택한 엑셀의 전체 용량은 4MiB 이하여야 합니다.",413)
        digests=list(map(sha,raw))
        # Bound archive and XML processing before acquiring the writer lock.
        view,jobs=intake.inspect(raw)
        with self.tx(commit) as db:
            if not commit:
                return self._bulk_check(db,view,jobs,digests,actor)
            need(view["ok"] and jobs,"파일 오류를 수정한 뒤 짝을 다시 확인하세요.",409)
            payload=sha(dump((op,key,token,digests)))
            # One signed request per contract. A lost response can be retried
            # without guessing contiguous row IDs or creating a second receipt.
            keys={c:key if i==0 else self.tag("bulk-child",key,c)[:32]
                  for i,c in enumerate(sorted(jobs))}
            ids={}
            for c,k in keys.items():
                prior=db.execute("""SELECT r.payload,r.batch,b.contract FROM requests r
                    LEFT JOIN batches b ON b.id=r.batch WHERE r.actor=? AND r.req=?""",(actor.key,k)).fetchone()
                if prior:
                    need(prior[0]==payload and prior[2]==c,"다른 접수에 사용한 요청 키입니다.",409)
                    ids[c]=prior[1]
            if ids:
                need(ids.keys()==keys.keys(),"일괄 접수 이력을 확인하세요.",503)
                return {"ids":ids}
            checked=self._bulk_check(db,view,jobs,digests,actor)
            need(checked["ok"] and hmac.compare_digest(checked["snapshot"],token),
                 "파일이나 검산 이력이 바뀌었습니다. 짝을 다시 확인하세요.",409)
            for c,k in keys.items():
                att,allow,data=jobs[c]
                ids[c]=self.insert(db,c,data,"엑셀 일괄 접수",[sha(att),sha(allow)],0,actor)
                fields=(actor.key,k,payload,ids[c])
                db.execute("INSERT INTO requests VALUES(?,?,?,?,?)",(*fields,self.tag("requests",*fields)))
            return {"ids":ids}

    def consume(self,db,ticket):
        seal=self.tag("exports",*tuple(ticket)[:-2],1)
        db.execute("UPDATE exports SET consumed=1,seal=? WHERE token_hash=?",(seal,ticket["token_hash"]))

    def _current_policy(self,db,contract,batch):
        row=db.execute("SELECT policy FROM batches WHERE contract=? AND id=?",(contract,batch)).fetchone()
        return bool(row and row["policy"]==self.policy[contract])

    def _register_notice(self,db,c,bid,body,actor):
        latest=self.latest_id(db,c)
        need("cursor" in body and bid and type(body.get("id")) is int and bid==body["id"]
             and self.active_id(db,latest,bid)==bid,"최신 승인판에서 미결 정정안을 먼저 확인하세요.",409)
        self.check_cursor(body,latest)
        need(self._current_policy(db,c,bid),"산정 기준이 변경됐습니다.",412)
        incoming=body.get("notice")
        need(type(incoming) is dict and set(incoming)==set(notice_history.FIELDS)
             and set(body)=={"request","base","contract","id","cursor","notice"},
             "통지번호와 근거가 있는 가상 고지를 선택하세요.")
        options=notice_history.view(db,c,bid,True)["choices"]
        source=next((doc for doc in options if doc["ref"]==incoming["ref"]),None)
        need(source is not None,"이미 접수했거나 다음 차수가 아닙니다. 고지 이력을 새로 확인하세요.",409)
        # Compare canonical JSON to distinguish 1, 1.0 and true. Persist only server fields.
        need(dump(incoming)==dump(source),"통지 금액·차수·원통지와 소급 근거를 확인하세요.")
        notice_history.append(db,c,bid,source,lambda conn,_,name,ref:self.log(conn,actor,name,ref),self.tag)
        if source["period"]==notice_history.MONTH:
            for ticket in db.execute("SELECT * FROM exports WHERE contract=? AND consumed=0",(c,)).fetchall():
                self.consume(db,ticket)

    def _confirm_notices(self,db,c,rev,latest,approved,patch):
        """보험만 보류된 건은 같은 승인액이라도 잘못된 칸을 모두 직접 다시 적어야 한다."""
        held=db.execute("""SELECT b.* FROM batches b
            LEFT JOIN decisions d ON d.batch=b.id LEFT JOIN approvals a ON a.batch=b.id
            WHERE b.id=? AND b.contract=? AND b.base=? AND d.batch IS NULL AND a.batch IS NULL""",
            (latest,c,rev)).fetchone()
        need(held and held["policy"]==self.policy[c] and held["origin"]=="보험 고지 정정"
             and json.loads(held["result"])["issues"],
             "변경된 보험 고지액이 없습니다. 본인과 기관의 정정액을 확인하세요.")
        differences=list(revision.input_changes(approved,json.loads(held["facts"])))
        need(differences and all(line["group"]=="보험" and
             (line["key"],line["field"]) in patch for line in differences),
             "보류된 고지액을 모두 다시 입력하세요. 0원은 숫자 0을 입력합니다.")

    def resolve(self,db,actor,op,body,c,rev,bid):
        latest=self.latest_id(db,c)
        self.check_cursor(body,latest)
        need(bid and type(body.get("id")) is int and body["id"]==latest and bid!=latest
             and self.active_id(db,latest,bid)==latest,
             "현재 미승인 정정안을 선택하세요.",409)
        batch=db.execute("SELECT base,actor FROM batches WHERE id=? AND contract=?",(latest,c)).fetchone()
        need(batch and batch["base"]==rev and access.recorded_role(batch["actor"])=="editor"
             and not db.execute("SELECT 1 FROM approvals WHERE batch=?",(latest,)).fetchone(),
             "이미 처리한 정정안입니다. 최신 내역을 확인하세요.",409)
        if batch["actor"]!="editor":
            permitted=(batch["actor"]==actor.key if op=="withdraw" else access.independent(batch["actor"],actor))
            need(permitted,"정정안 접수자와 검토 담당자를 확인하세요.",403)
        reason=body.get("reason")
        need(isinstance(reason,str) and reason in DECISION_REASONS[op],"목록에서 처리 사유를 선택하세요.")
        event,stamp=self.log(db,actor,DECISION_ACTION[op],latest)
        fields=(latest,op,actor.key,reason,stamp,event)
        db.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?,?)",(*fields,self.tag("decisions",*fields)))
        # The approved revision and most recent submission number do not
        # change here. Invalidate all still-open tickets from that generation.
        outstanding=db.execute("SELECT * FROM exports WHERE contract=? AND rev=? AND consumed=0",(c,rev)).fetchall()
        for ticket in outstanding:
            self.consume(db,ticket)

    def change(self, actor, op, body):
        actor=self._account(actor,body)
        role=actor.role
        need(op in ("sample","upload","correct","approve","close","withdraw","reject","notice"),"작업을 확인하세요.",404)
        need(role==DECISION_ROLE.get(op,"approver" if op in ("approve","close") else "editor"),"해당 역할의 권한이 없습니다.",403)
        need(type(body) is dict,"월 검산 요청을 확인하세요.")
        # P27 clients may echo the last displayed verdict. Always recheck on the server.
        if "basis" in body:
            body={k:v for k,v in body.items() if k!="basis"}
        need(not {"scenario","trialVersion","trialHash","simulation","comparison"}.intersection(body),
             "시험 비교 결과는 원장 처리 요청으로 접수할 수 없습니다.")
        need(not {"method","rounding","alternative","alternativeAdditional","readOnly"}.intersection(body),
             "끝수 비교 결과는 원장에 반영할 수 없습니다.")
        need(not {"settlement","payday","reviewDate","paymentDate","reportedPaid","settlementKey",
                  "review","before","onDate","after","days"}.intersection(body),
             "지급일 정산표는 조회와 대조에 사용합니다.")
        # Only the existing input fields can cross into the ledger. A case,
        # its evidence or a proposed payment must never be a payroll input.
        if op=="close":
            need(set(body)<={"contract","base","id","request","cursor","closingSnapshot"},
                 "마감 요청에는 점검한 계약과 승인판만 사용하세요.")
        else:
            need(set(body)<={"contract","base","id","request","cursor","attendance",
                  "allowance","workbook","reason","notice"},"월 검산에 필요한 입력 항목을 확인하세요.")
        key=body.get("request")
        c=body.get("contract")
        need(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"요청 키를 확인하세요.")
        need(isinstance(c,str) and c in CODES,"가상 계약을 선택하세요.")
        payload=sha(op+dump(body))
        raw=None
        if op in ("sample","upload"):
            raw=sample(c) if op=="sample" else (blob(body.get("attendance")),blob(body.get("allowance")))
            data=excelio.read_pair(*raw)
            need(data["meta"][1]==c,"선택한 직종과 엑셀의 계약이 다릅니다.")
        if op=="correct":
            raw=blob(body.get("workbook"))
            token,patch,issued_rev,issued_latest=excelio.read_edit_context(raw,self.editkey)
            need(body.get("reason") in CORRECTION_REASONS.values(),"정정 사유를 선택하세요.")
        with self.tx() as db:
            prior=db.execute("SELECT payload,batch FROM requests WHERE actor=? AND req=?",(actor.key,key)).fetchone()
            if prior:
                need(prior[0]==payload,"다른 내용으로 사용한 요청 키입니다.",409)
                return prior[1]
            if op not in DECISION_ROLE:
                self._require_basis(c)
            rev,bid=self.head(db,c)
            need(not self.locked(db,c),"이미 마감한 계약입니다. 이력만 조회할 수 있습니다.",409)
            need(type(body.get("base")) is int and body["base"]==rev,"새 승인판이 있습니다. 새로고침하세요.",412)
            if op in ("sample","upload"):
                need(rev==0,"승인 후에는 발행한 정정본을 사용하세요.",409)
                bid=self.insert(db,c,data,"예제 검산" if op=="sample" else "엑셀 접수",list(map(sha,raw)),rev,actor)
            elif op=="correct":
                ticket=db.execute("SELECT * FROM exports WHERE token_hash=?",(sha(token),)).fetchone()
                need(ticket and ticket["contract"]==c and (ticket["recipient"]==actor.key or (ticket["recipient"]=="editor" and actor.key=="S01:editor:U01")),"이 계약에 발행된 정정본이 아닙니다.",403)
                need(not ticket["consumed"],"이미 접수했거나 효력이 끝난 정정본입니다. 최신 내역을 확인하고 새 파일을 받으세요.",409)
                need(ticket["rev"]==rev and ticket["expires"]>time.time(),"기한 또는 기준판이 바뀌었습니다. 다시 발행하세요.",412)
                need(issued_rev is not None and issued_latest is not None,
                     "이전 서식입니다. 최신 검산을 확인하고 정정본을 새로 받으세요.",412)
                need(issued_rev==ticket["rev"],"승인판이 달라졌습니다. 정정본을 새로 받으세요.",412)
                latest=self.latest_id(db,c)
                need(latest==issued_latest,
                     f"정정본 발급 후 새 검산이 접수됐습니다. 최신 검산 #{latest}의 변경 내역을 확인하고 정정본을 새로 받으세요.",409)
                old=db.execute("SELECT facts,policy FROM batches WHERE id=?",(bid,)).fetchone()
                need(old and old["policy"]==self.policy[c],"산정 기준이 변경됐습니다.",412)
                facts=json.loads(old["facts"])
                changed=excelio.apply_edit(facts,patch)
                if facts==changed and body["reason"]=="보험 고지 정정":
                    self._confirm_notices(db,c,rev,latest,facts,patch)
                    origin="보험 고지 재확인"
                else:
                    origin=correction_reason(facts,changed)
                    need(body["reason"]==origin,
                         f"수정한 항목과 사유가 다릅니다. 정정 사유를 ‘{origin}’으로 바꾸고 같은 파일로 다시 검산하세요.")
                bid=self.insert(db,c,changed,origin,[sha(raw),sha(token)],rev,actor)
                self.consume(db,ticket)
            elif op in DECISION_ROLE:
                self.resolve(db,actor,op,body,c,rev,bid)
            elif op=="notice":
                self._register_notice(db,c,bid,body,actor)
            else:
                latest=self.latest_id(db,c)
                self.check_cursor(body,latest)
                active=self.active_id(db,latest,bid)
                top=db.execute("SELECT * FROM batches WHERE contract=? AND id=?",(c,active)).fetchone()
                need(top and type(body.get("id")) is int and top["id"]==body["id"],"최신 검산 결과를 다시 확인하세요.",409)
                need(top["policy"]==self.policy[c],"변경된 산정 기준을 확인하세요.",412)
                if bid:
                    mismatch=notice_history.view(db,c,bid,False)["mismatch"]
                    need(not mismatch,"당월 고지와 승인액이 다릅니다. 고지 이력에서 후속 통지를 확인하세요.",409)
                if op=="close":
                    need(not access.recorded_user(top["actor"]) or access.independent(top["actor"],actor),"접수자 본인은 마감할 수 없습니다.",403)
                    need(bid and bid==top["id"],"보류 또는 미승인 자료를 먼저 확인하세요.",409)
                    self._check_close(db,c,bid,body)
                    fields=(c,rev,now())
                    db.execute("INSERT INTO closed VALUES(?,?,?,?)",(*fields,self.tag("closed",*fields)))
                    self.log(db,actor,"계약 마감",c)
                else:
                    need(top["base"]==rev,"이미 승인한 검산입니다.",409)
                    need(top["actor"]!="editor","이전 판의 접수자를 확인할 수 없습니다. 자료를 다시 접수하세요.",409)
                    need(access.independent(top["actor"],actor),"접수자 본인은 승인할 수 없습니다.",403)
                    recomputed=payroll.calculate(json.loads(top["facts"]),self.seed[c])
                    need(dump(recomputed)==top["result"] and not recomputed["issues"],"미해결 항목이나 산출 차이가 있습니다.")
                    bid=top["id"]
                    fields=(c,rev+1,bid,actor.key,now())
                    db.execute("INSERT INTO approvals VALUES(?,?,?,?,?,?)",(*fields,self.tag("approvals",*fields)))
                    self.log(db,actor,"검산 승인",bid)
            db.execute("INSERT INTO requests VALUES(?,?,?,?,?)",(actor.key,key,payload,bid,self.tag("requests",actor.key,key,payload,bid)))
            return bid

    def _reproduce(self,db,c,bid,rev):
        # P28 requires a positive revision. P29 also explains unapproved
        # batches, but a revision-zero request must be stale after approval.
        row=db.execute("""SELECT b.facts,b.result,b.policy,b.digest,a.revision,b.base FROM batches b
            LEFT JOIN approvals a ON a.batch=b.id AND a.contract=b.contract
            WHERE b.contract=? AND b.id=?""",(c,bid)).fetchone()
        need(row is not None and (row["revision"] or 0)==rev
             and (row["revision"] is None or row["revision"]==row["base"]+1),
             "선택한 계약과 검산 번호·승인판을 다시 확인하세요.",409)
        need(row["policy"]==self.policy[c],"이 검산의 산정 기준이 현재 기준과 다릅니다.",412)
        need(row["digest"]==sha(row["facts"]+row["policy"]),"검산 자료의 지문을 확인하세요.",503)
        try:
            original=payroll.calculate(json.loads(row["facts"]),self.seed[c])
            need(dump(original)==row["result"] and (not rev or not original["issues"]),
                 "현재 기준으로 저장된 결과가 재현되지 않습니다.",412)
        except (ValueError,TypeError,KeyError,IndexError,ArithmeticError):
            raise Problem("저장된 검산 결과를 대조할 수 없습니다.",412) from None
        return original

    def _leave(self,body):
        need(type(body) is dict and set(body)=={"contract"} and type(body["contract"]) is str
             and body["contract"] in CODES,"근태 사례를 확인할 직종을 선택하세요.")
        c=body["contract"]
        self._require_basis(c)
        need(leave_ready(),"근태 사례 모듈의 지문을 확인하세요.",412)
        try:
            result=leave.analyze(self.seed[c])
            leave.validate(result,self.seed[c])
            return result
        except (ValueError,TypeError,KeyError,IndexError,ArithmeticError,AttributeError):
            raise Problem("근태 사례의 조건과 판정 근거를 대조할 수 없습니다.",412) from None

    def leave(self,actor,body):
        actor=self._account(actor,body)
        role=actor.role
        need(role in ROLES,"접속 역할을 확인하세요.",403)
        with self.tx(False) as db:
            db.execute("PRAGMA query_only=ON")
            return self._leave(body)

    def _attendance_snapshot(self,db,body):
        need(type(body) is dict and set(body)=={"contract","id","revision"},
             "직종과 검산 번호·승인판을 선택하세요.")
        c,bid,rev=(body[k] for k in ("contract","id","revision"))
        need(type(c) is str and c in CODES and type(bid) is int and 0<bid<2**63
             and type(rev) is int and 0<=rev<2**63,"직종과 검산 번호·승인판을 확인하세요.")
        self._require_basis(c)
        need(settlement_ready(),"지급일 정산 모듈의 지문을 확인하세요.",412)
        original=self._reproduce(db,c,bid,rev)
        facts=json.loads(db.execute("SELECT facts FROM batches WHERE id=? AND contract=?",(bid,c)).fetchone()[0])
        return self.seed[c],facts,original,bid,rev

    def _weekly(self,db,body):
        snapshot=self._attendance_snapshot(db,body)
        need(weekly_ready(),"주간 근태 모듈의 지문을 확인하세요.",412)
        try:
            return weekly.analyze(*snapshot)
        except (ValueError,TypeError,KeyError,IndexError,ArithmeticError,AttributeError):
            raise Problem("주간 근태와 월별 수당을 대조할 수 없습니다.",412) from None

    def weekly(self,actor,body):
        actor=self._account(actor,body)
        role=actor.role
        need(role in ROLES,"접속 역할을 확인하세요.",403)
        with self.tx(False) as db:
            db.execute("PRAGMA query_only=ON")
            return self._weekly(db,body)

    def _settlement(self,db,body):
        snapshot=self._attendance_snapshot(db,body)
        try:
            return settlement.analyze(*snapshot)
        except (ValueError,TypeError,KeyError,IndexError,ArithmeticError):
            raise Problem("근무기록과 지급일별 수당을 대조할 수 없습니다.",412) from None

    def settlement(self,actor,body):
        actor=self._account(actor,body)
        role=actor.role
        need(role in ROLES,"접속 역할을 확인하세요.",403)
        with self.tx(False) as db:
            db.execute("PRAGMA query_only=ON")
            return self._settlement(db,body)

    def _rounding(self,db,body):
        need(type(body) is dict and set(body)=={"contract","id","revision","method"},
             "검산 번호와 끝수 처리 방식을 선택하세요.")
        c,bid,rev,method=(body[k] for k in ("contract","id","revision","method"))
        need(type(c) is str and c in CODES and type(bid) is int and 0<bid<2**63
             and type(rev) is int and 0<=rev<2**63 and type(method) is str
             and method in dict(rounding.METHODS),"등록된 끝수 처리 방식과 검산판을 선택하세요.")
        self._require_basis(c)
        need(rounding_ready(),"시급·가산 분석 모듈의 지문을 확인하세요.",412)
        original=self._reproduce(db,c,bid,rev)
        try:
            return rounding.analyze(self.seed[c],original,bid,rev,method)
        except (ValueError,TypeError,KeyError,IndexError,ArithmeticError):
            raise Problem("근무시간·시급과 수당을 대조할 수 없습니다.",412) from None

    def rounding(self,actor,body):
        actor=self._account(actor,body)
        role=actor.role
        need(role in ROLES,"접속 역할을 확인하세요.",403)
        with self.tx(False) as db:
            db.execute("PRAGMA query_only=ON")
            return self._rounding(db,body)

    def _comparison(self,db,body):
        need(type(body) is dict and set(body)=={"contract","id","revision","scenario"},
             "비교할 승인판과 시험 기준을 선택하세요.")
        c,bid,rev,option=(body[k] for k in ("contract","id","revision","scenario"))
        need(type(c) is str and c in CODES and type(bid) is int and 0<bid<2**63
             and type(rev) is int and 0<rev<2**63 and type(option) is str
             and any(x.id==option for x in scenario.OPTIONS),"등록된 시험 기준과 승인판을 선택하세요.")
        self._require_basis(c)
        need(scenario_ready(),"시험 기준의 지문이 다릅니다. 배포본을 확인하세요.",412)
        original=self._reproduce(db,c,bid,rev)
        try:
            return scenario.project(self.seed[c],original,option,bid,rev,self.policy[c],SCENARIO_HASH)
        except (ValueError,TypeError,KeyError,IndexError,ArithmeticError):
            raise Problem("시험 기준과 원래 승인 내역을 대조할 수 없습니다.",412) from None

    def compare(self,actor,body):
        actor=self._account(actor,body)
        role=actor.role
        need(role in ROLES,"접속 역할을 확인하세요.",403)
        with self.tx(False) as db:
            db.execute("PRAGMA query_only=ON")
            return self._comparison(db,body)

    def _report(self,db,c,batch):
        row=db.execute(COMPARISON_QUERY+" WHERE b.id=? AND b.contract=?",(batch,c)).fetchone()
        need(row is not None,"결과를 찾을 수 없습니다.",404)
        result=json.loads(row["result"])
        changes=batch_changes(row,result)
        decision=db.execute("SELECT op,reason FROM decisions WHERE batch=?",(batch,)).fetchone()
        if row["revision"]:
            state=f'승인 {row["revision"]}판'
        elif decision:
            state=DECISION_ACTION[decision["op"]]+" ("+decision["reason"]+")"
        elif result["issues"]:
            state=f'보류 {len(result["issues"])}건'
        elif batch!=self.latest_id(db,c) or self.locked(db,c) or row["policy"]!=self.policy[c]:
            state="미승인 이력"
        else:
            state="검토 대기"
        detail=f'검산 #{batch}  {state}   ·   {row["origin"]}'
        if changes:
            detail=f'기준  승인 {row["base"]}판 (검산 #{row["base_id"]})   /   '+detail
        return excelio.report(json.loads(row["facts"]),result,row["revision"] or 0,
                              changes=changes,detail=detail)

    def evidence(self,actor,body):
        actor=self._account(actor,body)
        need(actor.role=="approver","승인 담당자로 접속해 주세요.",403)
        need(type(body) is dict and not body,"검토 증빙 요청 형식을 확인하세요.",400)
        with self.tx(write=False):
            try:
                return evidence.read()
            except evidence.Unavailable:
                raise Problem("검토 증빙과 배포 파일을 대조할 수 없습니다. 원본 배포본을 확인하세요.",503) from None

    def export(self,actor,op,body):
        actor=self._account(actor,body)
        role=actor.role
        if op=="closing-export":
            need(role in ROLES,"접속 역할을 확인하세요.",403)
            need(type(body) is dict and set(body)=={"snapshot"} and type(body["snapshot"]) is str
                 and re.fullmatch("[0-9a-f]{64}",body["snapshot"]),"마감 전 점검표 조회 결과를 확인하세요.")
            with self.tx() as db:
                criteria={c:basis.assess(self.seed[c],self.policy[c]) for c in CODES}
                notices={c:notice_history.view(db,c,self.head(db,c)[1],False) for c in CODES}
                data=self._closing(db,criteria,notices)
                need(hmac.compare_digest(data["snapshot"],body["snapshot"]),
                     "점검 결과가 바뀌었습니다. 새로고침한 뒤 다시 받으세요.",409)
                workbook=excelio.closing_report(data)
                self.log(db,actor,"마감 점검표 발행",data["org"]+" · "+data["month"])
                return workbook
        if op=="school-export":
            need(role in ROLES,"접속 역할을 확인하세요.",403)
            need(type(body) is dict and set(body)=={"snapshot"} and type(body["snapshot"]) is str
                 and re.fullmatch("[0-9a-f]{64}",body["snapshot"]),"학교 집계 조회 결과를 확인하세요.")
            with self.tx() as db:
                criteria={c:basis.assess(self.seed[c],self.policy[c]) for c in CODES}
                ledgers={c:notice_history.view(db,c,self.head(db,c)[1],False) for c in CODES}
                data=self._school(db,criteria,ledgers)
                need(hmac.compare_digest(data["snapshot"],body["snapshot"]),
                     "집계 대상이 바뀌었습니다. 새로고침한 뒤 다시 받으세요.",409)
                output=excelio.school_report(data)
                self.log(db,actor,"학교 집계표 발행",data["org"]+" · "+data["month"]+" · "+data["snapshot"][:12])
                return output
        if op=="weekly-export":
            need(role in ROLES,"접속 역할을 확인하세요.",403)
            with self.tx() as db:
                analysis=self._weekly(db,body)
                output=excelio.weekly_report(analysis)
                self.log(db,actor,"주간 근태표 발행",analysis["id"])
                return output
        if op=="leave-export":
            need(role in ROLES,"접속 역할을 확인하세요.",403)
            with self.tx() as db:
                analysis=self._leave(body)
                output=excelio.leave_report(analysis)
                self.log(db,actor,"근태 사례표 발행",analysis["contract"])
                return output
        if op=="settlement-export":
            need(role in ROLES,"접속 역할을 확인하세요.",403)
            with self.tx() as db:
                analysis=self._settlement(db,body)
                output=excelio.settlement_report(analysis)
                self.log(db,actor,"지급일 정산표 발행",analysis["id"])
                return output
        c=body.get("contract")
        need(role in ROLES and isinstance(c,str) and c in CODES,"가상 계약을 확인하세요.",403)
        if op in ("attendance","allowance"):
            with self.tx(False):
                return sample(c)[0 if op=="attendance" else 1]
        with self.tx() as db:
            rev,bid=self.head(db,c)
            if op=="edit":
                need(role=="editor","입력 담당자만 정정본을 발행할 수 있습니다.",403)
                self._require_basis(c)
                need(bid and type(body.get("base")) is int and rev==body["base"] and not self.locked(db,c),
                     "현재 승인판과 마감 여부를 확인하세요.",409)
                row=db.execute("SELECT * FROM batches WHERE id=?",(bid,)).fetchone()
                need(row["policy"]==self.policy[c],"규칙판 변경으로 발행할 수 없습니다.",412)
                latest=self.latest_id(db,c)
                self.check_cursor(body,latest)
                if body.get("id") is not None:
                    need(type(body["id"]) is int and body["id"]==self.active_id(db,latest,bid),
                         "화면보다 최근에 접수된 검산이 있습니다. 최신 검산을 확인한 뒤 정정본을 받으세요.",409)
                token=secrets.token_hex(16)
                output=excelio.make_edit(json.loads(row["facts"]),token,self.editkey,base=rev,latest=latest)
                fields=(sha(token),c,rev,actor.key,int(time.time())+86400,0)
                db.execute("INSERT INTO exports VALUES(?,?,?,?,?,?,?)",(*fields,self.tag("exports",*fields)))
                self.log(db,actor,"정정본 발행",bid)
            elif op=="rounding-export":
                analysis=self._rounding(db,body)
                output=excelio.rounding_report(analysis)
                self.log(db,actor,"시급·가산표 발행",f'{analysis["id"]} · {analysis["method"]}')
            elif op=="compare-export":
                comparison=self._comparison(db,body)
                output=excelio.scenario_report(comparison)
                self.log(db,actor,"기준 비교표 발행",f'{comparison["id"]} · {comparison["scenario"]}')
            elif op=="notice-export":
                need(bid,"첫 승인 후 고지 이력을 내려받을 수 있습니다.",409)
                ledger=notice_history.view(db,c,bid,False)
                output=excelio.notice_report(c,ledger)
                self.log(db,actor,"고지 이력 발행",bid)
            elif op=="report":
                need(type(body.get("id")) is int,"검산판을 선택하세요.")
                output=self._report(db,c,body["id"])
                self.log(db,actor,"검산표 발행",body["id"])
            else:
                raise Problem("지원하지 않는 파일입니다.",404)
            return output
