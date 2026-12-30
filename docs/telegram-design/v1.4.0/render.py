#!/usr/bin/env python3
"""Offline renderer for the versioned Telegram message design. No network calls."""
import argparse
import html
import json
import re
from pathlib import Path
from collections import defaultdict

HERE = Path(__file__).resolve().parent
SPEC = json.loads((HERE / "contract.json").read_text(encoding="utf-8"))
CATEGORIES = SPEC["categories"]
TYPE_MAP = {kind: category for category, info in CATEGORIES.items() for kind in info["types"]}
MAX_VISIBLE_UNITS = 3500  # Below Telegram's 4096 character limit; preserve headroom.


def count_emoji(count):
    return "".join(digit + "\ufe0f\u20e3" for digit in str(count)) if count > 1 else ""


def vacancy_link(raw):
    """Only explicit event-bound proof can expose a canonical URL.

    URLs are supplied by the independently verified event; never reconstructed.
    Query, fragment, credentials, encoded characters or a non-vacancy path fail
    closed instead of being echoed. The only other host is a demo placeholder.
    """
    value = raw.get("vacancy_url")
    if raw.get("vacancy_url_verified") is not True or not isinstance(value, str):
        return None
    if not re.fullmatch(r"https://(?:hh\.ru/vacancy/[0-9]{1,20}|example\.invalid/vacancy/demo-[a-zA-Z0-9-]{1,32})", value):
        return None
    return value


def distinct(events):
    """Deduplicate only upstream-confirmed stable event IDs; reject inconsistent payloads."""
    seen = {}
    allowed = {"event_id", "type", "employer", "vacancy", "time", "sources",
               "content", "reason", "deadline", "action", "contact", "contact_name"}
    for raw in events:
        event = {key: value for key, value in raw.items() if key in allowed}
        link = vacancy_link(raw)
        if link:
            event["vacancy_url"] = link
        if event.get("type") not in TYPE_MAP or not event.get("event_id"):
            raise ValueError("Unknown event type or missing stable event ID")
        if not isinstance(event.get("sources"), list) or not event["sources"] or any(s not in SPEC["source_labels"] for s in event["sources"]):
            raise ValueError("Missing or invalid source label")
        event["sources"] = list(dict.fromkeys(event["sources"]))
        if "contact" in event and (not isinstance(event["contact"], str) or not event["contact"].strip()):
            raise ValueError("Invalid contact")
        if event["type"] == "hr_contact" and not event.get("contact"):
            raise ValueError("HR contact requires verified contact evidence")
        if event.get("contact_name") and not event.get("contact"):
            raise ValueError("Name alone is not contact evidence")
        if event["type"] in SPEC["closure_reasons"]:
            event["reason"] = SPEC["closure_reasons"][event["type"]]
            event.pop("content", None)
        key = event["event_id"]
        old = seen.get(key)
        if old is not None:
            ignored = {"sources", "vacancy_url"}
            if {k: v for k, v in old.items() if k not in ignored} != {k: v for k, v in event.items() if k not in ignored}:
                raise ValueError(f"Conflicting duplicate: {key}")
            if old.get("vacancy_url") and event.get("vacancy_url") and old["vacancy_url"] != event["vacancy_url"]:
                raise ValueError(f"Conflicting verified vacancy links: {key}")
            if event.get("vacancy_url"):
                old["vacancy_url"] = event["vacancy_url"]
            old["sources"] = list(dict.fromkeys(old["sources"] + event["sources"]))
        else:
            seen[key] = event
    return list(seen.values())


def line(label, value):
    return f"<b>{SPEC['field_emoji'][label]} {html.escape(label)}:</b> {html.escape(str(value))}"


def header(category, count, time):
    item = CATEGORIES[category]
    label = item["single"] if count == 1 else item["plural"]
    prefix = count_emoji(count)
    text = " ".join(part for part in (prefix, item["emoji"], label, "·", time) if part)
    return f"<b>{html.escape(text)}</b>"


def build(category, events, time):
    blocks = []
    for i, event in enumerate(events, 1):
        fields = []
        if len(events) > 1:
            fields.append(f'<b>{i:02d} · {html.escape(event.get("time", time))}</b>')
        fields.append(line("Работодатель", event.get("employer") or "Не указан"))
        fields.append(line("Вакансия", event.get("vacancy") or "Не указана"))
        if category in SPEC["vacancy_link"]["required_categories"] or event.get("vacancy_url"):
            fields.append(line("Ссылка на вакансию", event.get("vacancy_url") or SPEC["vacancy_link"]["missing"]))
        if event.get("content"):
            fields.append(line("Что изменилось" if category in ("rejection", "meeting_change") else "Что написали", event["content"]))
        if category == "rejection":
            fields.append(line("Причина", event.get("reason") or "Не указана"))
        if event.get("contact"):
            if event.get("contact_name"):
                fields.append(line("Рекрутер", event["contact_name"]))
            fields.append(line("Контакт", event["contact"]))
        if event.get("deadline"):
            fields.append(line("Срок", event["deadline"]))
        fields.append(line("Что требуется", event.get("action") or "Уточнить."))
        fields.append(line("Источник", " · ".join(event["sources"]) or "Не указан"))
        blocks.append("\n".join(fields))
    return header(category, len(events), time) + "\n\n" + "\n\n".join(blocks)


