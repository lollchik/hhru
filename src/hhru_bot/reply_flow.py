"""Offline-only reply controller for one exact confirmed HH event.

No network, HH endpoint, Telegram token, persistence of text or raw identifiers.
A future trusted adapter must provide normalized authenticated Telegram updates,
verified bot receipts and fresh route evidence. All unverified routes are omitted.
"""
import re
import secrets
import sqlite3
from collections import deque
from dataclasses import dataclass, field
from threading import RLock

_EVENT = re.compile(r"[0-9a-f]{64}")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{20,32}")
_MAX_TEXT = 1000


def _positive(value):
    return type(value) is int and value > 0


def _digest(value):
    return type(value) is str and _EVENT.fullmatch(value) is not None


def _token():
    return secrets.token_urlsafe(18)


def _require(condition, code):
    if not condition:
        raise ValueError(code)


@dataclass(frozen=True)
class Policy:
    chat: int
    topics: dict
    users: frozenset
    bot: int

    def __post_init__(self):
        _require(type(self.chat) is int and self.chat < 0 and _positive(self.bot)
                 and type(self.topics) is dict and bool(self.topics)
                 and all(type(p) is str and p.strip() and _positive(t)
                         for p, t in self.topics.items())
                 and len(set(self.topics.values())) == len(self.topics)
                 and type(self.users) is frozenset and bool(self.users)
                 and all(_positive(u) and u != self.bot for u in self.users),
                 "invalid_policy")


@dataclass(frozen=True)
class Route:
    """Trusted independent evidence, not data accepted from a Telegram user.

    dialogue is a hash of the stable verified HH dialogue identity *with profile*.
    The actual destination must remain private to a future HH adapter. Verified
    profile/recipient must be checked anew at selection and dispatch.
    """
    event: str
    profile: str
    dialogue: str
    company: str
    vacancy: str
    verified: bool


@dataclass(frozen=True)
class Actor:
    """Produced only by authenticated Telegram ingress, never from chat text."""
    chat: int
    topic: int
    user: int
    authenticated: bool
    topic_private: bool
    anonymous: bool = False


@dataclass(frozen=True)
class BotReceipt:
    chat: int
    topic: int
    message: int
    sender: int
    authenticated: bool
    text: str = field(repr=False)


@dataclass(frozen=True)
class Outcome:
    status: str
    attempt: str
    dialogue: str


@dataclass
class Session:
    event: str
    actor: Actor
    source_receipt: BotReceipt
    route: Route
    expires: int
    prompt_text: str
    prompt: int | None = None
    text: str | None = field(default=None, repr=False)
    preview_text: str | None = field(default=None, repr=False)
    preview: int | None = None


@dataclass(frozen=True)
class ConfirmedJob:
    event: str
    attempt: str
    actor: Actor
    source_receipt: BotReceipt
    route: Route
    expires: int
    text: str = field(repr=False)


class OfflineAdapter:
    """Synthetic test harness only; never opens a socket or sends HH messages."""
    def __init__(self, scenario="ok"):
        _require(scenario in ("ok", "timeout", "wrong_route"), "invalid_scenario")
        self.scenario = scenario
        self.calls = 0

    def preview(self, route, text, attempt):
        self.calls += 1
        if self.scenario == "timeout":
            raise TimeoutError
        return Outcome("dry_run", attempt, route.dialogue if self.scenario == "ok" else "0"*64)


