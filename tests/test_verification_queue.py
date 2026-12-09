"""R8.04a verification queue safety and integration regressions."""
import copy
import pytest

from daddy_reviews.investigative_agents import investigate_with_specialists
from daddy_reviews.verification_queue import build_verification_queue


PATCH = """diff --git a/src/check.py b/src/check.py
--- a/src/check.py
+++ b/src/check.py
@@ -1,1 +1,2 @@
 def check(user):
+    return bool(user)
"""


def _run(tmp_path, *, severity="medium", fail=False, support=None):
    source = tmp_path / "src"
    source.mkdir()
    (source / "check.py").write_text(
        "def check(user):\n    return bool(user)\n", encoding="utf-8"
    )
    if support == "src/caller.py":
        (source / "caller.py").write_text("allowed = check(user)\n", encoding="utf-8")

    def provider(reviewer, messages):
        if fail:
            raise TimeoutError("provider unavailable")
        if len(messages) == 1:
            return {"kind": "tool", "call": {
                "tool": "read_file", "path": "src/check.py",
                "start_line": 1, "end_line": 2,
            }}
        if support is not None and len(messages) == 3:
            return {"kind": "tool", "call": {
                "tool": "read_file", "path": support,
                "start_line": 1, "end_line": 1,
            }}
        return {"kind": "final", "findings": [{
            "rule": "AUTH-EMPTY", "path": "src/check.py", "line": 2,
            "claim": "Possible access check regression",
            "evidence": "This boolean check may accept an unexpected identity",
            "severity": severity, "citations": ["E1", "E2"] if support else ["E1"],
        }]}

    return investigate_with_specialists(
        tmp_path, PATCH, provider, reviewers=("security",),
        allowed_tools={"read_file"}, max_workers=1,
    )


def test_candidate_is_not_confirmed_or_published(tmp_path):
    result = _run(tmp_path)
    queue = result["verification_queue"]
    assert queue["status"] == "pending_independent_verification"
    assert queue["confirmed_findings"] == 0
    assert queue["merge_action"] == queue["github_publication"] == "none"
    assert len(queue["items"]) == 1
    item = queue["items"][0]
    assert item["status"] == "needs_independent_verification"
    assert item["source_spans"][0]["path"] == "src/check.py"
    assert item["verification"] == "unverified"
    assert len(item["required_checks"]) == 3
    assert queue == build_verification_queue(result)


def test_suggestion_severity_supported(tmp_path):
    result = _run(tmp_path, severity="suggestion")
    assert result["verification_queue"]["items"][0]["severities_claimed"] == ["suggestion"]


def test_incomplete_review_never_reads_as_clean(tmp_path):
    result = _run(tmp_path, fail=True)
    queue = result["verification_queue"]
    assert queue["status"] == "human_escalation_required"
    assert queue["coverage"] == "incomplete"
    assert queue["incomplete_reviewers"] == ["security"]
    assert queue["items"] == []


def test_tampered_evidence_is_escalated_not_confirmed(tmp_path):
    result = _run(tmp_path)
    tampered = copy.deepcopy(result)
    tampered["model_findings"][0]["source_evidence"][0]["source"]["source_sha256"] = "0" * 64
    # A syntactically plausible but forged hash cannot be checked against the
    # snapshot in an isolated queue object. The queue is advisory only.
    assert build_verification_queue(tampered)["confirmed_findings"] == 0
    tampered["model_findings"][0]["source_evidence"][0]["source"]["snapshot_id"] = "forged"
    queue = build_verification_queue(tampered)
    assert queue["status"] == "human_escalation_required"
    assert queue["items"][0]["reason"] == "invalid_source_provenance"
    assert queue["items"][0]["source_spans"] == []


def test_model_claim_cannot_self_verify(tmp_path):
    result = _run(tmp_path)
    tampered = copy.deepcopy(result)
    tampered["model_findings"][0]["verification"] = "confirmed"
    queue = build_verification_queue(tampered)
    assert queue["items"][0]["reason"] == "invalid_source_provenance"
    assert queue["confirmed_findings"] == 0


def test_invalid_report_and_duplicate_run_rejected(tmp_path):
    result = _run(tmp_path)
    with pytest.raises(ValueError):
        build_verification_queue({"format": "different"})
    duplicate = copy.deepcopy(result)
    duplicate["reviewer_runs"].append(duplicate["reviewer_runs"][0])
    with pytest.raises(ValueError):
        build_verification_queue(duplicate)


