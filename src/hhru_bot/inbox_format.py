"""Profile is selected by the destination topic, never mixed in one body."""
import html
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from .inbox_contact import contact_line

TITLES={
    "hr_contact":("❗","Контакт HR","Контакты HR"),
    "rejection":("❌","Отказ","Отказы"),
    "incoming":("💬","Новое сообщение","Новые сообщения"),
    "invitation":("📅","Приглашение","Приглашения"),
    "meeting_change":("🔄","Изменение встречи","Изменения встреч"),
    "test":("📝","Тестовое задание","Тестовые задания"),
    "offer":("🤝","Предложение работы","Предложения работы"),
    "status":("👁️","Статус отклика","Статусы откликов"),
}
KINDS={
    "closed":"rejection","vacancy_closed":"rejection","vacancy_archived":"rejection",
    "vacancy_unavailable":"rejection","question":"incoming","message":"incoming",
    "employer_question":"incoming","recruiter_message":"incoming","feedback":"incoming",
    "under_review":"incoming","reminder":"incoming","meeting_rescheduled":"meeting_change",
    "meeting_cancelled":"meeting_change","test_assignment":"test","job_offer":"offer",
    "application_viewed":"status","application_status":"status",
}


def category(kind):
    value=KINDS.get(kind,kind)
    if value not in TITLES:
        raise ValueError("unconfirmed_category")
    return value


def line(label,value):
    if not isinstance(value,str) or not value.strip() or any(ord(c)<32 for c in value):
        raise ValueError("invalid_field")
    return "<b>"+label+":</b> "+html.escape(value)


ICONS = {
    "Работодатель": "🏢",
    "Вакансия": "💼",
    "Вакансии": "💼",
    "Ссылка на вакансию": "🔗",
    "Рекрутер": "👤",
    "Контакт": "📇",
    "Что написали": "📝",
    "Что изменилось": "📝",
    "Сообщение": "📝",
    "Причина": "📌",
    "Срок": "⏰",
    "Что требуется": "✅",
    "Источник": "📥",
}


def vacancy_link(fields):
    """Only copy a reviewed visible href. Do not repair or resolve URLs."""
    value = fields.get("vacancy_url")
    if (fields.get("vacancy_url_verified") is True and type(value) is str
            and re.fullmatch(r"https://hh[.]ru/vacancy/[1-9][0-9]{0,18}", value)):
        return value
    return "Не указана"


def visible_units(body):
    plain=html.unescape(body.replace("<b>","").replace("</b>",""))
    return len(plain.encode("utf-16-le"))//2


