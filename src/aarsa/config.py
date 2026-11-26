from __future__ import annotations
import os
import tomllib
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .study_schema import StudyPlan

class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

class ProviderConfig(Model):
    kind: Literal["openai", "responses", "anthropic", "codex", "opencode", "local_prefix", "demo"] = "openai"
    model: str = ""
    base_url: str = "https://api.openai.com/v1"
    key_env: str = "OPENAI_API_KEY"
    reasoning_effort: str | None = None
    temperature: float | None = Field(None, ge=0, le=2)
    sampling_seed: int | None = None
    tool_protocol: Literal["auto", "native", "structured"] = "auto"
    stream_usage: bool = True
    concurrency_limit: int | None = Field(None, ge=1, le=64)
    requests_per_minute: int | None = Field(None, ge=1, le=100000)
    tokens_per_minute: int | None = Field(None, ge=1)
    # Some OpenAI-compatible gateways accept max_tokens even with reasoning effort.
    token_field: Literal["auto", "max_tokens", "max_completion_tokens"] = "auto"
    timeout: float = Field(120, gt=0)
    streaming: bool = True  # ordinary conversational output; workers retain structured completions
    # Explicit tokenizer: never guess an opaque gateway's tokenizer.
    tokenizer: str = "bytes"  # bytes or tiktoken:<encoding>
    context_window: int | None = Field(None, ge=2048)
    max_attempts: int = Field(2, ge=1, le=5)
    retry_base_seconds: float = Field(0.5, ge=0, le=10)
    request_overhead_tokens: int = Field(64, ge=0, le=4096)
    input_price_per_million: float | None = Field(None, ge=0)
    output_price_per_million: float | None = Field(None, ge=0)
    # CLI subprocess providers can access host resources. Explicit opt-in only.
    trust_external_cli: bool = False
    cli_executable: str | None = None
    # Experimental s1-style visible-prefix continuation on a compatible local
    # /completions server; never used for opaque hosted reasoning.
    prefix_template: str = "{system}\n\n{prompt}\n<think>"
    reasoning_end: str = "</think>"
    wait_suffix: str = "\nWait"
    min_reasoning_tokens: int = Field(512, ge=1)
    prefix_chunk_tokens: int = Field(512, ge=32)
    prefix_answer_tokens: int = Field(1024, ge=128)
    prefix_interventions: int = Field(3, ge=0, le=16)
    @model_validator(mode="after")
    def check_url(self):
        from urllib.parse import urlparse
        import re
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", self.key_env):
            raise ValueError("key_env must name an environment variable, not contain an API key")
        if self.tokenizer not in ("bytes","calibrated") and (not self.tokenizer.startswith("tiktoken:") or not self.tokenizer.split(":",1)[1]):
            raise ValueError("tokenizer must be bytes, calibrated or tiktoken:<encoding>")
        u = urlparse(self.base_url)
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.query or u.fragment:
            raise ValueError("base_url must be an HTTP(S) endpoint without embedded credentials, query or fragment")
        if u.scheme == "http" and u.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("plain HTTP is allowed only on loopback")
        if self.kind == "local_prefix":
            if u.hostname not in ("localhost", "127.0.0.1", "::1"):
                raise ValueError("local_prefix is limited to a compatible loopback inference server")
            if not self.reasoning_end or not self.wait_suffix or "{system}" not in self.prefix_template or "{prompt}" not in self.prefix_template:
                raise ValueError("invalid prefix continuation template or delimiter")
        return self

