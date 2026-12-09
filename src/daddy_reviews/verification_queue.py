"""R8.04a: deterministic, non-authoritative verification and escalation queue.

The queue validates citation structure and snapshot linkage. Consumers with
the source manifest can also check that the referenced files and ranges match.
The findings and citations remain advisory.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import PureWindowsPath
import re

from .semantic_contracts import _hash, _safe_path

FORMAT = "daddy-reviews-verification-queue-v1"
MAX_FINDINGS = 48
MAX_RUNS = 6
MAX_TEXT = 3000
SEVERITIES = {"suggestion", "low", "medium", "high", "critical"}
CITATION_ID = re.compile(r"E[1-9][0-9]*\Z")


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")).hexdigest()


def _safe_text(value: object, limit: int = MAX_TEXT) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit


def _repository_path(value: object) -> bool:
    return _safe_path(value) and not PureWindowsPath(value).drive


def _finding_source_spans(finding: dict, snapshot: str) -> set[tuple] | None:
    evidence = finding.get("source_evidence")
    cited = finding.get("citations")
    if (finding.get("verification") != "unverified"
            or finding.get("changed") is not True
            or not isinstance(evidence, list) or not 1 <= len(evidence) <= 6
            or not isinstance(cited, list) or len(cited) != len(evidence)
            or any(not _safe_text(cid, 32) or not CITATION_ID.fullmatch(cid) for cid in cited)
            or len(set(cited)) != len(cited)):
        return None

    unused = set(cited)
    spans = set()
    for record in evidence:
        if not isinstance(record, dict) or set(record) != {"id", "source"}:
            return None
        eid, source = record["id"], record["source"]
        if not isinstance(eid, str) or eid not in unused or not isinstance(source, dict):
            return None
        path, sha = source.get("path"), source.get("source_sha256")
        start, end = source.get("start_line"), source.get("end_line")
        if (source.get("snapshot_id") != snapshot or not _repository_path(path)
                or not _hash(sha) or type(start) is not int or type(end) is not int
                or not 1 <= start <= end):
            return None
        unused.remove(eid)
        spans.add((path, sha, start, end))

    if any(path == finding["path"] and start <= finding["line"] <= end
           for path, _, start, end in spans):
        return spans
    return None


def source_spans_match_manifest(item: dict, files: dict) -> bool:
    """Check the queue's validated spans against an authoritative file index."""
    spans = item["source_spans"]
    for span in spans:
        entry = files.get(span["path"])
        if (entry is None or entry["sha256"] != span["sha256"]
                or span["end_line"] > entry["line_count"]):
            return False
    return bool(spans)


def build_verification_queue(report: dict) -> dict:
    """Build bounded human work items from an R8.02 investigation report.

    All evidence IDs are scoped to the originating reviewer. A malformed
    provenance record is escalated as invalid evidence. Each finding needs at
    least one changed-line anchor. Valid supporting spans may refer to other
    locations in the same snapshot.
    """
    if not isinstance(report, dict) or report.get("format") != "daddy-reviews-agent-investigation-v1":
        raise ValueError("Expected an R8 specialist investigation report")
    snapshot = report.get("snapshot_id")
    patch = report.get("patch_sha256")
    findings = report.get("model_findings")
    runs = report.get("reviewer_runs")
    if (not _safe_text(snapshot, 128) or not _hash(patch)
            or not isinstance(findings, list) or len(findings) > MAX_FINDINGS
            or not isinstance(runs, list) or len(runs) > MAX_RUNS):
        raise ValueError("Unbounded or malformed investigation report")

    runs_by_name = {}
    for run in runs:
        if (not isinstance(run, dict) or not _safe_text(run.get("reviewer"), 80)
                or run["reviewer"] in runs_by_name
                or run.get("status") not in ("completed", "failed")):
            raise ValueError("Malformed or duplicate reviewer run")
        runs_by_name[run["reviewer"]] = run

    grouped = {}
    for finding in findings:
        if not isinstance(finding, dict):
            raise ValueError("Finding must be an object")
        path, line, rule, reviewer = (
            finding.get("path"), finding.get("line"),
            finding.get("rule"), finding.get("reviewer")
        )
        if (not _safe_text(path, 512) or not _repository_path(path)
                or type(line) is not int or line < 1
                or not _safe_text(rule, 120) or reviewer not in runs_by_name
                or not _safe_text(finding.get("claim"))
                or not _safe_text(finding.get("evidence"))
                or finding.get("severity") not in SEVERITIES):
            raise ValueError("Malformed or unbounded finding")
        key = (path, line, rule)
        grouped.setdefault(key, []).append(finding)

    items = []
    for (path, line, rule), members in sorted(grouped.items()):
        reviewers = sorted({item["reviewer"] for item in members})
        provenance_valid = True
        sources = set()
        for finding in members:
            spans = _finding_source_spans(finding, snapshot)
            if spans is None:
                provenance_valid = False
                break
            sources.update(spans)

        severities = sorted({m["severity"] for m in members})
        reason = ("invalid_source_provenance" if not provenance_valid
                  else "conflicting_severity" if len(severities) != 1
                  else "independent_verification_required")
        items.append({
            "id": _digest({"snapshot": snapshot, "patch": patch, "key": [path, line, rule]})[:24],
            "path": path, "line": line, "rule": rule,
            "status": "escalate_human" if reason != "independent_verification_required"
                      else "needs_independent_verification",
            "reason": reason, "reviewers": reviewers, "candidate_count": len(members),
            "severities_claimed": severities,
            "source_spans": [
                {"path": p, "sha256": sha, "start_line": first, "end_line": last}
                for p, sha, first, last in sorted(sources)
            ] if provenance_valid else [],
            "required_checks": [
                "Reproduce the claimed failure in a controlled environment",
                "Check a counterexample or expected behavior",
                "Record a human-reviewed test result and applicable code context",
            ],
            "verification": "unverified", "publication": "none",
        })

    failed = sorted(name for name, run in runs_by_name.items()
                    if run["status"] != "completed")
    overall_incomplete = report.get("status") != "complete" or bool(failed)
    return {
        "format": FORMAT, "snapshot_id": snapshot, "patch_sha256": patch,
        "status": "human_escalation_required" if overall_incomplete
                  or any(i["status"] == "escalate_human" for i in items)
                  else "pending_independent_verification" if items else "no_candidates_not_proof_of_clean",
        "items": items,
        "incomplete_reviewers": failed,
        "coverage": "incomplete" if overall_incomplete else "completed_reviewers_only",
        "confirmed_findings": 0,
        "merge_action": "none", "github_publication": "none",
        "policy": "Model assertions and source citations do not prove a defect; human verification is required.",
    }
