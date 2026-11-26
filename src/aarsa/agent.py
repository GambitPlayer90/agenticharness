from __future__ import annotations
import asyncio
import json
import shutil
import tempfile
import uuid
from pathlib import Path
from .budget import Budget, BudgetExhausted, token_estimate
from .config import Config
from .context import SYSTEM, compile_prompt, parse_object, parent_packet, compact_parent, RequiredContextError
from .schema import Action, Candidate, Turn
from .providers import call, TransientProviderError, ContextLimitError
from .tools import ToolRunner
from .cartridges import tool_enabled, shared_tools
from .store import dumps
from .tokens import estimator, context_limits

class Agent:
    def __init__(self,store,workspace,budget:Budget,config:Config,provider,scout_provider,cartridge):
        self.store=store; self.workspace=workspace; self.budget=budget; self.config=config; self.provider=provider; self.scout_provider=scout_provider; self.cartridge=cartridge
        from .skills import instruction_packets
        self.skills=instruction_packets(store, paged=config.context.skill_loading=="paged")
        self.fallbacks=[]
    def _save_raw(self,id,kind,text):
        # Full public responses and prompts are preserved for replay/debugging. No private reasoning requested.
        sha=self.store.put(text.encode()); self.store.event("trajectory.artifact", worker=id,kind=kind,artifact=sha); return sha
    async def infer(self,id,label,provider,base,observations,system=SYSTEM,plan=None):
        # Only explicitly configured providers may receive this task's data.
        # Fall back on transient transport/rate-limit exhaustion, never on bad
        # credentials or validation errors. Each request consumes the same ledger.
        route=[provider]+[p for p in self.fallbacks if p is not provider] if label=='worker' else [provider]
        for index,p in enumerate(route):
            initial,maximum=context_limits(self.config,p.config)
            if plan:
                # Mandatory skill instructions outrank an exploratory plan cap.
                cap=plan.context_tokens
                if base.get('user_enabled_skills'):
                    cap=max(cap,self.budget.estimate(p.config)(system+dumps(base))+2048)
                maximum=min(maximum,cap);initial=min(initial,maximum)
            if label=='scout':initial=min(initial,4000);maximum=min(maximum,8000)
            if label=='worker' and getattr(self.config,'interactive',None):
                learned=self.store.meta('context_limit/'+self.budget.calibration_key(p.config)) or self.budget.registry.hint(p.config)
                if isinstance(learned,int):initial=min(initial,learned,maximum)
            estimate=self.budget.estimate(p.config)
            prompt,context=compile_prompt(base,observations,initial,maximum,system,estimate=estimate)
            self._save_raw(id,"request",dumps({"system":system,"prompt":prompt})); self.store.event("model.started",worker=id,label=label,model=p.config.model,context=context,input_estimate=estimate(system+prompt))
            def rebuild(old):
                # Reduce the actual previous input, not merely the configured max.
                smaller=max(2048,min(maximum//2,int(estimate(system+'\n'+old)*.55)))
                try:new,_=compile_prompt(base,observations,smaller,smaller,system,estimate=estimate)
                except ValueError:return old
                if estimate(new)<estimate(old):
                    self.store.set_meta('context_limit/'+self.budget.calibration_key(p.config),smaller)
                    self._save_raw(id,'request.compacted',dumps({'system':system,'prompt':new}))
                    self.store.event('model.started',worker=id,label=label,model=p.config.model,context=smaller,input_estimate=estimate(system+new))
                return new
            try:completion=await call(p,self.budget,label+"/"+id if label in ("worker", "scout") and self.config.policy.kind!="classic" else label,system,prompt,plan.output_tokens if plan else None,rebuild=rebuild)
            except TransientProviderError:
                if index+1>=len(route) or not self.budget.can_call(label):raise
                self.store.event('provider.fallback',worker=id,from_model=p.config.model,to_model=route[index+1].config.model);continue
            self._save_raw(id,"response",completion.text);self.store.event("model.completed",worker=id,label=label,model=p.config.model,truncated=completion.truncated)
            if completion.truncated:raise ValueError("provider output truncated; retry with a concise structured packet")
            return parse_object(completion.text)
        raise RuntimeError('provider routing exhausted')
    async def scout(self,runner:ToolRunner,a:Action):
        if not self.config.scouts: return [{"error":"scout engine disabled; use literal search/read directly"}]
        if not self.budget.can_call("scout"):return [{"error":"scout call allowance reached; use direct search/read and finish with available evidence"}]
        query=a.args.get("query",""); difficulty=min(2,max(0,int(a.args.get("difficulty",0))))
        if not isinstance(query,str) or not query or len(query)>4000: return [{"error":"invalid scout query"}]
        self.store.event("scout.routed",worker=runner.worker,difficulty=difficulty,query=query)
        if difficulty==0:
            literal=await runner.action(Action(name="search",args={"query":query,"path":a.args.get("path","."),"limit":100,"case_sensitive":False}))
            if "artifact" not in literal or self.store.get(literal["artifact"]) or not self.budget.can_call(): return [literal]
            difficulty=1; self.store.event("scout.escalated",worker=runner.worker,reason="no literal matches",difficulty=1)
        async def one(index):
            id=runner.worker+f"/scout-{uuid.uuid4().hex[:8]}"; r=ToolRunner(self.store,self.workspace,runner.root,id,self.budget,read_only=True,domain_tools=self.cartridge.tools)
            obs=[]; answer=""
            try:
                for _ in range(3):
                    if not self.budget.can_call("scout"):break
                    base=dict(role="scout",task=query,domain=self.cartridge.name,worker=id,restriction="Read-only scout. Use list/read/search/artifact/skill_list/skill_read only; provide exact relevant evidence IDs and caveats.")
                    turn=Turn.model_validate(await self.infer(id,"scout",self.scout_provider,base,obs))
                    answer=turn.answer
                    if not turn.actions: break
                    for action in turn.actions[:self.config.context.max_actions]:
                        if action.name not in ("list","read","search","artifact","skill_list","skill_read"): obs.append({"error":"scout is read-only"}); continue
                        record=await r.action(action); obs.append(r.preview(record,self.config.context.result_chars))
            except BudgetExhausted: pass
            except Exception as e: self.store.event("scout.failed",worker=id,error=type(e).__name__)
            # The answer is untrusted interpretation; raw observed evidence is carried separately.
            runner.allowed.update(r.allowed)
            summary=runner.observe("scout_summary",query,answer.encode(),scout=id)
            return [summary,*[dict(id=e.id,artifact=e.artifact,source=e.source,kind=e.kind,meta=e.meta) for e in (self.store.evidence(x) for x in sorted(r.allowed))]]
        results=await asyncio.gather(*(one(i) for i in range(1 if difficulty==1 else 3)))
        return [x for group in results for x in group]
    async def rollout(self,task,gen,slot,parents,archive,blind,history,steering,reviews,focus=None,plan=None,worker_provider=None,worker_id=None):
        provider=worker_provider or self.provider
        turn_limit=plan.turns if plan else self.config.context.max_turns
        action_limit=plan.actions if plan else self.config.context.max_actions
        id=worker_id or f"g{gen:03d}-w{slot:03d}-{uuid.uuid4().hex[:8]}"; candidate=Candidate(id=id,generation=gen,slot=slot,parents=[p.id for p in parents],blind=blind,focus=focus)
        self.store.event("worker.started",worker=id,generation=gen,slot=slot,parents=candidate.parents,blind=blind,focus=focus,model=provider.config.model,plan=plan.packet() if plan else None)
        root=Path(tempfile.mkdtemp(prefix=id+"-",dir=self.store.path))/"checkout"
        runner=None
        try:
            self.workspace.checkout(root)
            inherited=[]; change_ids=[]; packets=[]; archive_packets=[]
            if blind:parents=[];archive=[];candidate.parents=[]
            # Blind worker gets neither parent state, archive, review feedback nor other workers' evidence.
            for p in parents:
                inherited.extend(p.evidence)
                if p.changes: change_ids.append(p.changes)
            runner=ToolRunner(self.store,self.workspace,root,id,self.budget,inherited,change_ids,domain_tools=self.cartridge.tools,project_history=not blind and self.cartridge.name=="security")
            for p in parents:
                packet=parent_packet(p)
                if p.id in reviews and self.config.mode not in ("rsa","sequential","best_of","direct"):
                    from .evolution import disposition
                    packet["verification_state"]=disposition(p,reviews[p.id]);packet["review"]=reviews[p.id].model_dump()
                e=runner.observe("parent_packet",p.id,dumps(packet).encode()); packet["packet_evidence"]=e["id"]; packets.append(compact_parent(packet,focus or task) if self.config.rsa.adaptive else packet)
            for p in archive:
                packet={"id":p.id,"hypotheses":[h.model_dump() for h in p.hypotheses],"open_questions":p.open_questions,"rejected":p.rejected,"evidence":p.evidence}
                runner.allowed.update(p.evidence)
                e=runner.observe("archive_packet",p.id,dumps(packet).encode()); archive_packets.append({"id":p.id,"packet_evidence":e["id"],"hypotheses":[h.claim for h in p.hypotheses if h.status!="refuted"][:6]})
            # A task-specific direction encourages diversity without imposing fixed specialist roles.
            directions=["Find the strongest direct solution.","Examine assumptions and counterexamples.","Look for a qualitatively different approach.","Trace interacting components and dependencies.","Prefer small discriminating experiments.","Inspect boundary conditions and unusual states."]
            history_packet=None
            # Blind workers receive the original objective but not earlier assistant
            # conclusions. Explicit user instructions remain available.
            if blind:history=[x for x in history if x.get('role')=='user']
            if history:
                history_packet=runner.observe("conversation_packet",id,dumps(history).encode())["id"]
            brief_history=[{"role":x.get("role","unknown"),"content":str(x.get("content",""))[:2000]} for x in history[-8:]]
            enabled_domain_tools=[t for t in (*self.cartridge.tools,*shared_tools(self.config.tools)) if tool_enabled(t,self.config.tools)]
            base=dict(role="worker",task=task,domain=self.cartridge.name,guidance=self.cartridge.guidance,worker=id,generation=gen,blind=blind,parents=packets,archive=archive_packets,conversation=brief_history,conversation_packet=history_packet,steering=[],direction=("Investigate this unresolved target, test alternatives rather than assuming it is true: "+focus) if focus else directions[slot%len(directions)] if self.config.rsa.diversity else "Solve the task independently; recombine the supplied parents when present.",permissions=self.config.tools.model_dump(exclude={"ignore"}),domain_tools=[{"name":t.name,"description":t.description} for t in enabled_domain_tools])
            native_schemas={t.name:t.parameters_schema for t in enabled_domain_tools if t.parameters_schema}
            # The exact schemas are pageable rather than inlined.  On very
            # small provider envelopes even the pointer can crowd out the task
            # and mandatory safety guidance; ToolHub still validates strictly.
            if native_schemas and self.config.context.max_tokens>=32000:
                schema_packet=runner.observe('domain_tool_schema','strict native tool schemas',dumps(native_schemas).encode())
                base['domain_tool_schema_packet']={'evidence':schema_packet['id'],'tools':sorted(native_schemas),
                    'instruction':'Retrieve this artifact before constructing a native domain-tool call; every object is strict and requires every declared key.'}
            if self.config.study is not None:
                # The identical human-authored plan is available to every worker,
                # including blind controls, without importing sibling conclusions.
                pinned = self.store.meta('study/pinned')
                if not pinned:
                    raise ValueError('missing pinned study plan')
                packet = runner.observe('study_plan', pinned['plan_id'], dumps(pinned).encode())
                base['study_plan'] = {'id': pinned['plan_id'], 'evidence': packet['id'],
                    'title': pinned['title'], 'obligation_count': len(pinned['obligations']),
                    'instruction': 'Retrieve the user-authored study plan with artifact. Review the designated specification and implementation anchors; record exact observations and unresolved controls. Do not treat the plan as proof.'}
            if not blind and self.config.rsa.archive:
                from .population import similarity
                memory=self.store.meta("discovery_memory",{})
                # Keep compact, claim-level pointers. They are advisory context;
                # only explicitly inherited evidence can be retrieved.
                query=focus or task
                base["discovery_memory"]={k:sorted(v,key=lambda d:similarity(d['claim'],query),reverse=True)[:4] for k,v in memory.items()}
                for entries in base["discovery_memory"].values():
                    for entry in entries:
                        # Historical/negative records are available as counterevidence, not as parent patches.
                        runner.allowed.update(entry['evidence']+entry['counterevidence'])
            if self.cartridge.name=='security' and not blind and (parents or archive):
                from .property_lab import parent_fragments
                base['research_fragments']=parent_fragments(self.store,[*parents,*archive],focus or task)
                base['research_fragment_policy']='Pointers to complementary, model-proposed records; retrieve exact records and source with artifact. Recheck compatibility and conditions. Preserve minority observations; these are not verified claims.'
            if runner.project_history:
                catalog=self.store.meta('project_memory',{})
                if catalog.get('origins'):
                    base['project_history']={'sessions':len(catalog['origins']),'observations':len(catalog['records']),'claims':len(catalog['claims']),'research_records':len(catalog.get('research_records',[])),'instruction':'Use research_query(op=history, historical_claims or historical_records) to find historical IDs. artifact(id) retrieves an authorized prior source excerpt as historical data only; re-read current source for verification.'}
            if self.skills:base["user_enabled_skills"]=self.skills
            observations=[]; intervened=False; turn_state=None; last_state=None
            from .coverage import broad_audit,coverage
            audit=broad_audit(self.config,task)
            if audit:
                base['completion_policy']='For an authorized local source review, establish the selected scope, inspect exact current source, and keep assumptions, observations and unresolved questions separate. Use research_query(op=scope or coverage) to inspect progress. Do not claim that a file read is semantic coverage or that no reported findings means safety. A source-free answer is incomplete. For broad reviews, preserve source-linked protocol properties and test/validation gaps in the research ledger. Use record_schema and property_progress. Do not manufacture records for irrelevant categories.'
                scope=self.store.meta('audit_scope') or {}
                base['audit_scope']={'source_files':len(scope.get('paths',[])),'selectors':scope.get('selectors',[])[:16],'instruction':'Scope is a reporting filter only; exact scope is retrievable with research_query(op=scope).'} 
            if plan:base["allocation"]=plan.packet()
            if self.config.rsa.progressive:
                base["compute_policy"]="Begin with your own investigation. If additional independent reasoning would materially help, return scale_request with a specific unresolved question and why another approach could help. Do not request more compute merely because it is available. The controller decides and may stop. Report remaining uncertainty honestly."

            for turn_index in range(turn_limit):
                base["turn"]=turn_index+1
                base["steering"]=steering()[-8:] if callable(steering) else steering[-8:]
                try: turn=Turn.model_validate(await self.infer(id,"worker",provider,base,observations,plan=plan))
                except RequiredContextError as e:
                    candidate.error=str(e);self.store.event('context.required_too_large',worker=id,detail=str(e));break
                except (ValueError,TypeError) as e:
                    observations.append({"error":"Invalid response schema. Return valid JSON matching the specified schema."}); self.store.event("worker.invalid_response",worker=id,error=type(e).__name__,detail=str(e)[:300]); continue
                turn_state=turn
                candidate.scale_request=turn.scale_request
                # Activity and a completed answer are distinct. If the next
                # inference is denied, do not present a tool request as a result.
                if turn.done and not turn.actions:
                    candidate.answer=turn.answer or candidate.answer
                elif turn.answer:
                    candidate.last_activity=turn.answer[:1000]
                from .evolution import merge_hypotheses
                candidate.hypotheses=merge_hypotheses(candidate.hypotheses,turn.hypotheses,runner.allowed)
                runner.claims=candidate.hypotheses
                candidate.open_questions=turn.open_questions; candidate.rejected=list(dict.fromkeys(candidate.rejected+turn.rejected))
                for h in candidate.hypotheses:
                    h.evidence=[x for x in dict.fromkeys(h.evidence) if x in runner.allowed]; h.counterevidence=[x for x in dict.fromkeys(h.counterevidence) if x in runner.allowed]
                    if h.status=="supported" and not h.evidence: h.status="open"
                    if h.status=="refuted" and not h.counterevidence: h.status="open"
                candidate.evidence=sorted(runner.allowed)
                self.store.event("worker.progress", worker=id, turn=turn_index+1,
                                 activity=candidate.last_activity[:400] if turn.actions else '',
                                 hypotheses=len(candidate.hypotheses),
                                 rejected=len(set(candidate.rejected) | {h.claim for h in candidate.hypotheses if h.status=="refuted"}))
                if turn.actions:
                    for action in turn.actions[:action_limit]:
                        if action.name=="scout":
                            try: results=await self.scout(runner,action)
                            except (ValueError,TypeError) as e: results=[{"error":"invalid scout arguments"}]
                        else: results=[await runner.action(action)]
                        observations.extend(runner.preview(x,self.config.context.result_chars) for x in results)
                    candidate.evidence=sorted(runner.allowed)
                    # Give the worker a compact, retrievable observation index.
                    # Avoid repeatedly serializing full output into its prompt.
                    if len(observations)>8:
                        index_data=[{k:v for k,v in x.items() if k in ('id','artifact','source','kind','error','offset','total_bytes')} for x in observations]
                        base['observation_index']=runner.observe('observation_index',id,dumps(index_data).encode())['id']
                    # Store latest partial state as a retrievable packet, without growing text each turn.
                    state=runner.observe("investigation_state",id,dumps(parent_packet(candidate)).encode())
                    base["previous_state"]={"packet_evidence":state["id"],"hypotheses":[h.claim for h in candidate.hypotheses][:8],"open_questions":candidate.open_questions[:8]}
                    continue
                if turn.done:
                    if audit and not coverage(self.store,self.workspace.baseline(),runner.allowed)['valid_source_reads']:
                        candidate.answer='';candidate.status='partial';candidate.error='Audit incomplete: no nonempty pinned source observations.'
                        self.store.event('research.completion_blocked',worker=id,reason=candidate.error)
                        if turn_index+1<turn_limit and self.budget.can_call('worker'):
                            observations.append({'error':candidate.error+' Use list/read or research_query to locate and inspect source, then report the remaining limits.'})
                            continue
                        break
                    if audit and candidate.error=='Audit incomplete: no nonempty pinned source observations.':candidate.error=None
                    needs_challenge=bool(candidate.open_questions or any(h.status=="open" or h.assumptions for h in candidate.hypotheses))
                    if self.config.interventions and needs_challenge and not intervened and turn_index+1<turn_limit and self.budget.can_call('worker'):
                        intervened=True; candidate.status="complete"; e=runner.observe("intervention_checkpoint",id,dumps(parent_packet(candidate)).encode())
                        base["intervention"]={"mode":"checkpoint_refinement","instruction":"Re-examine the strongest assumption and propose a discriminating observation. Preserve valid earlier work; do not change a conclusion merely to disagree.","packet_evidence":e["id"]}; self.store.event("intervention.triggered",worker=id,mode="checkpoint_refinement"); continue
                    candidate.status="complete"; break
                observations.append({"error":"No action requested and done is false. Continue with a useful action or return final state."})
            await runner.runtime.close()
            candidate.evidence=sorted(runner.allowed)
            if turn_state is None: candidate.status="failed"; candidate.error=candidate.error or "no valid response"
            candidate.changes=self.workspace.changes(root)
        except BudgetExhausted as e:
            candidate.error=str(e); candidate.status="complete" if candidate.status=="complete" and candidate.answer else "partial" if candidate.answer or candidate.evidence or candidate.hypotheses else "failed"
            if root.exists(): candidate.changes=self.workspace.changes(root)
        except asyncio.CancelledError: self.store.event("worker.cancelled",worker=id); raise
        except Exception as e:
            candidate.error=f"{type(e).__name__}: {str(e)[:300]}"; candidate.status="complete" if candidate.status=="complete" and candidate.answer else "partial" if candidate.answer or candidate.evidence or candidate.hypotheses else "failed"
        finally:
            if runner is not None:
                await runner.runtime.close()
                candidate.evidence=sorted(runner.allowed)
                if root.exists():candidate.changes=self.workspace.changes(root)
            shutil.rmtree(root.parent,ignore_errors=True)
        from .evolution import inheritance_record
        candidate.inheritance=inheritance_record(candidate,parents)
        self.store.save_candidate(candidate)
        if candidate.hypotheses:
            self.store.event('worker.discoveries',worker=id,claims=[{'claim':h.claim[:450],'state':h.status,'evidence':h.evidence[:3]} for h in candidate.hypotheses[:5]])
        self.store.event("worker.finished",worker=id,generation=gen,status=candidate.status,parents=candidate.parents,blind=blind,error=candidate.error,hypotheses=len(candidate.hypotheses),rejected=len(set(candidate.rejected) | {h.claim for h in candidate.hypotheses if h.status=="refuted"}),changes=candidate.changes,activity=candidate.last_activity[:300],answer_preview=candidate.answer[:400] if candidate.status=="complete" else "")
        return candidate
