"""Three ordered profile snapshots. Preview has no transport or account access."""
import html
import re
from datetime import datetime
from zoneinfo import ZoneInfo

ALIASES = ('first','second','third')


def esc(value):
    return html.escape(str(value),quote=False)


def table(caption,headers,rows):
    def cells(tag,values):
        return '<tr>'+''.join(f'<{tag}>{esc(x)}</{tag}>' for x in values)+'</tr>'
    return ('<table bordered striped compact><caption>'+esc(caption)+'</caption>'+
            cells('th',headers)+''.join(cells('td',row) for row in rows)+'</table>')


def covered(value,n):
    if not n:return '—'
    return str(value) if n==len(ALIASES) else f'{value} ({n}/{len(ALIASES)})'


def total_cell(values,views=False):
    numbers=[v for v in values if type(v) is int]
    if views and len(numbers)>1:
        return '—'  # no comparable measurement periods for CV views
    return covered(sum(numbers),len(numbers))


def delta_text(n):
    return f'{n:+d}' if n else '0'


def share_text(n,total):
    return f'{100*n/total:.1f}%'.replace('.',',') if total else '—'


def report_table(title,headers,rows):
    order=range(5)
    def reorder(line):
        if len(line)!=5:raise ValueError('column_count')
        return [re.sub(r' ([(][12]/3[)])',r'* \1',str(line[i])) if line[i] is not None else '—' for i in order]
    return table(title,reorder(headers),[reorder(row) for row in rows])


def comparison(metrics,prior,names):
    lines=[]
    for j in range(5):
        cells=[metrics[j][0]]
        shares=[]
        changes=[]
        for i,alias in enumerate(ALIASES):
            total=metrics[0][i+1]
            current=metrics[j][i+1]
            old=prior.get(alias,(None,)*5)[j]
            delta='—'
            if current is not None and old is not None:
                changes.append(current-old)
                delta=delta_text(current-old)
            if j in (1,2,3):
                share='—'
                if total and current is not None:
                    shares.append((current,total))
                    share=share_text(current,total)
                cells.append(share+' / '+delta)
            else:
                cells.append(delta)
        change=covered(delta_text(sum(changes)),len(changes))
        if j in (1,2,3):
            share=share_text(sum(n for n,t in shares),sum(t for n,t in shares))
            cells.append(covered(share,len(shares))+' / '+change)
        else:
            cells.append(change)
        lines.append(cells)
    return report_table('Доля от общего числа / изменение к вчерашнему вечеру',
        ['Показатель']+[names[a] for a in ALIASES]+['Всего'],lines)


