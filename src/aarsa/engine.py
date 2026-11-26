from __future__ import annotations
import asyncio
import random
import uuid
from pathlib import Path
from .config import Config
from .schema import Candidate, Result, Review
from .store import Store, dumps
from .workspace import Workspace
from .budget import Budget, BudgetExhausted, token_estimate
from .providers import build_provider,call
from .cartridges import load_cartridge
from .agent import Agent
from .verification import Verifier
from .population import select_parents, archive_update, rank, progress, allocate
from .selection import select, shortlist, compare_pair
from .evolution import eligible, disposition, retrieve_archive, memory_index, result_discoveries, claim_id
from .scheduler import plan_worker, choose_target
from .tokens import estimator, context_limits
from .context import SYNTHESIS_SYSTEM, compile_prompt, parent_packet, parse_object

def default_home():
    import os
    return Path(os.environ.get("AARSA_HOME",str(Path.home()/".local/state/aarsa"))).expanduser().resolve()

def new_session(home:Path,task:str,config:Config,root:Path,history=None,*,execution="investigation",last_investigation=None):
    if config.study is not None:
        if execution != "investigation" or task != config.study.research_question:
            raise ValueError("Use study-run with the exact pinned research question; clear the study for other lanes.")
        history, last_investigation = [], None
    if execution not in ("investigation","conversation","web","shell","primary","unified"): raise ValueError("invalid execution lane")
    if execution=='primary':
        from .workspace import check_project
        from .routing import interactive_config,Route
        check_project(root)
        config=interactive_config(config,Route('primary','bounded inspection'))
    elif execution in ("investigation","shell"):
        from .workspace import project_config
        config=project_config(config,root,home)
    config.validate_runtime(); cartridge=load_cartridge(config.cartridge)
    home.mkdir(parents=True,exist_ok=True,mode=0o700); store=Store(home/uuid.uuid4().hex)
    try:
        store.initialize(task,config.model_dump(),root.resolve()); store.set_meta("history",history or []);store.set_meta("last_investigation",last_investigation)
        store.set_meta("execution",execution)
        if execution in ("investigation","shell"):
            from .skills import pin
            pin(store,config.skills)
            Workspace(store,config.tools).snapshot(root.resolve())
            from .oracles import pin_oracle
            pin_oracle(store,config,root.resolve())
            cartridge.initialize(store,config,root.resolve(),execution=execution,last_investigation=last_investigation)
        else: store.set_meta("skills",[])
    except BaseException:
        store.status("initialization_failed"); store.close(); raise
    return store

def open_session(home,id):
    if not isinstance(id,str) or len(id)!=32 or any(c not in "0123456789abcdef" for c in id): raise ValueError("invalid session ID")
    path=home/id
    if not (path/"session.sqlite").is_file(): raise ValueError("session not found")
    return Store(path)

