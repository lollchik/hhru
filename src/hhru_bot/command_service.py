"""One owner-controlled poller. Local snapshots only. No site client."""
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import socket
import ssl
import stat
import time

from . import telegram_local as local
from . import reply_actions as replies
from .profile_hub import Registry, unique

READ = ("getMe", "getWebhookInfo", "getChat", "getChatAdministrators",
        "getChatMemberCount", "getUpdates")


def require(ok):
    if not ok:
        raise ValueError("unverified")


def private(path, directory=False):
    meta = path.lstat()
    require(meta.st_uid == os.getuid() and meta.st_mode ==
            (stat.S_IFDIR | 0o700 if directory else stat.S_IFREG | 0o600)
            and (directory or meta.st_nlink == 1))


class TemporaryRead(Exception):
    pass


def read_retry(api, method, args, wait=time.sleep):
    require(method in READ)
    for delay in (2, 5, 15, 30, 60, None):
        try:
            return api(method, args)
        except ssl.SSLError:
            raise
        except (TemporaryRead, TimeoutError, ConnectionError, socket.gaierror, http.client.IncompleteRead):
            if delay is None:
                raise
            print("temporary_read_failure", flush=True)
            wait(delay)


class API:
    def __init__(self, path):
        private(path.parent, True)
        private(path)
        key = path.read_text("ascii")
        require(re.fullmatch(r"[1-9][0-9]{4,19}:[a-zA-Z0-9_-]{30,128}", key))
        self._key = key

    def __call__(self, method, body):
        require(method in READ or method in ("sendMessage","answerCallbackQuery","editMessageText"))
        conn = http.client.HTTPSConnection("api.telegram.org", timeout=45,
                                          context=ssl.create_default_context())
        try:
            conn.request("POST", "/bot"+self._key+"/"+method, json.dumps(body).encode(),
                         {"Content-Type":"application/json"})
            res = conn.getresponse()
            if res.status in (500, 502, 503, 504) and method in READ:
                raise TemporaryRead
            if res.status != 200:
                print("transport_http", method, res.status, flush=True)
                raise ValueError("telegram_response")
            raw = res.read(524289)
            require(len(raw) <= 524288)
            value = json.loads(raw, object_pairs_hook=unique)
            require(value["ok"] is True)
            return value["result"]
        finally:
            conn.close()


def audience(api, chat, bot, name):
    actor = api("getMe", {})
    require(actor["id"] == bot and actor["username"] == name and actor["is_bot"] is True
            and actor["can_read_all_group_messages"] is False)
    require(api("getWebhookInfo", {})["url"] == "")
    target = {"chat_id":chat}
    info = api("getChat",target)
    require(info["id"] == chat and info["type"] == "supergroup"
            and info["is_forum"] is True and not info.get("username")
            and not info.get("active_usernames"))
    admins = api("getChatAdministrators",target)
    require(sum(a["status"] == "creator" for a in admins) == 1)
    users = frozenset(a["user"]["id"] for a in admins if a["user"]["is_bot"] is False)
    # Telegram may include the authenticated bot itself among administrators.
    # No other bot, extra human, duplicate identity or unrecognised role is allowed.
    own = [a for a in admins if a["user"]["is_bot"] is True]
    require(len(own)<=1 and all(a["user"]["id"]==bot and a["status"]=="administrator" for a in own))
    require(all(a["status"] in ("administrator","creator") for a in admins))
    require(bot not in users and len(users)+len(own)==len(admins) and all(map(local.positive, users))
            and api("getChatMemberCount",target) == len(users)+1)
    return users


def verify(api, reg):
    allowed = audience(lambda method, body: read_retry(api, method, body),reg.chat,reg.bot_id,reg.bot_name)
    require(allowed == frozenset().union(*(r.users for r in reg.routes)))


