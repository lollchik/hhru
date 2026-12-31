import os
from pathlib import Path
import subprocess
import sys
import unittest

from hhru_bot.inbox_contact import ContactProof
from hhru_bot.inbox_format import notification, vacancy_link


class Format14(unittest.TestCase):
    def pair(self, index, kind="message"):
        key = str(index)
        stamp = f"2001-02-03T11:0{index}:00Z"
        row = dict(profile="demo", fingerprint=key, state="pending", source="direct_hh",
                   kind=kind, visible_time=stamp, company="A&B", vacancy="<Role>", excerpt="")
        fields = dict(summary="A < B", incoming_verified=True, vacancy_url_verified=True,
                      vacancy_url=f"https://hh.ru/vacancy/{index}", deadline="Friday")
        if kind == "hr_contact":
            address = f"work{index}@example.invalid"
            fields.update(contact=address, contact_name="Demo", contact_proof=ContactProof(
                "demo", key, "direct_hh", kind, stamp, "email", address, "Demo",
                True, True, True, False, True))
        return row, fields

    def test_grouped(self):
        for kind, title in (("message", "💬 Новые сообщения"), ("hr_contact", "❗ Контакты HR")):
            pairs = [self.pair(i, kind) for i in (1, 2, 3)]
            pairs[-1][1].pop("vacancy_url_verified")
            body = notification([r for r, f in pairs], "12:00",
                                {r["fingerprint"]: f for r, f in pairs})
            title_line, *blocks = body.split("\n\n")
            self.assertEqual(title_line, f"<b>3️⃣ {title} · 12:00</b>")
            self.assertEqual(len(blocks), 3)
            for i, block in enumerate(blocks, 1):
                link = f"https://hh.ru/vacancy/{i}" if i < 3 else "Не указана"
                contact = ("<b>👤 Рекрутер:</b> Demo\n"
                           f"<b>📇 Контакт:</b> work{i}@example.invalid\n"
                           if kind == "hr_contact" else "")
                self.assertEqual(block, f"<b>0{i} · 11:0{i}</b>\n"
                                 "<b>🏢 Работодатель:</b> A&amp;B\n"
                                 "<b>💼 Вакансия:</b> &lt;Role&gt;\n"
                                 f"<b>🔗 Ссылка на вакансию:</b> {link}\n"
                                 "<b>📝 Что написали:</b> A &lt; B\n" + contact +
                                 "<b>⏰ Срок:</b> Friday\n"
                                 "<b>✅ Что требуется:</b> Уточнить.\n"
                                 "<b>📥 Источник:</b> HH")

    def test_strict_evidence(self):
        valid = "https://hh.ru/vacancy/1"
        for flag in (1, "true", None, False):
            self.assertEqual(vacancy_link(dict(vacancy_url=valid, vacancy_url_verified=flag)),
                             "Не указана")
        for bad in (None, 1, [], "", "1", "/vacancy/1", "http://hh.ru/vacancy/1",
                    "https://user@hh.ru/vacancy/1", "https://hh.ru:443/vacancy/1",
                    "https://hh.ru.example.invalid/vacancy/1", "https://example.invalid/vacancy/demo-ID",
                    "https://hh.ru/vacancy/０", "https://hh.ru/vacancy/0",
                    valid+"?x=1", valid+"#x", valid+"/", valid+"\n", valid+"%20"):
            self.assertEqual(vacancy_link(dict(vacancy_url=bad, vacancy_url_verified=True)),
                             "Не указана")

    def test_other_types(self):
        for kind in ("invitation", "test", "meeting_change", "offer", "rejection"):
            row, fields = self.pair(1, kind)
            text = notification([row], "12:00", {"1": fields})
            self.assertEqual("<b>🔗 Ссылка на вакансию:</b> https://hh.ru/vacancy/1" in text,
                             kind != "rejection")
            fields.pop("vacancy_url_verified")
            text = notification([row], "12:00", {"1": fields})
            self.assertEqual("🔗 Ссылка на вакансию:</b> Не указана" in text,kind != "rejection")
            self.assertIn("11:01", text)
            for label in text.splitlines()[2:]:
                self.assertRegex(label, r"^<b>[🏢💼🔗📝📌⏰✅📥] [А-Я][а-я ]+:</b> ")

    def test_cli(self):
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
        proc = subprocess.run([sys.executable, "-B", "-m", "hhru_bot.inbox_format", "--dry-run"],
                              env=env, capture_output=True, text=True, check=True)
        self.assertIn("<b>🔗 Ссылка на вакансию:</b> Не указана", proc.stdout)
        self.assertNotIn("https:", proc.stdout)
