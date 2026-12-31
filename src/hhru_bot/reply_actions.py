"""Receipt-bound Telegram actions. No browser, commands, credentials or message logging."""
from contextlib import contextmanager, closing
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat

FILE = "chat-replies.sqlite3"
DIGEST = re.compile(r"[a-f0-9]{64}")
LINK = re.compile(r"https://hh[.]ru/vacancy/[1-9][0-9]{0,18}")
KINDS = {"message","hr_contact","recruiter_message","employer_question","question"}
TTL = 600
BUTTON_AGE = 7*86400


def need(ok):
    if not ok:
        raise ValueError("unverified_reply")


def private(path, directory=False):
    st = path.lstat()
    need(st.st_uid==os.getuid() and st.st_mode == ((stat.S_IFDIR | 0o700) if directory else
         (stat.S_IFREG | 0o600)) and (directory or st.st_nlink==1))


@contextmanager
def open_store(folder, *, create=False):
    """Off until explicitly provisioned. The reader never creates this database."""
    folder = Path(folder)
    path = folder / FILE
    private(folder,True)
    if create:
        path.touch(mode=0o600,exist_ok=False)
    private(path)
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=rw",uri=True,timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("PRAGMA foreign_keys=ON")
        if create:
            db.executescript("""
              CREATE TABLE targets(event TEXT PRIMARY KEY, alias TEXT NOT NULL, company TEXT NOT NULL,
                vacancy TEXT NOT NULL, dialogue TEXT NOT NULL, stamp TEXT NOT NULL, link TEXT NOT NULL,
                chat INTEGER NOT NULL, topic INTEGER NOT NULL, bot INTEGER NOT NULL, original INTEGER NOT NULL,
                created INTEGER NOT NULL, token TEXT UNIQUE NOT NULL, UNIQUE(chat,topic,original,event));
              CREATE TABLE drafts(nonce TEXT PRIMARY KEY, event TEXT REFERENCES targets(event), actor INTEGER,
                prompt INTEGER, preview INTEGER, expires INTEGER NOT NULL, body TEXT, digest TEXT);
              CREATE TABLE answers(event TEXT PRIMARY KEY REFERENCES targets(event), actor INTEGER NOT NULL,
                preview INTEGER NOT NULL, expires INTEGER NOT NULL, body TEXT, digest TEXT NOT NULL,
                state TEXT NOT NULL, feedback INTEGER NOT NULL DEFAULT 0);
            """)
        yield db


def token_for(event):
    need(DIGEST.fullmatch(event))
    return hashlib.sha256(("reply:"+event).encode()).hexdigest()[:32]


def markup(rows):
    buttons=[]
    for i,r in enumerate(rows,1):
        if r["source"]=="direct_hh" and r["kind"] in KINDS:
            label="Ответить" if len(rows)==1 else f"Ответить · {i:02}"
            buttons.append([dict(text=label,callback_data="rr:"+token_for(r["fingerprint"]))])
    return {"inline_keyboard":buttons} if buttons else None


def bind(db, row, dialogue, link, reg, topic, message, now):
    """Call only after confirming bot, destination, delivery receipt and source proof."""
    key=row["fingerprint"]
    need(row["source"]=="direct_hh" and row["kind"] in KINDS and row["state"]=="confirmed"
         and topic in {r.topic for r in reg.routes} and type(message) is int and message>0
         and DIGEST.fullmatch(dialogue) and (not link or LINK.fullmatch(link)))
    need(all(isinstance(row[k],str) and 0<len(row[k])<=250 and row[k].isprintable()
             for k in ("profile","company","vacancy")))
    db.execute("INSERT INTO targets VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(
        key,row["profile"],row["company"],row["vacancy"],dialogue,row["visible_time"],
        link,reg.chat,topic,reg.bot_id,message,now,token_for(key)))


def valid_text(s):
    return (type(s) is str and bool(s.strip()) and s.strip()==s and not s.startswith("/")
            and len(s.encode("utf-16-le"))<=2000 and all(c=="\n" or c.isprintable() for c in s))


