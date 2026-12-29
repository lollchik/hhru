"""Read-only visible negotiation tab markers. No navigation or state persistence."""
import re
from .selector_groups.account_profile import ACCOUNT_PROFILE_PHONE, ACCOUNT_PROFILE_READY

HEADING = 'Отклики и приглашения'
EN_HEADING = 'Applications and invitations'
EN_LABELS = ('All','Invitation','Interview','Work start','Pending','Rejection','Deleted','Archived')
HEADINGS = (HEADING, EN_HEADING)


def visible_heading(page):
    return page.get_by_text(HEADING,exact=True).or_(
        page.get_by_text(EN_HEADING,exact=True)).filter(visible=True)

LABELS = ('Все','Приглашение','Собеседование','Выход на работу','Ожидание','Отказ','Удалённые','Архив')
URL = 'https://hh.ru/applicant/negotiations?hhtmFrom=negotiation_list&hhtmFromLabel=header'


FILTER_KEYS=('all','invitation','interview','hired','awaiting','discard','deleted','archived')
EXACT_FILTERS=r"""(names)=>{
 const visible=e=>e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) && e.getClientRects().length>0;
 const els=[...document.querySelectorAll('[role="tab"][data-qa^="tab_filter_"]')].filter(visible);
 const clean=s=>(s||'').trim().replace(/\s+/gu,' ');
 return els.map(e=>{
   const key=e.getAttribute('data-qa').slice('tab_filter_'.length);
   const name=Object.hasOwn(names,key)?names[key]:null;
   const safe=t=>{
     if(!name||t.slice(0,name.length).toLowerCase()!==name.toLowerCase())return null;
     const suffix=t.slice(name.length);
     return !suffix||/^ *[0-9][0-9 ]{0,11}$/.test(suffix)?name+suffix:null;
   };
   return [name,safe(clean(e.getAttribute('aria-label'))),safe(clean(e.innerText))];
 });
}"""


def exact_filters(page,english=False):
    labels=EN_LABELS if english else LABELS
    if len(labels)!=8:return 'incomplete',None
    canonical=dict(zip(labels,LABELS))
    pairs=page.evaluate(EXACT_FILTERS,dict(zip(FILTER_KEYS,labels)))
    if not pairs:return 'absent',None
    names=[p[0] for p in pairs]
    if None in names or len(set(names))!=len(names):return 'ambiguous',None
    if len(names)!=len(LABELS):return 'incomplete',None
    result={}
    for name,aria,text in pairs:
        if not text or not aria:return 'incomplete',None
        def value(t):
            digits=t[len(name):].strip()
            if not digits:return None
            if not re.fullmatch(r'0|[1-9][0-9]{0,8}|[1-9][0-9]{0,2}(?: [0-9]{3}){1,2}',digits):
                return -1
            return int(digits.replace(' ',''))
        a,b=value(aria),value(text)
        if -1 in (a,b) or (a is not None and b is not None and a!=b):return 'ambiguous',None
        result[canonical[name]]=a if a==b else None
    if result['Все'] is not None and any(result[k] is not None and result[k]>result['Все'] for k in LABELS[1:6]):
        return 'ambiguous',None
    return 'matched',result


def exact_name(text,identity):
    first,last=identity[:2]
    return text.split() in ([first,last],[last,first])


def contact_ok(text,expected):
    # Compare only visible digits. Masked digits never establish identity.
    parts=re.findall(r'[0-9*•●×xX](?:[0-9*•●×xX()\s\-–—]*[0-9*•●×xX])?',text)
    nums=[re.sub(r'[^0-9*•●×xX]','',part) for part in parts]
    for num in nums:
        if not any(ch.isdigit() for ch in num):continue
        if len(num)==11:
            if num.startswith('8'):num='7'+num[1:]
            target=expected[1:]
        elif len(num)==10:target=expected[2:]
        elif len(num)<=9 and any(not ch.isdigit() for ch in num):
            if not expected.endswith(re.search(r'[0-9]*$',num).group()):return False
            if not expected[1:].startswith(re.match(r'[0-9]*',num).group()):return False
            continue
        else:return False
        if any(c.isdigit() and c!=d for c,d in zip(num,target)):return False
    return True


