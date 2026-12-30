import copy
import re
import unittest
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

from render_complete import (
    REPORT, DEMO, WORK, UNKNOWN, aggregate, cell, formatted_row, validate_demo,
    artifacts, build_complete_html, pin_lines, individual_cards, review_entry, fixture_meta
)


class PreviewParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.article = self.tables = self.scripts = 0
        self.cards = {}
        self.filters = set()
        self.views = set()
        self.ids = set()
        self.external_sources = []

    def handle_starttag(self, tag, attrs):
        self.article += tag == "article"
        self.tables += tag == "table"
        self.scripts += tag == "script"
        attrs_dict = dict(attrs)
        if "id" in attrs_dict:
            self.ids.add(attrs_dict["id"])
        if tag == "article":
            self.cards[attrs_dict["id"]] = attrs_dict
        if tag == "button" and "data-filter" in attrs_dict:
            self.filters.add(attrs_dict["data-filter"])
        if tag == "button" and "data-view" in attrs_dict:
            self.views.add(attrs_dict["data-view"])
        self.external_sources.extend(value for key, value in attrs if key in ("src", "href") and value)


class CompleteTests(unittest.TestCase):
    def test_examples(self):
        validate_demo()
        self.assertEqual(len(WORK), 20)
        self.assertEqual(len(DEMO["reports"]), 7)
        self.assertEqual(len(DEMO["pins"]), 3)

    def test_count_unknown_is_not_zero(self):
        self.assertEqual(aggregate("count", [1, 0, 3]), 4)
        self.assertIsNone(aggregate("count", [1, None, 3]))
        self.assertEqual(cell("count", None), UNKNOWN)
        self.assertEqual(cell("count", 0), "0")

    def test_delta(self):
        self.assertEqual(aggregate("delta", [6, -2, -1]), 3)
        self.assertEqual(cell("delta", -2), "−2")
        self.assertIsNone(aggregate("delta", [6, None, 1]))

    def test_weighted_ratio_and_zero(self):
        values = [{"numerator": 1, "denominator": 2}, {"numerator": 1, "denominator": 8},
                  {"numerator": 0, "denominator": 0}]
        self.assertEqual(cell("ratio", aggregate("ratio", values)), "2/10 · 20,0%")
        self.assertEqual(cell("ratio", values[-1]), "0/0 · —")
        self.assertIsNone(aggregate("ratio", [values[0], None, values[2]]))

    def test_invalid_values_rejected(self):
        with self.assertRaises(ValueError):
            aggregate("count", [5, -1, 3])
        with self.assertRaises(ValueError):
            aggregate("count", [True, 1, 1])
        with self.assertRaises(ValueError):
            aggregate("count", [1, 2])
        with self.assertRaises(ValueError):
            cell("ratio", {"numerator": 10, "denominator": 9})
        with self.assertRaises(ValueError):
            cell("salary_range", {"n": 0, "min": 4, "max": 8})

    def test_salary_ranges_and_unknown(self):
        values = [{"n": 2, "min": 1000, "max": 1700},
                  {"n": 0, "min": None, "max": None}, {"n": 1, "min": 900, "max": 2000}]
        self.assertEqual(aggregate("salary_range", values), {"n": 3, "min": 900, "max": 2000})
        self.assertIsNone(aggregate("salary_range", [values[0], None, values[2]]))
        self.assertEqual(cell("salary_range", values[1]), "— (n=0)")

    def test_totals_last(self):
        for report in DEMO["reports"]:
            for table in report["tables"]:
                for row in table["rows"]:
                    formatted = formatted_row(row)
                    self.assertEqual(len(formatted), 5)
                    self.assertEqual(formatted[-1], cell(row["type"], aggregate(row["type"], row["values"])))
        self.assertEqual(REPORT["total_column"], "Всего")

    def test_pins_are_synthetic(self):
        for pin in DEMO["pins"]:
            self.assertIn("example.invalid", " ".join(pin_lines(pin)))
            self.assertTrue(pin["resume_pdf"].endswith(".pdf"))
            self.assertEqual(len(pin["jobs"]), 2)
        bad = copy.deepcopy(DEMO)
        bad["pins"][0]["resume_url"] = "https://example.com/real"
        with self.assertRaises(ValueError):
            validate_demo(bad)

    def test_pin_has_pdf_and_caption_inside_one_bubble(self):
        html = build_complete_html()
        svg = individual_cards()
        ns = {"s": "http://www.w3.org/2000/svg"}
        for pin in DEMO["pins"]:
            ident = pin["id"]
            body = re.search(r"<article id='"+ident+r"'.*?</article>", html, re.S).group()
            self.assertEqual(body.count("class='bubble pin-document'"), 1)
            self.assertEqual(body.count("class='pdf-attachment'"), 1)
            self.assertEqual(body.count("class='message pin-caption'"), 1)
            self.assertLess(body.index("pdf-attachment"),body.index("pin-caption"))
            self.assertIn(pin["resume_pdf"], body)
            self.assertNotIn(pin["resume_pdf"], " ".join(pin_lines(pin)))
            root = ET.fromstring(svg[f"review-cards/{ident}.svg"])
            text = " ".join(t.text or "" for t in root.findall(".//s:text",ns))
            self.assertIn("PDF · макет вложения", text)
            self.assertIn(pin["resume_pdf"], text)
            self.assertIn("📌 "+pin["profile"], text)

    def test_html_offline_complete(self):
        data = build_complete_html()
        p = PreviewParser()
        p.feed(data)
        self.assertEqual(p.article, 30)
        self.assertEqual(p.tables, sum(len(r["tables"]) for r in DEMO["reports"]))
        self.assertEqual(p.external_sources, [])
        self.assertIn("Данные с аккаунтов HH", data)
        self.assertIn("1️⃣2️⃣", data)
        self.assertEqual(p.scripts, 1)
        self.assertIn("themeToggle", p.ids)
        self.assertIn("mobileToggle", p.ids)
        self.assertEqual(p.filters, {"all", "single", "group"})
        self.assertEqual(p.views, {"all", "work", "rejection", "message", "hr_contact", "invitation", "meeting_change", "test", "offer", "stats", "pins", "rules"})
        for fixture in WORK:
            category, count, _ = fixture_meta(fixture)
            self.assertEqual(p.cards[fixture["id"]]["data-category"], category)
            self.assertEqual(p.cards[fixture["id"]]["data-mode"], "single" if count == 1 else "group")

    def test_svg_valid_and_editable_primitives(self):
        output = artifacts()
        self.assertEqual(len(output), 35)
        ns = {"s": "http://www.w3.org/2000/svg"}
        expected = {
            "figma-vectors/messages.svg": {v["id"] for v in WORK},
            "figma-vectors/statistics.svg": {v["id"] for v in DEMO["reports"]},
            "figma-vectors/pins-rules.svg": {*(v["id"] for v in DEMO["pins"]), "rules"},
        }
        for file, ids in expected.items():
            root = ET.fromstring(output[file])
            groups = {g.get("id") for g in root.findall(".//s:g", ns)}
            self.assertEqual(groups, ids)
            self.assertTrue(root.findall(".//s:rect", ns))
            self.assertTrue(root.findall(".//s:text", ns))
            self.assertEqual(root.findall(".//s:image", ns), [])
            self.assertEqual(root.findall(".//s:script", ns), [])
            self.assertEqual(root.findall(".//s:foreignObject", ns), [])
            w, h = int(root.get("width")), int(root.get("height"))
            for r in root.findall(".//s:rect", ns):
                self.assertLessEqual(float(r.get("x")) + float(r.get("width")), w)
                self.assertLessEqual(float(r.get("y")) + float(r.get("height")), h)

    def test_review_entry_has_every_svg(self):
        svg = individual_cards()
        self.assertEqual(len(svg), 30)
        page = review_entry()
        self.assertEqual(page.count("<details"), 30)
        self.assertEqual(page.count("</details>"), 30)
        self.assertEqual(page.count("| :--- | ---: | ---: | ---: | ---: |"), 11)
        links = set(re.findall(r"\(v1\.4\.0/(review-cards/[A-Z][0-9]{2}\.svg)\)", page))
        self.assertEqual(links, set(svg))
        ns = {"s": "http://www.w3.org/2000/svg"}
        for path, content in svg.items():
            ident = path.split("/")[-1].split(".")[0]
            root = ET.fromstring(content)
            self.assertEqual({g.get("id") for g in root.findall(".//s:g", ns)}, {ident})
            self.assertTrue(root.findall(".//s:text", ns))
            self.assertFalse(root.findall(".//s:image", ns))
            self.assertFalse(root.findall(".//s:script", ns))
            w, h = int(root.get("width")), int(root.get("height"))
            self.assertLessEqual(w, 920)
            self.assertGreaterEqual(h, 100)
            for r in root.findall(".//s:rect", ns):
                self.assertLessEqual(float(r.get("x")) + float(r.get("width")), w)
                self.assertLessEqual(float(r.get("y")) + float(r.get("height")), h)

    def test_group_filter_uses_deduplicated_counts(self):
        sample = {f["id"]: fixture_meta(f) for f in WORK}
        self.assertEqual(sample["R06"][1], 1)
        self.assertEqual(sample["M05"][1], 3)
        self.assertEqual(sample["M06"][1], 12)

    def test_deterministic_artifacts(self):
        self.assertEqual(artifacts(), artifacts())


if __name__ == "__main__":
    unittest.main()
