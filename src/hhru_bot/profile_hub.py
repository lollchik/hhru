"""Profile registry and offline orchestration. No polling, browser or network client."""
import argparse
from dataclasses import dataclass, replace
from datetime import datetime
import hashlib
import html
import sqlite3
import json
import os
from pathlib import Path
import re
import stat
import time
from zoneinfo import ZoneInfo

from . import daily_tables, incident_check, reply_flow, telegram_local as local
from .inbox_format import category, notification
from .inbox_scope import source_guard
from .inbox_transport import dispatch
from .work_discovery import schema

ZONE = "Asia/Yekaterinburg"


def require(condition):
    if not condition:
        raise ValueError("unverified_input")


def unique(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result))
    return result


@dataclass(frozen=True)
class Registry:
    chat: int
    bot_id: int
    bot_name: str
    statistics: int
    routes: tuple

    def __post_init__(self):
        require(type(self.chat) is int and self.chat < 0 and local.positive(self.bot_id)
                and local.positive(self.statistics) and type(self.routes) is tuple and self.routes
                and re.fullmatch("[a-zA-Z0-9_]{2,29}[Bb][Oo][Tt]", self.bot_name))
        topics = {self.statistics}
        profiles = set()
        for r in self.routes:
            require(type(r) is local.Route and local.positive(r.topic) and r.topic not in topics
                    and re.fullmatch("P[1-9][0-9]{0,5}", r.profile) and r.profile not in profiles
                    and type(r.users) is frozenset and r.users and self.bot_id not in r.users
                    and all(map(local.positive, r.users)))
            profiles.add(r.profile)
            topics.add(r.topic)

    @classmethod
    def read(cls, path):
        info = path.lstat()
        require(info.st_mode == stat.S_IFREG | 0o600 and info.st_uid == os.getuid()
                and info.st_nlink == 1 and info.st_size <= 65536)
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
        routes = []
        for item in data.pop("profiles"):
            users = item.pop("users")
            require(type(users) is list and all(map(local.positive, users))
                    and len(users) == len(set(users)))
            routes.append(local.Route(users=frozenset(users), **item))
        return cls(routes=tuple(routes), **data)


@dataclass(frozen=True)
class Event:
    profile: str
    fingerprint: str
    kind: str
    source: str
    observed: int
    occurred: int
    company: str
    vacancy: str
    reviewed: dict
    verified_new: bool = False


@dataclass(frozen=True)
class Snapshot:
    profile: str
    observed: int
    counts: tuple
    complete: bool
    verified: bool


def clock(epoch):
    require(local.positive(epoch))
    return datetime.fromtimestamp(epoch, ZoneInfo(ZONE))


def daily_body(routes, samples, now):
    require(set(samples) == {r.profile for r in routes})
    rows = []
    for route in routes:
        item = samples[route.profile]
        require(type(item) is Snapshot and item.profile == route.profile
                and item.complete is True and item.verified is True
                and local.positive(item.observed) and 0 <= now-item.observed <= 900
                and clock(item.observed).date() == clock(now).date()
                and type(item.counts) is tuple and len(item.counts) == 4
                and all(type(n) is int and 0 <= n <= 999999999 for n in item.counts)
                and all(n <= item.counts[0] for n in item.counts[1:]))
        rows.append([route.profile, clock(item.observed).strftime("%H:%M"), *item.counts])
    return "<h1>Данные с аккаунтов HH</h1>" + daily_tables.table(
        clock(now).strftime("Снимок %d.%m.%Y · %H:%M"),
        ["Профиль", "Время", "Всего", "Ожидание", "Отказ", "Собеседование"], rows)


def offline_db(directory):
    """Dedicated private journal. Never accept a path to the live event database."""
    info = directory.lstat()
    require(directory.resolve(strict=True) == directory and info.st_mode == stat.S_IFDIR | 0o700
            and info.st_uid == os.getuid())
    path = directory / "hub-offline.sqlite3"
    try:
        path.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        pass
    meta = path.lstat()
    require(meta.st_mode == stat.S_IFREG | 0o600 and meta.st_nlink == 1
            and meta.st_uid == os.getuid())
    db = sqlite3.connect(path.as_uri()+"?mode=rw", uri=True)
    try:
        if meta.st_size:
            require(db.execute("PRAGMA application_id").fetchone()[0] == 0x48485542)
        else:
            db.execute("PRAGMA application_id=1212699970")
        return db
    except Exception:
        db.close()
        raise


