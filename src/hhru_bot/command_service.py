"""One owner-controlled poller. Local snapshots only. No site client."""
from contextlib import closing
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import ssl
import stat
import time

from . import telegram_local as local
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
        except (TemporaryRead, TimeoutError, ConnectionError, http.client.IncompleteRead):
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
        require(method in READ or method == "sendMessage")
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
    require(len(users) == len(admins) and all(map(local.positive, users))
            and api("getChatMemberCount",target) == len(users)+1)
    return users


def verify(api, reg):
    allowed = audience(lambda method, body: read_retry(api, method, body),reg.chat,reg.bot_id,reg.bot_name)
    require(allowed == frozenset().union(*(r.users for r in reg.routes)))


def archive(root, reg, topic, now):
    folder = root / "dot-inbox"
    private(folder, True)
    routes = folder / "routes.json"
    path = folder / "work-transcripts.sqlite3"
    private(routes)
    private(path)
    mapping = json.loads(routes.read_bytes(), object_pairs_hook=unique)
    require(type(mapping) is dict and len(mapping) == len(reg.routes)
            and all(map(local.positive, mapping.values()))
            and set(mapping.values()) == {r.topic for r in reg.routes})
    alias, = [a for a, t in mapping.items() if t == topic]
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
    if cmd == "chats" and route.topic != reg.statistics:
        try:
            text = archive(root, reg, route.topic, now)
        except (OSError, sqlite3.Error, TypeError, ValueError, KeyError, OverflowError):
            text = "Нет доступной проверенной переписки в архиве этой темы."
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
    last = db.execute("SELECT uid FROM processed ORDER BY seq DESC LIMIT 1").fetchone()
    args = dict(timeout=timeout, limit=1)
    if last:
        args["offset"] = last[0]+1
    items = read_retry(api,"getUpdates",args)
    if not items:
        return "idle"
    require(type(items) is list and len(items)==1)
    update = items[0]
    uid = update["update_id"]
    require(local.positive(uid) and (not last or uid > last[0]))
    body = packet(update,reg,root,int(time.time()))
    if body:
        verify(api,reg)
    with db:
        db.execute("INSERT INTO processed(uid,state) VALUES(?,?)",
                   (uid,"ambiguous" if body else "ignored"))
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
