"""Execute a single explicitly confirmed Telegram reply in a verified open HH chat."""
from datetime import datetime, timedelta, timezone
import time

from . import direct_chat as ui, direct_events as ev, reply_actions as actions
from .selector_groups.negotiations import CHAT_MESSAGE_INPUT, CHAT_MESSAGE_SEND, DIALOGUE_CLOSED_NOTICE
from .reply_actions import need

UTC=timezone.utc


def next_job(db, now):
    actions.clean(db,now)
    return db.execute("""SELECT t.*,a.actor,a.preview,a.expires,a.body,a.digest FROM answers a
       JOIN targets t USING(event) WHERE a.state='queued' AND a.expires>?
       ORDER BY a.expires,a.rowid LIMIT 1""",(now,)).fetchone()


def find_row(page, check, job):
    """Select only a unique visible employer/vacancy. Never build a URL from IDs."""
    for step in range(9):
        rows=ui.rows(page,check)
        targets=[r for r in rows if (r["employer"],r["title"])==(job["company"],job["vacancy"])]
        if targets:
            need(len(targets)==1 and not targets[0]["ambiguous"])
            return targets[0]
        if step==8:
            break
        cells=page.locator(ui.CELLS)
        need(cells.count()==len(rows))
        cells.last.scroll_into_view_if_needed(timeout=3500)
        page.wait_for_timeout(1200)
        need(ui.rows(page,check)!=rows)
    raise ValueError("not_visible")


def check_target(job,row,snapshot,now):
    route,link,items=snapshot
    need(job["dialogue"]==ev.digest(job["alias"],route.rstrip("/"))
         and job["link"]==link and ev.VACANCY.fullmatch(link)
         and (row["employer"],row["title"])==(job["company"],job["vacancy"]))
    last=items[-1]
    need(last["role"] in ("incoming","system") and (last["avatar"] or last["peer"])
         and not last["own"] and not last["receipt"] and last["text"].strip())
    stamp=datetime.fromisoformat(job["stamp"])
    need(stamp.tzinfo==UTC and stamp<=now and now-stamp<timedelta(days=7)
         and ev.CLOCK.fullmatch(last["time"]) and stamp.strftime("%H:%M")==last["time"].zfill(5))
    # A relative day in the list belongs ONLY to the final message. Never
    # infer the day of an older bubble, or treat a plain clock as a date.
    shown=ev.dated(last["time"],last["day"],now)
    day=row["clock"].strip().casefold()
    if day in ("вчера","yesterday"):
        need(stamp.date()==(now-timedelta(days=1)).date() and shown in (None,stamp)
             and last["day"].strip().casefold() not in ("today","сегодня"))
    else:
        need(shown==stamp and ev.moment(row["clock"],now)==stamp)
    need(job["event"]==ev.digest(job["alias"],job["dialogue"],job["stamp"],ev.compact(last["text"])))


def submit(page,check,job,reserve,clock):
    """The one irreversible click follows a durable reservation and a final UI check."""
    row=find_row(page,check,job)
    ui.open_row(page,check,row)
    page.wait_for_timeout(900)
    frozen=ui.read_open(page,check,row)
    check_target(job,row,frozen,datetime.fromtimestamp(clock(),UTC))
    field=page.locator(CHAT_MESSAGE_INPUT)
    send=page.locator(CHAT_MESSAGE_SEND)
    def verify():
        check()
        need(not page.locator(DIALOGUE_CLOSED_NOTICE).filter(visible=True).count())
        need(field.count()==1 and field.is_visible() and field.is_editable()
             and ui.snapshot(page,check,row)==frozen)
    verify()
    need(field.input_value()=="" and actions.valid_text(job["body"]))
    field.fill(job["body"],timeout=3500)
    send.first.wait_for(state="visible",timeout=4500)
    verify()
    need(send.count()==1 and send.is_enabled() and field.input_value()==job["body"])
    reserve()
    check()
    need(clock()<job["expires"] and field.input_value()==job["body"])
    send.click(timeout=3500)
    # Any uncertainty after the reservation permanently blocks automatic replay.
    for _ in range(15):
        page.wait_for_timeout(500)
        check()
        need(page.url==frozen[0])
        pane=page.locator(ui.PANE)
        need(pane.count()==1)
        raw=pane.evaluate(ui.CONTENT)
        if not raw:
            continue
        if (len(raw)==len(frozen[2])+1 and ui.role(raw[-1])=="own"
                and raw[-1]["text"]==job["body"] and field.count()==1 and not field.input_value()):
            active=[r for r in ui.rows(page,check) if r["selected"]]
            need(len(active)==1 and (active[0]["employer"],active[0]["title"])==
                 (job["company"],job["vacancy"]))
            now=ui.snapshot(page,check,active[0])
            need(now[:2]==frozen[:2] and len(now[2])==len(raw)
                 and now[2][-1]["role"]=="own" and now[2][-1]["text"]==job["body"]
                 and now[2][-2]["text"]==frozen[2][-1]["text"])
            return True
    return False


def execute(db,job,perform,authorize,clock=time.time):
    """Caller owns the exclusive service locks. A crash never replays a reservation."""
    def valid():
        need(actions.valid_text(job["body"]) and job["body"].strip()==job["body"]
             and job["digest"]==actions.signed(job,job["actor"],job["body"])
             and 0<job["expires"]-clock()<=actions.TTL)
        need(authorize(job) is True)

    def update(before,after):
        with db:
            changed=db.execute("""UPDATE answers SET state=?,body=NULL WHERE event=? AND
                state=? AND digest=? AND actor=? AND preview=?""",
                (after,job["event"],before,job["digest"],job["actor"],job["preview"])).rowcount
            need(changed==1)

    reserved=False
    def reserve():
        nonlocal reserved
        valid()
        need(not reserved)
        with db:
            db.execute("BEGIN IMMEDIATE")
            current=next_job_readonly(db,job["event"])
            need(current is not None and dict(current)==dict(job))
            db.execute("UPDATE answers SET state='reserved',body=NULL WHERE event=?",(job["event"],))
        reserved=True
    success=False
    try:
        valid()
        success=perform(job,reserve) is True
    except Exception:
        pass
    if not reserved:
        # A second stale worker cannot downgrade an already reserved job.
        if next_job_readonly(db,job["event"]) is None:
            return "suppressed"
        update("queued","refused")
        return "refused"
    result="sent" if success else "uncertain"
    update("reserved",result)
    return result


def next_job_readonly(db,key):
    return db.execute("""SELECT t.*,a.actor,a.preview,a.expires,a.body,a.digest FROM answers a
       JOIN targets t USING(event) WHERE a.state='queued' AND a.event=?""",(key,)).fetchone()