class OfflinePort:
    """Consume only previously supplied receipts, with no socket or bot client."""
    def __init__(self, receipts):
        self.items = iter(receipts)
        self.packets = []
        self.last = None

    def bind(self, hub, topic):
        self.bot_id = hub.registry.bot_id
        self.destination = (hub.registry.chat, topic)
        self.guard = hub.guard
        self.db = hub.db

    def verify(self, chat, topic):
        self.guard(topic)
        return self.destination == (chat, topic)

    def send(self, packet):
        require(self.verify(packet["chat_id"], packet["message_thread_id"]))
        self.packets.append(packet)
        receipt = next(self.items)
        require(type(receipt) is reply_flow.BotReceipt and receipt.authenticated is True
                and type(receipt.chat) is int and local.positive(receipt.topic)
                and local.positive(receipt.message) and receipt.sender == self.bot_id)
        if "text" in packet:
            require(receipt.text == html.unescape(packet["text"].replace("<b>", "").replace("</b>", "")))
        else:
            require(receipt.text == packet["rich_message"]["html"])
        require(receipt.chat == packet["chat_id"] and receipt.topic == packet["message_thread_id"])
        with self.db:
            self.db.execute("INSERT INTO hub_receipts VALUES(?,?)", (receipt.chat, receipt.message))
        self.last = receipt
        return dict(chat={"id":receipt.chat}, message_thread_id=receipt.topic,
                    message_id=receipt.message)

    def post(self, packet):
        return 200, dict(ok=True, result=self.send(packet))


