"""Only aggregate visible labels. No link traversal."""
import re
import time
from datetime import datetime, timezone

HOME='https://hh.ru/'
MARKERS="""() => {
 const take=(s,selected=false)=>{
   const nodes=Array.from(document.querySelectorAll(s)).filter(e=>e.getClientRects().length&&e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}));
   if(nodes.length>1)return false;
   if(!nodes.length)return null;
   const node=nodes[0];
   if(selected && node.getAttribute('aria-selected')!=='true')return null;
   return node.innerText.trim().replace(/\\s+/gu,' ');
 };
 return [take('a[data-qa="applicant-index-resume-views-link"]'),
         take('a[data-qa="vacancy-search-presets_recommended"][role="tab"]',true),
         take('a[data-qa="applicant-index-search-all-results-button"][role="button"]')];
}"""
NUMBER=r'(0|[1-9]\d{0,8}|[1-9]\d{0,2}(?: \d{3}){1,2})'


def parse(values):
    if False in values:
        raise ValueError
    v,tab,link=values
    def number(pattern,text):
        match=re.fullmatch(pattern,text or '',re.ASCII)
        return int(match[1].replace(' ','')) if match else None
    views=number(r'CV views \+?'+NUMBER,v)
    rec=number('View '+NUMBER+' vacancies',link) if tab=='For you' else None
    if views is None:
        views=number(r'Просмотры резюме \+?'+NUMBER,v)
    if tab=='Для вас':
        rec=number(r'(?:Посмотреть|Показать) '+NUMBER+r' ваканс(?:ию|ии|ий)',link)
    return dict(cv_views=views,recommended=rec)
