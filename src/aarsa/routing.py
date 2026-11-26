"""Conservative interactive routing and compute policy.

Never infer permission to read a repository from a greeting, discussion, or
ambiguous follow-up. Explicit /agent, /investigate, /chat always override auto.
Headless benchmarks retain their original compute settings.
"""
from __future__ import annotations
import re
from dataclasses import dataclass
from .config import Config, with_mode

@dataclass(frozen=True)
class Route:
    lane: str
    reason: str
    task: str | None = None

# We intentionally prefer an answer/clarification to an unwanted expensive run.
# Match affirmative requests, not the mere presence of a security keyword.
_SOCIAL = re.compile(r"^(?:hi|hello|hey|hiya|good (?:morning|evening|afternoon)|thanks|thank you|cheers|how are you|what can you do|who are you)\b",re.I)
_META = re.compile(r"\b(?:are you ready|ready\s*\?|what (?:happened|did you (?:find|do|learn)|have you (?:found|done))|what(?:'s| is) (?:the )?(?:status|result|progress)|how did (?:it|that) go|why did (?:it|you)|how many (?:tokens|calls)|can we discuss|what do you think|do you understand|tell me about|do you agree|how would you|what would you|shall we|are we going to|we (?:are|will|plan to|want to) (?:going to |gonna )?|we're (?:going to|gonna)|i (?:am|was) (?:going to|gonna)|before we|not yet|don't (?:start|run|audit)|do not (?:start|run|audit))\b",re.I)
_WEB = re.compile(r"\b(?:search (?:the )?(?:web|internet|online)|look up|browse (?:the )?(?:web|internet)|find (?:online|on the web)|web search|research online)\b",re.I)
_TOOLS = re.compile(r"\b(?:which|what|where|find|list|locate|check|discover|detect|show)\b.{0,100}\b(?:installed|on my machine|on my system|on my laptop|toolchain|auditing tools|tools (?:are |do i have )?available|foundry|forge|slither|medusa|echidna|halmos|wake)\b",re.I)
_REPO = re.compile(r"\b(?:this|current|local|my|our|the)\s+(?:(?:smart contract|solidity|rust|python|source)\s+)?(?:repo(?:sitory)?|codebase|project|workspace|file|contract|function|module|folder|directory|tests?)\b|(?<!\w)@[^\s]+|\b[\w./-]+\.(?:sol|py|rs|js|ts|go|c|cpp|md|toml|json|vy|move|clar)\b",re.I)
_ACT = re.compile(r"^(?:please\s+|now\s+|can you\s+|could you\s+|i want you to\s+|i need you to\s+|let'?s\s+|go ahead and\s+)*(?:read|inspect|explain|review|analy[sz]e|check|find|list|trace|run|execute|test|build|compile|implement|write|edit|fix|refactor|add|remove|search|locate|debug|investigate|audit|perform|start|conduct|solve|compare|prove|create|use|revisit)\b",re.I)
_HARD = re.compile(r"\b(?:vulnerabilit(?:y|ies) (?:detection|research|analysis)|find (?:all |any |critical |high[- ]severity |security |smart contract )*(?:vulnerabilities|security bugs|exploitable bugs)|detect (?:security |smart contract )?vulnerabilities|security audit|bug bounty hunt|deep (?:audit|investigation|analysis|research)|comprehensive (?:audit|investigation|review)|full (?:audit|vulnerability analysis)|complex (?:reasoning|problem|task)|formal(?:ly)? (?:verify|verification)|exhaustive (?:analysis|search)|recursive self.aggregation)\b",re.I)
_SECURITY = re.compile(r"\b(?:vulnerabilit|security audit|bug bounty|smart contract security|exploitability|audit (?:this|the|our|my))",re.I)
_QUESTION = re.compile(r"^(?:what|why|how|when|where|which|who|is|are|am|does|do|did|can|could|would|should|will|may)\b",re.I)
_MENTION = re.compile(r"(?<!\S)\$[\w.\-/]+(?=\s|$)")