def alias_for(root, reg, topic):
    folder = root / "dot-inbox"
    private(folder, True)
    routes = folder / "routes.json"
    private(routes)
    mapping = json.loads(routes.read_bytes(), object_pairs_hook=unique)
    require(type(mapping) is dict and len(mapping) == len(reg.routes)
            and all(map(local.positive, mapping.values()))
            and set(mapping.values()) == {r.topic for r in reg.routes})
    alias, = [a for a, t in mapping.items() if t == topic]
    return alias


def chat_status(root, reg, topic, now):
    folder, shared = root/"dot-inbox", root/"hh-daily"
    if any(os.path.lexists(shared/f) for f in ("halt","market-halt")):
        return "Сбор остановлен. Новые данные не подтверждены."
    active = False
    lock = shared/"discovery.lock"
    private(lock)
    with lock.open("rb") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            active = True
        stopped = not active and os.path.lexists(folder/"discovery.stop")
    state = ("Сбор остановлен." if stopped else
             "Выполняется проверка." if active else "Ожидание следующего прохода.")
    lines = ["HH · "+state]
    if topic != reg.statistics:
        alias = alias_for(root, reg, topic)
        path = folder/"discovery.sqlite3"
        private(path)
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            scan = db.execute("SELECT checked,visible,badged,unread FROM chat_scans WHERE profile=?",
                              (alias,)).fetchone()
            if scan:
                stamp, visible, badged, unread = scan
                require(all(type(v) is int for v in scan[1:]) and 0<=badged<=visible and unread>=badged)
                local.timestamp(stamp, now)
                when = datetime.fromisoformat(stamp)
                stale = stopped or now-when.timestamp()>900
                display = when.astimezone(ZoneInfo("Asia/Yekaterinburg")).strftime("%d.%m %H:%M")
                lines += [("STALE · " if stale else "") + "Снимок "+display+" (UTC+5)",
                          f"Проверено диалогов · {visible}",
                          f"Со значком · {badged}   Непрочитанных в них · {unread}",
                          "Частичный охват, до открытия диалогов."]
            states = dict(db.execute("""SELECT state,count(*) FROM work_events
                WHERE profile=? AND source='direct_hh' GROUP BY state""",(alias,)))
            lines += [f"Отправлено из чатов · {states.get('confirmed',0)}",
                      f"В очереди · {states.get('pending',0)}   Без квитанции · {states.get('ambiguous',0)}"]
    lines.append("Ответы работодателю отключены.")
    return "\n".join(lines)


def unread(root, reg, topic, now, page=1):
    """Only the topic's latest index. Never open a chat or reveal its preview."""
    require(topic != reg.statistics and type(page) is int and 1 <= page <= 99)
    alias = alias_for(root, reg, topic)
    path = root / "dot-inbox" / "discovery.sqlite3"
    private(path)
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        scan = db.execute("SELECT checked,badged,unread FROM chat_scans WHERE profile=?",
                          (alias,)).fetchone()
        require(scan is not None)
        stamp, badged, total = scan
        local.timestamp(stamp, now)
        rows = db.execute("""SELECT company,vacancy,unread FROM chat_index
            WHERE profile=? AND checked=? ORDER BY position LIMIT 1501""", (alias,stamp)).fetchall()
    require(type(badged) is int and type(total) is int and 0<=len(rows)<=badged<=1500
            and all(type(n) is int and 0<n<100000 for _,_,n in rows)
            and sum(n for _,_,n in rows)<=total and total>=badged)
    when = datetime.fromisoformat(stamp)
    display = when.astimezone(ZoneInfo("Asia/Yekaterinburg")).strftime("%d.%m %H:%M")
    title = ("STALE · " if now-when.timestamp()>900 else "") + f"Непрочитанные · снимок {display} (UTC+5)"
    summary = f"Чатов со значком · {badged}   Сообщений в них · {total}"
    pages = [[]]
    units = 0
    for pos,(company,job,n) in enumerate(rows,1):
        require(all(type(s) is str and 0<len(s)<=250 and s.isprintable() for s in (company,job)))
        line = f"{pos}. {company} — {job} · {n}"
        size = len((line+"\n").encode("utf-16-le"))//2
        if units+size>3500:
            pages.append([])
            units=0
        pages[-1].append(line)
        units+=size
    lines=[title,summary,"Частичный охват до открытия чатов."]
    if len(rows)<badged:
        lines.append(f"Без однозначного названия · {badged-len(rows)}")
    if page<=len(pages):
        lines.extend(pages[page-1])
        if page<len(pages) and page<99:
            lines.append(f"Далее · /unread{page+1}@{reg.bot_name}")
    else:
        lines.append("Такой страницы в текущем снимке нет.")
    return "\n".join(lines)


