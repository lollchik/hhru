"""Private, read-only work preview collector. No sending or chat navigation."""
import argparse
import fcntl
import json
import os
import re
import sqlite3
import stat
from datetime import datetime, timezone
from pathlib import Path

from . import inbox_diagnostics as diag
from .work_discovery import WINDOW, ingest, schema

OWNER = "https://hh.ru/profile/me"
LIST = "https://hh.ru/applicant/negotiations?hhtmFrom=negotiation_list&hhtmFromLabel=header"


def private(path, directory=False):
    info = path.lstat()
    mode = stat.S_IFDIR | 0o700 if directory else stat.S_IFREG | 0o600
    if info.st_mode != mode or info.st_uid != os.getuid():
        raise ValueError("private_path_required")


def contact_matches(text, expected):
    digits = re.sub(r"[^0-9]", "", text)
    return bool(digits and digits == expected)


def window(ctx, account):
    from .apply.antibot import detect_antibot_on_page
    from .browser import has_login_form
    bad = []
    def response(r):
        if r.status in (401,403,429):
            diag.signal("http_"+str(r.status))
            bad.append(True)
        elif r.request.is_navigation_request() and r.status >= 400:
            bad.append(True)
    ctx.on("response",response)
    page = ctx.new_page()
    def check(allowed):
        if has_login_form(page) or page.locator('input[type=password]:visible').count():
            raise ValueError("login")
        if detect_antibot_on_page(page) is not None or page.locator('iframe[src*="captcha" i]:visible').count():
            raise ValueError("challenge")
        if page.locator('[data-qa=blocked]:visible,[data-qa=access-denied]:visible').count():
            raise ValueError("blocked")
        if bad or page.url not in allowed or len(ctx.pages)!=1:
            raise ValueError("navigation")
    def visit(url, allowed):
        result = page.goto(url,wait_until="domcontentloaded",timeout=30000)
        if not result or result.status!=200:
            raise ValueError("navigation")
        check(allowed)
    owner_urls = (OWNER,"https://hh.ru/applicant/profile/me")
    diag.stage("owner")
    visit(OWNER,owner_urls)
    title = page.locator('h1[data-qa="title"]:visible')
    title.wait_for(timeout=15000)
    check(owner_urls)
    name = account["owner"]
    contacts = page.locator('[data-qa="profile-contact-item-phone"]:visible').all_inner_texts()
    if (len(name)!=2 or title.inner_text().split() not in (name,name[::-1])
            or not all(contact_matches(v,account.get("contact")) for v in contacts)):
        raise ValueError("identity")
    diag.stage("navigation")
    visit(LIST,(LIST,))
    diag.stage("heading")
    heading = page.get_by_text(re.compile("^(Отклики и приглашения|Applications and invitations)$"))
    heading.filter(visible=True).wait_for(timeout=15000)
    page.locator('[data-qa="negotiations-item"]:visible').first.wait_for(timeout=15000)
    diag.stage("list")
    act = page.locator('[data-qa="chatik-activator"]:visible')
    act.wait_for(timeout=15000)
    check((LIST,))
    widget = page.locator('[data-qa="chatik-widget-content"]:visible')
    if widget.count() or page.evaluate("new Date().getTimezoneOffset()")!=0:
        raise ValueError("unexpected_initial_state")
    badge = act.locator('[data-qa*="unread" i]:visible,[class*="badge" i]:visible')
    before = badge.all_inner_texts()
    diag.stage("widget")
    act.click(timeout=5000)
    widget.wait_for(timeout=15000)
    from playwright.sync_api import TimeoutError as BrowserTimeout
    try:
        widget.locator('[data-qa^="chatik-open-chat-"]:visible').first.wait_for(timeout=15000)
    except BrowserTimeout:
        # Only an intact, stable widget may produce an empty observation.
        check((LIST,))
        if widget.count()!=1:
            raise
    def sample():
        check((LIST,))
        if (page.locator('[data-qa="chat-bubble-message"]:visible').count()
                or before and before!=badge.all_inner_texts()):
            raise ValueError("unexpected_dialogue")
        return page.evaluate(WINDOW)
    diag.stage("sample")
    first = sample()
    page.wait_for_timeout(800)
    if first!=sample():
        raise ValueError("unstable_window")
    check((LIST,))
    return first


def missing_list(w):
    if (type(w) is dict and type(w.get("visible")) is int and type(w.get("cards")) is int
            and 0<=w["visible"]<=20 and 0<=w["cards"]<=20 and w.get("rows")==[]
            and (not w["visible"] or not w["cards"])):
        return "no_visible_chats" if not w["visible"] else "no_visible_cards"
    return None


