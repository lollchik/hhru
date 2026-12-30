#!/usr/bin/env python3
"""Build a portable review kit from the v1.4.0 contracts. Offline; no publishing."""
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
        if not pin["resume_pdf"].endswith(".pdf") or len(pin["jobs"]) != 2:
            raise ValueError("Pin requires a PDF placeholder and two jobs")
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
        f"📄 Резюме: {pin['title']}",
        f"🎯 Уровень: {pin['level']}",
        f"💼 Специализация: {pin['summary']}",
        f"🔗 Ссылка: {pin['resume_url']}",
        "🏢 Два последних места работы:",
        *(f"• {job['company']} · {job['role']} · {job['period']}" for job in pin["jobs"]),
        "📌 Тема: только рабочие события этого профиля.",
        "📊 Ежедневные общие таблицы — в теме статистики.",
    ]


def fixture_meta(fixture):
    """The visible category and item counts derive from the existing event contract."""
    from render import TYPE_MAP, distinct
    events = distinct(fixture["events"])
    categories = sorted({TYPE_MAP[e["type"]] for e in events})
    if len(categories) != 1:
        raise ValueError(f"{fixture['id']} should contain a single review category")
    messages = render_messages(fixture["events"], fixture["time"])
    return categories[0], len(events), messages


def card_title(identifier, title, detail):
    return (f"<div class='card-meta'><span class='code'>{html.escape(identifier)}</span>"
            f"<span class='tag'>{html.escape(detail)}</span></div>"
            f"<h3>{html.escape(title)}</h3>")


def bubble(message):
    return ("<div class='bubble'><div class='message'>" + message +
            "</div><div class='stamp' aria-hidden='true'>ДЕМО</div></div>")


def pin_bubble(pin):
    lines = pin_lines(pin)
    return ("<div class='bubble pin-document' data-message-type='document_with_caption'>"
            "<div class='pdf-attachment' aria-label='PDF-вложение'><span class='pdf-badge' aria-hidden='true'>PDF</span>"
            "<span class='pdf-meta'><b>" + html.escape(pin["resume_pdf"]) +
            "</b><small>PDF · макет вложения</small></span></div>"
            "<div class='message pin-caption'><b>" + html.escape(lines[0]) +
            "</b>\n" + "\n".join(html.escape(v) for v in lines[1:]) +
            "</div><div class='stamp' aria-hidden='true'>ДЕМО</div></div>")


