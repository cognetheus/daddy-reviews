"""R8.04b: independent challenge is source-bound, budgeted and advisory."""
import copy
import json

import pytest

from daddy_reviews.agents import AgentRuntimeError, SPECIALISTS
from daddy_reviews.independent_challenge import challenge_findings
from daddy_reviews.investigative_agents import investigate_with_specialists
from daddy_reviews.verification_queue import build_verification_queue

PATCH = (
    "diff --git a/src/auth.py b/src/auth.py\n"
    "new file mode 100644\n"
    "--- /dev/null\n+++ b/src/auth.py\n"
    "@@ -0,0 +1,2 @@\n"
    "+def authorize(user):\n"
    "+    return bool(user)\n"
)


def seed(root):
    source = root / "src/auth.py"
    source.parent.mkdir(parents=True)
    source.write_text("def authorize(user):\n    return bool(user)\n", encoding="utf-8")


def report(root, *, reviewers=("security",), supporting=False, empty=False):
    seed(root)
    if supporting:
        (root / "src/caller.py").write_text("allowed = authorize(user)\n", encoding="utf-8")

    def provider(reviewer, messages):
        if len(messages) == 1:
            return {"kind": "tool", "call": {
                "tool": "read_file", "path": "src/auth.py",
                "start_line": 1, "end_line": 2}}
        if supporting and len(messages) == 3:
            return {"kind": "tool", "call": {
                "tool": "read_file", "path": "src/caller.py",
                "start_line": 1, "end_line": 1}}
        if empty:
            return {"kind": "final", "findings": []}
        return {"kind": "final", "findings": [{
            "rule": f"AUTH-{reviewer.upper()}", "path": "src/auth.py", "line": 2,
            "claim": "Truthy strings might bypass authorization",
            "evidence": "Authorization checks only truthiness",
            "severity": "medium", "citations": ["E1", "E2"] if supporting else ["E1"],
        }]}
    result = investigate_with_specialists(
        root, PATCH, provider, reviewers=reviewers,
        allowed_tools={"read_file"}, max_workers=1,
    )
    assert result["status"] == "complete"
    return result


def _challenger(verdict="refuted"):
    def provider(reviewer, messages):
        assert reviewer == "code-quality"
        if len(messages) == 1:
            payload = json.loads(messages[0]["content"])
            assert "candidate" in payload
            assert "source_evidence" not in payload
            return {"kind": "tool", "call": {
                "tool": "read_file", "path": "src/auth.py",
                "start_line": 1, "end_line": 2}}
        response = json.loads(messages[-1]["content"])
        assert response["host_evidence_ids"]["E1"]["path"] == "src/auth.py"
        return {"kind": "final", "verdict": verdict,
                "reason": "The source check has no explicit role comparison",
                "citations": ["E1"]}
    return provider


def test_independent_refutation_cannot_silently_clear_finding(tmp_path):
    original = report(tmp_path)
    challenged = challenge_findings(
        tmp_path, PATCH, original, _challenger(),
        reviewer="code-quality", allowed_tools={"read_file"},
    )
    assert challenged["status"] == "completed_advisory"
    assert challenged["confirmed_findings"] == 0
    assert challenged["merge_action"] == challenged["github_publication"] == "none"
    assert challenged["outcomes"][0]["challenge_verdict"] == "refuted"
    assert challenged["outcomes"][0]["verification"] == "unverified"
    assert len(challenged["outcomes"][0]["citations"]) == 1
    assert original["model_findings"][0]["verification"] == "unverified"


def test_same_reviewer_not_independent(tmp_path):
    original = report(tmp_path)
    calls = []
    result = challenge_findings(
        tmp_path, PATCH, original, lambda r, m: calls.append(m),
        reviewer="security", allowed_tools={"read_file"},
    )
    assert calls == []
    assert result["status"] == "incomplete"
    assert result["outcomes"][0]["reason"] == "not_independent"


