"""Finding and control statuses: their names, which ones are gaps, which ones an
exception may hold, and how they rank. Every other module asks here instead of keeping
its own list, so a new status or a change of order happens in one place."""

from __future__ import annotations

from collections.abc import Iterable

PASS, FAIL, MISSING, NOT_APPLICABLE = "PASS", "FAIL", "MISSING", "NOT_APPLICABLE"
STALE, EXCEPTED = "STALE", "EXCEPTED"

# Worst first. A control's status is the worst of its findings.
ORDER: tuple[str, ...] = (FAIL, MISSING, STALE, EXCEPTED, PASS, NOT_APPLICABLE)
ALL = frozenset(ORDER)

# A gap needs action: the control is not met as of the assessment.
GAPS = frozenset({FAIL, MISSING, STALE})

# An exception can hold a missing control or a failing one. It cannot hold STALE:
# old evidence is fixed by producing new evidence, not by signing the old off.
EXCEPTABLE = frozenset({FAIL, MISSING})

_RANK = {s: len(ORDER) - i for i, s in enumerate(ORDER)}
_RANK[NOT_APPLICABLE] = _RANK[PASS]  # neither needs action


def check(status: str) -> str:
    if status not in ALL:
        raise ValueError(f"unknown status {status!r}")
    return status


def is_gap(status: str) -> bool:
    return check(status) in GAPS


def worst(statuses: Iterable[str]) -> str:
    """The rollup of a control's findings; NOT_APPLICABLE when there are none."""
    seen = {check(s) for s in statuses}
    return next((s for s in ORDER if s in seen), NOT_APPLICABLE)


def is_worse(after: str, before: str) -> bool:
    """Did a control move to a status that needs more attention?"""
    return _RANK[check(after)] > _RANK[check(before)]


def gap_count(counts: dict[str, int]) -> int:
    return sum(n for s, n in counts.items() if s in GAPS)


def export() -> dict:
    """What a viewer needs so it never re-derives these rules."""
    return {"order": list(ORDER), "gaps": sorted(GAPS, key=ORDER.index)}
