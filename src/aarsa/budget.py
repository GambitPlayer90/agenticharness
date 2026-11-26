from __future__ import annotations
import asyncio
import time
import uuid
import threading
from collections import deque
from .store import digest
from contextlib import asynccontextmanager
from .config import BudgetConfig, ProviderConfig
from .store import Store
from .tokens import estimator

class BudgetExhausted(RuntimeError):
    """Local limit, not a statement about the user's provider balance."""
    def __init__(self,message,*,reason="local_budget",role=None):
        super().__init__(message);self.reason=reason;self.role=role

# Rate-limit cooldowns survive sequential interactive tasks in the same process.
# Use a thread lock because the UI starts a new engine loop for each session.
_ENDPOINT_LOCK=threading.Lock()
_ENDPOINT_UNTIL={}
_ENDPOINT_NEXT={}
_ENDPOINT_HISTORY={}
_ENDPOINT_ACTIVE={}

def endpoint_identity(p):
    # Offline fixtures have no network endpoint and must not consume live quotas.
    return ('demo:'+p.model+'|')+p.base_url.rstrip('/') if p.kind=='demo' else p.base_url.rstrip('/')


def token_estimate(text: str) -> int:
    # Deliberately conservative for common byte-level tokenizers. Provider overhead,
    # proprietary tokenizers and hidden reasoning may differ; not a billing oracle.
    return len(text.encode("utf-8")) + 32

