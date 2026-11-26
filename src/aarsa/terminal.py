"""Low-latency, conversation-first terminal UI using prompt_toolkit.

The application and key handlers run on the terminal loop. All investigation work
runs through the isolated ThreadedSessionController. No model tokens are faked.
"""
from __future__ import annotations
import asyncio
import json
import os
from pathlib import Path
from prompt_toolkit.application import Application
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.history import InMemoryHistory, DummyHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout, Window, HSplit, VSplit, FloatContainer, Float, DynamicContainer, ConditionalContainer, Dimension
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.widgets import TextArea, Label, Button, Dialog, Frame, Box
from prompt_toolkit.styles import Style, DynamicStyle
from .transcript import Transcript, TranscriptLexer
from .ui_state import COMMAND_HELP, read_events, rows_for, sessions, project_files, apply_patch
from .profiles import Profiles
from .ui_preferences import Preferences
from .routing import choose_route, interactive_config, unified_config, Route
from .result_report import report_details
from .config import with_mode
from .workspace import check_project,project_config
from collections import deque
import re
from . import __version__
from .chat import HELP, command
from .config import Config
from .provider_setup import setup_custom_provider, ProviderSetupError
from .dashboard import DashboardState, safe_text
from .runtime import ThreadedSessionController

INSPECT={'agents','evidence','genealogy','hypotheses','artifact','stats','status','diff','candidate','result','events','verification','properties','findings','semantics','jobs','compute','archive','coverage','calibration','review_v8','approvals'}
SECURITY_ONLY={'/semantics','/findings','/review_v8','/properties','/research','/audit-profile','/protocol','/experiments'}
COLORS={'complete':'green','running':'blue','partial':'amber','failed':'red','cancelled':'amber','interrupted':'amber','queued':'muted'}
BASE_STYLE={'':'bg:#0b1017 #e2e8f0','brand':'#a3e635 bold','muted':'#94a3b8','purple':'#c4b5fd bold','fill':'#a78bfa','empty':'#28313e','green':'#86efac','red':'#fca5a5','blue':'#93c5fd','amber':'#fbbf24','rule':'#303944','frame.border':'#475569','frame.label':'#a3e635 bold','text-area':'bg:#0b1017 #e2e8f0','composer':'bg:#111923','dialog':'bg:#111923 #e2e8f0','dialog.body':'bg:#111923 #e2e8f0','dialog frame.label':'#a3e635','label':'#cbd5e1','provider-panel':'bg:#111923 #e2e8f0','provider-label':'#cbd5e1 bold','provider-input':'bg:#202b39 #f1f5f9','provider-input-focus':'bg:#304156 #ffffff','provider-note':'#94a3b8','provider-error':'#fca5a5','button':'bg:#263242 #e2e8f0','button.focused':'bg:#a3e635 #0b1017','completion-menu.completion':'bg:#111923 #cbd5e1','completion-menu.completion.current':'bg:#475569 #ffffff','scrollbar.background':'bg:#0b1017','scrollbar.button':'bg:#475569','heading':'#c4b5fd bold','code':'#93c5fd','user-message':'#e2e8f0 bold','palette-selected':'bg:#263242 #a3e635 bold','palette-row':'#cbd5e1','status':'#94a3b8','activity':'#c4b5fd','hint':'#94a3b8'}
STYLE=Style.from_dict(BASE_STYLE)
LIGHT=Style.from_dict({k:v.replace('bg:#0b1017','bg:#f8fafc').replace('bg:#111923','bg:#edf2f7').replace('bg:#202b39','bg:#e2e8f0').replace('bg:#304156','bg:#dbeafe').replace('bg:#263242','bg:#dbeafe').replace('bg:#475569','bg:#cbd5e1').replace('bg:#a3e635','bg:#3f6212').replace('#e2e8f0','#0f172a').replace('#f1f5f9','#0f172a').replace('#ffffff','#0f172a').replace('#cbd5e1','#334155').replace('#94a3b8','#475569').replace('#a3e635','#3f6212').replace('#c4b5fd','#6d28d9').replace('#86efac','#166534').replace('#fca5a5','#b91c1c').replace('#93c5fd','#1d4ed8').replace('#fbbf24','#92400e') for k,v in BASE_STYLE.items()})
NATIVE=Style.from_dict({'brand':'ansigreen bold','purple':'ansimagenta bold','green':'ansigreen','red':'ansired','blue':'ansicyan','amber':'ansiyellow','muted':'ansibrightblack','heading':'bold','code':'ansicyan','user-message':'bold','palette-selected':'reverse','button.focused':'reverse','provider-label':'bold','provider-error':'ansired','provider-input-focus':'reverse','frame.label':'ansigreen bold','fill':'ansimagenta','empty':'ansibrightblack'})
THEMES={'dark':STYLE,'light':LIGHT,'native':NATIVE}

def fragments(style,text): return [('class:'+style,safe_text(text))]

def format_record(value):
    if value is None:return 'No completed result.'
    if isinstance(value,str):return value
    if isinstance(value,dict):return '\n\n'.join(str(k).replace('_',' ').title()+':\n'+format_record(v) if isinstance(v,(dict,list)) else str(k).replace('_',' ').title()+': '+str(v) for k,v in value.items())
    if isinstance(value,list):return '\n\n'.join(format_record(v) for v in value)
    return str(value)

def compute_summary(value):
    """Human-readable progress and allocation; full ledger in headless inspect."""
    progress=value.get('progress',[]);gates=value.get('gates',{});pending=value.get('pending',{})
    lines=['CONTEXTUAL COMPUTE · '+str(value.get('policy',{}).get('kind','unknown')).upper(), f"Completed investigations: {len(progress)}  |  Active: {len(pending)}  |  Satisfied dependencies: {len(gates)}", '', 'RECENT ALLOCATION DECISIONS']
    for d in value.get('recent_dispatches',[])[-12:]:
        a=d['action'];lines.append(f"#{d['sequence']} · {a['operator']} · utility {d.get('expected_utility',0):.3f} · {d.get('contingent_nodes',0)} contingent actions")
        lines.append('  '+a.get('target','')[:160])
        if p:=d.get('planning'):
            lines.append(f"  Horizon {p['horizon']} · {p['retained_actions']} actions · {p['retained_niches']} niches")
    lines+=['','RECENT OBSERVATIONS']
    for r in progress[-12:]:
        f=r['progress'];o=r['outcome'];lines.append(f"{r['action']['operator']} · progress {f['score']:.3f} · {f['new_lines']} new lines · {f['new_experiments']} experiments · {o['cost']['calls']} calls · label {o['label']}")
    if u:=value.get('local_command_usage'):
        lines+=['',f"LOCAL COMMANDS · {u['observations']} completed · {u['timed_observations']} measured · {u['summed_wall_seconds']:.2f}s summed wall time · {u['timeouts']} timeout(s)"]
    lines+=['','DEPENDENCIES',*[f"{k} → {v}" for k,v in list(gates.items())[-12:]],'', 'Progress is a bounded evidence proxy, not a correctness probability. Headless inspect compute retains all records.']
    return '\n'.join(lines)

def semantics_summary(value):
    """Compact terminal projection of the shared semantic read model."""
    targets=value.get('semantic_targets',[]);surfaces=value.get('security_surfaces',[])
    paths=value.get('dataflow_paths',[]);plans=value.get('exploit_candidates',[]);lanes=value.get('scaling_lanes',[])
    lines=['SECURITY SEMANTICS · PINNED COMPILER-BOUND NAVIGATION',
        f"Matched: {len(value.get('matched_sources',[]))} | Unmatched: {len(value.get('unmatched_sources',[]))} | Surfaces: {len(surfaces)} | Targets: {len(targets)} | Data-flow paths: {len(paths)} | Plans: {len(plans)} | Lanes: {len(lanes)}",
        '', 'PRIORITIZED INVESTIGATION TARGETS']
    for row in targets[:24]:
        loc=row.get('location',{});where=loc.get('path','')+(':'+str(loc['line']) if loc.get('line') else '')
        lines.append(f"P{row.get('priority','?')} · {row.get('kind','unknown').replace('_',' ')}"+(' · '+where if where else ''))
        lines.append('  '+row.get('question','')[:260])
    if not targets:lines.append('No compiler-bound semantic targets. Generate source-matched build-info, then refresh.')
    lines+=['','SURFACE INVENTORY']
    counts={}
    for row in surfaces:counts[row.get('kind','unknown')]=counts.get(row.get('kind','unknown'),0)+1
    lines.extend(f"{kind.replace('_',' ').title()}: {count}" for kind,count in sorted(counts.items()))
    lines+=['','INTERPROCEDURAL DATA-FLOW']
    converged=value.get('dataflow_converged_within_bounds',value.get('dataflow_complete'))
    lines.append('Fixed point: '+('not computed (no matched compiler input)' if converged is None else 'converged within bounds' if converged else 'bounded/incomplete; inspect warnings and unknowns'))
    lines.append('Language coverage: '+value.get('dataflow_language_coverage','partial')+' (not a completeness proof)')
    if value.get('graph_revision'):lines.append('Pinned graph revision: '+value['graph_revision'][:16])
    lines.append('Reserved local-test plans: '+str(value.get('reserve_count',0)))
    execution=value.get('execution_review',{})
    lines+=['','LOCAL EXECUTION REVIEW',f"{execution.get('observations',0)} recorded observation(s) · {execution.get('revisions',0)} graph revision(s)"]
    lines.extend(f"  {name.replace('_',' ')}: {count}" for name,count in sorted(execution.get('outcomes',{}).items()))
    lines.append('Semantic EVM state coverage: unmeasured; workspace hashes are not EVM state roots.')
    for row in paths[:12]:
        lines.append(f"{row.get('source_kind','unknown')} → {row.get('sink_kind','unknown')} · {len(row.get('edges',[]))} edge(s)")
    if not paths:lines.append('No source-to-sink witnesses materialized.')
    lines+=['','DIVERSE LOCAL-TEST PLANS']
    for row in plans[:12]:
        lines.append(f"{row.get('family','unknown').replace('_',' ')} · {row.get('selected_mutation') or 'base'}")
    if value.get('scaling_stop_decision'):lines.append('Scaling: '+value['scaling_stop_decision'])
    if value.get('dataflow_unknowns'):lines+=['','DATA-FLOW UNKNOWNS',*[str(x)[:220] for x in value['dataflow_unknowns'][:12]]]
    if value.get('warnings'):lines+=['','WARNINGS',*[str(x) for x in value['warnings'][:16]]]
    lines+=['','LIMITS',*[str(x) for x in value.get('limitations',[])],
        '', 'These are deterministic investigation targets, never vulnerability findings or evidence of absence.']
    return '\n'.join(lines)

def lineage_view(ident,workers,children):
    lookup={w.get('worker'):w for w in workers}
    def label(i):
        w=lookup.get(i,{});return f"G{w.get('generation','?')}:A{w.get('slot',0)+1:02} [{i}]"
    parents=lookup.get(ident,{}).get('parents',[]);kids=children.get(ident,[])
    return '\n'.join(['PARENTS',*(('  ├─ '+label(x)) for x in parents),*(['  (independent)'] if not parents else []),'  ↓','  ● '+label(ident),'  ↓','CHILDREN',*(('  ├─ '+label(x)) for x in kids),*(['  (none recorded)'] if not kids else [])])

