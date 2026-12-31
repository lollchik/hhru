"""Read-only incident triage. No login, network, clearance or recovery capability."""
import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat

from .inbox_scope import collection_skip


@dataclass(frozen=True)
class Evidence:
    """Abstract findings from independent review. Never accepted as CLI arguments."""
    marker_ns: int
    incident: str
    account: str
    route: str
    observed_ns: int
    finding: str
    status: int | None
    redirect: bool
    restriction: bool


def review(marker_ns, now_ns, original, *, expected_binding):
    """Checklist only. Inputs require external provenance verification, see docs."""
    if type(marker_ns) is not int or type(now_ns) is not int or not 0 < marker_ns < now_ns:
        return "invalid_clock"
    if type(original) is not Evidence:
        return "missing_evidence"
    if ((original.incident, original.account, original.route) != expected_binding
            or type(original.marker_ns) is not int or original.marker_ns != marker_ns
            or type(original.observed_ns) is not int
            or not marker_ns <= original.observed_ns <= now_ns
            or any(type(v) is not str or not v.strip()
                   for v in (original.incident, original.account, original.route, original.finding))):
        return "conflicting_evidence"
    if original.redirect is not False or original.restriction is not False:
        return "unsafe_or_unknown"
    if original.finding == "ordinary_missing_route_independently_verified":
        if type(original.status) is int and original.status in (404, 410):
            return "documented_route_error_still_stopped"
    elif original.finding == "unrecorded_response" and original.status is None:
        return "original_or_official_evidence_required"
    return "unsafe_or_unknown"


def metadata(path, directory=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if not directory:
            return None
        raise
    expected = stat.S_IFDIR | 0o700 if directory else stat.S_IFREG | 0o600
    if (info.st_uid != os.getuid() or info.st_mode != expected
            or not directory and (info.st_nlink != 1 or info.st_size != 0)):
        raise ValueError("untrusted_metadata")
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns


def diagnose(root):
    result = dict(recovery=False, network=False, decision="unverified_metadata")
    try:
        if not root.is_absolute() or root.resolve(strict=True) != root:
            return result
        folder, shared = root / "dot-inbox", root / "hh-daily"
        paths = {"market-halt": shared / "market-halt", "halt": shared / "halt",
                 "discovery.stop": folder / "discovery.stop"}

        def snapshot():
            return (metadata(folder, True), metadata(shared, True),
                    {name: metadata(path) for name, path in paths.items()})

        before = snapshot()
        guard = collection_skip(folder, shared)
        if before != snapshot():
            return result
        markers = [key for key, value in before[2].items() if value is not None]
        if bool(markers) != bool(guard):
            return result
        result.update(markers=markers, guard=guard, decision="outside_scope")
        if "market-halt" in markers:
            result.update(decision="unattributed_marker",
                          message="Причина остановки не записана в маркере. "
                                  "Повторный вход её не установит. Сбор остаётся остановленным.",
                          required=["original_or_official_evidence", "documented_access_scope",
                                    "independent_review_of_all_stops"])
    except (OSError, ValueError, RuntimeError):
        pass
    return result


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--data-root", type=Path, required=True)
    result = diagnose(parser.parse_args().data_root)
    print(json.dumps(result, sort_keys=True, ensure_ascii=False))
    if result["decision"] == "unverified_metadata":
        return 2
    return 3 if result["guard"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