class RSAConfig(Model):
    population: int = Field(8, ge=1, le=64)
    parents: int = Field(3, ge=1, le=64)
    generations: int = Field(6, ge=1, le=64)
    min_generations: int = Field(2, ge=1)
    blind: int = Field(2, ge=0)
    max_population: int = Field(16, ge=1, le=64)
    adaptive: bool = True
    diversity: bool = True
    archive: bool = True
    stagnation: int = Field(2, ge=1)
    seed: int = 42
    novelty_threshold: float = Field(0.70, ge=0.4, le=1)
    targeted: bool = True
    min_progress_per_10k_tokens: float = Field(0.02, ge=0)
    exploration_fraction: float = Field(0.25, ge=0.1, le=1)
    # Separate pure RSA from the research extensions.
    answer_comparison: bool = True
    adaptive_roles: bool = True
    schedule: Literal["generational", "pipelined", "orchestrated"] = "generational"
    orchestration_steps: int = Field(6, ge=1, le=32)
    # Interactive primary-first extension; pure benchmark modes leave this false.
    progressive: bool = False
    @model_validator(mode="after")
    def validate_sizes(self):
        if self.schedule=="pipelined" and self.adaptive:raise ValueError("experimental pipelined scheduling requires fixed width (rsa.adaptive=false)")
        if not self.parents <= self.population <= self.max_population or self.blind >= self.population or self.min_generations > self.generations:
            raise ValueError("require parents <= population <= max_population, blind < population, min_generations <= generations")
        return self

class BudgetConfig(Model):
    calls: int = Field(180, ge=1)
    tokens: int = Field(2_000_000, ge=1)
    seconds: float = Field(1800, gt=0)
    dollars: float | None = Field(None, gt=0)
    concurrency: int = Field(4, ge=1, le=64)
    output_tokens: int = Field(4096, ge=256)
    role_output_tokens: dict[str, int] = Field(default_factory=dict)
    # Optional per-session attempt ceilings. Retries count too.
    role_calls: dict[str, int] = Field(default_factory=dict)
    # Shared endpoint dispatch spacing (seconds), independent of concurrency.
    min_request_interval: float = Field(0, ge=0, le=60)
    @model_validator(mode="after")
    def role_limits(self):
        if any(not 256 <= v <= self.output_tokens for v in self.role_output_tokens.values()):
            raise ValueError("role output limits must be between 256 and output_tokens")
        if any(not isinstance(v,int) or v<0 for v in self.role_calls.values()):
            raise ValueError("role call limits must be nonnegative integers")
        return self

class ContextConfig(Model):
    initial_tokens: int = Field(16000, ge=2048)
    max_tokens: int = Field(64000, ge=2048)
    result_chars: int = Field(10000, ge=500)
    skill_loading: Literal["strict", "paged"] = "strict"
    max_turns: int = Field(8, ge=1, le=128)
    max_actions: int = Field(4, ge=1, le=16)
    @model_validator(mode="after")
    def sizes(self):
        if self.initial_tokens > self.max_tokens:
            raise ValueError("initial context must not exceed maximum")
        return self

class InteractiveConfig(Model):
    """Interactive policy is separate from headless/research configurations."""
    auto_route: bool = True
    primary_first: bool = True
    manual_scale: bool = False  # set by /rsa; /mode adaptive restores automatic defaults
    # Safe practical defaults. /mode deep or /investigate can opt into more.
    population: int = Field(3, ge=2, le=16)
    max_population: int = Field(5, ge=2, le=32)
    generations: int = Field(3, ge=1, le=12)
    initial_context: int = Field(8000, ge=2048)
    max_context: int = Field(24000, ge=2048)
    agent_turns: int = Field(12, ge=1, le=128)
    worker_turns: int = Field(5, ge=1, le=128)
    max_calls: int = Field(40, ge=1)
    max_tokens: int = Field(400000, ge=2048)
    max_seconds: float = Field(600, gt=0)
    concurrency: int = Field(2, ge=1, le=16)
    min_request_interval: float = Field(.25, ge=0, le=60)
    scout_calls: int = Field(4, ge=0)
    review_calls: int = Field(6, ge=0)
    comparison_calls: int = Field(8, ge=0)
    @model_validator(mode="after")
    def validate_policy(self):
        if self.population>self.max_population or self.initial_context>self.max_context:
            raise ValueError("invalid interactive population/context range")
        return self

class MCPServerConfig(Model):
    command: str
    args: list[str] = Field(default_factory=list, max_length=100)
    allowed_tools: list[str] = Field(default_factory=list, max_length=100)
    env_names: list[str] = Field(default_factory=list, max_length=32)
    protocol_version: Literal["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"] = "2025-11-25"
    @model_validator(mode="after")
    def validate_server(self):
        import re
        if not re.fullmatch(r"[A-Za-z0-9_.+-]{1,80}", self.command) or self.command in (".", ".."):
            raise ValueError("MCP command must be an executable basename")
        if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", x) for x in self.env_names):raise ValueError("invalid MCP environment variable name")
        if any(not x or len(x)>256 for x in self.allowed_tools):raise ValueError("invalid MCP tool name")
        return self

