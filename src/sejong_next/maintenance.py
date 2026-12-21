"""세종 시범 원장 점검과 SQLite 백업 복원 시험. 앱을 종료한 후 실행한다.

python -I maintenance.py backup
python -I maintenance.py check
필요한 경우 앱 실행 때와 같은 --data 경로를 지정한다. 백업에 검증 키는 포함하지
않는다. 복원 시험은 매번 임시 폴더에만 수행하며 원장 교체 기능은 제공하지 않는다.
"""
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
import hashlib
import hmac
import json
import os
import sqlite3
from tempfile import TemporaryDirectory

from service import CODES, KST, Problem, RecoveryProblem, Service, dump, need, recovery_guard
import recovery


# Service의 초기화는 스키마와 키를 생성할 수 있다. 읽기 전용 검증 경로에서는
# 메모리의 기존 키만 주입해 동일한 Service.verify, Service.head를 사용한다.
class _Verifier(Service):
    def __init__(self, key):
        self.secret = key


@dataclass(frozen=True)
class Snapshot:
    digest: str
    batches: int
    approvals: int
    events: int
    heads: tuple

    @property
    def total(self):
        return sum(x[2] for x in self.heads)


def _snapshot(db, verifier):
    version=db.execute("PRAGMA user_version").fetchone()[0]
    need(version in (1,2,3,4,5), "지원하는 시범 원장 판이 아닙니다.")
    need([tuple(r) for r in db.execute("PRAGMA integrity_check")] == [("ok",)], "SQLite 무결성 검사 실패")
    verifier.verify(db)
    # 이력 화면의 표시 건수 제한을 적용하지 않고 모든 업무 행을 비교한다.
    digest = hashlib.sha256()
    counts = {}
    tables=[("batches", "id"), ("approvals", "contract,revision"), ("closed", "contract"),
            ("events", "id"), ("exports", "token_hash"), ("requests", "actor,req")]
    if version>=2:
        tables.append(("decisions","batch"))
    if version>=3:
        tables.append(("notice_events","event"))
    for table, order in tables:
        counts[table] = 0
        for row in db.execute(f"SELECT * FROM {table} ORDER BY {order}"):
            digest.update((dump([table, *row]) + "\n").encode())
            counts[table] += 1
    heads = []
    for code in CODES:
        rev, batch = verifier.head(db, code)
        amount = 0
        if batch is not None:
            row = db.execute("SELECT result FROM batches WHERE contract=? AND id=?", (code, batch)).fetchone()
            need(row is not None, "승인판과 계약 원장이 일치하지 않습니다.")
            result = json.loads(row["result"])
            amount = result["total"]
            need(type(amount) is int and amount == sum(item["amount"] for item in result["items"]),
                 "승인판과 산정 항목의 합계가 일치하지 않습니다.")
        heads.append((code, rev, amount))
    return Snapshot(digest.hexdigest(), counts["batches"], counts["approvals"], counts["events"], tuple(heads))


def _stamp(path):
    need(path.is_file() and not path.is_symlink(), "원장·백업 파일을 확인하세요.")
    need(not any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")),
         "열린 거래 또는 복구할 자료가 있습니다. 앱을 정상 종료한 뒤 다시 시도하세요.")
    info = path.stat()
    return info.st_ino, info.st_size, info.st_mtime_ns


@contextmanager
def _readonly(path):
    before = _stamp(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        yield db
    need(_stamp(path) == before, "검사 중 원장이 변경됐습니다. 앱 종료 후 다시 시도하세요.")


def _clone(db, target):
    # 대상은 호출자가 새로 만든 격리 폴더에만 있으며 기존 파일명은 재사용하지 않는다.
    target.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(target)) as copy:
        db.backup(copy)


def _restore_test(archive, verifier):
    with TemporaryDirectory(prefix="sj-verify-") as scratch:
        restored = Path(scratch).resolve() / "demo.sqlite3"
        with _readonly(archive) as source:
            original = _snapshot(source, verifier)
            _clone(source, restored)
        with _readonly(restored) as db:
            check = _snapshot(db, verifier)
        need(check == original, "백업과 임시 복원 원장 또는 계약별 승인 합계가 다릅니다.")
        return check


def _tag(summary, key):
    # 서명된 행이 통째로 누락되는 경우도 백업 당시와 대조한다.
    return hmac.new(key, b"sejong-demo-archive-v1\0" + summary.digest.encode(), "sha256").hexdigest()[:32]


def _live(db,verifier,home):
    # Only the active ledger is expected to be current. A genuine old archive
    # must remain inspectable without silently becoming the new reference.
    with recovery_guard():
        if db.execute("PRAGMA user_version").fetchone()[0]==recovery.VERSION:
            recovery.open_reference(db,home,readonly=True)
            recovery.require_match(db,verifier.tag)
        else:
            recovery.check(not recovery.present(home),"previous")
        return _snapshot(db,verifier)