class Hub:
    """One local worker. Only already authorized evidence and an offline receipt port."""
    def __init__(self, registry, db, root, now, audience, clearance, lookup):
        self.registry, self.db, self.root, self.now = registry, db, root, now
        self.audience, self.clearance = audience, clearance
        self.routes = {r.profile: r for r in registry.routes}
        self.topics = {r.profile: r.topic for r in registry.routes}
        self.shared, self.folder = root / "hh-daily", root / "dot-inbox"
        require(not db.in_transaction and db.isolation_level is not None)
        require(not db.execute("PRAGMA database_list").fetchone()[2] or
                db.execute("PRAGMA application_id").fetchone()[0] == 0x48485542)
        schema(db)
        db.execute("CREATE TABLE IF NOT EXISTS hub_receipts(chat INTEGER, message INTEGER, "
                   "PRIMARY KEY(chat,message))")
        db.execute("CREATE TABLE IF NOT EXISTS hub_slots(slot INTEGER PRIMARY KEY)")
        db.execute("CREATE TABLE IF NOT EXISTS hub_bindings(event TEXT PRIMARY KEY, digest TEXT)")
        db.execute("""CREATE TABLE IF NOT EXISTS work_receipts(
            event TEXT PRIMARY KEY, destination INTEGER, topic INTEGER, attempts INTEGER,
            retry_at INTEGER, message_id INTEGER)""")
        self.controllers = {}
        self.waiting = {}
        for r in registry.routes:
            policy = reply_flow.Policy(registry.chat, {r.profile:r.topic}, r.users, registry.bot_id)
            self.controllers[r.topic] = reply_flow.ReplyController(db, policy, lookup, now)

    def private(self, chat, topic):
        return (type(chat) is int and chat == self.registry.chat and local.positive(topic)
                and topic in self.controllers
                and self.audience(chat, topic) is True)

    def guard(self, topic):
        source_guard(self.folder, self.shared)
        require(self.audience(self.registry.chat, topic) is True)
        source_guard(self.folder, self.shared)

    def command(self, update, *, authenticated=False):
        reg = self.registry
        if authenticated is not True:
            return
        try:
            msg = update["message"]
            if not self.private(msg["chat"]["id"], msg["message_thread_id"]):
                return
        except (KeyError, TypeError):
            return
        policy = local.Policy(reg.chat, reg.bot_name, reg.routes, True, True)
        result = local.handle(update, policy, self.root, now=self.now(), authenticated=authenticated)
        if result and self.private(result["chat_id"], result["message_thread_id"]):
            return result

    def reply(self, topic, update, *, authenticated=False):
        require(local.positive(topic) and topic in self.controllers)
        self.guard(topic)
        ctl = self.controllers[topic]
        return reply_flow.TelegramPreview(ctl, self.private, defer=True).update(
            update, authenticated=authenticated)

    def next_reply(self, topic):
        require(local.positive(topic) and topic in self.controllers)
        self.guard(topic)
        return self.controllers[topic].process_next(self.private)

    def queue(self, event, now):
        require(type(event) is Event and event.verified_new is True
                and event.profile in self.routes and re.fullmatch("[0-9a-f]{64}", event.fingerprint)
                and local.positive(event.observed) and local.positive(event.occurred)
                and event.occurred <= event.observed <= now and now-event.occurred <= 300)
        require(type(event.reviewed) is dict and all(
            type(s) is str and 0 < len(s.strip()) <= 160 for s in (event.company, event.vacancy)))
        key = event.fingerprint
        row = dict(profile=event.profile, fingerprint=key, source=event.source, kind=event.kind,
                   visible_time=clock(event.occurred).isoformat(), state="pending", excerpt="",
                   company=event.company, vacancy=event.vacancy)
        body = notification([row], "00:00", {key:event.reviewed}, zone=ZONE)
        binding = hashlib.sha256(json.dumps([event.profile, self.registry.chat,
            self.topics[event.profile], event.kind, event.source, event.occurred, body]).encode()).hexdigest()
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            old = self.db.execute("SELECT digest FROM hub_bindings WHERE event=?", (key,)).fetchone()
            if old:
                require(old[0] == binding)
                pending = self.db.execute("SELECT state FROM work_events WHERE fingerprint=?",
                                          (key,)).fetchone()
                return bool(pending and pending[0] == "pending" and
                            not self.db.execute("SELECT 1 FROM work_receipts WHERE event=?",
                                                (key,)).fetchone())
            self.db.execute("INSERT INTO hub_bindings VALUES(?,?)", (key, binding))
            self.db.execute("INSERT INTO work_events VALUES(?,?,?,?,?,?,?,?,?,?)",
                (key,event.profile,clock(event.observed).isoformat(),row["visible_time"],
                 event.company,event.vacancy,"",event.kind,"pending",event.source))
        return True

    def messages(self, source, port):
        """One batch per five-minute UTC slot. Never fetch untrusted updates."""
        require(type(port) is OfflinePort)
        now = self.now()
        source_guard(self.folder, self.shared)
        if source is None:
            return "source_unavailable"
        with self.db:
            if not self.db.execute("INSERT OR IGNORE INTO hub_slots VALUES(?)", (now//300,)).rowcount:
                return "skipped"
        results = []
        for profile, topic in self.topics.items():
            self.guard(topic)
            batch = source(profile)
            require(type(batch) is tuple and len(batch) <= 30)
            require(all(type(e) is Event and e.profile == profile for e in batch))
            require(len({e.fingerprint for e in batch}) == len(batch))
            for event in batch:
                self.guard(topic)
                event = replace(event, reviewed=dict(event.reviewed))
                if not self.queue(event, now):
                    results.append(("duplicate", None))
                    continue
                group = (profile, category(event.kind))
                self.waiting.setdefault(group, {})[event.fingerprint] = event
        return results + self.drain(port)

    def drain(self, port):
        """One worker can call this between slots. Never retry an attempted delivery."""
        require(type(port) is OfflinePort)
        results = []
        for (profile, kind), group in list(self.waiting.items()):
            topic = self.topics[profile]
            self.guard(topic)
            now = self.now()
            for key, event in list(group.items()):
                if not 0 <= now-event.occurred <= 300:
                    del group[key]
                    results.append(("expired", None))
            if not group:
                del self.waiting[profile, kind]
                continue
            keys = list(group)
            reviewed = {key:group[key].reviewed for key in keys}
            policy = dict(chat=self.registry.chat, topics=self.topics, zone=ZONE,
                          folder=self.folder, shared=self.shared, clearance=self.clearance,
                          reviewed=reviewed, approved_fields=set(keys))
            port.bind(self, topic)
            state = dispatch(self.db, profile, keys, policy=policy,
                             client=port, now=now, approved=True)
            controls = None
            if state == "backoff":
                results.append((state, None))
                break
            del self.waiting[profile, kind]
            if state == "confirmed" and kind in ("incoming", "hr_contact"):
                self.guard(topic)
                receipt = port.last
                require((receipt.chat, receipt.topic) == (self.registry.chat, topic))
                controls = self.controllers[topic].register(receipt, tuple(keys))
            results.append((state, controls))
        return results

    def tick(self, source, samples, port):
        """One external clock pulse. Daily and discovery each own a separate slot."""
        stamp = clock(self.now())
        result = {}
        if (stamp.hour, stamp.minute) == (19, 50):
            try:
                result["daily"] = self.daily(samples, port)
            except ValueError:
                result["daily"] = "blocked_or_incomplete"
        if stamp.minute % 5 == 0:
            try:
                result["messages"] = self.messages(source, port)
            except ValueError:
                result["messages"] = "blocked_or_unverified"
        elif self.waiting:
            try:
                result["messages"] = self.drain(port)
            except ValueError:
                result["messages"] = "blocked_or_unverified"
        return result

    def daily(self, samples, port):
        require(type(port) is OfflinePort)
        now = self.now()
        stamp = clock(now)
        if (stamp.hour, stamp.minute) != (19, 50):
            return "outside_slot"
        topic = self.registry.statistics
        self.guard(topic)
        port.bind(self, topic)
        body = daily_body(self.registry.routes, samples, now)
        return daily_tables.deliver_once(self.db, stamp.date(), (self.registry.chat,topic), body, port)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--registry", type=Path)
    parser.add_argument("--profile")
    parser.add_argument("command", choices=local.COMMANDS)
    args = parser.parse_args()
    try:
        config = Registry.read(args.registry) if args.registry else None
        if args.command == "status":
            result = incident_check.diagnose(args.data_root)
            result.update(profiles=len(config.routes) if config else 0,
                          mode="offline", source="unavailable", telegram=False, replies=False,
                          interval_minutes=5, daily="19:50 UTC+05")
            print(json.dumps(result, ensure_ascii=False))
            return
        require(config and args.profile in {r.profile for r in config.routes})
        print(local.preview(args.data_root, args.profile, args.command, int(time.time())))
    except (ValueError, KeyError, TypeError, AttributeError, OSError, RuntimeError):
        parser.exit(2, "configuration_or_profile_invalid\n")


if __name__ == "__main__":
    main()
