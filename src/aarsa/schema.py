from __future__ import annotations
from typing import Any, Literal
from pydantic import Field
from .config import Model

class Action(Model):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    args: dict[str, Any] = Field(default_factory=dict)

class Hypothesis(Model):
    # Stable harness-derived identity; model supplied IDs are not trusted.
    id: str = ""
    claim: str = Field(min_length=1, max_length=4000)
    status: Literal["open", "supported", "refuted"] = "open"
    evidence: list[str] = Field(default_factory=list, max_length=32)
    counterevidence: list[str] = Field(default_factory=list, max_length=32)
    assumptions: list[str] = Field(default_factory=list, max_length=16)
    questions: list[str] = Field(default_factory=list, max_length=16)

class Turn(Model):
    actions: list[Action] = Field(default_factory=list, max_length=16)
    answer: str = Field("", max_length=30000)
    hypotheses: list[Hypothesis] = Field(default_factory=list, max_length=24)
    open_questions: list[str] = Field(default_factory=list, max_length=24)
    rejected: list[str] = Field(default_factory=list, max_length=24)
    done: bool = False
    # An optional public compute request, not an authorization.
    scale_request: str = Field("", max_length=1000)

class Evidence(Model):
    id: str
    artifact: str
    kind: str
    source: str
    worker: str
    meta: dict[str, Any] = Field(default_factory=dict)

class Candidate(Model):
    id: str
    generation: int
    slot: int
    parents: list[str]
    blind: bool
    answer: str = ""
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    rejected: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    changes: str | None = None
    status: Literal["complete", "partial", "failed"] = "partial"
    error: str | None = None
    focus: str | None = None
    last_activity: str = ""
    scale_request: str = ""
    inheritance: dict[str, Any] = Field(default_factory=dict)

class Review(Model):
    candidate: str
    critique: str = ""
    disputed: list[str] = Field(default_factory=list)
    experiments: list[str] = Field(default_factory=list)
    adversarial_passes: list[dict[str, Any]] = Field(default_factory=list)
    checks: list[dict[str, Any]] = Field(default_factory=list)
    replay_ok: bool = False
    oracle_pass: bool = False
    integrity_ok: bool = False
    integrity_status: Literal["unknown", "pass", "fail"] = "unknown"
    replay_status: Literal["unknown", "pass", "fail"] = "unknown"
    oracle_status: Literal["not_configured", "unknown", "pass", "fail"] = "unknown"
    claim_assessments: list[dict[str, Any]] = Field(default_factory=list)
    applicability_status: Literal["unknown", "pass", "fail"] = "unknown"
    historical_evidence: list[str] = Field(default_factory=list)
    oracle_protected: bool = False
    experiments_observed: list[dict[str, Any]] = Field(default_factory=list)

class Result(Model):
    session: str
    task: str
    stop_reason: str
    answer: str
    selected: str | None = None
    candidates: list[str] = Field(default_factory=list)
    reviews: list[Review] = Field(default_factory=list)
    usage: dict[str, Any] = Field(default_factory=dict)
    generations: int = 0
    limitations: list[str] = Field(default_factory=list)
    selection: dict[str, Any] = Field(default_factory=dict)
    discoveries: list[dict[str, Any]] = Field(default_factory=list)
    diagnostics: dict[str, Any] = Field(default_factory=dict)
