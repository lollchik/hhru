import re
import time
from urllib.parse import urlsplit, parse_qsl
from .home_metrics import MARKERS, parse
from .visible_salary import aggregate
from .search import sel

BUTTON='a[data-qa="applicant-index-search-all-results-button"][role="button"]'


def link(page,home):
    if not home.get('recommended'):return None
    markers=page.evaluate(MARKERS)
    if False in markers or parse(markers)['recommended']!=home['recommended']:return None
    btn=page.locator(BUTTON).filter(visible=True)
    if btn.count()!=1:return None
    url=btn.evaluate('a=>a.href',timeout=1500)
    u=urlsplit(url)
    pairs=parse_qsl(u.query,keep_blank_values=True,strict_parsing=True)
    params=dict(pairs)
    if (u.scheme!='https' or u.netloc!='hh.ru' or u.path!='/search/vacancy' or u.fragment
        or len(pairs)!=3 or set(params)!={'resume','hhtmFromLabel','hhtmFrom'}
        or params['hhtmFromLabel']!='tab_byResume' or params['hhtmFrom']!='main'
        or not re.fullmatch('[a-zA-Z0-9_-]{1,128}',params['resume'])):
        return None
    return url


def results(page,safe,stop):
    cards=page.locator(sel.VACANCY_CARD).filter(visible=True)
    end=time.monotonic()+18
    prev=0
    while True:
        safe()
        n=cards.count()
        if n>0 and n==prev:break
        if time.monotonic()>end:stop('no_stable_card_list')
        prev=n
        page.wait_for_timeout(700)
    rows=cards.evaluate_all("""(cards,selector)=>cards.map(card=>{
      const visible=e=>e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})&&e.getClientRects().length;
      const links=Array.from(card.querySelectorAll(selector)).filter(visible);
      if(links.length!==1)return null;
      const u=new URL(links[0].href);
      if(u.protocol!=='https:'||!(u.hostname==='hh.ru'||u.hostname.endsWith('.hh.ru')))return null;
      const units=[...card.querySelectorAll('data[value]')].filter(e=>visible(e)&&/^[A-Z]{3}$/.test(e.value));
      const span=units.length===1?units[0].closest('span'):null;
      const marker=span?{text:span.innerText,currency:units[0].value,
        numbers:[...span.querySelectorAll('data[value]')].filter(e=>visible(e)&&/^[0-9]+$/.test(e.value)).map(e=>Number(e.value))}
        :units.length?{text:'',currency:'',numbers:[]}:null;
      const lines=card.innerText.split(String.fromCharCode(10)).filter(t=>/[₽€₸]|RUB|USD|EUR|KZT|BYN/.test(t));
      return [u.href,lines.join(String.fromCharCode(10)),marker];
    })""",sel.VACANCY_CARD_TITLE_LINK)
    parsed=[]
    for row in rows:
        if not row or not (match:=re.fullmatch(r'/vacancy/([0-9]+)/?',urlsplit(row[0]).path)):stop('ambiguous_vacancy')
        parsed.append((match[1],row[1],(),row[2],row[0]))
    nav=page.evaluate("""()=>{
     const show=e=>e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})&&e.getClientRects().length;
     const nodes=[...document.querySelectorAll('[data-qa="pager-next"],a[rel="next"]')].filter(show);
     const links=[...new Set(nodes.map(n=>n.matches('a[href]')?n:n.querySelector('a[href]')).filter(n=>n&&show(n)&&!n.closest('[aria-disabled="true"]')).map(n=>n.href))];
     const pages=[...document.querySelectorAll('a[data-qa="pager-page"][href]')].filter(show).map(a=>[a.innerText.trim(),a.href]);
     return {links,pages,next_control:nodes.length};
    }""")
    safe()
    return parsed,nav


def advance(nav,number,initial):
    links=nav['links']
    if not links:
        links=list(set(url for label,url in nav['pages'] if label==str(number+1)))
    if not links:return None
    if len(links)!=1:raise ValueError('ambiguous_pagination')
    u=urlsplit(links[0])
    pairs=parse_qsl(u.query,keep_blank_values=True,strict_parsing=True)
    params=dict(pairs)
    origin=dict(parse_qsl(urlsplit(initial).query))
    if (u.scheme!='https' or u.netloc!='hh.ru' or u.path!='/search/vacancy' or u.fragment or
            params.get('page')!=str(number) or params.get('resume')!=origin.get('resume')
            or len(pairs)!=len(params) or any(k.lower() in ('action','token','redirect','apply','save') for k,v in pairs)):
        raise ValueError('unconfirmed_next_route')
    return links[0]



def recommendations(home, read, max_pages=3):
    """read(url, results) performs guarded navigation in the verified context."""
    if type(max_pages) is not int or not 1<=max_pages<=20:
        raise ValueError('invalid_limit')
    metrics=parse(home.evaluate(MARKERS))
    expected=metrics['recommended']
    initial=link(home,metrics)
    if not initial:raise ValueError('no_selected_link')
    url=initial
    seen=set()
    rows=[]
    sizes=[]
    while url and len(sizes)<max_pages:
        cards,nav=read(url,results)
        fresh={row[0] for row in cards}-seen
        if not fresh:raise ValueError('repeated_page')
        seen.update(fresh)
        rows.extend(row[:4] for row in cards)
        sizes.append(len(cards))
        url=advance(nav,len(sizes),initial)
        if len(seen)>=expected and url:raise ValueError('count_conflict')
    complete=not url and len(seen)==expected and not nav['next_control']
    return dict(aggregate(rows),complete=complete,page_sizes=sizes,homepage_count=expected)
