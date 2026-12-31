"""Pure delta for two authenticated observations of the same work chat.

Only a trusted integration may construct observations. No preview, HTML import,
or user-supplied timestamp constitutes authenticated evidence.
"""
from dataclasses import dataclass
import hashlib
import json

from .profile_hub import Event, require


@dataclass(frozen=True)
class Message:
    key: str
    direction: str
    sent: int
    text: str


@dataclass(frozen=True)
class Window:
    profile: str
    verified_owner: str
    dialogue: str
    employer: str
    vacancy: str
    observed: int
    messages: tuple
    verified: bool = False


def delta(profile, previous, current, now):
    """Emit only new inbound work messages following a proved contiguous overlap."""
    for window in (current,previous):
        if window is None:
            continue
        require(type(window) is Window and window.verified is True
                and window.profile == window.verified_owner == profile
                and all(type(s) is str and s.strip() for s in
                        (profile,window.dialogue,window.employer,window.vacancy))
                and type(window.observed) is int and 0 < window.observed <= now
                and type(window.messages) is tuple and 1 <= len(window.messages) <= 500)
        seen = set()
        last = 0
        for item in window.messages:
            require(type(item) is Message and type(item.key) is str and item.key.strip()
                    and item.key not in seen and item.direction in ("incoming","own","system","unknown")
                    and type(item.sent) is int and 0 < item.sent <= window.observed
                    and last <= item.sent and type(item.text) is str and item.text.strip())
            seen.add(item.key)
            last = item.sent
    require(current is not None)
    if previous is None:
        return ()
    require((current.dialogue,current.employer,current.vacancy)==
            (previous.dialogue,previous.employer,previous.vacancy)
            and previous.observed < current.observed)
    old, new = previous.messages,current.messages
    overlap = {m.key for m in old} & {m.key for m in new}
    n = len(overlap)
    require(n and old[-n:] == new[:n])
    events=[]
    for msg in new[n:]:
        if msg.direction in ("own","system"):
            continue
        require(msg.direction=="incoming" and previous.observed < msg.sent
                and now-msg.sent <= 300)
        key=hashlib.sha256(json.dumps([profile,current.dialogue,msg.key]).encode()).hexdigest()
        events.append(Event(profile,key,"message","direct_hh",current.observed,msg.sent,
                            current.employer,current.vacancy,
                            dict(incoming_verified=True,summary=" ".join(msg.text.split())),True))
    require(len(events)<=30)
    return tuple(events)
