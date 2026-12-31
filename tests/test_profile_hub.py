import html
import json
import os
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from hhru_bot import profile_hub as h
from hhru_bot.inbox_scope import Clearance, Scope
from hhru_bot.inbox_contact import ContactProof
from hhru_bot.reply_flow import BotReceipt, Route


class Integration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for sub in ("hh-daily", "dot-inbox"):
            (self.root/sub).mkdir(mode=0o700)
        self.config = self.root/"registry.json"
        self.config.touch(mode=0o600)
        self.raw = dict(chat=-900, bot_id=90, bot_name="DemoBot", statistics=80,
                        profiles=[dict(profile=f"P{i}", topic=i+10, users=[200+i])
                                  for i in range(1, 5)])
        self.config.write_text(json.dumps(self.raw))
        self.reg = h.Registry.read(self.config)
        self.now = int(datetime.fromisoformat("2001-02-03T19:50:00+05:00").timestamp())
        self.db = h.offline_db(self.root)
        self.addCleanup(self.db.close)
        self.routes = {}
        self.hub = self.build(self.db)
        self.items = {p:h.Snapshot(p,self.now,(10,6,3,1),True,True) for p in self.hub.routes}
        self.event = h.Event("P4","a"*64,"message","direct_hh",self.now,self.now,
                             "Demo","Role",dict(incoming_verified=True,summary="Question?"),True)
        self.routes["a"*64] = Route("a"*64,"P4","b"*64,"Demo","Role",True)

    def build(self, db):
        def clearance(p, ids):
            return Clearance(Scope.CLEAR,p,ids,-900,int(p[1:])+10,True,False,True,True)
        return h.Hub(self.reg,db,self.root,lambda:self.now,lambda c,t:c==-900 and t in (11,12,13,14,80),
                     clearance,self.routes.get)

    def source(self, p):
        return (self.event,) if p == "P4" else ()

    def receipt(self, mid=1, text=None, topic=14):
        if text is None:
            e = self.event
            row = dict(profile=e.profile,fingerprint=e.fingerprint,source=e.source,kind=e.kind,
                       company=e.company,vacancy=e.vacancy,visible_time=h.clock(e.occurred).isoformat(),
                       state="pending",excerpt="")
            body = h.notification([row],"00:00",{e.fingerprint:e.reviewed},zone=h.ZONE)
            text = html.unescape(body.replace("<b>","").replace("</b>",""))
        return BotReceipt(-900,topic,mid,90,True,text)

    def msg(self, mid, text, actor=90):
        return {"message_id":mid,"date":self.now,"text":text,"chat":{"id":-900,"type":"supergroup",
                "is_forum":True},"message_thread_id":14,"is_topic_message":True,
                "from":{"id":actor,"is_bot":actor==90}}

    def callback(self, original, data, actor=204):
        return dict(update_id=original["message_id"],callback_query={"id":"demo","message":original,
                    "data":data,"from":{"id":actor,"is_bot":False}})

    def test_schedule_and_restart(self):
        daily = h.daily_body(self.reg.routes,self.items,self.now)
        self.assertIn("<td>P4</td>",daily)
        port = h.OfflinePort([self.receipt(10,daily,80),self.receipt()])
        result = self.hub.tick(self.source,self.items,port)
        self.assertEqual(result["daily"],"confirmed")
        self.assertEqual(result["messages"][0][0],"confirmed")
        self.assertEqual([p["message_thread_id"] for p in port.packets],[80,14])
        self.assertEqual(self.hub.tick(self.source,self.items,port),
                         {"daily":"suppressed","messages":"skipped"})
        self.db.close()
        db = h.offline_db(self.root)
        self.addCleanup(db.close)
        hub = self.build(db)
        self.now += 300
        self.assertEqual(hub.tick(self.source,None,port),{"messages":[("duplicate",None)]})
        self.assertEqual(len(port.packets),2)

    def test_reply(self):
        receipt = self.receipt()
        controls = self.hub.messages(self.source,h.OfflinePort([receipt]))[0][1]
        data = controls["inline_keyboard"][0][0]["callback_data"]
        original = self.msg(1,receipt.text)
        with self.assertRaises(ValueError):
            self.hub.reply(14,self.callback(original,data,203),authenticated=True)
        picked = self.hub.reply(14,self.callback(original,data),authenticated=True)
        key = picked["session"]
        prompt = picked["packet"]["text"]
        ctl = self.hub.controllers[14]
        ctl.bind_prompt(key,self.receipt(2,prompt))
        msg = self.msg(3,"Confirmed text",204)
        msg["reply_to_message"] = self.msg(2,prompt)
        shown = self.hub.reply(14,dict(update_id=3,message=msg),authenticated=True)["packet"]
        self.assertIn("Confirmed text",shown["text"])
        self.assertEqual(ctl.adapter.calls,0)
        ctl.bind_preview(key,self.receipt(4,shown["text"]))
        data = shown["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        cb = self.callback(self.msg(4,shown["text"]),data)
        self.assertEqual(self.hub.reply(14,cb,authenticated=True)["kind"],"queued")
        self.assertEqual(self.hub.next_reply(14),"dry_run")
        with self.assertRaises(ValueError):
            self.hub.reply(14,cb,authenticated=True)
        self.assertEqual(ctl.adapter.calls,1)
        self.assertNotIn("Confirmed text","".join(self.db.iterdump()))

    def test_contact_and_wrong_route(self):
        proof = ContactProof("P4","a"*64,"direct_hh","hr_contact",h.clock(self.now).isoformat(),
                             "email","jobs@example.invalid",None,True,True,True,False,True)
        self.event = replace(self.event,kind="hr_contact",reviewed=dict(
            contact=proof.address,contact_proof=proof))
        self.routes["a"*64] = replace(self.routes["a"*64],profile="P3")
        port = h.OfflinePort([self.receipt()])
        self.assertEqual(self.hub.messages(self.source,port)[0][1]["inline_keyboard"],[])
        self.assertIn("❗",port.packets[0]["text"])

    def test_partial_or_stale(self):
        port = h.OfflinePort([])
        for change in (dict(complete=False),dict(observed=self.now-901),dict(verified=False),
                       dict(profile="P3"),dict(counts=(10,None,3,1))):
            with self.assertRaises(ValueError):
                self.hub.daily(dict(self.items,P4=replace(self.items["P4"],**change)),port)
        self.items.pop("P2")
        self.assertEqual(self.hub.tick(None,self.items,port)["daily"],"blocked_or_incomplete")
        self.assertFalse(port.packets)

    def test_wrong_receipt(self):
        port = h.OfflinePort([self.receipt(topic=13)])
        self.assertEqual(self.hub.messages(self.source,port),[("ambiguous",None)])
        self.now += 300
        self.assertEqual(self.hub.messages(self.source,port),[("duplicate",None)])
        self.assertEqual(len(port.packets),1)

    def test_guard(self):
        (self.root/"hh-daily"/"market-halt").touch(mode=0o600)
        port = h.OfflinePort([])
        result = self.hub.tick(lambda p:self.fail(),self.items,port)
        self.assertTrue(all(v.startswith("blocked") for v in result.values()))
        self.assertFalse(port.packets)

    def test_registry(self):
        self.assertEqual(len(replace(self.reg,routes=self.reg.routes[:3]).routes),3)
        for changes in (dict(statistics=14),dict(routes=self.reg.routes*2)):
            with self.assertRaises(ValueError):
                replace(self.reg,**changes)
        self.config.chmod(0o644)
        with self.assertRaises(ValueError):
            h.Registry.read(self.config)

    def test_acl_and_commands(self):
        for command in h.local.COMMANDS:
            msg = self.msg(1,"/"+command,204)
            msg["entities"] = [dict(type="bot_command",offset=0,length=len(msg["text"]))]
            update = dict(update_id=1,message=msg)
            self.assertIsNone(self.hub.command(update))
            result = self.hub.command(update,authenticated=True)
            self.assertEqual(result["message_thread_id"],14)
            msg["message_thread_id"] = 13
            self.assertIsNone(self.hub.command(update,authenticated=True))
            msg["message_thread_id"] = 14
            msg["text"] += " ; echo"
            self.assertIsNone(self.hub.command(update,authenticated=True))

    def test_cli(self):
        env = dict(os.environ,PYTHONPATH=str(Path(__file__).resolve().parents[1]/"src"))
        cmd = [sys.executable,"-B","-m","hhru_bot.profile_hub","--data-root",str(self.root),
               "--registry",str(self.config),"--profile","P4"]
        result = subprocess.run(cmd+["status"],env=env,check=True,capture_output=True,text=True)
        status = json.loads(result.stdout)
        self.assertEqual(status["profiles"],4)
        self.assertEqual(status["source"],"unavailable")
        self.assertFalse(status["telegram"])

    def test_four_profile_backoff(self):
        events = {p:replace(self.event,profile=p,fingerprint=str(i)*64)
                  for i,p in enumerate(self.hub.routes,1)}
        port = h.OfflinePort([self.receipt(i,topic=i+10) for i in range(1,5)])
        self.hub.messages(lambda p:(events[p],),port)
        self.assertEqual(len(port.packets),1)
        for i in range(3):
            self.now += 4
            self.hub.drain(port)
        self.assertEqual([p["message_thread_id"] for p in port.packets],[11,12,13,14])
        self.assertFalse(self.hub.waiting)

    def test_grouped(self):
        other = replace(self.event,fingerprint="c"*64,vacancy="Second")
        self.routes[other.fingerprint] = Route(other.fingerprint,"P4","d"*64,"Demo","Second",True)
        rows = [dict(profile=e.profile, fingerprint=e.fingerprint, kind=e.kind, company=e.company,
                     vacancy=e.vacancy, visible_time=h.clock(e.occurred).isoformat(),
                     source=e.source, state="pending") for e in (self.event,other)]
        body = h.notification(rows,"19:50",{e.fingerprint:e.reviewed for e in (self.event,other)},
                              zone=h.ZONE)
        text = html.unescape(body.replace("<b>","").replace("</b>",""))
        port = h.OfflinePort([self.receipt(text=text)])
        source = lambda p:(self.event,other) if p=="P4" else ()
        controls = self.hub.messages(source,port)[0][1]
        self.assertEqual(len(port.packets),1)
        self.assertEqual(len(controls["inline_keyboard"]),2)

    def test_stale_local_aggregate(self):
        path = self.root/"hh-daily"/"observations.sqlite3"
        path.touch(mode=0o600)
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        db.execute("""CREATE TABLE observation(profile, observed_utc, source, coverage,
                                               total, waiting, rejected, interviews)""")
        db.execute("INSERT INTO observation VALUES(?,?,?,?,?,?,?,?)",
                   ("P4","2000-12-01T10:00:00Z","hhru/negotiations","visible_tab_counters",8,5,3,None))
        db.commit()
        self.assertIn("STALE",h.local.preview(self.root,"P4","stats",self.now))
        self.assertIn("37.5%",h.local.preview(self.root,"P4","funnel",self.now))
        self.assertIn("Нет подтверждённых",h.local.preview(self.root,"P1","stats",self.now))

    def test_unavailable_source_and_no_acl(self):
        port = h.OfflinePort([])
        self.assertEqual(self.hub.messages(None,port),"source_unavailable")
        self.hub.audience = lambda c,t: False
        with self.assertRaises(ValueError):
            self.hub.messages(self.source,port)
        self.assertFalse(port.packets)

    def test_unverified_direction(self):
        self.event = replace(self.event,reviewed=dict(summary="Question?"))
        port = h.OfflinePort([])
        with self.assertRaises(ValueError):
            self.hub.messages(self.source,port)
        self.assertFalse(port.packets)

    def test_off_slot(self):
        self.now += 60
        self.assertEqual(self.hub.tick(self.source,self.items,h.OfflinePort([])),{})

    def test_three_then_four(self):
        full = self.reg
        self.reg = replace(self.reg,routes=self.reg.routes[:3])
        previous = self.build(self.db)
        port = h.OfflinePort([])
        self.assertEqual(previous.messages(self.source,port),[])
        self.now += 300
        self.reg = full
        added = self.build(self.db)
        self.assertEqual(added.messages(self.source,h.OfflinePort([self.receipt()]))[0][0],"confirmed")
        self.assertEqual(len(added.controllers),4)

    def test_no_route_no_button(self):
        self.routes.clear()
        result = self.hub.messages(self.source,h.OfflinePort([self.receipt()]))
        self.assertEqual(result,[("confirmed",dict(inline_keyboard=[]))])

    def test_contact_button(self):
        proof = ContactProof("P4","a"*64,"direct_hh","hr_contact",h.clock(self.now).isoformat(),
                             "email","jobs@example.invalid",None,True,True,True,False,True)
        self.event = replace(self.event,kind="hr_contact",reviewed=dict(
            contact=proof.address,contact_proof=proof))
        port = h.OfflinePort([self.receipt()])
        controls = self.hub.messages(self.source,port)[0][1]
        self.assertEqual(controls["inline_keyboard"][0][0]["text"],"Ответить")

    def test_incomplete_receipt_no_retry(self):
        port = h.OfflinePort([])
        self.assertEqual(self.hub.messages(self.source,port),[("ambiguous",None)])
        self.now += 300
        self.assertEqual(self.hub.messages(self.source,port),[("duplicate",None)])
        self.assertEqual(len(port.packets),1)

    def test_existing_chat_without_application_change(self):
        from hhru_bot.chat_events import Window,Message,delta
        old=Window("P4","P4","thread","Demo","Role",self.now-90,
                   (Message("m1","incoming",self.now-1000,"Previous"),),True)
        messages=old.messages+(Message("m2","own",self.now-80,"Answer"),
                               Message("m3","system",self.now-60,"Notice"),
                               Message("m4","incoming",self.now-30,"Text"*150))
        new=replace(old,messages=messages,observed=self.now)
        self.assertEqual(delta("P4",None,new,self.now),())
        self.event,=delta("P4",old,new,self.now)
        self.assertEqual(self.event.reviewed["summary"],"Text"*150)
        port=h.OfflinePort([self.receipt()])
        self.assertEqual(self.hub.messages(self.source,port)[0][0],"confirmed")
        self.assertEqual(port.packets[0]["message_thread_id"],14)
        self.assertEqual(delta("P4",new,replace(new,observed=self.now+1),self.now+1),())
        for change in (dict(verified=False),dict(verified_owner="P1"),dict(dialogue="other"),
                       dict(messages=messages[1:]),dict(messages=messages+(messages[-1],)),
                       dict(messages=messages[:-1]+(replace(messages[-1],direction="unknown"),))):
            with self.assertRaises(ValueError):
                delta("P4",old,replace(new,**change),self.now)
