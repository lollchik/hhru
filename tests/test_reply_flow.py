import json
import unittest

from hhru_bot.reply_flow import ReplyController, Route
from hhru_bot.reply_preview import EVENTS, USER, callback, fixture, flow, message, receipt


class ReplyTests(unittest.TestCase):
    def setUp(self):
        self.ctl,self.gateway,self.routes,self.now=fixture()

    def register(self, order=EVENTS):
        return self.ctl.register(receipt(10,"Synthetic grouped notification"),order)

    def test_group_only_verified_buttons(self):
        buttons=self.register()["inline_keyboard"]
        self.assertEqual([x[0]["text"] for x in buttons],
                         ["Ответить на HH · 01","Ответить на HH · 02"])
        self.assertTrue(all(1<=len(x[0]["callback_data"].encode())<=64 for x in buttons))
        self.assertEqual(self.ctl.adapter.calls,0)

    def test_group_incomplete_or_duplicate(self):
        for order in ((EVENTS[0],),(EVENTS[0],EVENTS[0],EVENTS[2])):
            with self.assertRaises(ValueError):
                self.register(order)

    def test_unconfirmed_notification(self):
        self.ctl.db.execute("UPDATE work_events SET state='ambiguous' WHERE fingerprint=?",(EVENTS[1],))
        self.ctl.db.commit()
        with self.assertRaises(ValueError):
            self.register()

    def test_stale_route_and_wrong_profile(self):
        self.routes[EVENTS[0]]=Route(EVENTS[0],"Demo B","4"*64,"Employer 1","Role 1",True)
        buttons=self.register()["inline_keyboard"]
        self.assertEqual([x[0]["text"] for x in buttons],["Ответить на HH · 02"])

    def test_unauthenticated_or_wrong_user(self):
        button=self.register()["inline_keyboard"][0][0]["callback_data"]
        original=message(10,"Synthetic grouped notification")
        with self.assertRaises(ValueError):
            self.gateway.update(callback(original,button))
        with self.assertRaises(ValueError):
            self.gateway.update(callback(original,button,user=125),authenticated=True)
        invalid=callback(original,button)
        invalid["callback_query"]["message"]["chat"]["id"]=-200
        with self.assertRaises(ValueError):
            self.gateway.update(invalid,authenticated=True)

    def test_wrong_topic_sender_and_original(self):
        button=self.register()["inline_keyboard"][0][0]["callback_data"]
        for original in (message(10,"Synthetic grouped notification",topic=20),
                         message(10,"Synthetic grouped notification",user=USER),
                         message(11,"Synthetic grouped notification")):
            with self.assertRaises(ValueError):
                self.gateway.update(callback(original,button),authenticated=True)

    def test_untrusted_or_changed_source_text(self):
        button=self.register()["inline_keyboard"][0][0]["callback_data"]
        with self.assertRaises(ValueError):
            self.gateway.update(callback(message(10,"changed"),button),authenticated=True)

    def test_exact_confirmation_one_attempt(self):
        _,preview,data=flow(self.ctl,self.gateway)
        self.assertEqual(self.ctl.adapter.calls,0)
        self.assertIn("Employer 2",preview["text"])
        self.assertIn("Thanks. I am available tomorrow.",preview["text"])
        self.assertEqual(self.gateway.update(callback(preview,data),authenticated=True)["kind"],"dry_run")
        self.assertEqual(self.ctl.adapter.calls,1)
        with self.assertRaises(ValueError):
            self.gateway.update(callback(preview,data),authenticated=True)
        self.assertEqual(self.ctl.adapter.calls,1)

    def test_confirm_wrong_actor_message_text(self):
        _,preview,data=flow(self.ctl,self.gateway)
        for cb in (callback(preview,data,user=124),
                   callback(message(14,preview["text"]),data),
                   callback(message(13,preview["text"]+"x"),data)):
            with self.assertRaises(ValueError):
                self.gateway.update(cb,authenticated=True)
        self.assertEqual(self.ctl.adapter.calls,0)

    def test_route_changed_after_preview(self):
        _,preview,data=flow(self.ctl,self.gateway)
        self.routes[EVENTS[1]]=Route(EVENTS[1],"Demo A","7"*64,"Employer 2","Role 2",True)
        with self.assertRaises(ValueError):
            self.gateway.update(callback(preview,data),authenticated=True)
        self.assertEqual(self.ctl.adapter.calls,0)

    def test_cancel_and_expiry(self):
        _,preview,data=flow(self.ctl,self.gateway)
        self.assertEqual(self.gateway.update(callback(preview,"x:"+data[2:]),authenticated=True)["kind"],"cancelled")
        with self.assertRaises(ValueError):
            self.gateway.update(callback(preview,data),authenticated=True)
        _,preview,data=flow(self.ctl,self.gateway)
        self.now[0]+=601
        with self.assertRaises(ValueError):
            self.gateway.update(callback(preview,data),authenticated=True)
        self.assertEqual(self.ctl.adapter.calls,0)

    def test_ambiguous_never_replay_even_after_restart(self):
        for scenario in ("timeout","wrong_route"):
            ctl,gateway,_,_=fixture(scenario)
            _,preview,data=flow(ctl,gateway)
            self.assertEqual(gateway.update(callback(preview,data),authenticated=True)["kind"],"ambiguous")
            self.assertEqual(ctl.adapter.calls,1)
            ctl2,gateway2,_,_=fixture(db=ctl.db)
            buttons=ctl2.register(receipt(10,"Synthetic grouped notification"),EVENTS)["inline_keyboard"]
            self.assertEqual([b[0]["text"] for b in buttons],["Ответить на HH · 01"])
            with self.assertRaises(ValueError):
                gateway2.update(callback(preview,data),authenticated=True)
            self.assertEqual(ctl2.adapter.calls,0)

    def test_journal_contains_no_payload_or_raw_identifiers(self):
        _,preview,data=flow(self.ctl,self.gateway)
        self.gateway.update(callback(preview,data),authenticated=True)
        cols=[r[1] for r in self.ctl.db.execute("PRAGMA table_info(work_reply_attempts)")]
        self.assertEqual(cols,["event","attempt","state"])
        rows=self.ctl.db.execute("SELECT event,attempt,state FROM work_reply_attempts").fetchall()
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0][0],rows[0][2]),(EVENTS[1],"dry_run"))
        self.assertNotIn("Thanks",json.dumps(rows))
        self.assertNotIn("Employer",json.dumps(rows))

    def test_text_must_be_reply_to_exact_prompt(self):
        button=self.register()["inline_keyboard"][0][0]["callback_data"]
        original=message(10,"Synthetic grouped notification")
        prompt=self.gateway.update(callback(original,button),authenticated=True)
        key=prompt["session"]
        self.ctl.bind_prompt(key,receipt(11,prompt["packet"]["text"]))
        correct=message(11,prompt["packet"]["text"])
        for bad in (
            {"text":"hello","reply_to_message":message(12,correct["text"])},
            {"text":"/send","reply_to_message":correct},
            {"text":"hello","reply_to_message":correct,"forward_origin":{"type":"user"}},
            {"text":"hello","reply_to_message":correct,"edit_date":1000},
            {"text":"", "reply_to_message":correct},
            {"text":"x"*1001,"reply_to_message":correct}):
            msg=message(20,"hello",user=USER)
            msg.update(bad)
            with self.assertRaises(ValueError):
                self.gateway.update({"update_id":5,"message":msg},authenticated=True)
        self.assertEqual(self.ctl.adapter.calls,0)

    def test_fake_preview_receipt_and_cannot_enable_live_adapter(self):
        _,preview,data=flow(self.ctl,self.gateway)
        with self.assertRaises(ValueError):
            self.gateway.update(callback(message(13,preview["text"],user=USER),data),authenticated=True)
        with self.assertRaises(ValueError):
            ReplyController(self.ctl.db,self.ctl.policy,self.routes.get,lambda:0,object())

    def test_existing_reservation_suppresses_every_registration(self):
        self.ctl.db.execute("INSERT INTO work_reply_attempts VALUES(?,?,'ambiguous')",
                             (EVENTS[0],"some-attempt"))
        self.ctl.db.commit()
        self.assertEqual([b[0]["text"] for b in self.register()["inline_keyboard"]],
                         ["Ответить на HH · 02"])

    def test_single_event_label_and_unknown_route(self):
        self.ctl.db.execute("UPDATE work_receipts SET message_id=11 WHERE event<>?",(EVENTS[0],))
        self.ctl.db.commit()
        self.assertEqual(self.ctl.register(receipt(10,"single"),(EVENTS[0],))["inline_keyboard"][0][0]["text"],"Ответить на HH")
        self.routes.clear()
        self.assertEqual(self.ctl.register(receipt(10,"single"),(EVENTS[0],)),{"inline_keyboard":[]})

    def test_two_pending_drafts_for_same_event_only_one_reserves(self):
        _,first,data1=flow(self.ctl,self.gateway)
        _,second,data2=flow(self.ctl,self.gateway,offset=10)
        self.assertEqual(self.gateway.update(callback(first,data1),authenticated=True)["kind"],
                         "dry_run")
        with self.assertRaises(ValueError):
            self.gateway.update(callback(second,data2),authenticated=True)
        self.assertEqual(self.ctl.adapter.calls,1)

    def test_anonymous_and_edited_updates_rejected(self):
        button=self.register()["inline_keyboard"][0][0]["callback_data"]
        cb=callback(message(10,"Synthetic grouped notification"),button)
        cb["callback_query"]["message"]["sender_chat"]={"id":-100}
        with self.assertRaises(ValueError):
            self.gateway.update(cb,authenticated=True)
        with self.assertRaises(ValueError):
            self.gateway.update({"update_id":4,"edited_message":message(11,"edited")},
                                authenticated=True)
        self.assertEqual(self.ctl.adapter.calls,0)


if __name__=="__main__":
    unittest.main()