def test_forged_citations_fail_closed(tmp_path):
    original = report(tmp_path)
    def provider(reviewer, messages):
        if len(messages) == 1:
            return {"kind": "tool", "call": {
                "tool": "read_file", "path": "src/auth.py", "start_line": 1,
                "end_line": 2}}
        return {"kind": "final", "verdict": "supported",
                "reason": "I made up evidence", "citations": ["E999"]}
    result = challenge_findings(
        tmp_path, PATCH, original, provider,
        reviewer="code-quality", allowed_tools={"read_file"},
    )
    assert result["status"] == "incomplete"
    assert result["outcomes"][0]["status"] == "escalate_human"


def test_no_citation_no_self_confirmation(tmp_path):
    original = report(tmp_path)
    result = challenge_findings(
        tmp_path, PATCH, original,
        lambda r, m: {"kind": "final", "verdict": "supported",
                      "reason": "Model certainty", "citations": []},
        reviewer="code-quality",
    )
    assert result["status"] == "incomplete"
    assert result["confirmed_findings"] == 0


def test_denied_tools_do_not_count_as_clean(tmp_path):
    original = report(tmp_path)
    result = challenge_findings(
        tmp_path, PATCH, original, _challenger(),
        reviewer="code-quality", allowed_tools=(),
    )
    assert result["status"] == "incomplete"
    assert result["outcomes"][0]["reason"] == "tool_denied"


def test_changed_source_or_patch_abstains_before_model(tmp_path):
    original = report(tmp_path)
    called = []
    with pytest.raises(AgentRuntimeError):
        challenge_findings(tmp_path, PATCH + "extra", original,
                           lambda r, m: called.append(m))
    (tmp_path / "src/auth.py").write_text("def authorize(user):\n    return True\n")
    with pytest.raises(AgentRuntimeError):
        challenge_findings(tmp_path, PATCH, original,
                           lambda r, m: called.append(m))
    assert called == []


def test_incomplete_original_review_abstains(tmp_path):
    original = report(tmp_path)
    modified = copy.deepcopy(original)
    modified["status"] = "incomplete"
    with pytest.raises(AgentRuntimeError):
        challenge_findings(tmp_path, PATCH, modified, _challenger())


def test_model_cannot_request_write_or_publish(tmp_path):
    original = report(tmp_path)
    for action in (
        {"kind": "tool", "call": {"tool": "write_file", "path": "src/auth.py"}},
        {"kind": "final", "verdict": "refuted", "reason": "Not a bug",
         "citations": ["E1"], "merge_action": "approve"},
    ):
        outcome = challenge_findings(
            tmp_path, PATCH, original, lambda r, m: action,
            reviewer="code-quality", allowed_tools={"read_file"},
        )
        assert outcome["status"] == "incomplete"
        assert outcome["outcomes"][0]["status"] == "escalate_human"


@pytest.mark.parametrize("supporting", [False, True])
def test_automatic_challenger_uses_a_distinct_specialist_per_candidate(tmp_path, supporting):
    original = report(tmp_path, reviewers=("code-quality", "security"), supporting=supporting)
    authors = {finding["rule"]: finding["reviewer"] for finding in original["model_findings"]}
    calls = []

    def provider(reviewer, messages):
        payload = json.loads(messages[0]["content"])
        rule = payload["candidate"]["rule"]
        assert reviewer in SPECIALISTS and reviewer != authors[rule]
        assert "source_evidence" not in payload and "src/caller.py" not in messages[0]["content"]
        calls.append((rule, reviewer, len(messages)))
        if len(messages) == 1:
            return {"kind": "tool", "call": {
                "tool": "read_file", "path": "src/auth.py",
                "start_line": 1, "end_line": 2,
            }}
        source = json.loads(messages[-1]["content"])["host_evidence_ids"]["E1"]
        assert source["path"] == "src/auth.py"
        return {"kind": "final", "verdict": "uncertain",
                "reason": "A different caller might enforce role policy", "citations": ["E1"]}

    result = challenge_findings(tmp_path, PATCH, original, provider, allowed_tools={"read_file"})
    assert calls == [
        ("AUTH-CODE-QUALITY", "security", 1), ("AUTH-CODE-QUALITY", "security", 3),
        ("AUTH-SECURITY", "code-quality", 1), ("AUTH-SECURITY", "code-quality", 3),
    ]
    assert result["status"] == "completed_advisory"
    assert result["eligible_count"] == result["processed_count"] == result["challenged_count"] == 2
    assert result["excluded_count"] == result["remaining_count"] == result["unresolved_count"] == 0
    assert result["unattempted"] == []
    assert [outcome["challenger"] for outcome in result["outcomes"]] == ["security", "code-quality"]


