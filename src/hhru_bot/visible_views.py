import re
from datetime import datetime
NUMBER=r'(?:0|[1-9][0-9]{0,8}|[1-9][0-9]{0,2}(?:[ ,][0-9]{3}){1,2})'
def parse(labels):
    answers=set()
    for text in labels:
        text=' '.join(text.lower().replace('ё','е').split())
        for pattern in [r'^(?:нет новых просмотров|'+NUMBER+r' (?:новых просмотров|новый просмотр|новых просмотра)) *, *('+NUMBER+r') за все время\.?$',
                r'(?:^|[,;·] *)('+NUMBER+r') (?:all[ -](?:the )?time views?|views? (?:for )?all (?:the )?time)\.?$',
                r'(?:^|[,;·] *)(?:all[ -](?:the )?time views?|views? (?:for )?all (?:the )?time)[: ]+('+NUMBER+r')\.?$',
                r'(?:^|[,;·] *)('+NUMBER+r') просмотр(?:ов|а)? за все время\.?$',
                r'(?:^|[,;·] *)за все время[: —-]+('+NUMBER+r') просмотр(?:ов|а)?\.?$',
                r'(?:^|[,;·] *)просмотр(?:ов|а|ы)? за все время[: —-]+('+NUMBER+r')\.?$']:
            match=re.search(pattern,text)
            if match:answers.add(int(re.sub('[ ,]','',match[1])))
    return next(iter(answers)) if len(answers)==1 else None


def validate(meta,record):
    if (meta['visible_resume_cards']!=1 or meta['visible_history_links']!=1 or not meta['matched_own'] or record['source']!='visible_history_summary'
            or record['scope']!='single_resume' or datetime.fromisoformat(record['observed_utc'])<datetime.fromisoformat(meta['observed_utc'])):
        raise ValueError
    labels=record['values']
    total=parse(labels)
    if type(total)!=int or record['all_time'] not in (None,total):raise ValueError
    new=set()
    for text in labels:
        label=text.strip().lower().split(',')[0].strip()
        if label in ('no new views','нет новых просмотров'):new.add(0)
        m=re.fullmatch(r'([0-9][0-9 ]*) (?:new views?|новых просмотров|новый просмотр|новых просмотра)',label)
        if m:new.add(int(m[1].replace(' ','')))
    recent=new.pop() if len(new)==1 else None
    if recent is not None and recent>total:raise ValueError
    return (record['observed_utc'],meta['visible_resume_cards'],total,recent)
