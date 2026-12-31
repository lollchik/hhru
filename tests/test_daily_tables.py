import sqlite3
from datetime import date
from unittest import TestCase
from unittest.mock import Mock
from hhru_bot.daily_tables import ALIASES, render, deliver_once


class Tables(TestCase):
    def setUp(self):
        self.data={k:dict(label=k,verified=True,observed_utc='2001-02-03T08:00:00+00:00',
                          counts={'Все':10,'Ожидание':5,'Отказ':4,'Собеседование':1})
                   for k in ALIASES}

    def test_preview(self):
        self.data['first']['label']='<Example>'
        self.data['second']['counts']['Отказ']=None
        html=render(self.data,'UTC')
        self.assertIn('&lt;Example&gt;',html)
        self.assertIn('8* (2/3)',html)
        self.assertIn('40,0%* (2/3)',html)
        self.assertNotIn('<img',html)
        self.data['first']['verified']=False
        with self.assertRaises(ValueError):
            render(self.data,'UTC')

    def test_sections(self):
        t=self.data['first']['observed_utc']
        for item in self.data.values():
            item.update(lifetime=dict(observed_utc=t,new_views=1,all_time=25),
                home=dict(observed_utc=t,recommended=4),
                period=dict(visible=8,keyed=6,vacancy=(4,2,1)),
                cohort=dict(visible=8,reasons={'closed':2}),
                market=dict(state='verified',observed_utc=t,saved_visible=0,
                    sample=dict(unique=4,missing=2,unrecognized=1,complete=True,
                        page_sizes=[4],homepage_count=4,skill_coverage=1,
                        skill_mentions={'Git':1},pay=[dict(currency='EUR',unit='hour',basis='net',count=1)])))
        html=render(self.data,'UTC')
        for label in ('Git','EUR / hour / net','Позиция закрыта','Вакансии','Сохранённые поиски','75'):
            self.assertIn(label,html)
        self.data['first']['lifetime']['observed_utc']='2001-02-02T08:00:00+00:00'
        with self.assertRaises(ValueError):
            render(self.data,'UTC')

    def test_receipt(self):
        for result in ('success','timeout','wrong'):
            db=sqlite3.connect(':memory:')
            client=Mock()
            client.send.return_value=dict(message_id=7,chat={'id':-1},message_thread_id=3 if result=='wrong' else 1)
            if result=='timeout':
                client.send.side_effect=TimeoutError
            args=(db,date(2001,2,3),(-1,1),render(self.data,'UTC'),client)
            self.assertEqual(deliver_once(*args),'confirmed' if result=='success' else 'ambiguous')
            self.assertEqual(deliver_once(*args),'suppressed')
            self.assertEqual(client.send.call_count,1)
            db.close()

    def test_next_day_and_manual_receipt(self):
        from hhru_bot.daily_tables import reconcile
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        client=Mock()
        client.send.side_effect=[TimeoutError(),dict(message_id=7,chat={'id':-1},message_thread_id=1)]
        args=((-1,1),render(self.data,'UTC'),client)
        first=date(2001,2,3)
        self.assertEqual(deliver_once(db,first,*args),'ambiguous')
        self.assertEqual(deliver_once(db,first,*args),'suppressed')
        self.assertEqual(deliver_once(db,date(2001,2,4),*args),'confirmed')
        reconcile(db,first,6)
        with self.assertRaises(ValueError):
            reconcile(db,first,8)
        self.assertEqual(deliver_once(db,first,*args),'suppressed')
        self.assertEqual(client.send.call_count,2)