def test_excluded_candidates_are_visible_when_none_can_be_challenged(tmp_path):
    original = report(tmp_path)
    original["model_findings"][0]["source_evidence"][0]["source"]["snapshot_id"] = "mismatch"
    item = build_verification_queue(original)["items"][0]
    calls = []
    result = challenge_findings(tmp_path, PATCH, original, lambda r, m: calls.append(m))
    assert calls == []
    assert result["status"] == "incomplete"
    assert result["candidate_count"] == result["excluded_count"] == result["unresolved_count"] == 1
    assert result["eligible_count"] == result["processed_count"] == result["challenged_count"] == 0
    assert result["remaining_count"] == 0
    assert result["outcomes"] == []
    assert result["unattempted"] == [{
        "candidate_id": item["id"], "status": "escalate_human",
        "reason": "invalid_source_provenance", "challenge_verdict": None,
        "verification": "unverified", "publication": "none",
    }]


def test_exclusions_and_budget_deferrals_are_visible_in_partial_challenge(tmp_path):
    original = report(tmp_path)
    valid = original["model_findings"][0]
    deferred = dict(valid, rule="Z-DEFERRED")
    excluded = dict(valid, rule="A-INVALID", citations=[])
    original["model_findings"].extend([deferred, excluded])
    ids = {item["rule"]: item["id"] for item in build_verification_queue(original)["items"]}

    result = challenge_findings(
        tmp_path, PATCH, original, _challenger(),
        allowed_tools={"read_file"}, max_challenges=1,
    )
    assert result["status"] == "incomplete"
    assert result["candidate_count"] == 3
    assert result["eligible_count"] == result["unresolved_count"] == 2
    assert result["processed_count"] == result["challenged_count"] == 1
    assert result["excluded_count"] == result["remaining_count"] == 1
    assert [outcome["candidate_id"] for outcome in result["outcomes"]] == [ids[valid["rule"]]]
    assert {item["candidate_id"]: item["reason"] for item in result["unattempted"]} == {
        ids["A-INVALID"]: "invalid_source_provenance",
        ids["Z-DEFERRED"]: "challenge_budget_exhausted",
    }


@pytest.mark.parametrize("tamper", [
    {"source_sha256": "0" * 64}, {"path": "src/missing.py"}, {"end_line": 2},
])
def test_challenge_revalidates_original_support_against_manifest(tmp_path, tamper):
    original = report(tmp_path, supporting=True)
    original["model_findings"][0]["source_evidence"][1]["source"].update(tamper)
    item = build_verification_queue(original)["items"][0]
    assert item["status"] == "needs_independent_verification"
    calls = []
    result = challenge_findings(tmp_path, PATCH, original, lambda r, m: calls.append(m))
    assert calls == []
    assert result["status"] == "incomplete"
    assert result["excluded_count"] == result["unresolved_count"] == 1
    assert result["unattempted"][0]["candidate_id"] == item["id"]
    assert result["unattempted"][0]["reason"] == "invalid_source_provenance"


def test_genuine_empty_investigation_has_no_challenge_completion(tmp_path):
    original = report(tmp_path, empty=True)
    calls = []
    result = challenge_findings(tmp_path, PATCH, original, lambda r, m: calls.append(m))
    assert calls == []
    assert result["status"] == "no_candidates_not_proof_of_clean"
    assert result["outcomes"] == result["unattempted"] == []
    assert result["candidate_count"] == result["eligible_count"] == result["unresolved_count"] == 0