def choose_route(text:str, *, explicit:str|None=None, history=(), project=True, skill_names=None,semantic=False)->Route:
    if explicit:
        return Route(explicit, 'explicit user command')
    t=' '.join(text.strip().split())
    if not t:return Route('conversation','empty or conversational message')
    # A confirmation is meaningful only if it follows a user-authored request.
    # Never treat an assistant proposal or a repository string as authorization.
    if re.fullmatch(r"(?:yes[, ]+)?(?:go ahead|proceed|start|continue|do it)(?: (?:with )?(?:the |our )?(?:audit|investigation|review))?[.! ]*",t,re.I):
        last_user=next((x.get('content','') for x in reversed(history) if x.get('role')=='user'), '')
        if last_user and last_user!=t:
            earlier=choose_route(last_user,project=project,skill_names=skill_names)
            # Prior imperative may have been executed already. Only repeat it if
            # the immediately preceding assistant explicitly sought confirmation.
            last=history[-1] if history else {}
            if last.get('role')=='assistant' and re.search(r'\b(?:confirm|shall i|should i|would you like me to|ready to (?:start|begin))\b',last.get('content',''),re.I) and earlier.lane in ('agent','rsa'):
                return Route(earlier.lane,'confirmed previous user request',last_user)
        if re.search(r'\b(?:audit|investigation|review)\b',t,re.I) and project:
            return Route('rsa','explicit request to proceed with the local investigation')
        return Route('conversation','ambiguous confirmation; clarify before executing')
    # Greetings with an actual imperative after the greeting still route normally.
    t2=re.sub(r"^(?:hi|hello|hey|okay|ok|thanks)(?:\s+(?:buddy|mate|sir|aarsa))?\s*[,!.:;]+\s*",'',t,flags=re.I)
    actual=bool(_ACT.search(t2))
    marks=[x[1:] for x in _MENTION.findall(t)]
    # Shell variables ($PATH, $HOME) are not skills. Only known IDs are invocations.
    skill=any(x in skill_names for x in marks) if skill_names is not None else any('-' in x or '/' in x for x in marks)
    # Quoted tasks and future planning are not authorization to run them.
    if _META.search(t) and not skill:return Route('conversation','discussion, planning or status follow-up')
    if _SOCIAL.search(t) and not actual:return Route('conversation','social message')
    if _TOOLS.search(t) and re.search(r"\b(?:installed|available|on my (?:machine|system|laptop)|toolchain|auditing tools)\b",t,re.I) and not _HARD.search(t) and not re.search(r'\b(?:run|using|use|execute|compile|test)\b',t,re.I):return Route('tools','local tool discovery; no model or workspace snapshot')
    if _WEB.search(t) and (actual or _QUESTION.search(t)):return Route('web','explicit web research request')
    if semantic and project and re.search(r'\b(?:take another look at|revisit|re.examine|continue (?:looking|reviewing)|look again at)\b',t,re.I) and history:
        return Route('primary','follow-up to earlier authorized project work')
    if semantic and project and actual and re.search(r'\b(?:find|hunt for|detect) (?:a |an |any |all |critical |high.severity |smart contract |security )*(?:bugs?|vulnerabilit(?:y|ies)|flaws)\b',t2,re.I):
        return Route('rsa','explicit difficult local source review request')
    if skill:return Route('rsa' if actual and (_HARD.search(t) or re.search(r'\baudit\b',t,re.I)) else 'agent','explicit skill invocation')
    if (actual or re.match(r"^(?:please )?hunt\b",t2,re.I)) and (_HARD.search(t) or re.search(r"\b(?:find|hunt for|detect) (?:all |any )?(?:bugs|flaws|exploitable flaws)\b",t2,re.I) and _REPO.search(t) or re.search(r'^(?:please |can you |could you |now )*audit\b',t2,re.I)):return Route('rsa','affirmative difficult-task request')
    if re.search(r"\b(?:poem|short story|haiku|joke|email|message)\b",t,re.I) and not _REPO.search(t):return Route("conversation","standalone writing task")
    if actual and (_REPO.search(t) or project and re.match(r'^(?:(?:please|now)\s+|(?:can|could) you\s+)*(?:run|execute|test|build|compile|implement|write|edit|fix|refactor|add|remove|debug|trace|inspect|read|list|check|search|locate|create)\b',t2,re.I)):return Route('agent','ordinary tool-capable task')
    if _REPO.search(t) and _QUESTION.search(t):return Route('agent','question about authorized project')
    if semantic and project and _QUESTION.search(t) and not _REPO.search(t):
        return Route('conversation','ordinary question without a local inspection request')
    if semantic and project:
        # The model can answer or request a constrained inspection in this lane.
        # No population, shell, editing or network access is implicit.
        return Route('primary','primary model may answer or request bounded read-only inspection')
    return Route('conversation','ordinary or ambiguous conversation; no implicit investigation')