def visible_units(message):
    # All markup is produced by line()/header()/build(), not arbitrary input.
    plain = html.unescape(message.replace("<b>", "").replace("</b>", ""))
    return len(plain.encode("utf-16-le")) // 2


def render_messages(events, time):
    """Return one or more category-pure HTML messages for ONE profile.
    Data ingestion and privacy redaction happen before calling this function;
    fields containing city or private details must be sanitized by the caller.
    """
    partitions = defaultdict(list)
    for event in distinct(events):
        partitions[TYPE_MAP[event["type"]]].append(event)
    result = []
    for category, items in partitions.items():
        batch = []
        for event in items:
            trial = batch + [event]
            if visible_units(build(category, trial, time)) > MAX_VISIBLE_UNITS:
                if not batch:
                    raise ValueError("One event exceeds message limit; shorten its summary")
                result.append(build(category, batch, time))
                batch = [event]
                if visible_units(build(category, batch, time)) > MAX_VISIBLE_UNITS:
                    raise ValueError("One event exceeds message limit; shorten its summary")
            else:
                batch = trial
        if batch:
            result.append(build(category, batch, time))
    return result


def build_preview():
    fixtures = json.loads((HERE / "examples.json").read_text(encoding="utf-8"))
    layout = SPEC["layout"]
    css = f"""
    *{{box-sizing:border-box}} body{{margin:0;background:{layout['canvas']};color:{layout['text']};font-family:{layout['font']};padding:32px}}
    main{{max-width:1160px;margin:auto}} h1{{margin:10px 0 12px;font-size:30px;line-height:1.2}}
    h2{{margin:30px 0 0;font-size:21px}} .eyebrow,.label{{color:{layout['accent']};font-size:12px;letter-spacing:.04em}}
    .intro,.meta{{color:{layout['muted']};font-size:14px;line-height:1.5}} .grid{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;margin-top:16px;align-items:start}}
    article{{background:{layout['card']};padding:12px;border-radius:16px;min-width:0}} .bubble{{white-space:pre-wrap;overflow-wrap:anywhere;background:{layout['bubble']};border-radius:{layout['radius']}px;padding:{layout['padding']}px;margin-top:10px;font-size:{layout['body_size']}px;line-height:1.45}}
    .bubble b:first-child{{font-size:{layout['title_size']}px}} .bubble b{{font-weight:700}} .meta{{font-size:11px;margin:10px 0 0}}
    @media(max-width:850px){{.grid{{grid-template-columns:repeat(2,minmax(0,1fr))}}}} @media(max-width:560px){{body{{padding:16px}} .grid{{grid-template-columns:1fr}}}}
    """
    sections = {"R": "01 / ❌ Отказы", "M": "02 / 💬 Новые сообщения", "C": "03 / ❗ Контакты HR", "O": "04 / Остальные категории"}
    cards = []
    for prefix, section in sections.items():
        cards.append(f"<h2>{html.escape(section)}</h2><div class='grid'>")
        for fixture in fixtures:
            if fixture["id"].startswith(prefix):
                messages = render_messages(fixture["events"], fixture["time"])
                cards.append(f"<article><p class='label'>{html.escape(fixture['id'] + ' · ' + fixture['title'])}</p>"
                             + "".join(f"<div class='bubble'>{message}</div>" for message in messages)
                             + "<p class='meta'>Демо · не реальное уведомление</p></article>")
        cards.append("</div>")
    rules = "".join(f"<li>{html.escape(rule)}</li>" for rule in SPEC["rules"])
    return ("<!doctype html>\n<html lang='ru'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>HH · Telegram v{SPEC['version']}</title><style>{css}</style></head>"
            "<body><main><div class='eyebrow'>HH / TELEGRAM · REVIEW</div>"
            f"<h1>Стандарт сообщений v{SPEC['version']}</h1>"
            "<p class='intro'>20 шаблонов. Только демо-данные. Отказы и сообщения не объединяются.</p>"
            + "".join(cards) + f"<h2>Правила</h2><ul class='intro'>{rules}</ul></main></body></html>\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", type=Path, help="Write an offline HTML preview (defaults to preview.html)")
    parser.add_argument("--check", action="store_true", help="Verify committed preview is up to date")
    args = parser.parse_args()
    output = args.preview or HERE / "preview.html"
    content = build_preview()
    if args.check:
        if output.read_text(encoding="utf-8") != content:
            raise SystemExit("Preview differs; regenerate with render.py")
        print("Preview matches versioned contract and fixtures.")
    else:
        output.write_text(content, encoding="utf-8")
        print(output)


if __name__ == "__main__":
    main()
