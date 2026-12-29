import sqlite3
from unittest import TestCase
from unittest.mock import Mock, patch
from hhru_bot.inbox_transport import DirectClient, dispatch, render
from hhru_bot.work_discovery import schema


class Transport(TestCase):
    def setUp(self):
        db=self.db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        schema(db)
        with db:
            db.execute("INSERT INTO work_events VALUES(?,?,?,?,?,?,?,?,?,?)",
                       ("sample","alpha","today","2001-02-03T12:00:00Z","A&B","<Example>","Rejection","rejection",
                        "pending","direct_hh"))
        self.client=Mock()
        self.client.verify.return_value=True
        self.client.post.return_value=(200,dict(ok=True,result=dict(
            message_id=8,chat={"id":-1},message_thread_id=7)))
        self.policy=dict(chat=-1,topics={"alpha":7},zone="UTC",approved_fields={"sample","second"})

        from pathlib import Path
        from tempfile import TemporaryDirectory
        from hhru_bot.inbox_scope import Clearance, Scope
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.policy.update(folder=Path(tmp.name),shared=Path(tmp.name),
            clearance=lambda p,k:Clearance(Scope.CLEAR,p,k,-1,7,True,False,True,True))

    def send(self,now=100,approved=True):
        return dispatch(self.db,"alpha",["sample"],policy=self.policy,client=self.client,
                        now=now,approved=approved)

    def test_confirm(self):
        self.assertEqual(self.send(approved=False),"dry_run")
        self.assertFalse(self.client.mock_calls)
        self.assertEqual(self.send(),"confirmed")
        self.assertEqual(self.send(),"suppressed")
        self.assertEqual(self.client.post.call_count,1)
        self.assertEqual(self.db.execute("SELECT message_id FROM work_receipts").fetchone()[0],8)
        text=self.client.post.call_args.args[0]["text"]
        self.assertIn("A&amp;B",text)
        self.assertIn("&lt;Example&gt;",text)

    def test_timeout(self):
        self.client.post.side_effect=TimeoutError
        self.assertEqual(self.send(),"ambiguous")
        self.assertEqual(self.send(200),"suppressed")

    def test_wrong_receipt(self):
        self.client.post.return_value[1]["result"]["message_thread_id"]=99
        self.assertEqual(self.send(),"ambiguous")
        self.assertEqual(self.send(200),"suppressed")

    def test_backoff(self):
        self.client.post.return_value=(429,dict(ok=False,error_code=429,parameters={"retry_after":20}))
        self.assertEqual(self.send(),"pending")
        self.assertEqual(self.send(119),"backoff")
        self.assertEqual(self.send(121),"pending")
        self.assertEqual(self.send(145),"dlq")
        self.assertEqual(self.send(200),"suppressed")

    def test_policy(self):
        self.client.verify.return_value=False
        self.assertEqual(self.send(),"blocked")
        self.client.post.assert_not_called()

    def test_format(self):
        self.db.row_factory=sqlite3.Row
        row=dict(self.db.execute("SELECT * FROM work_events").fetchone())
        closed=dict(row,kind="closed",fingerprint="other")
        self.assertIn("2️⃣",render([row,closed],"16:25"))
        self.assertIn("Вакансия закрыта",render([closed],"16:25"))
        question=dict(row,kind="question",fingerprint="question")
        self.assertIn("💬",render([question,dict(row,kind="incoming")],"16:25",
                      {"question":{"summary":"Sample"},"sample":{"summary":"Example"}}))
        for invalid in (question,dict(closed,profile="beta"),dict(closed,state="uncertain")):
            with self.assertRaises(ValueError):
                render([row,invalid],"16:25")

    @patch("http.client.HTTPSConnection")
    def test_https_mock(self,https):
        conn=https.return_value
        response=conn.getresponse.return_value
        response.status=403
        response.read.return_value=b'{"ok":false,"error_code":403}'
        self.client=DirectClient(lambda:"synthetic",lambda chat,topic:True)
        self.assertEqual(self.send(),"dlq")
        self.assertEqual(https.call_args.args[0],"api.telegram.org")
        conn.close.assert_called_once()

    def test_unrelated_event_after_timeout(self):
        self.client.post.side_effect=TimeoutError
        self.assertEqual(self.send(),"ambiguous")
        with self.db:
            self.db.execute("""INSERT INTO work_events SELECT 'second',profile,observed_utc,
                visible_time,company,vacancy,excerpt,kind,'pending',source FROM work_events""")
        self.client.post.side_effect=None
        self.assertEqual(dispatch(self.db,"alpha",["second"],policy=self.policy,
                                  client=self.client,now=110,approved=True),"confirmed")
        self.assertEqual(self.send(120),"suppressed")

    def test_exact_contract(self):
        self.db.row_factory=sqlite3.Row
        row=dict(self.db.execute("SELECT * FROM work_events").fetchone())
        row["excerpt"]="Private raw location"
        row["city"]="Private location"
        body=render([row],"16:25")
        self.assertEqual(body,"<b>❌ Отказ · 16:25</b>\n\n<b>Работодатель:</b> A&amp;B\n"
                         "<b>Вакансия:</b> &lt;Example&gt;\n<b>Причина:</b> Не указана.\n"
                         "<b>Что требуется:</b> Уточнить.\n<b>Источник:</b> HH")
        for kind,name in [("invitation","📅 Приглашение"),("meeting_change","🔄 Изменение встречи"),
                          ("test","📝 Тестовое задание"),("offer","🤝 Предложение работы"),("status","👁️ Статус отклика")]:
            self.assertTrue(render([dict(row,kind=kind)],"16:25").startswith(f"<b>{name} · 16:25</b>"))
        rows=[dict(row,fingerprint=str(i)) for i in range(12)]
        self.assertTrue(render(rows,"16:25").startswith("<b>1️⃣2️⃣ ❌ Отказы · 16:25</b>"))
        self.assertTrue(render(rows[:2],"16:25").startswith("<b>2️⃣ ❌ Отказы · 16:25</b>"))
        with self.assertRaises(ValueError):
            render([dict(row,kind="message")],"16:25")
        with self.assertRaises(ValueError):
            render([dict(row,company="😀"*2000)],"16:25")
        text=render([dict(row,kind="question")],"16:25",
                    {"sample":{"summary":"A<B","deadline":"Friday","action":"Confirm"}})
        self.assertTrue(text.startswith("<b>💬 Новое сообщение · 16:25</b>"))
        self.assertIn("<b>Что написали:</b> A&lt;B",text)
        self.assertIn("<b>Срок:</b> Friday",text)
        self.assertIn("<b>Что требуется:</b> Confirm",text)
        self.assertNotIn("Private",text)
