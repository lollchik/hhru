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
            p.set_content(card+card+widget)
            self.assertFalse(p.evaluate(WINDOW)["rows"])
            p.set_content(card.replace("<a ","<a hidden ")+widget)
            self.assertFalse(p.evaluate(WINDOW)["rows"])
            browser.close()