def build_complete_html():
    """The self-contained, interactive review page is generated from JSON and renderers."""
    validate_demo()
    css = """
    :root {
      color-scheme:dark; --bg:#0d1723; --panel:#121f2c; --surface:#172635;
      --bubble:#202f3d; --text:#e9f1fb; --mute:#91a6b8; --accent:#86c8f6;
      --border:#31475b; --select:#2b4a63; --chatdot:#233647; --shadow:#0003;
      --font:Roboto,Arial,sans-serif;
    }
    :root[data-theme=light] {
      color-scheme:light; --bg:#edf3f7; --panel:#fff; --surface:#fff;
      --bubble:#f1f7ff; --text:#132a3c; --mute:#4d6576; --accent:#1c6299;
      --border:#cbdbe8; --select:#dceeff; --chatdot:#d5e0e6; --shadow:#1b3c5a15;
    }
    *{box-sizing:border-box} html{scroll-behavior:smooth}
    [hidden]{display:none!important} body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 var(--font)}
    button,a{font:inherit} a{color:var(--accent)} button{cursor:pointer;color:var(--text);background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:8px 11px;text-align:left}
    button:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
    button[aria-pressed=true]{background:var(--select);border-color:var(--accent);font-weight:600}
    .app{display:grid;grid-template-columns:244px minmax(0,1fr);min-height:100vh}
    .rail{position:sticky;top:0;height:100dvh;overflow:auto;background:var(--panel);border-right:1px solid var(--border);padding:24px 16px}
    .brand{display:flex;align-items:center;gap:12px;margin:0 0 25px}
    .brand-mark{display:grid;place-items:center;flex:none;width:38px;height:38px;border-radius:12px;background:#2695d6;color:#fff;font-size:19px;font-weight:800}
    .brand-title{font-size:16px;line-height:1.2;font-weight:700}.small,.muted{color:var(--mute);font-size:13px}
    .rail nav{display:grid;gap:6px}.nav-button{display:flex;justify-content:space-between;align-items:center;gap:8px;width:100%;border:0;background:transparent}
    .nav-button[aria-pressed=true]{background:var(--select);color:var(--accent)}
    .nav-count{font-size:12px;color:var(--mute);font-variant-numeric:tabular-nums}
    .nav-group{margin:16px 8px 3px;color:var(--mute);font-size:11px;font-weight:700;letter-spacing:.08em;text-transform:uppercase}
    .rail-note{margin-top:22px;border-top:1px solid var(--border);padding-top:18px}
    .shell{min-width:0}.toolbar{position:sticky;top:0;z-index:2;display:flex;gap:9px;justify-content:space-between;align-items:center;padding:11px 26px;background:var(--panel);border-bottom:1px solid var(--border)}
    .toolbar-title{font-weight:650;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
    .controls{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
    .control{display:flex;align-items:center;justify-content:center;gap:7px;white-space:nowrap;font-size:13px}
    .page{max-width:1320px;margin:auto;padding:28px 28px 50px}
    .hero{margin:0 0 22px}.eyebrow{color:var(--accent);font-size:11px;font-weight:700;letter-spacing:.08em;text-transform:uppercase}
    h1{font-size:clamp(23px,3vw,34px);line-height:1.2;margin:7px 0 10px} h2{font-size:20px;margin:23px 0 14px} h3{font-size:15px;line-height:1.35;margin:8px 0 14px}
    .summary{display:flex;gap:7px;flex-wrap:wrap;margin-top:12px}.summary span,.tag,.code{padding:4px 8px;border-radius:7px;border:1px solid var(--border);font-size:12px;color:var(--mute)}
    .summary b{color:var(--text)} .filterbar{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin:15px 0 20px}
    .filterbar button{font-size:13px}.filterbar label{font-size:13px;color:var(--mute);margin-right:4px}
    #shown{margin-left:auto;color:var(--mute);font-size:13px}
    .preview-area{min-width:0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:16px;align-items:start}
    .section:not(:first-child){margin-top:30px}
    article{min-width:0;background:var(--surface);border:1px solid var(--border);border-radius:15px;padding:14px;box-shadow:0 3px 14px var(--shadow)}
    .card-meta{display:flex;gap:7px;align-items:center;justify-content:space-between}.code{font-weight:700;color:var(--accent);letter-spacing:.025em}.tag{border:0;padding:0}
    .chat{padding:14px 10px 12px;border-radius:12px;background-color:var(--bg);background-image:radial-gradient(var(--chatdot) 0.8px,transparent 0.8px);background-size:15px 15px;min-width:0}
    .bubble{position:relative;background:var(--bubble);border-radius:13px 13px 13px 4px;padding:11px 12px 8px;max-width:344px;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.45;box-shadow:0 2px 6px var(--shadow)}
    .bubble+.bubble{margin-top:9px}.message{font-size:15px}.message>b:first-child{font-size:16px}.stamp{font-size:10px;text-align:right;color:var(--mute);margin-top:5px}
    .pdf-attachment{display:flex;align-items:center;gap:12px;padding:8px 8px 10px;border-bottom:1px solid var(--border);margin-bottom:10px;white-space:normal}
    .pdf-badge{display:grid;place-items:center;flex:none;width:46px;height:46px;background:#2695d6;color:#fff;border-radius:12px;font-size:12px;font-weight:800;letter-spacing:.03em}
    .pdf-meta{display:grid;min-width:0;gap:3px}.pdf-meta b{font-size:14px;overflow-wrap:anywhere}.pdf-meta small{color:var(--mute);font-size:12px}
    .report-card{padding:18px;max-width:100%;margin-bottom:16px}.report-card h3{font-size:19px;margin-bottom:8px}.report-card h4{margin:16px 0 7px;font-size:15px}
    .table-scroll{overflow:auto;border:1px solid var(--border);border-radius:10px;max-width:100%;scrollbar-width:thin}
    .table-scroll:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
    table{width:100%;border-collapse:collapse;min-width:650px;font-size:13px;font-variant-numeric:tabular-nums}
    th,td{padding:9px 10px;border-bottom:1px solid var(--border);vertical-align:middle}
    thead th{background:var(--bubble);color:var(--accent);text-align:right}
    thead th:first-child,tbody th{text-align:left} tbody th{font-weight:500;max-width:240px}
    td{text-align:right} td:last-child{font-weight:700;background:var(--bubble)} tr:last-child th,tr:last-child td{border-bottom:0}
    .rule-list{display:grid;gap:10px;margin:0;padding-left:22px}.rule-list li{padding-left:2px}
    .rules-card{max-width:850px;padding:20px}.footer{margin-top:30px;padding:15px 0 0;border-top:1px solid var(--border)}
    .mobile-demo .preview-area{max-width:400px;margin:0 auto}
    .mobile-demo .grid{grid-template-columns:1fr}
    .mobile-demo .report-card{padding:12px}.mobile-demo .bubble{max-width:100%}
    .mobile-demo #viewportHint{display:block}
    #viewportHint{display:none;margin:0 auto 12px;text-align:center;color:var(--mute);font-size:12px}
    @media(max-width:900px){.app{grid-template-columns:1fr}.rail{position:static;height:auto;padding:14px 16px;border:0;border-bottom:1px solid var(--border)}.brand{margin:0 0 10px}.rail nav{display:flex;gap:5px;flex-wrap:wrap}.nav-button{width:auto;padding:7px 9px;border:1px solid var(--border);white-space:nowrap;font-size:13px}.nav-group,.rail-note{display:none}.toolbar{padding:9px 16px}.page{padding:20px 16px 30px}.grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr))}}
    @media(max-width:480px){.toolbar-title{display:none}.toolbar{justify-content:center}.grid{grid-template-columns:1fr}.filterbar{gap:5px}.filterbar label{width:100%;margin-bottom:0}#shown{margin-left:0}.report-card{padding:12px}.summary span{font-size:11px}.chat{padding:12px 8px}.bubble{max-width:100%}}
    @media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}}
    @media print{.rail,.toolbar,.filterbar{display:none}.app{display:block}.page{padding:0}article{break-inside:avoid}.section[hidden],article[hidden]{display:block!important}}
    """
    category_labels = {
        "rejection": "Отказы", "message": "Новые сообщения", "hr_contact": "Контакты HR", "invitation": "Приглашения",
        "meeting_change": "Изменения встреч", "test": "Тестовые задания",
        "offer": "Предложения",
    }
    computed = [(f, *fixture_meta(f)) for f in WORK]
    category_counts = {k: sum(1 for _, c, _, _ in computed if c == k) for k in category_labels}
    total = len(WORK) + len(DEMO["reports"]) + len(DEMO["pins"])
    nav = []
    def nav_button(view, label, count="", selected=False):
        pressed = "true" if selected else "false"
        return (f"<button type='button' class='nav-button' data-view='{view}' aria-pressed='{pressed}'>"
                f"<span>{html.escape(label)}</span><span class='nav-count'>{count}</span></button>")
    nav.append(nav_button("all", "Все макеты", str(total), True))
    nav.append("<div class='nav-group'>Рабочие сообщения</div>")
    nav.append(nav_button("work", "Все сообщения", str(len(WORK))))
    for category, label in category_labels.items():
        emoji = SPEC["categories"][category]["emoji"]
        nav.append(nav_button(category, f"{emoji} {label}", str(category_counts[category])))
    nav.append("<div class='nav-group'>Отчёты и справка</div>")
    nav.append(nav_button("stats", "📊 Статистика", str(len(DEMO["reports"]))))
    nav.append(nav_button("pins", "📌 Закрепы", str(len(DEMO["pins"]))))
    nav.append(nav_button("rules", "Общие правила"))

    work = []
    for prefix, section in (("R", "❌ Отказы"), ("M", "💬 Новые сообщения"), ("C", "❗ Контакты HR"), ("O", "Остальные категории")):
        work.append(f"<section class='section' data-section='work' id='section-{prefix}'><h2>{section}</h2><div class='grid'>")
        for fixture, category, count, messages in computed:
            if not fixture["id"].startswith(prefix):
                continue
            mode = "single" if count == 1 else "group"
            mode_title = "Одиночное" if count == 1 else f"Группа · {count} событий"
            card = (f"<article id='{fixture['id']}' data-kind='work' data-category='{category}' data-mode='{mode}'>"
                    + card_title(fixture["id"], fixture["title"], mode_title)
                    + "<div class='chat'>" + "".join(bubble(m) for m in messages) + "</div></article>")
            work.append(card)
        work.append("</div></section>")
    reports = ["<section class='section' data-section='stats' id='section-stats'><h2>📊 Статистика HH</h2>"
               "<p class='small'>Синтетические значения, не реальная статистика. Таблицы можно прокручивать по горизонтали.</p>"]
    for report, section in zip(DEMO["reports"], REPORT["sections"]):
        reports.append(
            f"<article id='{report['id']}' data-kind='stats' class='report-card'>"
            + card_title(report["id"], section["title"], "ДЕМО") +
            f"<p class='small'>{html.escape(REPORT['source_label'])} · {html.escape(DEMO['date'])}<br>"
            f"{html.escape(report['period'])}</p>"
            + "".join(table_html(t).replace("class='table-scroll'", "class='table-scroll' tabindex='0'") for t in report["tables"]) +
            f"<p class='small'>{html.escape(report['note'])}</p></article>")
    reports.append("</section>")
    pins = ["<section class='section' data-section='pins' id='section-pins'><h2>📌 Закрепы профилей</h2><div class='grid'>"]
    for pin in DEMO["pins"]:
        pins.append(f"<article id='{pin['id']}' data-kind='pins'>"
                    + card_title(pin["id"], pin["profile"], "Закреп · PDF + подпись")
                    + "<div class='chat'>" + pin_bubble(pin) + "</div></article>")
    pins.append("</div></section>")
    rules = "".join(f"<li>{html.escape(r)}</li>" for r in [*SPEC["rules"], *REPORT["rules"]])
    rule_view = ("<section class='section' data-section='rules' id='section-rules'><h2>Общие правила</h2>"
                 f"<div class='rules-card'><ul class='rule-list'>{rules}</ul></div></section>")

    js = """
    (() => {
      const root=document.documentElement;
      const nav=[...document.querySelectorAll('[data-view]')];
      const modes=[...document.querySelectorAll('[data-filter]')];
      const cards=[...document.querySelectorAll('article[data-kind]')];
      const sections=[...document.querySelectorAll('[data-section]')];
      const filterbar=document.querySelector('#workFilter');
      const shown=document.querySelector('#shown');
      const theme=document.querySelector('#themeToggle');
      const mobile=document.querySelector('#mobileToggle');
      const categoryViews=new Set(nav.map(b=>b.dataset.view).filter(v=>!['all','work','stats','pins','rules'].includes(v)));
      let view='all',mode='all';
      const visible=(c)=> {
        const match=view==='all'||view===c.dataset.kind||view===c.dataset.category;
        return match && (mode==='all'||(c.dataset.kind==='work'&&mode===c.dataset.mode));
      };
      function apply(){
        nav.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.view===view)));
        modes.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.filter===mode)));
        filterbar.hidden=!(view==='all'||view==='work'||categoryViews.has(view));
        cards.forEach(c=>c.hidden=!visible(c));
        sections.forEach(s=>{
          s.hidden=s.dataset.section==='rules'?!(view==='rules'||(view==='all'&&mode==='all')):
            ![...s.querySelectorAll('article[data-kind]')].some(c=>!c.hidden);
        });
        shown.textContent=String(cards.filter(c=>!c.hidden).length)+' из '+String(cards.length)+' макетов';
      }
      nav.forEach(b=>b.addEventListener('click',()=>{view=b.dataset.view;mode='all';apply();window.scrollTo({top:0,behavior:'auto'});}));
      modes.forEach(b=>b.addEventListener('click',()=>{mode=b.dataset.filter;apply();}));
      theme.addEventListener('click',()=>{
        const light=root.dataset.theme!=='light';root.dataset.theme=light?'light':'dark';
        theme.setAttribute('aria-pressed',String(light));
        theme.textContent=light?'☾ Тёмная':'☀ Светлая';
      });
      mobile.addEventListener('click',()=>{
        const active=document.body.classList.toggle('mobile-demo');
        mobile.setAttribute('aria-pressed',String(active));
        mobile.textContent=active?'▰ Обычный вид':'▯ Телефон';
      });
      const id=location.hash.slice(1);
      const target=cards.find(c=>c.id===id);
      if(target){view=target.dataset.kind==='work'?target.dataset.category:target.dataset.kind;}
      apply();
      if(target) target.scrollIntoView();
    })();
    """
    return ("<!doctype html>\n<html lang='ru' data-theme='dark'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>HH · Telegram v{SPEC['version']} · ревью</title><style>{css}</style></head>"
            "<body><div class='app'><aside class='rail'><div class='brand'><span class='brand-mark' aria-hidden='true'>✈</span>"
            "<div><div class='brand-title'>HH / Telegram</div><div class='small'>Дизайн · v1.4.0</div></div></div>"
            "<nav aria-label='Разделы макетов'>" + "".join(nav) + "</nav>"
            "<p class='small rail-note'>Офлайн-стенд. Только синтетические данные. Источник дизайна — контракт и примеры в Git.</p></aside>"
            "<div class='shell'><header class='toolbar'><span class='toolbar-title'>Ревью форматов сообщений</span>"
            "<div class='controls'><button type='button' id='themeToggle' class='control' aria-pressed='false'>☀ Светлая</button>"
            "<button type='button' id='mobileToggle' class='control' aria-pressed='false'>▯ Телефон</button></div></header>"
            "<main class='page'><div class='hero'><span class='eyebrow'>Version 1.3.0 · review</span><h1>Стандарт сообщений Telegram / HH</h1>"
            "<p class='muted'>Выбирай категорию, одиночные или групповые события, сравнивай форматы. "
            "Скриншоты не используются, весь текст доступен для выделения.</p>"
            f"<div class='summary'><span><b>{len(WORK)}</b> рабочих сценариев</span><span><b>{len(DEMO['reports'])}</b> отчётов</span>"
            f"<span><b>{len(DEMO['pins'])}</b> закрепа</span><span>3 профиля + итог</span></div></div>"
            "<div class='filterbar' id='workFilter' role='group' aria-label='Количество событий'><label>События:</label>"
            "<button type='button' data-filter='all' aria-pressed='true'>Все</button>"
            "<button type='button' data-filter='single' aria-pressed='false'>Одиночные</button>"
            "<button type='button' data-filter='group' aria-pressed='false'>Группы</button>"
            "<span id='shown' aria-live='polite'></span></div>"
            "<p id='viewportHint'>Предпросмотр телефона · 400 px</p><div class='preview-area'>"
            + "".join(work) + "".join(reports) + "".join(pins) + rule_view + "</div>"
            "<p class='small footer'>Демонстрационные макеты; не подключены к отправке Telegram. Изменения в Git — на ревью.</p>"
            f"</main></div></div><script>{js}</script></body></html>\n")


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


