"""AARSA's conversation-first terminal interface; the engine is UI-independent."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Input, Label, RichLog, Static

from . import __version__
from .chat import HELP, command
from .config import Config
from .provider_setup import setup_custom_provider, ProviderSetupError
from .dashboard import (AMBER, BLUE, GREEN, INK, LIME, MUTED, PURPLE, RED,
                        DashboardState, brand, controller_line, generation_header,
                        metadata, metrics, safe_text, worker_cells)
from .session import inspect
from .runtime import ThreadedSessionController

COMMANDS = tuple(sorted({word for word in HELP.split() if word.startswith("/")}))
INSPECTORS = {"/agents", "/evidence", "/artifact", "/genealogy", "/hypotheses",
              "/stats", "/diff", "/candidate", "/events", "/status", "/result",
              "/permissions", "/help", "/skills"}


class CommandInput(Input):
    """Tab completes slash commands; otherwise normal Tab focus traversal."""
    BINDINGS = [Binding("tab", "complete_command", "Complete command", show=False, priority=True)]

    def action_complete_command(self):
        value = self.value
        if value.startswith("/") and not any(c.isspace() for c in value):
            matches = [c for c in COMMANDS if c.startswith(value)]
            if len(matches) == 1:
                self.value = matches[0] + " "
                self.cursor_position = len(self.value)
                return
            if matches:
                self.screen.query_one("#command_hint", Static).update(Text("  ".join(matches), style=MUTED))
                return
        self.screen.focus_next()


class Inspector(ModalScreen):
    BINDINGS = [Binding("escape", "dismiss_view", "Close", priority=True)]
    CSS = """
    Inspector { align: center middle; background: #0b1017 85%; }
    #inspect_panel { width: 90%; height: 85%; background: #111923; border: round #475569; padding: 0 1; }
    #inspect_title { height: 2; color: #c4b5fd; text-style: bold; }
    #inspect_body { height: 1fr; background: #111923; color: #e2e8f0; }
    #inspect_close { height: 3; width: 18; margin-top: 1; }
    """
    def __init__(self, title, value):
        super().__init__()
        self.heading = title
        self.value = value

    def compose(self) -> ComposeResult:
        with Vertical(id="inspect_panel"):
            yield Static(Text(safe_text(self.heading), style=f"bold {PURPLE}"), id="inspect_title")
            yield RichLog(id="inspect_body", wrap=True, markup=False, highlight=False, max_lines=100000)
            yield Button("Close · Esc", id="inspect_close")

    def on_mount(self):
        body = self.query_one("#inspect_body", RichLog)
        content = self.value if isinstance(self.value, str) else json.dumps(self.value, ensure_ascii=False, indent=2)
        body.write(Text(safe_text(content)))
        body.scroll_home(animate=False)
        body.focus()

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "inspect_close":
            self.dismiss()

    def action_dismiss_view(self):
        self.dismiss()


class ProviderScreen(ModalScreen):
    """Three-field custom gateway setup, shared validation with the default TUI."""
    BINDINGS = [Binding("escape", "dismiss_view", "Cancel", priority=True)]
    CSS = """
    ProviderScreen { align: center middle; background: #0b1017 85%; }
    #provider_panel { width: 66; max-width: 96%; height: auto; max-height: 96%; border: round #475569; background: #111923; color: #e2e8f0; padding: 0 1; }
    #provider_title { color: #a3e635; text-style: bold; height: 1; }
    #provider_form { height: auto; max-height: 16; }
    #provider_form Label { color: #cbd5e1; height: 1; }
    #provider_form Input { height: 3; margin-bottom: 1; background: #202b39; color: #f1f5f9; }
    #provider_form Input:focus { border: tall #a3e635; }
    #provider_error { color: #fca5a5; height: auto; min-height: 1; }
    #provider_note { color: #94a3b8; height: auto; }
    #provider_buttons { height: 3; }
    #provider_buttons Button { width: 1fr; }
    """
    def __init__(self, config):
        super().__init__()
        self.config = config

    def compose(self) -> ComposeResult:
        p = self.config.provider
        configured = p.kind == "openai" and bool(p.model)
        with Vertical(id="provider_panel"):
            yield Static("Custom provider · OpenAI-compatible", id="provider_title", markup=False)
            with VerticalScroll(id="provider_form"):
                yield Label("Base URL")
                yield Input(value=p.base_url if configured else "", placeholder="https://gateway.example/v1", id="provider_url")
                yield Label("Model ID")
                yield Input(value=p.model if configured else "", placeholder="Exact model ID", id="provider_model")
                yield Label("API key")
                yield Input(password=True, placeholder="Key set · blank retains it" if configured and os.getenv(p.key_env) else "Enter API key", id="provider_secret")
            yield Static("Masked · process only · applies to next task", id="provider_note", markup=False)
            yield Static("", id="provider_error", markup=False)
            with Horizontal(id="provider_buttons"):
                yield Button("Save", variant="success", id="provider_save")
                yield Button("Cancel", id="provider_cancel")

    def on_mount(self):
        self.query_one("#provider_url", Input).focus()

    def on_input_submitted(self, event: Input.Submitted):
        if event.input.id == "provider_url":
            self.query_one("#provider_model", Input).focus()
        elif event.input.id == "provider_model":
            self.query_one("#provider_secret", Input).focus()
        elif event.input.id == "provider_secret":
            self.save_provider()

    def save_provider(self):
        try:
            new = setup_custom_provider(self.config, self.query_one("#provider_url", Input).value,
                                        self.query_one("#provider_model", Input).value,
                                        self.query_one("#provider_secret", Input).value)
        except ProviderSetupError as exc:
            self.query_one("#provider_error", Static).update(Text(str(exc), style=RED))
            field = {"base_url": "url", "model": "model", "secret": "secret"}.get(exc.field)
            if field:
                self.query_one("#provider_" + field, Input).focus()
            return
        self.query_one("#provider_secret", Input).value = ""
        self.dismiss(new)

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "provider_cancel":
            self.action_dismiss_view()
        elif event.button.id == "provider_save":
            self.save_provider()

    def action_dismiss_view(self):
        self.query_one("#provider_secret", Input).value = ""
        self.dismiss(None)


class AarsaApp(App):
    TITLE = "AARSA"
    CSS = """
    Screen { background: #0b1017; color: #e2e8f0; }
    #shell { height: 1fr; width: 100%; padding: 0 2; }
    #brand { height: 2; }
    #summary { height: 4; padding-bottom: 1; border-bottom: solid #303944; }
    #transcript { height: 1fr; min-height: 3; background: #0b1017; color: #e2e8f0; padding: 1 0 0 0; scrollbar-color: #303944; }
    #generation { height: 2; color: #c4b5fd; }
    #workers { height: 1; max-height: 10; background: #0b1017; color: #cbd5e1; scrollbar-color: #303944; }
    #workers > .datatable--cursor { background: #263242; color: #e2e8f0; }
    #workers > .datatable--hover { background: #182331; }
    #metrics { height: 3; border-top: solid #303944; }
    #controller { height: 2; color: #fbbf24; }
    #command_hint { height: 1; color: #94a3b8; }
    #composer { height: 3; border: round #475569; background: #111923; padding: 0 1; }
    #composer:focus-within { border: round #a3e635; }
    #prompt_symbol { width: 2; height: 1; color: #a3e635; text-style: bold; }
    #entry { width: 1fr; height: 1; padding: 0; border: none; background: #111923; color: #e2e8f0; }
    #entry:focus { border: none; }
    #entry > .input--placeholder { color: #94a3b8; }
    #entry > .input--cursor { background: #a3e635; color: #0b1017; }
    #keys { height: 1; color: #94a3b8; }
    #small_workers { display: none; height: 1; color: #94a3b8; }
    .compact #workers { display: none; }
    .compact #small_workers { display: block; }
    .compact #summary { height: 3; border-bottom: none; padding-bottom: 0; }
    .compact #controller { height: 1; }
    .compact #transcript { padding: 0; }
    .compact #keys { display: none; }
    .narrow #shell { padding: 0 1; }
    .narrow #brand { height: 3; }
    .narrow #summary { height: 4; }
    .tiny #summary { display: none; }
    .tiny #metrics { display: none; }
    .tiny #controller { display: none; }
    .tiny #command_hint { display: none; }
    """
    BINDINGS = [Binding("ctrl+c", "interrupt", "Interrupt", priority=True),
                Binding("ctrl+q", "quit_safe", "Quit", priority=True),
                Binding("ctrl+p", "inspect_agents", "Agents"),
                Binding("ctrl+e", "inspect_evidence", "Evidence"),
                Binding("ctrl+h", "show_help", "Help"),
                Binding("ctrl+g", "inspect_genealogy", "Genealogy"),
                Binding("ctrl+o", "provider", "Provider")]

    def __init__(self, home: Path, root: Path, config):
        super().__init__()
        self.controller = ThreadedSessionController(home, root, config)
        self.session_id = None
        self.monitor = None
        self.view = DashboardState()
        self._row_signature = None
        self._last_meta = None
        self._run_config = None
        self._main_screen = None
        self._quitting = False
        self._submitting = False
        self._render_signature = None
        self._usage = {}
        self._inspections = set()

    def compose(self) -> ComposeResult:
        with Vertical(id="shell"):
            yield Static(id="brand")
            yield Static(id="summary")
            yield RichLog(id="transcript", wrap=True, markup=False, highlight=False, max_lines=3000)
            yield Static(id="generation")
            yield DataTable(id="workers", show_header=False, show_row_labels=False, cursor_type="row")
            yield Static("Population hidden at this size · Ctrl+P to inspect", id="small_workers", markup=False)
            yield Static(id="metrics")
            yield Static(id="controller")
            yield Static("/help · /provider · /rsa · /budget", id="command_hint", markup=False)
            with Horizontal(id="composer"):
                yield Static("❯", id="prompt_symbol", markup=False)
                yield CommandInput(placeholder="Enter a message or /command…", id="entry")
            yield Static("Ctrl+C Interrupt  ·  Ctrl+P Agents  ·  Ctrl+E Evidence  ·  Ctrl+O Provider  ·  Tab Commands  ·  Ctrl+Q Quit", id="keys", markup=False)

    def on_mount(self):
        asyncio.create_task(self.controller.discover_skills())
        self._main_screen = self.screen
        table = self._main_screen.query_one("#workers", DataTable)
        table.add_columns("#", "Investigation", "State")
        self.write("One interface. Many reasoning trajectories.", style=f"bold {LIME}")
        self.write("Enter a task to begin, or /provider to configure your model. /help shows all commands.", style=MUTED)
        self._main_screen.query_one("#entry", Input).focus()
        self._resize_layout()
        self.set_interval(.1, self.refresh_events)
        self.update_summary()

    def _resize_layout(self):
        # Operate on the main screen even when an inspector/modal is open.
        screen = self._main_screen
        if screen is None:
            return
        screen.set_class(self.size.height < 30 or self.size.width < 65, "compact")
        screen.set_class(self.size.width < 80, "narrow")
        screen.set_class(self.size.height < 20, "tiny")

    def on_resize(self, event: events.Resize):
        if self._main_screen is not None:
            self._resize_layout()
            self.update_summary()

    def write(self, text, style=""):
        self._main_screen.query_one("#transcript", RichLog).write(Text(safe_text(text), style=style or INK))

    def detail(self, value, title="Investigation inspector"):
        self.push_screen(Inspector(title, value))

    def _read_committed(self):
        c = self.controller
        if c.store:
            self.view.sync_committed(c.store.candidates(), c.store.info()["checkpoint"]["generation"])

    def _reset_view(self):
        c = self.controller
        self.session_id = c.store.path.name
        # Replay bounded event batches instead of parsing the whole historical DB
        # on the UI thread. A new session becomes interactive immediately.
        self.view = DashboardState()
        self._usage = {}
        self._row_signature = None
        self._last_meta = None
        self._run_config = Config.model_validate(json.loads(c.store.db.execute("SELECT config FROM session").fetchone()[0]))
        self._main_screen.query_one("#workers", DataTable).clear()
        self._render_signature = None

    def update_summary(self):
        c, view = self.controller, self.view
        cfg = c.config
        usage = self._usage
        signature=(self.size.width,self.size.height,view.last_seq,c.running,repr(cfg.model_dump()),tuple(usage.items()),self._last_meta)
        if signature==self._render_signature: return
        self._render_signature=signature
        # Preserve attribution: the last run's accounting belongs to its own
        # budget even if the next task uses different provider settings.
        run_cfg = self._run_config or cfg
        provider_matches = run_cfg.provider == cfg.provider
        from dataclasses import replace
        header_view = view if provider_matches else replace(view, provider_responded=False)
        self._main_screen.query_one("#brand", Static).update(brand(__version__, header_view, cfg))
        self._main_screen.query_one("#summary", Static).update(metadata(cfg, c.root, usage, run_cfg=run_cfg))
        run_max = self._last_meta if self._last_meta is not None else cfg.rsa.generations
        self._main_screen.query_one("#generation", Static).update(generation_header(view, run_max, self.size.width - 8))
        self._main_screen.query_one("#metrics", Static).update(metrics(view))
        self._main_screen.query_one("#controller", Static).update(controller_line(view))
        table = self._main_screen.query_one("#workers", DataTable)
        rows = view.rows()
        # Explicit column widths align the status column near the right edge.
        # The table itself scrolls for larger populations rather than consuming
        # the entire transcript area.
        middle_width = max(18, self.size.width - 29)
        signature = (middle_width, tuple((w.id, w.label, w.status) for w in rows))
        if signature != self._row_signature:
            old_row = table.cursor_row
            previous=self._row_signature
            if previous and previous[0]==middle_width and [x[0] for x in previous[1]]==[w.id for w in rows]:
                for old,w in zip(previous[1],rows):
                    if old[1:]!=(w.label,w.status):
                        _,label,status=worker_cells(w)
                        table.update_cell(w.id,"investigation",label)
                        table.update_cell(w.id,"state",status)
            else:
                table.clear(columns=True)
                table.add_column("#", width=3,key="slot")
                table.add_column("Investigation", width=middle_width,key="investigation")
                table.add_column("State", width=12,key="state")
                for w in rows: table.add_row(*worker_cells(w),key=w.id)
                if rows: table.move_cursor(row=min(old_row,len(rows)-1),column=0,animate=False)
            self._row_signature = signature
        table.styles.height = max(1, min(10, len(rows)))

    def refresh_events(self):
        import sqlite3
        try: self._refresh_events()
        except sqlite3.OperationalError: pass # transient writer contention; next tick retries

    def _refresh_events(self):
        if self._quitting:
            return
        c = self.controller
        if c.store:
            if self.session_id != c.store.path.name:
                self._reset_view()
                self._last_meta = self._run_config.rsa.generations
            # Bound work per UI tick; further events are consumed on next tick.
            events_batch = c.store.events(self.view.last_seq, limit=128)
            committed = False
            for event in events_batch:
                k = event["kind"]
                self.view.apply(event)
                if k == "generation.committed" and event['data']['generation']>self.view.committed_generation:
                    d=event['data']
                    if 'hypotheses' in d:
                        self.view.committed_generation=d['generation']; self.view.committed_hypotheses+=d['hypotheses']; self.view.committed_rejected+=d['rejected']
                    else: committed=True
                if k in ("generation.started", "controller.decision", "selection.started", "session.failed"):
                    self.write(self.view.controller, style=MUTED if k != "session.failed" else RED)
            if committed:
                self._read_committed()
            # A task can be cancelled before Engine.run() begins, so no terminal
            # event is guaranteed. Finalize only after the event queue is drained.
            if events_batch: self._usage=c.store.usage()
            if not c.running and len(events_batch) < 128:
                actual = c.store.db.execute("SELECT status FROM session").fetchone()[0]
                if self.view.status == "running" and actual != "running":
                    self.view.status = actual
                    for row in self.view.workers.values():
                        if row.status == "running":
                            row.status, row.phase = "interrupted", ""
        self.update_summary()

    def on_input_changed(self, event: Input.Changed):
        if event.input.id != "entry":
            return
        value = event.value
        matches = [c for c in COMMANDS if c.startswith(value)] if value.startswith("/") and " " not in value else []
        hint = "  ".join(matches) if matches else "/help · /provider · /rsa · /budget"
        self._main_screen.query_one("#command_hint", Static).update(Text(hint, style=MUTED))

    async def on_input_submitted(self, event: Input.Submitted):
        if event.input.id != "entry" or self._quitting or self._submitting:
            return
        text = event.value.strip()
        if not text:
            return
        event.input.value = ""
        if text == "/provider":
            self.action_provider()
            return
        self._submitting = True
        try:
            if self.monitor and not self.controller.running and not self.monitor.done():
                await asyncio.gather(self.monitor, return_exceptions=True)
            self.write("❯ " + text, style=f"bold {LIME}")
            name,_,tail=text.partition(' ')
            if name=='/stop':
                self.controller.request_stop(); result='Stop requested; waiting for worker cleanup.'
            elif name=='/branch':
                if not tail.strip(): raise ValueError("branch instruction required")
                result=self.controller.branch(tail.strip())
            elif name=='/export':
                if not tail.strip(): raise ValueError('export path required')
                result=str(await self.controller.export_async(Path(tail.strip()).expanduser()))
            elif name in INSPECTORS and name not in ('/help','/permissions','/skills'):
                self._queue_inspection(name[1:],tail.strip() or None); return
            elif text.startswith("/"):
                result = await command(self.controller, text)
                if result == "quit":
                    await self.action_quit_safe()
                    return
            elif self.controller.running:
                self.controller.steer(text)
                result = "Steering queued for next model turn or generation."
            else:
                result = self.controller.start(text)
            if isinstance(result, asyncio.Task):
                self.write("Initializing investigation. Scheduling independent reasoning trajectories…", style=MUTED)
                self.view=DashboardState(status="running",controller="Preparing workspace snapshot…")
                self._render_signature=None; self._row_signature=None; self._last_meta=None; self._run_config=None; self._usage={}
                self.refresh_events()
                self.monitor = asyncio.create_task(self.watch(result))
            elif text.split()[0] in INSPECTORS:
                self.detail(result, text)
            else:
                self.write(result)
        except Exception as e:
            self.write(f"{type(e).__name__}: {e}", style=RED)
        finally:
            self._submitting = False
            if not self._quitting:
                self.update_summary()

    async def watch(self, task):
        try:
            result = await task
            self.controller.remember(result)
            self.write(result.answer)
            self.write(f"Session {result.session} | {result.stop_reason}", style=f"bold {GREEN}")
            for note in result.limitations:
                self.write(note, style=MUTED)
        except asyncio.CancelledError:
            self.write("Interrupted. /resume SESSION to continue.", style=AMBER)
        except Exception as e:
            self.write(f"Run failed: {type(e).__name__}: {e}", style=RED)
        finally:
            if not self._quitting:
                self.refresh_events()

    async def action_interrupt(self):
        if self.controller.running:
            self.write("Stopping active workers and tools…", style=AMBER)
            self.controller.request_stop()
        else:
            self.write("No active run. Ctrl+Q to quit.", style=MUTED)

    async def action_quit_safe(self):
        if self._quitting:
            return
        self._quitting = True
        try:
            await self.controller.stop()
            if self.monitor:
                await asyncio.gather(self.monitor, return_exceptions=True)
            if self._inspections: await asyncio.gather(*self._inspections,return_exceptions=True)
            self.controller.close()
        finally:
            self.exit()

    def _queue_inspection(self,kind,identifier=None):
        if self.screen is not self._main_screen or len(self._inspections)>=1: return
        epoch=self.controller._epoch
        async def load():
            try:
                value=await self.controller.inspect_async(kind,identifier)
                if not isinstance(value,str): value=await asyncio.to_thread(json.dumps,value,ensure_ascii=False,indent=2)
                if len(value)>100000: value=value[:100000]+"\n… Inspector display capped; use headless inspect or export for full records."
                if not self._quitting and self.screen is self._main_screen and epoch==self.controller._epoch: self.detail(value,kind.title())
            except Exception as e:
                if not self._quitting: self.write(f"Inspector: {type(e).__name__}: {e}",style=RED)
        t=asyncio.create_task(load()); self._inspections.add(t); t.add_done_callback(self._inspections.discard)

    def _inspect(self, kind): self._queue_inspection(kind)

    def action_inspect_agents(self): self._inspect("agents")
    def action_inspect_evidence(self): self._inspect("evidence")
    def action_inspect_genealogy(self): self._inspect("genealogy")
    def action_show_help(self):
        if self.screen is self._main_screen:
            self.detail(HELP, "Commands")

    def action_provider(self):
        if self.screen is not self._main_screen:
            return
        if self.controller.running:
            self.write("Stop the current run before changing providers.", style=AMBER)
            return
        def saved(config):
            if config is not None and not self._quitting:
                self.controller.config = config
                self.write(f"Provider configured: {config.provider.kind} · {config.provider.model}. Applies to the next task; connection not tested yet.", style=GREEN)
                self.update_summary()
        self.push_screen(ProviderScreen(self.controller.config), saved)

    def on_data_table_row_selected(self, event: DataTable.RowSelected):
        if event.data_table.id != "workers" or not self.controller.store:
            return
        key = str(event.row_key.value)
        worker=self.view.workers.get(key)
        if worker and worker.status in ('running','queued'): self.detail(vars(worker),key+' · live state')
        else: self._queue_inspection('candidate',key)
