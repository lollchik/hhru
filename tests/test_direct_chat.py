"""Synthetic, fully local fixtures for the list, open pane, role and clock."""
import unittest
from playwright.sync_api import sync_playwright
from hhru_bot import direct_chat as ui


PAGE = """
<div data-qa="chatik-layout">
<button data-qa="chatik-open-chat-demo" class="chat-cell--a"
 onclick="this.classList.add('chat-cell_selected--x');document.querySelector('section').hidden=false;history.pushState({},'', '/chat/123')">
 <span data-qa="chat-cell-title">Demo Developer</span>
 <span data-qa="chat-cell-subtitle">Demo Employer</span>
 <span data-qa="chat-cell-creation-time">08:00</span>
 <span data-qa="chat-cell-last-message">Example</span>
 <span class="badge--sample">2</span>
</button>
<section data-qa="chatik-opened-chat-demo" hidden>
 <a class="participant-info-link--a">Demo Employer</a>
 <div data-qa="chatik-header-sub-header">
 <span data-qa="chatik-header-vacancy-intention">Vacancy</span>
 <span>Demo Developer</span>
 <a data-qa="chatik-header-vacancy-link" href="https://hh.ru/vacancy/1">
 <span data-qa="chatik-header-vacancy-link-text">Go</span></a>
 </div>
 <div data-qa="chat-marker-label-text">Today</div>
 <div data-qa="chatik-chat-message-demo">
 <div data-qa="chat-bubble-message"><span data-qa="chat-bubble-avatar">D</span>
 <span data-qa="chat-bubble-text">Example</span>
 <span data-qa="chat-bubble-display-time">08:00</span></div></div>
</section>
</div>"""


