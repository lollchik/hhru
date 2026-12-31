"""One bounded read of /chat in an already authenticated, owner-verified context."""
from collections import Counter
from datetime import datetime, timezone, timedelta
import re
import time

from . import direct_chat as ui, direct_events as events
from . import inbox_diagnostics as diag
from .work_discovery import schema


def require(value, code):
    if not value:
        raise ValueError(code)


def utcnow():
    return datetime.now(timezone.utc)


def load_list(ctx):
    """Normal navigation only. No chat address is constructed for navigation."""
    from .browser import has_login_form
    from .apply.antibot import detect_antibot_on_page
    page=ctx.new_page()
    errors=[]
    def response(r):
        if r.status in (401,403,429):
            code="http_"+str(r.status)
            diag.signal(code)
            errors.append(code)
        if r.request.is_navigation_request() and r.frame==page.main_frame and r.status>=400:
            errors.append("navigation")
    ctx.on("response",response)

    def check():
        if errors:
            raise ValueError(errors[0])
        require(len(ctx.pages)==1 and (page.url in (ui.LIST,ui.LIST+"/") or
                events.DIALOGUE.fullmatch(page.url)), "navigation")
        require(not has_login_form(page) and not page.locator('input[type=password]:visible').count(),"login")
        require(detect_antibot_on_page(page) is None and not page.locator(
            'iframe[src*="captcha" i]:visible').count(),"challenge")
        require(not page.locator('[data-qa="access-denied"]:visible,[data-qa="blocked"]:visible').count()
                and not page.get_by_text(re.compile(
                    r"^(Доступ ограничен|Доступ запрещён|Access denied|Подтвердите, что вы не робот)$",
                    re.I)).filter(visible=True).count(),"blocked")
    diag.stage("navigation")
    r=page.goto(ui.LIST,wait_until="domcontentloaded",timeout=40000)
    check()
    require(r and r.status==200 and page.url in (ui.LIST,ui.LIST+"/"),"navigation")
    diag.stage("list")
    for _ in range(15):
        if page.locator(ui.CELLS).count():
            break
        page.wait_for_timeout(800)
        check()
    check()
    require(page.url in (ui.LIST,ui.LIST+"/") and
            page.evaluate("new Date().getTimezoneOffset()")==0, "unexpected_initial_state")
    return page,check


def message_candidates(row, items, previous, observed):
    """Inspect every recent bubble, even if a later one is outgoing."""
    ui.need(items and events.CLOCK.fullmatch(row["clock"]), "clock_mismatch")
    stamp=events.dated(items[-1]["time"],items[-1]["day"], observed)
    ui.need(stamp is not None, "date_unknown")
    ui.need(stamp==events.moment(row["clock"],observed), "clock_mismatch")
    for item in items:
        if item["role"]=="own":
            continue
        stamp=events.dated(item["time"],item["day"],observed)
        if stamp is None or stamp <= previous or (observed-stamp).total_seconds()>events.MAX_GAP:
            continue
        message=dict(item)
        if item is items[-1] and item["role"]=="system":
            message["last_verified"]=True
            # Use HH's own exact system event label, not free-form refusal keywords.
            for field in (item.get("title",""),row["preview"]):
                if events.compact(field).casefold() in ("отказ","rejection","discard","приглашение","invitation"):
                    message["label"]=field
                    break
        yield message


def collect(page, check, db, profile, *, owner, archive, clock=utcnow,
            max_scrolls=8, max_open=5, seconds=38):
    """Caller holds the collector and session locks. No older chat is sent as new."""
    require(owner.get("owner_check")=="exact_name" and owner.get("name_match") is True
            and owner.get("contact_clear") is True and owner.get("owner_http")==200
            and not owner.get("stop"), "identity")
    require(0<max_open<=5 and 0<seconds<=60,"budget")
    check()
    schema(db)
    events.init(db)
    start=clock()
    last=db.execute("SELECT checked,started FROM chat_scans WHERE profile=?",(profile,)).fetchone()
    since=datetime.fromisoformat(last[1]) if last else start
    require(since<=start and (not last or datetime.fromisoformat(last[0])<start),"non_increasing_clock")
    if last:
        # A long outage must not replay old correspondence. Keep the new
        # boundary in chat_scans so it cannot move backwards on the next pass.
        delay=(start-datetime.fromisoformat(last[0])).total_seconds()
        limit=events.FRESH if delay>events.MAX_GAP else events.MAX_GAP
        since=max(since,start-timedelta(seconds=limit))
    deadline=time.monotonic()+seconds
    counts=Counter()
    reasons=Counter()
    seen=[]
    windows=[]
    deferred=set()
    def budget():
        return time.monotonic()<deadline
    def index_only(fresh):
        for row in fresh:
            seen.append(row)
            deferred.add(events.signature(row))
            counts["index_only"]+=1
            counts["skipped"]+=1
    def visit(fresh):
        for row in fresh:
            seen.append(row)
            if not row["employer"] or not row["title"] or row["ambiguous"]:
                counts["skipped"]+=1
                continue
            counts["matched"]+=1
            if not last:
                counts["baseline"]+=1
                continue
            if not events.changed(db,profile,row,since,start):
                counts["unchanged"]+=1
                continue
            counts["with_badge" if row["badge"] else "without_badge"]+=1
            if counts["attempts"]>=max_open or not budget():
                deferred.add(events.signature(row))
                counts["deferred"]+=1
                continue
            counts["attempts"]+=1
            diag.stage("sample")
            try:
                ui.open_row(page,check,row)
                route,link,items=ui.read_open(page,check,row)
                observed=clock()
                check()
                counts["opened"]+=1
                counts["messages"]+=sum(bool(x["text"]) for x in items)
                counts["incoming"]+=sum(x["role"]=="incoming" for x in items)
                counts["dated"]+=sum(events.dated(x["time"],x["day"],observed) is not None for x in items)
                counts["today_marked"]+=sum(x["day"].casefold() in ("today","сегодня") for x in items)
                counts["latest_"+items[-1]["role"]]+=1
                diag.stage("storage")
                archive(profile,row,route,items)
                latest=list(message_candidates(row,items,since,observed))
                if not latest and items[-1]["role"]!="own":
                    reasons["no_recent_incoming"]+=1
                with db:
                    for item in latest:
                        state=events.enqueue(db,profile,row,item,route,link,since,observed)
                        counts[state]+=1
                        if state=="uncertain":
                            code={"unknown":"unknown_author","system":"unverified_system_type"}.get(
                                item["role"],"invalid_event")
                            reasons[code]+=1
            except ui.Incomplete as exc:
                check()
                reasons[str(exc)]+=1
                counts["uncertain"]+=1
                # Do not open another conversation if the selection was ambiguous.
                raise
    try:
        diag.stage("sample")
        end=ui.walk(page,check,visit,max_scrolls=max_scrolls,budget=budget,windows=windows,
                    index_only=index_only)
    except ui.Incomplete as exc:
        check()
        end=str(exc)
    check()
    if not seen:
        return {"unavailable":end}
    diag.stage("storage")
    report=dict(counts,visible=len(seen),badged=sum(bool(r["badge"]) for r in seen),
                unread=sum(r["badge"] or 0 for r in seen),coverage="partial",end=end,
                reasons=dict(reasons),windows=windows,source="chat")
    with db:
        events.checkpoint(db,profile,seen,start,since,deferred,report=report)
    return report
