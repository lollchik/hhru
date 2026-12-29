"""Prospective permission checks. Existing stop files always take precedence."""
from dataclasses import dataclass
from enum import Enum


class Scope(Enum):
    SHARED = "shared.v1"
    MARKET_ONLY = "market.coverage.v1"
    CLEAR = "clear.v1"


@dataclass(frozen=True)
class Clearance:
    scope: Scope
    profile: str
    fingerprints: tuple
    chat: int
    topic: int
    owner_verified: bool
    restricted: bool
    destination_verified: bool
    fallback_absent: bool
    market_independently_verified: bool = False


def source_guard(folder, shared):
    for directory in (folder, shared):
        if not directory.is_dir() or directory.is_symlink():
            raise ValueError("unverified_guard_directory")
    for path in (folder / "discovery.stop", shared / "halt", shared / "market-halt"):
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        raise ValueError("stopped")


def ready(policy, profile, keys, folder, shared):
    """Trusted adapter must refresh scope, identity and fallback ledger each time."""
    source_guard(folder, shared)
    verify = policy.get("clearance")
    facts = verify(profile, tuple(keys)) if callable(verify) else None
    if (type(facts) is not Clearance or facts.scope not in (Scope.CLEAR, Scope.MARKET_ONLY)
            or facts.profile != profile or facts.fingerprints != tuple(keys)
            or type(facts.chat) is not int or facts.chat != policy["chat"]
            or type(facts.topic) is not int or facts.topic != policy["topics"][profile]
            or facts.owner_verified is not True or facts.restricted is not False
            or facts.destination_verified is not True or facts.fallback_absent is not True
            or (facts.scope is Scope.MARKET_ONLY and facts.market_independently_verified is not True)):
        raise ValueError("uncertain_clearance")
    source_guard(folder, shared)


def collection_skip(folder, shared):
    """Call under the discovery lock, before claiming the current scan."""
    try:
        source_guard(folder, shared)
    except (OSError, ValueError):
        return "shared_stop"
    return None
