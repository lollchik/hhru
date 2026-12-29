"""Prospective assessment of a new scan. No marker migration or recovery."""
from enum import Enum


class Scope(Enum):
    SHARED = "shared.v1"
    MARKET_ONLY = "market.coverage.v1"
    COMPLETE = "complete.v1"

    @property
    def full_analytics(self):
        return self is Scope.COMPLETE


def assess(sample, *, unobstructed, owner_verified, independent_check):
    """Called by a trusted future adapter on the just-completed guarded scan.

    Never use a reason string, old incident, or partial saved aggregate as input.
    Any uncertainty defaults to a shared stop. This does not authorize delivery.
    """
    if (unobstructed is not True or owner_verified is not True
            or not callable(independent_check) or type(sample) is not dict
            or "stop" in sample):
        return Scope.SHARED
    try:
        c = sample["coverage"]
        if type(c) is not dict or "stop" in c:
            return Scope.SHARED
        expected, unique = c["expected_initial"], c["unique_count"]
        sizes = c["page_sizes"]
        if (type(sizes) is not list or not 1 <= len(sizes) <= 100
                or any(type(n) is not int or n <= 0 for n in [expected, unique, *sizes])
                or sample["page_sizes"] != sizes or sample["homepage_count"] != expected
                or sample["unique"] != unique or sample["visible"] != sum(sizes)
                or c["raw_count"] != sum(sizes) or c["duplicate_count"] != 0
                or unique != sum(sizes) or c["next_present"] is not False
                or c["validated_next"] is not False):
            return Scope.SHARED
        sequence = [True]*(len(sizes)-1) + [False]
        for field in ("validated_next_by_page","next_present_by_page"):
            values = c[field]
            if len(values) != len(sequence) or any(a is not b for a,b in zip(values,sequence)):
                return Scope.SHARED
        counters = c["expected_by_page"]
        if (len(counters) != len(sizes) or c["expected_final"] != counters[-1]
                or any(v is not None and (type(v) is not int or v < 0) for v in counters)):
            return Scope.SHARED
        reasons = set()
        if any(v is not None and v != expected for v in counters):
            reasons.add("counter_changed")
        if sum(sizes[:-1]) >= expected:
            reasons.add("next_at_or_above_expected")
        if unique != expected:
            reasons.add("count_mismatch")
        if (set(c["anomalies"]) != reasons or c["status"] != ("partial" if reasons else "complete")
                or sample["complete"] is not (not reasons)
                or c["reason"] != (c["anomalies"][0] if reasons else "complete")
                or independent_check(sample) is not True):
            return Scope.SHARED
        return Scope.MARKET_ONLY if reasons else Scope.COMPLETE
    except Exception:
        return Scope.SHARED
