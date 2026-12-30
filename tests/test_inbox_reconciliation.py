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


class Groups(TestCase):
    def setUp(self):
        from hhru_bot.inbox_reconciliation import GroupReceipt, Position
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fixture.db"
        db = sqlite3.connect(self.path)
        schema(db)
        self.items = tuple(Position(i, key*64, "alpha", "rejection", "incoming",
                                    "Example", "Role "+key, f"2001-02-03T10:0{i}Z",
                                    True, "Synthetic note "+key)
                           for i, key in enumerate("ab", 1))
        self.group = GroupReceipt("alpha", -9, 8, 41, 2, "rejection", True, self.items)
        with db:
            for x in self.items:
                db.execute("""INSERT INTO work_events
                    (fingerprint,profile,company,vacancy,visible_time,kind,state,excerpt)
                    VALUES (?,?,?,?,?,?,?,?)""",
                    (x.fingerprint,x.profile,x.company,x.vacancy,x.event_time,
                     x.kind,"uncertain",x.text))
        db.close()

    def check(self, *groups, proofs=()):
        before = self.path.read_bytes()
        try:
            return preview(self.path,groups,chat=-9,topics={"alpha":8,"beta":7},proofs=proofs)
        finally:
            self.assertEqual(self.path.read_bytes(),before)

    def test_exact_replay(self):
        expected = tuple(i.fingerprint for i in self.items)
        self.assertEqual(self.check(self.group),expected)
        self.assertEqual(self.check(self.group,self.group),expected)

    def test_incomplete_or_unconfirmed(self):
        for change in (dict(positions=self.items[:1]),dict(item_count=3),dict(item_count=1),
                       dict(confirmed=False),dict(topic=7),dict(positions=self.items[::-1])):
            with self.assertRaises(ValueError):
                self.check(replace(self.group,**change))

    def test_invalid_position(self):
        a,b = self.items
        for change in (dict(number=1),dict(number=3),dict(number=True),dict(direction="outgoing"),
                       dict(direction="unknown"),dict(kind="incoming"),dict(profile="beta"),
                       dict(fingerprint=a.fingerprint),dict(fingerprint=b.fingerprint[:8]),
                       dict(company="Different"),dict(vacancy="Different"),dict(exact_minute=False),
                       dict(text=b.text+" "),dict(text=""),dict(text=a.text),dict(event_time=a.event_time)):
            with self.assertRaises(ValueError):
                self.check(replace(self.group,positions=(a,replace(b,**change))))

    def test_conflicts(self):
        a,b = self.items
        for other in (replace(self.group,message=42),
                      replace(self.group,positions=(a,replace(b,text="Changed"))),
                      replace(self.group,positions=(a,replace(a,number=2)))):
            with self.assertRaises(ValueError):
                self.check(self.group,other)
        with self.assertRaises(ValueError):
            self.check(replace(self.group,positions=(a,replace(a,number=2))))

    def test_group_direction(self):
        db = sqlite3.connect(self.path)
        with db:
            db.execute("UPDATE work_events SET kind='unknown'")
        db.close()
        group = replace(self.group,kind="incoming",
                        positions=tuple(replace(x,kind="incoming") for x in self.items))
        proofs = tuple(DirectionProof(x.profile,x.fingerprint,x.event_time,"incoming",True)
                       for x in self.items)
        for incomplete in ((),proofs[:1]):
            with self.assertRaises(ValueError):
                self.check(group,proofs=incomplete)
        self.assertEqual(self.check(group,group,proofs=proofs),
                         tuple(x.fingerprint for x in self.items))

    def test_ambiguous_even_with_fingerprint(self):
        db = sqlite3.connect(self.path)
        with db:
            db.execute("""INSERT INTO work_events
                SELECT ?,profile,observed_utc,visible_time,company,vacancy,excerpt,kind,state,source
                FROM work_events WHERE fingerprint=?""", ("c"*64,self.items[0].fingerprint))
        db.close()
        with self.assertRaises(ValueError):
            self.check(self.group)
