"""General vulnerability-discovery operators, not incident signatures."""
from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class SecurityOperator:
    id: str
    lane: str
    relation: str
    experiment: str
    detects: tuple[str, ...]


OPERATORS = (
    SecurityOperator("split_merge_invariance", "numeric", "one operation and an equal partition should settle equivalently", "compare x with n consecutive x/n operations from one snapshot", ("rounding amplification", "stateful pricing drift")),
    SecurityOperator("cycle_value_conservation", "accounting", "a complete economic round trip must not create realizable value", "execute forward/reverse and repeated cycles while reconciling every asset and liability", ("phantom credit", "repeatable reserve drain")),
    SecurityOperator("path_equivalence", "accounting", "economically equivalent routes should produce equivalent net accounting", "compare direct, routed and cyclic paths with identical endpoints", ("gross-versus-net accounting", "route-dependent settlement")),
    SecurityOperator("representation_equivalence", "accounting", "quoted, cached and transferred representations of value must agree", "compare canonical balances with cached values, quoted assets and actual settlement assets", ("vault donation", "asset denomination mismatch")),
    SecurityOperator("binding_completeness", "identity", "authorization and replay protection must bind the same security-relevant tuple", "mutate one signed, executed, keyed or deduplicated field at a time", ("signature replay", "proof malleability", "instance substitution")),
    SecurityOperator("fresh_actor_equivalence", "lifecycle", "transferred state must preserve checkpoints and obligations for a fresh holder", "repeat through fresh EOAs, contracts, transfers, migrations and CREATE2 addresses", ("checkpoint reset", "historical reward replay")),
    SecurityOperator("transient_state_safety", "temporal", "guards must remain valid at callback-intermediate states", "invoke sensitive transitions before, during and after nested callbacks and deferred settlement", ("debt registration window", "read-only/transient reentrancy")),
    SecurityOperator("deferred_settlement_consistency", "temporal", "post-callback liabilities must be included in decisions made during the callback", "compare eager and deferred accounting paths around flash loans, hooks and liquidation", ("temporary solvency", "mode-transition bypass")),
    SecurityOperator("caller_authenticity", "authorization", "a caller must not self-attest the authority used to control a different principal", "substitute caller, intermediary, module, wallet and callback identities", ("confused deputy", "self-attestation")),
    SecurityOperator("counterparty_substitution", "composition", "caller-selected pools, routers, executors and adapters must be bound to intended instances", "create a fresh counterparty and vary one identity/configuration field while preserving the market domain", ("malicious executor", "attacker-created pool")),
    SecurityOperator("approval_consumption", "composition", "approved assets must be consumed exactly as the accounting assumes", "measure allowance and balance deltas before and after success, failure and alternate execution", ("residual approval", "fake delivery")),
    SecurityOperator("donation_share_consistency", "accounting", "unsolicited balances must not let one holder claim value belonging to others", "donate each supported asset before mint, redeem, harvest and fee actualization", ("share inflation", "double counting")),
    SecurityOperator("boundary_monotonicity", "numeric", "security and pricing functions should be monotone across adjacent integer boundaries", "probe q*d-1, q*d, q*d+1, zero, one, max and decimal-conversion boundaries", ("ceil/floor extraction", "unit mismatch")),
    SecurityOperator("lifecycle_commutativity", "lifecycle", "safe independent transitions should not gain value when reordered or interrupted", "permute initialize, deposit, claim, transfer, migrate, settle and withdraw around epoch boundaries", ("migration discontinuity", "claim ordering")),
    SecurityOperator("permissionless_instance_safety", "composition", "objects created permissionlessly must not make a trusted consumer commit third-party value", "create an instance with adversarial lifecycle parameters and route it through every consumer", ("forced underwriting", "malicious market acceptance")),
    SecurityOperator("governance_temporal_safety", "governance", "governance power and execution must resist same-state acquisition and execution", "test flash-acquired power, zero quorum, missing snapshots and missing delays", ("governance capture", "configuration takeover")),
)

BY_ID = {operator.id: operator for operator in OPERATORS}


def catalog() -> list[dict]:
    return [asdict(operator) for operator in OPERATORS]

