"""V13 typed security proposals and host-derived read models.

Model-facing proposal types intentionally contain no promotion state, replay,
control, provenance, or validation booleans. Those facts are derived from
immutable host records by :mod:`aarsa.security.ledger`.
"""
from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


Lane = Literal["accounting", "numeric", "identity", "lifecycle", "temporal",
               "authorization", "composition", "governance"]
FindingState = Literal["proposed", "executable", "observed", "controlled",
                       "replayed", "reportable", "refuted", "blocked", "inconclusive"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class ProtocolFragmentProposal(Model):
    kind: Literal["asset", "liability", "trust_boundary", "state_transition", "role",
                  "external_dependency", "proxy", "callback", "invariant", "value_flow"]
    subject: str = Field(min_length=1, max_length=500)
    statement: str = Field(min_length=1, max_length=4000)
    evidence: list[str] = Field(min_length=1, max_length=64)
    uncertainty: float = Field(0.5, ge=0, le=1)
    contradictions: list[str] = Field(default_factory=list, max_length=32)


class ProtocolFragment(ProtocolFragmentProposal):
    id: str
    worker: str


class AttackIntentStep(Model):
    action: str = Field(min_length=1, max_length=1000)
    actor: str = Field(default="unprivileged attacker", min_length=1, max_length=300)
    precondition: str = Field(default="", max_length=1000)
    expected_transition: str = Field(default="", max_length=1500)


class EvmCallStep(Model):
    target: str = Field(pattern=r"^0x[0-9a-fA-F]{40}$")
    actor: str = Field(pattern=r"^0x[0-9a-fA-F]{40}$")
    calldata: str = Field(pattern=r"^0x(?:[0-9a-fA-F]{2})*$", max_length=32770)
    value: int = Field(0, ge=0)
    repeat: int = Field(1, ge=1, le=256)


class HypothesisProposal(Model):
    lane: Lane | None = None
    operator: str
    property: str = Field(min_length=1, max_length=4000)
    targets: list[str] = Field(default_factory=list, max_length=64)
    attacker_capabilities: list[str] = Field(default_factory=list, max_length=32)
    preconditions: list[str] = Field(default_factory=list, max_length=64)
    sequence: list[AttackIntentStep] = Field(default_factory=list, max_length=64)
    expected_delta: str = Field(min_length=1, max_length=3000)
    falsifier: str = Field(min_length=1, max_length=3000)
    evidence: list[str] = Field(min_length=1, max_length=128)
    contradictions: list[str] = Field(default_factory=list, max_length=64)
    parents: list[str] = Field(default_factory=list, max_length=16)
    uncertainty: float = Field(0.75, ge=0, le=1)
    impact: float = Field(0.5, ge=0, le=1)
    reachability: float = Field(0.25, ge=0, le=1)
    novelty: float = Field(0.5, ge=0, le=1)
    information_gain: float = Field(0.5, ge=0, le=1)
    experiment_cost: float = Field(0.5, ge=0.01, le=1)


class MaterializationProposal(Model):
    hypothesis: str
    intent_sequence: list[AttackIntentStep] = Field(min_length=1, max_length=64)
    calls: list[EvmCallStep] = Field(min_length=1, max_length=512)
    evidence: list[str] = Field(min_length=1, max_length=64)


class ExperimentRequest(Model):
    hypothesis: str
    campaign: str
    role: Literal["witness", "control", "replay", "impact"]
    related: str | None = None
    materialization: str | None = None
    impact: str | None = Field(None, min_length=1, max_length=2000)

    @model_validator(mode="after")
    def role_fields(self):
        if self.role == "witness" and not self.materialization:
            raise ValueError("witness binding requires the exact materialization it executes")
        if self.role in ("control", "replay") and not self.related:
            raise ValueError(f"{self.role} requires the related witness experiment record")
        if self.role == "impact" and (not self.impact or not self.related):
            raise ValueError("impact binding requires a bounded impact statement and a related witness/replay")
        return self


class SecurityHypothesis(Model):
    """Host-derived hypothesis projection used by scheduling and presentation."""
    id: str
    worker: str = ""
    lane: Lane
    operator: str
    property: str = Field(min_length=1, max_length=4000)
    targets: list[str] = Field(default_factory=list, max_length=64)
    attacker_capabilities: list[str] = Field(default_factory=list, max_length=32)
    preconditions: list[str] = Field(default_factory=list, max_length=64)
    sequence: list[AttackIntentStep] = Field(default_factory=list, max_length=64)
    expected_delta: str = Field(min_length=1, max_length=3000)
    falsifier: str = Field(min_length=1, max_length=3000)
    evidence: list[str] = Field(default_factory=list, max_length=128)
    contradictions: list[str] = Field(default_factory=list, max_length=64)
    parents: list[str] = Field(default_factory=list, max_length=16)
    status: FindingState = "proposed"
    uncertainty: float = Field(0.75, ge=0, le=1)
    impact: float = Field(0.5, ge=0, le=1)
    reachability: float = Field(0.25, ge=0, le=1)
    novelty: float = Field(0.5, ge=0, le=1)
    information_gain: float = Field(0.5, ge=0, le=1)
    experiment_cost: float = Field(0.5, ge=0.01, le=1)
    observations: list[dict[str, Any]] = Field(default_factory=list, max_length=256)
    gates: dict[str, Any] = Field(default_factory=dict)
    authority: str = "host-derived evidence state; expert review still required"


class LegacyCampaignState(Model):
    """Read-only parser for V12.1 metadata; never contributes promotion state."""
    schema_version: int = 1
    worker: str
    profile: str = "deep"
    phase: str = "model"
    protocol: list[dict[str, Any]] = Field(default_factory=list, max_length=10000)
    hypotheses: list[dict[str, Any]] = Field(default_factory=list, max_length=10000)
    events: list[dict[str, Any]] = Field(default_factory=list, max_length=20000)
    budget_spent: dict[str, float] = Field(default_factory=dict)
    marginal_yield: list[float] = Field(default_factory=list, max_length=128)


# Source compatibility for older imports. These aliases are never used to
# validate model-submitted promotion records in V13.
AttackStep = AttackIntentStep
CampaignState = LegacyCampaignState