def svg_root(w, h, label, content, *, version=SPEC['version']):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
            f'<title>{escape(label)} — HH Telegram v{version}, демонстрация</title>'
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
               svg_text(20, 60, "v1.4.0 · 20 сценариев · синтетические данные", size=13, color=LAYOUT["muted"])]
    y = 93
    for prefix, section in (("R", "01 / ❌ Отказы"), ("M", "02 / 💬 Новые сообщения"), ("C", "03 / ❗ Контакты HR"), ("O", "04 / Остальные категории")):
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
    text, cursor = text_lines(x + 20, y + 101, report["period"], width=int(110 * w / 1080), size=14,
                              line_height=21, color=LAYOUT["muted"])
    body.append(text)
    label_w = (w - 40) // 4
    val_w = (w - 40 - label_w) // 4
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
            wrapped = [lines_for(v, max(16, int((31 if i == 0 else 23) * w / 1080))) for i, v in enumerate(values)]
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
    text, cursor = text_lines(x + 20, cursor + 9, report["note"], width=int(124 * w / 1080), size=12, line_height=17, color=LAYOUT["muted"])
    body.append(text)
    h = cursor - y + 11
    return group(report["id"], rect(x, y, w, h, LAYOUT["card"], radius=18) + "".join(body)), h


def build_reports_svg():
    width = 1120
    content = [svg_text(20, 35, "HH / Telegram · отчёты", size=22, weight=700),
               svg_text(20, 60, "v1.3.0 · 7 отчётных шаблонов · синтетические данные", size=13, color=LAYOUT["muted"])]
    y = 85
    for report, section in zip(DEMO["reports"], REPORT["sections"]):
        card, height = report_card(20, y, report, section)
        content.append(card)
        y += height + 20
    return svg_root(width, y + 10, "Статистика", "".join(content), version="1.3.0")


