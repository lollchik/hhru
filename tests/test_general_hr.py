import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from hhru_bot.general_hr import Audience, demo, render, simulate
from hhru_bot.inbox_scope import Clearance, Scope


class GeneralTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.entry = demo()
        self.calls = []
        self.policy = dict(simulate=True, chat=-999, general_topic=99, profiles=("Demo", "Other"),
                           audience=lambda: Audience(-999, 99, True, True, True),
                           clearance=lambda profile, keys: Clearance(
                               Scope.CLEAR, profile, keys, -999, 99, True, False, True, True))

    def submit(self, entry=None, **changes):
        def fake(chat, topic, body):
            self.calls.append(body)
            return dict(dict(ok=True, chat=chat, topic=topic, message=len(self.calls)), **changes)
        return simulate(self.db, entry or self.entry, self.policy, self.root, self.root, fake)

    def modified(self, **args):
        return replace(self.entry, proof=replace(self.entry.proof, **args))

    def test_minimal_additive(self):
        body = render(replace(self.entry, employer="A & B"))
        self.assertIn("A &amp; B", body)
        self.assertEqual(body.count("jobs@example.invalid"), 1)
        self.assertEqual(len(body.splitlines()), 6)
        self.assertEqual(self.entry.proof.kind, "invitation")
        self.assertNotIn(self.entry.logical_id, body)

    def test_evidence(self):
        for change in (dict(incoming=False), dict(automated=True), dict(work_channel=False),
                       dict(recruiter=False), dict(full_message_verified=False),
                       dict(source="visible_chat_list"), dict(kind="application_viewed")):
            with self.assertRaises(ValueError):
                self.submit(self.modified(**change))
        with self.assertRaises(ValueError):
            self.submit(replace(self.entry, binding_verified=False))
        self.assertFalse(self.calls)

    def test_source_and_profile(self):
        self.assertEqual(self.submit(), "confirmed")
        self.assertEqual(self.submit(self.modified(source="pulse", fingerprint="c"*64)), "duplicate")
        self.assertEqual(self.submit(self.modified(profile="Other")), "confirmed")
        self.assertEqual(len(self.calls), 2)

    def test_aliases(self):
        self.submit(self.modified(channel="telegram", address="@Sample_work"))
        self.assertEqual(self.submit(self.modified(channel="telegram", address="https://t.me/sample_work")),
                         "duplicate")

    def test_collision(self):
        self.submit()
        for other in (replace(self.entry, vacancy="Other"), replace(self.entry, logical_id="d"*64),
                      self.modified(address="other@example.invalid")):
            with self.assertRaisesRegex(ValueError, "manual_review"):
                self.submit(other)
        self.assertEqual(len(self.calls), 1)

    def test_disabled(self):
        del self.policy["simulate"]
        with self.assertRaisesRegex(ValueError, "disabled"):
            self.submit()

    def test_audience(self):
        for field in ("private_forum", "general_verified", "members_confirmed", "chat", "topic"):
            self.policy["audience"] = lambda: replace(Audience(-999, 99, True, True, True),
                                                      **{field: False})
            with self.assertRaises(ValueError):
                self.submit()
        self.assertFalse(self.calls)

    def test_guard(self):
        for marker in ("market-halt", "halt", "discovery.stop"):
            path = self.root / marker
            path.touch()
            with self.assertRaisesRegex(ValueError, "stopped"):
                self.submit()
            path.unlink()
        self.assertFalse(self.calls)

    def test_guard_recheck(self):
        def verify(profile, keys):
            (self.root / "halt").touch()
            return Clearance(Scope.CLEAR, profile, keys, -999, 99, True, False, True, True)
        self.policy["clearance"] = verify
        with self.assertRaisesRegex(ValueError, "stopped"):
            self.submit()
        self.assertFalse(self.calls)

    def test_receipt_mismatch(self):
        for index, change in enumerate((dict(chat=-998), dict(topic=98), dict(message=True),
                                        dict(message=0), dict(ok=False))):
            entry = replace(self.modified(address=f"test{index}@example.invalid"),
                            logical_id=str(index)*64)
            self.assertEqual(self.submit(entry, **change), "ambiguous")
            with self.assertRaisesRegex(ValueError, "manual_review"):
                self.submit(entry)
        self.assertEqual(len(self.calls), 5)

    def test_receipt_reuse(self):
        self.submit()
        self.assertEqual(self.submit(self.modified(profile="Other"), message=1), "ambiguous")

    def test_timeout(self):
        def timeout(*args):
            raise TimeoutError
        self.assertEqual(simulate(self.db, self.entry, self.policy, self.root, self.root, timeout),
                         "ambiguous")
        with self.assertRaisesRegex(ValueError, "manual_review"):
            self.submit()
        self.assertFalse(self.calls)