class ToolConfig(Model):
    execution: Literal["disabled", "bubblewrap", "trusted"] = "disabled"
    # configured: task-level permission envelope only. interactive: additionally
    # require a durable allow-once / allow-session decision for risky operations.
    approval_mode: Literal["configured", "interactive"] = "configured"
    approval_timeout: float = Field(900, gt=0, le=86400)
    allowed_commands: list[str] = Field(default_factory=list)
    allow_edits: bool = True
    enabled_cartridge_tools: list[str] = Field(default_factory=list)
    # Discovery is non-executing. Running tools still requires explicit permission.
    tool_dirs: list[str] = Field(default_factory=list)
    mcp_servers: dict[str,MCPServerConfig] = Field(default_factory=dict,max_length=32)
    web_enabled: bool = True
    web_fetch_enabled: bool = True
    web_fetch_calls: int = Field(20, ge=0, le=100)
    web_fetch_max_bytes: int = Field(4_000_000, ge=1024, le=16_000_000)
    web_fetch_timeout: float = Field(25, gt=0, le=120)
    web_search_provider: Literal["disabled", "brave", "searxng"] = "disabled"
    web_search_url: str = ""
    web_search_key_env: str = "BRAVE_SEARCH_API_KEY"
    web_search_limit: int = Field(8, ge=1, le=50)
    web_search_calls: int = Field(12, ge=0, le=1000)
    @model_validator(mode="after")
    def validate_web(self):
        import re
        from urllib.parse import urlsplit
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",self.web_search_key_env):
            raise ValueError("web_search_key_env must be an environment variable name")
        if self.web_search_provider=="searxng" and not self.web_search_url:
            raise ValueError("SearXNG requires web_search_url")
        if self.web_search_url:
            u=urlsplit(self.web_search_url)
            if u.scheme not in ("https","http") or not u.hostname or u.username or u.password or u.query or u.fragment:
                raise ValueError("invalid search service URL")
            if u.scheme=="http" and u.hostname not in ("localhost","127.0.0.1","::1"):
                raise ValueError("HTTP search service must be loopback")
        if self.web_search_provider=="brave" and self.web_search_url:
            raise ValueError("Brave uses its fixed API endpoint; do not override it")
        return self
    timeout: float = Field(60, gt=0)
    max_output_bytes: int = Field(2_000_000, ge=1024)
    max_file_bytes: int = Field(2_000_000, ge=1024)
    max_workspace_bytes: int = Field(100_000_000, ge=1024)
    # Generated build products are not source. The original artifacts are pinned
    # separately for read-only indexing; they are not replayed into checkouts.
    generated_policy: Literal["auto", "keep"] = "auto"
    max_build_info_bytes: int = Field(32_000_000, ge=1024, le=128_000_000)
    max_build_info_total: int = Field(64_000_000, ge=1024, le=512_000_000)
    ignore: list[str] = Field(default_factory=lambda: [".git", ".aarsa", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".env", ".env.*", "*.pem", "*.key", ".ssh"])

class VerifyConfig(Model):
    enabled: bool = True
    finalists: int = Field(2, ge=1, le=16)
    adversarial: bool = True
    max_review_passes: int = Field(2, ge=1, le=4)
    checks: list[list[str]] = Field(default_factory=list)
    oracle_repeats: int = Field(1, ge=1, le=4)
    decisive_oracle: bool = False
    # Explicit user-owned test files/globs in addition to argv path inference.
    protected_paths: list[str] = Field(default_factory=list)
    # Optional separately mounted, immutable grader directory.
    oracle_directory: str | None = None
    agentic: bool = True
    experiment_turns: int = Field(2, ge=0, le=8)
    @model_validator(mode="after")
    def valid(self):
        if any(not c or not c[0] for c in self.checks):
            raise ValueError("checks must be nonempty argv arrays")
        if self.decisive_oracle and not self.checks:
            raise ValueError("decisive_oracle requires configured checks")
        return self

