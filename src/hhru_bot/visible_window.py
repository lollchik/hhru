"""Only follow unambiguous visible next-page links. No message navigation."""
from urllib.parse import urljoin,urlsplit,parse_qsl
from hashlib import sha256
import re
from .visible_snapshot import URL
ROWS=r"""() => {
 const visible=e=>e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) && e.getClientRects().length>0;
 const rows=[...document.querySelectorAll('[data-qa="negotiations-item"]')].filter(visible);
 if(!rows.length || rows.some(e=>rows.some(f=>e!==f&&e.contains(f))))return null;
 const result=[];
 function marker(row,sel){
   const nodes=[...row.querySelectorAll(sel)].filter(visible);
   if(nodes.length!==1)return '';
   return nodes[0].innerText.trim().toLowerCase().replace(/\s+/gu,' ');
 }
 for(const row of rows){
   const text=marker(row,'[data-qa^="negotiations-tag"],[data-qa="negotiations-item__state"]');
   let name=/^отказ(?:$|[: ])/u.test(text)?'Отказ':
     /^приглашение(?:$|[: ])/u.test(text)?'Приглашение':
     /^собеседование(?:$|[: ])/u.test(text)?'Собеседование':
     /^выход на работу(?:$|[: ])/u.test(text)?'Выход на работу':
     /^ожидание(?:$|[: ])/u.test(text)?'Ожидание':
     /^не просмотрен[оа]?$/.test(text)?'Не просмотрено':
     /^просмотрен[оа]?$/.test(text)?'Просмотрено':'Статус не распознан';

   const tags=[...row.querySelectorAll('[data-qa~="negotiations-tag"]')].filter(visible);
   const types={'negotiations-item-discard':'Отказ','negotiations-item-interview':'Собеседование',
     'negotiations-item-not-viewed':'Не просмотрено','negotiations-item-viewed':'Просмотрено'};
   if(tags.length===1){
     const fields=tags[0].getAttribute('data-qa').split(/\s+/).filter(k=>Object.hasOwn(types,k));
     if(fields.length===1 && name==='Статус не распознан')name=types[fields[0]];
     else if(fields.length>1 || (fields.length===1&&types[fields[0]]!==name))name='Статус не распознан';
   }
   const date=marker(row,'[data-qa="negotiations-item-date"],[data-qa="negotiations-item__date"]');
   const today=/^сегодня(?:,? (?:в )?\d{1,2}:\d{2})?$/.test(date);
   const ids=new Set();
   for(const a of [...row.querySelectorAll('a[href]')].filter(visible)){
     const u=new URL(a.href,document.baseURI);
     if(u.origin!=='https://hh.ru'||u.pathname!=='/applicant/negotiations')continue;
     for(const id of u.searchParams.getAll('topic'))if(/^[0-9]{1,24}$/.test(id))ids.add(id);
   }
   result.push([ids.size===1?[...ids][0]:null,name,!!date,today]);
 }
 return result;
}"""

def next_link(current, links, index):
    if len(links)!=1:return None
    target=urljoin(current,links[0] or '')
    u=urlsplit(target)
    if (u.scheme,u.netloc,u.path)!=('https','hh.ru','/applicant/negotiations') or u.fragment:return None
    pairs=parse_qsl(u.query,keep_blank_values=True)
    q=dict(pairs)
    if len(q)!=len(pairs) or q.pop('page',None)!=str(index):return None
    if not all(k in ('hhtmFrom','hhtmFromLabel') and re.fullmatch('[a-zA-Z_-]+',v) for k,v in q.items()):return None
    return target


def aggregate(rows):
    counts={}
    for status,_,_ in rows:counts[status]=counts.get(status,0)+1
    return dict(total=len(rows),statuses=counts,dates_seen=sum(r[1] for r in rows),
                today=sum(r[2] for r in rows) or None)


class Window:
    def __init__(self,cap):
        if cap not in (1,2,3):raise ValueError
        self.cap=cap
        self.seen={}
        self.pages=[]
        self.rows=[]
        self.reason=None

    def add(self,raw,links,current):
        if self.reason or not raw:
            self.reason=self.reason or 'empty_page'
            return None
        index=len(self.pages)+1
        target=next_link(current,links,index)
        local={}
        missing=[]
        for topic,status,dated,today in raw:
            item=(status,dated,today)
            if topic is None:
                missing.append(item)
                continue
            key=sha256(topic.encode()).digest()
            if key in local or key in self.seen:
                if local.get(key,self.seen.get(key))!=item:
                    self.reason='conflict'
                    return None
                continue
            local[key]=item
        if missing and index>1:
            self.reason='no_stable_key'
            return None
        if not local and not missing:
            self.reason='repeated_page'
            return None
        items=list(local.values())+missing
        self.seen.update(local)
        self.rows.extend(items)
        self.pages.append(len(items))
        if not links:self.reason='no_next'
        elif not target:self.reason='unsafe_or_repeated_link'
        elif missing:self.reason='no_stable_key'
        elif index>=self.cap:self.reason='cap'
        return None if self.reason else target


class ResponseStatus:
    """Стабильные строковые ключи статуса ответа работодателя."""

    INVITATION = "invitation"
    RESPONSE = "response"
    DISCARD = "discard"
    READ = "read"
    UNKNOWN = "unknown"


    NOT_VIEWED = "not_viewed"


_BADGES = {
    "read": ("просмотрено", "просмотрен", "прочитано", "прочитан", "резюме просмотрено"),
    "not_viewed": ("не просмотрено", "не просмотрен", "не просмотрено работодателем"),
    "invitation": ("приглашение", "приглашен", "приглашена", "приглашен(а) на собеседование", "собеседование", "приглашение на собеседование"),
    "discard": ("отказ", "отказ: не подошли", "отклонено", "отклонен", "вакансия закрыта"),
    "response": ("новое сообщение", "ответ от работодателя", "непрочитано", "непрочитанные сообщения", "работодатель ответил"),
}
_QA = {"negotiations-item-"+key: val for key,val in (
    ("viewed","read"), ("not-viewed","not_viewed"), ("discard","discard"),
    ("interview","invitation"), ("invitation","invitation"))}


def normalize_status(text: str | None, qa: str = "") -> str:
    """Only explicit labels or exact tokens. Keep the existing interview category."""
    label = " ".join((text or "").casefold().replace("ё","е").split())
    if not label:
        return ResponseStatus.UNKNOWN
    matches = {key for key, labels in _BADGES.items() if label in labels}
    matches.update(_QA[k] for k in qa.split() if k in _QA)
    return matches.pop() if len(matches) == 1 else ResponseStatus.UNKNOWN
