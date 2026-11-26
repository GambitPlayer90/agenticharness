"""Versioned durable state for contextual computation policies.

Legacy per-key records remain mirrored for compatibility with existing exports.
The versioned snapshot gives the backend and frontends one validated read model.
"""
from __future__ import annotations

from pydantic import Field

from .config import Model


KEY = "policy/state/v1"


class PolicyStateV1(Model):
    schema_version: int = Field(1, ge=1, le=1)
    progress: list[dict] = Field(default_factory=list, max_length=100_000)
    observations: dict[str, dict] = Field(default_factory=dict)
    ledger: dict = Field(default_factory=dict)
    gates: dict[str, str] = Field(default_factory=dict)
    pending: dict[str, dict] = Field(default_factory=dict)
    outcomes: list[dict] = Field(default_factory=list, max_length=100_000)
    attempts: dict[str, int] = Field(default_factory=dict)
    dispatch_sequence: int = Field(0, ge=0)


def load(store, empty_ledger):
    value = store.meta(KEY)
    if value is not None:
        return PolicyStateV1.model_validate(value)
    return PolicyStateV1(
        progress=store.meta("v7/progress", []),
        observations=store.meta("v7/observations", {}),
        ledger=store.meta("v7/ledger", empty_ledger()),
        gates=store.meta("v7/gates", {}),
        pending=store.meta("v7/pending", {}),
        outcomes=store.meta("v6/outcomes", []),
        attempts=store.meta("v6/attempts", {}),
        dispatch_sequence=store.meta("v6/dispatch_sequence", 0),
    )


def save(store, state):
    state = PolicyStateV1.model_validate(state)
    store.set_meta(KEY, state.model_dump())
    # Compatibility mirrors are deliberately written in the same transaction.
    for key, value in {
        "v7/progress": state.progress,
        "v7/observations": state.observations,
        "v7/ledger": state.ledger,
        "v7/gates": state.gates,
        "v7/pending": state.pending,
        "v6/outcomes": state.outcomes,
        "v6/attempts": state.attempts,
        "v6/dispatch_sequence": state.dispatch_sequence,
    }.items():
        store.set_meta(key, value)
    return state

