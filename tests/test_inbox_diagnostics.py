import sqlite3
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from hhru_bot import inbox_diagnostics as diag
from hhru_bot.inbox_cli import run


class Diagnostics(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        diag.begin()
        self.addCleanup(diag.begin)

    def test_protective_and_unknown(self):
        for code in ("challenge","login","identity","blocked","http_403","http_429",
                     "unstable_window","arbitrary private detail"):
            diag.begin()
            diag.stage("sample")
            rec=diag.failure(self.root,ValueError(code))
            self.assertEqual(rec["action"],"halt")
            self.assertEqual(rec["reason"],code if code in diag.CODES else "unknown")
        path=self.root/"discovery-failure.json"
        self.assertNotIn("private detail",path.read_text())
        self.assertEqual(path.stat().st_mode & 0o777,0o600)
        self.assertEqual(diag.failure(self.root,TimeoutError())["action"],"halt")

    def test_only_confirmed_contention(self):
        db=sqlite3.connect(self.root/"temp.db")
        other=sqlite3.connect(self.root/"temp.db",timeout=0)
        self.addCleanup(db.close)
        self.addCleanup(other.close)
        db.execute("BEGIN IMMEDIATE")
        def busy(db,root):
            diag.stage("storage")
            other.execute("BEGIN IMMEDIATE")
        with patch.object(diag.time,"time",return_value=100):
            self.assertEqual(run(self.root,"discover",busy)["action"],"backoff")
            self.assertEqual(run(self.root,"discover",busy)["reason"],"local_backoff")
        with patch.object(diag.time,"time",return_value=701):
            self.assertFalse(diag.waiting(self.root))
            diag.stage("storage")
            try:
                busy(db,self.root)
            except sqlite3.OperationalError as exc:
                self.assertEqual(diag.failure(self.root,exc)["action"],"halt")
                diag.signal("http_429")
                self.assertEqual(diag.classify(exc),"http_429")

    def test_unknown_persists(self):
        def stop(db,root):
            diag.stage("widget")
            raise RuntimeError("never persist")
        for _ in range(2):
            with self.assertRaises((ValueError,RuntimeError)):
                run(self.root,"discover",stop)
        data=(self.root/"discovery-failure.json").read_text()
        self.assertNotIn("never persist",data)
        self.assertIn("widget",data)
        self.assertIn("unknown",data)
