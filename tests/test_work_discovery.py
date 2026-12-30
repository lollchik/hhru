"""No saved sessions, external requests or delivery."""
import sqlite3
from datetime import datetime, timedelta, timezone
from unittest import TestCase

from hhru_bot.work_discovery import WINDOW, ingest


class Discovery(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.start = datetime(2001, 2, 3, 10, 0, 20, tzinfo=timezone.utc)
        self.sample = dict(vacancy="8", company="Example", job="Example role",
                           discard=True, label="09:10", preview="First preview")

    def record(self, minutes, *rows, profile="alpha"):
        win = dict(visible=max(1,len(rows)), cards=4, rows=list(rows))
        return ingest(self.db, profile, win, self.start+timedelta(minutes=minutes))

    def test_baseline_and_isolation(self):
        for profile in ("alpha","beta","gamma"):
            self.assertEqual(self.record(0,self.sample,profile=profile)["baseline"],1)
        self.assertNotIn("First preview", "".join(self.db.iterdump()))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM work_events").fetchone()[0],0)

    def test_new_and_duplicate(self):
        self.record(0,self.sample)
        row = dict(self.sample,label="10:01",preview="Rejection")
        self.assertEqual(self.record(3,row)["pending"],1)
        self.assertEqual(self.record(4,row)["duplicate"],1)
        self.assertEqual(self.record(1440,dict(row,label="Yesterday"))["duplicate"],1)
        self.assertEqual(self.db.execute("SELECT kind, state FROM work_events").fetchall(),
                         [("rejection","pending")])

    def test_partial(self):
        self.assertEqual(self.record(0)["skipped"],1)
        self.assertEqual(self.record(1,self.sample)["baseline"],1)
        self.assertEqual(self.record(2,self.sample,self.sample)["skipped"],2)
        self.assertEqual(self.record(3,self.sample)["duplicate"],1)

    def test_ambiguous_time_and_direction(self):
        self.record(0,self.sample)
        for i,(label,text) in enumerate([("10:00","Отказ"),("10:01","Maybe"),
                                         ("Yesterday","Invitation"),("17:01","Rejection")],1):
            self.assertEqual(self.record(i,dict(self.sample,label=label,preview=text))["uncertain"],1)
        out = self.record(6,dict(self.sample,label="10:05",preview="You: response"))
        self.assertEqual(out["outgoing"],1)

    def test_bad_window_and_clock(self):
        self.record(0,self.sample)
        with self.assertRaises(ValueError):
            self.record(0,self.sample)
        with self.assertRaises(ValueError):
            ingest(self.db,"alpha",None,self.start)

    def test_visible_work_only(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            p = browser.new_page(offline=True)
            card = """
              <div data-qa="negotiations-item">
                <a data-qa="negotiations-item-vacancy" href="https://hh.ru/vacancy/8">Example role</a>
                <span data-qa="negotiations-item-company">Example</span>
                <span data-qa="negotiations-tag negotiations-item-discard">Rejection</span>
              </div>"""
            cell = """
              <div data-qa="chatik-open-chat-example">
                <div data-qa="chat-cell-title">Example role</div>
                <div data-qa="chat-cell-subtitle">Example</div>
                <div data-qa="chat-cell-creation-time">09:10</div>
                <div data-qa="chat-cell-last-message">First preview</div>
              </div>"""
            other = cell.replace("Example role","Unmatched").replace("First preview","Excluded")
            widget = '<div data-qa="chatik-widget-content">'+cell+other+'</div>'
            p.set_content(card+widget)
            self.assertEqual(p.evaluate(WINDOW),dict(visible=2,cards=1,rows=[self.sample]))
            url="https://chatik.hh.ru/chat/sample"
            for hidden in ("hidden",""):
                link=f'<a {hidden} href="{url}">Chat</a>'
                p.set_content(card+widget.replace("First preview</div>","First preview</div>"+link))
                self.assertEqual(p.evaluate(WINDOW)["rows"][0].get("dialogue"),None if hidden else url)
            p.set_content(card+card+widget)
            self.assertFalse(p.evaluate(WINDOW)["rows"])
            p.set_content(card.replace("<a ","<a hidden ")+widget)
            self.assertFalse(p.evaluate(WINDOW)["rows"])
            browser.close()

    def test_overlap_with_same_visible_link(self):
        first=dict(self.sample,dialogue="https://chatik.hh.ru/chat/sample")
        self.record(0,first)
        changed=dict(first,label="10:00",preview="Rejection")
        self.assertEqual(self.record(5,changed)["pending"],1)
        self.assertEqual(self.record(10,changed)["duplicate"],1)
        self.assertNotIn(first["dialogue"],"".join(self.db.iterdump()))

    def test_overlap_unproven(self):
        first=dict(self.sample,dialogue="https://chatik.hh.ru/chat/example")
        for i,updates in enumerate((dict(vacancy="9"),dict(dialogue=None),
                                   dict(dialogue="https://chatik.hh.ru/chat/other"),
                                   dict(label="09:59"),dict(label="Yesterday"),
                                   dict(preview="Unknown"),dict(label="18:00"))):
            profile="example"+str(i)
            self.record(0,first,profile=profile)
            changed=dict(first,label="10:00",preview="Rejection")
            changed.update(updates)
            self.assertEqual(self.record(5,changed,profile=profile)["uncertain"],1)

    def test_gap_and_relabel(self):
        first=dict(self.sample,dialogue="https://chatik.hh.ru/chat/example",preview="Rejection")
        self.record(0,first)
        self.assertEqual(self.record(5,dict(first,label="10:00"))["uncertain"],1)
        self.record(10)
        changed=dict(first,preview="Invitation",label="10:11")
        self.assertEqual(self.record(15,changed)["uncertain"],1)
        self.assertEqual(self.record(20,changed,changed)["skipped"],2)
        self.assertEqual(self.record(25,dict(first,label="10:21"))["uncertain"],1)

    def test_migration_preserves_existing_event(self):
        self.record(0,self.sample)
        self.record(5,dict(self.sample,label="10:00",preview="Rejection"))
        old=self.db.execute("SELECT * FROM work_events").fetchall()
        self.db.execute("DROP TABLE previous_visible")
        row=dict(self.sample,label="10:06",preview="Invitation")
        self.assertEqual(self.record(10,row)["uncertain"],1)
        self.assertIn(old[0],self.db.execute("SELECT * FROM work_events").fetchall())


class Direction(TestCase):
    def test_corroboration(self):
        from unittest.mock import patch
        from hhru_bot.work_discovery import classify, classify_visible
        for text in ("Blue triangle?", "Blue triangle"):
            row = dict(vacancy="8", label="10:01", preview=text, discard=False)
            bubble = dict(text=text, clock="10:01", avatar=True, own=False,
                          system=False, receipt=False)
            self.assertEqual(classify(row), "unknown")
            with patch("hhru_bot.visible_inbox.visible_messages") as read:
                def check(expected, *items, preview=text):
                    read.return_value = items
                    self.assertEqual(classify_visible(dict(row,preview=preview),
                                     object(), ["blue", "triangle"]), expected)
                check("incoming", bubble)
                check("unknown")
                check("unknown", bubble, dict(bubble,own=True))
                for change in (dict(own=True), dict(system=True), dict(receipt=True),
                               dict(avatar=False), dict(clock="10:00"), dict(text="Blue")):
                    check("unknown", dict(bubble, **change))
                check("outgoing", bubble, preview="Вы: "+text)
                check("unknown", bubble, preview="Blue You: triangle?")
                check("unknown", bubble, preview="?")

    def test_reasons_and_legacy(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        start = datetime(2001,2,3,10,0,20,tzinfo=timezone.utc)
        def run(i, preview, label="10:00"):
            row = dict(vacancy="8", company="Example", job="Role", discard=False,
                       label=label, preview=preview)
            return ingest(db,"alpha",dict(cards=1,visible=1,rows=[row]),start+timedelta(minutes=i))
        run(0,"Initial")
        run(1,"Legacy?")
        old = db.execute("SELECT * FROM work_events").fetchall()
        db.execute("DROP TABLE discovery_reasons")
        db.execute("DROP TABLE discovery_windows")
        self.assertEqual(run(2,"Legacy?")["duplicate"],1)
        self.assertEqual(db.execute("SELECT * FROM work_events").fetchall(),old)
        self.assertEqual(db.execute("SELECT count(*) FROM discovery_reasons").fetchone()[0],0)
        self.assertEqual(run(3,"Question?","10:02")["uncertain"],1)
        self.assertEqual(set(db.execute("SELECT reason_code FROM discovery_reasons")),
                         {("direction_unverified",),("no_unique_link",),("minute_overlap",)})
        for i in range(4,55):
            self.assertEqual(run(i,"Question?","10:02")["duplicate"],1)
        self.assertEqual(db.execute("SELECT count(*) FROM discovery_windows").fetchone()[0],48)
        self.assertEqual(db.execute("SELECT count(*) FROM work_events").fetchone()[0],2)