def archive(root, reg, topic, now):
    alias = alias_for(root, reg, topic)
    path = root / "dot-inbox" / "work-transcripts.sqlite3"
    private(path)
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        rows = db.execute("""SELECT observed_utc,company,job,visible_messages
            FROM snapshots WHERE profile=? ORDER BY observed_utc DESC LIMIT 2""",
            (alias,)).fetchall()
    require(rows and (len(rows)==1 or rows[0][0] != rows[1][0]))
    date, company, job, raw = rows[0]
    stamp = local.timestamp(date, now)
    messages = json.loads(raw, object_pairs_hook=unique)
    require(type(messages) is list and messages and all(
        type(v) is str and v.strip() and len(v)<=250 and v.isprintable()
        for v in (company, job)))
    lines = [f"Архив HH · STALE · {stamp}", "Фрагмент одной переписки · ответ отключён",
             company, job]
    roles = {"unknown":"Автор не подтверждён", "incoming":"Входящее",
             "own":"Исходящее", "system":"Системное"}
    last = -1
    for item in messages:
        pos, content = item["position"], item["text"]
        require(type(pos) is int and last < pos and type(content) is str and content.strip())
        last = pos
        clock = item["time"]
        require(clock is None or re.fullmatch(r"(?:[01]?[0-9]|2[0-3]):[0-5][0-9]", clock))
        lines.append(f"\n{roles[item['role']]} · {clock or '—'}\n{content}")
    text = "\n".join(lines)
    require(len(text.encode("utf-16-le")) <= 7800)
    return text