class SelectionConfig(Model):
    comparative: bool = True
    finalists: int = Field(4, ge=1, le=8)
    # Calls and tokens retained for the final review/comparison phase.
    reserve_fraction: float = Field(0.20, ge=0, le=0.5)
    reserve_calls: int = Field(24, ge=0, le=128)
    # Final synthesis is optional: by default the actual selected answer is preserved.
    synthesize: bool = False
    result_policy: Literal["auto", "single", "discoveries"] = "auto"
    # When the comparison budget cannot cover everyone, label the result as provisional.
    broad_coverage: bool = True
    screen_group_size: int = Field(6, ge=3, le=12)
    compare_baselines: bool = False

class SkillConfig(Model):
    roots: list[str] = Field(default_factory=lambda: ["~/.agents"])
    active: list[str] = Field(default_factory=list)

class SecurityConfig(Model):
    # Scope is a coverage/reporting selection, not a new permission boundary.
    # Empty means every pinned Solidity/Vyper/Yul source. No inferred exclusions.
    review_scope: list[str] = Field(default_factory=list, max_length=256)
    full_review: bool = False
    profile: Literal["quick", "deep", "maximum", "benchmark", "custom"] = "deep"
    # Security-specific allocation remains inside the cartridge. These values
    # divide the user's existing budget; they never grant additional calls.
    phase_budget: dict[str, float] = Field(default_factory=lambda: {
        "model": 0.20, "exploration": 0.30, "experiments": 0.30,
        "falsification": 0.10, "validation": 0.10,
    })
    minority_reserve_fraction: float = Field(0.20, ge=0, le=0.5)
    sequence_beam_width: int = Field(16, ge=2, le=128)
    sequence_max_depth: int = Field(12, ge=1, le=64)
    max_execution_steps: int = Field(256, ge=1, le=2048)
    independent_replays: int = Field(1, ge=1, le=4)
    plateau_window: int = Field(3, ge=2, le=12)
    plateau_epsilon: float = Field(0.01, ge=0, le=0.25)
    @model_validator(mode="after")
    def validate_scope(self):
        from pathlib import PurePosixPath
        for value in self.review_scope:
            p=PurePosixPath(value)
            if not value.strip() or len(value)>1024 or p.is_absolute() or '..' in p.parts or '\x00' in value or '\\' in value or any(x in value for x in '*?[]'):
                raise ValueError('review_scope entries must be exact workspace-relative files or directories (no globs)')
        required = {"model", "exploration", "experiments", "falsification", "validation"}
        if set(self.phase_budget) != required or any(type(value) not in (int, float) or not 0 <= value <= 1 for value in self.phase_budget.values()):
            raise ValueError("security.phase_budget must contain bounded model/exploration/experiments/falsification/validation fractions")
        if abs(sum(self.phase_budget.values()) - 1.0) > 1e-9:
            raise ValueError("security.phase_budget fractions must sum to 1")
        return self

class PolicyConfig(Model):
    kind: Literal["classic", "bayesian", "hybrid", "contextual", "contextual_v8", "contextual_v81", "contextual_v9"] = "classic"
    prior: tuple[float,float] = (1.0,1.0)
    lookahead: int = Field(2,ge=1,le=3)
    max_proposals: int = Field(12,ge=2,le=24)
    max_rollouts: int | None = Field(None,ge=1,le=4096)
    cost_weight: float = Field(0.05,ge=0,le=10,allow_inf_nan=False)
    min_labels: int = Field(5,ge=1,le=10000)
    transfer_dataset: str | None = Field(None,min_length=1,max_length=100)
    objective: Literal["auto","first_success","distinct_findings"] = "auto"
    @model_validator(mode="after")
    def validate_prior(self):
        import math
        if any(not math.isfinite(x) or x<=0 for x in self.prior):raise ValueError("beta priors must be finite and positive")
        return self

