"""Ephemeral proof supplied by the reviewing adapter. Never mine a preview."""
from dataclasses import dataclass, field
from datetime import datetime
import re


@dataclass(frozen=True)
class ContactProof:
    profile: str
    fingerprint: str
    source: str
    kind: str
    visible_time: str
    channel: str
    address: str = field(repr=False)
    name: str | None = field(repr=False)
    incoming: bool
    recruiter: bool
    work_channel: bool
    automated: bool
    full_message_verified: bool


def _valid(channel, value):
    if type(value) is not str or not 1 <= len(value) <= 254:
        return False
    if channel == "phone":
        return bool(re.fullmatch(r"\+[1-9][0-9]{7,14}", value))
    if channel == "telegram":
        return bool(re.fullmatch(r"(?:@|https://t[.]me/)[A-Za-z][A-Za-z0-9_]{4,31}", value)
                    and not value.lower().endswith("bot"))
    if channel == "email":
        local, sep, domain = value.partition("@")
        return bool(sep and re.fullmatch(r"[a-zA-Z0-9_+.-]{1,64}", local)
                    and not local.startswith(".") and not local.endswith(".") and ".." not in local
                    and re.fullmatch(r"(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?[.])+[a-zA-Z]{2,63}",domain))
    return False


def contact_line(row, fields):
    """Require one exact, independently confirmed professional contact."""
    if row["kind"] != "hr_contact" and not {"contact","contact_name","contact_proof"} & fields.keys():
        return None
    proof = fields.get("contact_proof")
    value = fields.get("contact")
    name = fields.get("contact_name")
    if (type(proof) is not ContactProof or proof.incoming is not True
            or proof.recruiter is not True or proof.work_channel is not True
            or proof.full_message_verified is not True or proof.automated is not False
            or not all(type(v) is str and v.strip() for v in
                       (proof.profile, proof.fingerprint, proof.source, proof.visible_time))
            or proof.source not in ("visible_chat_list","direct_hh","email","pulse","rabgo","telegram")
            or any(row[k] != getattr(proof,k) for k in
                   ("profile","fingerprint","source","kind","visible_time"))
            or value != proof.address or name != proof.name or not _valid(proof.channel, value)):
        raise ValueError("unverified_contact")
    if datetime.fromisoformat(proof.visible_time).utcoffset() is None:
        raise ValueError("unverified_contact_clock")
    if name is not None and (type(name) is not str or not 1 <= len(name) <= 80
                             or name != name.strip() or not name[0].isalpha()
                             or not all(ch.isalpha() or ch in " .-’'" for ch in name)):
        raise ValueError("unverified_contact_name")
    if any(value.casefold() in str(fields.get(k,"")).casefold()
           for k in ("summary","reason","deadline","action")):
        raise ValueError("duplicate_contact")
    return f"{name} · {value}" if name else value