def test_stable_ids_and_source_provenance(tmp_path):
    result = _run(tmp_path)
    a = build_verification_queue(result)
    b = build_verification_queue(copy.deepcopy(result))
    assert a == b
    assert len(a["items"][0]["id"]) == 24
    assert a["snapshot_id"] == result["snapshot_id"]


@pytest.mark.parametrize("support", ["src/caller.py", "src/check.py"])
def test_changed_line_anchor_preserves_supporting_citation(tmp_path, support):
    result = _run(tmp_path, support=support)
    finding = result["model_findings"][0]
    assert finding["citations"] == ["E1", "E2"]
    item = result["verification_queue"]["items"][0]
    assert item["status"] == "needs_independent_verification"
    assert {
        (span["path"], span["start_line"], span["end_line"], span["sha256"])
        for span in item["source_spans"]
    } == {
        (source["path"], source["start_line"], source["end_line"], source["source_sha256"])
        for citation in finding["source_evidence"]
        for source in [citation["source"]]
    }


def test_supporting_citation_alone_cannot_replace_changed_line_anchor(tmp_path):
    report = _run(tmp_path, support="src/caller.py")
    finding = report["model_findings"][0]
    finding["source_evidence"].pop(0)
    finding["citations"].pop(0)
    item = build_verification_queue(report)["items"][0]
    assert item["reason"] == "invalid_source_provenance"
    assert item["source_spans"] == []


@pytest.mark.parametrize("bad_id", ["E0", "E01", "foreign", "E1\n", ["E1"]])
def test_malformed_host_citation_id_is_escalated(tmp_path, bad_id):
    report = _run(tmp_path)
    finding = report["model_findings"][0]
    finding["citations"] = [bad_id]
    finding["source_evidence"][0]["id"] = bad_id
    item = build_verification_queue(report)["items"][0]
    assert item["reason"] == "invalid_source_provenance"
    assert item["source_spans"] == []


@pytest.mark.parametrize("tamper", [
    {"path": "../outside.py"}, {"path": "/outside.py"},
    {"path": "src/../other.py"}, {"path": "C:/outside.py"},
    {"path": "src\\outside.py"},
    {"start_line": 0}, {"end_line": -1}, {"start_line": True},
    {"source_sha256": "X" * 64}, {"snapshot_id": "different-snapshot"},
])
def test_malformed_supporting_citation_invalidates_candidate(tmp_path, tamper):
    report = _run(tmp_path, support="src/caller.py")
    finding = report["model_findings"][0]
    finding["source_evidence"][1]["source"].update(tamper)
    item = build_verification_queue(report)["items"][0]
    assert item["reason"] == "invalid_source_provenance"
    assert item["source_spans"] == []


def test_anchor_rejects_zero_start_line_even_when_range_overlaps(tmp_path):
    report = _run(tmp_path)
    report["model_findings"][0]["source_evidence"][0]["source"]["start_line"] = 0
    item = build_verification_queue(report)["items"][0]
    assert item["reason"] == "invalid_source_provenance"


def test_finding_path_cannot_escape_repository_even_with_matching_anchor(tmp_path):
    report = _run(tmp_path)
    finding = report["model_findings"][0]
    finding["path"] = "../outside.py"
    finding["source_evidence"][0]["source"]["path"] = "../outside.py"
    with pytest.raises(ValueError, match="Malformed or unbounded finding"):
        build_verification_queue(report)


@pytest.mark.parametrize("malformed_ids", [
    (["E1", "E1"], ["E1", "E2"]),
    (["E1", "E2"], ["E1", "E1"]),
    (["E1", "E3"], ["E1", "E2"]),
])
def test_citation_ids_must_match_unique_source_records(tmp_path, malformed_ids):
    report = _run(tmp_path, support="src/caller.py")
    finding = report["model_findings"][0]
    finding["citations"], record_ids = malformed_ids
    for record, citation_id in zip(finding["source_evidence"], record_ids):
        record["id"] = citation_id
    item = build_verification_queue(report)["items"][0]
    assert item["reason"] == "invalid_source_provenance"
    assert item["source_spans"] == []
