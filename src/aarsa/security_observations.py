"""V12 local experiment outcome semantics.

Separates execution, named property results, replay, and specification review.
Workspace hashes are *not* EVM state roots. Never infer semantic novelty from
stdout, a command ID, a passing test, or a filesystem manifest.
"""
from __future__ import annotations
from .store import digest, dumps

INVALID = frozenset({"source_integrity_failed", "tool_test_error", "error", "timeout",
    "incomplete_output", "interrupted", "nonzero_uninterpreted", "no_test_results",
    "no_property_test_results", "incomplete_test_results", "incomplete_symbolic_results"})
MARKERS = {
    "candidate creates excess realizable value": "value_comparison",
    "candidate diverges from causal control state": "derived_comparison",
}
TEST_NAME = "test_AarsaCandidateWithCausalControl()"


def generated_witness(campaign, contract, property_id):
    """Strictly identify a named generated comparison, not any test failure.

    The artifact identity is optional for reporting but mandatory for accepting
    a reduced reproduction. A textual assertion label alone is not a witness.
    """
    if campaign.get("tool") != "foundry" or campaign.get("status") != "counterexample_candidate":
        return None
    details = campaign.get("details") or {}
    if not details.get("complete_output") or campaign.get("changed_production"):
        return None
    tests = details.get("tests") or []
    if len(tests) != 1:
        return None
    test = tests[0]
    if (str(test.get("suite", "")).rsplit(":", 1)[-1] != contract or
        test.get("name") != TEST_NAME or str(test.get("status", "")).lower() != "failure"):
        return None
    reason = test.get("reason")
    if not isinstance(reason, str):
        return None
    marker = next((label for label in MARKERS if reason == label or reason.startswith(label + ":")), None)
    if marker is None:
        return None
    artifacts = [x.get("artifact") for x in details.get("counterexamples", [])
                 if x.get("name") == TEST_NAME and x.get("format") == "foundry-json"]
    artifact = artifacts[0] if len(artifacts) == 1 and isinstance(artifacts[0], str) else None
    # A native counterexample must have identical content *and* reason. Without
    # an authenticated semantic trace, no relaxed witness equivalence is claimed.
    return {"property": property_id, "comparison": MARKERS[marker], "reason": reason,
            "counterexample_artifact": artifact}


def same_witness(original, trial):
    return bool(original and trial and original.get("counterexample_artifact") and original == trial)


def classify(campaign, witness=None):
    status = campaign.get("status", "unknown")
    details = campaign.get("details") or {}
    tests = details.get("tests") or []
    if status in INVALID or not details.get("complete_output") or campaign.get("changed_production"):
        kind = "invalid_or_incomplete"
    elif witness:
        kind = "comparison_violation_observed"
    elif status == "counterexample_candidate":
        kind = "unbound_failure"  # may be a setup error or unrelated property
    elif status in ("tests_passed_observed", "symbolic_tests_passed_bounded") and tests:
        kind = "bounded_negative"
    elif status == "property_results_observed" and tests and all(str(t.get("status", "")).lower() == "passed" for t in tests):
        kind = "partial_pass_observed"
    else:
        kind = "other_observation"
    return {"outcome": kind, "witness": witness, "state_fingerprint": None,
            "independent_replay": False, "causal_support": "unadjudicated",
            "authority": "local execution observation; not a validated finding"}


def observation_identity(row):
    # No stdout identity or unique run ID: duplicate output changes must not
    # create synthetic semantic-state coverage.
    return digest(dumps([row.get("graph_revision"), row.get("candidate"),
                         row.get("property"), row.get("outcome"), row.get("witness")]).encode())


def review_context(row):
    """Bounded, review-only dispatcher context; never an exploit verdict."""
    return {
        "invalid_or_incomplete": "Check setup, tool output and source integrity; do not treat this as a refutation.",
        "comparison_violation_observed": "Independently review the named comparison, specification, and control; do not infer impact.",
        "unbound_failure": "Determine which property failed and rule out setup or unrelated assertion failures.",
        "bounded_negative": "Review the tested property and scope of this bounded negative result.",
        "partial_pass_observed": "Check property coverage; partial passing observations do not establish safety.",
    }.get(row.get("outcome"), "Review the recorded observation and its limitations.")
