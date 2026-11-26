# AARSA 10.0.0 — interprocedural data-flow and scaled exploit planning

V10 turns the earlier may-effects summaries into an integrated, compiler-grounded interprocedural abstract data-flow engine and connects those results to evidence-aware smart-contract test-time scaling. It does not add symbolic execution and does not claim that static analysis alone establishes a vulnerability.

## Interprocedural data-flow engine

`interprocedural_dataflow.py` analyzes source-matched Solidity compiler ASTs and materializes:

- declaration, expression, environment, return and sink nodes;
- explicit assignment, expression, actual-to-formal, function-return and return-to-callsite edges;
- bounded call-string matching for caller-originated facts;
- conservative ambient storage/environment propagation;
- explicit control-dependency candidates;
- public/external parameter, authority-context, transaction-value, environment and persistent-state sources;
- state-write, external-interaction, security-guard and branch-condition sinks;
- replayable source-to-sink edge witnesses, call records, per-function summaries, statistics and unknown effects.

The fixed point propagates abstract origin identities rather than concrete values. It never invokes an SMT solver, enumerates concrete EVM paths or forks state. Dynamic dispatch, storage aliases, assembly, path predicates and numeric constraints remain unknown or model-relative. Context depth, facts, nodes, edges and materialized paths are bounded and incomplete results are labeled.

`protocol_graph` exposes `dataflow_nodes`, `dataflow_edges`, `dataflow_calls`, `dataflow_facts`, `dataflow_paths`, `dataflow_summaries` and `dataflow_unknowns`. The overview reports convergence and analysis statistics.

## Exploit-plan synthesis and RSA diversity

`exploit_synthesis.py` converts only compiler-grounded semantic surfaces and abstract source-to-sink witnesses into structured local-test hypotheses. Families include reentrant state observation, delegatecall control, asset/accounting mismatch, authority transitions, attacker-influenced state/interactions, guard boundaries and lifecycle branches.

Each candidate carries:

- target and evidence identity;
- actor and transaction model;
- an action skeleton;
- an obligation-specific oracle and paired negative control;
- mutation axes spanning actors, ordering, callbacks, values, lifecycle and state regions;
- a Pareto vector and an authority label that requires execution.

RSA-style rounds combine candidates only when target/state identities are compatible. Children preserve parent evidence, compare both oracles, increase state/mutation novelty, and never supersede parents without execution. Rejected combinations and reasons remain visible.

## A1X-style test-time scaling

The scaling plan implements the attached methodology's substantive controls:

- admission requires a grounded semantic surface or data-flow witness;
- lanes are diverse by mechanism and mutation axis, not temperature or wording;
- blind independence is declared until structured synthesis;
- each lane receives a bounded question, evidence contract and stop/pivot rule;
- selection uses a Pareto frontier over evidence, reachability, consequence, state novelty and test cost with mechanism quotas;
- marginal gains are recorded by round;
- scaling stops when compatible novelty disappears and should continue at runtime only while evidence, reached states, mechanisms or resolved constraints improve.

The `contextual_v9` investigation frontier now receives the synthesized exploit candidates as bounded execution questions. The security methodology directs agents to use data-flow paths as navigation, inspect unknowns, execute every child, retain parents/refutations and avoid symbolic execution by default.

## Limits

- This is abstract data-flow, not concrete execution, symbolic execution, a complete alias analysis or a sound dynamic-dispatch model.
- A synthesized plan is not exploit code, a reproduced exploit, a vulnerability finding or a live-deployment applicability claim.
- Static source-to-sink reachability may overapproximate infeasible paths and underapproximate unsupported language/runtime behavior.
- Autonomous effectiveness, precision, recall and test-time-scaling gains require independent multi-protocol evaluation with real toolchains and adjudicated ground truth.
- Local simulations and pinned authorized forks remain the only permitted adversarial execution boundary; no live transactions or funds are used.