class TerminalApp:
    def __init__(self,home,root,config,*,input=None,output=None,controller=None):
        self.controller=controller or ThreadedSessionController(home,root,config)
        self.view=DashboardState(); self.session_id=None; self.usage={}; self.run_cfg=None
        self.modal=None; self.modal_content=Window(); self.provider_fields={}; self.provider_error=None; self.provider_buttons=[];self.pending_approvals=deque()
        self.monitor=None; self.poller=None; self.jobs=set(); self.closing=False
        self.skill_search=None; self.skill_cursor=0; self.skill_catalog=None; self.skill_message=None
        self.profiles=Profiles(home);self.preferences=Preferences(home);self.keys=self.preferences.keys();self.base_skills=list(config.skills.active); self.profile_status={}; self.expanded=False; self.lane=None; self.queue=deque(maxlen=16); self.stream_text='';self.stream_started=False;self._read_lock=asyncio.Lock();self._live=False;self._palette_cursor=0;self._dismiss_palette=False;self.files=[];self.models=[];self.theme='dark';self.picker=None;self.active_task=None;self.provider_connected=None;self.context_indicator=None;self.timeline=[];self._chat_attempt_seen=False;self._last_activity={};self._last_activity_at={};self._last_investigation_id=None
        self.project_ok=self._project_ok(root)
        if self.project_ok:
            saved=self.preferences.skills(root)
            if saved is not None:
                data=self.controller.config.model_dump();data['skills']['active']=saved;self.controller.config=Config.model_validate(data)
        self.log=TextArea(text='',read_only=True,focusable=True,scrollbar=True,wrap_lines=True,lexer=TranscriptLexer(),style='class:text-area')
        self.transcript=Transcript(self.log,limit=96000)
        self.welcome()
        self.entry=TextArea(height=lambda:Dimension.exact(min(5,max(2,len(self.entry.text.splitlines())+1))) if hasattr(self,"entry") else Dimension.exact(2),multiline=True,prompt=[('class:brand','❯ ')],style='class:composer',history=InMemoryHistory(),complete_while_typing=False)
        self.entry.buffer.on_text_changed+=self._entry_changed
        self.kb=KeyBindings(); self._bindings()
        def win(fn,height=1):return Window(FormattedTextControl(fn),height=height,wrap_lines=False,always_hide_cursor=True)
        def medium():return self.app.output.get_size().rows>=18
        def expanded():return self.expanded and (self.view.width>0 or self.view.continuous) and self.app.output.get_size().rows>=25
        def active():return self._live or self.view.width>0 or bool(self.view.generation)
        main=HSplit([win(self._brand),win(self._meta,2),win(lambda:fragments('rule','─'*self.width())),self.log,
                     ConditionalContainer(win(self._activity),filter=Condition(active)),
                     ConditionalContainer(win(self._generation,2),filter=Condition(expanded)),
                     ConditionalContainer(win(self._workers,lambda:Dimension.exact(max(1,min(8,len(self.view.rows()))+int(len(self.view.rows())>8)))),filter=Condition(expanded)),
                     ConditionalContainer(win(self._metrics,2),filter=Condition(expanded)),
                     ConditionalContainer(win(self._control),filter=Condition(lambda:self._live and medium())),
                     ConditionalContainer(win(self._palette,lambda:Dimension.exact(min(6,len(self.palette_matches())))),filter=Condition(lambda:self.palette_visible())),
                     Frame(self.entry,title=' Message · Alt+Enter newline '),win(self._footer)])
        root_layout=FloatContainer(main,floats=[Float(content=ConditionalContainer(DynamicContainer(lambda:self.modal_content),filter=Condition(lambda:self.modal is not None and self.modal != 'provider')),width=lambda:min(110,max(1,self.app.output.get_size().columns-2)),height=lambda:min(34 if self.modal in ('inspect','confirm') else 25 if self.modal in ('picker','skills') else 17,max(1,self.app.output.get_size().rows-2)),z_index=2),Float(content=ConditionalContainer(DynamicContainer(lambda:self.modal_content),filter=Condition(lambda:self.modal == 'provider')),width=lambda:min(72,max(1,self.app.output.get_size().columns-2)),height=lambda:min(17,max(1,self.app.output.get_size().rows-2)),z_index=3)])
        self.app=Application(layout=Layout(root_layout,focused_element=self.entry),key_bindings=self.kb,style=DynamicStyle(lambda:THEMES[self.theme]),full_screen=True,mouse_support=True,erase_when_done=False,enable_page_navigation_bindings=True,min_redraw_interval=.025,max_render_postpone_time=.035,input=input,output=output)
        self.app.layout.focus(self.entry)
    @staticmethod
    def _project_ok(root):
        try:check_project(Path(root));return True
        except (ValueError,RuntimeError,OSError):return False
    def welcome(self):
        from .cartridges import load_cartridge
        active=load_cartridge(self.controller.config.cartridge).has('specialized_tui')
        specialist=('\n  /protocol    Inspect the protocol model\n  /semantics   Inspect compiler-bound security targets\n  /findings    Browse reproduced findings\n  /audit-profile Choose security scaling depth\n' if active else '')
        self.transcript.clear('\nAARSA · What shall we work on?\n\nAsk a question, investigate a project, or solve a complex task.\n\n  /provider    Connect your model\n  /workspace   Choose a project\n  /skills      Discover local skills\n  /study       Load and run a pinned thesis study plan\n  /audit       Activate an authorized smart-contract hunt\n  /domain      Choose a specialist domain\n  /policy      Choose computation policy\n  /jobs        Inspect managed commands and tests\n  /sessions    Open previous work\n'+specialist+'\nType / for commands. Specialist hunt views appear only while their cartridge is selected.\n')
    def command_help(self):
        from .cartridges import load_cartridge
        from .domain import command_map
        base={name:desc for name,desc in COMMAND_HELP.items() if name not in SECURITY_ONLY}
        base.update(command_map(load_cartridge(self.controller.config.cartridge)))
        return base
    def _entry_changed(self,_):
        self._palette_cursor=0; self._dismiss_palette=False
        if hasattr(self,'app'):self.app.invalidate()
    def palette_matches(self):
        text=self.entry.text; cursor=self.entry.buffer.cursor_position
        if text.startswith('/') and ' ' not in text and '\n' not in text:
            q=text.casefold();commands=self.command_help();return [(c,commands[c]) for c in sorted(commands) if c.startswith(q)]
        if text.startswith('/audit-profile '):return [(m,'Security scaling profile') for m in ('quick','deep','maximum','benchmark','custom') if m.startswith(text[15:])]
        if text.startswith('/study '):return [(m,'Study workflow') for m in ('load','check','run','report','clear') if m.startswith(text[7:])]
        if text.startswith('/policy '):return [(m,'Allocation policy') for m in ('classic','bayesian','hybrid','contextual','contextual_v8','contextual_v81','contextual_v9') if m.startswith(text[8:])]
        if text.startswith('/domain '):return [(m,'Domain module') for m in ('general','coding','security','math','research') if m.startswith(text[8:])]
        if text.startswith('/mode '):return [(m,'Compute strategy') for m in ('adaptive','direct','balanced','deep','extreme','rsa','sequential','best_of','odsa') if m.startswith(text[6:])]
        if text.startswith('/model '):return [(m,'Provider model') for m in self.models if m.startswith(text[7:])][:50]
        prefix=text[:cursor].rsplit(None,1)[-1] if text[:cursor].strip() else ''
        if prefix.startswith('@') and self.files:return [('@'+f,'Workspace file') for f in self.files if f.casefold().startswith(prefix[1:].casefold())][:50]
        if prefix.startswith('$') and self.controller.skill_catalog:return [('$'+s.id,s.description or s.name) for s in self.controller.skill_catalog.search(prefix[1:])][:50]
        return []
    def palette_visible(self):
        return not self.modal and not self._dismiss_palette and self.app.layout.has_focus(self.entry) and self.app.output.get_size().rows>=16 and bool(self.palette_matches())
    def _palette(self):
        rows=self.palette_matches();out=[];start=max(0,self._palette_cursor-5)
        for i,(name,desc) in enumerate(rows[start:start+6],start):
            out+=fragments('palette-selected' if i==self._palette_cursor else 'palette-row',f'{"›" if i==self._palette_cursor else " "} {name:<24} {desc}'[:self.width()])+[('','\n')]
        return out
    def choose_completion(self):
        rows=self.palette_matches()
        if not rows:return False
        name=rows[min(self._palette_cursor,len(rows)-1)][0];buf=self.entry.buffer;text=buf.text
        if text.startswith('/') and ' ' not in text:new=name+' '
        elif text.startswith(('/mode ','/model ','/policy ','/domain ','/study ')):new=text.split(' ',1)[0]+' '+name
        else:
            prefix=text[:buf.cursor_position];match=re.search(r'[^\s]+$',prefix);start=match.start() if match else len(prefix);new=prefix[:start]+name+' '+text[buf.cursor_position:]
        buf.document=Document(new,len(new));self._dismiss_palette=True;return True
    def width(self):return max(30,self.app.output.get_size().columns-2)
    def _brand(self):
        p=self.controller.config.provider
        status='Offline fixture' if p.kind=='demo' else 'Connected' if self.provider_connected==Profiles.id(p) or (self.view.provider_responded and self.run_cfg and self.run_cfg.provider==p) else 'Configured' if p.model else 'Set up provider'
        return fragments('brand',f'❯ AARSA  v{__version__}   ')+fragments('muted','Adaptive Agentic Recursive Self-Aggregation  ')+fragments('green' if status=='Connected' else 'muted','● '+status)
    def _meta(self):
        c=self.controller.config;p=c.provider
        root=str(self.controller.root) if self.project_ok else 'No project selected'
        if c.study is not None:
            return fragments('muted',f'{p.model or "No model"} · {p.kind} │ Study · {c.policy.kind} · {c.budget.calls} calls / {c.budget.tokens:,} tokens\n{root} │ Read-only · {len(c.study.obligations)} obligations · /study check')
        scale=(f'Auto · primary first · up to N={c.interactive.population} K≤2 T≤{c.interactive.generations}' if c.mode=='adaptive' and not c.interactive.manual_scale else f'{c.mode.title()} · N={c.rsa.population} K={c.rsa.parents} T≤{c.rsa.generations}')
        return fragments('muted',f'{p.model or "No model"} · {p.kind}  │  {scale} · {c.policy.kind} · {c.cartridge}\n{root}  │  {len(c.skills.active)} skills · '+('Edits in isolated checkout' if c.tools.allow_edits else 'Read-only')+' · '+c.tools.execution)
    def _activity(self):
        v=self.view;run=self.run_cfg or self.controller.config
        if self.lane in ('conversation','web','unified'):label='Conversation · streaming' if self._live else 'Conversation'
        elif self.lane=='shell':label='Shell command'
        elif v.width and run.mode=='direct':label='Single agent · '+('working' if self._live else 'finished')
        elif getattr(v,'continuous',False):label=f'Adaptive allocation · {v.finished}/{len(v.workers)} completed · H {v.hypotheses} E {v.evidence}'
        elif v.width:label=f'RSA G{v.generation}/{run.rsa.generations}  ·  {v.finished}/{v.width} finished  ·  H {v.hypotheses}  E {v.evidence}  R {v.rejected}'
        else:label='Preparing investigation' if self._live else 'Investigation'
        return fragments('purple',label)+fragments('muted',f'  │  {self.usage.get("calls",0)} calls · {self.usage.get("reported_tokens",0):,} reported + {self.usage.get("reserved_tokens",0):,} reserved tokens'+(' · '+str(len(self.queue))+' queued' if self.queue else '')+(f' · ctx {self.context_indicator[0]:,}/{self.context_indicator[1]:,} est.' if self.context_indicator else '')+'  │  F3 details')
    def _generation(self):
        v=self.view
        if v.continuous:return fragments('purple',f'Continuous allocation · {v.generation} dispatched  ')+fragments('muted',f'{v.finished}/{len(v.workers)} completed · {v.successful} complete')
        n=(self.run_cfg or self.controller.config).rsa.generations; bar=min(100,max(10,self.width()-4)); filled=int(bar*v.finished/v.width) if v.width else 0
        return fragments('purple',f'RSA Generation {v.generation} / {n} max  ')+fragments('muted',f'{v.finished}/{v.width} finished · {v.successful} complete\n')+fragments('fill','━'*filled)+fragments('empty','━'*(bar-filled))
    def _workers(self):
        out=[]; width=self.width(); rows=self.view.rows()
        if self.view.continuous:rows=sorted(rows,key=lambda r:(r.status!='running',-r.generation))
        for w in rows[:8]:
            label=safe_text(w.label,max(8,width-19)); out+=fragments('muted',f'{w.slot+1:02d}  ')+[('',f'{label:<{max(8,width-19)}}')]+fragments(COLORS.get(w.status,'muted'),w.status.title())+[('','\n')]
        if len(rows)>8:out+=fragments('muted',f'+{len(rows)-8} more · Ctrl+P for all')
        return out or fragments('muted','No active population')
    def _metrics(self):
        w=max(10,self.width()//3); v=self.view
        return fragments('muted',f'{"Hypotheses":<{w}}{"Evidence":<{w}}Rejected\n')+[('',f'{v.hypotheses:<{w}}')]+fragments('green',f'{v.evidence:<{w}}')+fragments('red',v.rejected)
    def _control(self):return fragments('amber','Adaptive controller: '+self.view.controller)
    def _footer(self):
        def key(a):return self.keys[a].replace('c-','Ctrl+').upper().replace('CTRL','Ctrl')
        return fragments('muted',f'/ Commands · {key("palette")} Palette · {key("skills")} Skills · {key("agents")} Agents · {key("details")} Details · Ctrl+C Stop · Ctrl+Q Quit'+(' · End follow' if not self.transcript.follow else ''))
    def write(self,text):
        if text is None:return
        if self.app.layout.has_focus(self.log) and self.log.buffer.cursor_position<len(self.log.text):self.transcript.follow=False
        self.transcript.append('\n'+safe_text(text)+'\n');self.app.invalidate()
    def write_delta(self,text):
        if not self.stream_started:self.transcript.append('\nAARSA · Conversation\n');self.stream_started=True
        if self.app.layout.has_focus(self.log) and self.log.buffer.cursor_position<len(self.log.text):self.transcript.follow=False
        self.stream_text+=text;self.transcript.append(text);self.app.invalidate()
    def spawn(self,coro):
        task=asyncio.ensure_future(coro); self.jobs.add(task)
        def done(t):
            self.jobs.discard(t)
            if not t.cancelled():
                error=t.exception()
                if error and not self.closing:self.write(self.error_message(error))
        task.add_done_callback(done); return task
    def _bindings(self):
        main=Condition(lambda:self.modal is None)
        focused=Condition(lambda:self.app.layout.has_focus(self.entry))
        @self.kb.add('enter',filter=main&focused)
        def submit(e):
            text=self.entry.text.strip()
            if self.palette_visible() and text.startswith('/') and ' ' not in text and text not in self.command_help():
                self.choose_completion();return
            if text:
                self.entry.buffer.append_to_history(); self.entry.buffer.reset(); self.spawn(self.submit(text))
        @self.kb.add('escape','enter',filter=main&focused)
        def newline(e):self.entry.buffer.insert_text('\n')
        @self.kb.add('tab',filter=main&focused)
        def complete(e):
            if self.choose_completion():return
            e.app.layout.focus_next()
        @self.kb.add('up',filter=main&focused&Condition(lambda:self.palette_visible()),eager=True)
        def palette_up(e):self._palette_cursor=max(0,self._palette_cursor-1);self.app.invalidate()
        @self.kb.add('down',filter=main&focused&Condition(lambda:self.palette_visible()),eager=True)
        def palette_down(e):self._palette_cursor=min(len(self.palette_matches())-1,self._palette_cursor+1);self.app.invalidate()
        @self.kb.add('c-h',filter=Condition(lambda: not self.app.current_buffer.read_only()),eager=True)
        def backspace(e):
            if e.current_buffer.selection_state: e.current_buffer.cut_selection()
            else: e.current_buffer.delete_before_cursor(count=e.arg)
        @self.kb.add('c-c',eager=True)
        def stop(e):
            if self.controller.running:self.queue.clear();self.controller.request_stop(); self.write('Stop requested; waiting for workers and tools to exit. Queued messages cleared.')
            elif self.modal:self.close_modal()
            else:self.write('No active run.')
        @self.kb.add('c-q',eager=True)
        def quit_(e):self.spawn(self.quit())
        @self.kb.add('escape',filter=Condition(lambda:self.modal is not None),eager=True)
        def close(e):self.close_modal()
        @self.kb.add('tab',filter=Condition(lambda:self.modal is not None))
        def next_(e):
            if self.modal=='provider':self.provider_focus(1)
            else:e.app.layout.focus_next()
        @self.kb.add('s-tab',filter=Condition(lambda:self.modal is not None))
        def prev(e):
            if self.modal=='provider':self.provider_focus(-1)
            else:e.app.layout.focus_previous()
        @self.kb.add('enter',filter=Condition(lambda:self.modal=='provider' and any(self.app.layout.has_focus(f) for f in self.provider_fields.values())),eager=True)
        def provider_enter(e):
            if self.app.layout.has_focus(self.provider_fields['secret']):self.save_provider()
            else:self.provider_focus(1)
        @self.kb.add(self.keys['skills'],filter=main)
        def skills(e):self.spawn(self.open_skills())
        skills_open=Condition(lambda:self.modal=='skills')
        @self.kb.add('up',filter=skills_open,eager=True)
        def skill_up(e):self.skill_move(-1)
        @self.kb.add('down',filter=skills_open,eager=True)
        def skill_down(e):self.skill_move(1)
        @self.kb.add('enter',filter=skills_open & Condition(lambda:self.skill_search is not None and self.app.layout.has_focus(self.skill_search)),eager=True)
        def skill_toggle(e):self.toggle_skill()
        @self.kb.add('f4',filter=skills_open)
        def skill_preview(e):self.spawn(self.preview_skill())
        @self.kb.add('f5',filter=skills_open)
        def skill_refresh(e):self.spawn(self.refresh_skill_picker())
        @self.kb.add(self.keys['provider'],filter=main)
        def provider(e):self.open_provider()
        @self.kb.add(self.keys['palette'],filter=main)
        def palette(e):self.open_commands()
        @self.kb.add(self.keys['agents'],filter=main)
        def agents(e):self.spawn(self.open_inspector('agents'))
        @self.kb.add(self.keys['details'],filter=main)
        def details(e):self.expanded=not self.expanded;self.app.invalidate()
        @self.kb.add(self.keys['editor'],filter=main)
        def edit_draft(e):self.open_editor()
        @self.kb.add(self.keys['find'],filter=main)
        def find(e):self.open_search()
        @self.kb.add(self.keys['evidence'],filter=main)
        def evidence(e):self.spawn(self.open_inspector('evidence'))
        @self.kb.add(self.keys['genealogy'],filter=main)
        def genealogy(e):self.spawn(self.open_inspector('genealogy'))
        @self.kb.add(self.keys['help'],filter=main)
        def help_(e):self.open_commands()
        @self.kb.add('pageup',filter=main)
        def pageup(e):self.transcript.follow=False;self.app.layout.focus(self.log); self.log.buffer.cursor_up(count=12)
        @self.kb.add('pagedown',filter=main)
        def pagedown(e):self.app.layout.focus(self.log); self.log.buffer.cursor_down(count=12)
        @self.kb.add('end',filter=main&Condition(lambda:self.app.layout.has_focus(self.log)))
        def end(e):self.transcript.end();self.app.layout.focus(self.entry)
        @self.kb.add('escape',filter=main)
        def prompt(e):
            self._dismiss_palette=True;self.app.layout.focus(self.entry);self.app.invalidate()
        picker_open=Condition(lambda:self.modal=='picker' and self.picker is not None)
        @self.kb.add('up',filter=picker_open,eager=True)
        def picker_up(e):self.picker_move(-1)
        @self.kb.add('down',filter=picker_open,eager=True)
        def picker_down(e):self.picker_move(1)
        @self.kb.add('f5',filter=picker_open&Condition(lambda:self.picker.get('inspector')=='jobs'))
        def refresh_jobs(e):self.spawn(self.refresh_job_picker())
        @self.kb.add('enter',filter=picker_open&Condition(lambda:self.app.layout.has_focus(self.picker['search'])),eager=True)
        def picker_enter(e):self.picker_choose()
    def close_modal(self):
        for name,field in self.provider_fields.items():
            if name=='secret':field.buffer.reset()
        self.provider_fields={}; self.provider_buttons=[]; self.provider_error=None; self.skill_search=None; self.skill_message=None; self.picker=None; self.modal=None; self.app.layout.focus(self.entry); self.modal_content=Window(); self.app.invalidate()
    def show_inspector(self,title,value):
        if self.closing:return
        if not isinstance(value,str):value=json.dumps(value,ensure_ascii=False,indent=2)
        if len(value)>100000:value=value[:100000]+'\n… Display capped; headless inspect/export retains full records.'
        body=TextArea(text=safe_text(value),read_only=True,scrollbar=True,wrap_lines=True,lexer=TranscriptLexer())
        self.modal='inspect'; self.modal_content=Dialog(title=safe_text(title),body=body,buttons=[Button('Close',handler=self.close_modal)],width=Dimension(preferred=100)); self.app.layout.focus(body); self.app.invalidate()
    async def open_inspector(self,kind,id=None):
        epoch=self.controller._epoch
        value=await self.controller.inspect_async(kind,id)
        if epoch!=self.controller._epoch or self.modal:return
        if isinstance(value,list):
            rows=await asyncio.to_thread(rows_for,kind,value)
            if kind=='genealogy':
                children={}
                for d in value:
                    for p in d.get('parents',[]):children.setdefault(p,[]).append(d.get('worker'))
                rows=[(ident,title,detail+'\n\n'+lineage_view(ident,value,children)) for ident,title,detail in rows]
            if kind=='jobs' and not rows:
                self.show_inspector('Jobs','No managed jobs or experiments have been recorded. The agent can start managed jobs when local execution is enabled.');return
            if kind=='findings' and not rows:
                self.show_inspector('Findings','No source-linked finding candidates or paired reproductions have been recorded. This is not evidence that the reviewed code is safe.');return
            if rows:
                async def detail(row):
                    if kind in ('agents','genealogy'):result=await self.controller.inspect_async('worker_detail',row[0]);self.show_inspector(row[1],row[2]+'\n\n'+result)
                    elif kind=='evidence':
                        record=await self.controller.inspect_async('evidence',row[0]);self.show_inspector(row[1],row[2]+'\n\n'+format_record(record))
                    else:self.show_inspector(row[1],row[2])
                self.open_picker(kind.title(),rows,lambda row:self.spawn(detail(row)),hint='Enter inspect · F5 refresh · Esc close' if kind=='jobs' else 'Enter inspect · Esc close')
                self.picker['inspector']=kind
                return
        if kind=='compute' and isinstance(value,dict) and value.get('policy',{}).get('kind') in ('contextual','contextual_v8','contextual_v81','contextual_v9'):
            self.show_inspector('Compute',compute_summary(value));return
        if kind=='semantics' and isinstance(value,dict):
            self.show_inspector('Security semantics',semantics_summary(value));return
        self.show_inspector(kind.title(),await asyncio.to_thread(format_record,value))
    async def refresh_job_picker(self):
        picker=self.picker
        if not picker or picker.get('inspector')!='jobs':return
        epoch=self.controller._epoch
        current=self.picker_matches()
        selected=current[min(picker['index'],len(current)-1)][0] if current else None
        data=await self.controller.inspect_async('jobs')
        rows=await asyncio.to_thread(rows_for,'jobs',data)
        if self.picker is not picker or epoch!=self.controller._epoch:return
        picker.update(rows=rows[:3000],total=len(rows),cache=None,index_text=[' '.join(map(str,r)).casefold() for r in rows[:3000]])
        matches=self.picker_matches()
        picker['index']=next((i for i,r in enumerate(matches) if r[0]==selected),min(picker['index'],max(0,len(matches)-1)))
        self.app.invalidate()
    def skill_matches(self):
        return self.skill_catalog.search(self.skill_search.text if self.skill_search else '') if self.skill_catalog else []
    def skill_rows(self):
        rows=self.skill_matches(); out=[]; count=max(2,min(12,self.app.output.get_size().rows-14)); self.skill_cursor=min(self.skill_cursor,max(0,len(rows)-1)); start=max(0,min(self.skill_cursor-count+1,max(0,len(rows)-count)))
        for i,s in enumerate(rows[start:start+count],start):
            active=self.skill_enabled(s.id)
            label=f'{"❯" if i==self.skill_cursor else " "} {"●" if active else "○"} {s.id} · {s.description or s.name}'
            out+=fragments('brand' if i==self.skill_cursor else 'green' if active else 'muted',label[:max(20,self.width()-12)])+[('','\n')]
        if not rows:return fragments('muted','No matching SKILL.md packages found.')
        out+=fragments('muted',f'{len(rows)} matches · {len(self.controller.config.skills.active)} enabled')
        return out
    def skill_enabled(self,id):
        for value in self.controller.config.skills.active:
            try:value=self.skill_catalog.resolve(value).id
            except ValueError:pass
            if value==id:return True
        return False
    def skill_move(self,delta):
        self.skill_cursor=max(0,min(self.skill_cursor+delta,len(self.skill_matches())-1));self.app.invalidate()
    def toggle_skill(self):
        rows=self.skill_matches()
        if not rows:return
        s=rows[self.skill_cursor]
        try:
            enabled=not self.skill_enabled(s.id);self.controller.set_skill(s.id,enabled)
            self.skill_message.text=f'{"Enabled" if enabled else "Disabled"}: {s.id} · next task'
        except Exception as exc:self.skill_message.text=str(exc)
        self.app.invalidate()
    async def refresh_skill_picker(self):
        catalog=await self.controller.discover_skills(refresh=True)
        if self.modal=='skills':
            self.skill_catalog=catalog;self.skill_cursor=0;self.skill_message.text=f'{len(catalog.skills)} discovered'+(' · discovery warnings; /skills refresh for details' if catalog.warnings else '');self.app.invalidate()
    async def open_skills(self):
        if self.modal:return
        self.skill_catalog=await self.controller.discover_skills()
        if self.closing or self.modal:return
        self.skill_cursor=0;self.skill_search=TextArea(height=1,multiline=False,prompt='Search: ',style='class:composer')
        self.skill_message=Label('Enter toggles · F4 preview · F5 refresh · Esc close',style='class:muted')
        def changed(_):self.skill_cursor=0;self.app.invalidate()
        self.skill_search.buffer.on_text_changed+=changed
        body=HSplit([Label('Local skills · ~/.agents · selected instructions apply to next task',style='class:muted'),self.skill_search,Window(FormattedTextControl(self.skill_rows),wrap_lines=False,always_hide_cursor=True),self.skill_message,Label('Enabled instructions/resources may be sent to your provider.',style='class:muted')])
        self.modal='skills';self.modal_content=Dialog(title='Skills',body=body,buttons=[Button('Toggle',handler=self.toggle_skill),Button('Refresh',handler=lambda:self.spawn(self.refresh_skill_picker())),Button('Done',handler=self.close_modal)],width=Dimension(preferred=96));self.app.layout.focus(self.skill_search);self.app.invalidate()
    def provider_focus(self,delta):
        controls=[*self.provider_fields.values(),*self.provider_buttons]
        if not controls:return
        current=next((i for i,w in enumerate(controls) if self.app.layout.has_focus(w)),0)
        self.app.layout.focus(controls[(current+delta)%len(controls)])
        self.app.invalidate()
    def open_provider(self):
        if self.controller.config.offline:self.write("Offline demo: restart without --demo to configure live providers.");return
        if self.controller.running:self.write('Stop the current investigation before changing provider settings.');return
        p=self.controller.config.provider
        configured=p.kind=='openai' and bool(p.model)
        # Never prefill a secret. Don't carry a non-OpenAI API's endpoint/model into this form.
        fields={}
        for name,value in [('base_url',p.base_url if configured else ''),('model',p.model if configured else ''),('secret','')]:
            f=TextArea(text=value,multiline=False,height=1,password=name=='secret',history=DummyHistory(),focus_on_click=True,wrap_lines=False)
            f.buffer.cursor_position=len(value)
            f.window.style=lambda f=f: 'class:provider-input-focus' if self.app.layout.has_focus(f) else 'class:provider-input'
            fields[name]=f
        self.provider_fields=fields
        self.provider_error=Label('',style='class:provider-error')
        self.provider_error.window.height=Dimension.exact(2)
        labels={'base_url':'Base URL','model':'Model ID','secret':'API key'}
        hints={'base_url':'https://gateway.example/v1','model':'Exact ID from your provider','secret':'Masked · current process only'}
        if configured and os.getenv(p.key_env):hints['secret']='Key set · leave blank to retain for same endpoint'
        rows=[]
        def gap():return Window(height=lambda:Dimension.exact(1 if self.app.output.get_size().rows>=19 else 0),char=' ',style='class:provider-panel')
        for name,f in fields.items():
            rows.extend([VSplit([Label(labels[name],style='class:provider-label',width=Dimension.exact(12)),Label(hints[name],style='class:provider-note',wrap_lines=False)]),f,gap()])
        save=Button('Save',handler=self.save_provider,width=12,left_symbol=' ',right_symbol=' ')
        cancel=Button('Cancel',handler=self.close_modal,width=12,left_symbol=' ',right_symbol=' ')
        self.provider_buttons=[save,cancel]
        body=HSplit([Label('OpenAI-compatible  /  Chat Completions',style='class:purple',wrap_lines=False),gap(),*rows,self.provider_error,VSplit([save,cancel,Window()],padding=1),Label('Tab / Enter next · Esc cancel · Enter on key saves',style='class:provider-note',wrap_lines=False)],style='class:provider-panel')
        self.modal='provider'
        self.modal_content=Frame(Box(body,padding=0,padding_left=1,padding_right=1),title=' Custom provider ',style='class:provider-panel',modal=True)
        self.app.layout.focus(fields['base_url']); self.app.invalidate()
    def save_provider(self):
        if self.controller.running:
            self.provider_error.text='Stop the investigation before changing providers.';self.app.invalidate();return
        try:
            f=self.provider_fields
            cfg=setup_custom_provider(self.controller.config,f['base_url'].text,f['model'].text,f['secret'].text)
        except ProviderSetupError as exc:
            self.provider_error.text=str(exc)
            if exc.field in self.provider_fields:self.app.layout.focus(self.provider_fields[exc.field])
            self.app.invalidate();return
        self.controller.config=cfg; self.provider_connected=None; self.models=[]; self.close_modal()
        self.spawn(self.save_profile(cfg.provider))
        self.write(f'Provider configured: {cfg.provider.model} · OpenAI-compatible. Applies to next task; connection not tested yet.')
    def open_picker(self,title,rows,action,hint='Enter select · Esc close'):
        search=TextArea(height=1,multiline=False,prompt=[('class:muted','Search: ')],style='class:composer')
        rows=list(rows);total=len(rows);rows=rows[:3000]
        self.picker={'rows':rows,'search':search,'index':0,'action':action,'total':total,'cache':None,'matches':[],'index_text':[(' '.join(map(str,r))).casefold() for r in rows]}
        def changed(_):
            if self.picker:self.picker['index']=0;self.app.invalidate()
        search.buffer.on_text_changed+=changed
        body=HSplit([search,Window(FormattedTextControl(self.picker_rows),height=Dimension(weight=2,min=2),wrap_lines=False,always_hide_cursor=True),Window(FormattedTextControl(self.picker_detail),height=Dimension(weight=1,min=2),wrap_lines=True,always_hide_cursor=True),Label(hint,style='class:muted')])
        self.modal='picker';self.modal_content=Dialog(title=title,body=body,buttons=[Button('Close',handler=self.close_modal)],width=Dimension(preferred=108));self.app.layout.focus(search);self.app.invalidate()
    def picker_matches(self):
        if not self.picker:return []
        q=self.picker['search'].text.casefold().strip()
        if self.picker['cache']!=q:
            self.picker['matches']=[r for r,index in zip(self.picker['rows'],self.picker['index_text']) if q in index];self.picker['cache']=q
        return self.picker['matches']
    def picker_move(self,delta):
        if not self.picker:return
        self.picker['index']=max(0,min(self.picker['index']+delta,len(self.picker_matches())-1));self.app.invalidate()
    def picker_rows(self):
        rows=self.picker_matches()
        if not rows:return fragments('muted','No matches.')
        current=min(self.picker['index'],len(rows)-1);self.picker['index']=current;count=max(2,min(12,(self.app.output.get_size().rows-10)//2));start=max(0,min(current-count+1,max(0,len(rows)-count)));out=[]
        for i,r in enumerate(rows[start:start+count],start):out+=fragments('palette-selected' if i==current else 'palette-row',('› ' if i==current else '  ')+safe_text(r[1],max(10,self.width()-12)))+[('','\n')]
        return out+fragments('muted',f'{current+1}/{len(rows)} matches'+(' · capped; use headless inspect' if self.picker['total']>3000 else ''))
    def picker_detail(self):
        rows=self.picker_matches()
        return fragments('muted',safe_text(rows[self.picker['index']][2],1200)) if rows else []
    def picker_choose(self):
        rows=self.picker_matches()
        if rows:
            action=self.picker['action'];row=rows[self.picker['index']];self.close_modal();action(row)
    def open_commands(self):
        def select(row):
            # Commands with args get inserted; others can be opened immediately.
            cmd=row[0]
            if cmd in ('/chat','/agent','/investigate','/audit','/rsa','/budget','/effort','/mode','/steer','/resume','/branch','/export','/artifact','/candidate','/cartridge','/queue','/web','/fetch','/web-config','/bash','/continue'):
                self.entry.buffer.document=Document(cmd+' ',len(cmd)+1)
            else:self.spawn(self.submit(cmd))
        self.open_picker('Commands',[(name,name,desc) for name,desc in self.command_help().items()],select)
    def open_form(self,title,body,fields,save,hint=''):
        self.modal='form';self.modal_content=Dialog(title=title,body=HSplit([body,Label(hint,style='class:muted')]) if hint else body,buttons=[Button('Save',handler=save),Button('Cancel',handler=self.close_modal)],width=Dimension(preferred=90));self.app.layout.focus(fields[0]);self.app.invalidate()
    def open_path_picker(self):
        if self.controller.running:self.write('Stop before changing the project.');return
        field=TextArea(text=str(self.controller.root) if self.project_ok else '',multiline=False,height=1)
        def save():
            path=field.text.strip()
            if not path:return
            self.close_modal();self.spawn(self.choose_workspace(path))
        self.open_form('Select project',HSplit([Label('Choose a project directory. Never snapshot your entire home directory.'),Label('Project path',style='class:purple'),field]),[field],save,'Tab to Save · Esc cancel')
    def find_text(self,q):
        if self.transcript.search(q):self.app.layout.focus(self.log);self.app.invalidate()
        else:self.write('No match in displayed transcript. /sessions searches saved tasks and opens full saved results.')
    def open_search(self):
        field=TextArea(height=1,multiline=False)
        def search():
            q=field.text;self.close_modal();self.find_text(q)
        self.open_form('Find in transcript',HSplit([Label('Search text'),field]),[field],search,'Tab to Save · Esc cancel')
    def set_theme(self,name):self.theme=name;self.app.invalidate();self.spawn(self.persist_ui_settings())
    async def persist_ui_settings(self):
        await asyncio.to_thread(self.preferences.save,theme=self.theme)
    async def open_sessions(self,query=''):
        items=await asyncio.to_thread(sessions,self.controller.home)
        if query:items=[x for x in items if query.casefold() in (x['task']+' '+x['id']).casefold()]
        if not items:self.write('No saved sessions match.');return
        import datetime
        def fmt(row):return datetime.datetime.fromtimestamp(row['created']).strftime('%Y-%m-%d %H:%M')
        rows=[(x['id'],f'{x["status"]} · {safe_text(x["task"],80)}',f'{fmt(x)} · {x["execution"]}\n{x["id"]}\n{x["root"]}\n\n{x["task"]}') for x in items]
        async def choose(row):
            info,history,lane=await self.controller.open_previous(row[0]);self.project_ok=self._project_ok(self.controller.root);self.files=[];self.spawn(self.index_files());self.lane=lane;self.session_id=None;self.view=DashboardState();self.usage={};self._live=False
            self.transcript.clear('AARSA · Saved session\n')
            for item in history[-12:]:self.write(('❯ ' if item['role']=='user' else 'AARSA · Previous answer\n')+item['content'])
            self.write('❯ '+info['task']);r=info.get('result')
            if r:self.write('AARSA · Result\n'+r['answer'])
            else:self.write('Session has no completed answer. /resume '+info['id'])
            self.write(f'Session {info["id"]} · {info["status"]}')
            await self.drain_events()
        self.open_picker('Sessions',rows,lambda row:self.spawn(choose(row)),hint='Enter open history · /resume ID continues a run · Esc close')
    async def open_profiles(self,tail=''):
        if self.controller.config.offline:self.write('Offline demo: provider profiles and live diagnostics disabled.');return
        if self.controller.running:self.write('Stop before changing providers.');return
        from .diagnostics import probe
        if tail=='test':
            p=self.controller.config.provider;self.confirm('Test connection','Send one small live completion (up to 256 output tokens). Your provider may charge for this diagnostic.',lambda:self.spawn(self.test_provider(p)));return
        if tail=='tools':
            p=self.controller.config.provider
            self.confirm('Test native function calling','Send one small synthetic request (up to 256 output tokens). No returned tool is executed. Your provider may charge.',lambda:self.spawn(self.test_provider_tools(p)));return
        if tail=='remember':
            p=self.controller.config.provider
            self.confirm('Remember API key','Store the current API key in a supported OS credential store. No plaintext fallback. Install aarsa[credentials] and configure your keyring first.',lambda:self.spawn(self.remember_provider(p)));return
        if tail=='add':self.open_provider();return
        items=await asyncio.to_thread(self.profiles.list);rows=[('add','+ Add or edit custom provider','Base URL, model ID and masked API key'),('test','Test current connection','One explicitly confirmed small live completion'),('tools','Test native function calling','One synthetic function call; not executed'),('remember','Remember current key in OS credential store','Optional; no plaintext API key storage')]
        for ident,p,active,keyring in items:rows.append((ident,('● ' if active else '○ ')+p.model+' · '+p.base_url,('OS keyring' if keyring else 'Process-only key')+'\n'+self.profile_status.get(ident,'Not tested in this process')))
        async def select(row):
            ident=row[0]
            if ident in ('add','test','tools','remember'):await self.open_profiles(ident);return
            cfg=await asyncio.to_thread(self.profiles.select,ident,self.controller.config)
            if self.controller.running:return
            self.controller.config=cfg;self.provider_connected=ident if self.profile_status.get(ident,'').startswith('Connected:') else None;self.models=[];self.write('Selected '+cfg.provider.model)
            from urllib.parse import urlsplit
            if not os.getenv(cfg.provider.key_env) and urlsplit(cfg.provider.base_url).hostname not in ('localhost','127.0.0.1','::1'):self.open_provider()
        self.open_picker('Provider profiles',rows,lambda row:self.spawn(select(row)))
    async def remember_provider(self,p):
        try:await asyncio.to_thread(self.profiles.save,p,remember_key=True);self.write('API key stored using the OS credential store.')
        except (ImportError,RuntimeError,ValueError) as exc:self.write('Key not stored. '+self.error_message(exc))
        except Exception as exc:self.write('Key not stored: '+type(exc).__name__)
    async def test_provider(self,p):
        if self.controller.config.offline:self.write("Offline demo: live test disabled.");return
        from .diagnostics import probe
        self.write('Testing model connection… (one diagnostic request)');result=await probe(p);ident=Profiles.id(p);self.profile_status[ident]=result
        if result.startswith('Connected:'):self.provider_connected=ident
        elif self.provider_connected==ident:self.provider_connected=None
        self.write(result)
    async def test_provider_tools(self,p):
        if self.controller.config.offline:return
        from .diagnostics import probe_tools
        self.write(await probe_tools(p,self.controller.home))
    async def open_models(self):
        if self.controller.config.offline:self.write("Offline demo: live model discovery disabled.");return
        if self.controller.running:self.write('Stop before changing models.');return
        from .diagnostics import models
        self.write('Fetching available model IDs (if supported by the endpoint)…');p=self.controller.config.provider
        ids=await models(p)
        if p!=self.controller.config.provider:return
        self.models=ids
        def select(row):
            if row[0]=='manual':self.entry.buffer.document=Document('/model ',7);return
            self.spawn(self.submit('/model '+row[0]))
        self.open_picker('Select model',[('manual','Enter model manually','Works even if /models is unsupported'),*((m,m,'Advertised by provider') for m in ids)],select)
    async def open_doctor(self):
        import shutil,sys
        p=self.controller.config.provider;root=self.controller.root;tools=self.controller.config.tools
        text=await asyncio.to_thread(lambda:f'Python {sys.version.split()[0]}\nProvider: {p.kind} · {p.model or "not configured"}\nEndpoint: {p.base_url}\nAPI key: {"set" if os.getenv(p.key_env) else "not set"}\nProject: {root if self.project_ok else "not selected"}\nSession storage: {self.controller.home}\nExecution: {tools.execution}\nBubblewrap: {shutil.which("bwrap") or "not installed"}\n\n/providers test sends an explicit live connection test.')
        from .diagnostics import web_status
        from .capabilities import CapabilityRegistry
        caps=await asyncio.to_thread(CapabilityRegistry(self.controller.home).read,p)
        text+='\n/providers tools tests native tool support explicitly.\nTool protocol: '+p.tool_protocol+'\nCached observations: '+json.dumps({k:v for k,v in caps.items() if k not in ('samples',)},ensure_ascii=False)+'\n\n'+web_status(self.controller.config)
        self.show_inspector('Diagnostics',text)
    def confirm(self,title,text,on_yes):
        def yes():self.close_modal();on_yes()
        self.modal='confirm';body=TextArea(text=safe_text(text),read_only=True,scrollbar=True,wrap_lines=True,lexer=TranscriptLexer())
        self.modal_content=Dialog(title=title,body=body,buttons=[Button('Confirm',handler=yes),Button('Cancel',handler=self.close_modal)],width=Dimension(preferred=96));self.app.layout.focus(body);self.app.invalidate()
    def open_approval(self,ident,tool,detail):
        async def resolve(decision):
            try:
                result=await self.controller.resolve_approval(ident,decision)
                self.write(f"Approval {result['status']}: {ident}")
            except Exception as exc:self.write(self.error_message(exc))
        rows=[('once','Allow once',f'Permit this exact {tool} operation one time.'),
              ('session','Allow for session',f'Permit this exact {tool} operation for the remainder of this session.'),
              ('deny','Deny','Reject this operation; the agent receives a permission error.')]
        self.open_picker('Tool approval · '+safe_text(tool),rows,lambda row:self.spawn(resolve(row[0])),
            hint=safe_text(detail,800)+'\nConfigured permissions remain the hard outer boundary.')
    def open_permissions(self):
        if self.controller.running:self.write('Stop before changing permissions.');return
        cfg=self.controller.config;mode=TextArea(text=cfg.tools.execution,height=1,multiline=False);approval=TextArea(text=cfg.tools.approval_mode,height=1,multiline=False);allowed=TextArea(text=' '.join(cfg.tools.allowed_commands),height=1,multiline=False);edits=TextArea(text='yes' if cfg.tools.allow_edits else 'no',height=1,multiline=False)
        dirs=TextArea(text=__import__('shlex').join(cfg.tools.tool_dirs),height=1,multiline=False)
        error=Label('',style='class:provider-error')
        def save():
            import shlex
            execution=mode.text.strip();approval_mode=approval.text.strip();edit=edits.text.strip().lower()
            if execution not in ('disabled','bubblewrap','trusted') or approval_mode not in ('configured','interactive') or edit not in ('yes','no'):error.text='Choose a valid execution mode, approval mode and yes/no.';return
            try:
                commands=shlex.split(allowed.text)
                if any(Path(x).name!=x or not x or x.startswith('-') for x in commands):raise ValueError('Executable basenames only.')
                data=cfg.model_dump();data['tools'].update(execution=execution,approval_mode=approval_mode,allowed_commands=commands,allow_edits=edit=='yes',tool_dirs=shlex.split(dirs.text));new=Config.model_validate(data);new.validate_runtime()
                from .toolchain import configured_dirs
                configured_dirs(new.tools)
            except (ValueError,RuntimeError) as exc:error.text=self.error_message(exc);return
            def apply():
                if not self.controller.running:self.controller.config=new;self.write('Permissions changed for the next task only.')
            self.close_modal();self.confirm('Confirm next-task permissions',f'Execution: {execution}\nApproval: {approval_mode}\nCommands: {allowed.text}\nIsolated edits: {edit}\nRead-only tool directories: {dirs.text or "(none)"}\n\nTrusted execution is NOT sandboxed. Interactive approval pauses before each exact risky operation. Allowing bash permits arbitrary shell subcommands, not just the listed commands. These permissions apply to all workers of the next task.',apply)
        body=HSplit([Label('Command execution (disabled / bubblewrap / trusted)'),mode,Label('Risky-operation approval (configured / interactive)'),approval,Label('Allowed executable names (space separated)'),allowed,Label('Read-only tool directories (quoted paths)'),dirs,Label('Allow isolated candidate edits (yes / no)'),edits,error])
        self.open_form('Permissions',body,[mode,approval,allowed,dirs,edits],save,'No agent can elevate permissions. Original project changes require /apply.')
    async def open_apply(self,id=None):
        if self.controller.running or not self.controller.store:raise ValueError('Open a completed session before applying a patch.')
        path=self.controller.store.path;status=await self.controller.inspect_async('status');result=await self.controller.inspect_async('result')
        if not isinstance(result,dict) or status['status']!='complete':raise ValueError('Only completed sessions may be applied.')
        candidate=id or result.get('selected')
        if not candidate:raise ValueError('No selected candidate.')
        diff=await self.controller.inspect_async('diff',candidate)
        if diff=='No workspace changes.':self.write(diff);return
        async def apply():
            if self.controller.running:raise RuntimeError('Stop before applying changes.')
            self.write(await asyncio.to_thread(apply_patch,self.controller.home,path.name,candidate));self.spawn(self.index_files())
        if len(diff)>100000:raise ValueError('Patch exceeds the TUI preview limit. Use aarsa apply SESSION for complete review and confirmation.')
        self.confirm('Apply candidate patch',f'Target: {status["root"]}\nCandidate: {candidate}\n\n{safe_text(diff)}',lambda:self.spawn(apply()))
    def open_editor(self):
        # prompt_toolkit handles terminal suspension and a temporary draft file.
        self.spawn(self.entry.buffer.open_in_editor())
    async def preview_skill(self):
        rows=self.skill_matches()
        if not rows:return
        skill=rows[self.skill_cursor]
        def read():
            import os,stat
            path=skill.directory/'SKILL.md';fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(fd,'rb') as f:
                if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):raise ValueError('Not a regular skill file')
                text=f.read(64000).decode(errors='replace')
            resources=[]
            for d in ('references','scripts','assets'):
                folder=skill.directory/d
                if folder.is_dir() and not folder.is_symlink():resources.extend(str(x.relative_to(skill.directory)) for x in list(folder.iterdir())[:100] if not x.is_symlink())
            return f'{skill.description}\n{skill.directory}\n\n{text}\n\nResources:\n'+'\n'.join(resources)
        value=await asyncio.to_thread(read);self.show_inspector(skill.id,value)
    async def save_profile(self,p,remember=False):
        try:await asyncio.to_thread(self.profiles.save,p,remember_key=remember)
        except Exception as exc:self.write('Provider works for this process; profile could not be saved ('+type(exc).__name__+').')
    def error_message(self,e):
        from pydantic import ValidationError
        if isinstance(e,ValidationError):return 'Error: Invalid settings. Check the command arguments or /help.'
        msg=safe_text(str(e),400)
        for p in (self.controller.config.provider,self.controller.config.scout_provider,self.controller.config.verifier_provider):
            if p and os.getenv(p.key_env):msg=msg.replace(os.environ[p.key_env],'[redacted]')
        return f'Error: {type(e).__name__}: {msg}'
    async def index_files(self):
        root=self.controller.root;cfg=self.controller.config
        if not self.project_ok:self.files=[];return
        try:cfg=project_config(cfg,root,self.controller.home)
        except (ValueError,RuntimeError):self.files=[];return
        files=await asyncio.to_thread(project_files,root,cfg)
        if self.controller.root==root:self.files=files;self.app.invalidate()
    async def choose_workspace(self,path):
        if self.controller.running:raise RuntimeError('Stop before changing workspace.')
        path=await asyncio.to_thread(check_project,Path(path).expanduser())
        project_config(self.controller.config,path,self.controller.home)
        if path!=self.controller.root.resolve():
            self.controller.history=[];self.controller.last_investigation=None
            self.write('Project changed: previous conversation and linked research memory remain in their saved sessions.')
        self.controller.root=path;self.project_ok=True;self.files=[]
        saved=await asyncio.to_thread(self.preferences.skills,path);data=self.controller.config.model_dump();data['skills']['active']=self.base_skills if saved is None else saved;self.controller.config=Config.model_validate(data)
        self.spawn(self.index_files());self.write(f'Workspace: {path} · future tasks only')
    def _run_task(self,text,lane=None):
        cfg=self.controller.config
        if cfg.study is not None:
            self.write('Study plan loaded. Use /study run for the exact research question, or /study clear to return to normal tasks.');return
        if lane=='audit':
            from .routing import audit_config
            cfg=audit_config(cfg);lane='rsa'
        marks=[];catalog=self.controller.skill_catalog
        if catalog:
            for mark in re.findall(r'(?<!\S)\$([A-Za-z0-9_.\-/]+)(?=\s|$)',text):
                try:marks.append(catalog.resolve(mark).id)
                except ValueError:pass
        explicit=lane is not None
        route=Route('unified','model-directed tool use') if lane in (None,'conversation','web','unified') else choose_route(text,explicit=lane)
        if route.task:text=route.task
        if not explicit and route.lane=='rsa' and cfg.mode=='direct':route=choose_route(text,explicit='agent')
        if route.lane=='tools':self.spawn(self.show_tools());return
        if marks:
            if route.lane=='conversation':raise ValueError('Skill invocation requires an agent task, not /chat.')
            if not self.controller.skill_catalog:raise ValueError('Skill catalog is loading. Try /skills first.')
            values=cfg.model_dump();values['skills']['active']=list(dict.fromkeys([*cfg.skills.active,*(self.controller.skill_catalog.resolve(x).id for x in marks)]));cfg=Config.model_validate(values)
        cfg=unified_config(cfg) if route.lane=='unified' else interactive_config(cfg,route,explicit=explicit)
        lane='investigation' if route.lane in ('agent','rsa') else route.lane
        if lane in ('investigation','shell','primary') and not self.project_ok:
            self.write('Choose a project with /workspace PATH before running an agent or shell. /chat MESSAGE needs no files.');return
        if lane=='web' and cfg.tools.web_search_provider=='disabled':
            self.write('Web search is not configured. Use /web-config brave or /web-config searxng URL.');return
        if lane!='shell':
            if not cfg.provider.model:self.write('Configure a model with /provider first.');self.open_provider();return
            from urllib.parse import urlsplit
            if cfg.provider.kind=='openai' and cfg.provider.key_env.startswith('AARSA_SESSION_KEY_') and not os.getenv(cfg.provider.key_env) and urlsplit(cfg.provider.base_url).hostname not in ('localhost','127.0.0.1','::1'):
                self.write('Saved provider needs its API key for this process. Re-enter it with /provider, then resend.');self.open_provider();return
        if lane=='shell' and (cfg.tools.execution=='disabled' or 'bash' not in cfg.tools.allowed_commands):
            self.write('Shell access is disabled. Use /permissions to explicitly authorize bash in an isolated workspace.');return
        if route.lane in ('agent','rsa'):self.write(('Agent' if route.lane=='agent' else 'Adaptive investigation')+' · '+route.reason+f' · {"primary first, up to " if cfg.rsa.progressive else ""}N={cfg.rsa.population}, K={cfg.rsa.parents}, T≤{cfg.rsa.generations}, at most {cfg.budget.calls} model calls.')
        task=self.controller.start(text,execution=lane,run_config=cfg)
        self.start_monitor(task,lane,cfg)
    async def show_tools(self,names=None):
        from .toolchain import discover_tools,format_tools
        rows=await asyncio.to_thread(discover_tools,self.controller.config.tools,names)
        self.write(format_tools(rows))
    def configure_web(self,tail):
        if self.controller.running:raise ValueError('Stop the current task before changing search settings.')
        parts=tail.split();data=self.controller.config.model_dump()
        if not parts:
            from .diagnostics import web_status
            self.write(web_status(self.controller.config));return
        if parts[0]=='brave' and len(parts)==1:data['tools'].update(web_search_provider='brave',web_search_url='')
        elif parts[0]=='searxng' and len(parts)==2:data['tools'].update(web_search_provider='searxng',web_search_url=parts[1])
        elif parts==['disabled']:data['tools'].update(web_search_provider='disabled',web_search_url='')
        else:raise ValueError('Usage: /web-config brave | searxng URL | disabled')
        self.controller.config=Config.model_validate(data);self.write('Web search configured for subsequent tasks. Only queries are transmitted; keep private findings and secrets out of searches.')
    def start_monitor(self,task,lane='investigation',cfg=None):
        self.session_id=None; self.view=DashboardState(status='running',controller='Waiting for model response…' if lane in ('conversation','unified') else 'Searching the web…' if lane=='web' else 'Preparing authorized workspace…');self.usage={};self.run_cfg=cfg or self.controller.config;self.lane=lane;self.stream_started=False;self.stream_text='';self.context_indicator=None;self.timeline=[];self._chat_attempt_seen=False;self._last_activity={};self._last_activity_at={};self._live=True;self.active_task=task
        self.monitor=self.spawn(self.watch(task));self.app.invalidate()
    async def submit(self,text):
        if self.closing:return
        name,_,tail=text.partition(' '); tail=tail.strip()
        if name in ('/domain','/policy') and not tail:
            cfg=self.controller.config
            if name=='/domain':
                options=[('general','General','General-purpose conversation, research and tool use'),('coding','Coding','Software engineering and executable checks'),('security','Smart contract security','Property-driven authorized local audits'),('math','Mathematics','Mathematical reasoning and checks'),('research','Research','Source-grounded investigation')]
                current=cfg.cartridge
            else:
                options=[('classic','Classic','Established adaptive controller (default)'),('bayesian','Bayesian','Experimental value-of-computation allocation'),('hybrid','Hybrid','Experimental learned allocation with a cold-start baseline'),('contextual','Contextual (V7)','Evidence progress, posterior sampling and contingent planning'),('contextual_v8','Contextual (V8)','Objective-aware progress, stable revisit accounting and review diagnostics'),('contextual_v81','Portfolio (V8.1)','Diverse finite-horizon evidence allocation; experimental'),('contextual_v9','Semantic portfolio (V9)','Compiler-bound security targets plus diverse finite-horizon allocation')]
                current=cfg.policy.kind
            rows=[(key,title+(' · active' if key==current else ''),desc) for key,title,desc in options]
            self.open_picker('Domain module' if name=='/domain' else 'Computation policy',rows,lambda row:self.spawn(self.submit(name+' '+row[0])),hint='Enter applies to next task · Esc cancel');return
        if name=='/tools':await self.show_tools(tail.split() or None);return
        if name=='/web-config':self.configure_web(tail);return
        if name=='/continue':
            if self.controller.running or self._live:raise ValueError('Stop the active task first.')
            if not tail:tail='40 400000 600'
            vals=tail.split()
            if len(vals)!=3:raise ValueError('Usage: /continue ADD_CALLS ADD_TOKENS ADD_SECONDS')
            target=self.controller.last_investigation or {}
            current=self.controller.store
            lane=current.meta('execution','investigation') if current else 'investigation'
            pending=current and lane=='unified' and (current.info()['status']!='complete' or (current.info().get('result') or {}).get('stop_reason')!='conversation_complete')
            ident=current.path.name if pending else target.get('session') or (current.path.name if current else None)
            if not ident:raise ValueError('No saved task to continue.')
            task=await self.controller.continue_run(ident,int(vals[0]),int(vals[1]),float(vals[2]))
            self.write('Continuing the saved task with explicitly extended local limits. Completed work retained.')
            self.start_monitor(task,'unified' if pending else 'investigation');return
        if name in ('/web','/fetch','/bash') or name.startswith('!'):
            if self.controller.running or self._live:self.enqueue(text);return
            msg=tail if name in ('/web','/fetch','/bash') else text[1:].strip()
            if not msg:raise ValueError('Enter a query or command.')
            self.write('❯ '+msg);self._run_task(('Search the web for: '+msg) if name=='/web' else ('Fetch and read these public URLs: '+msg) if name=='/fetch' else msg,'unified' if name in ('/web','/fetch') else 'shell');return
        if name=='/provider' and not tail:self.open_provider();return
        if name=='/providers':await self.open_profiles(tail);return
        if name=='/skills' and tail=='remember':
            if not self.project_ok:raise ValueError('Choose a project before saving project skills.')
            await asyncio.to_thread(self.preferences.save_skills,self.controller.root,self.controller.config.skills.active);self.write('Saved enabled skills for this project.');return
        if name=='/skills' and not tail:await self.open_skills();return
        if name=='/workspace':
            if tail:await self.choose_workspace(tail)
            else:self.open_path_picker()
            return
        if name=='/sessions':await self.open_sessions(tail);return
        if name=='/theme':
            if tail:
                if tail not in THEMES:raise ValueError('Choose dark, light or native')
                self.set_theme(tail)
            else:self.open_picker('Theme',[(x,x.title(),'Terminal palette') for x in THEMES],lambda row:self.set_theme(row[0]))
            return
        if name=='/history':
            pages=list(self.transcript.older)
            if not pages:self.write('No older display pages. Use /sessions for saved results.');return
            self.open_picker('Older transcript pages',[(str(i),f'Page {i+1} · {len(page)} characters',page[:150]) for i,page in enumerate(pages)],lambda row:self.show_inspector('Transcript page '+str(int(row[0])+1),pages[int(row[0])]))
            return
        if name=='/search':
            if tail:self.find_text(tail)
            else:self.open_search()
            return
        if name=='/doctor':await self.open_doctor();return
        if name=='/permissions' and self.controller.config.study is not None:self.write('Study mode is read-only. /study clear is required before changing permissions.');return
        if name=='/permissions':self.open_permissions();return
        if name=='/approvals':await self.open_inspector('approvals',tail or None);return
        if name in ('/approve','/deny'):
            parts=tail.split()
            if not parts:raise ValueError('Usage: /approve ID [once|session] or /deny ID')
            decision='deny' if name=='/deny' else (parts[1] if len(parts)>1 else 'once')
            if decision not in ('once','session','deny'):raise ValueError('Decision must be once, session or deny')
            result=await self.controller.resolve_approval(parts[0],decision);self.write(f"Approval {result['status']}: {parts[0]}");return
        if name=='/apply':await self.open_apply(tail or None);return
        if name=='/activity':self.show_inspector('Investigation timeline','\n'.join(self.timeline) or 'No committed investigation milestones yet.');return
        if name=='/dashboard':self.expanded=not self.expanded;self.app.invalidate();return
        if name=='/new':
            if self.controller.running:raise RuntimeError('Stop before starting a new conversation.')
            self.controller.close();self.controller.history=[];self.controller.last_investigation=None;self.controller._epoch+=1;self.session_id=None;self.view=DashboardState();self.usage={};self.lane=None;self.context_indicator=None;self.timeline=[];self.welcome();self.app.invalidate();return
        if name=='/editor':self.open_editor();return
        if name=='/queue':
            if tail=='clear':self.queue.clear();self.write('Queue cleared.')
            elif not tail:self.write('Queued messages: '+(' | '.join(self.queue) or 'none'))
            elif self.controller.running:self.enqueue(tail)
            else:self.write('❯ '+tail);self._run_task(tail)
            return
        if name=='/model' and not tail:await self.open_models();return
        if name=='/quit':await self.quit();return
        if name=='/stop':self.queue.clear();self.controller.request_stop();self.write('Stop requested. Queue cleared.');return
        if name=='/steer' and self.lane=='conversation' and self.controller.store and self.controller.store.meta('execution')!='unified':self.write('Conversation is a single request; queue a follow-up or stop and resend.');return
        aliases={'/protocol':'protocol','/experiments':'experiments'}
        if name in aliases:await self.open_inspector(aliases[name],tail or None);return
        if name.startswith('/') and name[1:] in INSPECT:
            from .cartridges import load_cartridge
            cartridge=load_cartridge(self.controller.config.cartridge)
            generic=INSPECT-{'findings','semantics','review_v8','properties'}
            if name[1:] not in generic and name[1:] not in cartridge.views and not (cartridge.has('security_review') and name[1:] in {'review_v8','properties'}):
                self.write('That view is available only when its specialist cartridge is selected.');return
            await self.open_inspector(name[1:],tail or None);return
        if name=='/study' and tail=='report':
            from .study import brief
            value=await self.controller.inspect_async('study');self.show_inspector('Pinned study report',brief(value));return
        if name=='/help':self.open_commands();return
        if name=='/export':self.write(str(await self.controller.export_async(Path(tail).expanduser())));return
        if name in ('/chat','/agent','/investigate','/audit'):
            if not tail:raise ValueError('Enter a message after '+name)
            if self.controller.running or self._live:self.enqueue(text);return
            self.write('❯ '+tail);self._run_task(tail,{'/chat':'conversation','/agent':'agent','/investigate':'rsa','/audit':'audit'}[name]);return
        if not name.startswith('/'):
            if self.controller.running or self._live:self.enqueue(text);return
            self.write('❯ '+text);self._run_task(text);return
        # The provider command accepts only a key variable name; never echo its fields.
        if name!='/provider':self.write('❯ '+text)
        if name=='/branch':result=self.controller.branch(tail)
        else:result=await command(self.controller,text)
        if isinstance(result,asyncio.Task):
            self.project_ok=self._project_ok(self.controller.root);self.start_monitor(result)
        else:
            self.write(result)
            if name in ('/model','/provider','/effort') and tail and not self.controller.running and self.controller.config.provider.model:self.spawn(self.save_profile(self.controller.config.provider))
    def enqueue(self,text):
        if len(self.queue)==self.queue.maxlen:raise ValueError('Message queue full; /queue clear to reset.')
        self.queue.append(text);self.write(f'Message queued ({len(self.queue)}). Use /steer TEXT to redirect the current investigation.');self.app.invalidate()
    async def watch(self,task):
        try:
            result=await task
            # Drain committed events before displaying the authoritative result. Streamed
            # text is displayed once; the persisted completion is the source of truth.
            await self.drain_events()
            self.controller.remember(result)
            if self.stream_started and result.answer.startswith(self.stream_text):self.transcript.append(result.answer[len(self.stream_text):]+'\n')
            else:self.write('AARSA · '+('Result' if self.lane not in ('conversation','unified') else 'Conversation')+'\n'+result.answer)
            stop_label={'budget_exhausted':'Local compute allowance reached','conversation_complete':'Complete','conversation_partial':'Partial response','generation_limit':'Generation limit reached','stagnation':'No further measured progress','orchestrator_accepted':'Orchestrator accepted a candidate','shell_complete':'Command completed'}.get(result.stop_reason,result.stop_reason.replace('_',' '))
            self.write(f'Session {result.session} · {stop_label} · {result.usage.get("calls",0)} calls')
            if (self.lane=='investigation' or result.diagnostics.get('audit_coverage')) and self.controller.store:
                details=await asyncio.to_thread(report_details,result,self.controller.store.path)
                if details:self.write(details)
            elif result.limitations:
                self.write('\n'.join(result.limitations))
            if result.diagnostics.get('web_sources'):
                self.write('Retrieved documents:\n'+'\n'.join('  '+x['url']+' · '+str(x.get('characters','?'))+' characters · '+x['id'] for x in result.diagnostics['web_sources']))
            failures=result.diagnostics.get('unresolved_tool_failures',result.diagnostics.get('tool_failures',[]))
            if failures:self.write('Unresolved tool errors:\n'+'\n'.join('  '+x['tool']+': '+x['error'] for x in failures[-4:]))
            if result.diagnostics.get('unresolved_tool_failures')==[] and result.diagnostics.get('tool_failures'):self.write('Earlier tool errors recovered; history retained.')
            if self.controller.store and self.controller.store.info()['status'] in ('paused','blocked'):
                self.write('Task '+self.controller.store.info()['status']+'. /continue extends local limits; /resume SESSION retries with remaining limits.')
            if result.selected and self.lane!='investigation' and self.controller.store:
                candidate=self.controller.store.candidate(result.selected)
                if candidate.changes:self.write('Changes saved in isolated checkout. /diff reviews them; /apply requires confirmation.')
            if result.stop_reason=='all_workers_failed':self.write('No worker completed useful work. Check the reported errors above; /providers test or /doctor may help.')
            if result.usage.get('calls',0)>0 and result.stop_reason not in ('all_workers_failed','budget_exhausted') and (self.view.provider_responded or result.stop_reason=='conversation_complete') and self.run_cfg:self.provider_connected=Profiles.id(self.run_cfg.provider)
        except asyncio.CancelledError:
            await self.drain_events();self.queue.clear();self.write('Interrupted. /sessions or /resume SESSION to continue. Partial output is not a completed answer.')
        except Exception as e:
            await self.drain_events();self.queue.clear();self.write('Run failed. '+self.error_message(e));self.write('Use /doctor, /provider or /workspace to correct settings, then retry.')
        finally:
            self._live=False;self.active_task=None;self.app.invalidate()
            if self.queue and not self.closing:self.spawn(self.submit(self.queue.popleft()))
    async def refresh(self):
        async with self._read_lock:
            c=self.controller
            if not c.store:return False
            path=c.store.path;epoch=c._epoch;first=path.name!=self.session_id;after=0 if first else self.view.last_seq
            batch,usage,info=await asyncio.to_thread(read_events,path,after,first)
            if c._epoch!=epoch or not c.store or c.store.path!=path:return False
            if first:
                if info is None:return False
                self.session_id=path.name;self.view=DashboardState();self.run_cfg=Config.model_validate(info['config']);self.usage={}
            deltas=[]; notes=[]
            for event in batch:
                k=event['kind'];d=event['data'];self.view.apply(event)
                if k=='conversation.started':
                    self.lane='conversation'
                    if self._live and self._chat_attempt_seen:
                        if deltas:self.write_delta(''.join(deltas));deltas.clear()
                        self.transcript.append('\n· Previous attempt ended; restarting response.\n');self.stream_started=False;self.stream_text=''
                    self._chat_attempt_seen=True
                if k=='conversation.delta' and self._live:deltas.append(d['text'])
                if k=='primary.segment' and self._live:
                    if deltas:self.write_delta(''.join(deltas));deltas.clear()
                    self.transcript.append('\n');self.stream_started=False;self.stream_text=''
                if k=='conversation.sources' and self._live:notes.append('Web sources (search snippets):\n'+d['text'])
                if self._live:
                    activity=None
                    if k=='generation.started':activity=f'◈ Generation {d.get("generation")} · {d.get("width")} workers · up to {d.get("parents")} parents each'
                    elif k=='worker.progress' and d.get('activity'):
                        import time
                        w=d.get('worker','');note=d['activity'];now=time.monotonic()
                        if self._last_activity.get(w)!=note and now-self._last_activity_at.get(w,0)>=.4:
                            self._last_activity[w]=note;self._last_activity_at[w]=now;activity=f'· {w}: {note}'
                    elif k=='tool.started':activity=f'  → {d.get("tool")} {d.get("detail", "")}'
                    elif k=='tool.finished' and (d.get('error') or d.get('preview') or d.get('exit_code') is not None):activity=f'  ← {d.get("tool")}: '+str(d.get('error') or ('exit '+str(d.get('exit_code')) if d.get('exit_code') is not None else 'observed'))+('\n'+d['preview'] if d.get('preview') else '')
                    elif k=='primary.activity':activity='· '+d.get('text','')
                    elif k=='provider.tool_fallback':activity=d.get('message','Using compatible tool protocol.')
                    elif k=='web.fetch.started':activity='Fetching '+d.get('url','')
                    elif k=='web.fetch.finished':activity='✓ Document retrieved · '+str(d.get('characters',0))+' characters'
                    elif k=='primary.handoff':
                        self.lane='investigation';activity=d.get('message','Delegating authorized research task.')+f' · width {d.get("width","?")} · total call ceiling {d.get("calls","?")} · concurrency {d.get("concurrency","?")}'
                    elif k=='primary.workspace_inherited':activity=f'✓ Restored isolated changes from linked session · {d.get("paths",0)} paths' 
                    elif k=='primary.inspect':
                        self.lane='investigation';activity=d['message']
                    elif k=='workspace.generated':activity=f'✓ Generated output excluded from replay: {", ".join(d.get("excluded_roots",[]))} · {d.get("artifacts",0)} pinned build-info files'+(' · '+ '; '.join(d.get('warnings',[])[:2]) if d.get('warnings') else '')
                    elif k=='study.pinned':activity=f'✓ Study pinned · {d.get("obligations",0)} obligations · {d.get("plan_id","")[:12]}'
                    elif k=='research.scope':activity=f'✓ Pinned source review scope · {d.get("files",0)} files · {d.get("excluded",0)} outside reporting scope'
                    elif k=='research.history_linked':activity=f'✓ Linked project history · {d.get("sessions",0)} sessions · {d.get("observations",0)} source records'
                    elif k=='research.completion_blocked':activity='! '+d.get('reason','Insufficient source observations')
                    elif k=='research.recorded':activity=f'· Research record [{d.get("kind")}] {d.get("title")} · {d.get("source_spans",0)} source spans (interpretation)'
                    elif k=='research.trace_checked':activity=f'· Local trace {"holds" if d.get("holds") else "violates"} · {d.get("title")} · {d.get("samples")} samples (not independent proof)'
                    elif k=='research.property_progress':activity=f'· Research ledger · {d.get("source_linked_properties",0)} source-linked properties · {d.get("properties_with_trace",0)} with recorded traces · {d.get("unobserved_properties",0)} without traces'
                    elif k=='research.coverage':activity=f'✓ Source observation coverage · {d.get("observed_lines",0)}/{d.get("total_lines",0)} lines · not a semantic audit certificate'
                    elif k=='research.indexed':activity=f'✓ Pinned source index · {d.get("files",0)} Solidity files · {d.get("symbols",0)} symbols · {d.get("references",0)} AST references'
                    elif k=='runtime.job':activity=f'· Job {str(d.get("id",""))[:8]} · {d.get("status","updated")} · /jobs for details'
                    elif k=='campaign.started':activity=f'→ {d.get("tool")} campaign {str(d.get("campaign",""))[:8]} started'
                    elif k=='campaign.finished':activity=f'← {d.get("tool")} campaign · {d.get("status","unknown")} (observation)'
                    elif k=='security.scale_observed':activity=f'← Local review · {d.get("outcome","unclassified")} · /semantics'
                    elif k=='security.audit.started':activity=f'◆ Security hunt · {d.get("profile","deep")} profile · N={d.get("population","?")} K={d.get("parents","?")} T={d.get("generations","?")}'
                    elif k=='security.protocol.updated':activity=f'◆ Protocol model · {d.get("fragment_kind","fragment")} · uncertainty {d.get("uncertainty","?")}'
                    elif k=='security.hypothesis.created':activity=f'◇ Hypothesis · {d.get("lane","unknown")} · {str(d.get("hypothesis",""))[:16]}'
                    elif k=='security.compute.allocated':activity=f'↳ Security compute · {d.get("primary",0)} primary · {d.get("reserve",0)} minority-reserve slots'
                    elif k=='security.experiment.observed':activity=f'← Security experiment · {d.get("outcome","unknown")} · {d.get("status","unknown")}'
                    elif k=='security.finding.promoted':activity=f'✓ Finding {d.get("status","reproduced")} · {d.get("lane","unknown")} · paired evidence'
                    elif k=='controller.escalation':activity=f'↳ Selective scaling · next width {d.get("next_width")} · {d.get("reason") or "unresolved work"}'
                    elif k=='worker.discoveries':activity='  '+str(d.get('worker'))+' · provisional observations: '+ '; '.join(str(x.get('claim','')) for x in d.get('claims',[])[:3])[:700]
                    elif k=='worker.finished':activity=f'{"✓" if d.get("status")=="complete" else "!"} {d.get("worker")} · {d.get("status")} · {d.get("hypotheses",0)} hypotheses'+(' · '+str(d['error']) if d.get('error') else '')
                    elif k=='verification.finished':activity=f'  Review {d.get("candidate")} · integrity {d.get("integrity_status","unknown")} · oracle {d.get("oracle_status","unknown")}'
                    elif k=='web.search.started':activity='Searching configured web service…'
                    elif k=='web.search.finished':activity=f'Web search · {d.get("results",0)} results'
                    elif k=='provider.wait':activity=f'Provider cooldown · {d.get("seconds")}s'
                    elif k=='approval.requested':
                        activity=f'! Approval required · {d.get("tool")} · {d.get("detail","")} · /approvals'
                        if not any(x[0]==d.get('approval') for x in self.pending_approvals):self.pending_approvals.append((d.get('approval'),d.get('tool','operation'),d.get('detail','')))
                    elif k in ('provider.retry','provider.throttled'):activity=f'Provider: {d.get("reason")} · retry delay {d.get("delay")}s'
                    elif k=='context.compacted':activity=f'Context compacted · {d.get("before","?")} → {d.get("after","?")} estimated tokens; originals retained.'
                    elif k=='controller.decision':activity=f'↳ Compute controller · {d.get("reason") or "continuing"} · next width {d.get("next_width")} · independently assessed progress {d.get("confirmed_progress",0)}'
                    elif k=='selection.started':activity=f'Comparing retained results · {d.get("candidates")} candidates'
                    elif k=='odsa.action':activity=f'◈ Orchestrator · {d.get("action")} · {d.get("direction", "")}'
                    if activity:
                        notes.append(activity)
                        if k in ('tool.started','tool.finished','primary.handoff','primary.workspace_inherited','provider.tool_fallback'):self.timeline.append(activity)
                if k=='model.started' and d.get('input_estimate') is not None and d.get('context'):self.context_indicator=(d['input_estimate'],d['context'])
                if k=='generation.committed':self.timeline.append(f'✓ Generation {d["generation"]} committed · {len(d.get("candidates",[]))} candidates')
                if k=='controller.decision':self.timeline.append(f'↳ Controller · {d.get("reason") or "continuing"} · next width {d.get("next_width","?")}')
                if k=='verification.finished':self.timeline.append(f'✓ Review · {d.get("candidate")} · integrity {d.get("integrity_status","unknown")} · oracle {d.get("oracle_status","unknown")}')
                if len(self.timeline)>500:self.timeline=self.timeline[-500:]
                if k=='workspace.snapshot' and self._live:notes.append(f'✓ Workspace snapshot · {d["files"]} files')
                if k=='generation.committed' and d['generation']>self.view.committed_generation and 'hypotheses' in d:
                    self.view.committed_generation=d['generation'];self.view.committed_hypotheses+=d['hypotheses'];self.view.committed_rejected+=d['rejected']
            if notes:self.write('\n'.join(notes))
            if deltas:self.write_delta(''.join(deltas))
            if usage is not None:self.usage=usage
            if self.pending_approvals and not self.modal:
                ident,tool,detail=self.pending_approvals.popleft();self.open_approval(ident,tool,detail)
            if batch or first:self.app.invalidate()
            return bool(batch)
    async def drain_events(self):
        while await self.refresh():await asyncio.sleep(0)
    async def poll(self):
        while not self.closing:
            if self._live or self.controller.running or (self.controller.store and self.controller.store.path.name!=self.session_id):await self.refresh()
            await asyncio.sleep(.05 if self._live else .25)
    async def quit(self):
        if self.closing:return
        self.closing=True;await self.controller.stop()
        if self.monitor and not self.monitor.done():await asyncio.gather(self.monitor,return_exceptions=True)
        if self.app.is_running:self.app.exit()
    async def run_async(self):
        self.poller=asyncio.create_task(self.poll())
        self.spawn(self.controller.discover_skills())
        self.spawn(self.index_files())
        async def restore_theme():
            path=self.controller.home/'ui.json'
            try:
                raw=await asyncio.to_thread(path.read_text);theme=json.loads(raw).get('theme','dark')
                if theme in THEMES:self.theme=theme;self.app.invalidate()
            except (OSError,ValueError):pass
        self.spawn(restore_theme())
        try:await self.app.run_async()
        finally:
            self.closing=True;self.poller.cancel();await asyncio.gather(self.poller,return_exceptions=True)
            await self.controller.stop()
            # Don't close the read DB while background UI jobs are still consuming it.
            current=asyncio.current_task(); await asyncio.gather(*(t for t in self.jobs if t is not current),return_exceptions=True)
            self.close_modal();self.controller.close()
    def run(self):asyncio.run(self.run_async())
