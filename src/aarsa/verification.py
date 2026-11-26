from __future__ import annotations
import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from .schema import Candidate, Review, Action
from .tools import ToolRunner
from .context import REVIEW_SYSTEM, parent_packet, compile_prompt, parse_object
from .providers import call
from .budget import BudgetExhausted
from .store import dumps, digest
from .tokens import estimator,context_limits
from .oracles import manifest, validate_inputs, materialize
from .workspace import safe_path, WorkspaceError

REVIEW_TOOLS = '''You may request bounded investigative actions in an additional JSON field "actions" (same {"name":"read","args":{"path":"..."}} format as workers). Use list/read/search/artifact or configured allowlisted run commands. No edits or patch imports. Commands run only in a disposable candidate reconstruction, are exploratory experiments, and cannot certify the authoritative oracle. Return final critique when sufficient. Never claim a tool ran before observing its output.'''

class Verifier:
    def __init__(self,store,workspace,budget,config,provider,cartridge):
        self.store=store; self.workspace=workspace; self.budget=budget; self.config=config; self.provider=provider; self.cartridge=cartridge
    def reconstruct(self,root,c):
        self.workspace.checkout(root)
        if c.changes: self.workspace.apply(root,c.changes)
    def applicable(self,e,root,state):
        # Authenticity and applicability are separate. A historical observation
        # may be useful counterevidence, but not proof of the selected state.
        if e.meta.get('baseline_sha') and e.meta['baseline_sha']!=digest(dumps(self.workspace.baseline()).encode()):return False
        if e.kind=='source':
            try:p=safe_path(root,e.meta['path'],self.config.tools.ignore);return p.is_file() and digest(p.read_bytes())==e.meta['file_sha']
            except (KeyError,OSError,WorkspaceError):return False
        if e.kind=='listing':return e.meta.get('state_sha')==state
        if e.kind=='search':
            if e.meta.get('state_sha')!=state:return False
            try:return all((p:=safe_path(root,n,self.config.tools.ignore)).is_file() and digest(p.read_bytes())==sha for n,sha in e.meta.get('files',{}).items())
            except (OSError,WorkspaceError):return False
        if e.kind=='command':return e.meta.get('state_before')==state
        # Packet/summary/edit artifacts are provenance, not independent evidence.
        if e.kind in ('parent_packet','archive_packet','conversation_packet','scout_summary','intervention_checkpoint','review_packet','investigation_state','observation_index','edit','research_index','project_history','research_record','property_check'):return False
        return True
    async def review(self,c:Candidate,task,*,adversarial=True,prior=None,v13_bundle_digest=None):
        r=Review(candidate=c.id,oracle_status='unknown' if self.config.verify.checks else 'not_configured')
        temp=Path(tempfile.mkdtemp(prefix='verify-',dir=self.store.path));root=temp/'checkout'
        self.store.event('verification.started',candidate=c.id)
        try:
            self.reconstruct(root,c); r.replay_ok=True;r.replay_status='pass'
            state=self.workspace.state_hash(root); evidence=[]
            refs={x for h in c.hypotheses for x in h.evidence+h.counterevidence}
            positive={x for h in c.hypotheses if h.status=='supported' for x in h.evidence}
            for eid in sorted(set(c.evidence)|refs):
                if eid not in c.evidence:raise ValueError('claim references evidence outside candidate provenance')
                e=self.store.evidence(eid);raw=self.store.get(e.artifact)
                if e.kind=='source':
                    full=self.store.get(e.meta['file_sha']);check=''.join(full.decode().splitlines(keepends=True)[e.meta['start']-1:e.meta['end']]).encode()
                    if check!=raw:raise ValueError('source slice integrity mismatch')
                if e.kind=='skill_resource':
                    skill=next((s for s in self.store.meta('skills',[]) if s['id']==e.meta.get('skill')),None)
                    if not skill or skill['files'].get(e.meta.get('path'))!=e.artifact:raise ValueError('unpinned skill resource')
                if e.kind=='command':
                    for k in ('stdout_artifact','stderr_artifact'):
                        if k in e.meta:self.store.get(e.meta[k])
                if e.kind=='search':
                    for sha in e.meta.get('files',{}).values():self.store.get(sha)
                if e.kind in ('research_record','property_check'):
                    from .property_lab import validate_derived
                    validate_derived(self.store,e,self.workspace.baseline(),set(c.evidence))
                applies=self.applicable(e,root,state)
                if not applies:r.historical_evidence.append(eid)
                evidence.append(dict(id=eid,artifact=e.artifact,kind=e.kind,source=e.source,meta=e.meta,preview=raw.decode(errors='replace')[:1500],applicability='current' if applies else 'historical',priority=10 if eid in refs else 0))
            r.integrity_ok=True;r.integrity_status='pass'
            stale=positive.intersection(r.historical_evidence)
            # A supported claim must have at least one applicable observation;
            # stale citations are disclosed even where current evidence exists.
            r.applicability_status='fail' if stale else 'pass'
            if stale:r.critique='Positive claim cites historical/non-observational evidence: '+', '.join(sorted(stale))
            if prior and prior.replay_status=='pass' and prior.integrity_status=='pass' and prior.applicability_status=='pass':
                r.checks=list(prior.checks);r.oracle_status=prior.oracle_status;r.oracle_pass=prior.oracle_pass;r.oracle_protected=prior.oracle_protected;r.critique=prior.critique
            elif self.config.verify.checks:
                oracle=manifest(self.store,self.config);protected=oracle['protected'];external=oracle['external']
                try:validate_inputs(root,protected,self.config.tools,oracle.get("patterns",[]))
                except WorkspaceError as e:
                    r.oracle_status='fail';r.critique=(r.critique+'\n'+str(e)).strip()
                    r.checks.append({'error':str(e),'protected_input_failure':True})
                else:
                    # Each command runs in a separate pristine reconstruction.
                    for repeat in range(self.config.verify.oracle_repeats):
                        for idx,argv in enumerate(self.config.verify.checks):
                            if self.budget.remaining()<=0:break
                            path=temp/f'oracle-{repeat}-{idx}'; self.reconstruct(path,c)
                            grader=materialize(self.store,external,temp/f'grader-{repeat}-{idx}',self.config.tools) if external else None
                            runner=ToolRunner(self.store,self.workspace,path,'verify/'+c.id,self.budget,c.evidence)
                            try:
                                observed=await runner.run(argv,grader=grader,readonly_paths=protected)
                                validate_inputs(path,protected,self.config.tools,oracle.get("patterns",[]))
                                if grader:validate_inputs(grader,external,self.config.tools,exact=True)
                                r.checks.append(observed|{'repeat':repeat+1,'oracle_input_integrity':True})
                            except WorkspaceError as e:r.checks.append({'error':str(e)[:300],'repeat':repeat+1,'oracle_input_integrity':False})
                            except Exception as e:r.checks.append({'error':f'{type(e).__name__}: {str(e)[:300]}','repeat':repeat+1})
                            finally:
                                shutil.rmtree(path,ignore_errors=True)
                                if grader:shutil.rmtree(grader,ignore_errors=True)
                    r.oracle_pass=len(r.checks)==len(self.config.verify.checks)*self.config.verify.oracle_repeats and all(x.get('oracle_input_integrity') and x.get('meta',{}).get('exit_code')==0 and not x['meta'].get('timed_out') and not x['meta'].get('truncated') for x in r.checks)
                    r.oracle_protected=bool(external or protected or all('-c' in argv for argv in self.config.verify.checks))
                    if r.oracle_pass:r.oracle_status='pass'
                    elif any(x.get('oracle_input_integrity') is False or (x.get('meta',{}).get('exit_code') not in (None,0) and not x.get('meta',{}).get('timed_out') and not x.get('meta',{}).get('truncated')) for x in r.checks):r.oracle_status='fail'
            if adversarial and self.config.verify.adversarial and self.budget.can_call():
                await self.adversarial(c,task,r,evidence,refs,temp,v13_bundle_digest=v13_bundle_digest)
        except asyncio.CancelledError:raise
        except Exception as e:
            if not r.replay_ok:r.replay_status='fail'
            elif not r.integrity_ok:r.integrity_status='fail'
            r.critique=(r.critique+f'\nVerification error: {type(e).__name__}: {str(e)[:300]}').strip()
        finally:shutil.rmtree(temp,ignore_errors=True)
        self.store.event('verification.finished',candidate=c.id,oracle_pass=r.oracle_pass,replay_ok=r.replay_ok,integrity_ok=r.integrity_ok,oracle_status=r.oracle_status,integrity_status=r.integrity_status,replay_status=r.replay_status,applicability_status=r.applicability_status,disputes=len(r.disputed))
        return r
    async def adversarial(self,c,task,r,evidence,refs,temp,*,v13_bundle_digest=None):
        claims={h.claim for h in c.hypotheses}
        v13_bundles=[];bundle_by_digest={}
        if self.cartridge.name=='security':
            try:
                from .security import ledger
                if ledger.available(self.store):
                    for projection in ledger.hypotheses(self.store,worker=c.id):
                        raw=ledger.record(self.store,projection.id)
                        for bundle in ledger.support_bundles(self.store,raw,worker=c.id):
                            if v13_bundle_digest and bundle['bundle_digest']!=v13_bundle_digest:continue
                            if not set(bundle['evidence_ids'])<=set(c.evidence):continue
                            v13_bundles.append({'hypothesis_id':projection.id,'property':projection.property,**bundle})
                    bundle_by_digest={x['bundle_digest']:x for x in v13_bundles}
            except (ImportError,KeyError,ValueError,TypeError,AttributeError,PermissionError):
                v13_bundles=[];bundle_by_digest={}
        # Every reviewer starts from the same reconstruction, not another
        # reviewer's mutable process state or self-reported reasoning.
        for pass_index in range(self.config.verify.max_review_passes):
            if not self.budget.can_call('review') or pass_index and not r.disputed:break
            root=temp/f'review-{pass_index}';self.reconstruct(root,c);candidate_state=self.workspace.state_hash(root)
            runner=ToolRunner(self.store,self.workspace,root,'verify/'+c.id,self.budget,c.evidence,domain_tools=self.cartridge.tools)
            ordered=[dict(x) for x in evidence]
            if v13_bundles:
                from .property_lab import validate_command
                baseline=digest(dumps(self.workspace.baseline()).encode())
                command_to_bundles={}
                bundle_evidence={eid for bundle in v13_bundles for eid in bundle['evidence_ids']}
                for bundle in v13_bundles:
                    for eid in bundle['command_ids']:command_to_bundles.setdefault(eid,[]).append(bundle)
                for item in ordered:
                    if item.get('id') in bundle_evidence:item['priority']=max(30,item.get('priority',0))
                    if item.get('id') not in command_to_bundles or item.get('applicability')!='historical':continue
                    try:
                        ev=self.store.evidence(item['id']);validate_command(self.store,ev)
                        matching=[b for b in command_to_bundles[item['id']] if b.get('baseline')==baseline]
                        records=[ledger.record(self.store,rid) for b in matching for rid in b['record_ids']]
                        if (matching and ev.meta.get('baseline_sha')==baseline
                                and any(x.get('command')==item['id'] and x.get('production_integrity') for x in records)):
                            item['applicability']='chain_bound';item['v13_chain_bound']=True
                    except (KeyError,ValueError,TypeError,OSError,RuntimeError):pass
            ordered.extend({**runner.preview(x,1500),'priority':20} for x in r.checks if 'artifact' in x)
            runner.allowed.update(x['id'] for x in ordered)
            packet=parent_packet(c);packet['packet_evidence']=runner.observe('review_packet',c.id,dumps(packet).encode())['id']
            base=dict(role='review',task=task,candidate=packet,domain=self.cartridge.name,guidance=self.cartridge.verification,checks=r.checks,oracle_pass=r.oracle_pass,applicability_status=r.applicability_status)
            system=REVIEW_SYSTEM.replace('No tools are exposed in this review call.',REVIEW_TOOLS) if self.config.verify.agentic else REVIEW_SYSTEM
            if self.config.verify.agentic and self.cartridge.name=='security':
                system+=' You may also query authorized research records (research_query, op=records or property_progress) and evaluate an already recorded local JSON trace via property_check(property,command). A finding is only a source-linked hypothesis. A reproduction contains paired candidate-run positive and negative commands, not independent validation: inspect exact command artifacts, reconstruct applicability, and rerun a discriminating case on this fresh checkout when permitted. Derived records are non-authoritative; cite original source or command observations.'
                from .property_lab import summarize
                summary=summarize(self.store,runner.allowed,self.workspace.baseline())
                base['finding_lifecycle']={'finding_candidates':summary.get('finding_candidates',0),'paired_reproductions':summary.get('findings_with_paired_reproduction',0),'unreproduced':summary.get('unreproduced_findings',0),
                    'records':[{'id':x['id'],'kind':x['kind'],'title':x['title'],'authority':x['authority']} for x in summary['rows'] if x['kind'] in ('finding','reproduction')][:24]}
            if v13_bundles:
                base['v13_bundles']=[{'hypothesis_id':x['hypothesis_id'],'bundle_digest':x['bundle_digest'],
                    'property':x['property'],'record_ids':x['record_ids'],'command_ids':x['command_ids'],
                    'source_evidence_ids':x['source_evidence_ids'],'baseline':x['baseline'],
                    'graph_revision':x['graph_revision']} for x in v13_bundles[:4]]
                system+=' For each supplied v13_bundles entry you assess, also return v13_assessments:[{"hypothesis_id":"...","bundle_digest":"...","verdict":"supported|contradicted|insufficient","evidence":["E-..."],"reason":"..."}]. Cite only evidence belonging to that exact bundle. chain_bound command evidence is an immutable campaign observation on the pinned production baseline, not the current review checkout.'
            if pass_index:system+=' Independently seek alternative explanations and missing negative controls.'
            try:
                for step in range(1+(self.config.verify.experiment_turns if self.config.verify.agentic else 0)):
                    prompt,_=compile_prompt(base,ordered,*context_limits(self.config,self.provider.config),system,estimate=self.budget.estimate(self.provider.config))
                    req=self.store.put(prompt.encode());self.store.event('trajectory.artifact',worker='verify/'+c.id,kind='request',artifact=req)
                    def rebuild(old):
                        try:return compile_prompt(base,ordered,max(2048,int(self.budget.estimate(self.provider.config)(system+old)*.55)),max(2048,int(self.budget.estimate(self.provider.config)(system+old)*.55)),system,estimate=self.budget.estimate(self.provider.config))[0]
                        except ValueError:return old
                    response=await call(self.provider,self.budget,'review/'+c.id if self.config.policy.kind!='classic' else 'review',system,prompt,rebuild=rebuild)
                    artifact=self.store.put(response.text.encode());self.store.event('trajectory.artifact',worker='verify/'+c.id,kind='response',artifact=artifact)
                    value=parse_object(response.text)
                    actions=value.get('actions',[])
                    if actions and self.config.verify.agentic and step<self.config.verify.experiment_turns:
                        for obj in actions[:self.config.context.max_actions]:
                            try:
                                action=Action.model_validate(obj)
                                if action.name not in ('list','read','search','artifact','run','skill_list','skill_read','research_query','property_check'):raise ValueError('reviewer tool not permitted')
                                # Commands run on a fresh candidate checkout; later
                                # observations cannot accidentally describe their mutated state.
                                if action.name=='run':
                                    exp=temp/f'experiment-{pass_index}-{step}-{len(r.experiments_observed)}';self.reconstruct(exp,c)
                                    try:
                                        exp_runner=ToolRunner(self.store,self.workspace,exp,'verify/'+c.id,self.budget,runner.allowed)
                                        result=await exp_runner.action(action);runner.allowed.update(exp_runner.allowed)
                                    finally:shutil.rmtree(exp,ignore_errors=True)
                                else:result=await runner.action(action)
                                preview=runner.preview(result,self.config.context.result_chars);preview['priority']=20
                                if 'id' in preview:
                                    ev=self.store.evidence(preview['id']);preview['applicability']='current' if self.applicable(ev,root,candidate_state) else 'historical'
                                ordered.append(preview);r.experiments_observed.append(result)
                            except (ValueError,TypeError,KeyError):ordered.append({'error':'invalid reviewer action'})
                        continue
                    critique=value.get('critique','');disputes=value.get('disputed',[]);experiments=value.get('experiments',[])
                    if not isinstance(critique,str) or not isinstance(disputes,list) or not isinstance(experiments,list) or any(not isinstance(x,str) for x in disputes+experiments):raise ValueError('invalid review schema')
                    prompt_observations=json.loads(prompt).get('observations',[])
                    visible={o.get('id') for o in prompt_observations if o.get('preview') and o.get('applicability','current')=='current'}
                    visible_v13={o.get('id') for o in prompt_observations if o.get('preview') and o.get('applicability','current') in ('current','chain_bound')}
                    assessments=value.get('claim_assessments',[])
                    if isinstance(assessments,list):
                        for item in assessments[:24]:
                            if not isinstance(item,dict) or item.get('claim') not in claims or item.get('verdict') not in ('supported','contradicted','insufficient'):continue
                            ids=item.get('evidence',[]);reason=item.get('reason','')
                            if not isinstance(ids,list) or not isinstance(reason,str) or any(not isinstance(e,str) or e not in visible for e in ids):continue
                            verdict=item['verdict'] if ids else 'insufficient'
                            r.claim_assessments.append({'claim':item['claim'],'verdict':verdict,'evidence':ids[:16],'reason':reason[:1500],'pass':pass_index+1,'artifact':artifact})
                            if verdict=='contradicted':disputes.append(item['claim'])
                    v13_assessments=value.get('v13_assessments',[])
                    if isinstance(v13_assessments,list):
                        from .security import ledger
                        for item in v13_assessments[:8]:
                            if not isinstance(item,dict):continue
                            bundle=bundle_by_digest.get(item.get('bundle_digest'))
                            verdict=item.get('verdict');ids=item.get('evidence',[]);reason=item.get('reason','')
                            if (bundle is None or item.get('hypothesis_id')!=bundle['hypothesis_id']
                                    or verdict not in ('supported','contradicted','insufficient')
                                    or not isinstance(ids,list) or not isinstance(reason,str)
                                    or any(not isinstance(eid,str) or eid not in visible_v13 or eid not in bundle['evidence_ids'] for eid in ids)):
                                continue
                            if verdict in ('supported','contradicted') and not ids:continue
                            try:
                                ledger.record_review(self.store,hypothesis_id=bundle['hypothesis_id'],
                                    bundle_digest=bundle['bundle_digest'],reviewer_candidate=c.id,
                                    reviewer_actor='verify/'+c.id,exposed_evidence=sorted(set(bundle['evidence_ids'])&visible_v13),
                                    cited_evidence=ids,verdict=verdict,reason=reason,artifact=artifact,
                                    provider=self.provider.config.model)
                            except (KeyError,ValueError,TypeError,PermissionError):continue
                    r.adversarial_passes.append({'pass':pass_index+1,'critique':critique[:8000],'disputed':disputes[:16],'experiments':experiments[:16],'artifact':artifact})
                    r.critique=(r.critique+'\n'+critique).strip()[:16000];r.disputed=list(dict.fromkeys(r.disputed+disputes))[:32];r.experiments=list(dict.fromkeys(r.experiments+experiments))[:32]
                    break
            except BudgetExhausted:r.critique=(r.critique+'\nAdversarial review stopped: compute budget exhausted.').strip();break
            except Exception as e:r.critique=(r.critique+f'\nAdversarial review unavailable: {type(e).__name__}.').strip()
            finally:shutil.rmtree(root,ignore_errors=True)
