from unittest import TestCase
from hhru_bot.visible_market import recommendations, advance
from hhru_bot.visible_salary import aggregate, salary
from hhru_bot.visible_views import validate, parse
from hhru_bot.visible_searches import favorites


class Market(TestCase):
    def test_pay(self):
        rows=[('1','from 5 000 ₽ per month, before tax',['Example']),
              ('2','up to 6 000 ₽ per month, after taxes',[]),
              ('3','10 – 16 USD per hour, gross',[]),
              ('4','',[]),('5','? EUR',[])]
        sample=aggregate(rows+[rows[0]])
        self.assertEqual(sample['unique'],5)
        self.assertEqual(len(sample['pay']),3)
        self.assertEqual((sample['missing'],sample['unrecognized']),(1,1))
        self.assertEqual(sample['skill_mentions'],{'Example':1})
        self.assertEqual(salary(rows[1][1])[-2:],(None,6000))
        self.assertEqual(salary(rows[0][1])[-2:],(5000,None))
        with self.assertRaises(ValueError):
            aggregate(rows+[('1','',[])])

    def test_views(self):
        stamp='2001-02-03T11:10:00+00:00'
        meta=dict(visible_resume_cards=1,visible_history_links=1,matched_own=True,observed_utc=stamp)
        record=dict(source='visible_history_summary',scope='single_resume',observed_utc=stamp,
                    values=['13 новых просмотров, 218 за всё время'],all_time=None)
        self.assertEqual(validate(meta,record)[2:],(218,13))
        self.assertEqual(parse(['No new views, 322 all the time views']),322)
        self.assertIsNone(parse(['Views 19 + 19']))
        with self.assertRaises(ValueError):
            validate(dict(meta,matched_own=False),record)

    def test_guard(self):
        with self.assertRaises(ValueError):
            advance(dict(links=['https://example.invalid/search/vacancy?page=1']),1,'')
        with self.assertRaises(ValueError):
            recommendations(None,None,0)

    def test_visible(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b=pw.chromium.launch()
            p=b.new_context(offline=True).new_page()
            p.set_content("""<h1>Избранное</h1><button data-qa="favorites-tab-searches"
                aria-selected="true">Поиски</button>
                <div data-qa="empty-favorites-saved-search-block"><h2>Ничего нет</h2></div>""")
            self.assertEqual(favorites(p,lambda:None,self.fail)['visible_saved'],0)
            p.set_content("""<a role="tab" data-qa="vacancy-search-presets_recommended"
                aria-selected="true">For you</a>
                <a role="button" data-qa="applicant-index-search-all-results-button"
                href="https://hh.ru/search/vacancy?resume=sample&hhtmFromLabel=tab_byResume&hhtmFrom=main">View 2 vacancies</a>""")
            def read(url,parser):
                n=2 if 'page=1' in url else 1
                card=f"""<div data-qa="vacancy-serp__vacancy"><a data-qa="serp-item__title"
                    href="https://hh.ru/vacancy/{n}">Example</a></div>"""
                if n==1:
                    card+='<a data-qa="pager-next" href="https://hh.ru/search/vacancy?resume=sample&page=1">Next</a>'
                page=p.context.new_page()
                page.set_content(card)
                return parser(page,lambda:None,self.fail)
            self.assertFalse(recommendations(p,read,1)['complete'])
            self.assertTrue(recommendations(p,read,2)['complete'])
            b.close()
