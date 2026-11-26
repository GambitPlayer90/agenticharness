"""Leakage-resistant, matched-budget evaluation primitives for the cartridge.

Labels and oracle commands are deliberately excluded from the packet presented
to discovery workers. Scoring happens only after a run has been sealed.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator


V13_CONDITIONS = ("single_agent", "equal_budget_parallel", "v12_methodology_ablation", "v13_full")


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BenchmarkCase(Model):
    id: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,100}$")
    repository: str
    revision: str = Field(min_length=7, max_length=128)
    scope: list[str] = Field(min_length=1, max_length=512)
    excluded: list[str] = Field(default_factory=list, max_length=512)
    label_artifact: str
    oracle_command: list[str] = Field(min_length=1, max_length=64)
    budget_calls: int = Field(ge=1)
    budget_tokens: int = Field(ge=1)
    budget_seconds: float = Field(gt=0)
    split: str = "blind"

    @model_validator(mode="after")
    def leakage_boundary(self):
        protected = {self.label_artifact, *self.excluded}
        if any(path in protected for path in self.scope):
            raise ValueError("scope must not expose labels or excluded oracle material")
        if self.split != "blind":
            raise ValueError("security discovery benchmarks must use a blind split")
        return self

    def discovery_packet(self) -> dict:
        """Return the only case fields permitted in a discovery prompt."""
        return {"id": self.id, "repository": self.repository, "revision": self.revision,
                "scope": self.scope, "budget": {"calls": self.budget_calls,
                "tokens": self.budget_tokens, "seconds": self.budget_seconds}}


class RunScore(Model):
    case: str
    condition: str
    calls: int = Field(ge=0)
    tokens: int = Field(ge=0)
    seconds: float = Field(ge=0)
    true_findings: int = Field(ge=0)
    reported_findings: int = Field(ge=0)
    reproduced_findings: int = Field(ge=0)
    time_to_first: float | None = Field(None, ge=0)


def compare(runs: list[RunScore]) -> dict:
    """Aggregate conditions only when each case uses identical ceilings."""
    by_case: dict[str, list[RunScore]] = {}
    for row in runs:
        by_case.setdefault(row.case, []).append(row)
    for case, rows in by_case.items():
        ceilings = {(row.calls, row.tokens, round(row.seconds, 6)) for row in rows}
        if len(ceilings) != 1:
            raise ValueError(f"case {case} does not have matched budgets")
    conditions: dict[str, dict] = {}
    for row in runs:
        item = conditions.setdefault(row.condition, {"cases": 0, "true_findings": 0,
            "reported_findings": 0, "reproduced_findings": 0, "first_times": []})
        item["cases"] += 1; item["true_findings"] += row.true_findings
        item["reported_findings"] += row.reported_findings
        item["reproduced_findings"] += row.reproduced_findings
        if row.time_to_first is not None:item["first_times"].append(row.time_to_first)
    for item in conditions.values():
        item["precision"] = (item["true_findings"] / item["reported_findings"]
                             if item["reported_findings"] else None)
        item["reproduction_rate"] = (item["reproduced_findings"] / item["reported_findings"]
                                      if item["reported_findings"] else None)
        times=item.pop("first_times")
        item["mean_time_to_first"] = sum(times)/len(times) if times else None
    return {"conditions": conditions, "matched_budget": True,
            "authority": "benchmark aggregation; labels must remain hidden until sealed-run scoring"}


def compare_v13(runs: list[RunScore]) -> dict:
    """Require the preregistered four-way V13 ablation on every case."""
    result=compare(runs);by_case={}
    for row in runs:by_case.setdefault(row.case,set()).add(row.condition)
    expected=set(V13_CONDITIONS)
    invalid={case:sorted(expected-conditions) for case,conditions in by_case.items() if conditions!=expected}
    extras={case:sorted(conditions-expected) for case,conditions in by_case.items() if conditions-expected}
    if invalid or extras:raise ValueError(f"incomplete V13 condition matrix: missing={invalid}, extras={extras}")
    return result|{"required_conditions":list(V13_CONDITIONS),
        "claim_limit":"process comparison only until blind held-out results are available"}
