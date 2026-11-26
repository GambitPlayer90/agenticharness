# AARSA 11.0.0 — deep semantic analysis and execution-fed exploit synthesis

V11 targets difficult, compositional smart-contract failures without adding symbolic execution. It generalizes reusable security properties rather than encoding incidents, deployed addresses, protocol-specific constants or known exploit signatures.

## Interprocedural and control-flow analysis

- Call/return-aware origin propagation retains bounded call strings and matched returns.
- Storage reads and writes carry struct-field and mapping-index paths through source-to-sink witnesses.
- Different literal indices and struct fields are classified as disjoint; dynamic indices remain explicit may-aliases.
- Compiler-exact and receiver-type/name/arity dispatch candidates remain separate from unresolved dynamic calls.
- Structural CFGs now include dominators, post-dominators, immediate relations, control dependencies, natural loops and cyclic-region summaries.
- Unknown calls, dynamic indices, unsupported assembly behavior and bounded convergence remain visible.

## Reusable hard-bug obligations

The compiler-grounded semantic layer derives investigation obligations for:

- cached or stored derived values diverging from canonical post-operation state;
- repeated low-magnitude precision loss and rounding-direction bias;
- semantically equivalent settlement paths producing different state or value;
- complete binding of caller-controlled composite identities before asset commitment;
- permissionless creation composed with an asset-bearing consumer;
- repeatable producer/consumer state cycles;
- forward/inverse round trips that create realizable value;
- proxy initialization, implementation and storage-layout compatibility.

Boundary recipes include exact divisor neighbors, denominator-relative values, minimum nonzero liquidity, imbalance states and repetition counts. These are protocol-independent test generators, not incident templates.

## Solidity, Yul, bytecode and proxy surfaces

- Numeric operations, conversions and named rounding helpers are indexed with types, literals, loop depth and source provenance.
- Inline Yul records storage, transient-storage, call, delegatecall, creation, hashing and termination effects.
- Deployed bytecode is boundedly decoded into selectors, sensitive effects, basic blocks, fallthrough/constant-jump edges and explicit dynamic jumps.
- Compiler storage layouts are compared at slot/offset/type boundaries and possible proxy collisions become test obligations.
- Public/external entrypoints and state transitions are materialized for autonomous investigation.

## Executable exploit synthesis and test-time scaling

The exploit population now includes cached-state divergence, precision-drift amplification, composite-identity substitution, attacker-created counterparties, state-cycle value drift, round-trip value creation, alternative-settlement asymmetry and proxy-storage corruption.

`security_scale` can:

- expose semantic boundaries and the current static population;
- generate a concrete Foundry harness containing positive and causal-control sequences;
- execute that harness through the managed local experiment boundary;
- record state fingerprints and replay provenance;
- update evidence, reachability, state novelty and test cost in a mechanism-diverse Pareto frontier;
- greedily remove positive steps and reduce repetitions while a counterexample observation persists.

RSA remains compatibility-gated. Parents are preserved, mechanism quotas prevent collapse, children are never promoted on wording novelty alone, and execution feedback does not become a finding without replay and adjudication.

## Deliberate limits

- There is no symbolic execution, path-condition solver or claim of feasible-path completeness.
- Bytecode stack/value reconstruction is not a sound decompiler or EVM proof system.
- Static obligations and generated tests can be false positives or miss unsupported behavior.
- A failing local assertion is a counterexample candidate, not proof of live applicability, impact or bounty eligibility.
- Precision, recall and comparative autonomous-auditor performance remain unmeasured until an independent multi-protocol benchmark is run.