def pin_attachment_svg(x, top, pin, w):
    """Native SVG attachment block inside the same message rectangle."""
    return ("".join([
        rect(x + 24, top + 13, w - 48, 62, LAYOUT["card"], radius=9),
        rect(x + 32, top + 23, 45, 42, "#2695d6", radius=10),
        svg_text(x + 54, top + 50, "PDF", size=12, color="#ffffff", weight=700, anchor="middle"),
        svg_text(x + 88, top + 40, pin["resume_pdf"], size=14, weight=700),
        svg_text(x + 88, top + 58, "PDF · макет вложения", size=12, color=LAYOUT["muted"]),
    ]), top + 99)


def build_pins_rules_svg():
    w, width = 360, 1160
    content = [svg_text(20, 35, "HH / Telegram · закрепы и правила", size=22, weight=700),
               svg_text(20, 60, "v1.4.0 · синтетические данные", size=13, color=LAYOUT["muted"])]
    bottom = 85
    for i, pin in enumerate(DEMO["pins"]):
        x, y = 20 + i * (w + 20), 85
        body = [svg_text(x + 15, y + 26, pin["id"] + " · ДЕМО", color=LAYOUT["accent"], weight=700)]
        top = y + 40
        attachment, cur = pin_attachment_svg(x, top, pin, w)
        parts = [attachment]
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


