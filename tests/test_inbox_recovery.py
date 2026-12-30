import fcntl
import json
import sqlite3
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from hhru_bot.inbox_recovery import Incident, recover


class Recovery(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stop = self.root / "discovery.stop"
        self.stop.touch(mode=0o600)
        self.failure = self.root / "discovery-failure.json"
        self.failure.touch(mode=0o600)
        ns = self.stop.stat().st_mtime_ns
        self.inc = Incident("demo", ns // (10 ** 9), ns, True)
        self.record = dict(utc=self.inc.utc, stage="unknown", reason="unknown", action="halt")
        self.failure.write_text(json.dumps(self.record))
        self.queue = self.root / "discovery.sqlite3"
        self.queue.touch(mode=0o600)
        db = sqlite3.connect(self.queue)
        db.executescript("CREATE TABLE work_events(state TEXT); INSERT INTO work_events VALUES('uncertain');")
        db.close()
        self.proof = dict(profile="demo", normal=True, exact_owner=True, contact_clear=True, restricted=False)
        self.verify = Mock(return_value=self.proof)

    def attempt(self, **kw):
        return recover(self.root, "demo", self.inc, verify=self.verify, **kw)

    def test_operator_only(self):
        before = self.queue.read_bytes()
        with self.assertRaises(ValueError):
            self.attempt()
        self.verify.assert_not_called()
        self.assertTrue(self.attempt(confirmed=True)["recovered"])
        self.assertFalse(self.stop.exists())
        self.assertEqual(self.queue.read_bytes(), before)
        archive = self.root / f"recovery-{self.inc.utc}"
        self.assertTrue((archive / "original.stop").exists())
        self.assertNotIn("demo", (archive / "operator.json").read_text())
        self.assertTrue((archive / "verified.json").exists())

    def test_protective(self):
        for reason in ("blocked", "captcha", "login", "identity", "403", "429", "timeout"):
            self.failure.write_text(json.dumps(dict(self.record, reason=reason)))
            with self.assertRaises(ValueError):
                self.attempt(confirmed=True)
        self.verify.assert_not_called()
        self.assertTrue(self.stop.exists())

    def test_no_evidence(self):
        for change in (dict(profile="other"), dict(ordinary_access=False), dict(marker_ns=1)):
            with self.assertRaises(ValueError):
                recover(self.root, "demo", replace(self.inc, **change), verify=self.verify, confirmed=True)
        self.verify.assert_not_called()

    def denied(self):
        for _ in range(2):
            with self.assertRaises((ValueError, FileExistsError)):
                self.attempt(confirmed=True)
        self.assertTrue(self.stop.exists())
        self.verify.assert_called_once_with("demo")

    def test_wrong(self):
        self.proof["profile"] = "other"
        self.denied()

    def test_missing(self):
        del self.proof["exact_owner"]
        self.denied()

    def test_restricted(self):
        self.proof["restricted"] = True
        self.denied()

    def test_race(self):
        def changed(_):
            self.failure.write_text("{}")
            return self.proof
        self.verify.side_effect = changed
        self.denied()

    def test_lock(self):
        with (self.root / "discovery.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                self.attempt(confirmed=True)
        self.verify.assert_not_called()

    def test_interruption(self):
        with patch.object(Path, "rename", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.attempt(confirmed=True)
        with self.assertRaises(FileExistsError):
            self.attempt(confirmed=True)
        self.assertTrue(self.stop.exists())
        self.verify.assert_called_once()

    def test_bad_queue(self):
        self.queue.write_bytes(b"invalid")
        with self.assertRaises(sqlite3.DatabaseError):
            self.attempt(confirmed=True)
        self.verify.assert_not_called()
        self.assertTrue(self.stop.exists())
