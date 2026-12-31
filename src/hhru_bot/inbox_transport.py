"""One profile, category and topic per batch. No automatic dispatch."""
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo
from .inbox_format import render, notification
from .inbox_scope import ready


def dispatch(db, profile, ids, *, policy, client, now, approved=False):
    """Private adapter verifies membership and destination. Default is dry-run."""
    chat=policy["chat"]
    topics=policy["topics"]
    topic=topics[profile]
    if (type(chat) is not int or chat>=0 or type(topic) is not int or topic<=0
            or len(set(topics.values()))!=len(topics) or not 1<=len(ids)<=30):
        raise ValueError("invalid_destination")
    db.row_factory=sqlite3.Row
    def load():
        rows=[]
        for key in ids:
            row=db.execute("SELECT * FROM work_events WHERE fingerprint=? AND profile=?",
                           (key,profile)).fetchone()
            if row is None:
                raise ValueError("unknown_event")
            rows.append(row)
        return rows
    def packet(rows):
        body=dict(chat_id=chat,message_thread_id=topic,parse_mode="HTML",
                    text=notification(rows,datetime.fromtimestamp(now,ZoneInfo(policy["zone"])).strftime("%H:%M"),
                                policy.get("reviewed"),zone=policy["zone"]),
                    link_preview_options={"is_disabled":True})
        if policy.get("reply_markup"):
            from .reply_actions import markup
            if markup(rows)!=policy["reply_markup"]:
                raise ValueError("unverified_buttons")
            body["reply_markup"]=policy["reply_markup"]
        return body
    rows=load()
    if any(r["state"]!="pending" for r in rows):
        return "suppressed"
    body=packet(rows)
    if not approved:
        return "dry_run"
    if not set(ids)<=set(policy.get("approved_fields",())):
        return "blocked"
    def guard():
        if not policy.get("folder") or not policy.get("shared"):
            raise ValueError("missing_guard")
        ready(policy, profile, ids, policy["folder"], policy["shared"])
    guard()
    if client.verify(chat,topic) is not True:
        return "blocked"
    db.execute("""CREATE TABLE IF NOT EXISTS work_receipts(
        event TEXT PRIMARY KEY, destination INTEGER, topic INTEGER, attempts INTEGER,
        retry_at INTEGER, message_id INTEGER)""")
    with db:
        db.execute("BEGIN IMMEDIATE")
        guard()
        current=load()
        if any(r["state"]!="pending" for r in current) or packet(current)!=body:
            return "suppressed"
        if db.execute("SELECT 1 FROM work_receipts WHERE retry_at>?",(now,)).fetchone():
            return "backoff"
        for key in ids:
            prev=db.execute("SELECT destination,topic,message_id FROM work_receipts WHERE event=?",(key,)).fetchone()
            if prev and tuple(prev)!=(chat,topic,None):
                return "blocked"
        for key in ids:
            db.execute("UPDATE work_events SET state='ambiguous' WHERE fingerprint=?",(key,))
            db.execute("""INSERT INTO work_receipts VALUES(?,?,?,1,?,NULL)
                ON CONFLICT(event) DO UPDATE SET attempts=attempts+1,retry_at=excluded.retry_at""",
                (key,chat,topic,now+4))
    state="ambiguous"
    number=None
    delay=4
    try:
        guard()
        status,response=client.post(body)
        result=response.get("result",{})
        if (status==200 and response.get("ok") is True
                and type(result.get("message_thread_id")) is int
                and type(result.get("chat",{}).get("id")) is int
                and result.get("chat",{}).get("id")==chat and result.get("message_thread_id")==topic
                and type(result.get("message_id")) is int and result["message_id"]>0):
            number=result["message_id"]
            state="confirmed"
        elif response.get("ok") is False and response.get("error_code")==status:
            wait=response.get("parameters",{}).get("retry_after")
            if status==429 and type(wait) is int and wait>0:
                delay=max(wait,delay)
                attempts=max(db.execute("SELECT attempts FROM work_receipts WHERE event=?",(k,)).fetchone()[0] for k in ids)
                state="pending" if attempts<3 else "dlq"
            elif status in (400,401,403,404):
                state="dlq"
    except Exception:
        return "ambiguous"
    with db:
        db.executemany("UPDATE work_receipts SET retry_at=?,message_id=? WHERE event=?",
                       [(now+delay,number,k) for k in ids])
        db.executemany("UPDATE work_events SET state=? WHERE fingerprint=?",[(state,k) for k in ids])
    return state


class DirectClient:
    """No stored credentials. Callbacks belong to a separately approved local adapter."""

    def __init__(self, credential, verify_destination):
        self._credential=credential
        self._verify=verify_destination
        self._allowed=None

    def verify(self, chat, topic):
        self._allowed=None
        if self._verify(chat,topic) is not True:
            return False
        self._allowed=(chat,topic)
        return True

    def post(self, payload):
        import http.client
        import json
        import ssl
        if self._allowed!=(payload["chat_id"],payload["message_thread_id"]):
            raise ValueError("unapproved_destination")
        self._allowed=None
        connection=http.client.HTTPSConnection("api.telegram.org",timeout=15,
                                               context=ssl.create_default_context())
        try:
            connection.request("POST","/bot"+self._credential()+"/sendMessage",
                               json.dumps(payload).encode(),{"Content-Type":"application/json"})
            response=connection.getresponse()
            raw=response.read(65537)
            if len(raw)>65536:
                raise ValueError("oversized_receipt")
            return response.status,json.loads(raw)
        except Exception:
            raise RuntimeError("unconfirmed_receipt") from None
        finally:
            connection.close()
