# Frozen characterization of e51cfd59fe98382733f91b4b278fdd7aea99ca10.
# Assertions describe observed defects, NOT desired production behavior.
# Run on the baseline revision; convert repaired cases to regression tests.
import os
import sys
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
for key in list(os.environ):
    if key.startswith("GIT_"):
        del os.environ[key]
os.environ.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                  GIT_TERMINAL_PROMPT="0", PYTHONDONTWRITEBYTECODE="1")
import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from daddy_reviews.agents import AgentRuntimeError
from daddy_reviews.diff import DiffError, git_diff, parse_diff
from daddy_reviews.independent_challenge import challenge_findings
from daddy_reviews.investigative_agents import _changed_added_lines, _final_findings
from daddy_reviews.investigation import InvestigationSession, ToolRequest
from daddy_reviews.review import review_patch
from daddy_reviews.semantic_contracts import capture_worktree
from daddy_reviews.verification_queue import build_verification_queue
from daddy_reviews.verify import replay_evidence


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), "-c",
                           "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", "-c",
                           "user.name=M00 Review Fixture", "-c",
                           "user.email=m00@example.invalid", *args],
                          check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, timeout=30).stdout


def change(path, line, old, new):
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -{line} +{line} @@\n-{old}\n+{new}\n")


def findings(report):
    return [(finding["rule"], finding["path"], finding["line"])
            for finding in report["findings"]]


def record(probe, **details):
    print(json.dumps({"probe": probe, **details}, sort_keys=True))


