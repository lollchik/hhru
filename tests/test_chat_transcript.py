from dataclasses import replace
from pathlib import Path
import tempfile
import subprocess
import sys
import json
import unittest
import sqlite3
from contextlib import closing
from playwright.sync_api import sync_playwright
from hhru_bot import chat_transcript as t


class Transcript(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine=sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        browser=engine.chromium.launch()
        cls.addClassCleanup(browser.close)
        cls.page=browser.new_page(offline=True, java_script_enabled=False)
        cls.ctx=t.WorkContext(t.CHAT,"demo","Example","Demo","https://hh.ru/vacancy/1")
        cls.header='<a data-qa="chatik-header-vacancy-link" href="https://hh.ru/vacancy/1">Demo</a>'

    def bubble(self,role,text):
        return f"""<section data-qa="chatik-chat-message-demo" class="{role}">
          <div data-qa="chat-bubble-message"><span data-qa="chat-bubble-text">{text}</span>
          <span data-qa="chat-bubble-display-time">08:03</span></div></section>"""

    def test_fragment(self):
        self.page.set_content(self.header+'<span data-qa="chat-cell-last-message">preview</span>'+
            self.bubble("message_other--demo","x"*1200)+self.bubble("message_my","a")+
            self.bubble("message_my message_other","?")+self.bubble("chat-bubble_bot","system")+
            '<div style="display:none">'+self.bubble("message_other","hidden")+'</div>')
        result=t.capture(self.page,self.ctx)
        self.assertEqual(result["coverage"],"visible_fragment")
        self.assertEqual(result["roles"],dict(incoming=1,own=1,unknown=1,system=1))
        self.assertEqual(result["messages"][0]["text"],"x"*1200)

    def test_many_without_cards(self):
        self.page.set_content(self.header+self.bubble("","text")*53)
        self.assertEqual(t.capture(self.page,self.ctx)["roles"],dict(unknown=53))

    def test_reject(self):
        self.page.set_content(self.header+self.bubble("","text"))
        with self.assertRaises(ValueError):
            t.capture(self.page,self.ctx,owner="other")
        for change in (dict(job="Other"),dict(origin_url=t.CHAT+"?x"),
                       dict(vacancy_url=self.ctx.vacancy_url+"0")):
            with self.assertRaises(ValueError):
                t.capture(self.page,replace(self.ctx,**change))

    def test_not_a_chat(self):
        for html in (self.header+'<span data-qa="chat-cell-last-message">preview</span>',
                     self.header*2+self.bubble("","example"),self.bubble("","text")):
            self.page.set_content(html)
            with self.assertRaises(ValueError):
                t.capture(self.page,self.ctx)

    def test_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"work-transcripts.sqlite3"
            path.touch(mode=0o600)
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE snapshots(visible_messages)")
                db.execute("INSERT INTO snapshots VALUES(?)",
                           (json.dumps([dict(role="unknown",text="x"*500)]),))
                db.commit()
            self.assertEqual(t.audit(path.parent),dict(coverage="archived_fragments",snapshots=1,
                roles=dict(unknown=1),messages_over_200=1,unread=None))

    def test_import_uses_separate_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/"fragment.json"
            src.touch(mode=0o600)
            data=dict(vars(self.ctx),profile="P1",fragment=self.header+self.bubble("","text"))
            src.write_text(json.dumps(data))
            for expected in [1,0]:
                result=json.loads(subprocess.check_output([sys.executable,"-IB",t.__file__,
                    "--import-fragment",str(src)]))
                self.assertEqual(result["added"],expected)
                self.assertFalse(result["verified"])
            self.assertFalse((src.parent/"work-transcripts.sqlite3").exists())
            src.write_text(json.dumps(dict(data,fragment="<script>invalid</script>")))
            with self.assertRaises(ValueError):
                t.import_fragment(src)
