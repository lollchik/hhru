"""Offline DOM to receipt via the actual discovery, storage and dispatch boundaries."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from playwright.sync_api import sync_playwright

from hhru_bot.inbox_cli import LIST, OWNER, run, window
from hhru_bot.inbox_scope import Clearance, Scope
from hhru_bot.inbox_transport import dispatch
from hhru_bot.work_discovery import ingest


class Pipeline(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as name, sync_playwright() as pw:
            root = Path(name)
            browser = pw.chromium.launch()
            for minute, label, preview, result in (
                    (10, "08:07", "Earlier", "baseline"),
                    (15, "08:12", "Invitation", "pending"),
                    (20, "08:12", "Invitation", "duplicate")):
                now = datetime(2001, 2, 3, 8, minute, tzinfo=timezone.utc)

                def reader(db, folder):
                    ctx = browser.new_context(offline=True, timezone_id="UTC")
                    markup = f"""<h1>Applications and invitations</h1>
                      <div data-qa="negotiations-item">
                        <a data-qa="negotiations-item-vacancy" href="/vacancy/8">Example</a>
                        <span data-qa="negotiations-item-company">Demo</span>
                      </div>
                      <button data-qa="chatik-activator"
                        onclick="document.querySelector('section').hidden=false">Open</button>
                      <section hidden data-qa="chatik-widget-content">
                        <div data-qa="chatik-open-chat-sample">
                          <div data-qa="chat-cell-title">Example</div>
                          <div data-qa="chat-cell-subtitle">Demo</div>
                          <div data-qa="chat-cell-creation-time">{label}</div>
                          <div data-qa="chat-cell-last-message">{preview}</div>
                        </div>
                      </section>"""
                    routes = {OWNER: '<h1 data-qa="title">Alpha Beta</h1>', LIST: markup}
                    ctx.route("**/*", lambda route: route.fulfill(
                        body=routes[route.request.url], content_type="text/html"))
                    data = window(ctx, dict(owner=["Alpha", "Beta"]))
                    ctx.close()
                    self.assertEqual(ingest(db, "demo", data, now)[result], 1)

                with patch("hhru_bot.inbox_cli.datetime") as clock:
                    clock.now.return_value = now
                    status = run(root, "discover", reader)
                self.assertEqual(status["states"], {} if minute == 10 else {"pending": 1})
            browser.close()
            with closing(sqlite3.connect(root / "discovery.sqlite3")) as source:
                for scenario in ("success", "wrong_topic", "timeout"):
                    with self.subTest(scenario=scenario), closing(sqlite3.connect(":memory:")) as db:
                        source.backup(db)
                        self.check_receipt(db, root, scenario)

    def check_receipt(self, db, root, scenario):
        key, kind = db.execute("SELECT fingerprint,kind FROM work_events").fetchone()
        self.assertEqual(kind, "invitation")
        client = Mock()
        client.verify.return_value = True
        client.post.return_value = (200, {"ok": True, "result": {
            "message_id": 7, "chat": {"id": -9},
            "message_thread_id": 9 if scenario == "wrong_topic" else 8}})
        if scenario == "timeout":
            client.post.side_effect = TimeoutError
        policy = dict(chat=-9, topics={"demo": 8}, zone="UTC", approved_fields={key},
                      folder=root, shared=root, clearance=lambda p, keys: Clearance(
                          Scope.CLEAR, p, keys, -9, 8, True, False, True, True))

        def attempt(now):
            return dispatch(db, "demo", [key], policy=policy, client=client, now=now, approved=True)

        marker = root / "market-halt"
        marker.touch()
        with self.assertRaisesRegex(ValueError, "stopped"):
            attempt(90)
        client.verify.assert_not_called()
        client.post.assert_not_called()
        marker.unlink()
        expected = "confirmed" if scenario == "success" else "ambiguous"
        self.assertEqual(attempt(100), expected)
        self.assertEqual(attempt(500), "suppressed")
        client.post.assert_called_once()
        body = client.post.call_args.args[0]
        self.assertEqual((body["chat_id"], body["message_thread_id"]), (-9, 8))
        self.assertIn("<b>📅 Приглашение · 08:12</b>", body["text"])
        self.assertIn("<b>📥 Источник:</b> HH", body["text"])
        self.assertEqual(tuple(db.execute("SELECT state,attempts,message_id FROM work_events "
                                         "JOIN work_receipts ON fingerprint=event").fetchone()),
                         (expected, 1, 7 if scenario == "success" else None))