def compact_pin_svg(pin):
    w, x, y = 392, 10, 10
    body = [svg_text(x + 15, y + 26, pin["id"] + " · ДЕМО", color=LAYOUT["accent"], weight=700)]
    top = y + 40
    attachment, current = pin_attachment_svg(x, top, pin, w)
    parts = [attachment]
    for i, line in enumerate(pin_lines(pin)):
        part, current = text_lines(x + 27, current, line, size=15, width=38, line_height=21,
                                   weight=700 if i == 0 else 400)
        parts.append(part)
    body.append(rect(x + 12, top, w - 24, current - top, LAYOUT["bubble"], radius=12))
    body.extend(parts)
    height = current - y + 15
    return svg_root(w + 20, height + 20, pin["profile"],
                    group(pin["id"], rect(x, y, w, height, LAYOUT["card"], radius=16) + "".join(body)))


def individual_cards():
    out = {}
    for fixture in WORK:
        card, height = message_card(10, 10, fixture, 392)
        out[f"review-cards/{fixture['id']}.svg"] = svg_root(412, height + 20, fixture["title"], card)
    for report, section in zip(DEMO["reports"], REPORT["sections"]):
        card, height = report_card(10, 10, report, section, 900)
        out[f"review-cards/{report['id']}.svg"] = svg_root(920, height + 20, section["title"], card, version="1.3.0")
    for pin in DEMO["pins"]:
        out[f"review-cards/{pin['id']}.svg"] = compact_pin_svg(pin)
    return out


