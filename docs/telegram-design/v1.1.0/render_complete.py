#!/usr/bin/env python3
"""Build a portable review kit from the v1.1.0 contracts. Offline; no publishing."""
import argparse
import html
import json
import re
import textwrap
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from render import SPEC, render_messages, build_preview

HERE = Path(__file__).resolve().parent
REPORT = json.loads((HERE / "report_contract.json").read_text(encoding="utf-8"))
DEMO = json.loads((HERE / "report_examples.json").read_text(encoding="utf-8"))
WORK = json.loads((HERE / "examples.json").read_text(encoding="utf-8"))
LAYOUT = SPEC["layout"]
UNKNOWN = REPORT["missing_value"]


def number(value):
    return f"{value:,}".replace(",", " ")


def integer(value, *, signed=False):
    if type(value) is not int or (not signed and value < 0):
        raise ValueError(f"Invalid integer: {value!r}")
    return value


def validate_value(kind, value):
    if value is None:
        return
    if kind in ("count", "delta"):
        integer(value, signed=kind == "delta")
    elif kind == "ratio":
        if not isinstance(value, dict) or set(value) != {"numerator", "denominator"}:
            raise ValueError("Invalid ratio")
        n, d = (integer(value[k]) for k in ("numerator", "denominator"))
        if n > d:
            raise ValueError("Numerator exceeds observed denominator")
    elif kind == "salary_range":
        if not isinstance(value, dict) or set(value) != {"n", "min", "max"}:
            raise ValueError("Invalid salary range")
        n = integer(value["n"])
        if n == 0:
            if value["min"] is not None or value["max"] is not None:
                raise ValueError("Empty salary sample cannot have bounds")
        elif integer(value["min"]) > integer(value["max"]):
            raise ValueError("Reversed salary bounds")
    else:
        raise ValueError(f"Unknown metric kind: {kind}")


def aggregate(kind, values):
    """The total is unknown whenever any constituent profile is unknown."""
    if kind not in REPORT["row_types"] or len(values) != len(REPORT["profiles"]):
        raise ValueError("Unknown row type or wrong profile count")
    for value in values:
        validate_value(kind, value)
    if any(v is None for v in values):
        return None
    if kind in ("count", "delta"):
        return sum(values)
    if kind == "ratio":
        return {key: sum(v[key] for v in values) for key in ("numerator", "denominator")}
    n = sum(v["n"] for v in values)
    observed = [v for v in values if v["n"]]
    return {"n": n, "min": min((v["min"] for v in observed), default=None),
            "max": max((v["max"] for v in observed), default=None)}


def cell(kind, value):
    validate_value(kind, value)
    if value is None:
        return UNKNOWN
    if kind == "count":
        return number(value)
    if kind == "delta":
        return ("+" if value > 0 else "") + number(value).replace("-", "−")
    if kind == "ratio":
        n, d = (value[k] for k in ("numerator", "denominator"))
        pct = f"{100 * n / d:.1f}".replace(".", ",") + "%" if d else UNKNOWN
        return f"{number(n)}/{number(d)} · {pct}"
    if kind == "salary_range":
        if value["n"] == 0:
            return f"{UNKNOWN} (n=0)"
        return f"{number(value['min'])}–{number(value['max'])} (n={number(value['n'])})"
    raise ValueError(kind)


def formatted_row(row):
    values = row["values"]
    kind = row["type"]
    return [row["label"], *(cell(kind, v) for v in values),
            cell(kind, aggregate(kind, values))]


def validate_demo(demo=DEMO):
    if [r["id"] for r in demo["reports"]] != [s["id"] for s in REPORT["sections"]]:
        raise ValueError("Missing or reordered report templates")
    if [p["profile"] for p in demo["pins"]] != REPORT["profiles"]:
        raise ValueError("Missing or reordered profile pin templates")
    for pin in demo["pins"]:
        if not re.fullmatch(r"https://example\.invalid/resume/demo-[abc]", pin["resume_url"]):
            raise ValueError("Pins must have synthetic resume URLs")
    for report, section in zip(demo["reports"], REPORT["sections"]):
        if [t["id"] for t in report["tables"]] != section["tables"]:
            raise ValueError(f"Missing or reordered tables in {section['id']}")
        for table in report["tables"]:
            if not table["rows"] or len({r["key"] for r in table["rows"]}) != len(table["rows"]):
                raise ValueError("Empty table or duplicate metric key")
            for row in table["rows"]:
                formatted_row(row)
    # Check arithmetic in the example, not inference about real account data.
    by_id = {r["id"]: r for r in demo["reports"]}
    stock = {r["key"]: r["values"] for r in by_id["S01"]["tables"][0]["rows"]}
    assert stock["all"] == [sum(row) for row in zip(stock["waiting"], stock["refused"], stock["interview"])]
    reasons = {r["key"]: r["values"] for r in by_id["S03"]["tables"][0]["rows"]}
    assert reasons["known"] == [sum(row) for row in zip(reasons["other_candidate"], reasons["position_closed"])]
    assert reasons["total"] == [sum(row) for row in zip(reasons["known"], reasons["unknown"], reasons["unavailable"])]
    coverage, counts, ranges = by_id["S04"]["tables"]
    c = {r["key"]: r["values"] for r in coverage["rows"]}
    assert c["recommended"] == c["scanned"]
    assert c["scanned"] == [sum(row) for row in zip(c["salary_parsed"], c["salary_absent"], c["salary_unparsed"])]
    assert c["salary_parsed"] == [sum(row) for row in zip(*(r["values"] for r in counts["rows"]))]
    for count, range_row in zip(counts["rows"], ranges["rows"]):
        assert count["values"] == [v["n"] for v in range_row["values"]]
    skills_coverage, skills = by_id["S05"]["tables"]
    sample = skills_coverage["rows"][1]["values"]
    for row in skills["rows"]:
        assert all(v is None or v <= n for v, n in zip(row["values"], sample))


