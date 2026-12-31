"""Exercise the actual poller and sender against synthetic local receipts."""
from datetime import datetime, timezone
import sqlite3
import unittest
from unittest.mock import patch

from hhru_bot import command_service as commands, direct_events as ev
from hhru_bot import reply_actions as action, reply_dispatch as dispatch
import test_notification_worker as notifications
from test_direct_chat import PAGE
from playwright.sync_api import sync_playwright



class Interaction(unittest.TestCase):
    def setUp(self):
        delivery=notifications.Delivery()
        self.addCleanup(delivery.doCleanups)
        delivery.setUp()
        self.delivery=delivery
        self.now=delivery.now
        self.reg=delivery.reg
        self.inbox=sqlite3.connect(":memory:")
        self.addCleanup(self.inbox.close)
        commands.setup(self.inbox)
        self.store=self.enterContext(action.open_store(delivery.folder,create=True))
        self.assertEqual(delivery.seed_chat(text="Example"),"pending")
        self.assertEqual(delivery.step(),"confirmed")
        self.assertEqual(delivery.step(),"no_eligible_event")
        self.receipt=delivery.sent[0]
        self.assertIn("https://hh.ru/vacancy/1",self.receipt["text"])
        self.assertEqual(self.receipt["reply_markup"]["inline_keyboard"][0][0]["text"],"Ответить")
        self.start=self.receipt["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        self.posts=[]
        self.alerts=[]
        self.edits=[]
        self.uid=1

    def msg(self,mid,actor,text,**extra):
        return dict(message_id=mid,chat=dict(id=-900,type="supergroup",is_forum=True),date=self.now,
            message_thread_id=11,is_topic_message=True,text=text,
            **{"from":dict(id=actor,is_bot=actor==90)},**extra)

    def callback(self,key,mid=123,text="Source",actor=201,topic=11):
        msg=self.msg(mid,90,text)
        msg["message_thread_id"]=topic
        return dict(callback_query=dict(id="demo",data=key,message=msg,**{"from":dict(id=actor,is_bot=False)}))

    def api(self,method,body):
        if method=="getUpdates":
            self.assertIn("callback_query",body["allowed_updates"])
            return [self.update] if self.update and self.uid>=body.get("offset",0) else []
        if method=="sendMessage":
            self.posts.append(body)
            return self.msg(150+len(self.posts),90,body["text"])
        if method=="answerCallbackQuery":
            self.alerts.append(body)
            return True
        if method=="editMessageText":
            self.edits.append(body)
            return self.msg(body["message_id"],90,body["text"])
        return self.delivery.api(method,body)

    def step(self,update):
        self.uid+=1
        self.update=dict(update,update_id=self.uid) if update else None
        with patch.object(commands.time,"time",return_value=self.now):
            return commands.step(self.api,self.inbox,self.reg,self.delivery.root)

    def draft(self):
        self.assertEqual(self.step(self.callback(self.start)),"handled")
        self.assertTrue(self.posts[0]["reply_markup"]["force_reply"])
        prompt=self.msg(151,90,self.posts[0]["text"])
        self.assertEqual(self.step(dict(message=self.msg(170,201,"Example reply",reply_to_message=prompt))),"handled")
        self.assertIn("Example reply",self.posts[1]["text"])
        self.assertIsNone(self.job())
        return self.posts[1]["reply_markup"]["inline_keyboard"][0]

    def job(self):
        return dispatch.next_job(self.store,self.now)

    def confirm(self):
        send,cancel=self.draft()
        confirmation=self.callback(send["callback_data"],152,self.posts[1]["text"])
        self.assertEqual(self.step(confirmation),"handled")
        self.assertIsNotNone(self.job())
        self.step(confirmation)
        self.assertEqual(self.store.execute("SELECT COUNT(*) FROM answers").fetchone()[0],1)
        return self.job()

    def test_exact_confirmation_and_dedup(self):
        job=self.confirm()
        self.assertEqual((job["alias"],job["body"]),("demo","Example reply"))
        seen=[]
        def perform(row,reserve):
            reserve()
            seen.append(row["body"])
            return True
        self.assertEqual(dispatch.execute(self.store,job,perform,lambda j:True,lambda:self.now),"sent")
        self.assertEqual(dispatch.execute(self.store,job,perform,lambda j:True,lambda:self.now),"suppressed")
        self.assertEqual(seen,["Example reply"])
        self.assertEqual(self.step(None),"idle")
        self.assertEqual(self.step(None),"idle")
        self.assertEqual(len(self.edits),2)
        self.assertIn("очереди",self.edits[0]["text"])
        self.assertIn("подтверждён",self.edits[1]["text"])
        self.assertIsNone(self.store.execute("SELECT body FROM answers").fetchone()[0])

    def test_cancellation(self):
        send,cancel=self.draft()
        for button in (cancel,send):
            self.step(self.callback(button["callback_data"],152,self.posts[1]["text"]))
        self.assertIsNone(self.job())
        self.assertIn("отменён",self.edits[0]["text"])

    def test_reject_foreign_callback_or_message(self):
        for change in (dict(actor=203),dict(topic=12),dict(mid=124)):
            self.step(self.callback(self.start,**change))
        self.assertFalse(self.posts)
        self.step(self.callback(self.start))
        parent=self.msg(151,90,self.posts[0]["text"])
        for change in (dict(forward_origin={}),dict(edit_date=self.now),dict(sender_chat={}),
                       dict(reply_to_message=dict(parent,message_id=199)),
                       dict(**{"from":dict(id=203,is_bot=False)})):
            msg=self.msg(170,201,"Example reply",reply_to_message=parent)
            self.step(dict(message={**msg,**change}))
        self.assertEqual(len(self.posts),1)
        self.assertIsNone(self.job())

    def test_expiry_tamper_and_wrong_actor(self):
        key=self.draft()[0]["callback_data"]
        self.step(self.callback(key,152,"changed"))
        self.step(self.callback(key,152,self.posts[1]["text"],actor=222))
        self.now+=601
        self.step(self.callback(key,152,self.posts[1]["text"]))
        self.assertIsNone(self.job())

    def test_ambiguous_never_replayed(self):
        job=self.confirm()
        def fail(row,reserve):
            reserve()
            raise TimeoutError
        self.assertEqual(dispatch.execute(self.store,job,fail,lambda j:True,lambda:self.now),"uncertain")
        self.assertIsNone(self.job())
        self.step(self.callback(self.start))
        self.assertEqual(len(self.posts),2)

    def test_acl_revoked_before_click(self):
        job=self.confirm()
        checks=iter([True,False])
        def perform(row,reserve):
            reserve()
            self.fail("must not click")
        self.assertEqual(dispatch.execute(self.store,job,perform,lambda j:next(checks),lambda:self.now),"refused")
        self.assertIsNone(self.job())

    def test_group_order(self):
        rows=[dict(fingerprint=ev.digest(i),source="direct_hh",kind="hr_contact") for i in range(2)]
        keys=action.markup(rows)["inline_keyboard"]
        self.assertEqual([k[0]["text"] for k in keys],["Ответить · 01","Ответить · 02"])
        self.assertNotEqual(keys[0][0]["callback_data"],keys[1][0]["callback_data"])
        self.assertIsNone(action.markup([dict(rows[0],kind="rejection")]))

    def test_private_modes_and_expired_data(self):
        self.confirm()
        self.assertEqual((self.delivery.folder/action.FILE).stat().st_mode & 0o777,0o600)
        self.now+=601
        self.assertIsNone(self.job())
        self.assertEqual(tuple(self.store.execute("SELECT state,body FROM answers").fetchone()),("expired",None))


COMPOSER="""
<div data-qa="chatik-message-input">
<textarea data-qa="text-input" oninput="this.nextElementSibling.hidden=false"></textarea>
<button data-qa="chatik-do-send-message" hidden>send</button></div>
<script>
window.clicks=0
document.querySelector('[data-qa=chatik-do-send-message]').onclick=()=>{
 window.clicks++
 const text=document.querySelector('textarea')
 const bubble=document.querySelector('[data-qa=chatik-chat-message-demo]').cloneNode(true)
 bubble.querySelector('[data-qa=chat-bubble-avatar]').remove()
 bubble.querySelector('[data-qa=chat-bubble-message]').className='message-my--demo'
 bubble.querySelector('[data-qa=chat-bubble-text]').innerText=text.value
 document.querySelector('section').appendChild(bubble)
 text.value=''
}
</script>
"""


class Composer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine=sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        browser=engine.chromium.launch()
        cls.addClassCleanup(browser.close)
        cls.page=browser.new_page(offline=True)
        cls.page.route("**/*",lambda route:route.fulfill(body=PAGE+COMPOSER,content_type="text/html"))

    def setUp(self):
        self.page.goto("https://hh.ru/chat")
        self.now=datetime(2026,1,1,8,2,tzinfo=timezone.utc)
        dialogue=ev.digest("demo","https://hh.ru/chat/123")
        stamp=self.now.replace(minute=0).isoformat()
        self.job=dict(alias="demo",company="Demo Employer",vacancy="Demo Developer",
            event=ev.digest("demo",dialogue,stamp,"Example"),dialogue=dialogue,stamp=stamp,
            body="My demo reply",link="https://hh.ru/vacancy/1",expires=self.now.timestamp()+100)
        self.reserved=[]

    def submit(self):
        return dispatch.submit(self.page,lambda:None,self.job,lambda:self.reserved.append(True),self.now.timestamp)

    def test_once(self):
        self.assertTrue(self.submit())
        self.assertEqual(self.reserved,[True])
        self.assertEqual(self.page.evaluate("clicks"),1)

    def test_existing_draft(self):
        self.page.locator("textarea").fill("Do not touch")
        with self.assertRaises(ValueError):
            self.submit()
        self.assertEqual(self.page.locator("textarea").input_value(),"Do not touch")
        self.assertFalse(self.reserved)

    def test_conversation_changed(self):
        self.page.locator("[data-qa=chat-bubble-text]").evaluate("e=>e.innerText='New incoming'")
        with self.assertRaises(ValueError):
            self.submit()
        self.assertFalse(self.reserved)
        self.assertEqual(self.page.evaluate("clicks"),0)

    def test_exact_previous_day_in_list(self):
        self.page.locator("[data-qa=chat-cell-creation-time]").evaluate("e=>e.innerText='Yesterday'")
        self.page.locator("[data-qa=chat-marker-label-text]").evaluate("e=>e.innerText='Other'")
        self.now=self.now.replace(day=2)
        self.job["expires"]=self.now.timestamp()+100
        self.assertTrue(self.submit())
        self.assertEqual(self.page.evaluate("clicks"),1)

    def test_other_dialogue_same_title(self):
        self.job["dialogue"]=ev.digest("other","https://hh.ru/chat/12")
        with self.assertRaises(ValueError):
            self.submit()
        self.assertFalse(self.reserved)
        self.assertEqual(self.page.evaluate("clicks"),0)