def store_cohort(db,alias,stamp,cohort):
    import re
    profile=alias
    items=cohort['items']
    if type(cohort['visible']) is not int or not max(1,len(items))<=cohort['visible']<=20:
        raise ValueError
    reasons=cohort['reasons']
    if set(reasons)-{'closed','not_suitable','unspecified','unknown'} or any(type(n)!=int or n<=0 for n in reasons.values()) or sum(reasons.values())>cohort['visible']:
        raise ValueError
    db.execute('''CREATE TABLE IF NOT EXISTS card_pages(
        profile TEXT, observed_utc TEXT, visible INTEGER, keyed INTEGER,
        closed INTEGER, not_suitable INTEGER, ambiguous INTEGER, PRIMARY KEY(profile,observed_utc))''')
    db.execute('''CREATE TABLE IF NOT EXISTS card_status(
        profile TEXT, observed_utc TEXT, key_hash TEXT, kind TEXT, status TEXT, reason TEXT, ui_day TEXT,
        PRIMARY KEY(profile,observed_utc,key_hash))''')
    fields=[cohort.get(k) for k in ('missing_key','unknown_status','unknown_date')]
    if any(n is not None and (type(n)!=int or not 0<=n<=cohort['visible']) for n in fields):
        raise ValueError('invalid_coverage')
    db.execute('''CREATE TABLE IF NOT EXISTS card_coverage(
        profile TEXT, observed_utc TEXT, missing_key INTEGER, unknown_status INTEGER,
        unknown_date INTEGER, PRIMARY KEY(profile,observed_utc))''')
    db.execute('INSERT OR IGNORE INTO card_coverage VALUES(?,?,?,?,?)',(profile,stamp,*fields))
    db.execute('INSERT OR IGNORE INTO card_pages VALUES(?,?,?,?,?,?,?)',
        (profile,stamp,cohort['visible'],len(items),reasons.get('closed'),reasons.get('not_suitable'),cohort['ambiguous']))
    for key,(kind,status,reason,ui_day) in items.items():
        if (not re.fullmatch('[a-f0-9]{64}',key) or kind not in ("topic","vacancy") or ui_day not in (None,"today","yesterday") or
                status not in ('viewed','not_viewed','interview','discard','invitation') or
                reason not in (None,'closed','not_suitable','unspecified') or (reason and status!='discard')):
            raise ValueError
        db.execute('INSERT OR IGNORE INTO card_status VALUES(?,?,?,?,?,?,?)',(profile,stamp,key,kind,status,reason,ui_day))


def capture(db, profile, owner_page, list_page, identity, phone):
    """Call after navigation guards and account provenance checks."""
    from datetime import datetime, timezone
    from urllib.parse import urlsplit
    from .card_observations import CARDS, compact

    if not re.fullmatch(r'[a-z][a-z0-9_-]{0,31}',profile):
        raise ValueError('invalid_alias')
    if owner_page.context is not list_page.context:
        raise ValueError('different_context')
    for page,paths in ((owner_page,('/profile/me','/applicant/profile/me')),
                       (list_page,('/applicant/negotiations',))):
        url=urlsplit(page.url)
        if url.scheme!='https' or url.netloc!='hh.ru' or url.path not in paths:
            raise ValueError('unexpected_route')
        if page.locator('input[type=password]:visible,iframe[src*="captcha" i]:visible,[data-qa=blocked]:visible').count():
            raise ValueError('unavailable')
    names=owner_page.locator(ACCOUNT_PROFILE_READY).filter(visible=True).all_inner_texts()
    contacts=owner_page.locator(ACCOUNT_PROFILE_PHONE).filter(visible=True).all_inner_texts()
    if (len(identity)!=2 or len(names)!=1 or not exact_name(names[0],identity)
            or not all(contact_ok(t,phone) for t in contacts)):
        raise ValueError('owner_mismatch')
    heading=visible_heading(list_page)
    if heading.count()!=1:
        raise ValueError('unknown_heading')
    state,counts=exact_filters(list_page,heading.inner_text()==EN_HEADING)
    if state!='matched' or counts['Все'] is None:
        raise ValueError('unconfirmed_tabs')
    rows=compact(list_page.evaluate(CARDS),profile)
    stamp=datetime.now(timezone.utc).isoformat(timespec='microseconds')
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS tab_snapshots(
            profile TEXT, observed_utc TEXT, total INTEGER, waiting INTEGER,
            rejected INTEGER, interviews INTEGER, PRIMARY KEY(profile,observed_utc))""")
        db.execute('INSERT INTO tab_snapshots VALUES(?,?,?,?,?,?)',
                   (profile,stamp,counts['Все'],counts['Ожидание'],counts['Отказ'],counts['Собеседование']))
        store_cohort(db,profile,stamp,rows)
    return dict(observed_utc=stamp,counts=counts,visible=rows['visible'],
                keyed=len(rows['items']),reasons=rows['reasons'],coverage='first_page')


def main():
    import argparse
    import json
    from pathlib import Path
    import sqlite3
    from .card_observations import history
    ap=argparse.ArgumentParser(description='Read a local snapshot without network access')
    ap.add_argument('database',type=Path)
    ap.add_argument('alias')
    args=ap.parse_args()
    db=sqlite3.connect(args.database.resolve().as_uri()+'?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    try:
        row=db.execute('SELECT * FROM tab_snapshots WHERE profile=? ORDER BY observed_utc DESC LIMIT 1',
                       (args.alias,)).fetchone()
        print(json.dumps(dict(latest=dict(row) if row else None,history=history(db,args.alias,2))))
    finally:
        db.close()


if __name__=='__main__':
    main()