def event_clock(row, fields, zone):
    """Use a verified local HH:MM or a timezone-aware captured time, never guess."""
    supplied=fields.get("time")
    if supplied is not None:
        if not isinstance(supplied,str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",supplied):
            raise ValueError("invalid_event_time")
        return supplied
    raw=row["visible_time"]
    if isinstance(raw,str):
        try:
            captured=datetime.fromisoformat(raw)
            if captured.tzinfo is not None and captured.utcoffset() is not None:
                return captured.astimezone(ZoneInfo(zone)).strftime("%H:%M")
        except ValueError:
            pass
    return "время не указано"


def render(rows,checked,reviewed=None,*,zone="UTC",_source="HH", _v14=False):
    """Match design v1.1.0; only reviewed, location-free optional fields are rendered."""
    def field(label, value):
        return line(f"{ICONS[label]} {label}" if _v14 else label, value)

    reviewed=reviewed or {}
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",checked):
        raise ValueError("invalid_check_time")
    if not 1<=len(rows)<=30 or len({r["profile"] for r in rows})!=1:
        raise ValueError("invalid_batch")
    kinds={category(r["kind"]) for r in rows}
    if len(kinds)!=1 or len({r["fingerprint"] for r in rows})!=len(rows):
        raise ValueError("mixed_or_duplicate")
    kind=kinds.pop()
    icon,one,many=TITLES[kind]
    count=len(rows)
    prefix="".join(d+"\ufe0f\u20e3" for d in str(count))+" " if count>1 else ""
    parts=[f"<b>{prefix}{icon} {one if count==1 else many} · {checked}</b>"]
    for i,row in enumerate(rows,1):
        if row["state"]!="pending":
            raise ValueError("not_pending")
        fields=reviewed.get(row["fingerprint"],{})
        block=[]
        if count>1:
            block.append(f'<b>{i:02d} · {html.escape(event_clock(row,fields,zone))}</b>')
        block.extend([field("Работодатель",row["company"] or "Не указан"),
                      field("Вакансия",row["vacancy"] or "Не указана")])
        if _v14:
            link = vacancy_link(fields)
            if kind in ("incoming", "hr_contact") or link != "Не указана":
                block.append(field("Ссылка на вакансию", link))
        if fields.get("summary"):
            label="Что изменилось" if kind in ("rejection","meeting_change","status") else "Что написали"
            block.append(field(label,fields["summary"]))
        elif kind=="incoming":
            raise ValueError("review_required")
        if kind=="rejection":
            reason=fields.get("reason")
            if not reason and row["kind"] in ("closed","vacancy_closed"):
                reason="Вакансия закрыта."
            if not reason:
                reason={"отказ: вакансия закрыта":"Вакансия закрыта.",
                        "rejection: position closed":"Вакансия закрыта.",
                        "отказ: не подошли":"Не подошли.",
                        "rejection: not suitable":"Не подошли."}.get(row["excerpt"].casefold())
            block.append(field("Причина",reason or "Не указана."))
        contact = contact_line(row, fields)
        if contact is not None:
            if _v14 and fields.get("contact_name"):
                block.append(field("Рекрутер", fields["contact_name"]))
            block.append(field("Контакт", fields["contact"] if _v14 else contact))
        if fields.get("deadline"):
            block.append(field("Срок",fields["deadline"]))
        block.append(field("Что требуется",fields.get("action") or "Уточнить."))
        block.append(field("Источник",_source if isinstance(_source,str) else _source[i-1]))
        parts.append("\n".join(block))
    body="\n\n".join(parts)
    if visible_units(body)>3500:
        raise ValueError("split_required")
    return body


def render_event(row, fields, *, zone):
    """Single operator decision uses only the captured, offset-aware event time."""
    if "time" in fields:
        raise ValueError("time_override")
    clock = event_clock(row, {}, zone)
    return notification([row], clock, {row["fingerprint"]: fields}, zone=zone)


SOURCES = {"visible_chat_list":"HH", "direct_hh":"HH", "email":"Почта",
           "pulse":"Почта", "rabgo":"RABGO", "telegram":"Telegram"}
CLOSURES = {"closed":"Вакансия закрыта.", "vacancy_closed":"Вакансия закрыта",
            "vacancy_archived":"Вакансия архивирована", "vacancy_unavailable":"Вакансия недоступна"}


def notification(rows, checked, reviewed=None, *, zone="UTC"):
    """v1.4 delivery boundary. The original render function retains v1.1 fixtures."""
    rows = [dict(row) for row in rows]
    labels = [SOURCES.get(row.get("source")) for row in rows]
    if not labels or None in labels:
        raise ValueError("unverified_source")
    clean = {}
    for row in rows:
        key, kind = row["fingerprint"], row["kind"]
        fields = dict((reviewed or {}).get(key, {}))
        if "time" in fields or kind in ("application_viewed","application_status"):
            raise ValueError("unsupported_notification")
        if category(kind) == "incoming" and fields.get("incoming_verified") is not True:
            raise ValueError("direction_missing")
        if kind in CLOSURES:
            fields.pop("summary", None)
            fields["reason"] = CLOSURES[kind]
        clean[key] = fields
    if len(rows) == 1:
        checked = event_clock(rows[0], {}, zone)
    return render(rows, checked, clean, zone=zone, _source=labels, _v14=True)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--dry-run", action="store_true", required=True)
    parser.parse_args()
    demo = dict(profile="demo", fingerprint="sample", state="pending", kind="message",
                company="Example", vacancy="Demo", source="direct_hh",
                visible_time="2001-02-03T10:12:00Z")
    print(notification([demo], "10:15", {"sample": dict(
        incoming_verified=True, summary="Пример.", vacancy_url_verified=False)}))
