from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
from unittest import TestCase
from unittest.mock import Mock

from hhru_bot.inbox_cli import run
from hhru_bot.inbox_format import notification
from hhru_bot.inbox_reconciliation import ReceiptEvidence, review_ambiguous
from hhru_bot.inbox_scope import Clearance, Scope
from hhru_bot.inbox_transport import dispatch
from hhru_bot.work_discovery import schema


class V12(TestCase):
    def setUp(self):
        self.row = dict(profile="alpha",fingerprint="a"*64,kind="rejection",
                        company="Example",vacancy="Role",source="visible_chat_list",
                        excerpt="Example",visible_time="2001-02-03T10:12:00Z",state="pending")

    def render(self, fields=None, **changes):
        return notification([dict(self.row,**changes)],"20:20",
                            {self.row["fingerprint"]:fields or {}},zone="Etc/GMT-2")

    def test_exact_origins(self):
        for source,label in (("visible_chat_list","HH"),("direct_hh","HH"),("pulse","Почта"),
                             ("email","Почта"),("rabgo","RABGO"),("telegram","Telegram")):
            body = self.render(source=source)
            self.assertEqual(body, "<b>❌ Отказ · 12:12</b>\n\n<b>🏢 Работодатель:</b> Example\n"
                             "<b>💼 Вакансия:</b> Role\n<b>📌 Причина:</b> Не указана.\n"
                             "<b>✅ Что требуется:</b> Уточнить.\n<b>📥 Источник:</b> "+label)
        for source in ("HH/Pulse","",None):
            with self.assertRaises(ValueError):
                self.render(source=source)

    def test_distinct_origins_per_position(self):
        second = dict(self.row, fingerprint="b"*64, source="pulse")
        text = notification([self.row,second],"14:00")
        self.assertEqual([x for x in text.splitlines() if "Источник" in x],
                         ["<b>📥 Источник:</b> HH", "<b>📥 Источник:</b> Почта"])
        with self.assertRaises(ValueError):
            notification([self.row,dict(second,source="pulse/HH")],"14:00")

    def test_closure(self):
        for kind,reason in (("vacancy_closed","Вакансия закрыта"),
                            ("vacancy_archived","Вакансия архивирована"),
                            ("vacancy_unavailable","Вакансия недоступна")):
            body = self.render(dict(summary=reason),kind=kind)
            self.assertTrue(body.startswith("<b>❌ Отказ"))
            self.assertEqual(body.count(reason),1)
            self.assertIn("<b>📌 Причина:</b> "+reason,body)
            self.assertNotIn("Что изменилось",body)

    def test_status_and_direction(self):
        for kind in ("application_viewed","application_status","unknown"):
            with self.assertRaises(ValueError):
                self.render(dict(summary="Example",incoming_verified=True),kind=kind)
        for kind in ("feedback","under_review","incoming"):
            with self.assertRaises(ValueError):
                self.render(dict(summary="Example?"),kind=kind)
            self.assertIn("💬",self.render(dict(summary="Example",incoming_verified=True),kind=kind))


class Boundaries(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.key = "a"*64
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        schema(self.db)
        with self.db:
            self.db.execute("INSERT INTO work_events VALUES(?,?,?,?,?,?,?,?,?,?)",
                (self.key,"alpha","example","2001-02-03T10:12:00Z","Example","Role",
                 "Rejection","rejection","pending","visible_chat_list"))
        self.client = Mock()
        self.client.verify.return_value = True
        self.client.post.return_value = (200,dict(ok=True,result=dict(
            message_id=5,chat={"id":-9},message_thread_id=8)))
        self.facts = Clearance(Scope.MARKET_ONLY,"alpha",(self.key,),-9,8,True,False,True,True,True)
        self.policy = dict(chat=-9,topics={"alpha":8},zone="UTC",approved_fields={self.key},
                           folder=self.root,shared=self.root,clearance=lambda p,k:self.facts)

    def send(self):
        return dispatch(self.db,"alpha",[self.key],policy=self.policy,
                        client=self.client,now=100,approved=True)

    def test_stop_precedence(self):
        for name in ("halt","market-halt","discovery.stop"):
            marker = self.root/name
            marker.touch()
            reader = Mock()
            with self.assertRaises(ValueError):
                run(self.root,"discover",reader)
            reader.assert_not_called()
            with self.assertRaises(ValueError):
                self.send()
            marker.unlink()
        self.assertFalse(self.client.mock_calls)

    def test_market_only_independent(self):
        self.assertEqual(self.send(),"confirmed")
        self.client.post.assert_called_once()

    def test_unverified_blocks(self):
        original = self.facts
        for delta in (dict(owner_verified=False),dict(restricted=True),dict(scope=Scope.SHARED),
                      dict(scope="unrecognized"),dict(destination_verified=False),dict(profile="other"),
                      dict(topic=3),dict(fallback_absent=False),dict(market_independently_verified=False)):
            self.facts = replace(original,**delta)
            with self.assertRaises(ValueError):
                self.send()
        self.assertFalse(self.client.mock_calls)

    def test_ambiguous_reconciliation(self):
        self.client.post.side_effect = TimeoutError
        self.assertEqual(self.send(),"ambiguous")
        proof = ReceiptEvidence(self.key,-9,8,5,True)
        def review(direct, fallback=None, checked=True):
            return review_ambiguous(self.db,self.key,chat=-9,topic=8,direct=direct,
                                    fallback=fallback,fallback_checked=checked,
                                    verify_receipt=lambda channel,item: item.message in
                                    ({"direct":{5},"fallback":{5,7}}[channel]))
        before = self.db.total_changes
        self.assertEqual(review(None),"unresolved")
        self.assertEqual(review(proof),"direct_seen")
        self.assertEqual(review(None,proof),"fallback_seen")
        self.assertEqual(review(proof,replace(proof,message=7)),"duplicate_review")
        for change in (dict(topic=3),dict(chat=-4),dict(message=0),dict(message=99),dict(verified=False),
                       dict(fingerprint="b"*64)):
            with self.assertRaises(ValueError):
                review(replace(proof,**change))
        with self.assertRaises(ValueError):
            review(proof,checked=False)
        self.assertEqual(self.db.total_changes,before)
        self.assertEqual(self.send(),"suppressed")
        self.client.post.assert_called_once()
        with self.db:
            self.db.execute("UPDATE work_receipts SET message_id=6")
        with self.assertRaises(ValueError):
            review(proof)

    def test_native_skip_before_claim(self):
        from hhru_bot.inbox_scope import collection_skip
        shared = self.root/"shared"
        self.assertEqual(collection_skip(self.root,shared),"shared_stop")
        shared.mkdir()
        self.assertIsNone(collection_skip(self.root,shared))
        for name in ("halt","market-halt"):
            marker = shared/name
            marker.touch()
            self.assertEqual(collection_skip(self.root,shared),"shared_stop")
            marker.unlink()
