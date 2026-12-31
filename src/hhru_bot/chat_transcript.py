"""Read the displayed portion of one work conversation from an offline capture.

No navigation, clicking, login, polling, or delivery. A list preview is not a
message. A vacancy link identifies a job, never a reply destination.
"""
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from contextlib import closing
import argparse
import hashlib
import json
import os
import re
import sqlite3
import stat

CHAT = "https://hh.ru/chat"
HEADER = '[data-qa="chatik-header-vacancy-link"]:visible'
BUBBLES = '[data-qa="chat-bubble-message"]:visible'
ROLES = {"own", "incoming", "system", "unknown"}


def require(ok, code):
    if not ok:
        raise ValueError(code)


@dataclass(frozen=True)
class WorkContext:
    origin_url: str
    profile: str
    company: str
    job: str
    vacancy_url: str


def validate(ctx):
    require(ctx.origin_url == CHAT, "wrong_source")
    require(type(ctx.profile) is str
            and ctx.profile.strip(), "wrong_profile")
    require(all(type(s) is str and s.isprintable() and s.strip() and len(s)<=250
                for s in (ctx.company,ctx.job)), "missing_work_context")
    require(re.fullmatch(r"https://hh[.]ru/vacancy/[1-9][0-9]{0,18}",ctx.vacancy_url),
            "unverified_vacancy")


def extract(page, ctx):
    """The trusted caller supplies the identity and job from the same observation."""
    validate(ctx)
    require(page.url=="about:blank" and len(page.frames)==1, "offline_only")
    link = page.locator(HEADER)
    require(link.count()==1 and link.get_attribute("href")==ctx.vacancy_url
            and " ".join(link.inner_text().split())==" ".join(ctx.job.split()),
            "wrong_work_header")
    nodes=page.locator(BUBBLES)
    require(1<=nodes.count()<=500,"unsupported_window")
    rows=nodes.evaluate_all(r"""nodes=>nodes.map(b=>{
        const isVisible=e=>e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})&&e.getClientRects().length;
        const c=b.closest('[data-qa^="chatik-chat-message-"]');
        if(!c||!isVisible(c)||c.closest('[aria-hidden="true"],[hidden], [data-qa^="chatik-open-chat-"]'))return null;
        const select=q=>[...c.querySelectorAll('[data-qa="'+q+'"]')].filter(isVisible);
        const value=q=>select(q).length===1?select(q)[0].innerText.trim():"";
        if(select("chat-bubble-message").length!==1)return null;
        const classes=[];
        for(let e=b;e&&e!==c.parentElement;e=e.parentElement) classes.push(...e.classList);
        const marker=names=>classes.some(x=>names.some(n=>x===n||x.startsWith(n+"--")));
        const me=marker(["message-my","message_my"]);
        const incoming=marker(["message-other","message_other","chat-bubble_incoming","chat-bubble-incoming"]);
        const system=marker(["chat-bubble_bot","chat-bubble-bot"])||select("chat-bubble-label").length>0;
        const role=me&&incoming?"unknown":system?"system":me&&!incoming?"own":incoming&&!me&&!select("chat-bubble-icon-read").length?"incoming":"unknown";
        return {text:value("chat-bubble-text"),time:value("chat-bubble-display-time"),role};
    })""")
    require(rows and all(row is not None for row in rows),"ambiguous_bubbles")
    messages=[]
    for pos,row in enumerate(rows):
        if not row['text']:
            continue
        require(len(row['text'])<=30000,"text_limit")
        if not re.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d",row["time"]):
            row["time"]=None
        messages.append(dict(row,position=pos))
    require(messages,"no_visible_text")
    return messages,len(rows)-len(messages)


def capture(page, ctx, *, owner=None):
    if owner is not None:
        require(owner==ctx.profile,"wrong_profile")
    first = extract(page,ctx)
    require(extract(page,ctx)==first, "unstable_capture")
    messages, skipped = first
    return dict(coverage="visible_fragment", skipped=skipped, messages=messages,
                roles=dict(Counter(m["role"] for m in messages)))


