"""Render the actual shared dashboard components from an offline event replay.

This is a Rich terminal-rendered reference preview, not a Textual screenshot.
It does not use live providers or credentials. Run from the repository root.
"""
from __future__ import annotations

import argparse
import asyncio
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from rich.console import Console
from rich.panel import Panel
from rich.terminal_theme import TerminalTheme
from rich.text import Text
from rich.rule import Rule

from aarsa import __version__
from aarsa.config import Config, ProviderConfig, RSAConfig
from aarsa.dashboard import (DashboardState, brand, controller_line, generation_header,
                             metadata, metrics, workers_table, LIME, BG, INK, MUTED, BORDER, SECONDARY)
from aarsa.engine import Engine, new_session


async def render(output: Path):
    cfg = Config(provider=ProviderConfig(kind="demo", model="offline-fixture"),
                 rsa=RSAConfig(population=8, parents=3, generations=3, min_generations=2,
                               blind=2, max_population=8, adaptive=False))
    task = "Inspect this example workspace."
    with TemporaryDirectory() as td:
        base = Path(td)
        root = base / "example-workspace"
        root.mkdir(); (root / "example.txt").write_text("AARSA offline preview fixture.\n")
        store = new_session(base / "sessions", task, cfg, root)
        try:
            await Engine(store).run()
            d = DashboardState()
            candidates = store.candidates()
            charges = {}
            for e in store.events(limit=100000):
                d.apply(e)
                data = e["data"]
                if e["kind"] == "generation.committed":
                    gen = data["generation"]
                    d.sync_committed([c for c in candidates if c.generation <= gen], gen)
                elif e["kind"] in ("budget.reserved", "budget.settled"):
                    charges[data["id"]] = (data["input"], data["output"])
                if d.generation == 2 and d.finished == 5:
                    break
            if d.generation != 2 or d.finished != 5:
                raise RuntimeError("offline fixture did not produce the requested snapshot")
            # Only the actual event-prefix charges; no extrapolated costs/usage.
            usage = {"calls": len(charges), "tokens": sum(a+b for a,b in charges.values())}
            theme = TerminalTheme(background=(11,16,23), foreground=(226,232,240),
                                  normal=[(11,16,23),(252,165,165),(163,230,53),(251,191,36),(147,197,253),(167,139,250),(125,211,252),(226,232,240)],
                                  bright=[(100,116,139),(252,165,165),(134,239,172),(253,224,71),(147,197,253),(196,181,253),(165,243,252),(255,255,255)])
            console = Console(file=StringIO(), width=94, record=True, force_terminal=True, color_system="truecolor")
            console.print(brand(__version__, d, cfg))
            console.print(Rule(style=BORDER))
            console.print(metadata(cfg, "~/example-workspace", usage))
            console.print(Rule(style=BORDER))
            console.print(Text("❯ " + task, style=f"bold {LIME}"))
            console.print(Text("Initializing investigation. Scheduling independent reasoning trajectories…", style=INK))
            console.print()
            console.print(generation_header(d, cfg.rsa.generations, 90))
            console.print(workers_table(d))
            console.print(Rule(style=BORDER))
            console.print(metrics(d))
            console.print(controller_line(d))
            console.print(Text("/help · /provider · /rsa · /budget", style=MUTED))
            console.print(Panel(Text("❯  Enter a message or /command…", style=SECONDARY), border_style="#475569"))
            console.print(Text("Ctrl+C Interrupt · Ctrl+P Agents · Ctrl+E Evidence · Ctrl+O Provider · Tab Commands", style=MUTED))
            output.parent.mkdir(parents=True, exist_ok=True)
            console.save_svg(str(output), title="AARSA · Offline event replay", theme=theme)
            # Use a locally available monospace font with box-drawing coverage.
            # Avoid embedding or downloading any font files in the preview.
            import re
            svg = output.read_text()
            svg = re.sub(r"@font-face\s*\{[^}]*\}", "", svg)
            svg = svg.replace("Fira Code, monospace", "DejaVu Sans Mono, monospace")
            output.write_text(svg)
        finally:
            store.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path, nargs="?", default=Path("docs/tui-preview.svg"))
    asyncio.run(render(p.parse_args().output))
