"""Synthetic CLI, no credentials or real account access."""
import argparse
import json
import sqlite3

from .reply_flow import BotReceipt, OfflineAdapter, Policy, ReplyController, Route, TelegramPreview
from .work_discovery import schema
from .reply_ui import OfflineReplyUI, SyntheticBot

CHAT, TOPIC, BOT, USER = -100, 19, 99, 123
EVENTS = ("a"*64,"b"*64,"c"*64)


def fixture(scenario="ok", *, db=None):
    db = db or sqlite3.connect(":memory:")
    schema(db)
    # Exact schema created by inbox_transport.dispatch, without invoking transport.
    db.execute("""CREATE TABLE IF NOT EXISTS work_receipts(
        event TEXT PRIMARY KEY, destination INTEGER, topic INTEGER, attempts INTEGER,
        retry_at INTEGER, message_id INTEGER)""")
    db.executemany("INSERT OR IGNORE INTO work_events VALUES(?,?,?,?,?,?,?,?,?,?)",[
        (e,"Demo A","2026-01-01T10:00:00+00:00","2026-01-01T10:00:00+00:00",
         f"Employer {i}",f"Role {i}","Synthetic message","incoming","confirmed","direct_hh")
        for i,e in enumerate(EVENTS,1)])
    db.executemany("INSERT OR IGNORE INTO work_receipts VALUES(?,?,?,?,?,?)",[
        (e,CHAT,TOPIC,1,1000,10) for e in EVENTS])
    db.commit()
    routes={e:Route(e,"Demo A",str(i)*64,f"Employer {i}",f"Role {i}",True)
            for i,e in enumerate(EVENTS,1) if i!=3}
    now=[1000]
    ctl=ReplyController(db,Policy(CHAT,{"Demo A":TOPIC,"Demo B":20},
                                  frozenset({USER,124}),BOT),routes.get,lambda:now[0],
                        OfflineAdapter(scenario))
    gateway=TelegramPreview(ctl,lambda chat,topic:chat==CHAT and topic==TOPIC)
    return ctl,gateway,routes,now


def message(mid,text,*,user=BOT,topic=TOPIC):
    return {"message_id":mid,"date":1000,"text":text,"chat":{"id":CHAT,"type":"supergroup"},
            "message_thread_id":topic,"is_topic_message":True,
            "from":{"id":user,"is_bot":user==BOT}}


def callback(original,data,*,user=USER):
    return {"update_id":1,"callback_query":{"id":"demo-cb","from":{"id":user,"is_bot":False},
             "message":original,"data":data}}


def receipt(mid,text):
    return BotReceipt(CHAT,TOPIC,mid,BOT,True,text)


def flow(ctl,gateway,*,offset=0):
    original=message(10,"Synthetic grouped notification")
    controls=ctl.register(receipt(10,original["text"]),EVENTS)
    picked=gateway.update(callback(original,controls["inline_keyboard"][1][0]["callback_data"]),
                          authenticated=True)
    key=picked["session"]
    prompt=message(11+offset,picked["packet"]["text"])
    ctl.bind_prompt(key,receipt(11+offset,prompt["text"]))
    msg=message(12+offset,"Thanks. I am available tomorrow.",user=USER)
    msg["reply_to_message"]=prompt
    shown=gateway.update({"update_id":2,"message":msg},authenticated=True)
    preview=message(13+offset,shown["packet"]["text"])
    ctl.bind_preview(key,receipt(13+offset,preview["text"]))
    return controls,preview,shown["packet"]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]


def ui_fixture(scenario="ok", *, db=None):
    ctl,gateway,routes,now=fixture(scenario,db=db)
    bot=SyntheticBot(BOT)
    ui=OfflineReplyUI(ctl,gateway.private_topic,bot)
    return ctl,ui,routes,now


def ui_flow(ui):
    original=message(10,"Synthetic grouped notification")
    controls=ui.register(receipt(10,original["text"]),EVENTS)
    picked=ui.receive(callback(original,controls["inline_keyboard"][1][0]["callback_data"]),
                      authenticated=True)
    prompt=message(picked["receipt"].message,picked["receipt"].text)
    msg=message(12,"Thanks. I am available tomorrow.",user=USER)
    msg["reply_to_message"]=prompt
    shown=ui.receive({"update_id":2,"message":msg},authenticated=True)
    preview=message(shown["receipt"].message,shown["receipt"].text)
    cb=callback(preview,shown["packet"]["reply_markup"]["inline_keyboard"][0][0]["callback_data"])
    cb["update_id"]=3
    return controls, picked, shown, cb


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario",choices=("ok","timeout","wrong_route"),default="ok")
    args=parser.parse_args(argv)
    ctl,ui,_,_=ui_fixture(args.scenario)
    controls,prompt,shown,cb=ui_flow(ui)
    queued=ui.receive(cb,authenticated=True)
    done=ui.process_next()
    print(json.dumps({"mode":"offline","buttons":[row[0]["text"] for row in controls["inline_keyboard"]],
                      "input_placeholder":prompt["packet"]["reply_markup"]["input_field_placeholder"],
                      "preview":shown["receipt"].text,
                      "confirm_button":shown["packet"]["reply_markup"]["inline_keyboard"][0][0]["text"],
                      "queue":queued["kind"],"result":done,
                      "attempts":ctl.adapter.calls,"real_messages_sent":0},
                     ensure_ascii=False))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