def signed(t, actor, body):
    data=[t[k] for k in ("event","alias","company","vacancy","dialogue","stamp","link",
                           "chat","topic","bot","original")]
    return hashlib.sha256(json.dumps([data,actor,body],ensure_ascii=False).encode()).hexdigest()


def preview(t, text):
    return (f"Ответ работодателю в HH\n{t['company']} · {t['vacancy']}\n\n{text}\n\n"
            "Отправить этот текст? После подтверждения отменить отправку нельзя.")


def prompt(t):
    return (f"Ответ для {t['company']} · {t['vacancy']}\n"
            "Ответьте на это сообщение текстом до 1000 знаков. Затем проверьте и подтвердите.")


def authorized(reg, alias, t, user):
    return (t["alias"]==alias and t["chat"]==reg.chat and t["bot"]==reg.bot_id and
            any(t["topic"]==r.topic and user in r.users for r in reg.routes))


def eligible(db, token, chat, topic, original, now):
    return db.execute("""SELECT * FROM targets WHERE token=? AND chat=? AND topic=? AND original=?
        AND created BETWEEN ? AND ? AND event NOT IN (SELECT event FROM answers)""",
        (token,chat,topic,original,now-BUTTON_AGE,now)).fetchone()


def clean(db, now):
    with db:
        db.execute("DELETE FROM drafts WHERE expires<=?",(now,))
        db.execute("""UPDATE answers SET state='expired',body=NULL
                       WHERE state='queued' AND expires<=?""",(now,))
        db.execute("""UPDATE answers SET state='uncertain',body=NULL
                       WHERE state='reserved' AND expires+180<=?""",(now,))


def actor(update, reg, now):
    """Accept an original bot callback or a fresh direct reply to the bot prompt."""
    callback=update.get("callback_query")
    if callback is not None:
        need(set(update)=={"update_id","callback_query"} and not callback.get("inline_message_id"))
        msg,user=callback["message"],callback["from"]
        need(isinstance(callback["id"],str) and callback["id"] and
             re.fullmatch(r"r[rcx]:[a-f0-9]{32}", callback["data"]))
        need(msg["from"]["id"]==reg.bot_id and msg["from"]["is_bot"] is True)
    else:
        need(set(update)=={"update_id","message"})
        msg=update["message"]
        user=msg["from"]
        parent=msg["reply_to_message"]
        need(parent["from"]["id"]==reg.bot_id and parent["from"]["is_bot"] is True
             and parent["chat"]["id"]==reg.chat
             and parent.get("message_thread_id")==msg["message_thread_id"]
             and not parent.get("edit_date") and valid_text(msg["text"])
             and 0<=now-msg["date"]<=120)
    topic=msg["message_thread_id"]
    need(msg["chat"]["id"]==reg.chat and msg["chat"]["type"]=="supergroup"
         and msg["chat"]["is_forum"] is True and msg["is_topic_message"] is True
         and type(msg["message_id"]) is int and msg["message_id"]>0
         and user["is_bot"] is False and type(user["id"]) is int and type(topic) is int
         and any(r.topic==topic and user["id"] in r.users for r in reg.routes)
         and not any(k.startswith("forward") or k in ("sender_chat","via_bot","business_connection_id",
                     "external_reply","is_automatic_forward") for k in msg)
         and (callback or not msg.get("edit_date")))
    return msg,topic,user["id"],callback


