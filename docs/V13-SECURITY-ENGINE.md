# V13 security engine

## Typed research interface

Three strict native tools replace the previous security mega-tool:

- `security_research`: operator catalog, protocol fragments, hypotheses, materializations and bounded sequence variants;
- `security_experiment`: bind a witness to its exact materialization, bind compatible control/impact campaigns, create replay bundles and execute bundles in independent descendant workers;
- `security_campaign`: read lineage-scoped status, frontier and events.

Every object schema sets `additionalProperties: false` and recursively requires every declared property; optional values use explicit nullable branches. Runtime Pydantic models independently reject extra fields. In particular, proposal types have no status, validated, control, replay, provenance or reportability fields.

## Evidence admission

A campaign binding is accepted only when the host can re-open its command evidence and confirm worker ownership, authorized lineage, pre-execution workspace state, adapter arguments, source integrity, completion class and V12 comparison feedback. A witness or impact needs a generated named comparison violation and native counterexample artifact. A control must be a distinct campaign with a bounded-negative outcome.

An impact run is not forced to be the original witness. It must be a distinct campaign linked to a witness or replay for the same hypothesis, materialization and immutable baseline. This permits normal multi-run impact extension without allowing an unrelated positive run to establish impact.

V13.0.1 groups exact compatible records into immutable support bundles. Reviews cite only evidence owned by the selected bundle. A positive assessment creates a content-addressed finding bundle with support records and portable harness artifacts; unrelated later experiments form other bundles and do not invalidate it.

## Replay bundles

Replay bundles contain content-addressed harness artifacts, the original adapter and arguments, effective managed configuration, binding, baseline, exact witness and source campaign. Only bounded harness paths under conventional test/script roots are portable. Production sources, arbitrary checkout changes and generated tool outputs are excluded.

The replay worker must:

- be distinct from the source campaign worker;
- inherit visibility through declared worker lineage;
- start from the immutable session baseline with no unlisted files;
- import only the bundled harness bytes;
- rerun a fresh managed campaign whose `replay_of` is host-issued;
- reproduce the exact property, reason and native counterexample artifact.

The replay operation automatically creates the canonical replay experiment record only after those checks pass.

## Interactive approvals

Configured permissions remain the non-negotiable outer boundary. With `tools.approval_mode = "interactive"`, writes, deletes, imports, commands, shell, MCP/runtime jobs, solver execution, managed campaigns, harness generation/execution and replay execution additionally create a durable request. The terminal offers allow once, allow for session and deny. `aarsa approve SESSION APPROVAL once|session|deny` supports a second terminal. Approval waits pause the research wall-clock budget; cancellation and timeout are recorded.

An approval fingerprint covers the exact tool and canonical arguments. A session grant therefore does not authorize different commands or paths.

## Limits

V13 does not prove semantic completeness, exploitability on a deployed protocol, bounty eligibility or benchmark superiority. Exact witness identity is intentionally conservative and may reject a semantically equivalent nondeterministic replay. Static surfaces remain navigation aids. Trusted execution is unsandboxed; use Bubblewrap or an externally isolated environment when appropriate.

