import os
import pty
import tempfile
import termios
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
from hhru_bot import private_terminal as helper


class Terminal(TestCase):
    def test_permissions(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            path=root/"login.yaml"
            example="+"+"7"+"0"*10
            path.write_text('login_phone: "'+example+'"')
            path.chmod(0o600)
            self.assertEqual(helper.private_login(root),example)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                helper.private_login(root)
            helper.record(root,"terminal","cancelled")
            with self.assertRaises(ValueError):
                helper.record(root,"terminal","arbitrary")
            log=root/"login-code.log"
            self.assertEqual(log.stat().st_mode & 0o777,0o600)
            self.assertNotIn(example,log.read_text())

    def test_echo_restored(self):
        master,slave=pty.openpty()
        self.addCleanup(os.close,master)
        self.addCleanup(os.close,slave)
        old=termios.tcgetattr(slave)
        def guard(page):
            self.assertFalse(termios.tcgetattr(slave)[3] & termios.ECHO)
            os.write(master,b"sample\n")
        with os.fdopen(os.dup(slave)) as tty,patch("sys.stdin",tty),patch.object(
                helper,"_raise_for_captcha_or_timeout",guard),patch("builtins.print"):
            self.assertEqual(helper.terminal_input(None,2),"sample")
        self.assertEqual(old,termios.tcgetattr(slave))

    def test_stop(self):
        with self.assertRaises(helper.LoginStop):
            helper._raise_for_captcha_or_timeout(Mock(_login_refused=True))
        with patch.object(helper,"detect_antibot_on_page",return_value=object()):
            with self.assertRaises(helper.LoginStop):
                helper._raise_for_captcha_or_timeout(Mock(_login_refused=False))
        with self.assertRaises(helper.LoginStop):
            helper._wait_for_one_visible(Mock(),"example")

    def test_plain(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw,helper.plain_context(pw) as ctx:
            ctx.set_offline(True)
            self.assertEqual(ctx.new_page().url,"about:blank")