class Budget:
    def __init__(self, store: Store, config: BudgetConfig):
        self.store=store; self.config=config; self.start=time.monotonic()
        self._paused_at=None;self._paused_total=0.0;self._pause_count=0
        self.previous=float(store.meta("elapsed",0)); self.sem=asyncio.Semaphore(config.concurrency)
        from .capabilities import CapabilityRegistry
        self.registry=CapabilityRegistry(store.path.parent)
        self.endpoint_limits={};self.token_calibration=store.meta("token_calibration",{})
        self._capabilities={}
        self.protected_calls=0; self.protected_tokens=0; self.protected_dollars=0.0; self.protected_seconds=0.0
    def _elapsed(self):
        live=(self._paused_at or time.monotonic())-self.start-self._paused_total
        return max(0.,live)
    def remaining(self): return max(0.,self.config.seconds-self.previous-self._elapsed()-self.protected_seconds)
    def persist_time(self): self.store.set_meta("elapsed",self.previous+self._elapsed())
    def pause_clock(self):
        self._pause_count+=1
        if self._paused_at is None:self._paused_at=time.monotonic();self.store.event('budget.clock_paused',waiters=self._pause_count)
    def resume_clock(self):
        self._pause_count=max(0,self._pause_count-1)
        if self._paused_at is not None and self._pause_count==0:
            self._paused_total+=time.monotonic()-self._paused_at;self._paused_at=None;self.store.event('budget.clock_resumed')
    def protect_final(self, fraction, max_calls):
        self.protected_calls=min(max_calls,int(self.config.calls*fraction))
        self.protected_tokens=int(self.config.tokens*fraction)
        self.protected_dollars=(self.config.dollars or 0)*fraction
        self.protected_seconds=self.remaining()*fraction
        self.store.event("budget.protected",calls=self.protected_calls,tokens=self.protected_tokens,dollars=self.protected_dollars,seconds=self.protected_seconds)
    def release_final(self):
        self.protected_calls=0; self.protected_tokens=0; self.protected_dollars=0.0; self.protected_seconds=0.0
        self.store.event("budget.final_phase")
    def headroom(self):
        u=self.store.usage()
        return dict(calls=max(0,self.config.calls-self.protected_calls-u["calls"]), tokens=max(0,self.config.tokens-self.protected_tokens-u["tokens"]), dollars=None if self.config.dollars is None else max(0.,self.config.dollars-self.protected_dollars-u["estimated_dollars"]),seconds=self.remaining())
    def role_remaining(self,label):
        role=label.split('/',1)[0]
        cap=self.config.role_calls.get(role)
        if cap is None:return None
        count=self.store.db.execute("SELECT count(*) FROM charges WHERE label=? OR substr(label,1,?)=?",(role,len(role)+1,role+'/')).fetchone()[0]
        return max(0,cap-count)
    def _security_phase(self,label):
        try:cfg=self.store.info()['config']
        except (ValueError,KeyError,TypeError):return None
        # Phase portfolios are part of the V13 semantic scheduler.  Classic
        # benchmark/baseline policies retain the ordinary global budget so
        # controlled comparisons are not silently given different constraints.
        if cfg.get('cartridge')!='security' or cfg.get('policy',{}).get('kind')!='contextual_v9':return None
        parts=label.split('/')
        for worker in parts[1:]:
            phase=self.store.meta('security/worker_phase/'+worker)
            if phase:return phase
        role=parts[0]
        return 'validation' if role in ('review','compare','synthesis') else 'model' if role=='orchestrator' else 'exploration'
    def _phase_limits(self,phase):
        cfg=self.store.info()['config'];fraction=float(cfg.get('security',{}).get('phase_budget',{}).get(phase,0))
        return {'calls':max(1,int(self.config.calls*fraction)) if fraction else 0,
                'tokens':max(1,int(self.config.tokens*fraction)) if fraction else 0,
                'dollars':None if self.config.dollars is None else self.config.dollars*fraction}
    def phase_headroom(self,phase,*,leases=None):
        """Remaining hard phase allocation after active uncharged projections."""
        limit=self._phase_limits(phase);usage=self.store.meta('security/phase_usage',{}).get(phase,{'calls':0,'tokens':0,'cost':0.0})
        projected={'calls':0,'tokens':0,'dollars':0.0}
        for lease in (leases or {}).values():
            if lease.get('phase')!=phase:continue
            projected['calls']+=max(0,int(lease.get('calls',0)))
            projected['tokens']+=max(0,int(lease.get('tokens',0)))
            projected['dollars']+=max(0.,float(lease.get('dollars',0.)))
        return {'calls':max(0,limit['calls']-int(usage.get('calls',0))-projected['calls']),
            'tokens':max(0,limit['tokens']-int(usage.get('tokens',0))-projected['tokens']),
            'dollars':None if limit['dollars'] is None else max(0.,limit['dollars']-float(usage.get('cost',0.))-projected['dollars'])}
    def can_reserve_phase(self,phase,cost=None,*,leases=None):
        if phase is None:return True
        head=self.phase_headroom(phase,leases=leases)
        value=cost.model_dump() if hasattr(cost,'model_dump') else dict(cost or {})
        return (head['calls']>=int(value.get('calls',1)) and head['tokens']>=int(value.get('tokens',1))
            and (head['dollars'] is None or head['dollars']+1e-12>=float(value.get('dollars',0.))))
    def can_call(self,label=None):
        h=self.headroom(); r=self.role_remaining(label) if label else None
        return (r is None or r>0) and h["seconds"]>0 and h["calls"]>0 and h["tokens"]>0 and (h["dollars"] is None or h["dollars"]>0)
    def exhausted(self,reason,message,role=None):
        # Persist the precise boundary for the final answer and for continuation.
        detail={'reason':reason,'message':message,'role':role,'headroom':self.headroom()}
        self.store.set_meta('last_budget_stop',detail);self.store.event('budget.denied',**detail)
        return BudgetExhausted(message,reason=reason,role=role)
    def endpoint_key(self,p):return endpoint_identity(p)
    def calibration_key(self,p):return digest((self.endpoint_key(p)+'|'+p.kind+'|'+p.model).encode())
    def estimate(self,p):
        k=self.calibration_key(p)
        if k not in self._capabilities:self._capabilities[k]=self.registry.read(p)
        samples=self.token_calibration.get(k,self._capabilities[k].get('samples',[]))
        samples=[x for x in samples if isinstance(x,(int,float)) and 0<x<=10]
        # Opt-in estimate only. Start with conservative bytes until multiple
        # actual usage samples exist. Reserve a 30% margin above observed max.
        ratio=min(1.5,max(.18,max(samples)*1.30)) if len(samples)>=5 else None
        return estimator(p,ratio)
    def calibrate(self,p,prompt,input_tokens):
        if p.tokenizer!='calibrated' or not isinstance(input_tokens,int) or input_tokens<0:return
        key=self.calibration_key(p);ratio=input_tokens/max(1,len(prompt.encode('utf-8')))
        if not 0<ratio<=10:return
        previous=self.token_calibration.get(key,self.registry.read(p).get('samples',[]))
        self.token_calibration[key]=[*(previous[-31:]),ratio]
        self.registry.update(p,sample=ratio)
        self.store.set_meta('token_calibration',self.token_calibration)
    def endpoint(self,p):
        key=self.endpoint_key(p)
        if key not in self.endpoint_limits:
            self.endpoint_limits[key]={'sem':asyncio.Semaphore(p.concurrency_limit or self.config.concurrency),'history':deque(),'until':0.,'next':0.}
        return self.endpoint_limits[key]
    def backoff(self,p,seconds):
        state=self.endpoint(p);until=time.monotonic()+max(0.,seconds);state['until']=max(state['until'],until)
        with _ENDPOINT_LOCK:
            _ENDPOINT_UNTIL[self.endpoint_key(p)]=max(_ENDPOINT_UNTIL.get(self.endpoint_key(p),0.),until)
    @asynccontextmanager
    async def provider_slot(self,p,estimated_tokens=0):
        key=self.endpoint_key(p); acquired=False;announced=False
        if self.remaining()<=0:raise self.exhausted('time_limit','Local session time limit reached.')
        if p.tokens_per_minute and estimated_tokens>p.tokens_per_minute:
            raise self.exhausted('provider_token_rate','One request reservation exceeds the configured provider token-per-minute limit.')
        try:
            while True:
                now=time.monotonic()
                with _ENDPOINT_LOCK:
                    # One rolling history and active counter across all event loops
                    # in this process, including subsequent conversation turns.
                    history=_ENDPOINT_HISTORY.setdefault(key,deque())
                    while history and now-history[0][0]>=60:history.popleft()
                    delay=max(0.,_ENDPOINT_UNTIL.get(key,0.)-now,_ENDPOINT_NEXT.get(key,0.)-now)
                    if p.requests_per_minute and len(history)>=p.requests_per_minute:delay=max(delay,60-(now-history[len(history)-p.requests_per_minute][0]))
                    if p.tokens_per_minute:
                        tokens=sum(n for _,n in history)
                        for stamp,n in history:
                            if tokens+estimated_tokens<=p.tokens_per_minute:break
                            tokens-=n;delay=max(delay,60-(now-stamp))
                    active=_ENDPOINT_ACTIVE.get(key,0)
                    limit=min(self.config.concurrency,p.concurrency_limit or self.config.concurrency)
                    if active>=limit:delay=max(delay,.025)
                    if delay<=0:
                        _ENDPOINT_ACTIVE[key]=active+1;acquired=True
                        if self.config.min_request_interval:_ENDPOINT_NEXT[key]=now+self.config.min_request_interval
                        history.append((now,estimated_tokens));break
                if delay>=self.remaining():raise self.exhausted('provider_wait','Provider cooldown/rate limit exceeds the remaining local time allowance.')
                if delay>=1 and not announced:
                    announced=True;self.store.event('provider.wait',seconds=round(delay,2),reason='endpoint pacing, concurrency or retry cooldown')
                await asyncio.sleep(min(delay,self.remaining()))
            yield
        finally:
            if acquired:
                with _ENDPOINT_LOCK:_ENDPOINT_ACTIVE[key]=max(0,_ENDPOINT_ACTIVE.get(key,1)-1)
    def reserve(self, label, prompt, output, p: ProviderConfig):
        i=self.estimate(p)(prompt); o=output
        if p.context_window is not None and i+o>p.context_window: raise self.exhausted("context_limit","Local provider context window reservation denied; reduce input or output allowance.",label)
        cost=(i*(p.input_price_per_million or 0)+o*(p.output_price_per_million or 0))/1e6
        ident=uuid.uuid4().hex
        with self.store.transaction():
            u=self.store.usage();role=self.role_remaining(label);phase=self._security_phase(label)
            denial=None
            if self.remaining()<=0:denial=('time_limit','Local session time limit reached.')
            elif role is not None and role<=0:denial=('role_limit',f'Local {label.split("/",1)[0]} sub-budget reached; main investigation may continue.')
            elif u['calls']+1>self.config.calls-self.protected_calls:denial=('call_limit','Local model-call allowance reached (including reserved final phase).')
            elif u['tokens']+i+o>self.config.tokens-self.protected_tokens:denial=('token_limit','Local token reservation allowance reached (including reserved final phase).')
            elif self.config.dollars is not None and u['estimated_dollars']+cost>self.config.dollars-self.protected_dollars+1e-12:denial=('cost_limit','Local cost ceiling reached.')
            if not denial and phase:
                usage=self.store.meta('security/phase_usage',{});current=usage.get(phase,{'calls':0,'tokens':0,'cost':0.0});limit=self._phase_limits(phase)
                if current['calls']+1>limit['calls']:denial=('security_phase_limit',f'Security {phase} call allocation reached.')
                elif current['tokens']+i+o>limit['tokens']:denial=('security_phase_limit',f'Security {phase} token allocation reached.')
                elif limit['dollars'] is not None and current['cost']+cost>limit['dollars']+1e-12:denial=('security_phase_limit',f'Security {phase} cost allocation reached.')
            if not denial:
                self.store.db.execute("INSERT INTO charges VALUES(?,?,?,?,?,?,?)",(ident,label,i,o,cost,"reserved",1))
                if phase:
                    usage=self.store.meta('security/phase_usage',{});current=usage.setdefault(phase,{'calls':0,'tokens':0,'cost':0.0})
                    current.update(calls=current['calls']+1,tokens=current['tokens']+i+o,cost=current['cost']+cost)
                    self.store.set_meta('security/phase_usage',usage)
                    mapping=self.store.meta('security/charge_phase',{});mapping[ident]={'phase':phase,'input':i,'output':o,'cost':cost};self.store.set_meta('security/charge_phase',mapping)
                self.store.event("budget.reserved", label=label, id=ident, input=i, output=o)
        if denial:raise self.exhausted(denial[0],denial[1],label)
        return ident
    def settle(self,id,p,input_tokens,output_tokens):
        if input_tokens is None or output_tokens is None or not isinstance(input_tokens,int) or not isinstance(output_tokens,int) or input_tokens<0 or output_tokens<0: return
        i=max(0,int(input_tokens)); o=max(0,int(output_tokens)); cost=(i*(p.input_price_per_million or 0)+o*(p.output_price_per_million or 0))/1e6
        with self.store.transaction():
            self.store.db.execute("UPDATE charges SET input=?,output=?,cost=?,state='settled',estimated=0 WHERE id=? AND state='reserved'",(i,o,cost,id))
            mapping=self.store.meta('security/charge_phase',{});prior=mapping.get(id)
            if prior:
                usage=self.store.meta('security/phase_usage',{});current=usage.setdefault(prior['phase'],{'calls':0,'tokens':0,'cost':0.0})
                current['tokens']=max(0,current['tokens']-prior['input']-prior['output']+i+o)
                current['cost']=max(0.,current['cost']-prior['cost']+cost);self.store.set_meta('security/phase_usage',usage)
            self.store.event("budget.settled", id=id,input=i,output=o)
            u=self.store.usage()
            if u["tokens"]>self.config.tokens or (self.config.dollars is not None and u["estimated_dollars"]>self.config.dollars):
                self.store.event("budget.reported_overrun",id=id,usage=u)
    @asynccontextmanager
    async def slot(self):
        if self.remaining()<=0: raise self.exhausted("time_limit","Local session time limit reached.")
        try:
            async with asyncio.timeout(self.remaining()): await self.sem.acquire()
        except TimeoutError as e: raise self.exhausted("time_limit","Local deadline while waiting for a concurrency slot.") from e
        try: yield
        finally: self.sem.release(); self.persist_time()
