"""Non-blocking frontend bridge. The engine owns its asyncio loop and SQLite writer.

The terminal thread never executes snapshots, model calls, tools or candidate ranking.
Control is cooperative and thread-safe: stop requests are acknowledged only after
Engine.run has cancelled and joined its children. SQLite WAL provides read snapshots.
"""
from __future__ import annotations
import asyncio
import threading
from pathlib import Path
from .config import Config
from .engine import Engine, new_session, open_session
from .session import SessionController, inspect, branch_session, export_session
from .store import Store

class ThreadedSessionController(SessionController):
    def __init__(self, home, root, config, engine_factory=Engine):
        super().__init__(home,root,config)
        self.engine_factory=engine_factory
        self._lock=threading.Lock()
        self._stop=threading.Event()
        self._worker_loop=None
        self._worker_task=None
        self._worker_engine=None
        self._pending=[]
        self._epoch=0

    def _attach(self,epoch,path):
        if epoch!=self._epoch: return
        if self.store: self.store.close()
        self.store=Store(path,readonly=True)

    def _launch(self,text=None,session_id=None,branch=None,execution="investigation",run_config=None):
        if self.running: raise RuntimeError('a task is already running; steer or stop it first')
        if self.store: self.store.close(); self.store=None
        self._stop.clear(); self._epoch+=1; epoch=self._epoch
        self._pending=[]
        self._study_run = (run_config or self.config).study is not None
        ui_loop=asyncio.get_running_loop()
        # Snapshot the next-task config/history, not mutable UI objects.
        cfg=(run_config or self.config).model_copy(deep=True); root=self.root; history=list(self.history);last_investigation=self.last_investigation
        def worker():
            if branch:
                source=open_session(self.home,branch[0]); store=None
                try: store=branch_session(self.home,source,branch[1],cfg)
                finally: source.close()
            else: store=open_session(self.home,session_id) if session_id else new_session(self.home,text,cfg,root,history,execution=execution,last_investigation=last_investigation)
            try:
                if cfg.offline and not Config.model_validate(store.info()['config']).offline:
                    raise ValueError('Offline demo cannot execute a non-offline saved session.')
                ui_loop.call_soon_threadsafe(self._attach,epoch,store.path)
                async def run():
                    engine=self.engine_factory(store)
                    with self._lock:
                        self._worker_loop=asyncio.get_running_loop()
                        self._worker_task=asyncio.current_task()
                        self._worker_engine=engine
                        pending,self._pending=self._pending,[]
                    try:
                        if self._stop.is_set():
                            if store.info()['status']!='complete':
                                store.status('interrupted'); store.event('session.interrupted',reason='stopped before engine startup')
                            raise asyncio.CancelledError
                        for instruction in pending: engine.steer(instruction)
                        return await engine.run()
                    finally:
                        with self._lock: self._worker_loop=self._worker_task=self._worker_engine=None
                return asyncio.run(run())
            finally: store.close()
        async def wait():
            future=asyncio.create_task(asyncio.to_thread(worker))
            try: return await asyncio.shield(future)
            except asyncio.CancelledError:
                self.request_stop()
                # Do not acknowledge cancellation until the writer/children are joined.
                try: await asyncio.shield(future)
                except (asyncio.CancelledError,Exception): pass
                raise
        self.task=asyncio.create_task(wait()); return self.task

    def start(self,text,*,execution="investigation",run_config=None):
        cfg=run_config or self.config;cfg.validate_runtime()
        if execution in ("investigation","shell","primary"):
            from .workspace import check_project
            check_project(self.root)
        return self._launch(text=text,execution=execution,run_config=cfg)

    async def open_previous(self,id):
        if self.running:raise RuntimeError('Stop active task before opening a session')
        from .ui_state import session_view
        info,history,lane=await asyncio.to_thread(session_view,self.home,id)
        self._epoch+=1;self._attach(self._epoch,self.home/id)
        self.history=list(history);self.last_investigation=self.store.meta('last_investigation')
        if info.get('result'):
            from .schema import Result
            self.remember(Result.model_validate(info['result']))
        # Keep the current provider and permissions; opening history must not elevate permissions.
        self.root=Path(info['root']);return info,history,lane


    def resume(self,id):
        if self.running: raise RuntimeError('stop active task first')
        s=open_session(self.home,id)
        try:
            info=s.info(); current=self.config.provider; self.root=Path(info['root']); pinned_cfg=Config.model_validate(info['config']); self.history=s.meta('history',[]);self.last_investigation=s.meta('last_investigation')
            import os
            pinned=pinned_cfg.provider
            if not os.getenv(pinned.key_env) and (current.kind,current.base_url,current.model)==(pinned.kind,pinned.base_url,pinned.model) and os.getenv(current.key_env):os.environ[pinned.key_env]=os.environ[current.key_env]
        finally:s.close()
        return self._launch(session_id=id)

    async def continue_run(self,id,extra_calls,extra_tokens,extra_seconds):
        """Extend the exact pinned investigation. Never reset usage or snapshot."""
        if self.running:raise RuntimeError('Stop active task first.')
        if extra_calls<=0 or extra_tokens<=0 or extra_seconds<=0:raise ValueError('Additional calls, tokens and seconds must be positive.')
        current=self.config.provider
        def prepare():
            s=open_session(self.home,id)
            try:
                with s.lock():
                    info=s.info()
                    if self.config.offline and not info['config'].get('offline'):raise ValueError('Offline demo cannot continue a non-offline session.')
                    lane=s.meta('execution','investigation')
                    if lane not in ('investigation','unified'):raise ValueError('Only primary tasks and investigations support continuation.')
                    if lane=='unified' and info['status']=='complete' and (info.get('result') or {}).get('stop_reason')=='conversation_complete':raise ValueError('Task already completed; send a new message instead.')
                    if info['status']=='initialization_failed':raise ValueError('Failed workspace initialization cannot be resumed.')
                    cfg=Config.model_validate(info['config']);data=cfg.model_dump();b=data['budget']
                    # Only increase limits explicitly authorized by the human.
                    b['calls']+=extra_calls;b['tokens']+=extra_tokens;b['seconds']+=extra_seconds
                    # Extend capped auxiliary roles proportionally; retain hard global budget.
                    for role,cap in list(b['role_calls'].items()):
                        if cap:b['role_calls'][role]=cap+max(1,int(extra_calls*cap/max(1,info['config']['budget']['calls'])))
                    state=info['checkpoint'];g=state['generation']
                    if lane=='investigation':data['rsa']['generations']=min(64,max(data['rsa']['generations'],g+2))
                    cfg=Config.model_validate(data);cfg.validate_runtime()
                    if (current.kind,current.base_url,current.model)==(cfg.provider.kind,cfg.provider.base_url,cfg.provider.model):
                        import os
                        if os.getenv(current.key_env):os.environ[cfg.provider.key_env]=os.environ[current.key_env]
                    # A continuation must not reopen permissions granted by a different current configuration.
                    if (cfg.tools.execution!=self.config.tools.execution or cfg.tools.approval_mode!=self.config.tools.approval_mode or not set(cfg.tools.allowed_commands)<=set(self.config.tools.allowed_commands) or not set(cfg.tools.tool_dirs)<=set(self.config.tools.tool_dirs) or (cfg.tools.allow_edits and not self.config.tools.allow_edits) or not set(cfg.tools.enabled_cartridge_tools)<=set(self.config.tools.enabled_cartridge_tools) or (cfg.tools.web_enabled and not self.config.tools.web_enabled) or (cfg.tools.web_fetch_enabled and not self.config.tools.web_fetch_enabled) or (cfg.tools.web_search_provider!='disabled' and (cfg.tools.web_search_provider,cfg.tools.web_search_url)!=(self.config.tools.web_search_provider,self.config.tools.web_search_url))):
                        raise ValueError('Saved session permissions differ. Restore the authorized permissions before continuing.')
                    state['stop_reason']=None;state['stale']=0
                    with s.transaction():
                        if lane=='unified':
                            ext=s.meta('primary_extension',{})
                            for key,value in [('calls',extra_calls),('tokens',extra_tokens),('seconds',extra_seconds)]:ext[key]=ext.get(key,0)+value
                            s.set_meta('primary_extension',ext)
                        s.db.execute('UPDATE session SET config=?, checkpoint=?, status=?',( __import__('json').dumps(data),__import__('json').dumps(state),'interrupted'))
                        s.set_meta('last_budget_stop',{});s.event('budget.extended',calls=extra_calls,tokens=extra_tokens,seconds=extra_seconds)
                    return info,s.meta('history',[]),s.meta('last_investigation')
            finally:s.close()
        info,history,last=await asyncio.to_thread(prepare)
        self.root=Path(info['root']);self.history=history;self.last_investigation=last
        return self._launch(session_id=id)

    def branch(self,instruction):
        if not instruction.strip(): raise ValueError("branch instruction required")
        if not self.store: raise RuntimeError('no session to branch')
        return self._launch(branch=(self.store.path.name,instruction))

    def steer(self,text):
        if not self.running: raise RuntimeError('no active investigation')
        if self._stop.is_set(): raise RuntimeError('run is stopping')
        if getattr(self,"_study_run",False) or (self.store and self.store.meta("study/pinned") is not None):
            raise ValueError("Pinned studies cannot be steered; start a new plan.")
        text=text.strip()
        if not text: return
        with self._lock:
            if self._worker_loop and self._worker_engine:
                self._worker_loop.call_soon_threadsafe(self._worker_engine.steer,text)
            else: self._pending.append(text)

    def request_stop(self):
        if self._stop.is_set(): return
        if not self.running: return
        self._stop.set()
        with self._lock:
            if self._worker_loop and self._worker_task:
                self._worker_loop.call_soon_threadsafe(self._worker_task.cancel)

    async def stop(self):
        if self.running:
            self.request_stop()
            try: await asyncio.shield(self.task)
            except asyncio.CancelledError: pass
            except Exception: pass # task monitor reports actual failure

    async def inspect_async(self,kind,identifier=None):
        if not self.store: return 'No active or completed session.'
        path=self.store.path
        prior=(self.last_investigation or {}).get('session');root=self.root.resolve()
        def read():
            s=Store(path,readonly=True)
            try:
                # A normal chat creates a lightweight new turn. It must not hide
                # the last authorized project's research ledger from the human.
                if kind in ('properties','protocol','hypotheses','experiments','findings','semantics','research','coverage','jobs','archive','compute') and s.meta('baseline') is None:
                    from .project_memory import SESSION_ID
                    if isinstance(prior,str) and SESSION_ID.fullmatch(prior):
                        previous=self.home/prior
                        if not previous.is_symlink() and (previous/'session.sqlite').is_file() and not (previous/'session.sqlite').is_symlink():
                            old=Store(previous,readonly=True)
                            try:
                                if Path(old.info()['root']).resolve()==root:return inspect(old,kind,identifier)
                            finally:old.close()
                if kind=='events':
                    # UI inspector is bounded. Full history is available by headless CLI/export.
                    latest=s.db.execute('SELECT coalesce(max(seq),0) FROM events').fetchone()[0]
                    return s.events(max(0,latest-500),limit=500)
                return inspect(s,kind,identifier)
            finally: s.close()
        return await asyncio.to_thread(read)

    async def resolve_approval(self,ident,decision):
        if not self.store:raise RuntimeError('no active session')
        from .approvals import resolve_path
        return await asyncio.to_thread(resolve_path,self.store.path,ident,decision)

    async def export_async(self,path):
        if self.running: raise RuntimeError('stop before exporting')
        if not self.store: raise RuntimeError("no session to export")
        session_path=self.store.path
        def export():
            s=Store(session_path,readonly=True)
            try:return export_session(s,path)
            finally:s.close()
        return await asyncio.to_thread(export)
