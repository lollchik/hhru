import sqlite3
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from hhru_bot.inbox_reconciliation import DirectionProof, Receipt, preview
from hhru_bot.work_discovery import schema


class Preview(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fixture.db"
        self.when = "2001-02-03T10:22:00+00:00"
        self.r = Receipt("alpha", -9, 8, 41, 1, "Example", "Role",
                         "2001-02-03T12:22+02:00", "rejection", True)
        self.q = replace(self.r, profile="beta", topic=7, message=42, kind="incoming")
        self.proof = DirectionProof("beta", "b"*64, self.when, "incoming", True)
        self.add("a", "alpha", "rejection")
        self.add("b", "beta", "unknown")

    def add(self, key, profile, kind):
        db = sqlite3.connect(self.path)
        schema(db)
        with db:
            db.execute("""INSERT INTO work_events
                (fingerprint,profile,company,vacancy,visible_time,kind,state)
                VALUES (?,?,?,?,?,?,?)""",
                (key*64,profile,"Example","Role",self.when,kind,"uncertain"))
        db.close()

    def check(self, *rows, proofs=()):
        before = self.path.read_bytes()
        try:
            return preview(self.path, rows, chat=-9, topics={"alpha":8,"beta":7}, proofs=proofs)
        finally:
            self.assertEqual(self.path.read_bytes(), before)

    def test_exact_profiles_read_only(self):
        self.assertEqual(self.check(self.r,self.q,proofs=[self.proof]), ("a"*64,"b"*64))
        self.assertEqual(self.check(self.r), ("a"*64,))

    def test_group_duplicate_or_reuse(self):
        for rows in [(), (replace(self.r,item_count=2),), (self.r,self.r),
                     (self.r,replace(self.r,message=44)),
                     (self.r,replace(self.q,message=self.r.message))]:
            with self.assertRaises(ValueError):
                self.check(*rows)

    def test_exact_only(self):
        for change in (dict(profile="beta"),dict(chat=-8),dict(topic=7),dict(message=0),
                       dict(company="Other"),dict(vacancy="Other"),dict(kind="invitation"),
                       dict(event_time="2001-02-03T10:22"),dict(exact_minute=False),
                       dict(event_time="2001-02-03T10:23Z"),dict(event_time="2001-02-04T10:22Z")):
            with self.assertRaises(ValueError):
                self.check(replace(self.r,**change))

    def test_direction_required(self):
        p = self.proof
        for proofs in ([], [replace(p,verified=False)], [replace(p,profile="alpha")],
                       [replace(p,fingerprint="c"*64)], [p,p],
                       [replace(p,event_time="2001-02-03T10:23Z")]):
            with self.assertRaises(ValueError):
                self.check(self.r,self.q,proofs=proofs)

    def test_ambiguous_identity(self):
        self.add("c","alpha","invitation")
        with self.assertRaises(ValueError):
            self.check(self.r)

    def test_missing_database(self):
        missing = self.path.with_name("missing.db")
        with self.assertRaises(ValueError):
            preview(missing,[self.r],chat=-9,topics={"alpha":8})
        self.assertFalse(missing.exists())
