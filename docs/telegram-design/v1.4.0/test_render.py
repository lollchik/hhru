import json
import unittest
from pathlib import Path
from render import SPEC, render_messages, count_emoji, build_preview, visible_units, MAX_VISIBLE_UNITS


class DesignTests(unittest.TestCase):
    def setUp(self):
        self.examples = {v["id"]: v for v in json.loads((Path(__file__).with_name("examples.json")).read_text(encoding="utf-8"))}

    def render(self, name):
        fixture = self.examples[name]
        return render_messages(fixture["events"], fixture["time"])

    def test_examples(self):
        self.assertEqual(len(self.examples), 20)
        for key in self.examples:
            self.assertTrue(self.render(key), key)

    def test_refusals(self):
        for key in ("R01", "R02", "R03"):
            self.assertTrue(self.render(key)[0].startswith("<b>❌ Отказ"))
        self.assertTrue(self.render("R04")[0].startswith("<b>2️⃣ ❌ Отказы"))
        self.assertTrue(self.render("R05")[0].startswith("<b>3️⃣ ❌ Отказы"))

    def test_single_message_category(self):
        for key in ("M01", "M02", "M03"):
            self.assertTrue(self.render(key)[0].startswith("<b>💬 Новое сообщение"))
        self.assertTrue(self.render("M04")[0].startswith("<b>2️⃣ 💬 Новые сообщения"))

    def test_duplicate_sources(self):
        one = self.render("R06")[0]
        self.assertTrue(one.startswith("<b>❌ Отказ"))
        self.assertIn("Почта · HH · RABGO", one)
        self.assertTrue(self.render("M05")[0].startswith("<b>3️⃣ 💬 Новые сообщения"))

    def test_no_mixed_categories(self):
        events = self.examples["R04"]["events"] + self.examples["M04"]["events"]
        messages = render_messages(events, "13:30")
        self.assertEqual(len(messages), 2)
        self.assertIn("2️⃣ ❌ Отказы", messages[0])
        self.assertIn("2️⃣ 💬 Новые сообщения", messages[1])
        self.assertNotIn("Компания Е", messages[0])
        self.assertNotIn("Компания А", messages[1])

    def test_multi_digit_and_length(self):
        self.assertEqual(count_emoji(12), "1️⃣2️⃣")
        for msg in self.render("M06"):
            self.assertLessEqual(visible_units(msg), MAX_VISIBLE_UNITS)
        events = [dict(self.examples["M01"]["events"][0], event_id=str(i)) for i in range(40)]
        batches = render_messages(events, "13:30")
        self.assertGreater(len(batches), 1)
        self.assertEqual(sum(m.count("Работодатель:") for m in batches), 40)
        self.assertTrue(all(visible_units(m) <= MAX_VISIBLE_UNITS for m in batches))

    def test_escaping_and_empty(self):
        self.assertEqual(render_messages([], "13:30"), [])
        event = dict(self.examples["M01"]["events"][0], content="<script>&")
        self.assertIn("&lt;script&gt;&amp;", render_messages([event], "13:30")[0])

    def test_conflicting_duplicates(self):
        first = self.examples["M01"]["events"][0]
        with self.assertRaises(ValueError):
            render_messages([first, dict(first, content="another")], "13:30")

    def test_closure_and_explicit_sources(self):
        for kind, reason in SPEC["closure_reasons"].items():
            e = dict(self.examples["R01"]["events"][0], type=kind, content="duplicate", source="invalid", sources=["RABGO"])
            msg = render_messages([e], "13:30")[0]
            self.assertIn("Причина:</b> " + reason, msg)
            self.assertNotIn("Что изменилось", msg)
        self.assertIn("Причина:</b> Не указана", self.render("R01")[0])
        for kind in ("application_viewed", "application_status", "chat_archived"):
            with self.assertRaises(ValueError):
                render_messages([dict(self.examples["R01"]["events"][0], type=kind)], "13:30")
        with self.assertRaises(ValueError):
            render_messages([dict(self.examples["R01"]["events"][0], sources=["HH · почта"])], "13:30")

    def test_hr_contact_is_separate_and_requires_evidence(self):
        c = self.examples["C01"]["events"][0]
        self.assertTrue(self.render("C01")[0].startswith("<b>❗ Контакт HR"))
        self.assertIn("👤 Рекрутер:</b> Демо-рекрутер A", self.render("C01")[0])
        self.assertIn("📇 Контакт:</b> hr-a@example.invalid", self.render("C01")[0])
        self.assertTrue(self.render("C02")[0].startswith("<b>2️⃣ ❗ Контакты HR"))
        with self.assertRaises(ValueError):
            render_messages([{k:v for k,v in c.items() if k != "contact"}], "13:30")
        msgs = render_messages([c, self.examples["M01"]["events"][0]], "13:30")
        self.assertEqual(len(msgs), 2)
        self.assertIn("❗ Контакт HR", msgs[0])
        self.assertIn("💬 Новое сообщение", msgs[1])
        invite = dict(self.examples["O01"]["events"][0], contact="hr@example.invalid")
        msgs = render_messages([invite], "13:30")
        self.assertEqual(len(msgs), 1)
        self.assertIn("📅 Приглашение", msgs[0])
        self.assertIn("Контакт:</b> hr@example.invalid", msgs[0])
        generic = dict(self.examples["M01"]["events"][0], content="Проверьте очередь", sources=["RABGO"])
        self.assertNotIn("❗", render_messages([generic], "13:30")[0])

    def test_every_field_has_stable_emoji(self):
        import re
        for fixture in self.examples.values():
            for msg in self.render(fixture["id"]):
                labels = re.findall(r"<b>([^<>]+):</b>", msg)
                self.assertTrue(labels)
                self.assertTrue(all(label in {emoji+" "+bare for bare,emoji in SPEC["field_emoji"].items()}
                                    for label in labels), labels)

    def test_required_links_known_missing_and_grouped(self):
        self.assertIn("🔗 Ссылка на вакансию:</b> https://example.invalid/vacancy/demo-10", self.render("M01")[0])
        self.assertIn("🔗 Ссылка на вакансию:</b> Не указана", self.render("M02")[0])
        group = self.render("M04")[0]
        self.assertEqual(group.count("🔗 Ссылка на вакансию:"), 2)
        self.assertIn("Не указана", group)
        self.assertEqual(self.render("C02")[0].count("🔗 Ссылка на вакансию:"), 2)
        self.assertNotIn("🔗 Ссылка на вакансию", self.render("R01")[0])
        self.assertIn("🔗 Ссылка на вакансию", self.render("O01")[0])

    def test_invalid_or_unverified_url_never_leaks(self):
        first = self.examples["M01"]["events"][0]
        unsafe = [
            ("https://hh.ru/vacancy/123?token=SECRET", True),
            ("https://hh.ru/chat/123", True),
            ("https://attacker@hh.ru/vacancy/123", True),
            ("https://hh.ru:443/vacancy/123", True),
            ("https://hh.ru/vacancy/123#SECRET", True),
            ("https://hh.ru.evil.invalid/vacancy/123", True),
            ("https://hh.ru/vacancy/123", False),
            ("https://hh.ru/vacancy/123", "true"),
        ]
        for value, verified in unsafe:
            e = dict(first, vacancy_url=value, vacancy_url_verified=verified)
            msg = render_messages([e], "13:30")[0]
            self.assertIn("🔗 Ссылка на вакансию:</b> Не указана", msg)
            self.assertNotIn(value, msg)
        e = dict(first, vacancy_url="https://hh.ru/vacancy/123", vacancy_url_verified=True)
        self.assertIn("🔗 Ссылка на вакансию:</b> https://hh.ru/vacancy/123", render_messages([e], "13:30")[0])

    def test_duplicate_link_evidence_merges_only_proven_and_conflicts(self):
        first = self.examples["M01"]["events"][0]
        missing = dict(first, vacancy_url_verified=False, sources=["Telegram"])
        msg = render_messages([missing, first], "13:30")[0]
        self.assertIn("https://example.invalid/vacancy/demo-10", msg)
        self.assertIn("Telegram · Почта", msg)
        self.assertEqual(msg.count("🔗 Ссылка на вакансию:"), 1)
        other = dict(first, vacancy_url="https://example.invalid/vacancy/demo-x")
        with self.assertRaises(ValueError):
            render_messages([first, other], "13:30")

    def test_preview_version(self):
        preview = build_preview()
        self.assertIn(SPEC["version"], preview)
        self.assertEqual(preview.count("<article>"), 20)


if __name__ == "__main__":
    unittest.main()
