"""User-owned adjudication and opt-in transfer of numerical outcome data.

No model tool can write labels. Training contains only typed action family,
resource use and explicit human labels, never project source or claim text.
"""
from __future__ import annotations
import json
import math
import os
import sqlite3
import time
from pathlib import Path
from .store import dumps,digest
from .metareasoning import InvestigationAction,Outcome


class CalibrationRegistry:
    def __init__(self,home):self.path=Path(home)/'policy-calibration.sqlite'
    def connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        if self.path.is_symlink():raise OSError('calibration registry symlink refused')
        fd=os.open(self.path,os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd)
        conn=sqlite3.connect(self.path,timeout=10)
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('CREATE TABLE IF NOT EXISTS labels(dataset TEXT NOT NULL, session TEXT NOT NULL, candidate TEXT NOT NULL, baseline TEXT NOT NULL, domain TEXT NOT NULL, row TEXT NOT NULL, PRIMARY KEY(dataset,session,candidate))')
        return conn
    def put(self,dataset,session,candidate,baseline,domain,row):
        if not dataset or len(dataset)>100:raise ValueError('explicit calibration dataset required')
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO labels VALUES(?,?,?,?,?,?)',(dataset,session,candidate,baseline,domain,dumps(row)))
        db.close()
    def load(self,dataset,session,baseline,domain):
        if not self.path.exists():return []
        with self.connect() as db:
            rows=db.execute('SELECT row FROM labels WHERE dataset=? AND session<>? AND baseline<>? AND domain=? ORDER BY session,candidate LIMIT 20000',(dataset,session,baseline,domain)).fetchall()
        db.close();return [json.loads(r[0]) for r in rows]


def baseline_identity(store):
    # For non-project sessions avoid merging different tasks with the same empty
    # baseline; task text is hashed locally, never copied into the registry.
    m=store.meta('baseline')
    return digest(dumps(m if m else {'task':store.info()['task']}).encode())


def effective_rows(store):
    labels=store.meta('v61/adjudications',{})
    records=store.meta('v6/outcomes',[]);result=[]
    for row in records:
        o=row['outcome'];label=labels.get(o.get('candidate'))
        result.append({'action':row['action'],'outcome':o|label['outcome']} if label else row)
    return result


def adjudicate(store,candidate,verdict,reason,evidence=(),root_causes=(),dataset=None):
    if verdict not in ('success','failure','unknown') or not isinstance(reason,str) or not reason.strip() or len(reason)>4000:raise ValueError('verdict and explicit adjudication rationale required')
    info=store.info()
    if info['status']=='running':raise ValueError('stop active session before adjudicating')
    c=store.candidate(candidate)
    ids=list(dict.fromkeys(evidence));roots=list(dict.fromkeys(root_causes))
    if len(ids)>64 or len(roots)>32 or any(not isinstance(x,str) or not x.strip() or len(x)>256 for x in roots):raise ValueError('invalid label data')
    allowed=set(c.evidence)
    review=store.meta('review/'+candidate,{})
    allowed.update(x.get('id') for x in review.get('checks',[]) if isinstance(x,dict))
    if any(x not in allowed for x in ids):raise PermissionError('adjudication evidence is not linked to candidate or checks')
    for x in ids:store.get(store.evidence(x).artifact)
    row=next((r for r in store.meta('v6/outcomes',[]) if r['outcome'].get('candidate')==candidate),None)
    if row is None:raise ValueError('candidate has no adaptive outcome record')
    action=InvestigationAction.model_validate(row['action']);old=Outcome.model_validate(row['outcome'])
    security=action.domain in ('security','solidity','smart_contract_security')
    if security and verdict=='success' and (not roots or not ids):raise ValueError('security success requires independently adjudicated root cause IDs and linked evidence')
    labels=store.meta('v61/adjudications',{})
    others={root for k,v in labels.items() if k!=candidate and v['outcome'].get('label')=='success' for root in v.get('root_causes',[])}
    if verdict=='success' and any(x in others for x in roots):raise ValueError('root cause already credited in this session; use distinct cause IDs or unknown/failure')
    reward=float(len(roots) if security and verdict=='success' else verdict=='success')
    out=old.model_dump(mode='json')|{'label':verdict,'label_source':'external_adjudication','reward':reward,'evidence':ids}
    out=Outcome.model_validate(out).model_dump(mode='json')
    label={'candidate':candidate,'at':time.time(),'reason':reason,'root_causes':roots,'outcome':out,'dataset':dataset}
    previous=labels.get(candidate)
    if previous and previous.get('dataset') and previous['dataset']!=dataset:raise ValueError('retain the original dataset when revising a transferred label')
    with store.transaction():
        labels[candidate]=label;store.set_meta('v61/adjudications',labels);store.event('policy.adjudicated',candidate=candidate,label=verdict,dataset=dataset)
    if dataset:
        # Stable provider identity and action family only, with a sanitized
        # target. Keep an independently generated action identity in transfer.
        stripped=InvestigationAction(operator=action.operator,target='training:'+digest((info['id']+candidate).encode()),provider=action.provider,domain=action.domain,cost=action.cost,niche='training')
        train_out=out|{'action_id':stripped.id,'candidate':digest((info['id']+candidate).encode()),'evidence':[],'observation':''}
        CalibrationRegistry(store.path.parent).put(dataset,info['id'],candidate,baseline_identity(store),action.domain,{'action':stripped.model_dump(mode='json'),'outcome':train_out})
    return label


def calibration_report(store):
    predictions={}
    for seq,raw in store.db.execute("SELECT seq,data FROM events WHERE kind='policy.dispatch' ORDER BY seq"):
        d=json.loads(raw);pred=d.get('prior_or_posterior_success')
        if isinstance(pred,(float,int)) and 0<=pred<=1:predictions[d['sequence']]=pred
    labelled=[]
    for row in effective_rows(store):
        out=row['outcome']
        if out.get('label') not in ('success','failure') or out.get('label_source')=='unlabelled':continue
        try:c=store.candidate(out['candidate']);p=predictions[c.generation]
        except (KeyError,TypeError):continue
        labelled.append((p,1 if out['label']=='success' else 0))
    n=len(labelled)
    return {'labelled_predictions':n,'brier_score':sum((p-y)**2 for p,y in labelled)/n if n else None,'log_loss':-sum(y*math.log(max(1e-12,p))+(1-y)*math.log(max(1e-12,1-p)) for p,y in labelled)/n if n else None,'adjudications':store.meta('v61/adjudications',{}),'limitation':'Only explicitly labelled predictions; selective labels, distribution shift and correlated outcomes may bias these scores. No proof of generalization.'}
