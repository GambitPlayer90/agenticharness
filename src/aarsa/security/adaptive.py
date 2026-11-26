"""Adaptive test-time-compute allocation for security hypotheses."""
from __future__ import annotations

from .models import SecurityHypothesis


PROFILES = {
    "quick": {"population": 4, "parents": 2, "generations": 2, "adaptive": True, "seed": 42},
    "deep": {"population": 8, "parents": 3, "generations": 6, "adaptive": True, "seed": 42},
    "maximum": {"population": 24, "parents": 3, "generations": 10, "adaptive": True, "seed": 42},
    "benchmark": {"population": 12, "parents": 3, "generations": 5, "adaptive": False, "seed": 1729},
    "custom": {},
}


def utility(row: SecurityHypothesis) -> float:
    """Expected value of another bounded step, not a correctness probability."""
    evidence_bonus = min(1.0, len(row.observations) * 0.15)
    contradiction_bonus = min(0.35, len(row.contradictions) * 0.07)
    terminal_penalty = 1.0 if row.status in ("reportable", "refuted") else 0.0
    value = (0.24 * row.impact + 0.18 * row.reachability + 0.18 * row.novelty
             + 0.20 * row.uncertainty + 0.20 * row.information_gain
             + evidence_bonus + contradiction_bonus - 0.25 * row.experiment_cost
             - terminal_penalty)
    return round(value, 6)


def allocate(rows: list[SecurityHypothesis], slots: int, reserve_fraction: float = 0.2) -> dict:
    if type(slots) is not int or slots < 0:
        raise ValueError("slots must be a nonnegative integer")
    if not 0 <= reserve_fraction <= 0.5:
        raise ValueError("reserve_fraction must be 0..0.5")
    ranked = sorted(rows, key=lambda row: (-utility(row), row.lane, row.id))
    reserve_slots = min(slots, round(slots * reserve_fraction))
    primary_slots = max(0, slots - reserve_slots)
    primary = ranked[:primary_slots]
    seen_lanes = {row.lane for row in primary}
    minorities = [row for row in sorted(rows, key=lambda row: (-row.novelty, -row.uncertainty, row.id))
                  if row not in primary and row.lane not in seen_lanes]
    reserve = minorities[:reserve_slots]
    if len(reserve) < reserve_slots:
        reserve.extend(row for row in ranked if row not in primary and row not in reserve)
        reserve = reserve[:reserve_slots]
    return {"primary": [{"id": row.id, "utility": utility(row)} for row in primary],
            "reserve": [{"id": row.id, "utility": utility(row)} for row in reserve],
            "unallocated": [row.id for row in rows if row not in primary and row not in reserve],
            "authority": "adaptive information-gain scheduling heuristic; not a vulnerability probability"}


def plateau(yields: list[float], window: int = 3, epsilon: float = 0.01) -> bool:
    return len(yields) >= window and window >= 1 and all(value <= epsilon for value in yields[-window:])