def headings():
    return ["Показатель", *REPORT["profiles"], REPORT["total_column"]]


def table_html(table):
    th = "".join(f"<th scope='col'>{html.escape(value)}</th>" for value in headings())
    body = []
    for row in table["rows"]:
        label, *values = formatted_row(row)
        body.append("<tr><th scope='row'>" + html.escape(label) + "</th>" +
                    "".join("<td>" + html.escape(value) + "</td>" for value in values) + "</tr>")
    return (f"<h4>{html.escape(table['title'])}</h4><div class='table-scroll'><table>"
            f"<thead><tr>{th}</tr></thead><tbody>{''.join(body)}</tbody></table></div>")


def pin_lines(pin):
    return [
        f"📌 {pin['profile']}",
        f"Резюме: {pin['title']}",
        f"Уровень: {pin['level']}",
        f"Специализация: {pin['summary']}",
        f"Ссылка: {pin['resume_url']}",
        "Тема: только рабочие события этого профиля.",
        "Ежедневные общие таблицы — в теме статистики.",
    ]


def build_complete_html():
    validate_demo()
    original = build_preview()
    styles = """
    .stats{display:grid;grid-template-columns:1fr;gap:16px;margin:16px 0}
    .report-card{padding:18px}.report-card h3{margin:8px 0;font-size:19px}
    .report-card h4{margin:18px 0 8px;font-size:15px;color:#e9f1fb}
    .table-scroll{overflow:auto;border:1px solid #31475b;border-radius:10px}
    table{width:100%;border-collapse:collapse;min-width:670px;font-size:13px;font-variant-numeric:tabular-nums}
    th,td{padding:10px 12px;border-bottom:1px solid #31475b;vertical-align:middle}
    thead th{color:#86c8f6;background:#202f3d;text-align:right}
    thead th:first-child,tbody th{text-align:left} tbody th{font-weight:500;max-width:260px}
    td{text-align:right} td:last-child{font-weight:700;color:#e9f1fb;background:#202f3d}
    tr:last-child th,tr:last-child td{border-bottom:0}
    .rule-list{display:grid;gap:8px;color:#c8d7e5;line-height:1.55}
    """
    original = original.replace("</style>", styles + "</style>", 1)
    original = original.replace("18 шаблонов. Только демо-данные. Отказы и сообщения не объединяются.",
                                "18 рабочих сценариев · 7 отчётов · 3 закрепа. Только демо-данные. Отказы и сообщения не объединяются.", 1)
    reports = []
    for report, section in zip(DEMO["reports"], REPORT["sections"]):
        reports.append(
            f"<article class='report-card'><p class='label'>{report['id']} · ДЕМО</p>"
            f"<h3>{html.escape(section['title'])}</h3>"
            f"<p class='intro'>{html.escape(REPORT['source_label'])} · {html.escape(DEMO['date'])}<br>"
            f"{html.escape(report['period'])}</p>"
            + "".join(table_html(t) for t in report["tables"]) +
            f"<p class='meta'>{html.escape(report['note'])}</p></article>")
    pins = []
    for pin in DEMO["pins"]:
        lines = pin_lines(pin)
        pins.append(f"<article><p class='label'>{pin['id']} · ДЕМО</p><div class='bubble'>"
                    f"<b>{html.escape(lines[0])}</b>\n" + "\n".join(html.escape(v) for v in lines[1:])
                    + "</div><p class='meta'>Синтетический закреп</p></article>")
    rules = "".join(f"<li>{html.escape(r)}</li>" for r in REPORT["rules"])
    supplement = (
        "<h2>04 / Статистика HH — отдельные сообщения</h2>"
        "<p class='intro'>Пример отчёта, а не реальные цифры. «—» означает неизвестно или процент не определён.</p>"
        "<div class='stats'>" + "".join(reports) +
        "</div><h2>05 / Закрепы профилей</h2><div class='grid'>"
        + "".join(pins) + "</div><h2>06 / Общие правила отчёта и публикации</h2>"
        f"<ul class='rule-list'>{rules}</ul>")
    return original.replace("</main></body></html>", supplement + "</main></body></html>", 1)


