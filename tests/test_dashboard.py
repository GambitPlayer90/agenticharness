from __future__ import annotations

from io import StringIO
from rich.console import Console
from aarsa.config import Config, ProviderConfig
from aarsa.dashboard import (DashboardState, brand, controller_line, generation_header,
                             metadata, metrics, safe_text, workers_table)
from aarsa.schema import Candidate, Hypothesis


def event(seq, kind, **data):
    return dict(seq=seq, kind=kind, data=data)


def test_live_progress_retry_and_counters():
    d = DashboardState()
    events = [
        event(1, "session.started"),
        event(2, "generation.started", generation=1, width=2, parents=1),
        event(3, "worker.started", worker="a", slot=0, generation=1, parents=[], blind=False),
        event(4, "worker.started", worker="b", slot=1, generation=1, parents=[], blind=False),
        event(5, "worker.progress", worker="a", turn=1, hypotheses=3, rejected=2),
        event(6, "worker.progress", worker="a", turn=2, hypotheses=4, rejected=2),
        event(7, "evidence.added", id="E-one"),
        event(8, "evidence.added", id="E-two"),
        event(9, "evidence.added", id="E-one"),
        event(10, "worker.finished", worker="a", status="complete", hypotheses=4, rejected=2),
        event(11, "worker.cancelled", worker="b"),
        event(12, "session.interrupted"),
    ]
    for e in events: d.apply(e)
    assert (d.finished, d.successful, d.hypotheses, d.evidence, d.rejected) == (2, 1, 4, 2, 2)
    assert d.status == "interrupted"
    d.apply(event(13, "session.started"))
    d.apply(event(14, "generation.started", generation=1, width=3, parents=1))
    assert (d.finished, d.hypotheses, d.evidence, d.rejected) == (0, 0, 2, 0)
    d.apply(event(15, "worker.started", worker="c", slot=0, generation=1, parents=[], blind=False))
    d.apply(event(16, "worker.progress", worker="c", turn=1, hypotheses=1, rejected=1))
    d.apply(event(16, "worker.progress", worker="c", turn=1, hypotheses=99, rejected=99))
    assert d.hypotheses == 1
    assert d.rejected == 1


def test_committed_counts_not_doubled_and_real_controller():
    d = DashboardState()
    for e in [event(1, "generation.started", generation=1, width=1, parents=1),
              event(2, "worker.started", worker="a", slot=0, generation=1, parents=[], blind=False),
              event(3, "worker.finished", worker="a", status="complete", hypotheses=1, rejected=2)]:
        d.apply(e)
    c = Candidate(id="a", generation=1, slot=0, parents=[], blind=False,
                  hypotheses=[Hypothesis(claim="one")], rejected=["a", "b"])
    d.sync_committed([c], 1)
    assert (d.hypotheses, d.rejected) == (1, 2)
    d.apply(event(4, "controller.decision", generation=1, next_width=4, new_signals=2, unresolved=True, reason=None))
    assert "next population 4" in d.controller
    d.apply(event(5, "generation.started", generation=2, width=4, parents=1))
    d.apply(event(6, "worker.started", worker="b", slot=0, generation=2, parents=["a"], blind=False))
    d.apply(event(7, "worker.started", worker="c", slot=1, generation=2, parents=[], blind=True))
    d.apply(event(8, "worker.progress", worker="b", turn=1, hypotheses=2, rejected=1))
    assert (d.hypotheses, d.rejected) == (3, 3)
    assert "RSA recombination" in d.rows()[0].direction
    assert d.rows()[1].direction == "Blind investigation"


def test_render_uses_real_state_and_never_implies_connection_or_success():
    d = DashboardState()
    cfg = Config(provider=ProviderConfig(kind="demo", model="offline-fixture"))
    d.apply(event(1, "generation.started", generation=2, width=3, parents=2))
    d.apply(event(2, "worker.started", worker="a", slot=0, generation=2, parents=["b", "c"], blind=False))
    d.apply(event(3, "worker.finished", worker="a", status="failed", hypotheses=0))
    console = Console(file=StringIO(), width=80, record=True, color_system="truecolor")
    for r in (brand("0.1.1", d, cfg), metadata(cfg, "/workspace", {}),
              generation_header(d, 6), workers_table(d), metrics(d), controller_line(d)):
        console.print(r)
    rendered = console.export_text()
    assert "Offline fixture" in rendered and "Provider responded" not in rendered
    assert "1/3 finished" in rendered and "0 complete" in rendered
    assert "Failed" in rendered and "2 parents" in rendered
    assert "Hypotheses" in rendered and "Evidence" in rendered
    assert "AARSA" in rendered
    assert safe_text("hi\x1b[2J\x1b]52;c;foo\x07!") == "hi!"


def test_no_false_provider_connected_on_start():
    d = DashboardState()
    cfg = Config(provider=ProviderConfig(model="custom-model"))
    console = Console(file=StringIO(), record=True, width=80)
    console.print(brand("0.1.1", d, cfg))
    assert "Configured" in console.export_text() and "Provider responded" not in console.export_text()
    d.apply(event(1, "model.completed", worker="a"))
    console.print(brand("0.1.1", d, cfg))
    assert "Provider responded" in console.export_text()
