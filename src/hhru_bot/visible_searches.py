"""Read only the observed favourites tab. Never guess a legacy URL."""
import re
import time
from urllib.parse import urlsplit, parse_qsl
from datetime import datetime, timezone
from .selector_groups import saved_search as ss

def link(page,safe,stop):
    links=page.locator('a[data-qa="applicant-index-autosearches-link"]:visible')
    links.first.wait_for(timeout=15000)
    safe()
    if links.count()!=1:stop('ambiguous_link')
    url=links.evaluate('a=>a.href')
    u=urlsplit(url)
    if ((u.scheme,u.netloc,u.path,u.fragment)!=('https','hh.ru','/applicant/favorites','')
        or sorted(parse_qsl(u.query,keep_blank_values=True))!=[('hhtmFrom','main'),('tab','searches')]):
        stop('unexpected_link')
    return url

def favorites(page,safe,stop,entries=False):
    from .saved_search import SavedSearchEntry
    title=page.locator('h1:visible').filter(has_text=re.compile('^(Favourites|Избранное)$'))
    tab=page.locator('[data-qa="favorites-tab-searches"][aria-selected="true"]:visible').filter(has_text=re.compile('^(Searches|Поиски)$'))
    items=page.locator(ss.AUTOSEARCH_ITEM).filter(visible=True)
    empty=page.locator('h2[data-qa="title"]:visible').filter(has_text=re.compile('^(Nothing here|Здесь пока ничего нет|Здесь ничего нет)$'))
    block=page.locator('[data-qa="empty-favorites-saved-search-block"]:visible').filter(has_text='Ничего нет')
    pager=page.locator('[data-qa="pager-next"]:visible,[data-qa^="number-pages-"]:visible')
    end=time.monotonic()+15
    prev=None
    while time.monotonic()<end:
        safe()
        state=(title.count(),tab.count(),items.count(),empty.count()+block.count(),pager.count())
        if state==prev and state[:2]==(1,1) and not state[4] and (state[2:4]==(0,1) or state[2]>0 and not state[3]):
            if not entries:
                return dict(observed_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'),visible_saved=state[2],explicit_empty=bool(state[3]))
            result=[]
            for item in items.all():
                name=item.locator(ss.AUTOSEARCH_NAME_CHECKBOX).get_attribute('aria-label',timeout=2000)
                url=item.locator(ss.AUTOSEARCH_URL_LINK).get_attribute('href',timeout=2000)
                if not name or not name.strip():stop('unknown_search')
                result.append(SavedSearchEntry(name=name.strip(),url=url))
            if len(result)!=state[2]:stop('unstable_list')
            return result
        prev=state
        page.wait_for_timeout(500)
    if entries:stop('unknown_search_list')
    return dict(observed_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'),visible_saved=None)