def audit_config(cfg:Config)->Config:
    """Explicitly activate the optional security cartridge for one task."""
    from .cartridges import load_cartridge
    return load_cartridge('security').activate(cfg,'audit')


def interactive_config(cfg:Config,route:Route,*,explicit=False)->Config:
    """Construct a bounded per-turn configuration without mutating user presets.

    /investigate forces the RSA lane. In adaptive mode both explicit and
    automatic investigations begin compactly; deep/extreme opt into larger runs.
    Never raise any of the user's configured global limits.
    """
    if route.lane in ('conversation','web'):
        d=cfg.model_dump();d['budget']['calls']=min(d['budget']['calls'],5);d['budget']['tokens']=min(d['budget']['tokens'],80000);d['budget']['concurrency']=1;d['budget']['min_request_interval']=max(cfg.budget.min_request_interval,cfg.interactive.min_request_interval)
        d['context']['initial_tokens']=min(cfg.context.initial_tokens,8000)
        d['context']['max_tokens']=min(cfg.context.max_tokens,16000)
        return Config.model_validate(d)
    if route.lane=='shell':
        d=cfg.model_dump();d['provider']={'kind':'demo','model':'shell-no-inference'};d['worker_providers']=[];d['fallback_providers']=[];d['scout_provider']=None;d['verifier_provider']=None;d['focused_provider']=None;return Config.model_validate(d)
    if route.lane=='primary':
        d=interactive_config(cfg,Route('agent','bounded primary inspection')).model_dump()
        d['rsa']['progressive']=False
        d['tools'].update(execution='disabled',allowed_commands=[],allow_edits=False,web_search_provider='disabled',web_search_url='',enabled_cartridge_tools=[])
        d['verify'].update(checks=[],decisive_oracle=False,oracle_directory=None,protected_paths=[],adversarial=False)
        d.update(worker_providers=[],fallback_providers=[],focused_provider=None,scout_provider=None,verifier_provider=None,scouts=False,interventions=False)
        return Config.model_validate(d)
    if route.lane not in ('agent','rsa'):return cfg
    i=cfg.interactive
    if route.lane=='rsa' and (cfg.interactive.manual_scale or cfg.mode not in ('adaptive','direct','odsa')
                              or cfg.cartridge=='security' and cfg.security.full_review):
        d=cfg.model_dump();d['budget']['min_request_interval']=max(cfg.budget.min_request_interval,i.min_request_interval)
        if cfg.cartridge=='security' and cfg.security.full_review and cfg.mode=='adaptive':d['rsa']['progressive']=bool(i.primary_first)
        return Config.model_validate(d)
    d=(with_mode(cfg,'direct') if route.lane=='agent' else cfg).model_dump()
    b=d['budget'];c=d['context'];r=d['rsa']
    b.update(calls=min(b['calls'],i.max_calls if route.lane=='rsa' else max(i.agent_turns,2)),tokens=min(b['tokens'],i.max_tokens if route.lane=='rsa' else 160000),seconds=min(b['seconds'],i.max_seconds),concurrency=min(b['concurrency'],i.concurrency if route.lane=='rsa' else 1),min_request_interval=max(b['min_request_interval'],i.min_request_interval))
    ceilings={'scout':i.scout_calls,'review':i.review_calls,'compare':i.comparison_calls,'screen':min(4,i.comparison_calls),'synthesis':1}
    b['role_calls']={**b['role_calls'],**{k:min(b['role_calls'].get(k,v),v) for k,v in ceilings.items()}}
    c.update(initial_tokens=min(c['initial_tokens'],i.initial_context),max_tokens=min(c['max_tokens'],i.max_context),max_turns=min(c['max_turns'],i.worker_turns) if route.lane=='rsa' else min(max(c['max_turns'],i.agent_turns),128),max_actions=min(c['max_actions'],3),result_chars=min(c['result_chars'],4000))
    if cfg.skills.active:
        # Preserve the user's configured envelope for mandatory pinned instructions.
        c['max_tokens']=cfg.context.max_tokens
    if route.lane=='rsa':
        n=min(i.population,r['population']) if r['population']>1 else i.population
        m=min(i.max_population,max(n,r['max_population']))
        r.update(population=n,parents=min(2,n),generations=min(i.generations,r['generations']) if r['generations']>1 else i.generations,blind=min(1,n-1),max_population=m,adaptive=True,schedule='generational')
        r['min_generations']=min(2,r['generations']);r['progressive']=bool(i.primary_first and (not explicit or cfg.security.full_review) and cfg.mode=='adaptive');d['mode']='adaptive';d['scouts']=cfg.scouts;d['interventions']=cfg.interventions
        if cfg.mode=='odsa':
            r.update(schedule='orchestrated',orchestration_steps=min(6,cfg.rsa.orchestration_steps),generations=min(6,cfg.rsa.generations),min_generations=1)
            d['mode']='odsa';b['role_calls']['orchestrator']=min(5,b['role_calls'].get('orchestrator',5))
        d['verify']['finalists']=1;d['verify']['max_review_passes']=1;d['verify']['experiment_turns']=min(1,d['verify']['experiment_turns'])
        d['selection'].update(finalists=2,reserve_calls=min(6,d['selection']['reserve_calls']),synthesize=False)
    else:
        # Ordinary file tasks do not need an LLM jury. Keep configured actual tests.
        d['verify']['adversarial']=False;d['selection']['comparative']=False;d['selection']['synthesize']=False
    return Config.model_validate(d)


def unified_config(cfg:Config)->Config:
    """Persist the user-authorized envelope, not the temporary primary cap."""
    return cfg.model_copy(deep=True)

def primary_stage_config(cfg:Config, extension=None)->Config:
    """Bound primary work separately, without destroying the research envelope."""
    d=cfg.model_dump();i=cfg.interactive;b=d['budget'];c=d['context']
    b.update(calls=min(b['calls'],i.max_calls),tokens=min(b['tokens'],i.max_tokens),seconds=min(b['seconds'],i.max_seconds),concurrency=1,min_request_interval=max(b['min_request_interval'],i.min_request_interval))
    c.update(initial_tokens=min(c['initial_tokens'],i.initial_context),max_tokens=min(c['max_tokens'],i.max_context),max_turns=min(i.agent_turns,128),result_chars=min(c['result_chars'],6000))
    if cfg.skills.active:c['max_tokens']=cfg.context.max_tokens
    extension=extension or {}
    for k in ('calls','tokens','seconds'):
        b[k]=min(getattr(cfg.budget,k),b[k]+extension.get(k,0))
    c['max_turns']=min(128,c['max_turns']+int(extension.get('calls',0)))
    return Config.model_validate(d)
