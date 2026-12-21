"""P38. 격리된 시범 원장과 정상 생성한 사본만 사용해 복구 전후를 대조한다."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch

import access
import maintenance
import recovery
import service
if __package__:
    from .test_ledger import body, correction
else:
    from test_ledger import body, correction


EDITOR = access.GRANTS["editor"]
APPROVER = access.GRANTS["approver"]


class TestRecovery38(unittest.TestCase):
    def setUp(self):
        sandbox = TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name).resolve()
        self.home = self.root / "instance"
        self.app = service.Service(self.home)
        self.live = self.app.dbfile
        self.reference = recovery.location(self.home)
        # 아래의 복원 모의 시험은 이 시험 전용 임시 폴더 안에서만 수행한다.
        for path in (self.live, self.reference):
            self.assertIn(self.root, path.resolve().parents)
            self.assertTrue(path.is_file())
        self.assertNotIn(self.home, self.reference.resolve().parents)

    def approve(self, contract="A01"):
        batch = self.app.change(EDITOR, "sample", body(contract))
        self.assertEqual(self.app.change(APPROVER, "approve", body(contract, id=batch)), batch)
        return batch

    def revise(self, contract="A01"):
        edit = self.app.export(EDITOR, "edit", body(contract, 1))
        batch = self.app.change(EDITOR, "correct", correction(contract, edit))
        self.app.change(APPROVER, "approve", body(contract, 1, id=batch))
        return batch

    def capture(self, name):
        """복사 시점에 거래가 종료된 두 파일을 따로 보관한다."""
        pair = self.root / (name + ".ledger"), self.root / (name + ".reference")
        for source, target in zip((self.live, self.reference), pair):
            copyfile(source, target)
        return pair

    def current(self):
        state = self.app.status(APPROVER)
        view = state["recovery"]
        self.assertEqual(view, self.app.status(EDITOR)["recovery"])
        self.assertEqual(view["state"], "match")
        self.assertEqual(view["org"], "S01")
        self.assertEqual(view["eventCount"], state["count"])
        expected = [dict(contract=c, revision=state["profiles"][c]["revision"],
                         batch=state["profiles"][c]["batch"]) for c in ("A01", "C01")]
        self.assertEqual(view["heads"], expected)
        return view

    def fingerprints(self):
        paths = [self.live, self.reference]
        paths.extend(sorted((self.home / "backups").glob("*.sqlite3")))
        return [(p.name, sha256(p.read_bytes()).hexdigest() if p.exists() else None)
                for p in paths]

    def blocked(self):
        # 같은 세션에서의 재시도, 새 프로세스에 준하는 재개방, 관리 명령을 모두 확인한다.
        # A01 1판이 있고 C01은 미접수인 사례이므로 정상이라면 가능한 요청들이다.
        before = self.fingerprints()
        attempts = (
            ("status", lambda: self.app.status(APPROVER)),
            ("change", lambda: self.app.change(EDITOR, "sample", body("C01"))),
            ("record", lambda: self.app.record(EDITOR, "접속")),
            ("report", lambda: self.app.export(APPROVER, "report", body(id=1))),
            ("check", lambda: maintenance.run("check", self.home)),
            ("backup", lambda: maintenance.run("backup", self.home)),
            ("restart", lambda: service.Service(self.home)),
        )
        for label, action in attempts:
            with self.subTest(action=label):
                with self.assertRaises(service.Problem) as exc:
                    action()
                self.assertEqual(exc.exception.status, 503)
                self.assertTrue(str(exc.exception).startswith("[복구 기준]"))
                self.assertNotIn(str(self.root), str(exc.exception))
                self.assertEqual(self.fingerprints(), before)

    def test_separate_checkpoint_is_not_in_ledger_or_backup_and_excludes_key(self):
        self.approve()
        _, backup, matched = maintenance.run("backup", self.home)
        self.assertTrue(matched)
        self.assertEqual(backup.parent, self.home / "backups")
        self.assertNotIn(backup.parent, self.reference.resolve().parents)
        key = (self.home / "integrity.key").read_bytes()
        for path in (self.live, backup, self.reference):
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
                names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertEqual("checkpoint" in names, path == self.reference)
                if path == self.reference:
                    self.assertFalse({"batches", "approvals", "events", "exports"} & names)
                    self.assertGreater(conn.execute("SELECT count(*) FROM checkpoint").fetchone()[0], 0)
            # 실패 시에도 검증 키나 데이터베이스 바이트를 출력하지 않는다.
            raw = path.read_bytes()
            self.assertFalse(key in raw or key.hex().encode() in raw)

    def test_pending_and_approved_heads_survive_reopen_for_both_jobs(self):
        initial = self.current()
        self.assertEqual([x["revision"] for x in initial["heads"]], [0, 0])
        first = self.app.change(EDITOR, "sample", body())
        pending = self.current()
        self.assertEqual(pending["heads"], initial["heads"])
        self.assertGreater(pending["eventCount"], initial["eventCount"])
        self.app.change(APPROVER, "approve", body(id=first))
        second = self.approve("C01")
        revised = self.revise()
        view = self.current()
        self.assertEqual(view["heads"], [
            {"contract":"A01", "revision":2, "batch":revised},
            {"contract":"C01", "revision":1, "batch":second}])
        self.app = service.Service(self.home)
        self.assertEqual(self.current(), view)

    def test_replacing_current_with_older_approved_backup_holds_all_operations(self):
        self.approve()
        _, earlier, _ = maintenance.run("backup", self.home)
        self.revise()
        expected = self.current()
        _, latest, _ = maintenance.run("backup", self.home)
        self.assertNotEqual(earlier, latest)
        # 앞선 정상 백업도 당시의 원장과 대조가 끝난 파일이다.
        copyfile(earlier, self.live)
        self.blocked()
        copyfile(latest, self.live)
        self.app = service.Service(self.home)
        self.assertEqual(self.current(), expected)
        self.assertTrue(maintenance.run("check", self.home)[2])

    def test_audit_history_rollback_even_when_approval_heads_are_unchanged(self):
        self.approve()
        before = self.current()
        _, earlier, _ = maintenance.run("backup", self.home)
        self.app.record(EDITOR, "접속")
        after = self.current()
        self.assertEqual(before["heads"], after["heads"])
        self.assertEqual(before["eventCount"] + 1, after["eventCount"])
        self.assertFalse(maintenance.run("check", self.home)[2])
        copyfile(earlier, self.live)
        self.blocked()

    def test_distinct_valid_audit_branches_with_same_counts_and_approvals(self):
        self.approve()
        start = self.capture("start")
        self.app.record(EDITOR, "접속")
        left = self.current()
        left_db, _ = self.capture("left")
        # 이전에 보관한 온전한 한 쌍으로 두 번째 가상 작업 흐름을 시작한다.
        for src, dst in zip(start, (self.live, self.reference)):
            copyfile(src, dst)
        self.app = service.Service(self.home)
        self.app.record(APPROVER, "접속")
        right = self.current()
        self.assertEqual(left["heads"], right["heads"])
        self.assertEqual(left["eventCount"], right["eventCount"])
        copyfile(left_db, self.live)
        self.blocked()

    def test_missing_reference_is_never_automatically_recreated(self):
        self.approve()
        expected = self.current()
        saved = self.root / "reserved.reference"
        self.reference.rename(saved)
        self.blocked()
        self.assertFalse(self.reference.exists())
        saved.rename(self.reference)
        self.app = service.Service(self.home)
        self.assertEqual(self.current(), expected)

    def test_empty_reference_is_not_initialized_as_a_new_installation(self):
        self.approve()
        self.reference.rename(self.root / "reserved.reference")
        self.reference.touch(exist_ok=False)
        self.blocked()
        self.assertEqual(self.reference.stat().st_size, 0)

    def test_previous_reference_cannot_be_advanced_from_the_ledger(self):
        self.approve()
        _, previous = self.capture("prior")
        self.revise()
        copyfile(previous, self.reference)
        self.blocked()

    def test_reference_from_a_different_installation_is_rejected(self):
        self.approve()
        other_home = self.root / "other" / "instance"
        other = service.Service(other_home)
        other_id = other.change(EDITOR, "sample", body())
        other.change(APPROVER, "approve", body(id=other_id))
        self.assertEqual(self.current()["heads"], other.status(EDITOR)["recovery"]["heads"])
        foreign = recovery.location(other_home)
        self.assertIn(self.root, foreign.resolve().parents)
        self.assertNotEqual(foreign, self.reference)
        copyfile(foreign, self.reference)
        self.blocked()

    def test_previous_matched_pair_demonstrates_same_machine_limit(self):
        self.approve()
        previous = self.current()
        pair = self.capture("previous")
        self.revise()
        self.assertEqual(self.current()["heads"][0]["revision"], 2)
        # 외부 보관본 없이 두 파일이 같은 시점으로 돌아가면 독립 근거가 남지 않는다.
        for src, dst in zip(pair, (self.live, self.reference)):
            copyfile(src, dst)
        self.app = service.Service(self.home)
        self.assertEqual(self.current(), previous)

    def test_failed_approval_rolls_back_both_current_and_reference(self):
        first = self.app.change(EDITOR, "sample", body())
        original = self.current()
        append = self.app.log
        def fail(*args, **kwargs):
            append(*args, **kwargs)
            raise RuntimeError("synthetic transaction failure")
        request = body(id=first)
        with patch.object(self.app, "log", side_effect=fail):
            with self.assertRaises(RuntimeError):
                self.app.change(APPROVER, "approve", request)
        self.app = service.Service(self.home)
        self.assertEqual(self.current(), original)
        self.app.change(APPROVER, "approve", request)
        confirmed = self.current()
        self.assertEqual(confirmed["heads"][0]["revision"], 1)
        self.app.change(APPROVER, "approve", request)
        self.assertEqual(self.current(), confirmed)

    def test_concurrent_approvals_publish_both_heads_and_latest_audit(self):
        other = service.Service(self.home)
        jobs = ("A01", "C01")
        bids = [self.app.change(EDITOR, "sample", body(job)) for job in jobs]
        initial = self.current()
        gate = Barrier(2, timeout=10)
        def submit(store, job, bid):
            gate.wait()
            return store.change(APPROVER, "approve", body(job, id=bid))
        with ThreadPoolExecutor(max_workers=2) as workers:
            result = list(workers.map(submit, (self.app, other), jobs, bids))
        self.assertEqual(result, bids)
        view = self.current()
        self.assertEqual([r["batch"] for r in view["heads"]], bids)
        self.assertEqual(view["eventCount"], initial["eventCount"] + 2)
        self.assertEqual(other.status(EDITOR)["recovery"], view)
        self.assertEqual(service.Service(self.home).status(APPROVER)["recovery"], view)
