"""Local recovery checkpoint for the S01 pilot. Never packaged with an actual checkpoint."""
from contextlib import contextmanager
import hashlib
import hmac
from pathlib import Path
import sqlite3

VERSION=5
MESSAGES={
    "missing":"대조 기록이 없습니다. 원장과 기준 사본을 확인하세요.",
    "ledger":"원장이나 검증 키가 없습니다. 원본과 백업을 확인하세요.",
    "earlier":"이전 승인판이 감지되었습니다. 최신 백업과 대조하세요.",
    "short":"감사 이력이 기준보다 짧습니다. 최신 백업과 대조하세요.",
    "ahead":"대조 기록이 원장보다 오래되었습니다. 보관한 기준 사본을 확인하세요.",
    "different":"원장과 대조 기록이 일치하지 않습니다.",
    "invalid":"대조 기록의 형식과 서명을 확인할 수 없습니다.",
    "storage":"원장과 대조 기록을 함께 읽거나 저장할 수 없습니다.",
    "previous":"대조 기록이 있는 위치에 이전 형식의 원장이 있습니다. 최신 사본을 확인하세요.",
}
ORDER=(("batches","id"),("approvals","contract,revision"),("closed","contract"),
       ("requests","actor,req"),("exports","token_hash"),("decisions","batch"),("notice_events","event"))
CODES=("A01","C01")
CREATE="""CREATE TABLE checkpoint_db.checkpoint(
 id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL, org TEXT NOT NULL, period TEXT NOT NULL,
 a_revision INTEGER NOT NULL, a_batch INTEGER, c_revision INTEGER NOT NULL, c_batch INTEGER,
 event_count INTEGER NOT NULL, last_seal TEXT NOT NULL, fingerprint TEXT NOT NULL, seal TEXT NOT NULL)"""


class Fault(Exception):
    def __init__(self,kind):
        self.kind=kind
        super().__init__("[복구 기준] "+MESSAGES[kind])


def check(ok,kind="invalid"):
    if not ok:
        raise Fault(kind)


def location(directory):
    home=Path(directory).resolve()
    # The desktop launcher always uses <installation>/instance. For a custom
    # test root, never place files in an unrelated parent directory.
    root=home.parent if home.name.lower()=="instance" else home
    return root/"recovery"/"checkpoint.sqlite3"


def present(directory):
    path=location(directory)
    check(not path.parent.is_symlink() and not path.parent.is_junction()
          and not path.is_symlink() and not path.is_junction(),"storage")
    return path.exists()


@contextmanager
def storage():
    try:
        yield
    except (sqlite3.Error,OSError,ValueError,TypeError,OverflowError,UnicodeError,IndexError):
        raise Fault("storage") from None


def open_reference(db,directory,*,create=False,readonly=False,created=None):
    """Call inside the main transaction. Existing ledgers always use mode=rw/ro."""
    with storage():
        path=location(directory)
        exists=present(directory)
        if create:
            check(not exists,"previous")
            path.parent.mkdir(mode=0o700,exist_ok=True)
            check(not present(directory),"previous")
            # Exclusive creation prevents two initializers binding the same reference.
            with path.open("xb") as stream:
                if created is not None:
                    created.append((path,path.stat()))
        else:
            check(exists and path.is_file(),"missing")
            check(path.stat().st_size>0,"invalid")
        mode="ro" if readonly else "rw"
        db.execute("ATTACH DATABASE ? AS checkpoint_db",(path.as_uri()+"?mode="+mode,))
        for schema in ("main","checkpoint_db"):
            check(db.execute("PRAGMA "+schema+".journal_mode").fetchone()[0]=="delete","storage")
            if not readonly:
                check(db.execute("PRAGMA "+schema+".synchronous").fetchone()[0]>=2,"storage")
        if create:
            db.execute(CREATE)
        else:
            objects=[tuple(r) for r in db.execute(
                "SELECT type,name FROM checkpoint_db.sqlite_master WHERE name NOT LIKE 'sqlite_%'")]
            check(objects==[("table","checkpoint")])
        return path


def discard_empty(created):
    """Only remove this failed transaction's own, still-empty creation."""
    for path,identity in created:
        try:
            info=path.stat(follow_symlinks=False)
            if (not path.is_symlink() and not path.parent.is_junction() and not path.parent.is_symlink()
                    and info.st_size==0 and info.st_ino and
                    (info.st_dev,info.st_ino)==(identity.st_dev,identity.st_ino)):
                path.unlink()
        except OSError:
            # A leftover file requires inspection and may never be reseeded.
            pass


def capture(db):
    """Only the two head IDs, lengths and digests leave the ledger."""
    heads=[]
    for code in CODES:
        row=db.execute("SELECT revision,batch FROM main.approvals WHERE contract=? ORDER BY revision DESC LIMIT 1",
                       (code,)).fetchone()
        heads.extend(tuple(row) if row else (0,None))
    count=db.execute("SELECT count(*) FROM main.events").fetchone()[0]
    end=db.execute("SELECT id,seal FROM main.events ORDER BY id DESC LIMIT 1").fetchone()
    check((end[0] if end else 0)==count,"different")
    digest=hashlib.sha256()
    for name,order in ORDER:
        digest.update(name.encode("ascii")+b"\0")
        for row in db.execute("SELECT seal FROM main."+name+" ORDER BY "+order):
            digest.update(row[0].encode("ascii")+b"\0")
    return (1,1,"S01","2026-12",*heads,count,end[1] if end else "0",digest.hexdigest())


def public(db):
    heads=[]
    for code in CODES:
        r=db.execute("SELECT revision,batch FROM main.approvals WHERE contract=? ORDER BY revision DESC LIMIT 1",
                     (code,)).fetchone()
        heads.append(dict(contract=code,revision=r[0] if r else 0,batch=r[1] if r else None))
    return dict(state="match",org="S01",heads=heads,
                eventCount=db.execute("SELECT count(*) FROM main.events").fetchone()[0])


def read(db,tag):
    with storage():
        records=db.execute("SELECT * FROM checkpoint_db.checkpoint LIMIT 2").fetchall()
        check(records,"missing")
        check(len(records)==1 and len(records[0])==12)
        values=tuple(records[0])
        stamp=values[-1]
        check(values[:4]==(1,1,"S01","2026-12") and type(stamp) is str and stamp.isascii()
              and all(type(v) in (int,str,type(None)) for v in values)
              and hmac.compare_digest(stamp,tag("recovery-v1",*values[:-1])))
        return values[:-1]


def compare(current,reference):
    if current==reference:
        return "match"
    if any(current[i]<reference[i] for i in (4,6)):
        return "earlier"
    if current[8]<reference[8]:
        return "short"
    if any(current[i]>reference[i] for i in (4,6,8)):
        return "ahead"
    return "different"


def require_match(db,tag):
    with storage():
        saved=read(db,tag)
        live=capture(db)
        result=compare(live,saved)
        check(result=="match",result)
        return saved


def publish(db,tag,previous):
    """One commit for the main ledger and the separate disk-backed checkpoint."""
    with storage():
        check(db.in_transaction,"storage")
        current=capture(db)
        if previous is not None:
            check(read(db,tag)==previous,"different")
            check(all(current[i]>=previous[i] for i in (4,6,8)),"different")
            if current==previous:
                return
        record=(*current,tag("recovery-v1",*current))
        db.execute("INSERT OR REPLACE INTO checkpoint_db.checkpoint VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",record)
        check(read(db,tag)==current,"storage")
