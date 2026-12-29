"""Profile is selected by the destination topic, never mixed in one body."""
import html
import re

TITLES={
    "rejection":("❌","Отказ","Отказы"),
    "incoming":("💬","Новое сообщение","Новые сообщения"),
    "invitation":("📅","Приглашение","Приглашения"),
    "meeting_change":("🔄","Изменение встречи","Изменения встреч"),
    "test":("📝","Тестовое","Тестовые"),
    "offer":("🤝","Предложение","Предложения"),
    "status":("👁️","Статус","Статусы"),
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
    return "<b>"+label+":</b> "+html.escape(value,quote=False)


def visible_units(body):
    plain=html.unescape(body.replace("<b>","").replace("</b>",""))
    return len(plain.encode("utf-16-le"))//2


def render(rows,checked,reviewed=None):
    """Only trusted, location-free summaries may supply optional fields."""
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
    for row in rows:
        if row["state"]!="pending":
            raise ValueError("not_pending")
        fields=reviewed.get(row["fingerprint"],{})
        block=[line("Работодатель",row["company"]),line("Вакансия",row["vacancy"])]
        if fields.get("summary"):
            block.append(line("Что написали / изменилось",fields["summary"]))
        elif kind=="incoming":
            raise ValueError("review_required")
        if kind=="rejection":
            reason=fields.get("reason")
            if row["kind"] in ("closed","vacancy_closed"):
                reason="Вакансия закрыта"
            if not reason:
                reason={"отказ: вакансия закрыта":"Вакансия закрыта",
                        "rejection: position closed":"Вакансия закрыта",
                        "отказ: не подошли":"Не подошли",
                        "rejection: not suitable":"Не подошли"}.get(row["excerpt"].casefold())
            block.append(line("Причина",reason or "не указана"))
        for key,label in (("deadline","Срок"),("action","Что требуется")):
            if fields.get(key):
                block.append(line(label,fields[key]))
        block.append(line("Источник","HH"))
        parts.append("\n".join(block))
    body="\n\n".join(parts)
    if visible_units(body)>3900:
        raise ValueError("split_required")
    return body