class Direct(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine=sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        browser=engine.chromium.launch()
        cls.addClassCleanup(browser.close)
        cls.page=browser.new_page(offline=True)
        cls.page.route("**/*",lambda route:route.fulfill(body=PAGE,content_type="text/html"))

    def setUp(self):
        self.page.goto(ui.LIST)
        self.row,=ui.rows(self.page,lambda:None)

    def test_header_go_is_a_control(self):
        self.assertEqual(self.row["badge"],2)
        ui.open_row(self.page,lambda:None,self.row)
        route,link,items=ui.read_open(self.page,lambda:None,self.row)
        self.assertTrue(route.endswith("/123"))
        self.assertEqual(link,"https://hh.ru/vacancy/1")
        self.assertEqual(items[0]["role"],"incoming")
        self.assertEqual(items[0]["day"],"Today")
        self.assertEqual(items[0]["text"],"Example")
        for selector in ("section div[data-qa=chatik-header-sub-header] span:nth-child(2)", "section a.participant-info-link--a"):
            original=self.page.locator(selector).first.inner_text()
            self.page.locator(selector).first.evaluate("e=>e.innerText='Other'")
            with self.assertRaises(ui.Incomplete):
                ui.snapshot(self.page,lambda:None,self.row)
            self.page.locator(selector).first.evaluate("(e,s)=>e.innerText=s",original)

    def test_unread_divider_preserves_known_date(self):
        ui.open_row(self.page,lambda:None,self.row)
        loc=self.page.locator('[data-qa="chat-marker-label-text"]')
        loc.evaluate("e=>{const d=e.cloneNode(); d.innerText='Новые сообщения'; e.after(d)}")
        self.assertEqual(ui.snapshot(self.page,lambda:None,self.row)[2][0]["day"],"Today")
        loc.first.evaluate("e=>e.remove()")
        self.assertEqual(ui.snapshot(self.page,lambda:None,self.row)[2][0]["day"],"")

    def test_selection_changed(self):
        self.row["preview"]="different"
        with self.assertRaises(ui.Incomplete):
            ui.open_row(self.page,lambda:None,self.row)
        self.assertEqual(self.page.url,ui.LIST)

    def test_read_to_delivery(self):
        self.read_to_delivery(False)

    def test_notice_already_read_on_phone(self):
        self.read_to_delivery(True)

    def read_to_delivery(self,notice):
        import json, sqlite3, tempfile
        from contextlib import closing
        from pathlib import Path
        from datetime import datetime, timezone, timedelta
        from hhru_bot import direct_monitor as monitor
        from hhru_bot import notification_worker as worker
        from hhru_bot.telegram_local import Route
        now=datetime(2026,1,1,7,59,3,tzinfo=timezone.utc)
        facts=dict(owner_check="exact_name",name_match=True,contact_clear=True,owner_http=200)
        saved=[]
        calls=[]
        body="Example of a work message. Can we call?" if notice else "Example"
        def display():
            self.page.goto(ui.LIST)
            if notice:
                self.page.evaluate("""body=>{
                    document.querySelector('.badge--sample').remove()
                    document.querySelector('[data-qa=chat-marker-label-text]').innerText='1 January 2026'
                    document.querySelector('[data-qa=chat-cell-last-message]').innerText='Example of a work…'
                    const text=document.querySelector('[data-qa=chat-bubble-text]')
                    const label=document.createElement('span')
                    label.setAttribute('data-qa','chat-bubble-label')
                    label.innerText='HH'
                    text.before(label)
                    text.innerText=body
                }""",body)
        def record(profile, row, route, items):
            saved.append(items)
        reg=worker.Registry(-900,90,"DemoBot",80,(Route(11,"P1",frozenset({201})),))
        config=dict(chat=-900,bot=90,topics={"demo":11},exclusive_after=int(now.timestamp())-60)
        def api(method, body):
            if method=="sendMessage":
                calls.append(body)
                return dict(chat={"id":-900},message_thread_id=11,message_id=123,**{"from":{"id":90}})
            return dict(getMe=dict(id=90,username="DemoBot",is_bot=True,can_read_all_group_messages=False),
                getWebhookInfo=dict(url=""),getChat=dict(id=-900,type="supergroup",is_forum=True),
                getChatAdministrators=[dict(status="creator",user=dict(id=201,is_bot=False))],
                getChatMemberCount=2)[method]
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/"dot-inbox"
            shared=root/"hh-daily"
            for d in (folder,shared):
                d.mkdir(mode=0o700)
            for name in ("global","discovery"):
                (shared/(name+".lock")).touch(mode=0o600)
            path=folder/"discovery.sqlite3"
            path.touch(mode=0o600)
            with closing(sqlite3.connect(path)) as db:
                def step():
                    return monitor.collect(self.page,lambda:None,db,"demo",owner=facts,
                                           archive=record,clock=lambda:now,max_scrolls=0)
                self.page.locator('[data-qa=chat-cell-creation-time]').evaluate("e=>e.innerText='07:56'")
                self.assertEqual(step()["baseline"],1)
                self.assertFalse(saved)
                now+=timedelta(minutes=3)
                display()
                result=step()
                self.assertEqual(result["pending"],1)
                self.assertEqual(saved[0][0]["text"],body)
                self.assertEqual(result["without_badge" if notice else "with_badge"],1)
                now+=timedelta(minutes=2)
                display()
                self.assertEqual(step()["unchanged"],1)
                self.assertEqual(len(saved),1)
            for name,value in [("routes.json",config["topics"]),
                 ("discovery-last.json",dict(result="success",reason="complete",per_profile={"demo":result}))]:
                p=folder/name
                p.touch(mode=0o600)
                p.write_text(json.dumps(value))
            def send():
                return worker.run(root,reg,config,lambda:api,lambda:now.timestamp())
            self.assertEqual(send(),"confirmed")
            self.assertEqual(send(),"no_eligible_event")
            self.assertEqual(len(calls),1)
            self.assertIn(body,calls[0]["text"])
            self.assertEqual(calls[0]["message_thread_id"],11)

    def test_role(self):
        empty=dict(own=False,receipt=False,system=False,peer=False,avatar=False)
        for changes,expected in [({},"unknown"),({"avatar":True},"incoming"),
                ({"receipt":True},"own"),({"avatar":True,"system":True},"system"),
                ({"receipt":True,"avatar":True},"unknown")]:
            self.assertEqual(ui.role(dict(empty,**changes)),expected)

class VirtualList(unittest.TestCase):
    def walk(self, *windows):
        from unittest.mock import patch, Mock
        views=[[dict(employer="Demo",title=str(n),clock="01:00",preview=str(n))
                for n in numbers] for numbers in windows]
        page=Mock()
        page.locator.return_value.count.return_value=len(views[0])
        sequence=[views[0]]
        for before,after in zip(views,views[1:]):
            sequence.extend([before,after])
        with patch.object(ui,"rows",side_effect=sequence):
            found=[]
            end=ui.walk(page,lambda:None,found.extend,max_scrolls=len(windows)-1)
        return end,[r["title"] for r in found]

    def test_overlap(self):
        self.assertEqual(self.walk([1,2,3],[2,3,4],[4,5,6]),("cap",list("123456")))
        self.assertEqual(self.walk([1,2],[1,2]),("no_progress",list("12")))

    def test_gap_and_ambiguous_window(self):
        self.assertEqual(self.walk([1,2],[4,5]),("list_changed",list("12")))
        self.assertEqual(self.walk([1,2],[2,2]),("ambiguous_list",list("12")))
        self.assertEqual(self.walk([1,2],[2,3],[3,1]),("list_changed",list("123")))

    def test_unambiguous_head_survives_duplicate_tail(self):
        self.assertEqual(self.walk([1,2,2]), ("ambiguous_list",["1"]))

    def test_virtual_tail_and_diagnostics(self):
        from unittest.mock import patch, Mock
        page=Mock()
        page.locator.return_value.count.return_value=20
        items=[dict(employer="Demo",title=str(n),clock="01:00",preview=str(n))
               for n in range(25)]
        windows=[]
        found=[]
        with patch.object(ui,"rows",side_effect=[items[:20],items[:20],items[5:]]):
            self.assertEqual(ui.walk(page,lambda:None,found.extend,max_scrolls=1,
                                     windows=windows),"cap")
        page.locator.return_value.nth.assert_called_once_with(19)
        self.assertEqual(windows,[[20,0,0],[20,15,0]])
        self.assertEqual(found,items)
        found.clear()
        with patch.object(ui,"rows",side_effect=[items[:18],items[:20]]):
            self.assertEqual(ui.walk(page,lambda:None,found.extend,max_scrolls=1),"cap")
        self.assertEqual(found,items[:20])

    def test_partial_index_never_authorizes_opening(self):
        from unittest.mock import patch, Mock
        page=Mock()
        page.locator.return_value.count.return_value=5
        def view(numbers):
            return [dict(employer="Demo",title=str(n),clock="01:00",preview=str(n))
                    for n in numbers]
        a,b,c=view([1,2,3,4,5]),view([3,4,5,1,6]),view([5,1,6,7,8])
        visits,index=[],[]
        with patch.object(ui,"rows",side_effect=[a,a,b,b,c]):
            self.assertEqual(ui.walk(page,lambda:None,visits.extend,max_scrolls=2,
                                     index_only=index.extend),"cap")
        self.assertEqual(visits,a)
        self.assertEqual(index,view([6,7,8]))
        for conflict in ([5,1,8,7,6],[1,1,6,7,8],[6,7,8,9,10]):
            with patch.object(ui,"rows",side_effect=[a,a,view(conflict)]):
                self.assertEqual(ui.walk(page,lambda:None,lambda _:None,max_scrolls=1,
                                         index_only=self.fail),"list_changed")


class History(unittest.TestCase):
    def test_exact_vacancy_without_tracking(self):
        public="https://hh.ru/vacancy/123"
        for suffix in ("","/","?from=sample#abc","/#example","?query=ignored"):
            self.assertEqual(ui.vacancy_url(public+suffix),public)
        for bad in ("http://hh.ru/vacancy/123","https://hh.ru:443/vacancy/123",
                    "https://hh.ru@example.invalid/vacancy/123","https://user@hh.ru/vacancy/123",
                    public+"//",public+"/extra",public+"%20",public+"\n",None,""):
            with self.assertRaises(ui.Incomplete):
                ui.vacancy_url(bad)

    def test_utc_dates_and_reply_after_incoming(self):
        from datetime import datetime, timezone, timedelta
        from hhru_bot import direct_events as ev, direct_monitor as monitor
        now=datetime(2026,1,1,0,2,tzinfo=timezone.utc)
        for day in ("Yesterday","Вчера","31 декабря 2025","December 31, 2025"):
            self.assertEqual(ev.dated("23:59",day,now),now-timedelta(minutes=3))
        for day in ("","31 декабря 2024","unknown","Today","завтра"):
            self.assertIsNone(ev.dated("23:59",day,now))
        before=dict(day="Yesterday",time="23:59",role="incoming",text="Earlier")
        after=dict(day="Сегодня",time="00:00",role="incoming",text="Later")
        reply=dict(after,time="00:01",role="own")
        changes=monitor.message_candidates(dict(clock="00:01"),[before,after,reply],
                                           now-timedelta(minutes=8),now)
        self.assertEqual(list(changes),[before,after])

    def test_unbadged_change_requires_new_evidence(self):
        from datetime import datetime, timezone, timedelta
        from contextlib import closing
        import sqlite3
        from hhru_bot import direct_events as ev
        now=datetime(2026,1,1,12,10,tzinfo=timezone.utc)
        since=now-timedelta(minutes=30)
        row=dict(employer="Demo",title="Test",clock="11:50",preview="Hi",badge=None)
        with closing(sqlite3.connect(":memory:")) as db,db:
            ev.init(db)
            self.assertTrue(ev.changed(db,"demo",row,since,now))
            ev.checkpoint(db,"demo",[row],now,since)
            self.assertFalse(ev.changed(db,"demo",row,since,now))
            self.assertTrue(ev.changed(db,"demo",dict(row,preview="New"),since,now))
            for other in (dict(row,ambiguous=True,badge=1),dict(row,clock="11:35"),
                          dict(row,clock="Yesterday"),dict(row,clock="12:12")):
                self.assertFalse(ev.changed(db,"demo",other,since,now))

    def test_index_rotation_and_metadata_budget(self):
        from datetime import datetime, timedelta, timezone
        from contextlib import closing
        import sqlite3
        from hhru_bot import direct_events as events
        start=datetime(2026,1,1,7,59,3,tzinfo=timezone.utc)
        with closing(sqlite3.connect(":memory:")) as db,db:
            events.init(db)
            row=dict(title="Demo role",employer="Sample",clock="08:05",preview="PRIVATE",badge=2)
            events.checkpoint(db,"p2",[row],start,start)
            for i in range(51):
                cur=dict(row,title=f"sample {i}")
                events.checkpoint(db,"p1",[cur,dict(row,badge=None)],start+timedelta(minutes=i),
                                  start,report={"incoming":3})
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_passes").fetchone()[0],48)
            self.assertNotIn("PRIVATE",str(list(db.iterdump())))
            self.assertEqual(db.execute("SELECT profile,vacancy,unread FROM chat_index ORDER BY profile").fetchall(),
                             [("p1","sample 50",2),("p2","Demo role",2)])

    def test_message_date_and_age_bound(self):
        from datetime import datetime, timezone, timedelta
        from hhru_bot import direct_monitor as monitor
        now=datetime(2026,1,1,8,2,3,tzinfo=timezone.utc)
        row=dict(clock="08:00")
        item=dict(day="Today",time="08:00",role="incoming",text="Demo")
        def candidates(*items):
            return list(monitor.message_candidates(row,items,now-timedelta(hours=2),now))
        self.assertEqual(candidates(dict(item,day="Yesterday"),dict(item,time="07:00"),
                                    dict(item,role="own"),item),[item])
        for bad in [dict(item,day=""),dict(item,day="Yesterday"),dict(item,time="09:10")]:
            with self.assertRaises(ui.Incomplete):
                candidates(bad)
