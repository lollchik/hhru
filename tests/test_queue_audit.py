import json
from pathlib import Path
import socket
import sqlite3
import tempfile
import unittest

from hhru_bot.queue_audit import audit, classify, peer


class Audit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root/"dot-inbox"
        self.shared = self.root/"hh-daily"
        for directory in (self.folder,self.shared):
            directory.mkdir(mode=0o700)
        self.config = self.folder/"routes.json"
        self.config.touch(mode=0o600)
        self.config.write_text('{"demo":9}')
        self.db = self.folder/"discovery.sqlite3"
        self.db.touch(mode=0o600)
        self.row = ["a"*64,"demo","2001-01-01T10:01:00Z","2001-01-01T10:00:00Z",
                    "incoming","pending","direct_hh"]
        self.now = 978343300
        db = sqlite3.connect(self.db)
        with db:
            db.execute("CREATE TABLE work_events(fingerprint,profile,observed_utc,visible_time,"
                       "kind,state,source,excerpt)")
            db.execute("INSERT INTO work_events VALUES(?,?,?,?,?,?,?,?)",self.row+["private sample"])
        db.close()

    def test_metadata_only(self):
        for name in ("halt","market-halt"):
            (self.shared/name).touch(mode=0o600)
        def signature():
            return {p.name:p.stat().st_ctime_ns for p in self.root.rglob("*")}
        before = signature()
        result = audit(self.root,self.now)
        self.assertEqual(len(result["stops"]),2)
        self.assertEqual(result["classifications"],{"independent_proof_required":1})
        self.assertFalse(result["delivery"] or result["enqueue"])
        for sensitive in ("demo","private sample","a"*64):
            self.assertNotIn(sensitive,json.dumps(result))
        self.assertEqual(before,signature())

    def test_untrusted(self):
        for n,value,code in [(1,"other","invalid_metadata"),(3,None,"invalid_time"),
                             (4,"other","unsupported"),(5,"uncertain","uncertain"),
                             (6,"other","unsupported")]:
            row = self.row.copy()
            row[n] = value
            self.assertEqual(classify(row,self.now,{"demo":9}),code)
        self.assertEqual(classify(self.row,self.now+600,{"demo":9}),"stale")

    def test_conflict(self):
        self.config.write_text('{"demo":9,"demo":8}')
        self.assertEqual(audit(self.root,self.now)["audit"],"unverified")

    def test_busy(self):
        (self.folder/"discovery.sqlite3-wal").touch()
        self.assertEqual(audit(self.root,self.now)["audit"],"unverified")

    def test_permissions(self):
        self.db.chmod(0o644)
        self.assertEqual(audit(self.root,self.now)["audit"],"unverified")

    def test_peer(self):
        a,b = socket.socketpair()
        with a,b:
            peer(a)
