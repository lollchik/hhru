from dataclasses import replace
from unittest import TestCase

from hhru_bot.inbox_contact import ContactProof
from hhru_bot.inbox_format import notification
from hhru_bot.work_discovery import classify


def fixture(letter, clock, role, source, summary, action, named=True, kind="hr_contact"):
    key = "demo-contact-"+letter
    address = f"hr-{letter.lower()}@" + "example.invalid"
    name = f"Демо-рекрутер {letter}" if named else None
    ts = "2001-02-03T"+clock+":00Z"
    proof = ContactProof("demo",key,source,kind,ts,"email",address,name,True,True,True,False,True)
    row = dict(profile="demo",fingerprint=key,source=source,kind=kind,visible_time=ts,
               employer="",company="Демо-компания HR "+letter,vacancy=role,state="pending",excerpt="")
    return row,dict(contact=address,contact_name=name,contact_proof=proof,summary=summary,action=action)


def render(*pairs):
    return notification([r for r,f in pairs],"13:30",{r["fingerprint"]:f for r,f in pairs})


class Contacts(TestCase):
    def setUp(self):
        self.row,self.fields = fixture("A","13:26","Backend Developer","direct_hh",
            "Рекрутер просит связаться по рабочей почте.","Написать по указанному рабочему адресу.")
        self.proof = self.fields["contact_proof"]

    def test_c01_event_clock(self):
        self.assertEqual(render((self.row,self.fields)),
            "<b>❗ Контакт HR · 13:26</b>\n\n<b>🏢 Работодатель:</b> Демо-компания HR A\n"
            "<b>💼 Вакансия:</b> Backend Developer\n"
            "<b>🔗 Ссылка на вакансию:</b> Не указана\n<b>📝 Что написали:</b> Рекрутер просит связаться по рабочей почте.\n"
            "<b>👤 Рекрутер:</b> Демо-рекрутер A\n<b>📇 Контакт:</b> hr-a@" "example.invalid\n"
            "<b>✅ Что требуется:</b> Написать по указанному рабочему адресу.\n<b>📥 Источник:</b> HH")

    def test_c02_independently_attributed_positions(self):
        b = fixture("B","13:20","Data Engineer","email","Получен явный рабочий контакт.",
                    "Связаться при заинтересованности.")
        c = fixture("C","13:27","QA Engineer","telegram","Предложили написать на рабочую почту.",
                    "Уточнить детали вакансии.",False)
        self.assertEqual(render(b,c),
            "<b>2️⃣ ❗ Контакты HR · 13:30</b>\n\n<b>01 · 13:20</b>\n"
            "<b>🏢 Работодатель:</b> Демо-компания HR B\n<b>💼 Вакансия:</b> Data Engineer\n"
            "<b>🔗 Ссылка на вакансию:</b> Не указана\n<b>📝 Что написали:</b> Получен явный рабочий контакт.\n"
            "<b>👤 Рекрутер:</b> Демо-рекрутер B\n<b>📇 Контакт:</b> hr-b@" "example.invalid\n"
            "<b>✅ Что требуется:</b> Связаться при заинтересованности.\n<b>📥 Источник:</b> Почта\n\n"
            "<b>02 · 13:27</b>\n<b>🏢 Работодатель:</b> Демо-компания HR C\n"
            "<b>💼 Вакансия:</b> QA Engineer\n"
            "<b>🔗 Ссылка на вакансию:</b> Не указана\n<b>📝 Что написали:</b> Предложили написать на рабочую почту.\n"
            "<b>📇 Контакт:</b> hr-c@" "example.invalid\n"
            "<b>✅ Что требуется:</b> Уточнить детали вакансии.\n<b>📥 Источник:</b> Telegram")
        with self.assertRaises(ValueError):
            render((dict(b[0],source="email/rabgo"),b[1]),c)

    def test_untrusted_or_unbound(self):
        for delta in (dict(incoming=False),dict(recruiter=False),dict(work_channel=False),
                      dict(automated=True),dict(full_message_verified=False),dict(profile="other"),
                      dict(fingerprint="other"),dict(source="pulse"),dict(kind="invitation"),
                      dict(visible_time="unknown"),dict(name="Other"),dict(channel="other")):
            with self.assertRaises(ValueError):
                render((self.row,dict(self.fields,contact_proof=replace(self.proof,**delta))))
        for fields in ({},{"contact_name":"Demo"},dict(self.fields,contact=None),
                       dict(self.fields,contact_proof=None),dict(self.fields,summary=self.proof.address)):
            with self.assertRaises(ValueError):
                render((self.row,fields))

    def test_channels(self):
        for channel,address,valid in (("telegram","@example_demo",True),
                                      ("phone","+"+"1"*10,True),("phone","123",False),
                                      ("telegram","@example_bot",False),("email","invalid",False),
                                      ("email","",False),("email","Contact HR",False)):
            proof = replace(self.proof,channel=channel,address=address)
            pair = self.row,dict(self.fields,contact=address,contact_proof=proof)
            if valid:
                self.assertIn(address,render(pair))
            else:
                with self.assertRaises(ValueError):
                    render(pair)

    def test_primary_category_once(self):
        for kind,icon in (("invitation","📅"),("meeting_change","🔄"),("test_assignment","📝")):
            pair = fixture("X","12:01","Role","direct_hh","Sample","Example",kind=kind)
            text = render(pair)
            self.assertTrue(text.startswith("<b>"+icon))
            self.assertEqual(text.count("<b>📇 Контакт:</b>"),1)
            self.assertNotIn("❗",text)
            with self.assertRaises(ValueError):
                render(pair,pair)

    def test_preview_not_proof(self):
        for preview in ("Contact HR",self.proof.address,"@example_demo"):
            self.assertEqual(classify(dict(preview=preview,discard=False)),"unknown")

    def test_unverified_time(self):
        for stamp in ("unknown","2001-02-03T10:00"):
            with self.assertRaises(ValueError):
                render((dict(self.row,visible_time=stamp),
                        dict(self.fields,contact_proof=replace(self.proof,visible_time=stamp))))

    def test_mock_delivery_boundary(self):
        from pathlib import Path
        import sqlite3
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        from hhru_bot.inbox_scope import Clearance, Scope
        from hhru_bot.inbox_transport import dispatch
        from hhru_bot.work_discovery import schema
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        schema(db)
        row = dict(self.row,observed_utc=self.row["visible_time"])
        db.execute("""INSERT INTO work_events VALUES(:fingerprint,:profile,:observed_utc,
            :visible_time,:company,:vacancy,:excerpt,:kind,:state,:source)""",row)
        db.commit()
        key = row["fingerprint"]
        client = Mock()
        client.verify.return_value = True
        client.post.return_value = (200,dict(ok=True,result=dict(
            message_id=1,message_thread_id=7,chat={"id":-9})))
        with TemporaryDirectory() as tmp:
            policy = dict(chat=-9,topics={"demo":7},zone="UTC",approved_fields={key},
                          reviewed={key:self.fields},folder=Path(tmp),shared=Path(tmp),
                          clearance=lambda p,k:Clearance(Scope.CLEAR,p,k,-9,7,True,False,True,True))
            def send():
                return dispatch(db,"demo",[key],client=client,policy=policy,now=1,approved=True)
            marker = Path(tmp)/"market-halt"
            marker.touch()
            with self.assertRaises(ValueError):
                send()
            client.post.assert_not_called()
            marker.unlink()
            self.assertEqual(send(),"confirmed")
            self.assertEqual(client.post.call_args.args[0]["text"],render((row,self.fields)))
            self.assertEqual(send(),"suppressed")
            client.post.assert_called_once()
