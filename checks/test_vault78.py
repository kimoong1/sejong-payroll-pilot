"""P78 Windows integration tests. Only temporary stores and isolated test keys.

Run with the bundled Windows Python, -I -B -X utf8. The synthetic Application
log witnesses remain in Windows under their normal retention policy.
"""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "sejong_next"))
import access
import g07_78
import g09_78
import service
import vault78


EDITOR = access.GRANTS["editor"]
APPROVER = access.GRANTS["approver"]


class P78VaultChecks(unittest.TestCase):
    def setUp(self):
        if os.name != "nt":
            self.fail("Windows DPAPI, credential and Application log APIs required")
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory(prefix="P78-check-"))).resolve()
        self.home = self.root / "instance"
        read, write = g07_78.cred_read, g07_78.cred_write
        mine = set()

        def checked_read(target):
            if not re.fullmatch(r"test-[0-9a-f]{32}", target):
                raise AssertionError("Refusing non-test credential access")
            return read(target)

        def cleanup(target):
            try:
                g07_78.cred_delete_test(target)
            finally:
                self.assertIsNone(checked_read(target))

        def checked_write(target, value):
            if target not in mine:
                if checked_read(target) is not None:
                    raise AssertionError("Refusing an existing test credential")
                mine.add(target)
                stack.callback(cleanup, target)
            return write(target, value)

        stack.enter_context(patch.object(g07_78, "cred_read", checked_read))
        stack.enter_context(patch.object(g07_78, "cred_write", checked_write))
        self.v = self.reopen()
        self.assertTrue(self.v.target in mine)
        for f in (self.v.active, self.v.backup, self.v.pending):
            self.assertTrue(f.resolve().is_relative_to(self.root))
            self.assertFalse(f.is_symlink())
        self.assertEqual(len(self.v.secret), 32)

    def reopen(self):
        v = vault78.VaultService(self.home, testing=True)
        self.assertTrue(bool(re.fullmatch(r"[0-9a-f]{32}", v.scope)))
        self.assertTrue(v.target == "test-" + v.scope)
        return v

    def record(self):
        self.v.record("guest", "요청 차단", 403)

    def blocked(self, action):
        # Do not accept unrelated driver errors as an intentional denial.
        with self.assertRaises(service.Problem) as error:
            action()
        self.assertEqual(error.exception.status, 503)
        self.assertFalse(str(self.root) in str(error.exception))

    def clean_files(self):
        self.assertTrue(self.v.active.is_file() and self.v.backup.is_file())
        self.assertFalse(self.v.pending.exists())
        for f in self.root.rglob("*"):
            self.assertFalse(f.is_symlink() or f.is_junction())
            if not f.is_file():
                continue
            self.assertFalse(f.name.endswith((".sqlite3", ".key", "-wal", "-shm", "-journal")))
            data = f.read_bytes()
            # Do not expose binary contents even in an assertion report.
            for value in (b"SQLite format 3\x00", self.v.secret, self.v.secret.hex().encode(),
                          self.v.entropy, self.v.entropy.hex().encode(),
                          "요청 차단".encode(), b"S01:editor:U01"):
                self.assertFalse(value in data, "Unprotected material in test directory")

    def test_encrypted_records_restart_and_witness(self):
        self.record()
        first = g09_78.latest(self.v.scope)
        self.record()
        second = g09_78.latest(self.v.scope)
        self.assertTrue(first and second and first != second)
        self.assertTrue(bool(re.fullmatch(r"v1:\d+:\d+(?::[0-9a-f]{64}){2}:G-DENY:[0-9a-f]{64}", second)))
        self.assertTrue(second.split(":")[4] == first.split(":")[3])
        generation = int(second.split(":")[1])
        self.assertEqual(generation, 1 + int(first.split(":")[1]))
        key_head = g07_78.cred_read(self.v.target)
        self.assertTrue(key_head is not None and len(key_head) == 104)
        self.assertEqual(int.from_bytes(key_head[64:72], "big"), generation)
        self.assertTrue(key_head[72:].hex() == second.split(":")[3])
        for path in (self.v.active, self.v.backup):
            self.assertTrue(hashlib.sha256(path.read_bytes()).hexdigest() == second.split(":")[3])
        self.assertFalse(any(value in second for value in (
            self.v.secret.hex(), "S01:editor", str(self.root), "guest")))
        before = self.v.status(EDITOR)
        self.assertEqual(int(second.split(":")[2]), before["count"])
        self.assertGreaterEqual(before["count"], 2)
        again = self.reopen()
        self.assertTrue(again.scope == self.v.scope and again.secret == self.v.secret)
        after = again.status(EDITOR)
        self.assertTrue(after["integrity"] and after["events"] == before["events"])
        self.assertEqual(after["recovery"]["state"], "match")
        self.assertEqual(after["count"], before["count"])
        self.clean_files()

    def test_sample_totals_and_approval_survive_restart(self):
        for contract in ("A01", "C01"):
            args = dict(contract=contract, base=0, request=uuid4().hex)
            batch = self.v.change(EDITOR, "sample", args)
            approve = dict(args, request=uuid4().hex, id=batch)
            self.assertEqual(self.v.change(APPROVER, "approve", approve), batch)
        again = self.reopen()
        view = again.status(APPROVER)
        self.assertTrue(view["integrity"])
        self.assertEqual([x["revision"] for x in view["recovery"]["heads"]], [1, 1])
        with again.tx(False) as db:
            entries = db.execute("PRAGMA database_list").fetchall()
            self.assertEqual({row[1] for row in entries if row[1] != "temp"}, {"main","checkpoint_db"})
            self.assertTrue(all(row[2] == "" for row in entries))
            self.assertEqual(db.execute("PRAGMA temp_store").fetchone()[0], 2)
            rows = db.execute("SELECT contract, result FROM batches ORDER BY contract")
            amounts = {k:json.loads(s)["total"] for k,s in rows}
        self.assertEqual(amounts, {"A01":3274607, "C01":3329210})
        self.clean_files()

    def test_damaged_ciphertext_not_silently_replaced(self):
        self.record()
        self.record()
        bad = self.v.active.read_bytes()[:-1]
        self.v.active.write_bytes(bad)
        self.blocked(self.reopen)
        self.assertTrue(self.v.active.read_bytes() == bad)

    def test_missing_key_not_regenerated(self):
        self.record()
        old = hashlib.sha256(self.v.active.read_bytes()).digest()
        g07_78.cred_delete_test(self.v.target)
        self.blocked(self.reopen)
        self.assertIsNone(g07_78.cred_read(self.v.target))
        self.assertTrue(hashlib.sha256(self.v.active.read_bytes()).digest() == old)

    def test_missing_backup_blocks_without_recreating_either_file(self):
        self.record()
        original = self.v.active.read_bytes()
        self.v.backup.unlink()
        self.blocked(self.reopen)
        self.assertFalse(self.v.backup.exists())
        self.assertTrue(self.v.active.read_bytes() == original)

    def test_user_protection_unavailable_leaves_no_plaintext_fallback(self):
        self.record()
        saved = self.v.active.read_bytes()
        anchor = g09_78.latest(self.v.scope)
        with patch.object(g07_78, "protect", side_effect=OSError("synthetic unavailable")) as wrap:
            self.blocked(self.record)
            self.assertTrue(wrap.called)
        self.assertTrue(self.v.active.read_bytes() == saved)
        self.assertTrue(g09_78.latest(self.v.scope) == anchor)
        self.clean_files()

    def test_prior_active_and_backup_pair_blocked(self):
        self.record()
        self.record()
        saved = [(f,f.read_bytes()) for f in (self.v.active, self.v.backup)]
        old_witness = g09_78.latest(self.v.scope)
        self.record()
        latest = g09_78.latest(self.v.scope)
        self.assertTrue(latest and latest != old_witness)
        for path, payload in saved:
            path.write_bytes(payload)
        self.blocked(self.reopen)
        self.assertTrue(all(f.read_bytes() == data for f,data in saved))
        self.assertTrue(g09_78.latest(self.v.scope) == latest)

    def test_prior_pair_and_simulated_prior_os_witness_blocked_by_key_head(self):
        self.record()
        old = [(p,p.read_bytes()) for p in (self.v.active, self.v.backup)]
        witness = g09_78.latest(self.v.scope)
        self.record()
        current = g09_78.latest(self.v.scope)
        self.assertTrue(witness and current and current != witness)
        head = g07_78.cred_read(self.v.target)
        for p, payload in old:
            p.write_bytes(payload)
        # Never change Windows event records. Simulate a stale read in this process only.
        with patch.object(g09_78, "latest", return_value=witness) as lookup:
            self.blocked(self.reopen)
            self.assertTrue(lookup.called)
        self.assertTrue(all(p.read_bytes() == data for p,data in old))
        self.assertTrue(g07_78.cred_read(self.v.target) == head)
        self.assertTrue(g09_78.latest(self.v.scope) == current)

    def test_missing_witness_blocks_reopen(self):
        self.record()
        before = self.v.active.read_bytes()
        with patch.object(g09_78, "latest", return_value=None) as lookup:
            self.blocked(self.reopen)
            self.assertTrue(lookup.called)
        self.assertTrue(self.v.active.read_bytes() == before)
        self.assertTrue(self.reopen().status(EDITOR)["integrity"])

    def test_unavailable_witness_blocks_reopen(self):
        self.record()
        with patch.object(g09_78, "latest", side_effect=OSError("synthetic unavailable")) as lookup:
            self.blocked(self.reopen)
            self.assertTrue(lookup.called)
        self.assertTrue(self.reopen().status(EDITOR)["integrity"])

    def test_failed_witness_write_never_publishes_change(self):
        self.record()
        self.record()
        before = self.v.status(EDITOR)
        saved = self.v.active.read_bytes()
        anchor = g09_78.latest(self.v.scope)
        with patch.object(g09_78, "emit", side_effect=OSError("synthetic unavailable")) as emit:
            self.blocked(self.record)
            self.assertTrue(emit.called)
        self.assertTrue(g09_78.latest(self.v.scope) == anchor)
        self.assertTrue(self.v.active.read_bytes() == saved)
        after = self.reopen().status(EDITOR)
        self.assertEqual(before["count"], after["count"])
        self.assertTrue(before["events"] == after["events"])
        self.clean_files()

    def interrupted_after_witness(self, method):
        self.record()
        before = self.v.status(EDITOR)["count"]
        old = self.v.active.read_bytes()
        previous = g09_78.latest(self.v.scope)
        with patch.object(self.v, method, side_effect=OSError("synthetic interruption")) as step:
            self.blocked(self.record)
            self.assertTrue(step.called)
        # The OS event is the commit point. Only its exact sealed image can be replayed.
        witness = g09_78.latest(self.v.scope)
        self.assertTrue(witness and witness != previous)
        self.assertTrue(self.v.active.read_bytes() == old)
        pending = self.v.pending.read_bytes()
        self.assertTrue(hashlib.sha256(pending).hexdigest() == witness.split(":")[3])
        for _ in range(2):
            after = self.reopen().status(EDITOR)
            self.assertEqual(after["count"], before + 1)
            self.assertTrue(self.v.active.read_bytes() == pending == self.v.backup.read_bytes())
            self.assertTrue(g09_78.latest(self.v.scope) == witness)
            self.clean_files()

    def test_restart_after_event_before_key_head_advancement(self):
        self.interrupted_after_witness("_advance")

    def test_restart_after_key_head_before_active_publication(self):
        self.interrupted_after_witness("_publish")

    def test_restart_blocks_incomplete_pending_after_event(self):
        self.record()
        previous = self.v.active.read_bytes()
        with patch.object(self.v, "_advance", side_effect=OSError("synthetic interruption")) as step:
            self.blocked(self.record)
            self.assertTrue(step.called)
        self.v.pending.write_bytes(self.v.pending.read_bytes()[:-1])
        self.blocked(self.reopen)
        self.assertTrue(self.v.active.read_bytes() == previous)


if __name__ == "__main__":
    unittest.main(verbosity=2)
