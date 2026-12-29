"""Offline General contact journal. No runtime subscription or network adapter."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
import re
import sqlite3

from .inbox_contact import contact_line, ContactProof
from .inbox_format import category, line, visible_units
from .inbox_scope import ready

SOURCES = {"direct_hh": "HH", "email": "Почта", "pulse": "Почта",
           "rabgo": "RABGO", "telegram": "Telegram"}


@dataclass(frozen=True, repr=False)
class Entry:
    proof: ContactProof
    employer: str
    vacancy: str
    logical_id: str
    binding_verified: bool = False


@dataclass(frozen=True)
class Audience:
    chat: int
    topic: int
    private_forum: bool
    general_verified: bool
    members_confirmed: bool


def render(entry):
    p = entry.proof
    if (entry.binding_verified is not True or p.source not in SOURCES
            or category(p.kind) == "status"
            or not re.fullmatch("[0-9a-f]{64}", entry.logical_id)
            or not re.fullmatch("[0-9a-f]{64}", p.fingerprint)):
        raise ValueError("unverified_binding")
    row = {k: getattr(p, k) for k in ("profile", "fingerprint", "kind", "visible_time", "source")}
    contact = contact_line(row, dict(contact=p.address, contact_name=p.name, contact_proof=p))
    body = "\n".join(("❗ <b>Контакт HR</b>", line("Профиль", p.profile),
                      line("Работодатель", entry.employer), line("Вакансия", entry.vacancy),
                      line("Контакт", contact), line("Источник", SOURCES[p.source])))
    if visible_units(body) > 4096:
        raise ValueError("too_long")
    return body


def _digest(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def simulate(db, entry, policy, folder, shared, mock):
    """Dedicated synthetic ledger only. Commit the uncertain claim before mock I/O."""
    if policy.get("simulate") is not True:
        raise ValueError("disabled")
    if db.in_transaction or db.isolation_level is None:
        raise ValueError("dedicated_transaction_required")
    p = entry.proof
    body = render(entry)
    if p.profile not in policy.get("profiles", ()) or type(policy.get("profiles")) is not tuple:
        raise ValueError("profile")
    chat, topic = policy["chat"], policy["general_topic"]
    if type(chat) is not int or chat >= 0 or type(topic) is not int or topic <= 0:
        raise ValueError("target")

    def guard():
        facts = policy["audience"]()
        if (type(facts) is not Audience or type(facts.chat) is not int
                or type(facts.topic) is not int
                or facts != Audience(chat, topic, True, True, True)
                or any(x is not True for x in (facts.private_forum, facts.general_verified,
                                                facts.members_confirmed))):
            raise ValueError("audience")
        ready(dict(policy, topics={p.profile: topic}), p.profile, [p.fingerprint], folder, shared)

    guard()
    address = p.address.casefold()
    if p.channel == "telegram":
        address = address.removeprefix("https://t.me/").removeprefix("@")
    scope = (chat, topic, p.profile)
    event = _digest(*scope, entry.logical_id)
    contact = _digest(*scope, p.channel, address)
    binding = _digest(entry.employer, entry.vacancy, p.name, category(p.kind))
    db.execute("""CREATE TABLE IF NOT EXISTS general_mock(
        event TEXT PRIMARY KEY, contact TEXT UNIQUE NOT NULL, binding TEXT NOT NULL,
        state TEXT NOT NULL, receipt TEXT UNIQUE)""")
    with db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT event,contact,binding,state FROM general_mock "
                          "WHERE event=? OR contact=?", (event, contact)).fetchall()
        if rows:
            if rows == [(event, contact, binding, "confirmed")]:
                return "duplicate"
            raise ValueError("manual_review")
        db.execute("INSERT INTO general_mock VALUES(?,?,?,'ambiguous',NULL)",
                   (event, contact, binding))
    guard()
    try:
        result = mock(chat, topic, body)
        if (type(result) is not dict or result.get("ok") is not True
                or any(type(result.get(k)) is not int for k in ("chat", "topic", "message"))
                or (result["chat"], result["topic"]) != (chat, topic) or result["message"] <= 0):
            return "ambiguous"
        with db:
            changed = db.execute("UPDATE general_mock SET state='confirmed',receipt=? "
                                 "WHERE event=? AND state='ambiguous'",
                                 (_digest(chat, result["message"]), event))
            if changed.rowcount != 1:
                return "ambiguous"
    except Exception:
        return "ambiguous"
    return "confirmed"


def demo():
    proof = ContactProof("Demo", "a"*64, "direct_hh", "invitation",
                         "2001-01-01T10:00:00+00:00", "email", "jobs@example.invalid",
                         "Demo", True, True, True, False, True)
    return Entry(proof, "Example", "Example role", "b"*64, True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(allow_abbrev=False)
    cli.add_argument("--dry-run", action="store_true", required=True)
    cli.parse_args()
    print(render(demo()))