def audit(directory):
    """Metadata only. Never copy archived text or infer unread from snapshots."""
    path=directory/"work-transcripts.sqlite3"
    for p,mode in ((directory,stat.S_IFDIR|0o700),(path,stat.S_IFREG|0o600)):
        info=p.lstat()
        require(p.resolve()==p and info.st_uid==os.getuid() and info.st_mode==mode
                and (p==directory or info.st_nlink==1),"unsafe_archive")
    counts=Counter()
    snapshots=0
    long_texts=0
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        for (payload,) in db.execute("SELECT visible_messages FROM snapshots"):
            messages=json.loads(payload)
            require(type(messages) is list and messages,"bad_snapshot")
            snapshots+=1
            for row in messages:
                require(row["role"] in ROLES and type(row["text"]) is str
                        and row["text"].strip(),"bad_message")
                counts[row["role"]]+=1
                long_texts+=len(row["text"])>200
    return dict(coverage="archived_fragments", snapshots=snapshots, roles=dict(counts),
                messages_over_200=long_texts, unread=None)


def import_fragment(path):
    """User-provided local fragment. Never mark it verified or queue a notification."""
    from playwright.sync_api import sync_playwright
    directory=path.parent
    require(directory.resolve()==directory and directory.stat().st_mode==stat.S_IFDIR|0o700
            and directory.stat().st_uid==os.getuid(),"unsafe_directory")
    def check(file, limit=True):
        info=file.lstat()
        require(info.st_mode==stat.S_IFREG|0o600 and info.st_nlink==1
                and info.st_uid==os.getuid() and (not limit or info.st_size<=4000000),"unsafe_file")
    check(path)
    body=json.loads(path.read_bytes())
    require(set(body)=={"profile","company","job","vacancy_url","origin_url","fragment"}
            and re.fullmatch(r"P[1-9][0-9]{0,5}",body["profile"]),"invalid_input")
    markup=body.pop("fragment")
    require(type(markup) is str and not re.search(
        r"<\s*(?:!|html|head|body|script|meta|base|iframe|form|input|img|object|svg|style|link|embed|audio|video)\b",
        markup,re.I),"fragment_only")
    ctx=WorkContext(**body)
    validate(ctx)
    with sync_playwright() as pw:
        browser=pw.chromium.launch()
        try:
            page=browser.new_page(offline=True,java_script_enabled=False,service_workers="block")
            page.route("**/*",lambda route:route.abort())
            page.set_content("""<meta http-equiv="Content-Security-Policy"
                content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">"""+markup)
            result=capture(page,ctx)
        finally:
            browser.close()
    payload=json.dumps(dict(**body,**result),sort_keys=True,ensure_ascii=False)
    key=hashlib.sha256(payload.encode()).hexdigest()
    archive=directory/"local-fragments.sqlite3"
    require(path!=archive,"invalid_path")
    try:
        archive.touch(mode=0o600,exist_ok=False)
    except FileExistsError:
        pass
    check(archive,False)
    with closing(sqlite3.connect(archive.as_uri()+"?mode=rw",uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS fragments(
                digest TEXT PRIMARY KEY, imported_utc TEXT DEFAULT CURRENT_TIMESTAMP,
                user_supplied TEXT NOT NULL)""")
            added=db.execute("INSERT OR IGNORE INTO fragments(digest,user_supplied) VALUES(?,?)",
                             (key,payload)).rowcount
    return dict(added=added,messages=len(result["messages"]),skipped=result["skipped"],
                coverage="user_supplied_fragment",verified=False,unread=None)


if __name__=="__main__":
    parser=argparse.ArgumentParser(allow_abbrev=False)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--audit",type=Path)
    mode.add_argument("--import-fragment",type=Path)
    args=parser.parse_args()
    try:
        os.umask(0o077)
        if args.audit:
            print(json.dumps(audit(Path(os.path.abspath(args.audit)))))
        else:
            print(json.dumps(import_fragment(Path(os.path.abspath(args.import_fragment)))))
    except Exception:
        raise SystemExit("archive_unavailable") from None
