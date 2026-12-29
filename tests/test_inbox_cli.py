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
