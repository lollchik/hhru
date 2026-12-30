"""Owner-only on-demand audit of existing queue metadata. No enqueue or network."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import stat
import struct
import time
from datetime import datetime, timezone
from contextlib import closing

STATES = {"pending", "uncertain", "confirmed", "ambiguous", "dlq"}
KINDS = {"incoming", "message", "hr_contact", "invitation", "rejection", "meeting_change",
         "offer", "test", "vacancy_closed", "vacancy_archived", "vacancy_unavailable"}


def check(condition):
    if not condition:
        raise ValueError("invalid_metadata")


def private(path, directory=False):
    meta = path.lstat()
    mode = stat.S_IFDIR | 0o700 if directory else stat.S_IFREG | 0o600
    check(meta.st_mode == mode and meta.st_uid == os.getuid() and (directory or meta.st_nlink == 1))
    return meta.st_dev, meta.st_ino, meta.st_mtime_ns, meta.st_ctime_ns


def markers(root):
    paths = (root/"dot-inbox"/"discovery.stop", root/"hh-daily"/"market-halt",
             root/"hh-daily"/"halt")
    return [p.name for p in paths if os.path.lexists(p)]


def timestamp(raw):
    value = datetime.fromisoformat(raw)
    check(value.utcoffset() is not None)
    return value.timestamp()


def classify(row, now, routes):
    key, profile, observed, visible, kind, state, source = row
    if profile not in routes or state not in STATES or type(key) is not str or not re.fullmatch(
            "[0-9a-f]{64}", key):
        return "invalid_metadata"
    try:
        captured = timestamp(observed)
        if captured > now:
            return "invalid_time"
        if state != "pending":
            return state
        event = timestamp(visible)
        if event > captured:
            return "invalid_time"
    except (ValueError, TypeError, OverflowError):
        return "invalid_time"
    if now - event > 300:
        return "stale"
    if source not in ("visible_chat_list", "direct_hh") or kind not in KINDS:
        return "unsupported"
    # A queue row alone never proves identity, incoming direction or non-delivery.
    return "independent_proof_required"


def audit(root, now):
    report = dict(source="unavailable", delivery=False, enqueue=False, checked_epoch=int(now))
    try:
        check(root.is_absolute() and root.resolve(strict=True) == root)
        folder = root/"dot-inbox"
        shared = root/"hh-daily"
        private(folder, True)
        private(shared, True)
        config = folder/"routes.json"
        path = folder/"discovery.sqlite3"
        before = (private(config), private(path), markers(root))
        check(config.stat().st_size <= 16384)
        pairs = json.loads(config.read_text(), object_pairs_hook=list)
        routes = dict(pairs)
        check(0 < len(routes) == len(pairs) == len(set(routes.values())))
        check(all(re.fullmatch("[a-z][a-z0-9_-]{0,31}", k) and type(v) is int and v > 0
                  for k,v in routes.items()))
        # Never create WAL sidecars or inspect live transactions.
        check(not any(os.path.lexists(str(path)+suffix) for suffix in ("-wal","-shm","-journal")))
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            check(db.execute("SELECT type FROM sqlite_master WHERE name='work_events'").fetchone()
                  == ("table",))
            rows = db.execute("""SELECT fingerprint,profile,observed_utc,visible_time,kind,state,source
                                 FROM work_events LIMIT 10001""").fetchall()
            check(len(rows) <= 10000 and len({r[0] for r in rows}) == len(rows))
            counts = Counter(classify(row, now, routes) for row in rows)
            stamps = [timestamp(row[2]) for row in rows if row[1] in routes]
            last = datetime.fromtimestamp(max(stamps), timezone.utc).isoformat() if stamps else None
        check(not any(os.path.lexists(str(path)+suffix) for suffix in ("-wal","-shm","-journal")))
        check(before == (private(config), private(path), markers(root)))
        report.update(audit="snapshot", profiles=len(routes), stops=before[2],
                      last_observation_utc=last, records=len(rows), classifications=dict(counts),
                      states=dict(Counter(r[5] if r[5] in STATES else "unknown" for r in rows)))
    except (ValueError, TypeError, OSError, sqlite3.Error, OverflowError, RuntimeError):
        report.update(audit="unverified")
    return report


def peer(conn):
    pid, uid, gid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    check(uid == os.getuid())


def serve(root, address):
    private(address.parent, True)
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(address))
        address.chmod(0o600)
        listener.listen(4)
        while True:
            conn, _ = listener.accept()
            with conn:
                try:
                    peer(conn)
                    conn.settimeout(2)
                    conn.sendall(json.dumps(audit(root, time.time())).encode()+b"\n")
                except (ValueError, OSError):
                    continue


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("command",choices=("status","serve","check"))
    parser.add_argument("--data-root",type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    if args.command == "check":
        check(args.data_root is not None)
        print(json.dumps(audit(args.data_root,time.time())))
        return
    address = Path("/run/user")/str(os.getuid())/"hh-queue-audit"/"status.sock"
    if args.command == "serve":
        check(args.data_root is not None)
        serve(args.data_root,address)
    else:
        private(address.parent, True)
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(5)
            conn.connect(str(address))
            peer(conn)
            with conn.makefile("rb") as stream:
                print(json.dumps(json.loads(stream.readline(8192))))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("queue_audit_unavailable") from None
