"""Read-only Claude Code adapter for Daddy Reviews; never runs project code.

Every scope is reviewed from an immutable snapshot (see review_scope.py), so a
dirty checkout no longer forces abstention and untracked files are reviewed in
working scope. ``--materialize`` additionally persists the snapshot read-only
for native agents and prints its location; the caller must release it with
``scripts/daddy_cli.py scope-release --scope-dir DIR``.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import signal
import sys

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "src"))
from daddy_reviews.diff import DiffError  # noqa: E402
from daddy_reviews import review as _review  # noqa: E402
from daddy_reviews.review import _bind  # noqa: E402
from daddy_reviews.review_scope import (  # noqa: E402
    MODES, materialize_scope, release_scope, review_scope)

# Skill review targets that mean "the whole repository at HEAD".
ALIASES = {"architecture": "repo", "decision": "repo"}


class ReviewAbstention(Exception):
    """A source or coverage contract failed closed."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # argparse would print usage text and exit
        raise ReviewAbstention(message)


def run(argv: list[str] | None = None) -> dict:
    p = _Parser(description="Read-only Daddy Reviews for Claude Code")
    p.add_argument("--root", default=".", help="Path inside target Git worktree")
    p.add_argument("--scope", choices=[*MODES, *ALIASES], default="working")
    p.add_argument("--base", help="Required explicit base revision for branch scope")
    p.add_argument("--head", default="HEAD", help="Head revision for branch/commit/repo scope")
    p.add_argument("--task", default="Review changed code")
    p.add_argument("--materialize", action="store_true",
                   help="Persist the read-only snapshot for native agents")
    p.add_argument("--scope-parent", help="Snapshot parent directory outside the working tree")
    args = p.parse_args(argv)
    scope = ALIASES.get(args.scope, args.scope)
    if scope == "branch" and not args.base:
        raise ReviewAbstention("Branch review requires explicit --base")
    if scope != "branch" and args.base:
        raise ReviewAbstention("--base only applies to branch scope")
    root = Path(args.root).resolve()
    selection = {"scope": scope, "requested_scope": args.scope, "base": args.base, "head": args.head}
    persisted = None
    if args.materialize:
        persisted = materialize_scope(root, scope, args.base, args.head,
                                      Path(args.scope_parent) if args.scope_parent else None,
                                      "temp" if args.scope_parent else "git-dir")
        # Nothing may outlive this call except a snapshot the caller is told about.
        try:
            patch, provenance = persisted.pop("patch"), persisted["provenance"]
            if not patch and scope != "repo" and not provenance["excluded_changes"]:
                release_scope(Path(persisted["scope_dir"]))
                persisted = None
                evidence = None
            else:
                evidence = _bind(_review.review_patch(Path(persisted["source_root"]), patch, args.task),
                                 provenance)
        except BaseException:
            for number in SIGNALS:
                signal.signal(number, signal.SIG_IGN)
            if persisted:
                release_scope(Path(persisted["scope_dir"]))
            raise
    else:
        with review_scope(root, scope, args.base, args.head) as (source, patch, provenance):
            evidence = _bind(_review.review_patch(source, patch, args.task), provenance)
    selection.update(head_sha=provenance["head_commit"], snapshot_id=provenance["snapshot_id"],
                     review_id=provenance["review_id"], coverage=provenance["coverage"],
                     untracked_files=provenance.get("untracked_files", []),
                     eol_normalized_files=provenance.get("eol_normalized_files", []))
    result = {"selection": selection, "advisory_only": True,
              "notice": ("Deterministic candidates only; native specialists must inspect the snapshot. "
                         "No project tests, model calls, approvals, or publishing ran.")}
    if persisted:
        result["snapshot"] = {k: v for k, v in persisted.items() if k != "provenance"}
    if not patch and provenance["excluded_changes"]:
        # Changes exist but none could be shown as text: still a review target.
        result.update(status="evidence_generated", review=evidence, notice=(
            "Every change in this scope is excluded from the patch (see "
            "review.provenance.excluded_changes); review them by path and disclose them."))
        return result
    if not patch and scope != "repo":
        result.update(status="no_changes",
                      notice=("No changes in this scope; this is not a clean-code verdict. "
                              "Use --scope repo for a bounded whole-repository review."
                              + (" Line-ending-only differences were not reviewed: see "
                                 "selection.eol_normalized_files." if provenance.get("eol_normalized_files") else "")))
        return result
    result.update(status="evidence_generated", review=evidence)
    return result


SIGNALS = [getattr(signal, name) for name in ("SIGTERM", "SIGHUP") if hasattr(signal, name)]


def _terminate(signum, frame):
    # Turn a polite termination (host tool timeout) into an exception, so the
    # release-on-failure path removes a snapshot nobody was told about. Later
    # signals are ignored so they cannot interrupt that cleanup.
    for number in SIGNALS:
        signal.signal(number, signal.SIG_IGN)
    raise ReviewAbstention(f"Terminated by signal {signum}")


def main() -> int:
    for number in SIGNALS:
        signal.signal(number, _terminate)
    result = None
    try:
        result = run()
        sys.stdout.write(json.dumps(result, indent=2) + "\n")
        sys.stdout.flush()
    except Exception as exc:  # every failure is a JSON abstention, never a traceback
        for number in SIGNALS:
            signal.signal(number, signal.SIG_IGN)
        snapshot = (result or {}).get("snapshot")
        if snapshot:  # the snapshot was never announced; do not leave it behind
            try:
                release_scope(Path(snapshot["scope_dir"]))
            except Exception:
                pass
        reason = str(exc) if isinstance(exc, (ReviewAbstention, DiffError)) else type(exc).__name__
        print(json.dumps({"status": "abstained", "reason": reason[:300], "advisory_only": True}))
        return 2
    return 0 if result["status"] == "evidence_generated" else 2


if __name__ == "__main__":
    raise SystemExit(main())
