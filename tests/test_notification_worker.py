from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import json
import sqlite3
import unittest
from hhru_bot import notification_worker as worker
from hhru_bot.work_discovery import ingest
from hhru_bot.telegram_local import Route


class Delivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.shared = self.root/"hh-daily"
        self.folder = self.root/"dot-inbox"
        for d in self.shared,self.folder:
            d.mkdir(mode=0o700)
        for name in ("global.lock","discovery.lock"):
            (self.shared/name).touch(mode=0o600)
        self.path = self.folder/"discovery.sqlite3"
        self.path.touch(mode=0o600)
        self.now = 1800000000
        self.reg = worker.Registry(-900,90,"DemoBot",80,(Route(11,"P1",frozenset({201})),))
        self.config = dict(chat=-900,bot=90,topics={"demo":11},exclusive_after=self.now-300)
        self.write("routes.json",self.config["topics"])
        def dt(delta):
            return datetime.fromtimestamp(self.now+delta,timezone.utc)
        with closing(sqlite3.connect(self.path)) as db:
            for delta,text in ((-240,"Example"),(-10,"Отказ: не подошли")):
                row = dict(vacancy="v",company="Example",job="Test",preview=text,discard=True,
                           label=dt(delta-60).strftime("%H:%M"))
                ingest(db,"demo",dict(cards=1,visible=1,rows=[row]),dt(delta))
        self.write("discovery-last.json",dict(result="success",reason="complete",
            start=dt(-30).isoformat(),end=dt(-1).isoformat(),per_profile={"demo":{"pending":1}}))
        self.sent = []
        self.topic = 11
        self.member_count = 2

    def write(self,name,data):
        path = self.folder/name
        path.touch(mode=0o600,exist_ok=True)
        path.write_text(json.dumps(data))

    def api(self,method,body):
        if method=="sendMessage":
            self.sent.append(body)
            if not self.topic:
                raise TimeoutError
            return dict(chat={"id":-900},message_thread_id=self.topic,message_id=123,
                        **{"from":{"id":90}})
        return dict(getMe=dict(id=90,username="DemoBot",is_bot=True,can_read_all_group_messages=False),
            getWebhookInfo=dict(url=""),getChat=dict(id=-900,type="supergroup",is_forum=True),
            getChatAdministrators=[dict(status="creator",user=dict(id=201,is_bot=False))],
            getChatMemberCount=self.member_count)[method]

    def step(self):
        return worker.run(self.root,self.reg,self.config,lambda:self.api,lambda:self.now)

    def test_delivery(self):
        self.assertEqual(self.step(),"confirmed")
        self.assertEqual(self.step(),"no_eligible_event")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.sent[0]["message_thread_id"],11)
        self.assertIn("Отказ",self.sent[0]["text"])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT message_id FROM work_receipts").fetchone(),(123,))

    def test_wrong_topic(self):
        self.topic = 12
        self.assertEqual(self.step(),"ambiguous")
        self.assertEqual(self.step(),"no_eligible_event")
        self.assertEqual(len(self.sent),1)

    def test_timeout(self):
        self.topic = None
        self.assertEqual(self.step(),"ambiguous")
        self.assertEqual(self.step(),"no_eligible_event")
        self.assertEqual(len(self.sent),1)

    def test_stop(self):
        for path in self.folder/"discovery.stop",self.shared/"halt",self.shared/"market-halt":
            path.touch()
            self.assertEqual(self.step(),"blocked_source")
            self.assertTrue(path.exists())
            path.unlink()
        self.assertFalse(self.sent)

    def test_cutover(self):
        self.config["exclusive_after"] = self.now
        self.assertEqual(self.step(),"no_eligible_event")
        self.assertFalse(self.sent)

    def test_uncertain(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE work_events SET state='uncertain'")
            db.commit()
        self.assertEqual(self.step(),"no_eligible_event")
        self.assertFalse(self.sent)

    def test_membership(self):
        self.member_count += 1
        with self.assertRaises(ValueError):
            self.step()
        self.assertFalse(self.sent)

    def test_incomplete(self):
        self.write("discovery-last.json",dict(result="halted"))
        self.assertEqual(self.step(),"incomplete")
        self.assertFalse(self.sent)

    def test_target_changed(self):
        self.write("routes.json",{"demo":80})
        with self.assertRaises(ValueError):
            self.step()
        self.assertFalse(self.sent)

    def seed_chat(self, role="incoming", text="Demo <&> "*111):
        from hhru_bot import direct_events as direct
        observed=datetime.fromtimestamp(self.now-10,timezone.utc)
        previous=datetime.fromtimestamp(self.now-250,timezone.utc)
        moment=datetime.fromtimestamp(self.now-90,timezone.utc)
        row=dict(employer="Example",title="Engineer")
        msg=dict(time=moment.strftime("%H:%M"),text=text,role=role)
        with closing(sqlite3.connect(self.path)) as db:
            direct.init(db)
            db.execute("DELETE FROM work_events")
            db.execute("DELETE FROM chat_proofs")
            with db:
                return direct.enqueue(db,"demo",row,msg,"https://hh.ru/chat/12",
                                      "https://hh.ru/vacancy/1",previous,observed)

    def test_direct_chat(self):
        self.assertEqual(self.seed_chat(),"pending")
        self.assertEqual(self.step(),"confirmed")
        self.assertEqual(self.step(),"no_eligible_event")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.sent[0]["text"].count("Demo &lt;&amp;&gt;"),111)
        self.assertIn("https://hh.ru/vacancy/1",self.sent[0]["text"])
        self.assertIn("Новое сообщение",self.sent[0]["text"])
        self.assertEqual(self.sent[0]["message_thread_id"],11)

    def test_own_unknown_unmarked_system(self):
        for role in ("own","unknown","system"):
            self.assertEqual(self.seed_chat(role),"uncertain")
            self.assertEqual(self.step(),"no_eligible_event")
        self.assertFalse(self.sent)

    def test_missing_or_changed_chat_proof(self):
        for sql in ("UPDATE work_events SET excerpt='other'",
                    "UPDATE chat_proofs SET dialogue_hash='another'",
                    "DELETE FROM chat_proofs"):
            self.assertEqual(self.seed_chat(),"pending")
            with closing(sqlite3.connect(self.path)) as db,db:
                db.execute(sql)
            self.assertEqual(self.step(),"no_eligible_event")
        self.assertFalse(self.sent)

    def test_chat_no_ambiguous_retry(self):
        self.seed_chat()
        self.topic=None
        self.assertEqual(self.step(),"ambiguous")
        self.assertEqual(self.step(),"no_eligible_event")
        self.assertEqual(len(self.sent),1)