def rect(x, y, w, h, fill, *, radius=0, stroke=None):
    line = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{fill}"'
    if stroke:
        line += f' stroke="{stroke}"'
    return line + "/>"


def svg_text(x, y, content, *, size=15, color=None, weight=400, anchor="start"):
    return ('<text x="%d" y="%d" font-family="Roboto, Arial, sans-serif" font-size="%d" '
            'fill="%s" font-weight="%d" text-anchor="%s">%s</text>'
            % (x, y, size, color or LAYOUT["text"], weight, anchor, escape(content)))


def lines_for(text, width):
    return textwrap.wrap(text, width=width, break_long_words=True, break_on_hyphens=False) or [""]


def text_lines(x, y, content, *, width=39, size=15, line_height=21, color=None, weight=400):
    result = []
    for original in content.split("\n"):
        for line in lines_for(original, width):
            result.append(svg_text(x, y, line, size=size, color=color, weight=weight))
            y += line_height
    return "".join(result), y


def svg_root(w, h, label, content):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
            f'<title>{escape(label)} — HH Telegram v1.1.0, демонстрация</title>'
            + rect(0, 0, w, h, LAYOUT["canvas"]) + content + "</svg>\n")


def group(group_id, content):
    return f"<g id={quoteattr(group_id)}>{content}</g>"


def message_card(x, y, fixture, w=360):
    body = []
    text, cursor = text_lines(x + 15, y + 25, fixture["id"] + " · " + fixture["title"],
                              width=35, size=13, line_height=18, color=LAYOUT["accent"], weight=700)
    body.append(text)
    cursor += 7
    for message in render_messages(fixture["events"], fixture["time"]):
        plain = html.unescape(re.sub(r"</?b>", "", message))
        top = cursor
        parts = []
        for i, line in enumerate(plain.split("\n")):
            t, cursor = text_lines(x + 27, cursor + (20 if i == 0 else 0), line, width=38,
                                   size=14 if i else 15, line_height=19, weight=700 if i == 0 else 400)
            parts.append(t)
        cursor += 9
        body.append(rect(x + 12, top, w - 24, cursor - top, LAYOUT["bubble"], radius=12))
        body.extend(parts)
        cursor += 8
    footer, cursor = text_lines(x + 15, cursor + 12, "Демо · не реальное уведомление",
                                width=45, size=11, line_height=16, color=LAYOUT["muted"])
    body.append(footer)
    h = cursor - y + 5
    return group(fixture["id"], rect(x, y, w, h, LAYOUT["card"], radius=16) + "".join(body)), h


def build_messages_svg():
    width, w, gap = 1160, 360, 20
    content = [svg_text(20, 35, "HH / Telegram · рабочие сообщения", size=22, weight=700),
               svg_text(20, 60, "v1.1.0 · 18 сценариев · синтетические данные", size=13, color=LAYOUT["muted"])]
    y = 93
    for prefix, section in (("R", "01 / ❌ Отказы"), ("M", "02 / 💬 Новые сообщения"), ("O", "03 / Остальные категории")):
        content.append(svg_text(20, y, section, size=20, weight=700))
        heights = [y + 22] * 3
        for i, fixture in enumerate(f for f in WORK if f["id"].startswith(prefix)):
            col = i % 3
            card, height = message_card(20 + col * (w + gap), heights[col], fixture, w)
            content.append(card)
            heights[col] += height + 16
        y = max(heights) + 32
    return svg_root(width, y + 10, "Рабочие сообщения", "".join(content))


