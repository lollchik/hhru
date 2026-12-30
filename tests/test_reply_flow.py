import json
import unittest

from hhru_bot.reply_flow import ReplyController, Route
from hhru_bot.reply_preview import EVENTS, USER, callback, fixture, flow, message, receipt, ui_fixture, ui_flow
from hhru_bot.reply_ui import OfflineReplyUI


class ReplyTests(unittest.TestCase):
    def setUp(self):
        self.ctl,self.gateway,self.routes,self.now=fixture()

    def register(self, order=EVENTS):
        return self.ctl.register(receipt(10,"Synthetic grouped notification"),order)

    def test_group_only_verified_buttons(self):
        buttons=self.register()["inline_keyboard"]
        self.assertEqual([x[0]["text"] for x in buttons],
                         ["Ответить · 01","Ответить · 02"])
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
        self.assertEqual([x[0]["text"] for x in buttons],["Ответить · 02"])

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
            self.assertEqual([b[0]["text"] for b in buttons],["Ответить · 01"])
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
                         ["Ответить · 02"])

    def test_single_event_label_and_unknown_route(self):
        self.ctl.db.execute("UPDATE work_receipts SET message_id=11 WHERE event<>?",(EVENTS[0],))
        self.ctl.db.commit()
        self.assertEqual(self.ctl.register(receipt(10,"single"),(EVENTS[0],))["inline_keyboard"][0][0]["text"],"Ответить")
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


class NativeUIContractTests(unittest.TestCase):
    def test_button_prompt_confirm_queue_receipt(self):
        ctl,ui,_,_=ui_fixture()
        controls,prompt,shown,cb=ui_flow(ui)
        self.assertEqual([x[0]["text"] for x in controls["inline_keyboard"]],
                         ["Ответить · 01","Ответить · 02"])
        self.assertEqual(prompt["packet"]["reply_markup"]["force_reply"],True)
        self.assertEqual(prompt["packet"]["reply_markup"]["input_field_placeholder"],
                         "Введите текст ответа HR")
        self.assertEqual(shown["packet"]["reply_markup"]["inline_keyboard"][0][0]["text"],
                         "Ответить")
        self.assertIn("Employer 2",shown["receipt"].text)
        self.assertIn("Thanks. I am available tomorrow.",shown["receipt"].text)
        self.assertEqual(ctl.adapter.calls,0)
        self.assertEqual(ui.receive(cb,authenticated=True)["kind"],"queued")
        self.assertEqual(ctl.adapter.calls,0)
        self.assertEqual(len(ctl.jobs),1)
        self.assertEqual(ctl.db.execute("SELECT state FROM work_reply_attempts").fetchone()[0],
                         "ambiguous")
        self.assertEqual(ui.receive(cb,authenticated=True)["kind"],"duplicate")
        self.assertEqual(ui.process_next(),"dry_run")
        self.assertIsNone(ui.process_next())
        self.assertEqual(ctl.adapter.calls,1)
        self.assertEqual(ctl.db.execute("SELECT event,state FROM work_reply_attempts").fetchone(),
                         (EVENTS[1],"dry_run"))
        self.assertEqual([m for m,_ in ui.bot.calls],
                         ["editMessageReplyMarkup","answerCallbackQuery","sendMessage",
                          "sendMessage","answerCallbackQuery"])

    def test_wrong_actor_topic_and_expired_button_ack_no_dispatch(self):
        ctl,ui,_,now=ui_fixture()
        original=message(10,"Synthetic grouped notification")
        button=ui.register(receipt(10,original["text"]),EVENTS)["inline_keyboard"][0][0]["callback_data"]
        for i,mu in enumerate((callback(original,button,user=125),
                  callback(message(10,original["text"],topic=20),button)),1):
            mu["update_id"]=i
            self.assertEqual(ui.receive(mu,authenticated=True)["kind"],"rejected")
        now[0]+=601
        cb=callback(original,button); cb["update_id"]=3
        self.assertEqual(ui.receive(cb,authenticated=True)["kind"],"rejected")
        self.assertEqual(sum(m=="answerCallbackQuery" for m,_ in ui.bot.calls),3)
        self.assertEqual(ctl.adapter.calls,0)
        self.assertEqual(len(ctl.jobs),0)

    def test_missing_route_no_button(self):
        ctl,ui,routes,_=ui_fixture()
        routes.clear()
        self.assertEqual(ui.register(receipt(10,"Synthetic grouped notification"),EVENTS),
                         {"inline_keyboard":[]})
        self.assertEqual(ctl.adapter.calls,0)

    def test_queue_timeout_wrong_route_restart_no_replay(self):
        for scenario in ("timeout","wrong_route"):
            ctl,ui,_,_=ui_fixture(scenario)
            _,_,_,cb=ui_flow(ui)
            self.assertEqual(ui.receive(cb,authenticated=True)["kind"],"queued")
            self.assertEqual(ui.process_next(),"ambiguous")
            self.assertIsNone(ui.process_next())
            self.assertEqual(ctl.adapter.calls,1)
            ctl2,ui2,_,_=ui_fixture(db=ctl.db)
            self.assertEqual([b[0]["text"] for b in
               ui2.register(receipt(10,"Synthetic grouped notification"),EVENTS)["inline_keyboard"]],
               ["Ответить · 01"])
            self.assertEqual(ui2.receive(cb,authenticated=True)["kind"],"rejected")
            self.assertIsNone(ui2.process_next())
            self.assertEqual(ctl2.adapter.calls,0)

    def test_pending_restart_reservation_blocks_replay(self):
        ctl,ui,_,_=ui_fixture()
        _,_,_,cb=ui_flow(ui)
        self.assertEqual(ui.receive(cb,authenticated=True)["kind"],"queued")
        ctl2,ui2,_,_=ui_fixture(db=ctl.db)
        self.assertEqual(ctl2.db.execute("SELECT state FROM work_reply_attempts").fetchone()[0],
                         "ambiguous")
        self.assertIsNone(ui2.process_next())
        self.assertEqual(ui2.receive(cb,authenticated=True)["kind"],"rejected")
        self.assertNotIn("Ответить · 02",[b[0]["text"] for b in
             ui2.register(receipt(10,"Synthetic grouped notification"),EVENTS)["inline_keyboard"]])
        self.assertEqual(ctl2.adapter.calls,0)

    def test_queued_route_acl_ttl_rechecked_before_processing(self):
        for failure in ("route","acl","ttl"):
            ctl,ui,routes,now=ui_fixture()
            _,_,_,cb=ui_flow(ui)
            self.assertEqual(ui.receive(cb,authenticated=True)["kind"],"queued")
            if failure=="route":
                routes[EVENTS[1]]=Route(EVENTS[1],"Demo A","7"*64,"Employer 2","Role 2",True)
            elif failure=="acl":
                ui.private_topic=lambda chat,topic: False
            else:
                now[0]+=601
            self.assertEqual(ui.process_next(),"ambiguous")
            self.assertEqual(ctl.adapter.calls,0)

    def test_live_shell_rejected(self):
        ctl,ui,_,_=ui_fixture()
        with self.assertRaises(ValueError):
            OfflineReplyUI(ctl,ui.private_topic,object())


if __name__=="__main__":
    unittest.main()