def render(data, zone, prior=None):
    TZ=ZoneInfo(zone)
    if set(data)!=set(ALIASES):
        raise ValueError
    docs={a:data[a] for a in ALIASES}
    names={a:data[a]['label'] for a in ALIASES}
    rows=[(names[a],doc['counts']) for a,doc in docs.items()]
    times=[datetime.fromisoformat(d['observed_utc']).astimezone(TZ) for d in docs.values()]
    if len({t.date() for t in times})!=1:
        raise ValueError
    stamp=times[0].strftime('%d.%m.%Y')
    for alias in ALIASES:
        item=data[alias]
        ts=datetime.fromisoformat(item['observed_utc'])
        if ts.utcoffset() is None or item.get('verified') is not True:
            raise ValueError('unverified_source')
        if any(v is not None and (type(v) is not int or v<0) for v in item['counts'].values()):
            raise ValueError('bad_count')
        if item['counts']['Все'] is None:
            raise ValueError('missing_total')
        for field in ('home','lifetime'):
            if item.get(field):
                t=datetime.fromisoformat(item[field]['observed_utc'])
                if t.utcoffset() is None or t.astimezone(TZ).date()!=times[0].date():
                    raise ValueError('stale_sample')
    def metric(k):
        return [k]+[c[k] for _,c in rows]
    metrics=[metric(k) for k in ('Все','Ожидание','Отказ','Собеседование')]
    metrics[0][0]='Всего'
    metrics.append(['Рекомендованные вакансии']+[data[a].get('home',{}).get('recommended') for a in ALIASES])
    for m in metrics:
        m.append(total_cell(m[1:]))
    life=[data[a].get('lifetime',{}) for a in ALIASES]
    if any(life):
        for field,label in (('all_time','Просмотры за всё время'),('new_views','Новые просмотры')):
            values=[r.get(field) for r in life]
            metrics.append([label,*values,total_cell(values)])
        metrics.append(['Просмотры, время']+[datetime.fromisoformat(r['observed_utc']).astimezone(TZ).strftime('%H:%M') if r else '—' for r in life]+['—'])
    metrics.append(['Вкладки, время']+[t.strftime('%H:%M') for t in times]+['—'])
    home_times=[data[a].get('home',{}).get('observed_utc') for a in ALIASES]
    if any(home_times):
        metrics.append(['Главная, время']+[datetime.fromisoformat(t).astimezone(TZ).strftime('%H:%M') if t else '—' for t in home_times]+['—'])
    body='<h1>Данные с аккаунтов HH</h1>'
    body+=report_table('Текущие отклики и резюме · '+stamp,['Показатель']+[name for name,_ in rows]+['Всего'],
            [['—' if v is None else v for v in m] for m in metrics])
    body+=comparison(metrics,prior or {},names)
    periods=[data[a].get('period',{}) for a in ALIASES]
    headers=['Показатель']+[name for name,_ in rows]+['Всего']
    transitions=[]
    for kind,name in [('vacancy','Вакансии'),('topic','Диалоги')]:
        for i,label in enumerate(('совпало','сменили статус','из ожидания в отказ')):
            values=[v.get(kind,(None,)*3)[i] for v in periods]
            if any(n is not None for n in values):
                transitions.append([name+' · '+label,*values,total_cell(values)])
    if transitions:
        body+=report_table('Изменения между наблюдениями',headers,transitions)
    reason_rows=[]
    for field,label in (('closed','Позиция закрыта'),('not_suitable','Не подошли'),('unspecified','Причина не указана'),('unknown','Текст причины недоступен')):
        cells=[]
        pairs=[]
        for alias in ALIASES:
            cohort=data[alias].get('cohort',{})
            count=cohort.get('reasons',{}).get(field)
            visible=cohort.get('visible')
            if count is not None and not (type(count) is int and type(visible) is int and 0<count<=visible<=20):
                raise ValueError('invalid_reason_count')
            if count:pairs.append((count,visible))
            cells.append(f'{count} из {visible}' if count else '—')
        if any(cell!='—' for cell in cells):
            combined=f'{sum(n for n,t in pairs)} из {sum(t for n,t in pairs)}'
            reason_rows.append([label]+cells+[covered(combined,len(pairs))])
    if reason_rows:
        body+=report_table('Метки отказов · первая страница',
            ['Причина']+[name for name,_ in rows]+['Всего'],reason_rows)
    samples=[]
    for a in ALIASES:
        record=data[a].get('market',{})
        if record.get('state')!='verified':
            samples.append(None)
            continue
        observed=datetime.fromisoformat(record['observed_utc'])
        home=datetime.fromisoformat(data[a]['home']['observed_utc'])
        started=datetime.fromisoformat(record.get('started_utc',record['observed_utc']))
        samples.append(record['sample'] if 0<=(started-home).total_seconds()<=150 and 0<=(observed-started).total_seconds()<=1200 else None)
    if any(samples):
        headline=['Рекомендации']+[name for name,_ in rows]+['Всего']
        market_rows=[[label]+[s[k] if s else '—' for s in samples] for k,label in (
            ('unique','Проверено вакансий'),('missing','Сумма не показана'),('unrecognized','Не распознано'))]
        if any(s and 'page_sizes' in s for s in samples):
            market_rows.insert(0,['Всего рекомендаций']+[s.get('homepage_count') if s else '—' for s in samples])
            market_rows.insert(1,['Проверено страниц']+[len(s['page_sizes']) if s and 'page_sizes' in s else '—' for s in samples])
            known=[sum(g['count'] for g in s.get('pay',[])) if s and 'pay' in s else '—' for s in samples]
            market_rows.append(['Зарплата распознана',*known])
            kinds=sorted({(g['currency'],g['unit'],g['basis']) for s in samples if s for g in s.get('pay',[])})
            for cur,unit,basis in kinds:
                market_rows.append([' / '.join((cur,unit,basis))]+[sum(g['count'] for g in s.get('pay',[]) if (g['currency'],g['unit'],g['basis'])==(cur,unit,basis)) if s else '—' for s in samples])
        for row in market_rows:row.append(total_cell(row[1:]))
        body+=report_table('Выборка рекомендаций · сумма по профилям',headline,market_rows)
        if any(s and 'complete' in s for s in samples):
            body+='<p>Полнота: '+', '.join(names[a]+': '+('все рекомендации' if v and v.get('complete') else 'частичный охват' if v else 'нет данных') for a,v in zip(ALIASES,samples))+'</p>'
    skills=[]
    for skill in ('Python','SQL','Git','Docker','Linux','PostgreSQL','Agile','Jira','ERP'):
        values=[(v.get('skill_mentions') or {}).get(skill) if v else None for v in samples]
        if any(type(n) is int for n in values):
            skills.append([skill,*values,total_cell(values)])
    if skills:
        coverage=[v.get('skill_coverage') if v else None for v in samples]
        body+=report_table('Навыки в карточках*',headers,[['С метками',*coverage,total_cell(coverage)],*skills])
    elif any(samples):
        body+='<p>Навыки в карточках не подтверждены.</p>'
    counts=[data[a].get('market',{}).get('saved_visible') for a in ALIASES]
    if any(type(n) is int for n in counts):
        body+=report_table('Сохранённые поиски',['Показатель']+[name for name,_ in rows]+['Всего'],[['Найдено',*['—' if n is None else n for n in counts],total_cell(counts)]])
    if any(periods):
        history=[]
        for key,label in (('visible','Карточек на странице'),('keyed','С однозначным ключом')):
            values=[v.get(key) for v in periods]
            history.append([label,*values,total_cell(values)])
        history.append(['Предыдущий снимок',*[datetime.fromisoformat(v['prior']).astimezone(TZ).strftime('%d.%m %H:%M') if v.get('prior') else '—' for v in periods],'—'])
        body+=report_table('История · первая страница*',headers,history)
        body+='<p>Первое наблюдение задаёт исходное состояние. Сравниваются только совпавшие записи. Время смены статуса неизвестно.</p>'
    body+='<p>Доли показывают текущее распределение статусов. Изменения — разница счётчиков, без подсчёта событий за день. Для итога и рекомендаций указана только разница.</p>'
    body+='<p><b>Снимок текущих значений.</b> * Частичный охват. В скобках указано число профилей. Прочерк — нет подтверждения.</p>'
    if any(life):
        body+='<p>Просмотры за всё время и новые относятся к одному подтверждённому резюме на профиль. Новые — не обязательно за сегодня. Время их отдельной проверки указано в таблице.</p>'
    return body