def receive(db, api, reg, alias, checked, now):
    msg,topic,user,cb=checked
    def answer(text):
        api("answerCallbackQuery",dict(callback_query_id=cb["id"],text=text,show_alert=True))
    def post(text,markup):
        result=api("sendMessage",dict(chat_id=reg.chat,message_thread_id=topic,
                    text=text,reply_markup=markup,protect_content=True,
                    link_preview_options={"is_disabled":True}))
        need(result["chat"]["id"]==reg.chat and result["message_thread_id"]==topic
             and result["from"]["id"]==reg.bot_id and result["text"]==text
             and type(result["message_id"]) is int and result["message_id"]>0)
        return result["message_id"]
    clean(db,now)
    if cb:
        op,key=cb["data"].split(":")
        if op=="rr":
            t=eligible(db,key,reg.chat,topic,msg["message_id"],now)
            if not t or not authorized(reg,alias,t,user):
                answer("Ответ недоступен. Проверьте тему и статус сообщения.")
                return
            api("answerCallbackQuery",dict(callback_query_id=cb["id"]))
            number=post(prompt(t),dict(force_reply=True,input_field_placeholder="Введите ответ работодателю"))
            with db:
                db.execute("DELETE FROM drafts WHERE event=? AND actor=?",(t["event"],user))
                db.execute("INSERT INTO drafts VALUES(?,?,?,?,?,?,?,?)",
                    (secrets.token_hex(16),t["event"],user,number,None,now+TTL,None,None))
            return
        d=db.execute("SELECT * FROM drafts WHERE nonce=? AND preview=? AND actor=?",
                     (key,msg["message_id"],user)).fetchone()
    else:
        parent=msg["reply_to_message"]
        d=db.execute("SELECT * FROM drafts WHERE prompt=? AND actor=? AND preview IS NULL",
                     (parent["message_id"],user)).fetchone()
    t=db.execute("SELECT * FROM targets WHERE event=?",(d["event"],)).fetchone() if d else None
    if not t or t["topic"]!=topic or not authorized(reg,alias,t,user):
        if cb:
            answer("Черновик недоступен, истёк или принадлежит другому пользователю.")
        return
    if not cb:
        need(parent["text"]==prompt(t))
        text=msg["text"]
        keyboard={"inline_keyboard":[[dict(text="Отправить в HH",callback_data="rc:"+d["nonce"]),
                                      dict(text="Отмена",callback_data="rx:"+d["nonce"])]]}
        number=post(preview(t,text),keyboard)
        with db:
            db.execute("UPDATE drafts SET preview=?,body=?,digest=? WHERE nonce=? AND preview IS NULL",
                (number,text,signed(t,user,text),d["nonce"]))
        return
    need(d["body"] and msg["text"]==preview(t,d["body"]) and d["digest"]==signed(t,user,d["body"]))
    with db:
        if op=="rx":
            db.execute("DELETE FROM drafts WHERE nonce=?",(key,))
            status="Черновик отменён. Ничего не отправлено."
        else:
            changed=db.execute("""INSERT OR IGNORE INTO answers
                (event,actor,preview,expires,body,digest,state) VALUES(?,?,?,?,?,?,'queued')""",
                (t["event"],user,d["preview"],now+TTL,d["body"],d["digest"])).rowcount
            db.execute("DELETE FROM drafts WHERE event=?",(t["event"],))
            status=("В очереди на отправку в HH. Результат появится здесь." if changed else
                    "Этот ответ уже обрабатывается.")
    answer(status)
    edit(api,reg,topic,d["preview"],f"{t['company']} · {t['vacancy']}\n{status}")


def edit(api,reg,topic,message,text):
    result=api("editMessageText",dict(chat_id=reg.chat,message_id=message,text=text,
        reply_markup=dict(inline_keyboard=[]),link_preview_options={"is_disabled":True}))
    need(result["chat"]["id"]==reg.chat and result["message_thread_id"]==topic
         and result["from"]["id"]==reg.bot_id and result["message_id"]==message)


STATES={"sent":"Ответ подтверждён в переписке HH.",
        "expired":"Срок подтверждения истёк. Отправки не было.",
        "refused":"Ответ не отправлен. Проверьте последнее сообщение и доступность чата в HH.",
        "uncertain":"Не удалось подтвердить отправку. Проверьте HH. Автоповтора не будет."}


def report(db,api,reg,resolve,verify,now):
    clean(db,now)
    row=db.execute("""SELECT t.*,a.actor,a.preview,a.state FROM answers a JOIN targets t USING(event)
        WHERE a.state IN ('sent','expired','refused','uncertain') AND a.feedback=0 LIMIT 1""").fetchone()
    if not row:
        return
    need(authorized(reg,resolve(row["topic"]),row,row["actor"]))
    verify()
    with db:
        if not db.execute("UPDATE answers SET feedback=1 WHERE event=? AND feedback=0",(row["event"],)).rowcount:
            return
    edit(api,reg,row["topic"],row["preview"],f"{row['company']} · {row['vacancy']}\n{STATES[row['state']]}")