def report_card(x, y, report, section, w=1080):
    body = []
    body.append(svg_text(x + 20, y + 23, report["id"] + " · ДЕМО", size=13, color=LAYOUT["accent"], weight=700))
    body.append(svg_text(x + 20, y + 52, section["title"], size=22, weight=700))
    body.append(svg_text(x + 20, y + 78, REPORT["source_label"] + " · " + DEMO["date"],
                         size=14, color=LAYOUT["muted"]))
    text, cursor = text_lines(x + 20, y + 101, report["period"], width=110, size=14,
                              line_height=21, color=LAYOUT["muted"])
    body.append(text)
    label_w, val_w = 260, 195
    starts = [x + 20, *(x + 20 + label_w + val_w * i for i in range(4))]
    for table in report["tables"]:
        body.append(svg_text(x + 20, cursor + 14, table["title"], size=16, weight=700))
        cursor += 24
        top = cursor
        body.append(rect(x + 20, cursor, w - 40, 35, LAYOUT["bubble"], radius=4))
        for i, title in enumerate(headings()):
            body.append(svg_text(starts[i] + 8, cursor + 22, title, size=13, color=LAYOUT["accent"], weight=700))
        cursor += 35
        for row in table["rows"]:
            values = formatted_row(row)
            wrapped = [lines_for(v, 31 if i == 0 else 23) for i, v in enumerate(values)]
            row_h = max(len(v) for v in wrapped) * 18 + 14
            body.append(rect(starts[-1], cursor, val_w, row_h, LAYOUT["bubble"]))
            for i, parts in enumerate(wrapped):
                for j, part in enumerate(parts):
                    body.append(svg_text(starts[i] + 8, cursor + 20 + j * 18, part,
                                         size=13, weight=700 if i == 4 else 400))
            cursor += row_h
            body.append(rect(x + 20, cursor, w - 40, 1, "#31475b"))
        body.append(f'<rect x="{x + 20}" y="{top}" width="{w - 40}" height="{cursor - top}" rx="4" fill="none" stroke="#31475b"/>')
        cursor += 15
    text, cursor = text_lines(x + 20, cursor + 9, report["note"], width=124, size=12, line_height=17, color=LAYOUT["muted"])
    body.append(text)
    h = cursor - y + 11
    return group(report["id"], rect(x, y, w, h, LAYOUT["card"], radius=18) + "".join(body)), h


def build_reports_svg():
    width = 1120
    content = [svg_text(20, 35, "HH / Telegram · отчёты", size=22, weight=700),
               svg_text(20, 60, "v1.1.0 · 7 отчётных шаблонов · синтетические данные", size=13, color=LAYOUT["muted"])]
    y = 85
    for report, section in zip(DEMO["reports"], REPORT["sections"]):
        card, height = report_card(20, y, report, section)
        content.append(card)
        y += height + 20
    return svg_root(width, y + 10, "Статистика", "".join(content))


def build_pins_rules_svg():
    w, width = 360, 1160
    content = [svg_text(20, 35, "HH / Telegram · закрепы и правила", size=22, weight=700),
               svg_text(20, 60, "v1.1.0 · синтетические данные", size=13, color=LAYOUT["muted"])]
    bottom = 85
    for i, pin in enumerate(DEMO["pins"]):
        x, y = 20 + i * (w + 20), 85
        body = [svg_text(x + 15, y + 26, pin["id"] + " · ДЕМО", color=LAYOUT["accent"], weight=700)]
        top = y + 40
        cur = top + 23
        parts = []
        for j, line in enumerate(pin_lines(pin)):
            part, cur = text_lines(x + 27, cur, line, size=14, width=38, line_height=20,
                                   weight=700 if j == 0 else 400)
            parts.append(part)
        body.append(rect(x + 12, top, w - 24, cur - top, LAYOUT["bubble"], radius=12))
        body.extend(parts)
        h = cur - y + 12
        content.append(group(pin["id"], rect(x, y, w, h, LAYOUT["card"], radius=16) + "".join(body)))
        bottom = max(bottom, y + h)
    top = bottom + 28
    cursor = top + 36
    rules = [svg_text(40, top + 29, "Общие правила", size=20, weight=700)]
    cursor += 20
    for i, rule in enumerate([*SPEC["rules"], *REPORT["rules"]], 1):
        t, cursor = text_lines(40, cursor, f"{i:02d}. {rule}", width=117, size=14, line_height=20)
        rules.append(t)
        cursor += 7
    content.append(group("rules", rect(20, top, 1120, cursor - top + 6, LAYOUT["card"], radius=16) + "".join(rules)))
    return svg_root(width, cursor + 26, "Закрепы и правила", "".join(content))


def artifacts():
    validate_demo()
    return {
        "complete-preview.html": build_complete_html(),
        "figma-vectors/messages.svg": build_messages_svg(),
        "figma-vectors/statistics.svg": build_reports_svg(),
        "figma-vectors/pins-rules.svg": build_pins_rules_svg(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check all committed artifacts")
    args = parser.parse_args()
    for name, result in artifacts().items():
        target = HERE / name
        if args.check:
            if target.read_text(encoding="utf-8") != result:
                raise SystemExit(f"{name} differs; regenerate with render_complete.py")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(result, encoding="utf-8")
        print(name)


if __name__ == "__main__":
    main()
