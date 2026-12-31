"""Offline Bot API update handler. No polling, network, shell or credential access."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
import re
import sqlite3
import stat

from .inbox_scope import collection_skip

HELP = ("/status — состояние источника\n/stats — счётчики откликов\n"
        "/funnel — доли статусов\n/market — выборка рекомендаций\n"
        "/views — просмотры одного резюме\n/unread — чаты с непрочитанными, следующая страница /unread2\n"
        "/chats — последний сохранённый фрагмент в теме профиля\n/draft — доступность ответа\n"
        "Команды читают локальные снимки. Для ответа используйте кнопку в профильной теме.")
COMMANDS = ("help", "status", "stats", "funnel", "market", "views", "draft", "chats", "unread")


@dataclass(frozen=True)
class Route:
    topic: int
    profile: str
    users: frozenset


@dataclass(frozen=True)
class Policy:
    chat: int
    bot: str
    routes: tuple
    private_forum_verified: bool = False
    audience_verified: bool = False


def positive(n):
    return type(n) is int and n > 0


def authorize(update, policy, now):
    if (type(policy) is not Policy or policy.private_forum_verified is not True
            or policy.audience_verified is not True or type(policy.chat) is not int
            or policy.chat >= 0 or not re.fullmatch(r"[a-zA-Z0-9_]{2,29}[Bb][Oo][Tt]", policy.bot)
            or type(policy.routes) is not tuple or not policy.routes):
        return
    routes = {}
    seen = set()
    for r in policy.routes:
        if (type(r) is not Route or not positive(r.topic) or r.topic in routes
                or not re.fullmatch(r"P[1-9][0-9]{0,5}", r.profile) or r.profile in seen
                or type(r.users) is not frozenset or not r.users or not all(map(positive, r.users))):
            return
        routes[r.topic] = r
        seen.add(r.profile)
    if set(update) != {"update_id", "message"} or not positive(update["update_id"]):
        return
    msg = update["message"]
    chat, user, topic = msg["chat"], msg["from"], msg["message_thread_id"]
    if (chat["type"] != "supergroup" or chat.get("is_forum") is not True
            or type(chat["id"]) is not int or chat["id"] != policy.chat
            or msg.get("is_topic_message") is not True or not positive(topic)
            or topic not in routes or user.get("is_bot") is not False
            or not positive(user["id"]) or user["id"] not in routes[topic].users
            or not positive(msg["message_id"]) or not positive(msg["date"])
            or not 0 <= now - msg["date"] <= 120
            or any(k.startswith("forward") or k in ("sender_chat", "via_bot", "edit_date",
                   "is_automatic_forward", "external_reply", "business_connection_id") for k in msg)):
        return
    text = msg["text"]
    if msg["entities"] != [dict(type="bot_command", offset=0, length=len(text))]:
        return
    command, sep, target = text.partition("@")
    if not (command in {"/"+c for c in COMMANDS} or re.fullmatch(r"/unread(?:[2-9]|[1-9][0-9])", command)):
        return
    if sep and target.casefold() != policy.bot.casefold():
        return
    return routes[topic], command[1:]


def number(n):
    if n is not None and (type(n) is not int or not 0 <= n <= 999999999):
        raise ValueError
    return "—" if n is None else str(n)


def timestamp(value, now):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() != timezone.utc.utcoffset(None) or stamp.timestamp() > now:
        raise ValueError
    return stamp.strftime("%d.%m.%Y %H:%M UTC")


def market(row):
    pages, payload = row[1:]
    sample = json.loads(payload)
    if (type(sample) is not dict or sample.get("observed_utc") != row[0]
            or not positive(pages) or pages > 100 or type(sample.get("complete")) is not bool):
        raise ValueError
    sizes = sample["page_sizes"]
    unique, visible, total = (sample[k] for k in ("unique", "visible", "homepage_count"))
    missing, unknown = sample["missing"], sample["unrecognized"]
    for n in (unique, visible, total, missing, unknown):
        number(n)
    if (not isinstance(sizes, list) or len(sizes) != pages or not all(map(positive, sizes))
            or sum(sizes) != visible or not positive(unique) or unique > visible
            or missing + unknown > unique or sample["complete"] and unique != total):
        raise ValueError
    coverage = "полный по счётчику" if sample["complete"] else "частичный"
    return (f"Рекомендации · охват {coverage}\nУникальных вакансий {unique}, страниц {pages}\n"
            f"Счётчик «Для вас» {number(total)}\nБез зарплаты {missing}, не распознано {unknown}")


def aggregate(root, profile, command, now):
    """Read only fixed aggregate columns from the installed observation stores."""
    if not re.fullmatch(r"P[1-9][0-9]{0,5}", profile) or command not in ("stats", "funnel", "market", "views"):
        raise ValueError
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError
    path = root / ("market-observations.sqlite3" if command == "market" else "observations.sqlite3")
    for p, mode in ((root, stat.S_IFDIR | 0o700), (path, stat.S_IFREG | 0o600)):
        info = p.lstat()
        if info.st_uid != os.getuid() or info.st_mode != mode or p == path and info.st_nlink != 1:
            raise ValueError
    sql = """SELECT observed_utc,total,waiting,rejected,interviews FROM observation
             WHERE profile=? AND source='hhru/negotiations' AND coverage='visible_tab_counters'"""
    if command == "market":
        sql = """SELECT observed_utc,pages,aggregate_json FROM samples
                 WHERE profile=? AND scope='home:recommended'"""
    elif command == "views":
        sql = """SELECT observed_utc,all_time,new_views FROM resume_view_summary
                 WHERE profile=? AND scope='single_resume' AND source='visible_history_summary'
                 AND visible_cards=1"""
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        rows = db.execute(sql+" ORDER BY observed_utc DESC LIMIT 2", (profile,)).fetchall()
    if not rows or len(rows) == 2 and rows[0][0] == rows[1][0]:
        raise ValueError
    row = rows[0]
    stamp = timestamp(row[0], now)
    if command == "market":
        body = market(row)
    else:
        values = [number(n) for n in row[1:]]
        total = row[1]
        if total is None or any(n is not None and n > total for n in row[2:]):
            raise ValueError
        if command == "views":
            body = f"Одно резюме · всего {values[0]}\nНовые {values[1]} · период не указан"
        else:
            labels = ("Ожидание", "Отказ", "Собеседование")
            if command == "funnel":
                body = f"Доли статусов из {total} · конверсии неизвестны"
                amounts = [f"{100*n/total:.1f}%" if total and n is not None else "—" for n in row[2:]]
            else:
                body = f"Снимок откликов · всего {total}"
                amounts = values[1:]
            body += "".join(f"\n{k} {v}" for k, v in zip(labels, amounts))
    return f"STALE · HH · {stamp}\n{body}"


def handle(update, policy, root, *, now, authenticated=False):
    """For trusted, already authenticated and deduplicated Bot API updates only."""
    try:
        if authenticated is not True or not positive(now):
            return
        decision = authorize(update, policy, now)
    except (AttributeError, KeyError, TypeError, ValueError):
        return
    if not decision:
        return
    route, command = decision
    text = preview(root, route.profile, command, now)
    return dict(chat_id=policy.chat, message_thread_id=route.topic, text=text,
                protect_content=True, link_preview_options={"is_disabled": True})


def preview(root, profile, command, now):
    data = root / "hh-daily"
    if command == "help":
        text = HELP
    elif command == "chats" or command.startswith("unread"):
        text = "Архив доступен только в проверенной теме профиля."
    elif command == "draft":
        text = "Черновики и отправка работодателю пока недоступны."
    elif command == "status":
        stopped = collection_skip(root / "dot-inbox", data)
        state = "Действует остановка." if stopped else "Доступ HH не проверен."
        text = state + " Команды читают локальные снимки. Ответы работодателю отключены."
    else:
        try:
            text = aggregate(data, profile, command, now)
        except (OSError, sqlite3.Error, KeyError, ValueError, TypeError, RuntimeError, OverflowError):
            text = "Нет подтверждённых данных."
    return text
