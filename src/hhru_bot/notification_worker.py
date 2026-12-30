"""One bounded delivery pass for a post-cutover, exclusive local queue."""
from contextlib import closing, ExitStack
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import time

from .command_service import API, Registry, private, require, unique, verify
from .inbox_scope import Clearance, Scope, source_guard, collection_skip
from .inbox_transport import dispatch
from .direct_events import reviewed
from .work_discovery import digest, classify


def timestamp(text):
    value = datetime.fromisoformat(text)
    require(value.tzinfo == timezone.utc)
    return value.timestamp()


def candidate(db, row, cycle, cutoff, now):
    if (row["kind"] not in ("invitation", "rejection") or row["source"] != "visible_chat_list"
            or row["state"] != "pending" or not row["company"] or not row["vacancy"]
            or classify(dict(preview=row["excerpt"], discard=row["kind"]=="rejection")) != row["kind"]):
        return False
    profile, scanned = row["profile"], row["observed_utc"]
    observed, event = timestamp(scanned), timestamp(row["visible_time"])
    if not (cutoff < event <= observed <= now and now-event <= 900
            and timestamp(cycle["start"]) <= observed < timestamp(cycle["end"])+1
            and timestamp(cycle["end"]) <= now and cycle["per_profile"][profile]["pending"] > 0):
        return False
    keys = db.execute("""SELECT f.scope,f.day,f.clock,f.body FROM fingerprints f
        JOIN previous_visible v ON v.profile=f.profile AND v.scope=f.scope AND v.body=f.body
        JOIN discovery_windows w ON w.profile=v.profile AND w.scanned=v.checked
        JOIN windows a ON a.profile=w.profile AND a.checked=w.scanned
        WHERE f.profile=? AND v.checked=? AND w.previous_checked IS NOT NULL
        AND f.day=? AND f.clock=? AND f.body=?""",
        (profile, scanned, row["visible_time"][:10], row["visible_time"][11:16],
         digest(row["excerpt"]))).fetchall()
    return len(keys)==1 and digest(profile,*keys[0])==row["fingerprint"]


class Client:
    def __init__(self, api, reg):
        self.api, self.reg = api, reg

    def verify(self, chat, topic):
        require(chat == self.reg.chat and topic in {r.topic for r in self.reg.routes})
        if not getattr(self, "verified", False):
            verify(self.api, self.reg)
            self.verified = True
        return True

    def post(self, body):
        result = self.api("sendMessage", dict(body, protect_content=True))
        require(result["from"]["id"] == self.reg.bot_id)
        return 200, dict(ok=True, result=result)


def run(root, reg, config, api_factory, clock=time.time):
    folder, shared = root/"dot-inbox", root/"hh-daily"
    if collection_skip(folder, shared):
        return "blocked_source"
    with ExitStack() as stack:
        for name in ("discovery", "global"):
            path = shared/(name+".lock")
            private(path)
            handle = stack.enter_context(path.open("rb"))
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        source_guard(folder, shared)
        private(folder, True)
        def read(name):
            path = folder/name
            private(path)
            return json.loads(path.read_bytes(), object_pairs_hook=unique)
        topics = read("routes.json")
        require(config["exclusive_after"] > 0 and type(config["exclusive_after"]) is int
                and config["chat"] == reg.chat and config["bot"] == reg.bot_id
                and topics == config["topics"] and len(topics)==len(reg.routes)
                and all(type(t) is int for t in topics.values())
                and set(topics.values()) == {r.topic for r in reg.routes})
        cycle = read("discovery-last.json")
        if (cycle["result"]!="success" or cycle["reason"]!="complete"
                or set(cycle["per_profile"])!=set(topics)):
            return "incomplete"
        path = folder/"discovery.sqlite3"
        private(path)
        db = stack.enter_context(closing(sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,timeout=1)))
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        now = int(clock())
        for row in db.execute("""SELECT * FROM work_events WHERE state='pending'
                AND observed_utc>=? ORDER BY observed_utc LIMIT 30""",
                (datetime.fromtimestamp(now-900, timezone.utc).isoformat(),)).fetchall():
            data = reviewed(db, row, config["exclusive_after"], now)
            if data is None and not candidate(db,row,cycle,config["exclusive_after"],now):
                continue
            profile, key = row["profile"], row["fingerprint"]
            if profile not in topics:
                return "blocked"
            topic = topics[profile]
            client = Client(api_factory(),reg)
            client.verify(reg.chat, topic)
            def clearance(alias, keys):
                require(alias==profile and keys==(key,) and read("routes.json")==topics
                        and read("discovery-last.json")==cycle and int(clock())-now<=90)
                current = db.execute("SELECT * FROM work_events WHERE fingerprint=?",(key,)).fetchone()
                require(dict(current)==dict(row) or dict(current)==dict(row,state="ambiguous"))
                if data is not None:
                    require(reviewed(db, row, config["exclusive_after"], int(clock())) == data)
                # Only this queue owns the interval after the explicit cutover.
                return Clearance(Scope.CLEAR, alias, keys, reg.chat, topic,
                                 owner_verified=cycle["result"]=="success" and profile in cycle["per_profile"],
                                 restricted=bool(collection_skip(folder, shared)),
                                 destination_verified=client.verified,
                                 fallback_absent=timestamp(row["visible_time"]) > config["exclusive_after"])
            policy = dict(chat=reg.chat,topics=topics,zone="Asia/Yekaterinburg",
                          approved_fields=(key,),reviewed={key:data} if data is not None else {},
                          folder=folder,shared=shared,clearance=clearance)
            return dispatch(db,profile,[key],policy=policy,client=client,now=now,approved=True)
        return "no_eligible_event"


def main():
    os.umask(0o077)
    config = Path.home()/".config"/"hh-local-commands"
    private(config,True)
    path = config/"notification-policy.json"
    private(path)
    reg = Registry.read(config/"registry.json")
    root = Path(os.environ["DATA_ROOT"])
    require(root.is_absolute() and root.resolve(strict=True)==root)
    try:
        result = run(root,reg,json.loads(path.read_bytes(),object_pairs_hook=unique),
                     lambda: API(Path.home()/".config"/"hh-report"/"token"))
    except BlockingIOError:
        result = "busy"
    print(result, flush=True)