class Config(Model):
    offline: bool = False
    study: StudyPlan | None = None
    provider: ProviderConfig = Field(default_factory=ProviderConfig)
    scout_provider: ProviderConfig | None = None
    verifier_provider: ProviderConfig | None = None
    worker_providers: list[ProviderConfig] = Field(default_factory=list, max_length=16)
    focused_provider: ProviderConfig | None = None
    fallback_providers: list[ProviderConfig] = Field(default_factory=list, max_length=8)
    rsa: RSAConfig = Field(default_factory=RSAConfig)
    policy: PolicyConfig = Field(default_factory=PolicyConfig)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    context: ContextConfig = Field(default_factory=ContextConfig)
    interactive: InteractiveConfig = Field(default_factory=InteractiveConfig)
    tools: ToolConfig = Field(default_factory=ToolConfig)
    verify: VerifyConfig = Field(default_factory=VerifyConfig)
    selection: SelectionConfig = Field(default_factory=SelectionConfig)
    skills: SkillConfig = Field(default_factory=SkillConfig)
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    cartridge: str = "general"
    mode: Literal["direct", "balanced", "deep", "extreme", "adaptive", "best_of", "sequential", "rsa", "odsa"] = "adaptive"
    scouts: bool = True
    interventions: bool = True
    text_baseline: Literal["none", "rsa", "direct", "best_of", "sequential"] = "none"
    @model_validator(mode="after")
    def study_permissions(self):
        if self.study is not None:
            t = self.tools
            providers = [self.provider, *self.worker_providers, *self.fallback_providers,
                         self.scout_provider, self.verifier_provider, self.focused_provider]
            if self.cartridge not in ('security', 'solidity') or tuple(self.security.review_scope) != self.study.scope:
                raise ValueError('study plan requires matching security domain and exact review scope')
            if t.execution != 'disabled' or t.allowed_commands or t.allow_edits or t.web_enabled or t.web_fetch_enabled or t.web_search_provider != "disabled" or t.mcp_servers:
                raise ValueError('study mode is read-only; clear the study plan before changing permissions')
            if any(p and p.kind in ('codex', 'opencode') for p in providers):
                raise ValueError('study mode does not use external CLI providers')
            if self.text_baseline != "none" or self.policy.transfer_dataset is not None:
                raise ValueError("study requires agentic evidence collection and no transferred calibration")
            if self.verify.checks or self.verify.decisive_oracle:
                raise ValueError('study mode does not execute oracle commands')
        return self

    @model_validator(mode="before")
    @classmethod
    def normalize_domain(cls, value):
        if isinstance(value, dict):
            value = dict(value)
            if "domain" in value:
                domain = value.pop("domain")
                if "cartridge" in value and value["cartridge"] != domain:
                    raise ValueError("domain and legacy cartridge disagree")
                value["cartridge"] = domain
            if value.get("cartridge") == "smart_contract_security":
                value["cartridge"] = "security"
        return value

    def validate_runtime(self):
        self.study_permissions()
        if self.offline and self.cartridge not in ("general","coding","security","solidity","math","research"):
            raise ValueError("Offline demo permits only built-in cartridges.")
        if self.offline and (any(p and p.kind != "demo" for p in (self.provider,self.scout_provider,self.verifier_provider,self.focused_provider,*self.worker_providers,*self.fallback_providers)) or self.tools.web_search_provider != "disabled" or self.tools.execution != "disabled"):
            raise ValueError("Offline demo forbids live providers, web search and command execution. Restart without --demo to enable them.")
        for p in (self.provider, self.scout_provider, self.verifier_provider, self.focused_provider,*self.worker_providers,*self.fallback_providers):
            if p is None: continue
            if p.tokenizer.startswith("tiktoken:"):
                from .tokens import estimator
                estimator(p)
            if p.context_window is not None and p.context_window - self.budget.output_tokens < 2048:
                raise ValueError("provider context_window must leave at least 2048 input tokens after output reservation")
            if p.kind != "demo" and not p.model:
                raise ValueError("configure a model (provider.model or --model)")
            if p.kind in ("codex", "opencode") and not p.trust_external_cli:
                raise ValueError("external CLI requires trust_external_cli=true; it is outside the tool sandbox")
            if self.budget.dollars is not None and p.kind != "demo" and (p.input_price_per_million is None or p.output_price_per_million is None):
                raise ValueError("a dollar budget requires input and output pricing for every provider")
        if self.verify.checks and self.tools.execution == "disabled":
            raise ValueError("configured executable checks require explicit execution permission")

