"""One guarded homepage observation, optionally followed by a scoped market scan."""
from dataclasses import dataclass
from datetime import datetime, timezone

from .home_metrics import HOME, MARKERS, parse
from .visible_market import link, scan_pages, utc_now


@dataclass(frozen=True)
class Owner:
    """Trusted host evidence bound to this browser context and this run only."""
    profile: str
    run: str
    verified_at: str
    provenance: bool
    exact_owner: bool
    contact_clear: bool
    restricted: bool
    http: int


@dataclass(frozen=True)
class SamplePage:
    """Ephemeral evidence from the guarded reader. Never persist page rows."""
    owner: Owner
    context: object
    observed_utc: str
    rows: list
    navigation: dict


@dataclass(frozen=True)
class Total:
    profile: str
    run: str
    observed_utc: str
    count: int
    source: str = "hh.home.selected_recommended.visible_count"


@dataclass(frozen=True)
class Observation:
    total: Total
    coverage: str
    analyzed_unique: int | None = None
    sample: dict | None = None


def _utc(stamp):
    value = datetime.fromisoformat(stamp)
    if value.tzinfo != timezone.utc:
        raise ValueError("unverified_clock")
    return value


def observe(home, profile, *, verify, save_total, read=None, max_pages=3):
    """Call verify(home) before and after each operation, without new navigation.

    The host must enforce existing shared guards, authenticate this exact
    context and supply a fresh opaque run key. Its guarded read accepts
    (owner, url, parser). No externally supplied sample can be attached.
    """
    if not callable(save_total) or (read is not None and
            (not callable(read) or type(max_pages) is not int or not 1 <= max_pages <= 20)):
        raise ValueError("invalid_request")
    context = home.context
    owner = verify(home)

    def guard():
        if (type(owner) is not Owner or type(profile) is not str or not profile.strip()
                or owner.profile != profile or type(owner.run) is not str or not owner.run.strip()
                or owner.provenance is not True or owner.exact_owner is not True
                or owner.contact_clear is not True or owner.restricted is not False
                or type(owner.http) is not int or owner.http != 200
                or home.context is not context or home.url != HOME):
            raise ValueError("unverified_owner")
        current = verify(home)
        if type(current) is not Owner or current != owner or current.restricted is not False:
            raise ValueError("scope_changed")

    guard()
    metrics = parse(home.evaluate(MARKERS))
    n = metrics["recommended"]
    if type(n) is not int or n < 0:
        raise ValueError("unverified_total")
    guard()
    observed = utc_now()
    if not 0 <= (_utc(observed) - _utc(owner.verified_at)).total_seconds() <= 300:
        raise ValueError("stale_identity")
    total = Total(profile, owner.run, observed, n)
    save_total(total)
    if read is None or n == 0:
        return Observation(total, "not_sampled")
    guard()
    initial = link(home, metrics)
    guard()
    if not initial:
        return Observation(total, "unknown")

    previous = observed

    def guarded(url, parser):
        nonlocal previous
        guard()
        started = utc_now()
        if not 0 <= (_utc(started)-_utc(observed)).total_seconds() <= 1200:
            raise ValueError("expired_observation")
        result = read(owner, url, parser)
        guard()
        if (type(result) is not SamplePage or result.owner != owner
                or result.context is not context
                or not _utc(previous) <= _utc(started) <= _utc(result.observed_utc) <= _utc(utc_now())):
            raise ValueError("page_scope_mismatch")
        previous = result.observed_utc
        return result.rows, result.navigation

    # Exceptions propagate, including site refusals. The earlier point-in-time
    # counter remains a separate record and cannot authorize another request.
    sample = scan_pages(n, initial, guarded, max_pages)
    guard()
    c = sample["coverage"]
    start, end = _utc(c["started_utc"]), _utc(c["observed_utc"])
    if (not _utc(observed) <= start <= end <= _utc(utc_now())
            or not 0 <= (end-_utc(observed)).total_seconds() <= 1200
            or c["expected_initial"] != n or sample["homepage_count"] != n
            or any(not start <= _utc(t) <= end for t in c["page_observed_utc"])):
        raise ValueError("sample_scope_mismatch")
    unique = sample["unique"]
    if type(unique) is not int or unique <= 0 or unique != c["unique_count"]:
        raise ValueError("invalid_sample")
    full = (sample["complete"] is True and c["status"] == "complete"
            and not c["anomalies"] and c["validated_next"] is False
            and c["next_present"] is False and c["duplicate_count"] == 0
            and unique == n == c["raw_count"])
    if sample["complete"] is not full:
        raise ValueError("inconsistent_coverage")
    return Observation(total, "complete" if full else "partial", unique, sample)
