from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import time
from unittest import TestCase
from unittest.mock import Mock

from hhru_bot.inbox_operator import Decision, binding, review_once
from hhru_bot.work_discovery import schema


class Operator(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("global", "discovery", "alpha"):
            (self.root / (name+".lock")).touch()
        self.path = self.root / "discovery.sqlite3"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        schema(self.db)
        key = "a"*64
        stamp = "2001-02-03T23:19:00+00:00"
        html = ("<b>❌ Отказ · 01:19</b>\n\n<b>🏢 Работодатель:</b> A&amp;B\n"
                "<b>💼 Вакансия:</b> Example\n<b>📝 Что изменилось:</b> Sample.\n"
                "<b>📌 Причина:</b> Не указана.\n<b>✅ Что требуется:</b> None.\n<b>📥 Источник:</b> HH")
        self.event = Decision("alpha",key,"rejection",stamp,"A&B","Example","Rejection",
                              -9,8,html,"synthetic",int(time.time())+600)
        with self.db:
            self.db.execute("INSERT INTO work_events VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (key,"alpha",stamp,stamp,"A&B","Example","Rejection","rejection",
                             "uncertain","visible_chat_list"))
        self.policy = dict(chat=-9,topics={"alpha":8},zone="Etc/GMT-2",approved_fields={key},
                           reviewed={key:dict(summary="Sample.",reason="Не указана.",action="None.")})
        from hhru_bot.inbox_scope import Clearance, Scope
        self.policy["clearance"] = lambda p,k: Clearance(Scope.CLEAR,p,k,-9,8,True,False,True,True)
        self.client = Mock()
        self.client.verify.return_value = True
        self.reply = (200,dict(ok=True,result=dict(chat=dict(id=-9),message_thread_id=8,message_id=5)))
        self.client.post.return_value = self.reply
        seal = binding(self.event)
        self.owner = lambda x: x == seal
        self.source = lambda x: x == seal

    def send(self, event=None, commit=True):
        return review_once(self.root,self.root,event or self.event,policy=self.policy,
                           verify_owner=self.owner,verify_source=self.source,
                           client=self.client,commit=commit)

    def state(self):
        return self.db.execute("SELECT state FROM work_events").fetchone()[0]

    def test_exact_and_replay(self):
        before = self.path.read_bytes()
        self.assertEqual(self.send(commit=False),"dry_run")
        self.assertEqual(before,self.path.read_bytes())
        self.assertFalse(self.client.mock_calls)
        self.assertEqual(self.send(),dict(state="confirmed",chat=-9,topic=8,message_id=5))
        self.assertEqual(self.client.post.call_args.args[0]["text"],self.event.html)
        self.assertEqual(self.state(),"confirmed")
        self.assertEqual(self.db.execute("SELECT transition FROM operator_claims").fetchone()[0],
                         "uncertain>pending")
        with self.assertRaises(ValueError):
            self.send()
        self.client.post.assert_called_once()

    def test_mismatch(self):
        for change in (dict(excerpt="Other"),dict(company="Other"),dict(vacancy="Other"),
                       dict(visible_time="2001-02-03T23:20:00Z"),dict(visible_time="unknown"),
                       dict(chat=-7),dict(topic=3),dict(profile="beta"),dict(expires=1),
                       dict(fingerprint="b"*64),dict(kind="unknown"),dict(html=self.event.html+" ")):
            with self.assertRaises((ValueError,FileNotFoundError)):
                self.send(replace(self.event,**change))
        self.assertFalse(self.client.mock_calls)
        self.assertEqual(self.state(),"uncertain")

    def test_proof(self):
        self.source = lambda _: False
        with self.assertRaises(ValueError):
            self.send()
        self.source = self.owner
        with self.assertRaises(ValueError):
            self.send()
        self.assertFalse(self.client.mock_calls)

    def test_group_and_guard(self):
        with self.assertRaises(ValueError):
            self.send([self.event,self.event])
        for name in ("halt","discovery.stop","market-halt"):
            marker = self.root / name
            marker.touch()
            with self.assertRaises(ValueError):
                self.send()
            marker.unlink()
        self.assertFalse(self.client.mock_calls)

    def test_receipt_exists(self):
        with self.db:
            self.db.execute("CREATE TABLE work_receipts(event TEXT PRIMARY KEY)")
            self.db.execute("INSERT INTO work_receipts VALUES(?)",(self.event.fingerprint,))
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.state(),"uncertain")

    def test_concurrent(self):
        def other(_):
            with self.assertRaises(BlockingIOError):
                self.send()
            self.assertEqual(self.state(),"ambiguous")
            return self.reply
        self.client.post.side_effect = other
        self.send()
        self.client.post.assert_called_once()

    def test_timeout(self):
        self.client.post.side_effect = TimeoutError
        self.assertEqual(self.send(),"ambiguous")
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.state(),"ambiguous")
        self.client.post.assert_called_once()

    def test_wrong_topic(self):
        self.reply[1]["result"]["message_thread_id"] = 9
        self.assertEqual(self.send(),"ambiguous")
        self.assertEqual(self.state(),"ambiguous")

    def test_atomic_rollback(self):
        self.db.execute("""CREATE TRIGGER conflict BEFORE UPDATE OF state ON work_events
            WHEN NEW.state='ambiguous' BEGIN SELECT RAISE(ABORT,'conflict'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.send()
        self.assertEqual(self.state(),"uncertain")
        self.client.post.assert_not_called()

    def test_stop_during_verification(self):
        def stop(*args):
            (self.root/"halt").touch()
            return True
        self.client.verify.side_effect = stop
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.state(),"uncertain")
        self.client.post.assert_not_called()

    def test_change_during_verification(self):
        def changed(*args):
            with self.db:
                self.db.execute("UPDATE work_events SET excerpt='Changed'")
            return True
        self.client.verify.side_effect = changed
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.state(),"uncertain")
        self.client.post.assert_not_called()

    def test_revocation(self):
        self.owner = Mock(side_effect=[True,False])
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.state(),"uncertain")
        self.client.post.assert_not_called()

    def test_expired_after_check(self):
        from unittest.mock import patch
        with patch("hhru_bot.inbox_operator.time.time",
                   side_effect=[self.event.expires-10,self.event.expires+1]):
            with self.assertRaises(ValueError):
                self.send()
        self.assertEqual(self.state(),"uncertain")
        self.client.post.assert_not_called()

    def test_rejection_no_retry(self):
        self.client.post.return_value = (429,dict(ok=False,parameters=dict(retry_after=3)))
        self.assertEqual(self.send(),"ambiguous")
        with self.assertRaises(ValueError):
            self.send()
        self.client.post.assert_called_once()
