"""Single invocation by a dedicated user timer. Never reads HH without a confirmation."""
import importlib
import logging
import os
from pathlib import Path
import runpy
import sqlite3
import sys
import time
import types
from contextlib import closing

from hhru_bot import reply_actions as actions

ROOT = Path("data")
FOLDER = ROOT/"dot-inbox"
SHARED = ROOT/"hh-daily"


def gateway():
    """Reuse the installed command listener's private registry and audience check."""
    bundle=Path.home()/".local/lib/hh-local-commands.pyz"
    actions.private(bundle)
    pkg=types.ModuleType("reply_gateway")
    pkg.__path__=[str(bundle)+"/hhru_bot"]
    sys.modules[pkg.__name__]=pkg
    return importlib.import_module("reply_gateway.command_service")


def receipt(job):
    for name in ("discovery.sqlite3","requested-delivery.sqlite3"):
        path=FOLDER/name
        if not path.exists():
            continue
        actions.private(path)
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            params=(job["event"],job["topic"],job["original"])
            if name=="discovery.sqlite3":
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_receipts'").fetchone():
                    continue
                row=db.execute("""SELECT 1 FROM work_receipts r JOIN work_events w ON w.fingerprint=r.event
                  JOIN chat_proofs p ON p.event=r.event WHERE r.event=? AND r.topic=? AND r.message_id=?
                  AND r.destination=? AND w.profile=? AND w.state='confirmed' AND w.source='direct_hh'
                  AND w.company=? AND w.vacancy=? AND p.dialogue_hash=? AND p.vacancy_url=?
                  AND w.visible_time=?""",(*params,job["chat"],job["alias"],job["company"],
                       job["vacancy"],job["dialogue"],job["link"],job["stamp"])).fetchone()
            else:
                row=db.execute("""SELECT 1 FROM receipts WHERE event=? AND topic=? AND message_id=?
                     AND state='confirmed'""",params).fetchone()
            if row:
                return True
    return False


def execute_one(db,job):
    from hhru_bot import direct_monitor, reply_dispatch
    from hhru_bot.inbox_scope import source_guard
    from hhru_bot.snapshot_once import owner,provenance,launch_context,_phone
    daily=runpy.run_path("daily.py")
    cfg=Path.home()/".config/hh-local-commands"
    gateway_api=gateway()
    alias=job["alias"]
    actions.need(alias in daily["ALIASES"])

    def authorize(row):
        source_guard(FOLDER,SHARED)
        actions.need(receipt(row))
        reg=gateway_api.Registry.read(cfg/"registry.json")
        current=gateway_api.alias_for(ROOT,reg,row["topic"])
        return actions.authorized(reg,current,row,row["actor"])

    def perform(row,reserve):
        reg=gateway_api.Registry.read(cfg/"registry.json")
        service=gateway_api.API(Path.home()/".config/hh-report/token")
        gateway_api.verify(service,reg)
        actions.need(authorize(row) and provenance(alias) and row["expires"]>time.time())
        path=ROOT/"accounts"/alias
        with launch_context(path/"storage_state/hh_session.json",headless=True) as ctx:
            o=owner(ctx,daily["owners"]()[alias],_phone(path))
            actions.need(not o.get("stop") and o.get("owner_check")=="exact_name"
                         and o.get("name_match") is True and o.get("contact_clear") is True
                         and o.get("owner_http")==200)
            page,check=direct_monitor.load_list(ctx)
            page.wait_for_timeout(900)
            def guard():
                check()
                source_guard(FOLDER,SHARED)
            return reply_dispatch.submit(page,guard,row,reserve,time.time)

    def closing_time():
        local=daily["now"]()
        return local.hour==19 and local.minute>=38
    if closing_time():
        return "busy"
    with daily["lock"]("discovery"),daily["lock"]("global"),daily["lock"](alias):
        source_guard(FOLDER,SHARED)
        return reply_dispatch.execute(db,job,perform,authorize)


def main():
    os.umask(0o077)
    logging.disable(logging.CRITICAL)
    with actions.open_store(FOLDER) as db:
        if sys.argv[1:]==["--check"]:
            gateway()
            from hhru_bot import reply_dispatch
            actions.need(db.execute("PRAGMA integrity_check").fetchone()[0]=="ok")
            return "checked"
        actions.need(sys.argv[1:]==["--confirmed-once"])
        now=int(time.time())
        if not db.execute("SELECT 1 FROM answers WHERE state='queued' AND expires>?",(now,)).fetchone():
            return "idle"
        from hhru_bot.reply_dispatch import next_job
        job=next_job(db,now)
        return execute_one(db,job) if job else "idle"


if __name__=="__main__":
    try:
        result=main()
    except BlockingIOError:
        result="busy"
    except Exception:
        raise SystemExit("reply_blocked") from None
    if result!="idle":
        print(result)