PRESETS = {
    "direct": dict(population=1, parents=1, generations=1, min_generations=1, blind=0, adaptive=False, max_population=1),
    "balanced": dict(population=3, parents=2, generations=3, min_generations=2, blind=1, adaptive=False, max_population=3),
    "deep": dict(population=8, parents=3, generations=6, min_generations=2, blind=2, adaptive=True, max_population=16),
    "extreme": dict(population=16, parents=4, generations=8, min_generations=2, blind=3, adaptive=True, max_population=32),
    "adaptive": {},
    "odsa": dict(population=3, parents=2, generations=6, min_generations=1, blind=1, adaptive=True, max_population=5, orchestration_steps=6),
    "best_of": dict(generations=1, min_generations=1, blind=0, adaptive=False, archive=False, diversity=False),
    "sequential": dict(population=1, parents=1, blind=0, adaptive=False, max_population=1, archive=False, diversity=False),
    "rsa": dict(blind=0, adaptive=False, archive=False, diversity=False),
}

def with_mode(c: Config, mode: str) -> Config:
    data = c.model_dump(); data["mode"] = mode
    if mode=="adaptive":
        # Preserve explicit scale when already adaptive; entering from a fixed preset
        # restores adaptive defaults. Benchmarks preserve their supplied scale.
        if c.mode!="adaptive": data["rsa"]=RSAConfig().model_dump()
        data["rsa"]["adaptive"]=True
    else:
        data["rsa"].update(PRESETS[mode])
    data["interactive"]["manual_scale"]=False
    data["rsa"]["schedule"]="orchestrated" if mode=="odsa" else "generational"
    data["scouts"]=True; data["interventions"]=True
    data["rsa"]["archive"]=mode not in ("direct","best_of","sequential","rsa")
    data["rsa"]["diversity"]=mode not in ("direct","best_of","sequential","rsa")
    if mode in ("direct", "best_of", "sequential", "rsa"):
        data["scouts"] = False; data["interventions"] = False
    return Config.model_validate(data)

def load_config(path: Path | None = None) -> Config:
    data = {}
    if path is None:
        env = os.getenv("AARSA_CONFIG")
        path = Path(env).expanduser() if env else Path.home() / ".config/aarsa/config.toml"
        if not path.exists() and not env:
            path = None
    if path is not None:
        with path.open("rb") as f: data = tomllib.load(f)
    mode = data.get("mode", "adaptive")
    if mode not in PRESETS: raise ValueError(f"unknown mode: {mode}")
    merged = dict(PRESETS[mode]); merged.update(data.get("rsa", {})); data["rsa"] = merged
    if mode=="odsa": data["rsa"].setdefault("schedule","orchestrated")
    if mode in ("direct","best_of","sequential","rsa"):
        data.setdefault("scouts",False); data.setdefault("interventions",False)
    c = Config.model_validate(data)
    overrides = {field: os.environ[env] for field, env in {
        "kind":"AARSA_PROVIDER", "model":"AARSA_MODEL", "base_url":"AARSA_BASE_URL",
        "key_env":"AARSA_KEY_ENV", "reasoning_effort":"AARSA_REASONING_EFFORT",
        "token_field":"AARSA_TOKEN_FIELD"}.items() if os.environ.get(env)}
    if overrides:
        values = c.model_dump(); values["provider"].update(overrides); c = Config.model_validate(values)
    return c


def offline_config(cfg):
    data=cfg.model_dump();data.update(offline=True,provider={"kind":"demo","model":"offline-fixture"},scout_provider=None,verifier_provider=None,focused_provider=None,worker_providers=[],fallback_providers=[])
    if data["cartridge"] not in ("general","coding","security","solidity","math","research"):data["cartridge"]="general"
    data["tools"].update(execution="disabled",allowed_commands=[],web_search_provider="disabled",web_search_url="",web_enabled=False,web_fetch_enabled=False,enabled_cartridge_tools=[],mcp_servers={})
    data["verify"].update(checks=[],decisive_oracle=False)
    return Config.model_validate(data)