def md_cell(value):
    return str(value).replace("|", r"\|").replace("\n", " ")


def md_table(table):
    lines = [f"**{table['title']}**", "", "| " + " | ".join(headings()) + " |",
             "| :--- | ---: | ---: | ---: | ---: |"]
    for row in table["rows"]:
        lines.append("| " + " | ".join(md_cell(value) for value in formatted_row(row)) + " |")
    return "\n".join(lines) + "\n"


def review_entry():
    """GitHub renders this index, not the raw source of the offline web page."""
    lines = [
        "# HH / Telegram — ревью форматов v1.4.0",
        "",
        "> **Демо, не рабочие данные.** 20 рабочих сценариев · 7 отчётов · 3 закрепа.",
        "",
        "Это основная страница просмотра дизайна из Git. Раскройте нужный сценарий: изображения и таблицы отображаются прямо здесь, отдельный файл SVG можно открыть в полном масштабе. Для интерактивного просмотра откройте [HTML-стенд](v1.4.0/complete-preview.html) → **Download raw file**, затем сохранённый HTML в браузере. Он автономен, с фильтрами, светлой и тёмной темами и режимом телефона.",
        "",
        "**Разделы:** [Отказы](#отказы) · [Новые сообщения](#новые-сообщения) · [Контакты HR](#контакты-hr) · [Остальные категории](#остальные-категории) · [Статистика](#статистика) · [Закрепы](#закрепы) · [Правила](#правила)",
        "",
        "Каждый номер соответствует ровно одному проверяемому сценарию из JSON-контракта. SVG и стенд генерируются автоматически, не редактируются отдельно.",
        "",
    ]
    open_cards = {"R01", "M01", "C01", "O01", "S01", "P01"}
    for prefix, section in (("R", "Отказы"), ("M", "Новые сообщения"), ("C", "Контакты HR"), ("O", "Остальные категории")):
        lines.extend([f"## {section}", ""])
        for f in WORK:
            if not f["id"].startswith(prefix):
                continue
            category, count, _ = fixture_meta(f)
            label = "одно событие" if count == 1 else f"группа: {count} событий"
            ident, title = f["id"], f["title"]
            path = f"v1.4.0/review-cards/{ident}.svg"
            flag = " open" if ident in open_cards else ""
            lines.extend([
                f"<details{flag}>",
                f"<summary><b>{ident} — {html.escape(title)}</b> · {label}</summary>",
                "",
                f"![{ident} — {title}]({path})",
                "",
                f"[Открыть отдельную SVG-карточку]({path})",
                "",
                "</details>",
                "",
            ])
    lines.extend(["## Статистика", "",
                  "Данные демонстрационные. «—» означает неизвестно или процент не определён. Таблицы отображаются в GitHub; отдельный SVG сохраняет визуальный вид.", ""])
    for report, section in zip(DEMO["reports"], REPORT["sections"]):
        ident, title = report["id"], section["title"]
        flag = " open" if ident in open_cards else ""
        lines.extend([f"<details{flag}>", f"<summary><b>{ident} — {html.escape(title)}</b></summary>", "",
                      f"{REPORT['source_label']} · {DEMO['date']}", "", report["period"], ""])
        for table in report["tables"]:
            lines.extend([md_table(table).rstrip(), ""])
        lines.extend([report["note"], "", f"[Открыть отдельную SVG-карточку](v1.4.0/review-cards/{ident}.svg)",
                      "", "</details>", ""])
    lines.extend(["## Закрепы", "", "PDF-документ и подпись показаны внутри одной Telegram-карточки; отдельное сообщение с PDF не предусмотрено.", ""])
    for pin in DEMO["pins"]:
        ident = pin["id"]
        path = f"v1.4.0/review-cards/{ident}.svg"
        flag = " open" if ident in open_cards else ""
        lines.extend([f"<details{flag}>", f"<summary><b>{ident} — {html.escape(pin['profile'])}</b> · закреп</summary>",
                      "", f"![{ident} — {pin['profile']}]({path})", "",
                      f"[Открыть отдельную SVG-карточку]({path})", "", "</details>", ""])
    lines.extend(["## Правила", "", "### Рабочие сообщения", ""])
    lines.extend(f"- {rule}" for rule in SPEC["rules"])
    lines.extend(["", "### Статистика и закрепы", ""])
    lines.extend(f"- {rule}" for rule in REPORT["rules"])
    lines.extend(["", "## Как менять дизайн", "",
                  "Правки вносим в [JSON-контракт и примеры](README.md), затем пересобираем HTML, эту страницу и отдельные SVG. Дизайн не зависит от Figma, а реальные аккаунты/токены/сессии в репозиторий не добавляются.", ""])
    return "\n".join(lines)


def artifacts():
    validate_demo()
    return {
        "complete-preview.html": build_complete_html(),
        "figma-vectors/messages.svg": build_messages_svg(),
        "figma-vectors/statistics.svg": build_reports_svg(),
        "figma-vectors/pins-rules.svg": build_pins_rules_svg(),
        "../REVIEW.md": review_entry(),
        **individual_cards(),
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
