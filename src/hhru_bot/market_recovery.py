"""One operator decision for a pinned, independently diagnosed counter conflict."""
import fcntl
import json
import os
import re
import stat
import time
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class Incident:
    profile: str
    day: str
    marker_ns: int
    stopped_utc: str
    internal_verified: bool


def _check(path, mode):
    s = path.lstat()
    if s.st_uid != os.getuid() or s.st_mode != mode or (stat.S_ISREG(mode) and s.st_nlink != 1):
        raise ValueError("unsafe_path")
    return s.st_dev, s.st_ino, s.st_mtime_ns, s.st_ctime_ns, s.st_size


def _sync(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _record(directory, name, **facts):
    with (directory / name).open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(json.dumps(dict(facts, recorded_ns=time.time_ns())).encode())
        f.flush()
        os.fsync(f.fileno())
    _sync(directory)


def recover(root, incident, *, confirmed=False, idle, verify):
    """Only trusted host code supplies the incident, idle guard and one owner check."""
    if (confirmed is not True or type(incident) is not Incident
            or incident.internal_verified is not True or not root.is_absolute()
            or not re.fullmatch(r"[a-z][a-z0-9_-]*", incident.profile)
            or not re.fullmatch(r"\d{4}-\d\d-\d\d", incident.day)
            or type(incident.marker_ns) is not int):
        raise ValueError("not_authorized")
    _check(root, stat.S_IFDIR | 0o700)
    stamp = datetime.fromisoformat(incident.stopped_utc)
    if (stamp.tzinfo != timezone.utc or stamp.date().isoformat() != incident.day
            or not 0 < incident.marker_ns // (10**9) <= stamp.timestamp() <= time.time()):
        raise ValueError("invalid_time")
    marker = root / "halt"
    key = "evening-" + incident.day + "-" + incident.profile
    failure = root / (key + "-stop.json")
    claim = root / (key + ".claim")
    archive = root / f"counter-recovery-{incident.marker_ns}"
    expected = dict(stage="market", stop="count_conflict", outcome="probe_failed",
                    observed_utc=incident.stopped_utc)
    empty = dict(cohort_present=False, visible=None, keyed=0, ambiguous=None,
                 reason_labels={}, missing_key=None, unknown_status=None, unknown_date=None)

    def snapshot():
        for other in (root / "market-halt", root.parent / "dot-inbox" / "discovery.stop",
                      root / (key + ".json"), root / (key + "-diagnostic.json"),
                      root / ("evening-" + incident.day + "-receipt.json")):
            try:
                other.lstat()
            except FileNotFoundError:
                continue
            raise ValueError("conflicting_state")
        if idle() is not True:
            raise ValueError("not_idle")
        m, c, f = (_check(p, stat.S_IFREG | 0o600) for p in (marker, claim, failure))
        if (m[2] != incident.marker_ns or m[-1] or c[-1] or c[2] > m[2]
                or f[2] < m[2] or f[-1] > 2048
                or json.loads(failure.read_bytes()) != dict(expected, **empty)):
            raise ValueError("incident_mismatch")
        return m, c, f

    with ExitStack() as stack:
        for name in ("discovery", "global", incident.profile):
            path = root / (name + ".lock")
            _check(path, stat.S_IFREG | 0o600)
            lock = stack.enter_context(os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        original = snapshot()
        archive.mkdir(mode=0o700)
        _sync(root)
        _record(archive, "operator.json", incident=expected, confirmed=True,
                marker_ns=incident.marker_ns, internal_verified=True)
        try:
            if snapshot() != original:
                raise ValueError
            result = verify(incident.profile)
            if (result.get("profile") != incident.profile or result.get("owner_http") != 200
                    or result.get("owner_check") != "exact_name" or result.get("name_match") is not True
                    or result.get("contact_clear") is not True or result.get("provenance") is not True
                    or result.get("restricted") is not False or "stop" in result):
                raise ValueError
            if snapshot() != original:
                raise ValueError
        except Exception:
            _record(archive, "denied.json", approved=False)
            raise ValueError("verification_stopped") from None
        _record(archive, "verified.json", approved=True, exact_owner=True, restricted=False)
        if snapshot() != original:
            raise ValueError("state_changed")
        marker.rename(archive / "original.stop")
        _sync(archive)
        _sync(root)
        return "archived"


def check_owner(profile, *, provenance, session, launch, owner, identity, contact):
    """Host supplies existing trusted in-memory bindings. No sign-in or list access."""
    if provenance(profile) is not True:
        raise ValueError("unverified_session")
    with launch(session, headless=True) as ctx:
        result = owner(ctx, identity, contact)
    # The audited native owner guard reaches this exact terminal shape only
    # after its final challenge, login, name and contact checks.
    if result != dict(stage="owner_identity", owner_http=200, name_match=True,
                      owner_check="exact_name", contact_clear=True):
        raise ValueError("uncertain_owner")
    return dict(profile=profile, provenance=True, restricted=False,
                owner_http=result.get("owner_http"), owner_check=result.get("owner_check"),
                name_match=result.get("name_match"), contact_clear=result.get("contact_clear"))