def scan(db, root):
    from playwright.sync_api import sync_playwright
    config = root/"accounts.json"
    private(config)
    accounts = json.loads(config.read_text(encoding="utf-8"))
    if not isinstance(accounts,dict) or not 1<=len(accounts)<=3:
        raise ValueError("scope")
    missing=[]
    seen=set()
    for alias in accounts:
        if not re.fullmatch("[a-z][a-z0-9_-]{0,31}",alias):
            raise ValueError("invalid_alias")
        state=root/(alias+".json")
        private(state)
        if state==config or state.stat().st_ino in seen:
            raise ValueError("profile_conflict")
        seen.add(state.stat().st_ino)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        for alias,account in accounts.items():
            diag.stage("browser")
            ctx = browser.new_context(storage_state=root/(alias+".json"))
            try:
                result = window(ctx,account)
                unavailable=missing_list(result)
                if unavailable:
                    missing.append(unavailable)
                    continue
                diag.stage("storage")
                ingest(db,alias,result,datetime.now(timezone.utc))
            finally:
                ctx.close()
        browser.close()
    return missing


def active(root):
    path=root/"discovery.lock"
    if not path.exists():
        return False
    private(path)
    with path.open("r") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def run(root,command,reader=scan,*,shared=None):
    private(root,True)
    path=root/"discovery.sqlite3"
    if path.exists() or path.is_symlink():
        private(path)
    stop=root/"discovery.stop"
    if command=="status":
        running=active(root)
        if not path.exists():
            return {"configured":False,"running":running,"halted":not running and stop.exists()}
        db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)
        try:
            return dict(windows=db.execute("SELECT * FROM windows").fetchall(),
                        states=dict(db.execute("SELECT state,count(*) FROM work_events GROUP BY state")),
                        coverage="partial",running=running,halted=not running and stop.exists(),delivery=False)
        finally:
            db.close()
    if command!="discover" or stop.exists():
        raise ValueError("stopped")
    from .inbox_scope import source_guard
    shared = root if shared is None else shared
    source_guard(root, shared)
    if diag.waiting(root):
        return {"skipped":True,"reason":"local_backoff"}
    with os.fdopen(os.open(root/"discovery.lock",os.O_CREAT|os.O_NOFOLLOW|os.O_RDWR,0o600),"r+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        slot=int(datetime.now(timezone.utc).timestamp()//300)
        if int(lock.read() or -1)>=slot:
            return {"skipped":True}
        source_guard(root, shared)
        stop.touch(mode=0o600,exist_ok=False)
        lock.seek(0)
        lock.write(str(slot))
        lock.truncate()
        lock.flush()
        if not path.exists():
            path.touch(mode=0o600,exist_ok=False)
        diag.begin()
        try:
            diag.stage("storage")
            db=sqlite3.connect(path)
            try:
                schema(db)
                diag.stage("setup")
                missing=reader(db,root)
            finally:
                db.close()
        except Exception as exc:
            record=diag.failure(root,exc)
            if record["action"]!="backoff":
                raise
            stop.unlink()
            return record
        diag.complete(root)
        stop.unlink()
    result=run(root,"status")
    if type(missing) is list and missing:
        result.update(result="partial", unavailable=missing)
    return result


def coordination_reason(unit, daily_at, now):
    """Skip near the daily job and whenever its status cannot be established."""
    if daily_at:
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",daily_at):
            raise ValueError("invalid_daily_time")
        hour,minute=map(int,daily_at.split(":"))
        elapsed=(now.hour*60+now.minute-hour*60-minute+720)%1440-720
        if -10<=elapsed<10:
            return "daily_window"
    if unit:
        import subprocess
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*\.service",unit):
            raise ValueError("invalid_unit")
        try:
            state=subprocess.run(["systemctl","--user","show",unit,"-p","ActiveState","--value"],
                                 capture_output=True,text=True,timeout=4)
        except (OSError,subprocess.TimeoutExpired):
            return "service_unknown"
        if state.returncode:
            return "service_unknown"
        if state.stdout.strip() not in ("inactive","failed"):
            return "daily_active"
    return None


def coordinated(args):
    from zoneinfo import ZoneInfo
    if args.command=="status":
        return run(args.root,args.command)
    reason=coordination_reason(args.daily_unit,args.daily_at,datetime.now(ZoneInfo(args.zone)))
    if reason:
        return {"skipped":True,"reason":reason}
    if not args.shared_lock:
        return run(args.root,args.command)
    private(args.shared_lock)
    with os.fdopen(os.open(args.shared_lock,os.O_NOFOLLOW|os.O_RDWR),"r+") as shared:
        try:
            fcntl.flock(shared,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return {"skipped":True,"reason":"shared_lock"}
        return run(args.root,args.command,shared=args.shared_lock.parent)


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument("command",choices=["discover","status"])
    parser.add_argument("--root",type=Path,default=Path.home()/".config"/"hh-visible")
    parser.add_argument("--shared-lock",type=Path)
    parser.add_argument("--daily-unit")
    parser.add_argument("--daily-at")
    parser.add_argument("--zone",default="UTC")
    args=parser.parse_args()
    try:
        print(json.dumps(coordinated(args)))
    except Exception:
        raise SystemExit("collection unavailable") from None


if __name__=="__main__":
    main()
