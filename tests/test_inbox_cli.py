import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock
from hhru_bot.inbox_cli import LIST, OWNER, run, window


class Cli(TestCase):
    def test_run(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            reader=Mock()
            self.assertFalse(run(root,"status")["configured"])
            self.assertFalse(run(root,"discover",reader)["delivery"])
            self.assertTrue(run(root,"discover",reader)["skipped"])
            reader.assert_called_once()
            self.assertEqual((root/"discovery.sqlite3").stat().st_mode & 0o777,0o600)

    def test_stop(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            reader=Mock(side_effect=ValueError)
            for _ in range(2):
                with self.assertRaises(ValueError):
                    run(root,"discover",reader)
            reader.assert_called_once()
            self.assertTrue(run(root,"status")["halted"])

    def test_widget(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b=pw.chromium.launch()
            ctx=b.new_context(offline=True,timezone_id="UTC")
            markup="""<h1>Applications and invitations</h1>
              <div data-qa="negotiations-item">
                <a data-qa="negotiations-item-vacancy" href="/vacancy/8">Example</a>
                <span data-qa="negotiations-item-company">Sample</span>
              </div>
              <button data-qa="chatik-activator" onclick="document.querySelector('section').hidden=false">Open</button>
              <section hidden data-qa="chatik-widget-content">
                <div data-qa="chatik-open-chat-example">
                  <div data-qa="chat-cell-title">Example</div>
                  <div data-qa="chat-cell-subtitle">Sample</div>
                  <div data-qa="chat-cell-creation-time">08:17</div>
                  <div data-qa="chat-cell-last-message">Invitation</div>
                </div>
              </section>"""
            routes={OWNER:'<h1 data-qa="title">Alpha Beta</h1>',LIST:markup}
            ctx.route('**/*',lambda route:route.fulfill(body=routes[route.request.url],
                                                        content_type="text/html"))
            out=window(ctx,dict(owner=["Alpha","Beta"]))
            self.assertEqual(out['rows'][0]['preview'],'Invitation')
            b.close()

    def test_running_is_not_halted(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            def reader(db,path):
                status=run(path,"status")
                self.assertTrue(status["running"])
                self.assertFalse(status["halted"])
            self.assertFalse(run(root,"discover",reader)["running"])

    def test_coordination(self):
        import fcntl
        from datetime import datetime
        from types import SimpleNamespace
        from unittest.mock import patch
        from hhru_bot.inbox_cli import coordination_reason, coordinated
        def at(hour,minute):
            return coordination_reason(None,"19:50",datetime(2001,2,3,hour,minute))
        self.assertEqual(at(19,40),"daily_window")
        self.assertEqual(at(19,59),"daily_window")
        self.assertIsNone(at(20,0))
        with patch("subprocess.run") as service:
            service.return_value.returncode=0
            service.return_value.stdout="activating"
            self.assertEqual(coordination_reason("daily.service",None,None),"daily_active")
            service.return_value.stdout="inactive"
            self.assertIsNone(coordination_reason("daily.service",None,None))
        with tempfile.TemporaryDirectory() as name,patch("hhru_bot.inbox_cli.run") as run_mock:
            path=Path(name)/"shared.lock"
            path.touch(mode=0o600)
            args=SimpleNamespace(command="discover",root=Path(name),shared_lock=path,
                                 daily_at=None,daily_unit=None,zone="UTC")
            with path.open("r+") as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                self.assertEqual(coordinated(args)["reason"],"shared_lock")
                run_mock.assert_not_called()
            coordinated(args)
            run_mock.assert_called_once()

class PartialWindow(TestCase):
    def test_only_empty(self):
        from hhru_bot.inbox_cli import missing_list
        w=dict(cards=20,visible=0,rows=[])
        self.assertEqual(missing_list(w),"no_visible_chats")
        self.assertEqual(missing_list(dict(w,cards=0,visible=3)),"no_visible_cards")
        for bad in (None, {}, dict(w,rows=[{}]),dict(w,visible=False),
                    dict(w,cards=21),dict(w,visible=1)):
            self.assertIsNone(missing_list(bad))

    def test_empty_preserves_observations(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            result=run(root,"discover",lambda db,path:["no_visible_chats"])
            self.assertEqual(result["result"],"partial")
            self.assertEqual(result["windows"],[])
            self.assertFalse(result["halted"])

    def test_protective_and_unconfirmed_stop(self):
        for reason in ("identity","challenge","login","blocked","http_403","http_429","unconfirmed_window"):
            with tempfile.TemporaryDirectory() as name:
                root=Path(name)
                with self.assertRaises(ValueError):
                    run(root,"discover",Mock(side_effect=ValueError(reason)))
                self.assertTrue(run(root,"status")["halted"])
