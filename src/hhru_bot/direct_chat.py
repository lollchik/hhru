"""Read the ordinary chat list and one selected conversation in a verified UI.

No request API, DOM identifiers, composed dialogue URLs, reply fields or send
actions. The caller owns the session, service locks and restriction checks.
"""
from collections import Counter
import re
from .direct_events import compact, CLOCK, DIALOGUE, VACANCY

LIST = "https://hh.ru/chat"
CELLS = '[data-qa^="chatik-open-chat-"]:visible'
PANE = '[data-qa^="chatik-opened-chat-"]:visible'
BUBBLES = '[data-qa="chat-bubble-message"]:visible'

COMMON = r"""
const visible=e=>e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) &&
    e.getClientRects().length && e.getBoundingClientRect().height>0;
const all=(n,q)=>[...n.querySelectorAll(q)].filter(visible);
const qa=(n,k)=>all(n,'[data-qa="'+k+'"]');
const norm=s=>s.trim().replace(/\s+/gu,' ');
const text=(n,k)=>{ const a=qa(n,k); return a.length===1 ? norm(a[0].innerText) : ''; };
const has=(e,s)=>[...e.classList].some(c=>c===s||c.startsWith(s+'--'));
"""
ROWS = "() => {" + COMMON + r"""
return all(document,'[data-qa^="chatik-open-chat-"]').map(e=>{
 const badges=all(e,'[data-qa*="unread" i],[class*="badge" i]')
   .map(n=>n.innerText.trim()).filter(x=>/^\d{1,5}$/.test(x));
 return {title:text(e,"chat-cell-title"),employer:text(e,"chat-cell-subtitle"),
   preview:text(e,"chat-cell-last-message"),clock:text(e,"chat-cell-creation-time"),
   selected:has(e,"chat-cell_selected"),
   badge:badges.length===1?Number(badges[0]):null,ambiguous:badges.length>1};
});
}"""

HEADER = "(pane, expected) => {" + COMMON + r"""
const sub=qa(pane,"chatik-header-sub-header");
const hasText=(root,s)=>all(root,'span,div,a').some(n=>norm(n.innerText)===s);
const links=qa(pane,"chatik-header-vacancy-link");
const persons=all(pane,"a").filter(n=>has(n,"participant-info-link"));
const company=persons.length===1 && norm(persons[0].innerText)===expected.employer;
const title=sub.length===1 && hasText(sub[0],expected.title);
const intent=sub.length===1 && qa(sub[0],"chatik-header-vacancy-intention").length===1;
const link=links.length===1 && sub.length===1 && sub[0].contains(links[0]) ? links[0].href : "";
return {title,company,intent,link};
}"""

CONTENT = "(pane) => {" + COMMON + r"""
const result=[];
let day="";
for(const item of all(pane,'[data-qa="chat-marker-label-text"],[data-qa="chat-bubble-message"]')) {
 if(item.matches('[data-qa="chat-marker-label-text"]')) {
    const marker=norm(item.innerText);
    if(!/^(?:новые сообщения|непрочитанные сообщения|unread messages|new messages)$/iu.test(marker))
        day=marker;
    continue;
 }
 const n=item.closest('[data-qa^="chatik-chat-message-"]');
 if(!n||!visible(n)||qa(n,"chat-bubble-message").length!==1)return null;
 const txt=qa(n,"chat-bubble-text");
 const marked=names=>[item,n,...all(n,'[class]')].some(x=>names.some(k=>has(x,k)));
 const receipt=qa(n,"chat-bubble-icon-read").length===1;
 const avatar=qa(n,"chat-bubble-avatar").length===1;
 const own=marked(["message-my","message_my","chat-bubble_my","chat-bubble-my"]);
 const peer=marked(["message-other","message_other","chat-bubble_incoming","chat-bubble-incoming"]);
 const system=marked(["chat-bubble_bot","chat-bubble-bot"])||qa(n,"chat-bubble-label").length>0;
 const label=text(n,"chat-bubble-label");
 const title=text(n,"chat-bubble-message-title");
 result.push({time:text(n,"chat-bubble-display-time"),text:txt.length===1?txt[0].innerText.trim():"",
    day,receipt,avatar,own,peer,system,label,title});
}
return result;
}"""


class Incomplete(ValueError):
    """The displayed evidence is insufficient. Never infer a zero or an event."""


def need(flag, reason):
    if not flag:
        raise Incomplete(reason)


def rows(page, check):
    check()
    result=page.evaluate(ROWS)
    need(0<len(result)<=150, "empty_list")
    return result


def same(left, right):
    return all(left[k]==right[k] for k in ("employer","title","preview","clock"))


def position(page, check, row):
    view=rows(page,check)
    matches=[i for i,x in enumerate(view)
             if (x["employer"],x["title"])==(row["employer"],row["title"])]
    need(len(matches)==1, "ambiguous_row")
    i=matches[0]
    need(same(view[i],row) and view[i]["badge"]==row["badge"] and not view[i]["ambiguous"],
         "row_changed")
    loc=page.locator(CELLS)
    need(loc.count()==len(view),"list_changed")
    return loc.nth(i)


