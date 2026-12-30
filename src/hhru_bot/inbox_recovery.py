"""Operator recovery for a single independently attributed unknown incident."""
from contextlib import closing
from dataclasses import dataclass
import fcntl
import json
import os
import sqlite3
import stat
import time


@dataclass(frozen=True)
class Incident:
    profile: str
    utc: int
    marker_ns: int
    ordinary_access: bool


def private(path, mode):
    s = path.lstat()
    if s.st_uid != os.getuid() or s.st_mode != mode:
        raise ValueError("unsafe_state")
    return s.st_dev, s.st_ino, s.st_mtime_ns, s.st_ctime_ns, s.st_size


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def append(directory, name, **fields):
    # Exclusive immutable-by-protocol records. Never truncate a prior decision.
    with (directory / name).open("xb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(json.dumps(dict(fields, recorded_ns=time.time_ns())).encode())
        stream.flush()
        os.fsync(stream.fileno())
    sync_dir(directory)


def recover(root, profile, incident, *, verify, confirmed=False):
    """Trusted adapter holds shared locks and supplies incident evidence and UI check."""
    if (confirmed is not True or not profile or profile != incident.profile
            or incident.ordinary_access is not True or type(incident.utc) is not int
            or type(incident.marker_ns) is not int
            or not 0 < incident.marker_ns // (10 ** 9) <= incident.utc <= int(time.time())):
        raise ValueError("not_authorized")
    private(root, stat.S_IFDIR | 0o700)
    marker = root / "discovery.stop"
    failure = root / "discovery-failure.json"
    queue = root / "discovery.sqlite3"
    archive = root / f"recovery-{incident.utc}"
    expected = dict(utc=incident.utc, stage="unknown", reason="unknown", action="halt")

    def snapshot():
        m, f, q = (private(p, stat.S_IFREG | 0o600) for p in (marker, failure, queue))
        if (m[2] != incident.marker_ns or m[-1] or os.path.lexists(root / "discovery.retry")
                or json.loads(failure.read_bytes()) != expected):
            raise ValueError("not_recoverable")
        return m, f, q

    fd = os.open(root / "discovery.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        original = snapshot()
        with closing(sqlite3.connect(queue.as_uri() + "?mode=ro", uri=True, timeout=0)) as db:
            db.execute("BEGIN")
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("queue_integrity")
            db.execute("SELECT count(*) FROM work_events").fetchone()
            version = db.execute("PRAGMA data_version").fetchone()
            archive.mkdir(mode=0o700)
            sync_dir(root)
            append(archive, "operator.json", incident=expected, confirmed=True,
                   ordinary_access=True, marker_ns=incident.marker_ns)
            try:
                result = verify(profile)
                if (result.get("profile") != profile or result.get("normal") is not True
                        or result.get("exact_owner") is not True or result.get("contact_clear") is not True
                        or result.get("restricted") is not False):
                    raise ValueError("verification_denied")
                db.rollback()
                if snapshot() != original or db.execute("PRAGMA data_version").fetchone() != version:
                    raise ValueError("state_changed")
            except Exception:
                append(archive, "denied.json", approved=False)
                raise ValueError("recovery_stopped") from None
        append(archive, "verified.json", exact_owner=True, contact_clear=True, normal=True,
               restricted=False, approved=True)
        if snapshot() != original:
            raise ValueError("state_changed")
        # Commit point. Only this atomic move releases the collector.
        marker.rename(archive / "original.stop")
        sync_dir(archive)
        sync_dir(root)
        return {"recovered": True, "delivery": False}
