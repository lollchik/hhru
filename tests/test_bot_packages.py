"""Exercise both service entry points with no user configuration or transport."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile


class BotPackages(unittest.TestCase):
    def test_distinct_roles(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            for role, flags, wrong in (("command_service", [], ["--notify-once"]),
                                      ("notification_worker", ["--notifications"], [])):
                with self.subTest(role=role):
                    dest = Path(tmp) / (role + ".pyz")
                    cli = [sys.executable, "-IB"]
                    subprocess.run(cli + [root / "deploy/build_local_commands.py", dest] + flags,
                                   check=True)
                    def run(*args):
                        return subprocess.run(cli + [dest, *args], env={"HOME": tmp}, cwd=tmp,
                                              capture_output=True, text=True, timeout=10)
                    checked = run("--check")
                    self.assertEqual((checked.returncode, checked.stdout.strip()), (0, role))
                    self.assertEqual(run(*wrong).returncode, 2)
                    self.assertEqual(run("--anything").returncode, 2)
                    with zipfile.ZipFile(dest) as bundle:
                        self.assertEqual("hhru_bot/notification_worker.py" in bundle.namelist(),
                                         bool(flags))
                        self.assertEqual("hhru_bot/direct_events.py" in bundle.namelist(),
                                         bool(flags))
                        for name in bundle.namelist():
                            if name not in ("__main__.py", "hhru_bot/__init__.py"):
                                self.assertEqual(bundle.read(name), (root / "src" / name).read_bytes())
            self.assertFalse((Path(tmp) / ".config").exists())