class Engine:
    def __init__(self,store:Store,provider_factory=build_provider): self.store=store; self.provider_factory=provider_factory; self._steer=[]
    def steer(self,text):
        text=text.strip()
        if not text: return
        if self.store.meta("study/pinned") is not None:
            raise ValueError("Pinned study runs cannot be steered. Create a new study plan for changed questions.")
        self._steer.append(text); self.store.set_meta("steering",self._steer); self.store.event("user.steered",text=text)
    async def run(self):
        with self.store.lock():
            info=self.store.info()
            if info["status"]=="complete" and info["result"] and not (self.store.meta("execution")=="unified" and info["result"].get("stop_reason")!="conversation_complete"): return Result.model_validate(info["result"])
            if info["status"]=="initialization_failed": raise ValueError("failed workspace initialization")
            cfg=Config.model_validate(info["config"]); cfg.validate_runtime()
            if self.store.meta("execution")=="unified":
                from .unified import run_unified
                response=await run_unified(self.store,cfg,self.provider_factory)
                if response is not None:return response
                info=self.store.info();cfg=Config.model_validate(info["config"]);cfg.validate_runtime()
            if self.store.meta('execution')=='primary':
                from .primary import prepare
                response=await prepare(self.store,cfg,self.provider_factory)
                if response is not None:return response
                info=self.store.info();cfg=Config.model_validate(info["config"]);cfg.validate_runtime()
            if self.store.meta("execution") in ("conversation","web"):
                from .conversation import run_conversation
                return await run_conversation(self.store,cfg,self.provider_factory)
            if self.store.meta("execution")=="shell":
                from .shell_lane import run_shell
                return await run_shell(self.store,cfg)
            workspace=Workspace(self.store,cfg.tools); cartridge=load_cartridge(cfg.cartridge)
            self._steer=list(self.store.meta("steering",[])); budget=Budget(self.store,cfg.budget); providers=[]
            def make(p):
                x=self.provider_factory(p,self.store.path/"external"); providers.append(x); return x
            try:
                primary=make(cfg.provider)
                if cfg.text_baseline!="none":
                    from .text_rsa import run_text
                    self.store.status("running");self.store.event("session.started",mode="text_"+cfg.text_baseline,model=cfg.provider.model)
                    return await run_text(self.store,cfg,primary,budget)
                scout=make(cfg.scout_provider) if cfg.scout_provider else primary; reviewer=make(cfg.verifier_provider) if cfg.verifier_provider else primary
                agent=Agent(self.store,workspace,budget,cfg,primary,scout,cartridge); verifier=Verifier(self.store,workspace,budget,cfg,reviewer,cartridge)
                worker_providers=[make(p) for p in cfg.worker_providers] or [primary]
                focused_provider=make(cfg.focused_provider) if cfg.focused_provider else None
                agent.fallbacks=[make(p) for p in cfg.fallback_providers]
                self.store.status("running"); self.store.event("session.started",mode=cfg.mode,model=cfg.provider.model)
                state=info["checkpoint"]; gen=state["generation"]; previous=[self.store.candidate(id) for id in state["population"]]; archive=[self.store.candidate(id) for id in state["archive"]]; reviews={r["candidate"]:Review.model_validate(r) for r in state["reviews"]}; known=set(state.get("signals",[])); width=state["width"]; stale=state["stale"]; stop=state.get("stop_reason"); clusters=state.get("clusters",[]); targets=state.get("targets",[])
                attempts=state.get("target_attempts",{}); incumbent=state.get("answer_incumbent"); efficiency=state.get("efficiency",0.)
                for c in self.store.candidates():
                    saved=self.store.meta("review/"+c.id)
                    if saved:reviews[c.id]=Review.model_validate(saved)
                if (cfg.verify.enabled or cfg.selection.comparative) and (cfg.selection.compare_baselines or cfg.mode not in ("direct","rsa","sequential")):
                    budget.protect_final(cfg.selection.reserve_fraction,cfg.selection.reserve_calls)
                if cfg.policy.kind!='classic' and cfg.mode in ('adaptive','balanced','deep','extreme') and cfg.rsa.schedule=='generational' and not stop:
                    if cfg.policy.kind in ("contextual", "contextual_v8", "contextual_v81", "contextual_v9"):
                        from .adaptive_v7 import evolve
                    else:
                        from .adaptive_v6 import evolve
                    gen,stop=await evolve(self.store,cfg,budget,agent,verifier,info['task'],self.store.meta('history',[]),lambda:list(self._steer),worker_providers,reviews,state)
                if cfg.rsa.schedule=='pipelined' and not stop:
                    from .pipeline import evolve
                    gen,stop=await evolve(self.store,cfg,budget,agent,verifier,info['task'],self.store.meta('history',[]),lambda:list(self._steer),worker_providers,reviews,state)
                if cfg.rsa.schedule=='orchestrated' and not stop:
                    from .orchestration import evolve
                    gen,stop=await evolve(self.store,cfg,budget,agent,verifier,primary,info['task'],self.store.meta('history',[]),lambda:list(self._steer),worker_providers,reviews,state)
                while not stop and gen<cfg.rsa.generations and budget.can_call():
                    current=gen+1; rng=random.Random(cfg.rsa.seed+current*100003); before=self.store.usage()
                    self.store.event("generation.started",generation=current,width=width,parents=cfg.rsa.parents)
                    tasks=[]
                    recovered={c.slot:c for c in self.store.candidates() if c.generation==current and c.status!="failed"}
                    for slot in range(width):
                        blind=bool(previous) and slot>=width-cfg.rsa.blind
                        pool=[c for c in previous if eligible(c,reviews.get(c.id))]
                        # Never fall back to known-bad parents. Fewer than K eligible
                        # parents means a smaller recombination or fresh exploration.
                        if previous and not pool:blind=True
                        focus=None; anchor=None
                        if cfg.rsa.adaptive and cfg.rsa.targeted and not blind and targets and slot>=max(1,int(width*cfg.rsa.exploration_fraction)):
                            selected_target=choose_target(targets,attempts,slot,{c.id for c in pool})
                            if selected_target:
                                anchor=selected_target["candidate"];focus=selected_target["claim"]
                        if cfg.rsa.progressive and current==2:
                            # Expansion after a single primary attempt is independent, not fake K=1 RSA.
                            blind=True;focus=None;anchor=None
                        if cfg.rsa.progressive and current>2:
                            from .selection import unique_candidates
                            pool,_=unique_candidates(pool,reviews)
                        parent=[] if blind or not previous else select_parents(pool,cfg.rsa.parents,rng,cfg.rsa.diversity,anchor=anchor)
                        # Independent first generation; later blind workers see no prior results.
                        extra=[] if blind or not cfg.rsa.archive else retrieve_archive([x for x in archive if eligible(x,reviews.get(x.id))],parent,focus,rng)
                        if slot in recovered:
                            self.store.event("worker.recovered",worker=recovered[slot].id,generation=current,slot=slot,status=recovered[slot].status,parents=recovered[slot].parents,blind=recovered[slot].blind,hypotheses=len(recovered[slot].hypotheses));continue
                        plan=plan_worker(cfg,slot,width,blind,focus,current,efficiency,stale)
                        provider=focused_provider if focus and focused_provider else worker_providers[slot%len(worker_providers)]
                        tasks.append(asyncio.create_task(agent.rollout(info["task"],current,slot,parent,extra,blind,self.store.meta("history",[]),lambda:list(self._steer),reviews,focus=focus,plan=plan,worker_provider=provider)))
                    try: candidates=sorted([*recovered.values(),*await asyncio.gather(*tasks)],key=lambda c:c.slot)
                    except BaseException:
                        for t in tasks:
                            if not t.done() and not t.cancelling(): t.cancel()
                        await asyncio.gather(*tasks,return_exceptions=True); raise
                    # Completed rollouts are durable; the generation frontier commits atomically.
                    active=[c for c in candidates if c.status!="failed"]
                    if not active:
                        stop="budget_exhausted" if not budget.can_call() or any(c.error and ("reservation denied" in c.error or "Local " in c.error) for c in candidates) else "all_workers_failed"
                    # Escalate review on strongest and novel candidates rather than every worker.
                    if cfg.verify.enabled and active and (cfg.mode not in ("rsa","sequential") or current==cfg.rsa.generations):
                        # Cheap deterministic checks cover the population; expensive
                        # adversarial investigations are allocated to a smaller frontier.
                        for c in active:
                            if c.id not in reviews or reviews[c.id].applicability_status=='unknown':
                                if budget.remaining()<=0:break
                                r=await verifier.review(c,info['task'],adversarial=False);reviews[c.id]=r
                                self.store.set_meta('review/'+c.id,r.model_dump())
                        selected=shortlist([c for c in active if eligible(c,reviews.get(c.id)) and (not cfg.rsa.progressive or c.hypotheses or c.changes or c.open_questions or c.scale_request or any(self.store.evidence(e).kind=='research_record' for e in c.evidence))],reviews,cfg.verify.finalists)
                        for c in selected:
                            if not budget.can_call("review") or not cfg.verify.adversarial:break
                            if reviews.get(c.id) and reviews[c.id].adversarial_passes:continue
                            r=await verifier.review(c,info['task'],prior=reviews.get(c.id));reviews[c.id]=r
                            self.store.set_meta('review/'+c.id,r.model_dump())
                    if cfg.rsa.archive: archive=archive_update(archive,candidates,reviews)
                    else: archive=[]
                    if cfg.rsa.archive:self.store.set_meta("discovery_memory",memory_index(self.store.candidates(),reviews))
                    measured=progress(active,reviews,self.store,clusters,cfg.rsa.novelty_threshold)
                    # Answer-only tasks need a separate preference frontier. A
                    # changed answer grants limited exploration; only independent
                    # reversed-order preference yields confirmed comparison progress.
                    answers=[c for c in active if c.answer and not c.hypotheses and eligible(c,reviews.get(c.id))]
                    if cfg.rsa.adaptive and cfg.rsa.answer_comparison and answers:
                        old=self.store.candidate(incumbent) if incumbent else None
                        challenger=max(answers,key=lambda c:rank(c,reviews.get(c.id)))
                        if old is None:incumbent=challenger.id
                        elif old.answer!=challenger.answer and cfg.provider.kind!='demo' and budget.headroom()['calls']>=2:
                            assessment={'comparisons':[]};win,complete=await compare_pair(old,challenger,reviews,verifier,reviewer,budget,cfg,info['task'],self.store,assessment)
                            self.store.event('controller.answer_comparison',incumbent=incumbent,challenger=challenger.id,winner=win,complete=complete,comparisons=assessment['comparisons'])
                            if win==challenger.id:
                                incumbent=win;measured['score']+=1.;measured['confirmed_score']+=1.
                    for c in active:
                        if c.focus:
                            key=claim_id(c.focus);attempts[key]=attempts.get(key,0)+1
                    clusters=measured["clusters"]; targets=measured["targets"]; stale=0 if measured["score"] else stale+1
                    unresolved=bool(targets)
                    oracle=cfg.verify.decisive_oracle and any(reviews.get(c.id) and reviews[c.id].oracle_pass and reviews[c.id].oracle_protected and eligible(c,reviews[c.id]) for c in active)
                    after=self.store.usage(); spent=after["tokens"]-before["tokens"]; avg_calls=(after["calls"]-before["calls"])/max(1,len(candidates))
                    next_width,reason,efficiency=allocate(cfg.rsa,width,current,stale,measured["confirmed_score"] if cfg.budget.role_calls and measured["confirmed_score"]<=0 else measured["score"],spent,unresolved,oracle,budget.headroom(),avg_calls,spent/max(1,len(candidates)),(after["estimated_dollars"]-before["estimated_dollars"])/max(1,len(candidates)))
                    if cfg.rsa.progressive:
                        from .selection import unique_candidates
                        frontier,_=unique_candidates([c for c in active if eligible(c,reviews.get(c.id))],reviews)
                        needs_more=any(c.scale_request or c.open_questions or c.status!='complete' or not c.answer.strip() or any(h.status=='open' or h.questions or h.assumptions for h in c.hypotheses) or (reviews.get(c.id) and reviews[c.id].disputed) for c in frontier)
                        # A local deterministic check can establish failure, never
                        # certify arbitrary security claims from model confidence.
                        from .coverage import broad_audit,coverage
                        if broad_audit(cfg,info['task']):
                            physical=coverage(self.store,workspace.baseline(),{eid for c in active for eid in c.evidence})
                            # Sparse or absent source inspection cannot justify an
                            # automatic early-success shortcut. Physical coverage
                            # is not sufficient for semantic completeness either.
                            reviewed=any(reviews.get(c.id) and reviews[c.id].adversarial_passes for c in frontier)
                            from .property_lab import summarize
                            property_state=summarize(self.store,{eid for c in frontier for eid in c.evidence},workspace.baseline())
                            needs_more=needs_more or not property_state['source_linked_properties'] or (cfg.tools.execution!='disabled' and bool(property_state['unobserved_properties'])) or physical['valid_source_reads']==0 or physical['fully_read_files']<physical['source_files'] or (cfg.verify.adversarial and not reviewed)
                        if current==1 and not frontier:needs_more=True
                        permanent_failure=not frontier and any(c.error and ('Required task, instructions' in c.error or 'missing ' in c.error or 'HTTP 401' in c.error or 'HTTP 403' in c.error) for c in candidates)
                        if frontier and not needs_more and (current==1 or len(frontier)==1):
                            reason='primary_complete' if current==1 else 'no_distinct_unresolved_frontier'
                        elif current==1 and needs_more and not permanent_failure and not oracle and current<cfg.rsa.generations:
                            head=budget.headroom();affordable=min(cfg.rsa.population,int(head['calls']/max(1,avg_calls)),int(head['tokens']/max(1,spent/max(1,len(candidates)))))
                            if affordable>=2 and head['seconds']>0:
                                next_width=affordable;reason=None;stop=None
                            else:reason='budget_exhausted'
                        elif current>1 and len(frontier)==1 and not measured['confirmed_score'] and not measured['exploration_score']:
                            reason='stagnation'
                        self.store.event('controller.escalation',generation=current,unresolved=needs_more,distinct=len(frontier),next_width=next_width,reason=reason)
                    stop=stop or reason
                    gen=current; previous=candidates; width=next_width
                    state=dict(generation=gen,population=[c.id for c in previous],archive=[c.id for c in archive],reviews=[r.model_dump() for r in reviews.values()],width=width,stale=stale,signals=sorted(known),clusters=clusters,targets=targets,stop_reason=stop,target_attempts=attempts,answer_incumbent=incumbent,efficiency=efficiency)
                    self.store.checkpoint(state,candidates); self.store.event("controller.decision",generation=gen,next_width=width,new_signals=measured["novel"],resolved=measured["resolved"],progress=measured["score"],confirmed_progress=measured["confirmed_score"],exploration_progress=measured["exploration_score"],progress_per_10k_tokens=efficiency,targets=targets[:8],unresolved=unresolved,reason=stop,stale=stale)
                    budget.persist_time()
                if not stop: stop="generation_limit" if gen>=cfg.rsa.generations else "budget_exhausted"
                retained=self.store.candidates()
                if stop=="generation_limit" and not any(c.status=="complete" and c.answer for c in retained) and not budget.can_call("worker"):
                    stop="budget_exhausted"
                session_candidates=[c for c in retained if c.status!="failed" and (c.answer or c.hypotheses or c.changes or c.evidence)]
                all_candidates=list(session_candidates)
                if cfg.mode in ("rsa","sequential") and not cfg.selection.compare_baselines and any(c.generation==gen for c in all_candidates): all_candidates=[c for c in all_candidates if c.generation==gen]
                budget.release_final()
                self.store.event("selection.started",candidates=len(all_candidates))
                winner,finalists,selection=await select(all_candidates,reviews,verifier,reviewer,budget,cfg,info["task"],self.store)
                self.store.event("selection.finished",selected=winner.id if winner else None,compared=len(selection["comparisons"]))
                from .result_report import partial_answer, diagnostics
                answer=winner.answer if winner and winner.status=='complete' and winner.answer.strip() else partial_answer(retained,reviews,self.store,stop)

                # A final synthesis is optional, budgeted, and does not change the patch or verification state.
                if winner and winner.status=="complete" and cfg.selection.synthesize and cfg.mode not in ("direct","best_of","sequential","rsa") and budget.can_call():
                    base=dict(role="synthesis",task=info["task"],selected=parent_packet(winner),alternatives=[parent_packet(c) for c in finalists[1:3]],reviews=[reviews[c.id].model_dump() for c in finalists[:3] if c.id in reviews])
                    try:
                        prompt,_=compile_prompt(base,[],*context_limits(cfg,primary.config),SYNTHESIS_SYSTEM,estimate=budget.estimate(primary.config))
                        artifact=self.store.put(prompt.encode()); self.store.event("trajectory.artifact",worker="synthesis",kind="request",artifact=artifact)
                        completion=await call(primary,budget,"synthesis",SYNTHESIS_SYSTEM,prompt); artifact=self.store.put(completion.text.encode()); self.store.event("trajectory.artifact",worker="synthesis",kind="response",artifact=artifact)
                        value=parse_object(completion.text).get("answer");
                        if isinstance(value,str) and value.strip(): answer=value
                    except (BudgetExhausted,ValueError,RuntimeError): self.store.event("synthesis.skipped",reason="budget or provider/schema failure")
                discoveries=[]
                if cfg.selection.result_policy=="discoveries" or cfg.selection.result_policy=="auto" and (cfg.cartridge=="research" or cartridge.has("discoveries") or cfg.mode not in ("direct","sequential","rsa","best_of")):
                    discoveries=result_discoveries(all_candidates,reviews,self.store,session_candidates=session_candidates)
                    if discoveries:
                        lines=[]
                        for d in discoveries[:24]:
                            refs=[]
                            for eid in d.get('evidence',[])[:4]:
                                try:refs.append(self.store.evidence(eid).source)
                                except KeyError:pass
                            lines.append(f"- [{d['status']}] {d['claim']} (candidates: {', '.join(d['candidates'])})"+(' — '+', '.join(dict.fromkeys(refs)) if refs else ''))
                        if len(discoveries)>24:lines.append(f"Additional recorded discoveries: {len(discoveries)-24}; retained in session result.")
                        answer += "\n\n## Cross-population discoveries (review support is not proof)\n"+"\n".join(lines)
                from .coverage import broad_audit,coverage
                audit_coverage=None
                if broad_audit(cfg,info['task']):
                    # Count observed current baseline source across retained work;
                    # excluded/failed candidate facts never become validated claims.
                    audit_coverage=coverage(self.store,workspace.baseline(),{eid for c in retained for eid in c.evidence})
                    audit_coverage['unobserved_files']=[x['path'] for x in audit_coverage.pop('files') if not x['fully_read']][:100]
                    if not audit_coverage['valid_source_reads']:
                        stop='audit_incomplete' if stop not in ('budget_exhausted','all_workers_failed') else stop
                        answer='No source-grounded audit result is established. The investigation ended without a valid pinned source observation.\n\n'+partial_answer(retained,reviews,self.store,stop)
                    elif audit_coverage['fully_read_files']<audit_coverage['source_files']:
                        if stop in ('primary_complete','no_distinct_unresolved_frontier','decisive_oracle','orchestrator_accepted'):stop='audit_incomplete'
                        answer='Scope remains partially observed; this is not a completed comprehensive audit.\n\n'+answer
                    else:
                        answer='Physical source coverage was recorded. Semantic audit completeness is not established.\n\n'+answer
                    self.store.set_meta('audit_coverage',audit_coverage)
                    self.store.event('research.coverage',**audit_coverage)
                research_progress=None
                if cartridge.has("property_progress"):
                    from .property_lab import summarize,compact_summary
                    # Keep partial and refuted work as explicitly non-authoritative
                    # research records. Exclude known integrity-corrupt trajectories.
                    valid=[c for c in retained if not reviews.get(c.id) or reviews[c.id].integrity_status!='fail']
                    record_ids={eid for c in valid for eid in c.evidence}
                    for c in valid:
                        review=reviews.get(c.id)
                        if review and review.integrity_status=='pass':record_ids.update(e['id'] for e in review.experiments_observed if 'id' in e)
                    summary=summarize(self.store,record_ids,workspace.baseline())
                    research_progress=compact_summary(summary)
                    research_progress['independent_reviews']=sum(bool(r.adversarial_passes) for r in reviews.values())
                    research_progress['protected_oracles_passed']=sum(bool(r.oracle_pass and r.oracle_protected) for r in reviews.values())
                    self.store.set_meta('property_progress',research_progress)
                    self.store.event('research.property_progress',**{k:v for k,v in research_progress.items() if k!='highlights'})
                    if audit_coverage is not None and research_progress['gaps']:
                        if stop in ('primary_complete','no_distinct_unresolved_frontier','decisive_oracle','orchestrator_accepted'):stop='audit_incomplete'
                        answer='Property-driven review remains incomplete. '+ ' '.join(research_progress['gaps'])+'\n\n'+answer
                limitations=["Candidate ranking and adversarial reviews are heuristic; no general correctness guarantee.","Token and dollar caps use reservations and reported usage; unreported provider work and hidden costs can differ."]
                if cfg.provider.kind=="demo": limitations.append("DEMO fixture: no real LLM reasoning or semantic verification.")
                if not winner or not reviews.get(winner.id) or not reviews[winner.id].oracle_pass: limitations.append("Selected result has no passing configured independent executable oracle.")
                if cfg.tools.execution=="trusted": limitations.append("Trusted subprocess mode is not a security sandbox.")
                if any(p.config.kind in ("codex","opencode") for p in providers): limitations.append("External CLI token ceilings and process isolation are advisory.")
                result=Result(session=info["id"],task=info["task"],stop_reason=stop,answer=answer,selected=winner.id if winner else None,candidates=[c.id for c in finalists],reviews=list(reviews.values()),usage=self.store.usage(),generations=gen,limitations=limitations,selection=selection,discoveries=discoveries,diagnostics=diagnostics(self.store,cfg,budget,stop,self.store.candidates()))
                if audit_coverage is not None:
                    result.diagnostics['audit_coverage']=audit_coverage
                    result.limitations.append('Physical source observations are not semantic audit coverage or evidence of absence of vulnerabilities.')
                if research_progress is not None:
                    result.diagnostics['property_progress']=research_progress
                    result.limitations.append('Research records are model interpretations; local trace checks do not establish independent validation or semantic completeness.')
                if cfg.policy.kind!='classic':
                    result.diagnostics['metareasoning']={'policy':cfg.policy.kind,'observations':len(self.store.meta('v6/outcomes',[])),'archive_cells':len(self.store.meta('v6/archive',{}))}
                    if cfg.policy.kind in ('contextual','contextual_v8','contextual_v81','contextual_v9'):
                        result.diagnostics['metareasoning'].update(progress_observations=len(self.store.meta('v7/progress',[])),dependency_gates=len(self.store.meta('v7/gates',{})),pending=len(self.store.meta('v7/pending',{})))
                    result.limitations.append('Adaptive allocation uses an explicit simplified outcome model; contextual progress is separate from correctness and unlabelled security outcomes are not success labels. No optimality or detection advantage is established.')
                if cfg.policy.kind in ('contextual_v8','contextual_v81','contextual_v9') and cartridge.has("review_v8"):
                    from .review_v8 import build_review
                    research_review = build_review(self.store, self.store.candidates(), reviews)
                    self.store.set_meta('v8/review', research_review)
                    result.diagnostics['v8_review'] = research_review['summary']
                    result.limitations.append('V8 review is a provenance inventory for human review, not a vulnerability verdict or authorization to submit a report.')
                if cfg.study is not None:
                    from .study import report
                    study_report = report(self.store)
                    result.diagnostics['study'] = study_report['summary'] | {'plan_id': study_report['plan_id'], 'baseline': study_report['baseline']}
                    result.limitations.append('Study anchor coverage is physical observation, not a completed semantic review.')
                if selection.get("unjudged"): result.limitations.append("Selection coverage incomplete; unjudged candidates are listed in the selection audit.")
                self.store.finish(result); return result
            except asyncio.CancelledError:
                self.store.status("interrupted"); self.store.event("session.interrupted"); raise
            except BaseException as e:
                self.store.status("failed"); self.store.event("session.failed",error=f"{type(e).__name__}: {str(e)[:300]}"); raise
            finally:
                budget.persist_time()
                await asyncio.gather(*(p.close() for p in providers),return_exceptions=True)
