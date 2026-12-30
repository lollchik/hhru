from pathlib import Path
import sqlite3
import time
import unittest
from unittest.mock import patch

from hhru_bot import command_service as c


class Commands(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        c.setup(self.db)
        self.root = Path("/missing")
        self.reg = c.Registry(-900,90,"DemoBot",80,tuple(
            c.local.Route(i+10,f"P{i}",frozenset({201,202})) for i in range(1,5)))
        self.command("/help@DemoBot")
        self.responses = dict(getMe=dict(id=90,username="DemoBot",is_bot=True,
            can_read_all_group_messages=False),getWebhookInfo=dict(url=""),
            getChat=dict(id=-900,type="supergroup",is_forum=True),
            getChatAdministrators=[dict(status=role,user=dict(id=201+i,is_bot=False))
                                   for i,role in enumerate(("creator","administrator"))],
            getChatMemberCount=3)
        self.posted = []
        self.failure = False

    def command(self,text):
        self.msg={"message_id":7,"date":int(time.time()),"chat":{"type":"supergroup",
            "id":-900,"is_forum":True},"message_thread_id":14,"is_topic_message":True,
            "from":{"id":201,"is_bot":False},"text":text,
            "entities":[{"offset":0,"length":len(text),"type":"bot_command"}]}
        self.update=dict(update_id=77,message=self.msg)

    def api(self,method,args):
        if method=="getUpdates":
            return [self.update] if args.get("offset",0)<=77 else []
        if method=="sendMessage":
            self.posted.append(args)
            if self.failure:
                raise TimeoutError
            return {"message_id":5,"chat":{"id":-900},"message_thread_id":14,"from":{"id":90}}
        return self.responses[method]

    def step(self):
        return c.step(self.api,self.db,self.reg,self.root)

    def test_once(self):
        self.assertEqual(self.step(),"confirmed")
        self.assertEqual(self.step(),"idle")
        self.assertEqual(len(self.posted),1)
        self.assertTrue(self.posted[0]["protect_content"])
        self.assertEqual(self.posted[0]["message_thread_id"],14)

    def test_no_retry(self):
        self.failure = True
        with self.assertRaises(TimeoutError):
            self.step()
        self.assertEqual(self.step(),"idle")
        self.assertEqual(len(self.posted),1)
        self.assertEqual(self.db.execute("SELECT state FROM processed").fetchone()[0],"ambiguous")

    def test_no_plain_reply(self):
        self.command("ordinary")
        self.msg.pop("entities")
        self.assertEqual(self.step(),"ignored")
        self.assertEqual(self.step(),"idle")
        self.assertFalse(self.posted)

    def test_reject(self):
        for change in ({"message_thread_id":1},{"chat":{"id":-901}},{"from":{"id":500}},
                       {"sender_chat":{}},{"date":1},{"forward_origin":{}},{"edit_date":1}):
            self.command("/stats")
            self.msg.update(change)
            self.assertIsNone(c.packet(self.update,self.reg,self.root,int(time.time())))
        for text in ("/exec","/stats@OtherBot","/stats P3","/help;echo","/reply"):
            self.command(text)
            self.assertIsNone(c.packet(self.update,self.reg,self.root,int(time.time())))

    def test_member_change(self):
        self.responses["getChatMemberCount"]=4
        with self.assertRaises(ValueError):
            self.step()
        self.assertFalse(self.posted)

    def test_webhook(self):
        self.responses["getWebhookInfo"]["url"]="configured"
        with self.assertRaises(ValueError):
            self.step()
        self.assertFalse(self.posted)

    def test_stats_separate(self):
        self.command("/stats")
        with patch.object(c.local,"preview",return_value="STALE"):
            profile=c.packet(self.update,self.reg,self.root,int(time.time()))
            self.assertEqual(profile["text"],"STALE")
            self.msg["message_thread_id"]=80
            packet=c.packet(self.update,self.reg,self.root,int(time.time()))
            self.assertEqual(packet["text"].count("STALE"),4)
            self.assertEqual(packet["message_thread_id"],80)

    def test_poll_only_retry(self):
        delays = []
        calls = iter([TimeoutError(), c.TemporaryRead(), []])
        def read(method, args):
            item = next(calls)
            if isinstance(item, Exception):
                raise item
            return item
        self.assertEqual(c.read_retry(read, "getUpdates", {}, delays.append), [])
        self.assertEqual(delays, [2, 5])
        with self.assertRaises(ValueError):
            c.read_retry(read, 'sendMessage', {})
        with self.assertRaises(c.ssl.SSLError):
            c.read_retry(lambda *_: self.fail_tls(), "getUpdates", {})

    def fail_tls(self):
        raise c.ssl.SSLError()

    def test_archive(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            self.root = Path(tmp)
            folder = self.root / "dot-inbox"
            folder.mkdir(mode=0o700)
            routes = folder / "routes.json"
            routes.write_text(json.dumps({f"user{i}":10+i for i in range(1,5)}))
            routes.chmod(0o600)
            path = folder / "work-transcripts.sqlite3"
            path.touch(mode=0o600)
            db = sqlite3.connect(path)
            self.addCleanup(db.close)
            db.execute("CREATE TABLE snapshots(profile,observed_utc,company,job,visible_messages)")
            db.execute("INSERT INTO snapshots VALUES(?,?,?,?,?)", ("user4",
                "2024-01-02T03:04:00+00:00","Demo","Test",
                json.dumps([dict(position=0,text="Example",time=None,role="unknown")])))
            db.commit()
            self.command("/chats")
            self.assertEqual(self.step(),"confirmed")
            self.assertIn("Автор не подтверждён",self.posted[0]["text"])
            self.assertIn("Example",self.posted[0]["text"])
            self.assertEqual(self.step(),"idle")
            for topic in (11,80,14):
                if topic == 14:
                    routes.write_text('{"a":14,"b":14}')
                self.msg["message_thread_id"] = topic
                body = c.packet(self.update,self.reg,self.root,int(time.time()))
                self.assertNotIn("Example",body["text"])
