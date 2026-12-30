from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from hhru_bot.incident_check import Evidence, diagnose, review


class IncidentTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.inbox = self.root / "dot-inbox"
        self.shared = self.root / "hh-daily"
        for path in (self.inbox, self.shared):
            path.mkdir(mode=0o700)
        self.marker = self.shared / "market-halt"
        self.marker.touch(mode=0o600)
        self.binding = ("sample", "demo", "listing")
        self.fact = Evidence(10, *self.binding, 12, "unrecorded_response", None, False, False)

    def evaluate(self, **kw):
        return review(10, 15, replace(self.fact, **kw), expected_binding=self.binding)

    def test_missing(self):
        self.assertEqual(review(10, 15, None, expected_binding=self.binding), "missing_evidence")
        self.assertEqual(self.evaluate(), "original_or_official_evidence_required")

    def test_protection_or_unknown(self):
        for status in (200, 302, 401, 403, 429, 500, True):
            self.assertEqual(self.evaluate(status=status), "unsafe_or_unknown")
        for finding in ("captcha", "login", "unknown", "fresh_login", "manual_override"):
            self.assertEqual(self.evaluate(finding=finding), "unsafe_or_unknown")
        for flags in (dict(redirect=True), dict(restriction=True), dict(restriction=None)):
            self.assertEqual(self.evaluate(status=404,
                finding="ordinary_missing_route_independently_verified", **flags), "unsafe_or_unknown")

    def test_binding(self):
        for change in (dict(marker_ns=9), dict(account="other"), dict(incident="other"),
                       dict(route="other"), dict(observed_ns=16), dict(observed_ns=8)):
            self.assertEqual(self.evaluate(**change), "conflicting_evidence")

    def test_documented_error_never_resumes(self):
        for status in (404, 410):
            self.assertEqual(self.evaluate(status=status), "unsafe_or_unknown")
            self.assertEqual(self.evaluate(status=status,
                finding="ordinary_missing_route_independently_verified"),
                "documented_route_error_still_stopped")
            self.assertEqual(diagnose(self.root)["guard"], "shared_stop")

    def test_damaged_metadata(self):
        self.marker.write_text("demo")
        self.assertEqual(diagnose(self.root)["decision"], "unverified_metadata")

    def test_symlink(self):
        (self.shared / "halt").symlink_to(self.marker)
        self.assertEqual(diagnose(self.root)["decision"], "unverified_metadata")

    def test_concurrent_change(self):
        def changed(folder, shared):
            (folder / "discovery.stop").touch(mode=0o600)
            return "shared_stop"
        with patch("hhru_bot.incident_check.collection_skip", changed):
            self.assertEqual(diagnose(self.root)["decision"], "unverified_metadata")

    def test_no_marker_is_not_permission(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name).resolve()
            for item in ("dot-inbox", "hh-daily"):
                (folder / item).mkdir(mode=0o700)
            self.assertFalse(diagnose(folder)["recovery"])

    def test_cli_no_writes(self):
        (self.shared / "halt").touch(mode=0o600)
        (self.inbox / "discovery.sqlite3").write_bytes(b"synthetic")
        def inventory():
            return [(p.name, p.stat().st_ctime_ns, p.read_bytes())
                    for p in sorted(self.root.rglob("*")) if p.is_file()]
        before = inventory()
        cmd = [sys.executable, "-B", "-m", "hhru_bot.incident_check", "--data-root", str(self.root)]
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 3)
        data = json.loads(proc.stdout)
        self.assertEqual(data["markers"], ["market-halt", "halt"])
        self.assertFalse(data["recovery"] or data["network"])
        self.assertNotIn(str(self.root), proc.stdout)
        self.assertEqual(subprocess.run(cmd+["--resume"], capture_output=True, env=env).returncode, 2)
        self.assertEqual(before, inventory())
