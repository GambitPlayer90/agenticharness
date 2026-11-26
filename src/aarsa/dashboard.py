"""Presentation-only event projection and Rich renderers for AARSA's terminal UI.

No model calls, writes to the session database, or orchestration decisions here.
The same palette/renderers are used by the UI and its offline render test.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rich.table import Table
from rich.text import Text

BG = "#0b1017"
SURFACE = "#111923"
BORDER = "#303944"
LIME = "#a3e635"
PURPLE = "#a78bfa"
LAVENDER = "#c4b5fd"
INK = "#e2e8f0"
SECONDARY = "#cbd5e1"
MUTED = "#94a3b8"
FAINT = "#64748b"
GREEN = "#86efac"
BLUE = "#93c5fd"
AMBER = "#fbbf24"
RED = "#fca5a5"

TERMINAL = {"complete", "partial", "failed", "cancelled", "interrupted"}
STATE_COLOR = {"running": BLUE, "complete": GREEN, "partial": AMBER,
               "failed": RED, "cancelled": AMBER, "interrupted": AMBER,
               "queued": MUTED}


def safe_text(value: Any, limit: int | None = None) -> str:
    """Strip terminal control characters, preserve readable multiline content."""
    import re
    value = str(value)
    value = re.sub(r"\x1b\][^\x07]*(?:\x07|\x1b\\)", "", value)
    value = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", value)
    value = "".join(c for c in value if c in "\n\t" or (ord(c) >= 32 and not 127 <= ord(c) <= 159))
    return value if limit is None else value[:limit]


@dataclass
class WorkerView:
    id: str
    slot: int
    generation: int
    parents: tuple[str, ...] = ()
    blind: bool = False
    status: str = "running"
    phase: str = ""
    hypotheses: int = 0
    rejected: int = 0

    @property
    def direction(self) -> str:
        if self.status == "queued":
            return "Awaiting dispatch"
        if self.blind:
            return "Blind investigation"
        if self.parents:
            return f"RSA recombination · {len(self.parents)} parents"
        return "Independent exploration"

    @property
    def label(self) -> str:
        return self.direction + (f" · {self.phase}" if self.phase else "")


@dataclass
class DashboardState:
    generation: int = 0
    continuous: bool = False
    width: int = 0
    committed_generation: int = 0
    workers: dict[str, WorkerView] = field(default_factory=dict)
    committed_hypotheses: int = 0
    committed_rejected: int = 0
    evidence_ids: set[str] = field(default_factory=set)
    status: str = "ready"
    provider_responded: bool = False
    controller: str = "Ready for a task."
    last_seq: int = 0

    def sync_committed(self, candidates, generation: int) -> None:
        self.committed_generation = generation
        self.committed_hypotheses = sum(len(c.hypotheses) for c in candidates)
        self.committed_rejected = sum(len(set(c.rejected) | {h.claim for h in c.hypotheses if h.status == "refuted"}) for c in candidates)

    @property
    def hypotheses(self) -> int:
        return self.committed_hypotheses + (sum(w.hypotheses for w in self.workers.values()) if self.generation > self.committed_generation else 0)

    @property
    def rejected(self) -> int:
        return self.committed_rejected + (sum(w.rejected for w in self.workers.values()) if self.generation > self.committed_generation else 0)

    @property
    def finished(self) -> int:
        return sum(w.status in TERMINAL for w in self.workers.values())

    @property
    def successful(self) -> int:
        return sum(w.status == "complete" for w in self.workers.values())

    @property
    def evidence(self) -> int:
        return len(self.evidence_ids)

    def rows(self) -> list[WorkerView]:
        rows = list(self.workers.values())
        # Planned slots are explicitly queued, not fabricated running workers.
        # After interruption, do not display slots that never ran.
        if self.status == "running" and self.width:
            occupied = {w.slot for w in rows}
            rows += [WorkerView(f"queued-{self.generation}-{slot}", slot, self.generation,
                                status="queued") for slot in range(self.width) if slot not in occupied]
        return sorted(rows, key=lambda w: w.slot)

    def apply(self, event: dict) -> None:
        if event["seq"] <= self.last_seq:
            return
        self.last_seq = event["seq"]
        k, d = event["kind"], event["data"]
        worker = d.get("worker")
        w = self.workers.get(worker)
        if k == "conversation.started":
            self.status = "running"
            self.controller = "Waiting for model response…"
        elif k == "conversation.delta":
            self.provider_responded = True
            self.controller = "Receiving visible response…"
        elif k == "session.started":
            self.status = "running"
            self.provider_responded = False
            self.controller = "Initializing investigation; preparing independent rollouts."
        elif k == "policy.dispatch":
            self.continuous=True;self.generation=d["sequence"];self.width=0
            self.controller=f"Policy dispatch {d['sequence']}: {d['action']['operator']} ({d.get('reason','')})"
            if d.get("reason")=="contextual_contingent_selection":
                self.controller=f"Contextual dispatch {d['sequence']}: {d['action']['operator']} · utility {d['expected_utility']:.3f} · {d['contingent_nodes']} contingent · /compute"
        elif k == "runtime.job":
            self.controller=f"Managed {d.get('kind','job')}: {d.get('status','updated')} · /jobs"
        elif k == "campaign.started":
            self.controller=f"Managed experiment: {d.get('tool','tool')}"
        elif k == "campaign.finished":
            self.controller=f"Experiment {d.get('tool','tool')}: {d.get('status','unknown')}"
        elif k == "security.scale_observed":
            self.controller=f"Local experiment review: {d.get('outcome','unclassified')} · /semantics"
        elif k == "generation.started":
            self.continuous=False
            # Resume may repeat an uncommitted generation. Never mix two attempts.
            self.generation, self.width = d["generation"], d["width"]
            self.workers.clear()
            self.controller = f"Generation {self.generation}: scheduling {self.width} workers." + (" Pipelined; other generations may be active (/agents)." if d.get("pipelined") else "")
        elif k == "worker.recovered" and d["generation"] == self.generation:
            self.workers[worker] = WorkerView(worker,d["slot"],d["generation"],tuple(d.get("parents",[])),d.get("blind",False),status=d.get("status","complete"),hypotheses=d.get("hypotheses",0))
        elif k == "worker.started" and (self.continuous or d["generation"] == self.generation):
            self.workers[worker] = WorkerView(worker, d["slot"], d["generation"], tuple(d["parents"]), d["blind"])
        elif k == "model.started" and w and w.status == "running":
            w.phase = "model request"
        elif k == "model.completed":
            if d.get("label", "worker") in ("worker","conversation","primary"):
                self.provider_responded = True
            if w and w.status == "running":
                w.phase = "processing result"
        elif k == "worker.progress" and w and w.status == "running":
            w.hypotheses = d["hypotheses"]
            w.rejected = d["rejected"]
            w.phase = f"turn {d['turn']}"
        elif k in ("worker.finished", "worker.cancelled") and w:
            w.status = d.get("status", "cancelled")
            w.phase = ""
            w.hypotheses = d.get("hypotheses", w.hypotheses)
            w.rejected = d.get("rejected", w.rejected)
        elif k == "evidence.added":
            self.evidence_ids.add(d["id"])
        elif k == "scout.routed" and w and w.status == "running":
            w.phase = "scouting"
        elif k == "intervention.triggered" and w and w.status == "running":
            w.phase = "refining"
        elif k == "verification.started":
            self.controller = f"Adversarial verification: {d['candidate']}"
        elif k == "verification.finished":
            self.controller = (f"Review finished: {d.get('disputes', 0)} disputed claims; "
                               f"integrity {'passed' if d.get('integrity_ok') else 'not established'}." )
        elif k == "selection.started":
            self.controller = f"Final selection · reviewing {d.get('candidates',0)} candidates."
        elif k == "selection.compared":
            self.controller = "Comparative judging · " + ("agreement" if d.get('agreed') else "abstention")
        elif k == "controller.decision":
            reason = d.get("reason")
            if reason:
                self.controller = f"Stopping generations: {str(reason).replace('_', ' ')}."
            else:
                self.controller = (f"{d.get('new_signals', 0)} new signals · {d.get('resolved',0)} resolved · "
                                   f"next population {d['next_width']} · "
                                   f"{'unresolved questions' if d.get('unresolved') else 'no reported open questions'}.")
        elif k == "user.steered":
            self.controller = "Steering accepted; applies to subsequent model turns."
        elif k == "session.finished":
            self.status = d.get("status", "complete")
            self.controller = f"Run ended: {str(d.get('reason', 'complete')).replace('_', ' ')}."
        elif k in ("session.interrupted", "session.failed"):
            self.status = k.split(".")[-1]
            self.controller = "Run interrupted. Checkpoint available for resume." if self.status == "interrupted" else "Run failed. Inspect /status or /events."
        if self.status in {"complete", "interrupted", "failed"}:
            for row in self.workers.values():
                if row.status == "running":
                    row.status = "interrupted"
                    row.phase = ""


def brand(version: str, state: DashboardState, config) -> Table:
    t = Table.grid(expand=True)
    t.add_column(ratio=1)
    t.add_column(justify="right", no_wrap=True)
    title = Text("❯ AARSA", style=f"bold {LIME}")
    title.append(f"  v{version}", MUTED)
    if config.provider.kind == "demo":
        connection, color = "Offline fixture", AMBER
    elif not config.provider.model:
        connection, color = "Provider not configured", AMBER
    elif state.provider_responded:
        connection, color = "Provider responded", GREEN
    else:
        connection, color = "Configured", MUTED
    t.add_row(title, Text(f"● {connection}", style=color))
    t.add_row(Text("Adaptive Agentic Recursive Self-Aggregation", style=MUTED), Text(""))
    return t


def metadata(config, root, usage: dict, run_cfg=None) -> Text:
    run_cfg = run_cfg or config
    changed = run_cfg != config
    t = Text("Next model: " if changed else "Model: ", style=MUTED)
    t.append(safe_text(config.provider.model or "not configured"), INK)
    t.append(f"  ·  {config.provider.kind}", MUTED)
    if config.provider.reasoning_effort:
        t.append(f"  ·  {safe_text(config.provider.reasoning_effort)}", MUTED)
    t.append(f"\nMode: {config.mode.title()} · RSA: N={config.rsa.population} / K={config.rsa.parents} / T≤{config.rsa.generations}", SECONDARY)
    t.append("\nWorkspace: ", MUTED)
    t.append(safe_text(root), SECONDARY)
    t.append(f"  ·  {'Last run: ' if changed else ''}{usage.get('calls', 0)}/{run_cfg.budget.calls} calls  ·  {usage.get('tokens', 0):,} tokens", MUTED)
    return t


def generation_header(state: DashboardState, maximum: int, width: int = 38) -> Text:
    # Progress measures terminal rollouts, not token progress or verified correctness.
    t = Text(f"RSA Generation {state.generation} / {maximum} max", style=f"bold {LAVENDER}")
    if state.width:
        t.append(f"   {state.finished}/{state.width} finished", SECONDARY)
        if state.finished != state.successful:
            t.append(f" · {state.successful} complete", MUTED)
    else:
        t.append("   Waiting for task", MUTED)
    bar_width = max(8, min(120, width))
    filled = min(bar_width, int(bar_width * state.finished / state.width)) if state.width else 0
    t.append("\n" + "━" * filled, PURPLE)
    t.append("━" * (bar_width - filled), "#28313e")
    return t


def worker_cells(w: WorkerView) -> tuple[Text, Text, Text]:
    return (Text(f"{w.slot+1:02d}", style=FAINT),
            Text(safe_text(w.label), style=SECONDARY),
            Text(w.status.title(), style=STATE_COLOR.get(w.status, MUTED)))


def workers_table(state: DashboardState) -> Table:
    t = Table.grid(expand=True, padding=(0, 1))
    t.add_column(width=2)
    t.add_column(ratio=1)
    t.add_column(justify="right", no_wrap=True)
    for w in state.rows():
        t.add_row(*worker_cells(w))
    if not state.workers:
        t.add_row(Text("—", style=FAINT), Text("No active population", style=MUTED), Text(""))
    return t


def metrics(state: DashboardState) -> Table:
    t = Table.grid(expand=True)
    for _ in range(3):
        t.add_column(ratio=1)
    t.add_row(*(Text(x, style=MUTED) for x in ("Hypotheses", "Evidence", "Rejected")))
    t.add_row(Text(str(state.hypotheses), style=f"bold {INK}"), Text(str(state.evidence), style=f"bold {GREEN}"), Text(str(state.rejected), style=f"bold {RED}"))
    return t


def controller_line(state: DashboardState) -> Text:
    t = Text("Adaptive controller: ", style=f"bold {AMBER}")
    t.append(safe_text(state.controller), AMBER)
    return t