def run(action, directory=BASE / "instance"):
    """현재 판 요약, 백업 경로, 최신 사본 일치 여부를 반환한다."""
    need(action in ("backup", "check"), "점검 명령을 확인하세요.")
    home = Path(directory).resolve()
    current, keyfile, folder = home / "demo.sqlite3", home / "integrity.key", home / "backups"
    if not current.is_file() or not keyfile.is_file():
        raise RecoveryProblem("ledger")
    need(not keyfile.is_symlink() and keyfile.stat().st_size == 32, "기존 검증 키를 확인하세요.")
    need(not folder.is_symlink() and folder.resolve().parent == home, "백업 폴더 위치를 확인하세요.")
    key = keyfile.read_bytes()
    need(len(key) == 32, "검증 키를 확인하세요.")
    verifier = _Verifier(key)
    if action == "check":
        with _readonly(current) as db:
            live = _live(db,verifier,home)
        latest = max(folder.glob("sejong-*.sqlite3"), default=None)
        if latest is None:
            return live, None, None
        saved = _restore_test(latest, verifier)
        need(latest.stem.endswith("-" + _tag(saved, key)), "백업 당시의 원장 지문과 일치하지 않습니다.")
        return live, latest, saved == live

    folder.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(prefix=".prepare-", dir=folder) as scratch:
        staged = Path(scratch) / "snapshot.sqlite3"
        with _readonly(current) as db:
            live = _live(db,verifier,home)
            _clone(db, staged)
        restored = _restore_test(staged, verifier)
        need(restored == live, "원본과 복원 결과가 달라 백업을 보관하지 않았습니다.")
        timestamp = datetime.now(KST).strftime("%Y%m%d-%H%M%S-%f")
        archive = folder / f"sejong-{timestamp}-{_tag(live, key)}.sqlite3"
        # 검증된 파일만 같은 볼륨에 공개하며 이전 백업과 이름이 겹치면 중단한다.
        if os.name == "nt":
            staged.rename(archive)  # Windows의 rename은 대상이 이미 존재하면 실패한다.
        else:
            os.link(staged, archive)
    return live, archive, True


def assess_archive(directory,archive):
    """Read an existing verified backup against today's checkpoint, without replacing anything."""
    home=Path(directory).resolve()
    path=Path(archive)
    folder=home/"backups"
    keyfile=home/"integrity.key"
    need(not folder.is_symlink() and not folder.is_junction() and path.parent==folder
         and path.name.startswith("sejong-") and path.suffix==".sqlite3"
         and path.is_file() and not path.is_symlink() and keyfile.is_file()
         and not keyfile.is_symlink() and keyfile.stat().st_size==32,"보관한 백업 위치와 키를 확인하세요.")
    key=keyfile.read_bytes()
    verifier=_Verifier(key)
    restored=_restore_test(path,verifier)
    need(path.stem.endswith("-"+_tag(restored,key)),"백업 당시의 원장 지문과 일치하지 않습니다.")
    with _readonly(path) as db,recovery_guard():
        need(_snapshot(db,verifier)==restored,"복원 대조 중 백업이 변경됐습니다.")
        recovery.open_reference(db,home,readonly=True)
        reference=recovery.read(db,verifier.tag)
        if db.execute("PRAGMA user_version").fetchone()[0]<3:
            return "previous"
        return recovery.compare(recovery.capture(db),reference)


def main(args=None):
    parser = argparse.ArgumentParser(description="앱 종료 후 실행하는 세종 시범 원장 백업·점검")
    parser.add_argument("action", choices=("backup", "check"))
    parser.add_argument("--data", type=Path, default=BASE / "instance", help="앱과 같은 원장 폴더")
    opts = parser.parse_args(args)
    try:
        summary, archive, match = run(opts.action, opts.data)
        if opts.action=="check" and not match and archive is not None:
            reason=assess_archive(opts.data,archive)
            if reason in recovery.MESSAGES:
                print("백업 사본 대조  "+recovery.MESSAGES[reason],file=sys.stderr)
    except RecoveryProblem as error:
        print("중단  "+str(error),file=sys.stderr)
        return 1
    except Problem as error:
        print("중단  " + str(error), file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, IndexError):
        print("중단  원장과 키, 백업 폴더 권한 및 저장 장치를 확인하세요.", file=sys.stderr)
        return 1
    print(f"원장 확인  검산 {summary.batches}건 · 승인 {summary.approvals}건 · 감사 {summary.events}건")
    print(f"계약별 최신 승인 합계  {summary.total:,}원")
    if archive is None:
        print("아직 백업이 없습니다. backup 명령으로 복원 시험을 진행하세요.")
    else:
        print("임시 복원 검증 완료  " + str(archive))
        if not match:
            print("현재 원장과 최신 백업이 다릅니다. 변경 이력을 먼저 확인하세요.", file=sys.stderr)
            return 2
        print("현재 원장·복원 기록·계약별 승인 합계 일치")
    print("integrity.key는 백업에 포함되지 않습니다. 원래 키는 별도로 보호하세요.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

