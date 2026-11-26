# AARSA 5.0 — Property-Driven Security Research

V5 extends V4's local research cartridge. It is an interactive research environment, not an autonomous vulnerability scanner or a certification system. Use it only on projects and test environments you are authorized to review.

## Start a session

```sh
pipx install --force .
cd /path/to/authorized/project
aarsa --cartridge security --workspace "$PWD" --review-scope src
```

Select a provider with `/provider`, load your existing skills with `/skills`, and discover your local tools with `/tools`. Use `/audit Review the specified accounting properties and record the evidence and limitations.` for an explicit scoped research task. `--review-scope` can be repeated for several paths. `/agent` is appropriate for narrower questions. `/mode adaptive` retains primary-first scaling, and explicit `/investigate` retains population-first exploration. `/continue` extends the saved investigation with user-authorized resources. The cartridge never grants shell, edit or network permissions by itself.

## Research instruments, not mandatory phases

The security and solidity cartridges expose two new actions and additional `research_query` operations. Records are model interpretations, linked to immutable artifacts; the ledger is not itself proof. Researchers may choose the instruments appropriate to a particular task, rather than completing a fixed checklist.

| Record kind | Intended purpose |
|---|---|
| property | Protocol-specific obligation, specification basis, conditions and units |
| assumption | Explicit claim, basis, conditions and uncertainty |
| state | State, entry/exit, observers and conditions |
| authority | Authority, acquisition, permissions and constraints |
| conversion | Value conversion, units, rounding and specification |
| interaction | Repeated/atomic interaction semantics, behavior and bounds |
| reference | Supplied reference implementation and bounded comparison |
| experiment_plan | Local property evaluation, expected result, control and limitations |
| experiment_observation | Command-backed observation and interpretation, including failures |
| observation | Source-grounded interpretation and limitations |

`research_query` with `op=record_schema` returns the exact required fields. `research_record` accepts a typed record, exact authorized pinned-source evidence IDs, links to other records, and optional `supersedes`. Revisions create new immutable records; differing conditions and observations survive. The ledger keeps source versions and provenance. Historical records from explicitly linked same-project investigations can be retrieved with `historical_records`; they are not automatically current proof. Blind workers retain independent context. Model-defined records cannot assign themselves a verified status.

Other queries: `records`, `property_progress`, `assumption_hints`, `reference_diff`. Assumption hints are bounded lexical navigation, not a complete inventory. Reference comparison uses exact supplied local source excerpts, not remote fetch or semantic equivalence. V4 source, AST and history queries remain available.

## Exact local trace checks

`property_check` evaluates an explicitly declared relation on one existing, authorized command-output artifact. It accepts exact integers and rational/decimal strings in JSON fields, and bounded numeric series for monotonicity or sum relations. The supported operators are `equal`, `le`, `ge`, `monotone_up`, `monotone_down`, `sum_le`. Floats, ambiguous values, duplicate JSON keys, truncated/timed-out/failed commands and mismatched workspace states are rejected. The checker does not generate inputs, optimize transactions, contact a chain, or execute a new command. Its result is conditional on the provenance and validity of the supplied local trace, specification and experiment. Numeric equality does not establish an EVM property. A candidate-generated test is not an independent oracle.

For example, a source-linked model property can declare the relation `{"operator":"equal","left":"before","right":"after"}`. A completed local fixture printing `{"before":"7","after":"7"}` yields a holding trace. A different value yields a violating trace, not a certified vulnerability. Non-numeric checks can be recorded as command-backed experiment observations, including nonzero exit status, timeouts and limitations. The existence of a complete command observation does not imply that the command tested the correct property or that the property holds.

## Inference and acceptance

RSA children receive bounded, diverse record fragments from selected eligible parents; exact fingerprints prevent duplicate inheritance. Fragment pointers permit retrieval of authorized original evidence. The existing generic RSA/ODSA and verifier remain the execution machinery; this is not a separate property-level search algorithm. Blind workers do not inherit parent or historical research records. No external verifier is necessary to create a provisional record, but records and derived trace checks cannot substitute for the independent evidence required by the original verifier. Research metadata participates in broad-review completeness reporting: absence of source-linked properties or local evaluations is surfaced, and source-free completion is still rejected. These are limited evidence/record gates, not semantic coverage or a proof that all relevant properties have been investigated. A failed, disputed or incomplete experiment should remain visible and be interpreted independently. The ledger does not invent a fixed workflow time limit or require every category for a narrow task.

## Frontend and offline verification

`/properties` opens the searchable ledger; it is a human inspector, not additional inference. The main chat displays new record and trace events, aggregate research progress, highlights, remaining gaps and limitations. Normal chat remains separate from expensive research. `aarsa inspect SESSION properties` exposes the ledger in the CLI. Final reports distinguish model interpretations, observed local results and independent validation.

To exercise the installed package with no API key or blockchain access, run from the source root in a virtual environment with AARSA installed:

```sh
python scripts/v5_local_demo.py
```

The script copies two fixed benign fixtures into a temporary project and executes only the bundled Python data fixture via an explicitly allowlisted trusted command. It uses a deterministic provider and disables independent review for this test. It checks ledger recording, source linking, numeric comparison and reporting in five fixture calls. **It does not execute Solidity or test a real vulnerability.** Do not enable trusted command execution for arbitrary repositories. The normal `--demo` mode retains its separate offline restriction.

## Limits and evaluation

- The source/AST index is still navigation, not a compiler-authenticated semantic call graph or protocol-wide storage dataflow model.
- The ledger records the model's specifications and interpretations. It cannot infer all properties, verify economic assumptions or establish semantic coverage automatically. It is not a native RLM REPL.
- There is no automatic exploit generation, amplification optimizer, live transaction workflow, or universal invariant harness generator. External authorized local analysis tools remain available through the existing explicitly permitted command runner; they are not bundled.
- The existing routing, selection and scheduling policies remain heuristic. No measured superiority in smart contract detection, false-positive rate, cost, latency or recall follows from these software tests.
- Compare on authorized, withheld local benchmark projects with identical models, tools, skills and compute budgets; independently grade source-grounded findings and reproducibility. The existing benchmark runner is a starting point, not a completed empirical evaluation.

See `VALIDATION.md` for the exact tests run and dependencies unavailable in the build environment.
