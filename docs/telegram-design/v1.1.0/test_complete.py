import copy
import unittest
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

from render_complete import (
    REPORT, DEMO, WORK, UNKNOWN, aggregate, cell, formatted_row, validate_demo,
    artifacts, build_complete_html, pin_lines
)


class PreviewParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.article = self.tables = 0
        self.external_sources = []

    def handle_starttag(self, tag, attrs):
        self.article += tag == "article"
        self.tables += tag == "table"
        self.external_sources.extend(value for key, value in attrs if key in ("src", "href") and value)


class CompleteTests(unittest.TestCase):
    def test_examples(self):
        validate_demo()
        self.assertEqual(len(WORK), 18)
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
        bad = copy.deepcopy(DEMO)
        bad["pins"][0]["resume_url"] = "https://example.com/real"
        with self.assertRaises(ValueError):
            validate_demo(bad)

    def test_html_offline_complete(self):
        data = build_complete_html()
        p = PreviewParser()
        p.feed(data)
        self.assertEqual(p.article, 28)
        self.assertEqual(p.tables, sum(len(r["tables"]) for r in DEMO["reports"]))
        self.assertEqual(p.external_sources, [])
        self.assertIn("Данные с аккаунтов HH", data)
        self.assertIn("1️⃣2️⃣", data)
        self.assertNotIn("<script", data)

    def test_svg_valid_and_editable_primitives(self):
        output = artifacts()
        self.assertEqual(len(output), 4)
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

    def test_deterministic_artifacts(self):
        self.assertEqual(artifacts(), artifacts())


if __name__ == "__main__":
    unittest.main()
