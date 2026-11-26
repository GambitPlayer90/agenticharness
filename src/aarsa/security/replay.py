"""Portable, content-addressed replay bundles for independent workers."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..store import digest, dumps
from ..workspace import atomic_write, scan
from ..security_observations import generated_witness, same_witness, classify
from . import ledger


def _harness_path(name: str) -> bool:
    p=Path(name)
    return (not p.is_absolute() and '..' not in p.parts and bool(p.parts)
            and (p.parts[0] in {'test','tests','script','scripts'} or p.name.endswith('.t.sol'))
            and p.suffix in {'.sol','.vy','.yul','.json','.toml'})


def _campaign(store: Any, worker: str, ident: str) -> dict:
    for owner,row in ledger._campaign_rows(store):
        if owner==worker and row.get('id')==ident:return row
    raise ValueError('witness campaign is unavailable')


def create_bundle(runner: Any, witness_id: str) -> dict:
    witness=ledger.require_visible(runner.store,runner.worker,witness_id,'experiment')
    if witness.get('role')!='witness':raise ValueError('replay bundles require a witness experiment')
    campaign=_campaign(runner.store,witness['campaign_worker'],witness['campaign'])
    artifacts=campaign.get('artifacts') or {}
    selected={}
    for name in campaign.get('artifact_paths',[]):
        if not _harness_path(name):raise ValueError('replay bundle contains a non-harness artifact path')
        entry=artifacts.get(name) or (campaign.get('artifact_before') or {}).get(name)
        if not entry or not isinstance(entry.get('sha'),str):raise ValueError('replay harness artifact is missing')
        runner.store.get(entry['sha']);selected[name]={'sha':entry['sha'],'mode':0o600}
    if not selected:raise ValueError('witness campaign has no portable harness artifacts')
    feedback=ledger._feedback(runner.store,witness['campaign'])
    if not feedback or feedback.get('outcome')!='comparison_violation_observed' or feedback.get('witness')!=witness.get('witness'):
        raise ValueError('witness feedback no longer matches the canonical experiment')
    body={'witness_experiment':witness['id'],'hypothesis':witness['hypothesis'],
          'source_worker':witness['campaign_worker'],'source_campaign':witness['campaign'],
          'tool':campaign['tool'],'arguments':campaign['arguments'],'cwd':campaign['cwd'],
          'artifacts':selected,'timeout':campaign.get('timeout'),'property':campaign.get('property'),
          'binding':campaign.get('binding'),'environment':campaign.get('environment',{}),
          'effective_configuration':campaign.get('effective_configuration',{}),
          'baseline':campaign.get('baseline'),'witness':witness.get('witness'),
          'candidate':feedback.get('candidate'),'graph_revision':feedback.get('graph_revision'),
          'authority':'content-addressed harness and exact native witness; no mutable checkout state'}
    row=ledger.append(runner.store,'replay_bundle',runner.worker,body,
        links_to_new=[(witness['id'],'replay_bundle')])
    runner.store.event('security.replay_bundle.created',worker=runner.worker,bundle=row['id'],witness=witness['id'])
    return row


def _require_pristine(runner: Any, paths: set[str]) -> None:
    baseline=runner.workspace.baseline();current=scan(runner.root,runner.cfg)
    for name,entry in baseline.items():
        if name in paths:continue
        if name not in current or digest(current[name])!=entry['sha']:
            raise ValueError('independent replay worker is not at the immutable baseline')
    extras=set(current)-set(baseline)-paths
    if extras:raise ValueError('independent replay worker contains non-baseline files: '+', '.join(sorted(extras)[:5]))


def _contract(campaign: dict) -> str | None:
    tests=(campaign.get('details') or {}).get('tests') or []
    if len(tests)!=1:return None
    return str(tests[0].get('suite','')).rsplit(':',1)[-1] or None


async def run_bundle(runner: Any, bundle_id: str) -> dict:
    bundle=ledger.require_visible(runner.store,runner.worker,bundle_id,'replay_bundle')
    if runner.worker==bundle.get('source_worker'):raise ValueError('independent replay requires a distinct worker')
    expected=digest(dumps(runner.workspace.baseline()).encode())
    if bundle.get('baseline')!=expected:raise ValueError('replay bundle baseline differs from this worker snapshot')
    paths=set(bundle['artifacts']);_require_pristine(runner,paths)
    if runner.read_only or runner.cfg.execution=='disabled' or not runner.cfg.allow_edits:
        raise PermissionError('replay requires isolated edit and execution permission')
    for name,entry in bundle['artifacts'].items():
        if not _harness_path(name):raise ValueError('unsafe replay harness path')
        target=runner.path(name);data=runner.store.get(entry['sha'])
        if digest(data)!=entry['sha']:raise RuntimeError('replay artifact integrity failure')
        atomic_write(target,data,int(entry.get('mode',0o600)))
    from ..experiments import HostReplayToken,campaign
    token=HostReplayToken(bundle['source_campaign'],bundle.get('environment',{}),bundle.get('effective_configuration',{}))
    result=await campaign(runner,{'op':'run','tool':bundle['tool'],'arguments':bundle['arguments'],
        'cwd':bundle['cwd'],'artifacts':list(bundle['artifacts']),'timeout':bundle.get('timeout'),
        'property':bundle.get('property'),'binding':bundle.get('binding'),'_host_replay':token})
    contract=_contract(result);property_id=(bundle.get('witness') or {}).get('property')
    replay_witness=generated_witness(result,contract,property_id) if contract and property_id else None
    if not same_witness(bundle.get('witness'),replay_witness):
        raise ValueError('fresh replay did not reproduce the exact native witness')
    feedback={'candidate':bundle.get('candidate'),'campaign':result['id'],'command':result.get('command'),
        'status':result.get('status'),'property':property_id,'graph_revision':bundle.get('graph_revision'),
        'baseline':bundle.get('baseline'),'replay_of':bundle['source_campaign'],'worker':runner.worker,
        'provenance_binding':'verified_replay_bundle',**classify(result,replay_witness)}
    key='v12/security/feedback/'+runner.worker;rows=runner.store.meta(key,[])
    artifact=runner.store.put(dumps(feedback).encode());rows.append(feedback|{'observation_artifact':artifact})
    runner.store.set_meta(key,rows[-4096:]);runner.store.event('security.replay_bundle.executed',worker=runner.worker,bundle=bundle_id,campaign=result['id'])
    bound=ledger.bind_experiment(runner,{'hypothesis':bundle['hypothesis'],'campaign':result['id'],
        'role':'replay','related':bundle['witness_experiment']})
    return {'bundle':bundle_id,'campaign':result,'feedback':feedback|{'observation_artifact':artifact},'experiment':bound}
