"""One visible page. Topic keys never leave the device."""
import hashlib
import re

CARDS=r"""() => {
 const visible=e=>e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) && e.getClientRects().length;
 const rows=[...document.querySelectorAll('[data-qa="negotiations-item"]')].filter(visible);
 return rows.slice(0,20).map(row=>{
   const topics=new Set(),vacancies=new Set();
   for(const a of [...row.querySelectorAll('a[href]')].filter(visible)){
     let u; try {u=new URL(a.getAttribute('href'),document.baseURI)} catch {continue;}
     if(u.protocol!=='https:'||u.port||!(u.hostname==='hh.ru'||u.hostname.endsWith('.hh.ru')))continue;
     const vacancy=u.pathname.match(/^\/vacancy\/(\d+)\/?$/);
     if(vacancy)vacancies.add(vacancy[1]);
     if(u.origin!=='https://hh.ru')continue;
     if(u.pathname==='/applicant/negotiations')
       for(const t of u.searchParams.getAll('topic'))if(/^\d{1,24}$/.test(t))topics.add(t);
   }
   const tags=[...row.querySelectorAll('[data-qa~="negotiations-tag"]')].filter(visible);
   const statuses={'negotiations-item-discard':'discard','negotiations-item-viewed':'viewed',
    'negotiations-item-not-viewed':'not_viewed','negotiations-item-interview':'interview',
    'negotiations-item-invitation':'invitation'};
   const tag=tags.length===1?tags[0]:null;
   const keys=tag?tag.getAttribute('data-qa').split(/\s+/).filter(k=>Object.hasOwn(statuses,k)):[];
   const status=keys.length===1?statuses[keys[0]]:null;
   const label=tag?.innerText.trim().replace(/\s+/g,' ');
   const reasons={'Отказ':'unspecified','Rejection':'unspecified','Отказ: вакансия закрыта':'closed','Отказ: не подходит':'not_suitable','Вакансия закрыта':'closed','Не подходит':'not_suitable','Rejection: position closed':'closed','Rejection: not suitable':'not_suitable','Отказ: не подошли':'not_suitable'};
   const reason=Object.hasOwn(reasons,label)?reasons[label]:null;
   const known={'Viewed':'viewed','Interview':'interview','Rejection: position closed':'discard','Rejection: not suitable':'discard','Отказ: не подошли':'discard'};
   const exact=reason?'discard':Object.hasOwn(known,label)?known[label]:null;
   const accepted=keys.length>1||status&&exact&&status!==exact?null:status||exact;
   const dates=[...row.querySelectorAll('[data-qa="negotiations-item-date"]')].filter(visible);
   const day=dates.length===1?dates[0].innerText.trim().toLowerCase():'';
   const dateLabel=['today','сегодня'].includes(day)?'today':['yesterday','вчера'].includes(day)?'yesterday':null;
   const kind=topics.size===1&&vacancies.size<=1?'topic':!topics.size&&vacancies.size===1?'vacancy':null;
   return [kind,kind==='topic'?[...topics][0]:kind==='vacancy'?[...vacancies][0]:null,accepted,accepted?reason:null,dateLabel];
 });
}"""


def compact(rows,alias):
    if not 0 < len(rows) <= 20:
        raise ValueError('invalid_card_count')
    seen={}
    reasons={}
    missing=unknown=undated=0
    for kind,identifier,status,reason,label in rows:
        if status not in ('viewed','not_viewed','interview','discard','invitation'):
            status=None
            unknown+=1
        if label not in ('today','yesterday'):
            label=None
            undated+=1
        if status!='discard' or reason not in ('closed','not_suitable','unspecified'):
            reason=None

        if kind not in ('topic','vacancy') or not re.fullmatch('[0-9]{1,24}',identifier or ''):
            missing+=1
            continue
        key=hashlib.sha256((alias+'|'+kind+'|'+identifier).encode()).hexdigest()
        seen[key]=None if key in seen else [kind,status,reason,label]
    for item in seen.values():
        if item and item[1]=='discard':
            reason=item[2] or 'unknown'
            reasons[reason]=reasons.get(reason,0)+1
    return dict(visible=len(rows),missing_key=missing,unknown_status=unknown,
                unknown_date=undated,items={k:v for k,v in seen.items() if v and v[1]},
                ambiguous=sum(v is None for v in seen.values()),reasons=reasons)


def history(db,profile,limit):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='card_pages'").fetchone():return []
    pages=db.execute('SELECT * FROM card_pages WHERE profile=? ORDER BY observed_utc DESC LIMIT ?',
                     (profile,limit+1)).fetchall()
    result=[]
    coverage=db.execute("SELECT 1 FROM sqlite_master WHERE name='card_coverage'").fetchone()
    for i,page in enumerate(pages[:limit]):
        stamp=page['observed_utc']
        stats=dict(page)
        stats['excluded']=page['visible']-page['keyed']
        if coverage:
            extra=db.execute('SELECT missing_key,unknown_status,unknown_date FROM card_coverage WHERE profile=? AND observed_utc=?',(profile,stamp)).fetchone()
            if extra:stats.update(dict(extra))
        stats.update(coverage='visible_first_page_max20',prior_utc=None,groups={})
        for kind in ('topic','vacancy'):
            grouped=db.execute('SELECT status,ui_day,count(*) FROM card_status WHERE profile=? AND observed_utc=? AND kind=? GROUP BY status,ui_day',
                               (profile,stamp,kind)).fetchall()
            group=dict(current=[dict(status=x,ui_day=day,n=n) for x,day,n in grouped],matched=None,changes=None)
            stats['groups'][kind]=group
            if i+1==len(pages):continue
            prior=pages[i+1]['observed_utc']
            stats['prior_utc']=prior
            pairs=db.execute("""SELECT a.status,b.status,count(*) FROM card_status a
                JOIN card_status b ON a.profile=b.profile AND a.key_hash=b.key_hash AND a.kind=b.kind
                WHERE a.profile=? AND a.observed_utc=? AND b.observed_utc=? AND a.kind=?
                GROUP BY a.status,b.status""",(profile,prior,stamp,kind)).fetchall()
            denominator=sum(n for _,_,n in pairs)
            group['matched']=denominator
            if denominator:
                group['changes']=[dict(before=x,after=y,n=n,
                   share_of_matched_pct=round(100*n/denominator,2)) for x,y,n in pairs if x!=y]
        result.append(stats)
    return result
