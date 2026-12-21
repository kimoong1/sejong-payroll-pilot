"""P78 Windows desktop vault. No plaintext SQLite or application keys in the data directory.

The Windows event is the commit point. A flushed next image allows replay of just
that commit after interruption. Never accept an older image on mismatch.
"""
from contextlib import contextmanager, closing
from pathlib import Path
import hashlib, hmac, json, os, secrets, sqlite3, struct, threading, tempfile
import msvcrt
import g07_78 as keys
import g09_78 as audit
import recovery, service
from service import (Service, Problem, RecoveryProblem, recovery_guard, need,
                     SQL, ROOT, CODES, sha, dump, sample, excelio, basis, notice_history)

HEADER=struct.Struct(">8sQQII")
MAGIC=b"SJ-P78V1"
MAX_BYTES=256*1024*1024
ZERO='0'*64

def expect(ok):
    if not ok:
        raise RecoveryProblem("different")

def digest(data):
    return hashlib.sha256(data).hexdigest()

def safe(path):
    if os.path.lexists(path):
        row=path.lstat()
        expect(not row.st_file_attributes & 0x400)
        if path.is_file():
            expect(row.st_nlink==1)

def read(path):
    safe(path)
    expect(path.is_file() and 0<path.stat().st_size<=MAX_BYTES)
    return path.read_bytes()

def durable(path,data):
    safe(path)
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.sealed-',suffix='.tmp')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        Path(tmp).unlink(missing_ok=True)

@contextmanager
def guard():
    try:
        yield
    except Problem:
        raise
    except (OSError,ValueError,sqlite3.Error,OverflowError,struct.error,UnicodeError):
        raise RecoveryProblem("storage") from None

