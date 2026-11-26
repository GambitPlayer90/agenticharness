"""Bounded Bayesian computation selection. Assumptions are explicit; unknown
outcomes are censored, not silently counted as successful discoveries."""
from __future__ import annotations
from dataclasses import dataclass, field
import math
from typing import Literal
from pydantic import Field
from .config import Model
from .store import digest, dumps

class Cost(Model):
    calls: int = Field(1, ge=0)
    tokens: int = Field(0, ge=0)
    seconds: float = Field(0, ge=0, allow_inf_nan=False)
    dollars: float = Field(0, ge=0, allow_inf_nan=False)
    def feasible(self, budget):
        return all(budget.get(k) is None or v<=budget[k] for k,v in self.model_dump().items())
    def consume(self, budget):
        return {k: None if v is None else v-getattr(self,k,0) for k,v in budget.items()}

class InvestigationAction(Model):
    operator: Literal['discover','refine','recombine','verify','orchestrate']
    target: str = Field('',max_length=4000)
    parents: tuple[str,...] = ()
    provider: str
    domain: str
    cost: Cost
    prerequisites: tuple[str,...] = ()
    produces: tuple[str,...] = ()
    produces_on_success: tuple[str,...] = ()
    niche: str = 'general'
    # Host-selected V13 review target.  It is scheduling metadata, never a
    # model-authored promotion decision.
    review_target: str | None = Field(None,max_length=128)
    @property
    def id(self):return digest(dumps(self.model_dump(exclude={'cost'})).encode())[:24]
    @property
    def family(self):return dumps([self.domain,self.operator,self.provider])

class Outcome(Model):
    action_id: str
    label: Literal['success','failure','unknown'] = 'unknown'
    label_source: Literal['protected_oracle','external_adjudication','unlabelled'] = 'unlabelled'
    cost: Cost
    evidence: tuple[str,...] = ()
    candidate: str | None = None
    observation: str = ''
    reward: float = Field(1.0,ge=0,le=32,allow_inf_nan=False)

@dataclass
class Posterior:
    successes: int = 0
    failures: int = 0
    unknown: int = 0
    reward_sum: float = 0.0
    cost_count: int = 0
    mean_cost: dict = field(default_factory=dict)
    def beta(self,prior):return prior[0]+self.successes,prior[1]+self.failures
    @property
    def labels(self):return self.successes+self.failures
    def update(self,outcome):
        if outcome.label_source!='unlabelled' and outcome.label=='success':self.successes+=1;self.reward_sum+=outcome.reward
        elif outcome.label_source!='unlabelled' and outcome.label=='failure':self.failures+=1
        else:self.unknown+=1
        self.cost_count+=1
        for k,v in outcome.cost.model_dump().items():self.mean_cost[k]=self.mean_cost.get(k,0)+(v-self.mean_cost.get(k,0))/self.cost_count

class BayesianPolicy:
    def __init__(self,config,records=()):
        self.config=config;self.stats={};self.seen=set()
        for row in records:self.observe(InvestigationAction.model_validate(row['action']),Outcome.model_validate(row['outcome']))
    def observe(self,action,outcome):
        key=(outcome.action_id,outcome.candidate)
        if outcome.action_id!=action.id:raise ValueError('outcome/action mismatch')
        if key in self.seen:return
        self.seen.add(key);self.stats.setdefault(action.family,Posterior()).update(outcome)
    def distribution(self,action):return self.stats.get(action.family,Posterior()).beta(self.config.prior)
    def expected_cost(self,action):
        s=self.stats.get(action.family)
        if not s or not s.cost_count:return action.cost
        d=action.cost.model_dump()
        for k,v in s.mean_cost.items():d[k]=max(d[k],math.ceil(v) if k in ('calls','tokens') else v)
        return Cost(**d)
    def choose(self,actions,headroom,available=(),excluded=(),attempts=None,active_niches=()):
        """Finite-horizon model: probability of at least one labelled success
        minus explicit normalized cost. Assumes stationary conditional Bernoulli
        outcomes; not a theorem about vulnerability recall or audit completeness."""
        attempts=attempts or {};available=frozenset(available);excluded=set(excluded)
        actions=[a.model_copy(update={'cost':self.expected_cost(a)}) for a in actions if a.id not in excluded]
        actions=[a for a in actions if a.cost.feasible(headroom)]
        actions.sort(key=lambda a:(a.niche in active_niches,attempts.get(a.id,0),a.id));actions=actions[:self.config.max_proposals]
        feasible=[a for a in actions if set(a.prerequisites)<=available]
        if not feasible:return None,{'reason':'no_feasible_action'}
        if self.config.kind=='hybrid' and not all(self.stats.get(a.family,Posterior()).labels>=self.config.min_labels for a in feasible):
            chosen=min(feasible,key=lambda a:(a.niche in active_niches,attempts.get(a.id,0),0 if a.operator=='discover' else 1,a.id))
            return chosen,{'reason':'uncalibrated_diversity_baseline','labels':{a.family:self.stats.get(a.family,Posterior()).labels for a in feasible}}
        start={a.family:self.distribution(a) for a in actions};denom={k:max(float(v),1e-9) for k,v in headroom.items() if v is not None}
        objective=self.config.objective
        if objective=='auto':objective='distinct_findings' if feasible[0].domain in ('security','solidity','smart_contract_security') else 'first_success'
        def penalty(a):return self.config.cost_weight*sum(v/denom[k] for k,v in a.cost.model_dump().items() if k in denom)
        def reward(a):
            s=self.stats.get(a.family,Posterior())
            return (s.reward_sum+1)/(s.successes+1) if objective=='distinct_findings' else 1.
        def score(a,depth,b,ready,used,posterior):
            alpha,beta=posterior[a.family];p=alpha/(alpha+beta);new_budget=a.cost.consume(b);new_ready=ready|set(a.produces);new_used=used|{a.id}
            failure=search(depth-1,new_budget,new_ready,new_used,{**posterior,a.family:(alpha,beta+1)})
            # A successful discovery can enable a complementary action; generic
            # first-success tasks stop at success, broad audits retain marginal utility.
            success=search(depth-1,new_budget,new_ready|set(a.produces_on_success),new_used,{**posterior,a.family:(alpha+1,beta)}) if objective=='distinct_findings' else 0.
            return p*(reward(a)+success)+(1-p)*failure-penalty(a),p
        def search(depth,b,ready,used,posterior):
            if depth<=0:return 0.
            best=0.
            for a in actions:
                if a.id in used or not set(a.prerequisites)<=ready or not a.cost.feasible(b):continue
                best=max(best,score(a,depth,b,ready,used,posterior)[0])
            return best
        scores=[]
        for a in feasible:
            value,p=score(a,self.config.lookahead,headroom,available,set(),start);scores.append((value,a,p))
        scores.sort(key=lambda x:(-x[0],x[1].niche in active_niches,attempts.get(x[1].id,0),x[1].id))
        best,chosen,p=scores[0]
        detail={'reason':'bounded_bayesian_selection','expected_utility':best,'prior_or_posterior_success':p,'lookahead':self.config.lookahead,'scores':[{'id':a.id,'operator':a.operator,'score':s,'p':prob,'posterior':list(start[a.family])} for s,a,prob in scores],'objective':objective,'assumptions':'Stationary conditional family outcomes; additive distinct-finding utility assumes adjudicated novelty and ignores unknown correlation. This is not a calibrated recall guarantee.'}
        if best<=0 and all(self.stats.get(a.family,Posterior()).labels>=self.config.min_labels for a in feasible):return None,detail|{'reason':'nonpositive_expected_value'}
        return chosen,detail
