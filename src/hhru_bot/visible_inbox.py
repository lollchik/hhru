"""One already opened, visible work conversation. No navigation or delivery."""
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from urllib.parse import urlsplit


def visible_messages(page, vacancy):
    """Keep content in memory. Never derive a conversation ID from DOM attributes."""
    widget = page.locator('[data-qa="chatik-widget-content"]:visible')
    link = widget.locator('[data-qa="chatik-header-vacancy-link"]:visible')
    if widget.count() != 1 or link.count() != 1:
        raise ValueError("ambiguous_header")
    target = urlsplit(link.evaluate("a=>a.href"))
    if (target.scheme != "https" or target.netloc != "hh.ru"
            or target.path != "/vacancy/" + vacancy):
        raise ValueError("unexpected_vacancy")
    bubbles = widget.locator('[data-qa="chat-bubble-message"]:visible')
    if not 1 <= bubbles.count() <= 50:
        raise ValueError("unsupported_window")
    rows = bubbles.evaluate_all("""nodes => nodes.map(b => {
        const visible = e => e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})
            && e.getClientRects().length;
        const container = b.closest('[data-qa^="chatik-chat-message-"]');
        if (!container || !visible(container)) return null;
        const select = qa => [...container.querySelectorAll('[data-qa="'+qa+'"]')].filter(visible);
        const unique = qa => select(qa).length === 1 ? select(qa)[0].innerText.trim() : '';
        if (select('chat-bubble-message').length !== 1) return null;
        return {text:unique('chat-bubble-text'), clock:unique('chat-bubble-display-time'),
            own:!!b.closest('[class*="message-my--"]'),
            avatar:select('chat-bubble-avatar').length === 1,
            system:select('chat-bubble-label').length > 0,
            receipt:select('chat-bubble-icon-read').length > 0};
    })""")
    return [r for r in rows if r]


def candidate(rows, expected_clock, terms):
    """Require independent confirmation. An absent outgoing marker alone is insufficient."""
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", expected_clock):
        raise ValueError("invalid_clock")
    if len(set(terms)) < 2 or not all(t.strip() for t in terms):
        raise ValueError("insufficient_evidence")
    matches = []
    for row in rows:
        if (row["own"] or row["system"] or row["receipt"] or not row["avatar"]
                or row["clock"] != expected_clock):
            continue
        text = " ".join(row["text"].casefold().split())
        if all(term.casefold() in text for term in terms):
            matches.append(text)
    if len(matches) != 1:
        raise ValueError("unconfirmed_message")
    return matches[0]


def observe(db: sqlite3.Connection, profile, vacancy, day, clock, body):
    """One scoped first observation, never a delivery receipt. Day is caller-confirmed."""
    if not profile or not vacancy or not body:
        raise ValueError("invalid_observation")
    def digest(parts):
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()
    scope = digest([profile, vacancy])
    key = digest([scope, day.isoformat(), clock, body])
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS visible_events(
            fingerprint TEXT PRIMARY KEY, scope TEXT NOT NULL, observed_utc TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('baseline','pending')))""")
        db.execute("""INSERT OR IGNORE INTO visible_events
            SELECT ?, ?, ?, CASE WHEN EXISTS(
            SELECT 1 FROM visible_events WHERE scope=?) THEN 'pending' ELSE 'baseline' END""",
            (key, scope, datetime.now(timezone.utc).isoformat(timespec="seconds"), scope))
        return db.execute("SELECT state FROM visible_events WHERE fingerprint=?", (key,)).fetchone()[0]


def collect(page, db, profile, vacancy, day, clock, terms):
    """Observe one corroborated message from an already visible widget."""
    body = candidate(visible_messages(page, vacancy), clock, terms)
    return observe(db, profile, vacancy, day, clock, body)


def counts(db):
    result = {"baseline": 0, "pending": 0}
    result.update(db.execute("SELECT state, count(*) FROM visible_events GROUP BY state"))
    return result