def packet(update, reg, root, now):
    if not isinstance(update,dict) or not isinstance(update.get("message"),dict):
        return None
    msg = update["message"]
    if msg.get("message_thread_id") == reg.statistics:
        users = frozenset.intersection(*(r.users for r in reg.routes))
        if not users:
            return None
        routes = (local.Route(reg.statistics, reg.routes[0].profile, users),)
    else:
        routes = reg.routes
    policy = local.Policy(reg.chat,reg.bot_name,routes,True,True)
    try:
        decision = local.authorize(update,policy,now)
    except (ValueError,TypeError,KeyError,AttributeError):
        return None
    if not decision:
        return None
    route, cmd = decision
    if cmd == "status":
        try:
            text = chat_status(root, reg, route.topic, now)
        except (OSError, sqlite3.Error, TypeError, ValueError, KeyError, OverflowError):
            text = "Состояние сбора пока не подтверждено."
    elif cmd.startswith("unread") and route.topic != reg.statistics:
        try:
            text = unread(root, reg, route.topic, now, int(cmd[6:] or "1"))
        except (OSError, sqlite3.Error, TypeError, ValueError, KeyError, OverflowError):
            text = "Список непрочитанных в этой теме пока не подтверждён."
    elif cmd == "chats" and route.topic != reg.statistics:
        try:
            text = archive(root, reg, route.topic, now)
        except (OSError, sqlite3.Error, TypeError, ValueError, KeyError, OverflowError):
            text = "Нет доступной проверенной переписки в архиве этой темы."
    elif cmd in ("help","draft") and route.topic!=reg.statistics and (root/"dot-inbox"/replies.FILE).exists():
        text=local.HELP.rsplit("\n",1)[0]+"\n" if cmd=="help" else ""
        text+=("Нажмите «Ответить» под входящим сообщением в своей теме. "
               "Ответьте на запрос бота текстом до 1000 знаков, проверьте адресата и текст. "
               "Только «Отправить в HH» подтверждает отправку. Черновик действует 10 минут. "
               "Результат появится на месте подтверждения.")
    elif route.topic == reg.statistics and cmd in ("stats","market","funnel","views"):
        text = "\n\n".join(r.profile+" · "+local.preview(root,r.profile,cmd,now) for r in reg.routes)
    else:
        text = local.preview(root,route.profile,cmd,now)
    require(len(text.encode("utf-16-le")) <= 7800)
    return dict(chat_id=reg.chat,message_thread_id=route.topic,text=text,protect_content=True,
                link_preview_options={"is_disabled":True})


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS processed(
                seq INTEGER PRIMARY KEY, uid INTEGER UNIQUE, state TEXT, receipt INTEGER)""")


def step(api, db, reg, root, *, timeout=25):
    folder=root/"dot-inbox"
    enabled=(folder/replies.FILE).exists()
    if enabled:
        try:
            with replies.open_store(folder) as actions:
                replies.report(actions,api,reg,lambda topic:alias_for(root,reg,topic),
                               lambda:verify(api,reg),int(time.time()))
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error,http.client.HTTPException):
            print("action_status_unconfirmed",flush=True)
    last = db.execute("SELECT uid FROM processed ORDER BY seq DESC LIMIT 1").fetchone()
    args = dict(timeout=timeout, limit=1)
    if enabled:
        args["allowed_updates"]=["message","callback_query"]
    if last:
        args["offset"] = last[0]+1
    items = read_retry(api,"getUpdates",args)
    if not items:
        return "idle"
    require(type(items) is list and len(items)==1)
    update = items[0]
    uid = update["update_id"]
    require(local.positive(uid) and (not last or uid > last[0]))
    now=int(time.time())
    body = packet(update,reg,root,now)
    actor=None
    if enabled and not body:
        try:
            actor=replies.actor(update,reg,now)
        except (ValueError,TypeError,KeyError,AttributeError):
            pass
    if body or actor:
        verify(api,reg)
    with db:
        db.execute("INSERT INTO processed(uid,state) VALUES(?,?)",
                   (uid,"ambiguous" if body or actor else "ignored"))
    if actor:
        try:
            with replies.open_store(folder) as actions:
                replies.receive(actions,api,reg,alias_for(root,reg,actor[1]),actor,int(time.time()))
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error,http.client.HTTPException):
            return "action_unconfirmed"
        with db:
            db.execute("UPDATE processed SET state='handled' WHERE uid=?",(uid,))
        return "handled"
    if not body:
        return "ignored"
    # A timeout after this reservation must never lead to a second reply.
    result = api("sendMessage",body)
    require(result["chat"]["id"]==reg.chat and result["message_thread_id"]==body["message_thread_id"]
            and local.positive(result["message_id"]) and result["from"]["id"]==reg.bot_id)
    with db:
        db.execute("UPDATE processed SET state='confirmed',receipt=? WHERE uid=?",
                   (result["message_id"],uid))
    return "confirmed"


def main():
    os.umask(0o077)
    config = Path.home()/".config"/"hh-local-commands"
    private(config,True)
    reg = Registry.read(config/"registry.json")
    root = Path(os.environ["DATA_ROOT"])
    require(root.is_absolute() and root.resolve(strict=True)==root)
    api = API(Path.home()/".config"/"hh-report"/"token")
    with (config/"worker.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        verify(api,reg)
        journal = config/"commands.sqlite3"
        journal.touch(mode=0o600,exist_ok=True)
        private(journal)
        with closing(sqlite3.connect(journal)) as db:
            setup(db)
            print("verified_command_listener",flush=True)
            while True:
                result = step(api,db,reg,root)
                if result!="idle":
                    print(result,flush=True)


if __name__=="__main__":
    try:
        main()
    except Exception:
        raise SystemExit("command_listener_stopped") from None
