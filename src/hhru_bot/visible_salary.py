"""Conservative one-page display metrics. No free-text skill inference."""
import re
from collections import Counter

NUMBER=r'(?:[1-9][0-9]{0,8}|[1-9][0-9]{0,2}(?: [0-9]{3}){1,2}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,2})'
SALARY=re.compile(r'(?:(от|до|from|up to) )?('+NUMBER+r')(?: *(?:–|—|-|до|to) *('+NUMBER+r'))? (₽|руб\.|RUB|USD|EUR|€|₸|KZT|BYN)(?:,? (за месяц|в месяц|за смену|за час|per month|per shift|per hour|a month))?(?:,? (на руки|до вычета налогов|before tax|before taxes|after tax|after taxes|net|gross))?',re.I)
CURRENCIES={'₽':'RUB','РУБ.':'RUB','€':'EUR','₸':'KZT'}
UNITS={'за месяц':'месяц','в месяц':'месяц','per month':'месяц','a month':'месяц','за смену':'смена','per shift':'смена','за час':'час','per hour':'час'}
BASES={'на руки':'нетто','до вычета налогов':'брутто','before tax':'брутто','before taxes':'брутто','after tax':'нетто','after taxes':'нетто','gross':'брутто','net':'нетто'}


def salary(text):
    matches=[]
    for line in text.splitlines():
        value=' '.join(line.split())
        m=SALARY.fullmatch(value)
        if m:matches.append(m)
    if len(matches)!=1:
        return None
    prefix,low,high,currency,unit,basis=matches[0].groups()
    prefix=(prefix or '').lower()
    def amount(n):return int(n.replace(' ','').replace(',',''))
    low=amount(low)
    high=amount(high) if high else None
    if high and (high<low or prefix in ('до','up to')):
        return None
    currency=CURRENCIES.get(currency.upper(),currency.upper())
    return (currency,UNITS.get((unit or '').lower(),'?'),BASES.get((basis or '').lower(),'?'),
            None if prefix in ('до','up to') else low,
            high if high or prefix in ('от','from') else low)


def aggregate(cards):
    unique={}
    for key,text,labels,*evidence in cards:
        if not re.fullmatch('[0-9]{1,20}',key):raise ValueError
        pay=salary(text)
        state='parsed' if pay else 'unrecognized' if re.search(r'[₽€₸]|\b(?:RUB|USD|EUR|KZT|BYN)\b',text) else 'missing'
        if evidence:
            marker=evidence[0]
            if marker is not None:
                pay=salary(marker['text'])
                if pay and (pay[0]!=marker['currency'] or set(marker['numbers'])!={x for x in pay[3:] if x is not None}):
                    pay=None
                state='parsed' if pay else 'unrecognized'
        value=(pay,tuple(sorted(set(labels))),state)
        if unique.setdefault(key,value)!=value:
            raise ValueError
    if not unique:raise ValueError
    groups={}
    mentions=Counter()
    for pay,skills,_ in unique.values():
        mentions.update(skills)
        if not pay:continue
        cur,u,b,lo,hi=pay
        g=groups.setdefault((cur,u,b),dict(currency=cur,unit=u,basis=b,count=0,lower=[],upper=[]))
        g['count']+=1
        if lo:g['lower'].append(lo)
        if hi:g['upper'].append(hi)
    for g in groups.values():
        for k in ('lower','upper'):
            v=g.pop(k)
            g[k+'_n']=len(v)
            g[k+'_range']=[min(v),max(v)] if v else None
    return dict(visible=len(cards),unique=len(unique),salary_unknown=sum(p is None for p,_,_ in unique.values()),
                missing=sum(state=="missing" for _,_,state in unique.values()),
                unrecognized=sum(state=="unrecognized" for _,_,state in unique.values()),
                pay=list(groups.values()),skill_mentions=dict(mentions) or None,
                skill_coverage=sum(bool(s) for _,s,_ in unique.values()) or None)