with TemporaryDirectory(prefix="daddy-m00-review-fixtures-", dir="/tmp") as folder:
    root = Path(folder)
    git(root, "init", "-q")
    source = root / "billing.py"
    source.write_text("def invoice_total(amount, tax):\n    return amount + tax\n")
    (root / "safe.py").write_text("try:\n    run()\nexcept ValueError:\n    raise\n")
    (root / "space name.py").write_text("value = 1\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "test: fixture base")

    source.write_text("def invoice_total(amount, tax):\n    return amount - tax\n")
    (root / "consumer.py").write_text(
        "from billing import invoice_total\nexpected = 105\nactual = invoice_total(100, 5)\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "test: invoice total regression")
    functional_patch = git_diff(root)
    behavioral_report = review_patch(root, functional_patch)
    assert findings(behavioral_report) == []
    record("functional_regression", findings=findings(behavioral_report), disposition=behavioral_report["disposition"])

    silent_patch = change("safe.py", 4, "    raise", "    pass")
    (root / "safe.py").write_text("try:\n    run()\nexcept ValueError:\n    pass\n")
    assert findings(review_patch(root, silent_patch)) == [("PY-SILENT-EXCEPT", "safe.py", 4)]
    broadened_patch = change("safe.py", 3, "except ValueError:", "except Exception:")
    (root / "safe.py").write_text("try:\n    run()\nexcept Exception:\n    pass\n")
    assert findings(review_patch(root, broadened_patch)) == []
    record("silent_handler_control", same_scope_rule_detected=True, broadening_existing_pass_findings=[])

    git(root, "add", "safe.py")
    git(root, "commit", "-qm", "test: committed swallowing behavior")
    pinned_patch = git_diff(root)
    positive = review_patch(root, pinned_patch)
    assert findings(positive) == [("PY-SILENT-EXCEPT", "safe.py", 4)]
    (root / "safe.py").write_text("try:\n    run()\nexcept Exception:\n    raise\n")
    assert git_diff(root) == pinned_patch
    dirty = review_patch(root, pinned_patch)
    assert findings(dirty) == []
    assert "snapshot_id" not in positive and "snapshot_id" not in dirty
    replay = replay_evidence(root, positive)
    assert replay["summary"] == {"pattern_not_present": 1}
    record("pinned_patch_dirty_source", clean_checkout_findings=findings(positive),
           dirty_checkout_findings=findings(dirty), same_patch=True,
           original_snapshot_bound=False, replay=next(iter(replay["summary"])))

    (root / "space name.py").write_text("value = 2\n")
    git(root, "add", "space name.py")
    git(root, "commit", "-qm", "test: change path containing spaces")
    space_patch = git_diff(root)
    try:
        parse_diff(space_patch)
    except DiffError as exc:
        record("tracked_filename_space", header=space_patch.splitlines()[0], error=str(exc))
    else:
        raise AssertionError("Expected actual Git path to be rejected")

    deletion_patch = ("diff --git a/billing.py b/billing.py\n"
                      "--- a/billing.py\n+++ b/billing.py\n"
                      "@@ -2 +1,0 @@\n-    return amount - tax\n")
    try:
        _changed_added_lines(deletion_patch, root, capture_worktree(root))
    except AgentRuntimeError as exc:
        assert "No line-grounded additions" in str(exc)
        record("deletion_only", error=str(exc))
    else:
        raise AssertionError("Expected no line-grounded additions")

    (root / "wide.py").write_text('x = "' + 'a' * 12_010 + '"\n')
    snapshot = capture_worktree(root)
    session = InvestigationSession(root, allowed_tools={"read_file"}, snapshot=snapshot)
    added = session.execute(ToolRequest("read_file", "billing.py", start_line=2, end_line=2))
    consumer = session.execute(ToolRequest("read_file", "consumer.py", start_line=1, end_line=3))
    miss = session.execute(ToolRequest("read_file", "missing.py"))
    wide = session.execute(ToolRequest("read_file", "wide.py"))
    assert miss["status"] == "not_found" and wide["status"] == "partial"
    narrow_followup = session.execute(ToolRequest("read_file", "consumer.py", start_line=3, end_line=3))
    assert narrow_followup["status"] == "complete"
    record("tools_recoverable", missing=miss["status"], long_excerpt=wide["status"],
           subsequent_valid_read=narrow_followup["status"])

    registry = {"E1": added["evidence"][0], "E2": consumer["evidence"][0]}
    patch = change("billing.py", 2, "    return amount + tax", "    return amount - tax")
    allowed = _changed_added_lines(patch, root, snapshot)
    turn = {"kind": "final", "findings": [{
        "rule": "BILLING-TAX", "path": "billing.py", "line": 2,
        "claim": "Invoice totals subtract tax", "evidence": "The consumer expects 105 for 100 plus 5",
        "severity": "medium", "citations": ["E1", "E2"],
    }]}
    accepted = _final_findings(turn, "code-quality", allowed, registry)
    assert _final_findings({"kind": "final", "findings": []}, "code-quality", allowed, {}) == []
    report = {"format": "daddy-reviews-agent-investigation-v1", "status": "complete",
              "snapshot_id": snapshot["snapshot_id"], "patch_sha256": sha256(patch.encode()).hexdigest(),
              "model_findings": accepted, "reviewer_runs": [{"reviewer": "code-quality", "status": "completed"}]}
    queue = build_verification_queue(report)
    assert queue["items"][0]["reason"] == "invalid_source_provenance"
    calls = []

    def never_called(*args):
        calls.append(args)
        raise AssertionError("Provider invocation is outside probe scope")

    outcome = challenge_findings(root, patch, report, never_called, reviewer="security")
    assert not calls and outcome["eligible_count"] == 0 and outcome["status"] == "completed_advisory"
    record("cross_file_queue", candidate_count=len(accepted),
           accepted_citations=accepted[0]["citations"], queue_reason=queue["items"][0]["reason"],
           challenge_status=outcome["status"], challenge_eligible=outcome["eligible_count"],
           provider_calls=len(calls))

    turn["findings"][0]["citations"] = ["E1"]
    report["model_findings"] = _final_findings(turn, "code-quality", allowed, registry)
    assert build_verification_queue(report)["items"][0]["status"] == "needs_independent_verification"
    outcome = challenge_findings(root, patch, report, never_called)
    assert not calls and outcome["outcomes"][0]["reason"] == "not_independent"
    record("default_challenger", challenge_status=outcome["status"],
           reason=outcome["outcomes"][0]["reason"], provider_calls=len(calls))

    (root / "new_calc.py").write_text("value = 1\n")
    clean_diff = git_diff(root, "HEAD", "HEAD")
    empty = review_patch(root, clean_diff)
    assert empty["files"] == [] and empty["disposition"] == "no_verified_blockers"
    record("empty_committed_scope", untracked_fixture_created=True, files=empty["files"],
           disposition=empty["disposition"], warnings=empty["review_tier"]["warnings"])

record("environment", python=sys.version.split()[0])