def open_row(page, check, row):
    need(page.url in (LIST, LIST+"/") or DIALOGUE.fullmatch(page.url),"wrong_list")
    need(row["employer"] and row["title"] and not row["ambiguous"],"unidentified")
    position(page,check,row).scroll_into_view_if_needed(timeout=3500)
    page.wait_for_timeout(450)
    loc=position(page,check,row)
    check()
    loc.click(timeout=4500)
    for _ in range(12):
        page.wait_for_timeout(500)
        check()
        if (DIALOGUE.fullmatch(page.url) and page.locator(PANE).count()==1
                and page.locator(BUBBLES).count()):
            break
    need(DIALOGUE.fullmatch(page.url),"no_dialogue")
    check()


def role(item):
    mine=item["receipt"] or item["own"]
    peer=item["avatar"] or item["peer"]
    if mine and (peer or item["system"]):
        return "unknown"
    if item["system"]:
        return "system"
    if mine:
        return "own"
    return "incoming" if peer else "unknown"


def vacancy_url(href):
    """Keep only the visible public HH vacancy path, never tracking fields."""
    need(isinstance(href,str) and not re.search(r"[\s\\\x00-\x1f\x7f]",href),"wrong_vacancy")
    public=re.split("[?#]",href,1)[0].removesuffix("/")
    need(VACANCY.fullmatch(public),"wrong_vacancy")
    return public


def snapshot(page,check,row):
    check()
    route=page.url
    need(DIALOGUE.fullmatch(route),"wrong_page")
    active=[r for r in rows(page,check) if r["selected"]]
    need(len(active)==1 and same(active[0],row),"wrong_selection")
    pane=page.locator(PANE)
    need(pane.count()==1,"ambiguous_pane")
    header=pane.evaluate(HEADER,row)
    for name in ("company","title","intent"):
        need(header[name],"wrong_"+name)
    link=vacancy_url(header["link"])
    raw=pane.evaluate(CONTENT)
    need(raw and len(raw)<=500,"empty_conversation")
    for item in raw:
        need(len(item["text"])<=30000,"text_limit")
        item["role"]=role(item)
    check()
    need(page.url==route,"changed_dialogue")
    return route,link,raw


def read_open(page,check,row):
    first=snapshot(page,check,row)
    page.wait_for_timeout(600)
    second=snapshot(page,check,row)
    need(first==second,"unstable_conversation")
    return first


def shared_run(previous, current):
    """Three adjacent, distinct and unambiguous rows can anchor a partial index."""
    left, right = Counter(previous), Counter(current)
    triples = {tuple(previous[i:i+3]) for i in range(len(previous)-2)}
    for i in range(len(current)-2):
        run = tuple(current[i:i+3])
        if run in triples and all(left[key]==right[key]==1 for key in run):
            return True
    return False


def walk(page, check, visit, *, max_scrolls=8, budget=None, windows=None, index_only=None):
    """Process each new visible window before scrolling the virtual list.

    Never declare the complete history or infer a zero unread count. Adjacent
    windows must overlap unambiguously, including displayed time and preview.
    """
    from .direct_events import signature
    need(0 <= max_scrolls <= 14, "invalid_budget")
    current=rows(page,check)
    seen=set()
    previous=[]
    reason="cap"
    passive=False
    for step in range(max_scrolls+1):
        ids=[signature(x) for x in current]
        frequencies=Counter(ids)
        duplicates={key for key,number in frequencies.items() if number>1}
        common=set(previous).intersection(ids)
        if windows is not None:
            windows.append([len(ids),len(common),len(duplicates)])
        if previous:
            if previous==ids:
                reason="no_progress"
                break
            if (not common or previous[-len(common):]!=ids[:len(common)]
                    or (seen & set(ids))!=common):
                if index_only is None or not shared_run(previous, current=ids):
                    reason="list_changed"
                    break
                # The order changed. The rest can provide an index only,
                # never a reason to click, checkpoint a message or notify.
                passive=True
        # A duplicate in the non-overlapping suffix must not hide a distinct
        # new conversation at the head. Never select the ambiguous pair.
        fresh=[row for i,row in enumerate(current) if ids[i] not in seen and ids[i] not in duplicates]
        if duplicates:
            if index_only is None:
                if fresh:
                    visit(fresh)
                reason="ambiguous_list"
                break
            passive=True
        if not fresh:
            reason="no_progress"
            break
        seen.update(ids)
        if passive:
            index_only(fresh)
        else:
            visit(fresh)
        if step==max_scrolls:
            break
        if budget is not None and not budget():
            reason="time_budget"
            break
        # Only the last mounted row reliably advances a virtualized list.
        tail=current[-1]
        view=rows(page,check)
        places=[i for i,x in enumerate(view) if same(x,tail)]
        loc=page.locator(CELLS)
        # The initial page can grow before any scroll. Process the change
        # through the same overlap checks without skipping the new rows.
        if [signature(x) for x in view] != ids:
            previous=ids
            current=view
            continue
        if len(places)!=1 or loc.count()!=len(view):
            reason="list_changed"
            break
        previous=ids
        loc.nth(places[0]).scroll_into_view_if_needed(timeout=3500)
        page.wait_for_timeout(1200)
        current=rows(page,check)
    return reason