def deliver_once(db, day, destination, body, verified_client, *, manual=False):
    """Client must verify the configured destination before sending."""
    chat,topic=destination
    if type(chat) is not int or type(topic) is not int or not chat or topic<=0:
        raise ValueError('invalid_destination')
    if not body or not verified_client.verify(chat,topic):
        raise ValueError('unverified_destination')
    slot=('manual/' if manual else 'daily/')+day.isoformat()
    db.execute("""CREATE TABLE IF NOT EXISTS daily_receipts(
        slot TEXT PRIMARY KEY, state TEXT NOT NULL, message_id INTEGER)""")
    with db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute("SELECT 1 FROM daily_receipts WHERE slot=?",(slot,)).fetchone():
            return 'suppressed'
        db.execute("INSERT INTO daily_receipts VALUES(?,'ambiguous',NULL)",(slot,))
    try:
        receipt=verified_client.send(dict(chat_id=chat,message_thread_id=topic,
            rich_message=dict(html=body,skip_entity_detection=True)))
        number=receipt['message_id']
        if (receipt['chat']['id']!=chat or receipt['message_thread_id']!=topic or
                type(number) is not int or number<=0):
            return 'ambiguous'
    except Exception:
        return 'ambiguous'
    with db:
        db.execute("UPDATE daily_receipts SET state='confirmed', message_id=? WHERE slot=?",
                   (number,slot))
    return 'confirmed'


def reconcile(db, day, message_id, *, manual=False):
    """Only after independently checking the message in the configured destination."""
    if type(message_id) is not int or message_id<=0:
        raise ValueError('invalid_receipt')
    slot=('manual/' if manual else 'daily/')+day.isoformat()
    with db:
        cursor=db.execute("""UPDATE daily_receipts SET state='confirmed', message_id=?
            WHERE slot=? AND state IN ('ambiguous','pending') AND message_id IS NULL""",
            (message_id,slot))
        if cursor.rowcount!=1:
            raise ValueError('no_unresolved_slot')


def main():
    import argparse
    import json
    from pathlib import Path
    p=argparse.ArgumentParser(description='Offline daily HTML preview')
    p.add_argument('input',type=Path)
    p.add_argument('--zone',default='UTC')
    args=p.parse_args()
    print(render(json.loads(args.input.read_text(encoding='utf-8')),args.zone))


if __name__=='__main__':
    main()
