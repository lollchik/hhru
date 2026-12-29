from unittest import TestCase
import sqlite3

from hhru_bot.visible_snapshot import capture, FILTER_KEYS, LABELS, EN_LABELS, EN_HEADING, HEADING
from hhru_bot.card_observations import history


class Snapshot(TestCase):
    def test_owner_tabs_and_changes(self):
        from playwright.sync_api import sync_playwright
        db=sqlite3.connect(':memory:')
        db.row_factory=sqlite3.Row
        self.addCleanup(db.close)
        with sync_playwright() as pw:
            b=pw.chromium.launch()
            ctx=b.new_context(offline=True)
            ctx.route('**/*',lambda route:route.fulfill(body='<body></body>',content_type='text/html'))
            owner=ctx.new_page()
            owner.goto('https://hh.ru/profile/me')
            owner.set_content('<h1 data-qa="title">Alpha Beta</h1>')
            page=ctx.new_page()
            page.goto('https://hh.ru/applicant/negotiations')
            def grab():
                return capture(db,'sample',owner,page,('Beta','Alpha'),'')
            def markup(en,status,text):
                labels=EN_LABELS if en else LABELS
                values=[12,None,1,None,8,3,None,None]
                tabs=''.join(f'<button role="tab" data-qa="tab_filter_{key}" aria-label="{label} {n or ""}">{label}<br>{n or ""}</button>'
                             for key,label,n in zip(FILTER_KEYS,labels,values))
                page.set_content(f"""<h1>{EN_HEADING if en else HEADING}</h1>{tabs}
                    <div data-qa="negotiations-item"><a href="/vacancy/7">Item</a>
                    <span data-qa="negotiations-tag negotiations-item-{status}">{text}</span></div>""")
            markup(False,'viewed','Просмотрено')
            self.assertEqual(grab()['counts']['Все'],12)
            self.assertIsNone(history(db,'sample',1)[0]['prior_utc'])
            markup(True,'discard','Rejection: position closed')
            self.assertEqual(grab()['reasons'],{'closed':1})
            group=history(db,'sample',1)[0]['groups']['vacancy']
            self.assertEqual(group['changes'][0]['n'],1)
            page.locator('button').first.evaluate("b=>b.setAttribute('aria-label','All 13')")
            with self.assertRaises(ValueError):
                grab()
            owner.set_content('<h1 data-qa="title">Other Person</h1>')
            with self.assertRaisesRegex(ValueError,'owner_mismatch'):
                grab()
            self.assertEqual(db.execute('SELECT count(*) FROM tab_snapshots').fetchone()[0],2)
            b.close()

    def test_exact_status_and_partial_pagination(self):
        from hhru_bot.visible_window import Window, normalize_status, aggregate, next_link
        self.assertEqual(normalize_status('Не просмотрено'),'not_viewed')
        self.assertEqual(normalize_status('Просмотрено'),'read')
        self.assertEqual(normalize_status('Просмотрено','negotiations-item-not-viewed'),'unknown')
        self.assertEqual(normalize_status(''),'unknown')
        start='https://hh.ru/applicant/negotiations'
        window=Window(2)
        row=('7','Отказ',True,False)
        self.assertEqual(window.add([row],['?page=1'],start),start+'?page=1')
        self.assertIsNone(window.add([row],[],start))
        self.assertEqual(window.reason,'repeated_page')
        self.assertEqual(aggregate(window.rows)['total'],1)
        self.assertIsNone(next_link(start,['https://example.invalid/?page=1'],1))
        self.assertIsNone(next_link(start,['?page=1','?page=2'],1))