class VaultService(Service):
    def __init__(self,directory,*,testing=False):
        with guard():
            self.home=Path(directory).absolute()
            self.testing=testing
            expect(self.home.name=='instance')
            for item in [self.home.parent,self.home]:
                safe(item)
            expect(self.home.resolve()==self.home)
            self.home.mkdir(parents=True,exist_ok=True)
            self.active=self.home/'ledger.p78'
            self.pending=self.home/'pending.p78'
            self.backup=self.home/'recovery.p78'
            self.lock=self.home/'vault.lock'
            self.mutex=threading.RLock()
            self.scope=digest(('P78|'+str(self.home).casefold()).encode())[:32]
            self.target=('test-' if testing else '')+self.scope
            need(service._matches_module("access.py",service.ACCESS_HASH),"담당자 기준 파일을 확인하세요.",503)
            with self.exclusive():
                cred=keys.cred_read(self.target)
                if cred is None:
                    expect(audit.latest(self.scope) is None and set(self.home.iterdir())=={self.lock})
                    cred=secrets.token_bytes(64)+bytes(40)
                    keys.cred_write(self.target,cred)
                    expect(keys.cred_read(self.target)==cred)
                expect(len(cred)==104)
                self.secret=cred[:32]
                self.entropy=cred[32:64]
                self._setup()
                with self._memory(True,initial=True):
                    pass

    def _setup(self):
        # Same fixture and schema contract as Service. No legacy database migration.
        self.editkey = hmac.digest(self.secret, b"workbook-v1", "sha256")
        self.seed = {c:json.loads((ROOT/"data"/(c+".json")).read_text("utf8")) for c in CODES}
        self.policy = {c:sha(dump(p)+sha((ROOT/"payroll.py").read_bytes())) for c,p in self.seed.items()}
        self.fixtures = {c:excelio.read_pair(*sample(c)) for c in CODES}
        for c,f in self.fixtures.items():
            need(f["meta"][:3] == ["S01",c,"2026-12"] and self.seed[c]["wage"]["production_enabled"] is False,
                 "승인된 가상 자료가 아닙니다.",503)
        self.preview={c:self._preview(c) for c in CODES if basis.assess(self.seed[c],self.policy[c])["ok"]}

    @contextmanager
    def exclusive(self):
        with self.mutex:
            safe(self.home.parent)
            safe(self.home)
            for file in (self.lock,self.active,self.pending,self.backup):
                safe(file)
            expect(not any((self.home/n).exists() for n in ('demo.sqlite3','integrity.key')))
            with self.lock.open('a+b') as stream:
                stream.seek(0)
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
                try:
                    yield
                finally:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)

    def _head(self):
        value=keys.cred_read(self.target)
        expect(value is not None and len(value)==104 and
               hmac.compare_digest(value[:64],self.secret+self.entropy))
        return int.from_bytes(value[64:72],'big'),value[72:].hex()

    def _advance(self,n,ref):
        data=self.secret+self.entropy+n.to_bytes(8,'big')+bytes.fromhex(ref)
        keys.cred_write(self.target,data)
        expect(self._head()==(n,ref))

    def _witness(self,seq,total,ref,prior,category):
        message=f'v1:{seq}:{total}:{ref}:{prior}:{category}'
        return message+':'+self.tag('windows-event-v1',self.scope,message)

    def _match(self):
        count,last=self._head()
        record=audit.latest(self.scope)
        if record is None:
            expect((count,last)==(0,ZERO) and not any(f.exists() for f in (self.active,self.backup)))
            return None,0,0,ZERO
        parts=record.split(':')
        expect(len(parts)==7)
        _,num,events,ref,prior,cat,_=parts
        seq,total=int(num),int(events)
        expect(seq>0 and total>=0 and len(ref)==len(prior)==64)
        expect(hmac.compare_digest(record,self._witness(seq,total,ref,prior,cat)))
        # After event readback but before the credential update, only the exact
        # successor of the credential's sequence and digest may be published.
        if (count,last)!=(seq,ref):
            expect((count+1,last)==(seq,prior) and digest(read(self.pending))==ref)
            self._advance(seq,ref)
        if self.pending.exists() and digest(read(self.pending))==ref:
            self._publish(ref)
        image=read(self.active)
        expect(digest(image)==ref and digest(read(self.backup))==ref)
        self._checked_record=record
        return image,seq,total,ref

    def _publish(self,ref):
        blob=read(self.pending)
        expect(digest(blob)==ref)
        durable(self.backup,blob)
        expect(digest(read(self.backup))==ref)
        os.replace(self.pending,self.active)
        expect(digest(read(self.active))==ref)

    def _commit(self,db,seq,prior):
        main=db.serialize()
        anchor=db.serialize(name='checkpoint_db')
        total=db.execute('SELECT COUNT(*) FROM events').fetchone()[0]
        frame=HEADER.pack(MAGIC,seq,total,len(main),len(anchor))+main+anchor
        sealed=keys.protect(frame,self.entropy)
        expect(0<len(sealed)<=MAX_BYTES and keys.unprotect(sealed,self.entropy)==frame)
        ref=digest(sealed)
        durable(self.pending,sealed)
        expect(digest(read(self.pending))==ref)
        row=db.execute("SELECT actor,action FROM events ORDER BY id DESC LIMIT 1").fetchone()
        category="INIT"
        if row:
            role={"approver":"A","editor":"E","guest":"G"}.get(service.access.recorded_role(row[0]),"X")
            action={"접속":"IN","접속 종료":"OUT","검산 승인":"OK","요청 차단":"DENY",
                    "계약 마감":"CLOSE","정정안 반려":"REJECT","정정안 철회":"CANCEL"}.get(row[1])
            category=role+"-"+(action or ("EXPORT" if row[1].endswith("발행") else "WRITE"))
        message=self._witness(seq,total,ref,prior,category)
        before=audit.latest(self.scope)
        expect(self._head()==(seq-1,prior))
        if seq>1:
            expect(before is not None and before==self._checked_record)
        else:
            expect(before is None)
        try:
            audit.emit(self.scope,message)
        except OSError:
            # Remove only our uncommitted staging file after an unambiguous failure.
            # If the event succeeded, _match can complete publication on reopening.
            if (audit.latest(self.scope)==before and self._head()==(seq-1,prior)
                    and digest(read(self.pending))==ref):
                self.pending.unlink()
            raise
        expect(audit.latest(self.scope)==message)
        self._advance(seq,ref)
        self._publish(ref)

    @contextmanager
    def _memory(self,write,initial=False):
        with recovery_guard(),closing(sqlite3.connect(':memory:',isolation_level=None)) as db:
            image,seq,total,prior=self._match()
            fresh=image is None
            expect(not fresh or initial)
            db.row_factory=sqlite3.Row
            db.execute('PRAGMA temp_store=MEMORY')
            db.execute("ATTACH ':memory:' AS checkpoint_db")
            if not fresh:
                data=keys.unprotect(image,self.entropy)
                magic,num,entries,n,m=HEADER.unpack_from(data)
                expect((magic,num,entries)==(MAGIC,seq,total) and n and m and len(data)==HEADER.size+n+m)
                db.deserialize(data[HEADER.size:HEADER.size+n])
                db.deserialize(data[-m:],name='checkpoint_db')
                expect(db.execute("PRAGMA user_version").fetchone()[0]==recovery.VERSION)
            for name in ('main','checkpoint_db'):
                db.execute(f'PRAGMA {name}.journal_mode=MEMORY')
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA trusted_schema=OFF')
            if not write:
                db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            previous=None
            if fresh:
                self._create(db)
                db.execute(recovery.CREATE)
            else:
                previous=recovery.require_match(db,self.tag)
                expect(previous[8]==total)
                self.verify(db)
            yield db
            changed=write and (fresh or db.total_changes)
            if changed:
                self.verify(db)
                recovery.publish(db,self.tag,previous)
            db.commit()
            if changed:
                self._commit(db,seq+1,prior)

    @staticmethod
    def _create(db):
        for statement in SQL.split(";"):
            if statement.strip():
                db.execute(statement)
        db.execute(notice_history.SQL)
        for table in ("batches","approvals","events","closed","requests","decisions","notice_events"):
            for action in ("UPDATE","DELETE"):
                db.execute(f"CREATE TRIGGER IF NOT EXISTS guard_{table}_{action} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'immutable'); END;")
        db.execute("PRAGMA user_version=5")

    @contextmanager
    def tx(self,write=True,**kwargs):
        with guard(),self.exclusive(),self._memory(write) as db:
            yield db

    def status(self,actor):
        result=super().status(actor)
        result['vault78']={'checked':True,'auditCount':result['count']}
        return result
