"""Synthetic, fully offline fixtures."""
import sqlite3
from datetime import date
from unittest import TestCase

from hhru_bot.visible_inbox import candidate, collect, counts, observe, visible_messages


class Inbox(TestCase):
    def setUp(self):
        self.row = dict(text="Blue    triangle", clock="02:17", own=False,
                        system=False, receipt=False, avatar=True)
        self.terms = ["blue", "triangle"]

    def test_exact(self):
        self.assertEqual(candidate([self.row], "02:17", self.terms), "blue triangle")

    def test_exclusions(self):
        for change in (dict(own=True), dict(system=True), dict(receipt=True),
                       dict(avatar=False), dict(text="blue"), dict(clock="12:00")):
            with self.assertRaises(ValueError):
                candidate([dict(self.row, **change)], "02:17", self.terms)

    def test_ambiguous(self):
        with self.assertRaises(ValueError):
            candidate([self.row, self.row], "02:17", self.terms)

    def test_dedup(self):
        db = sqlite3.connect(":memory:")
        day = date(2001, 2, 3)
        for profile in ("alpha", "beta"):
            for _ in range(2):
                self.assertEqual(observe(db, profile, "8", day, "02:17", "blue"), "baseline")
                self.assertEqual(observe(db, profile, "8", day, "02:19", "orange"), "pending")
        self.assertEqual(counts(db), {"baseline": 2, "pending": 2})
        for word in ("alpha", "beta", "blue", "orange"):
            self.assertNotIn(word, "".join(db.iterdump()))
        db.close()

    def test_offline_widget(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            p = browser.new_page(offline=True)
            p.set_content("""
            <section data-qa="chatik-widget-content">
            <a data-qa="chatik-header-vacancy-link" href="https://hh.ru/vacancy/8">Example</a>
            <div data-qa="chatik-chat-message-example">
              <div data-qa="chat-bubble-message">
                <span data-qa="chat-bubble-text">Blue triangle</span>
                <span data-qa="chat-bubble-display-time">02:17</span>
                <span data-qa="chat-bubble-avatar">A</span>
              </div>
            </div></section>""")
            db = sqlite3.connect(":memory:")
            self.assertEqual(collect(p, db, "alpha", "8", date(2001, 2, 3),
                                     "02:17", self.terms), "baseline")
            with self.assertRaises(ValueError):
                visible_messages(p, "9")
            from hhru_bot.work_discovery import classify_visible
            row = dict(preview="Blue triangle", vacancy="8", label="02:17", discard=False)
            self.assertEqual(classify_visible(row,p,self.terms),"incoming")
            p.locator('[data-qa="chat-bubble-text"]').evaluate("e => e.textContent += '?'")
            row["preview"] += "?"
            self.assertEqual(classify_visible(row,p,self.terms),"incoming")
            p.locator('[data-qa="chat-bubble-avatar"]').evaluate("e => e.hidden = true")
            self.assertEqual(classify_visible(row,p,self.terms),"unknown")
            p.locator("section").evaluate("e => e.hidden = true")
            with self.assertRaises(ValueError):
                visible_messages(p, "8")
            db.close()
            browser.close()