class ReplyController:
    """One response per original event in MVP; no automatic retry after reserve.

    Notification buttons are added only after the actual Telegram delivery receipt
    has been verified, e.g. editMessageReplyMarkup in a future adapter. A missing
    receipt, incomplete group, missing fresh route, or unconfirmed event gives no
    reply action. Notification order comes from the trusted sender's exact packet.
    """
    def __init__(self, db, policy, route_lookup, clock, adapter=None, *, ttl=600):
        _require(type(policy) is Policy and callable(route_lookup) and callable(clock)
                 and type(ttl) is int and 1 <= ttl <= 900, "invalid_configuration")
        self.db = db
        self.policy = Policy(policy.chat, dict(policy.topics), policy.users, policy.bot)
        self.route_lookup = route_lookup
        self.clock = clock
        self.ttl = ttl
        self.adapter = adapter or OfflineAdapter()
        _require(type(self.adapter) is OfflineAdapter, "live_adapter_disabled")
        self.lock = RLock()
        self.buttons = {}
        self.sessions = {}
        self.jobs = deque()
        db.execute("""CREATE TABLE IF NOT EXISTS work_reply_attempts(
            event TEXT PRIMARY KEY, attempt TEXT UNIQUE NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('ambiguous','dry_run')))""")
        db.commit()

    def _time(self):
        value = self.clock()
        _require(type(value) is int and value >= 0, "invalid_clock")
        return value

    def _actor(self, actor):
        _require(type(actor) is Actor and actor.authenticated is True
                 and actor.topic_private is True and actor.anonymous is False
                 and type(actor.chat) is int and actor.chat == self.policy.chat
                 and _positive(actor.topic) and actor.topic in self.policy.topics.values()
                 and _positive(actor.user) and actor.user in self.policy.users,
                 "unauthorized_actor")

    def _receipt(self, receipt, *, topic, text=None):
        _require(type(receipt) is BotReceipt and receipt.authenticated is True
                 and type(receipt.chat) is int and receipt.chat == self.policy.chat
                 and _positive(receipt.topic) and receipt.topic == topic
                 and _positive(receipt.message) and _positive(receipt.sender)
                 and receipt.sender == self.policy.bot
                 and type(receipt.text) is str and (text is None or receipt.text == text),
                 "unverified_bot_receipt")

    def _rows(self, chat, topic, message):
        return [tuple(row) for row in self.db.execute("""SELECT e.fingerprint,
            e.profile,e.company,e.vacancy,e.state,r.destination,r.topic,r.message_id
            FROM work_events e JOIN work_receipts r ON e.fingerprint=r.event
            WHERE r.destination=? AND r.topic=? AND r.message_id=?""", (chat,topic,message))]

    def _route(self, row, *, attempt=None):
        event, profile, company, vacancy, state, _, topic, _ = row
        reservation = self.db.execute("SELECT attempt,state FROM work_reply_attempts WHERE event=?", (event,)).fetchone()
        if (state != "confirmed" or self.policy.topics.get(profile) != topic
                or not _digest(event) or not company or not vacancy or
                (reservation is not None if attempt is None else
                 tuple(reservation or ()) != (attempt,"ambiguous"))):
            return None
        try:
            proof = self.route_lookup(event)
        except Exception:
            return None
        if (type(proof) is Route and proof.verified is True and _digest(proof.dialogue)
                and (proof.event,proof.profile,proof.company,proof.vacancy)
                == (event,profile,company,vacancy)
                and all(type(v) is str and 0 < len(v) <= 200 and
                        not any(ord(c)<32 or ord(c)==127 for c in v)
                        for v in (proof.profile,proof.company,proof.vacancy))):
            return proof
        return None

    def register(self, receipt, order):
        """Trusted producer provides exact notification order and verified receipt.

        Returns API-shaped markup for separate, non-live edit after receipt.
        If all entries lack independent routes, returns an empty inline keyboard.
        No user can choose an arbitrary event via callback input.
        """
        _require(type(receipt) is BotReceipt, "unverified_bot_receipt")
        self._receipt(receipt, topic=receipt.topic)
        _require(receipt.topic in self.policy.topics.values() and type(order) is tuple
                 and 1 <= len(order) <= 30 and all(_digest(e) for e in order)
                 and len(set(order)) == len(order), "invalid_group")
        with self.lock:
            rows = self._rows(receipt.chat,receipt.topic,receipt.message)
            by_id = {r[0]:r for r in rows}
            _require(len(rows) == len(order) and set(by_id) == set(order)
                     and all(r[4] == "confirmed" for r in rows)
                     and len({r[1] for r in rows}) == 1
                     and all(self.policy.topics.get(r[1]) == receipt.topic for r in rows),
                     "receipt_group_mismatch")
            self._prune()
            keyboard = []
            for n,event in enumerate(order,1):
                if self._route(by_id[event]) is None:
                    continue
                token = _token()
                _require(len(self.buttons) < 4096,"button_capacity")
                self.buttons[token] = (event, receipt, self._time()+self.ttl)
                label = "Ответить" if len(order)==1 else f"Ответить · {n:02}"
                keyboard.append([{"text":label,"callback_data":"r:"+token}])
            return {"inline_keyboard":keyboard}

    def _callback(self, data, prefix):
        _require(type(data) is str and data.startswith(prefix)
                 and len(data.encode()) <= 64 and _TOKEN.fullmatch(data[len(prefix):]),
                 "invalid_callback")
        return data[len(prefix):]

    def _prune(self):
        now = self._time()
        for k in [k for k,v in self.buttons.items() if now>=v[2]]:
            self.buttons.pop(k,None)
        for k in [k for k,v in self.sessions.items() if now>=v.expires]:
            self.sessions.pop(k,None)

    def _current(self, event, receipt, *, attempt=None):
        rows = [r for r in self._rows(receipt.chat,receipt.topic,receipt.message) if r[0]==event]
        _require(len(rows)==1,"receipt_changed")
        route = self._route(rows[0],attempt=attempt)
        _require(route is not None,"route_unverified")
        return route

    def select(self, actor, receipt, data):
        """Return ForceReply prompt; do not dispatch or accept a default text."""
        self._actor(actor)
        self._receipt(receipt, topic=actor.topic)
        token = self._callback(data,"r:")
        with self.lock:
            self._prune()
            _require(token in self.buttons,"unknown_button")
            event,original,_ = self.buttons[token]
            _require(receipt == original,"receipt_changed")
            route = self._current(event,original)
            _require(len(self.sessions) < 1024, "session_capacity")
            key = _token()
            prompt = (f"Ответ на HH · {route.profile}\n"
                      f"Работодатель: {route.company}\nВакансия: {route.vacancy}\n"
                      "Напишите точный текст ответом на это сообщение. Ничего ещё не отправлено.")
            self.sessions[key] = Session(event, actor, receipt, route,
                                         self._time()+self.ttl, prompt)
            return key, {"chat_id":actor.chat, "message_thread_id":actor.topic, "text":prompt,
                         "reply_markup":{"force_reply":True,"selective":False,
                                         "input_field_placeholder":"Введите текст ответа HR"}}

    def _session(self, key):
        session = self.sessions.get(key)
        _require(session is not None,"unknown_session")
        if self._time() >= session.expires:
            self.sessions.pop(key,None)
            raise ValueError("expired_session")
        return session

    def bind_prompt(self,key,receipt):
        """Associate exact authenticated bot send receipt, not a guessed message ID."""
        with self.lock:
            s = self._session(key)
            self._receipt(receipt,topic=s.actor.topic,text=s.prompt_text)
            _require(s.prompt is None and receipt.message != s.source_receipt.message,
                     "prompt_receipt_conflict")
            s.prompt = receipt.message

    def submit_text(self, actor, *, key, reply_to, text, edited=False, forwarded=False):
        self._actor(actor)
        with self.lock:
            s = self._session(key)
            _require(actor == s.actor and s.prompt is not None and _positive(reply_to)
                     and reply_to == s.prompt and edited is False and forwarded is False
                     and s.text is None, "invalid_text_context")
            _require(type(text) is str and 0 < len(text) <= _MAX_TEXT
                     and 0 < len(text.encode("utf-16-le"))//2 <= _MAX_TEXT
                     and bool(text.strip()) and not text.lstrip().startswith("/")
                     and all(c in "\n\t" or ord(c)>=32 and ord(c)!=127 for c in text),
                     "invalid_text")
            preview=(f"Проверка ответа на HH · {s.route.profile}\n"
                     f"Работодатель: {s.route.company}\nВакансия: {s.route.vacancy}\n\n"
                     f"Текст без изменений:\n{text}\n\n"
                     "Тестовый режим: кнопка «Ответить» поставит проверку в очередь, без отправки на HH.")
            _require(len(preview.encode("utf-16-le"))//2 <= 3500,"preview_too_long")
            s.text,s.preview_text = text,preview
            return {"chat_id":actor.chat,"message_thread_id":actor.topic,"text":preview,
                    "reply_markup":{"inline_keyboard":[[
                        {"text":"Ответить","callback_data":"c:"+key},
                        {"text":"Отмена","callback_data":"x:"+key}]]}}

    def bind_preview(self,key,receipt):
        with self.lock:
            s=self._session(key)
            _require(s.preview_text is not None and s.preview is None,"preview_missing")
            self._receipt(receipt,topic=s.actor.topic,text=s.preview_text)
            _require(receipt.message not in (s.source_receipt.message,s.prompt),"preview_receipt_conflict")
            s.preview=receipt.message

    def confirm(self,actor,receipt,data,*,defer=False):
        """Explicit authenticated confirmation of exact displayed draft, then reserve.

        Only the synthetic adapter is allowed. A lost, invalid, or ambiguous receipt
        (including process death after reserve) permanently blocks automatic replay.
        """
        self._actor(actor)
        self._receipt(receipt,topic=actor.topic)
        cancel = type(data) is str and data.startswith("x:")
        key=self._callback(data,"x:" if cancel else "c:")
        with self.lock:
            s=self._session(key)
            _require(actor==s.actor and s.text is not None and s.preview==receipt.message
                     and s.preview_text==receipt.text,"confirmation_mismatch")
            if cancel:
                self.sessions.pop(key,None)
                return "cancelled"
            _require(len(self.jobs)<128,"queue_capacity")
            original = s.source_receipt
            _require(self._current(s.event,original)==s.route,"route_changed")
            attempt = _token()
            # Persist reservation before adapter is eligible. No raw text, name,
            # profile, chat/thread IDs, or vendor receipt goes into the journal.
            try:
                self.db.execute("BEGIN IMMEDIATE")
                _require(self._current(s.event,original)==s.route,"route_changed")
                self.db.execute("INSERT INTO work_reply_attempts VALUES(?,?,'ambiguous')",
                                (s.event,attempt))
                self.db.commit()
            except (ValueError,sqlite3.Error):
                self.db.rollback()
                raise ValueError("reservation_unavailable") from None
            self.sessions.pop(key,None)
            job=ConfirmedJob(s.event,attempt,actor,original,s.route,s.expires,s.text)
            if defer:
                self.jobs.append(job)
                return "queued"
            return self._run(job,private_topic=lambda chat,topic: True)

    def process_next(self,private_topic):
        """Synthetic worker consumes one confirmed reservation, never real HH.
        Lost in-memory jobs remain ambiguous in the durable journal after restart.
        """
        _require(callable(private_topic),"invalid_acl")
        with self.lock:
            if not self.jobs:
                return None
            job=self.jobs.popleft()
            return self._run(job,private_topic)

    def _run(self,job,private_topic):
        try:
            self._actor(job.actor)
            _require(self._time()<job.expires and
                     private_topic(job.actor.chat,job.actor.topic) is True,
                     "stale_or_unauthorized_job")
            _require(self._current(job.event,job.source_receipt,attempt=job.attempt)
                     ==job.route,"route_changed")
            _require(type(self.adapter) is OfflineAdapter,"live_adapter_disabled")
            result=self.adapter.preview(job.route,job.text,job.attempt)
            if (type(result) is not Outcome or result.status!="dry_run"
                    or result.attempt!=job.attempt or result.dialogue!=job.route.dialogue):
                return "ambiguous"
            with self.db:
                updated=self.db.execute("""UPDATE work_reply_attempts SET state='dry_run'
                    WHERE event=? AND attempt=? AND state='ambiguous'""",(job.event,job.attempt))
                if updated.rowcount!=1:
                    return "ambiguous"
            return "dry_run"
        except Exception:
            return "ambiguous"


def _message_ref(msg, authenticated):
    _require(type(msg) is dict and type(msg.get("chat")) is dict
             and type(msg.get("from")) is dict and msg.get("is_topic_message") is True
             and msg["from"].get("is_bot") is True
             and not msg.get("sender_chat") and not msg.get("forward_origin")
             and msg["chat"].get("type") == "supergroup"
             and _positive(msg.get("date")), "invalid_bot_message")
    return BotReceipt(msg["chat"].get("id"),msg.get("message_thread_id"),
                      msg.get("message_id"),msg["from"].get("id"),
                      authenticated,msg.get("text"))


def _actor_from(msg,user,authenticated,private_topic):
    _require(type(msg) is dict and type(msg.get("chat")) is dict and type(user) is dict
             and msg.get("is_topic_message") is True
             and msg["chat"].get("type") == "supergroup"
             and user.get("is_bot") is False
             and not msg.get("sender_chat"),"invalid_user_update")
    chat,topic=msg["chat"].get("id"),msg.get("message_thread_id")
    _require(type(chat) is int and chat < 0 and _positive(topic)
             and callable(private_topic) and private_topic(chat,topic) is True,
             "topic_not_private")
    return Actor(chat,topic,user.get("id"),authenticated,True)


class TelegramPreview:
    """Parse authentic Bot API Update shape without polling or webhook code.

    authenticated must be supplied by a trusted private transport after verifying
    the origin (not a field of the update). private_topic must check the actual
    closed group/topic ACL from a trusted source; the title alone is not evidence.
    Only message and callback_query updates are accepted. Returned actions are
    local preview values; callers must *not* wire them to a live sender yet.
    """
    def __init__(self,controller,private_topic,*,defer=False):
        self.controller=controller
        self.private_topic=private_topic
        self.defer=defer

    def update(self,update,*,authenticated=False):
        _require(authenticated is True and type(update) is dict
                 and type(update.get("update_id")) is int and update["update_id"]>=0
                 and len(set(update)-{"update_id","callback_query","message"})==0
                 and ("callback_query" in update)!=("message" in update),"invalid_update")
        ctl=self.controller
        if "callback_query" in update:
            cb=update["callback_query"]
            _require(type(cb) is dict and type(cb.get("id")) is str and bool(cb["id"])
                     and not cb.get("inline_message_id") and not cb.get("game_short_name")
                     and type(cb.get("message")) is dict,"invalid_callback_update")
            msg=cb["message"]
            actor=_actor_from(msg,cb.get("from"),authenticated,self.private_topic)
            receipt=_message_ref(msg,authenticated)
            data=cb.get("data")
            if type(data) is str and data.startswith("r:"):
                key,packet=ctl.select(actor,receipt,data)
                return {"kind":"prompt","session":key,"packet":packet,
                        "answer_callback_query":{"callback_query_id":cb["id"]}}
            state=ctl.confirm(actor,receipt,data,defer=self.defer)
            return {"kind":state,"answer_callback_query":{"callback_query_id":cb["id"]}}
        msg=update["message"]
        actor=_actor_from(msg,msg.get("from") if type(msg) is dict else None,
                          authenticated,self.private_topic)
        ctl._actor(actor)
        _require(type(msg.get("reply_to_message")) is dict
                 and not msg.get("forward_origin") and not msg.get("is_automatic_forward")
                 and not msg.get("edit_date") and type(msg.get("text")) is str,
                 "invalid_text_update")
        receipt=_message_ref(msg["reply_to_message"],authenticated)
        ctl._receipt(receipt,topic=actor.topic)
        with ctl.lock:
            keys=[key for key,s in ctl.sessions.items() if s.actor==actor and
                  s.prompt==receipt.message and s.prompt_text==receipt.text]
            _require(len(keys)==1,"unknown_prompt")
            packet=ctl.submit_text(actor,key=keys[0],reply_to=receipt.message,text=msg["text"])
            return {"kind":"preview","session":keys[0],"packet":packet}
