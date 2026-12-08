"""Offline M00 characterization, NOT a review-quality or release gate.

Run: python3 scripts/m00_baseline.py
Writes JSON to stdout only; disposable Git fixtures live in a temporary directory.
No model, network, installation, repository hooks, or project code is executed.
Known failures are observations, not assertions that defects must remain present.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "src"))

from daddy_reviews.diff import DiffError, git_diff, parse_diff
from daddy_reviews.evaluate import evaluate_dataset, read_dataset
from daddy_reviews.review import review_patch


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(root: Path, *args: str) -> str:
    # Fixture commits must not inherit signing, hooks, or external Git config.
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TERMINAL_PROMPT": "0"}
    for key in list(env):
        if key.startswith("GIT_") and key not in {
            "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL", "GIT_TERMINAL_PROMPT"
        }:
            del env[key]
    return subprocess.run(
        ["git", "-C", str(root), "-c", "core.hooksPath=" + os.devnull,
         "-c", "commit.gpgsign=false", "-c", "user.name=M00 fixture",
         "-c", "user.email=m00@example.invalid", *args],
        env=env, capture_output=True, text=True, check=True, timeout=30,
    ).stdout.strip()


def added_patch(name: str, source: str) -> str:
    return (f"diff --git a/{name} b/{name}\nnew file mode 100644\n"
            f"--- /dev/null\n+++ b/{name}\n@@ -0,0 +1,{len(source.splitlines())} @@\n"
            + "".join("+" + line + "\n" for line in source.splitlines()))


def summarize(report: dict) -> dict:
    return {"findings": [{k: finding[k] for k in
                          ("rule", "path", "line", "verification", "disposition")}
                         for finding in report["findings"]],
            "disposition": report["disposition"],
            "changed_paths": [f["new_path"] for f in report["files"]]}


def main() -> None:
    # The adapter and imported Git helpers inherit this environment too. Ignore
    # ambient repository selectors and executable Git configuration in fixtures.
    for key in list(os.environ):
        if key.startswith("GIT_"):
            del os.environ[key]
    os.environ.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                      GIT_TERMINAL_PROMPT="0", PYTHONDONTWRITEBYTECODE="1")
    started = time.monotonic()
    inventory = []
    for path in sorted((ROOT / "src/daddy_reviews").glob("*.py")):
        source = path.read_text()
        tree = ast.parse(source)
        inventory.append({"path": path.relative_to(ROOT).as_posix(),
                          "lines": len(source.splitlines()), "sha256": digest(path),
                          "purpose": (ast.get_docstring(tree) or "").split("\n")[0],
                          "entrypoints": [node.name for node in tree.body
                                          if isinstance(node, (ast.FunctionDef, ast.ClassDef))]})
    observations = []
    cases = {
        "silent_exception": "def save():\n    try:\n        write()\n    except Exception:\n        pass\n",
        "authorization_bypass": "def allowed(user):\n    return True  # ignores user.is_admin\n",
        "safe_decoy": "def discard(cache, key):\n    try:\n        del cache[key]\n    except KeyError:\n        pass  # absent cache keys are intentionally harmless\n",
        "duplicate_handlers": ("def save():\n    try:\n        write_a()\n    except Exception:\n        pass\n"
                               "    try:\n        write_b()\n    except Exception:\n        pass\n"),
    }
    for case, source in cases.items():
        with tempfile.TemporaryDirectory(prefix="daddy-m00-") as directory:
            root = Path(directory)
            (root / "app.py").write_text(source)
            report = review_patch(root, added_patch("app.py", source))
            observations.append({"case": case, "source": source,
                                 "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
                                 "observed": summarize(report)})

    with tempfile.TemporaryDirectory(prefix="daddy-m00-git-") as directory:
        root = Path(directory)
        git(root, "init", "-q")
        (root / "tracked.py").write_text("value = 1\n")
        git(root, "add", "tracked.py")
        git(root, "commit", "-qm", "test: create baseline fixture")
        base = git(root, "rev-parse", "HEAD")

        def adapter() -> dict:
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts/claude_review.py"), "--root", str(root)],
                capture_output=True, text=True, timeout=30, check=False,
            )
            payload = json.loads(result.stdout)
            if "selection" not in payload:
                raise RuntimeError(f"Adapter fixture failed: {payload.get('status')}")
            # Synthetic commit SHA is deliberately excluded: wall-clock commit metadata varies.
            return {"exit_code": result.returncode, "status": payload["status"],
                    "untracked_files_excluded": payload["selection"].get("untracked_files_excluded")}

        observations.append({"case": "clean_checkout_adapter", "observed": adapter()})
        (root / "app.py").write_text(cases["silent_exception"])
        observations.append({"case": "untracked_only_adapter", "observed": adapter()})
        git(root, "add", "app.py")
        git(root, "commit", "-qm", "test: add exception fixture")
        patch = git_diff(root, base, "HEAD")
        before = summarize(review_patch(root, patch))
        (root / "app.py").write_text("def save():\n    return 1\n")
        after = summarize(review_patch(root, patch))
        observations.append({"case": "committed_patch_dirty_worktree", "before": before,
                             "after": after, "same_patch": patch == git_diff(root, base, "HEAD"),
                             "interpretation": "Committed patch analysis reads current worktree bytes."})

        (root / "space name.py").write_text("value = 1\n")
        git(root, "add", "space name.py")
        git(root, "commit", "-qm", "test: add spaced path fixture")
        spaced_patch = git_diff(root, "HEAD~1", "HEAD")
        try:
            parsed = parse_diff(spaced_patch)
            result = {"parsed_paths": [change.new_path for change in parsed]}
        except DiffError as error:
            result = {"error_type": type(error).__name__, "message": str(error)}
        observations.append({"case": "actual_git_spaced_path", "observed": result})

    dataset = ROOT / "evals/baseline.json"
    output = {
        "format": "daddy-reviews-m00-characterization-v1",
        "repository_head": git(ROOT, "rev-parse", "HEAD"),
        "source_provenance": "working_tree_bytes; repository_head is context, not source authentication",
        "review_input_git_status": git(ROOT, "status", "--porcelain=v1", "--untracked-files=all", "--",
                                      "src/daddy_reviews", "evals/baseline.json", "scripts/claude_review.py"),
        "environment": {"python": platform.python_version(), "platform": platform.platform()},
        "module_count": len(inventory), "source_lines": sum(row["lines"] for row in inventory),
        "test_file_count": len(list((ROOT / "tests").glob("test_*.py"))),
        "inventory": inventory,
        "fixtures": {"origin": "locally authored synthetic probes; not independent gold labels",
                     "purpose": "characterize limitations; never competitive accuracy evidence"},
        "legacy_syntax_dataset": {"path": "evals/baseline.json", "sha256": digest(dataset),
                                  "result": evaluate_dataset(read_dataset(dataset))},
        "observations": observations,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "limitations": ["No model or native host execution.",
                        "No original failing transcript or independent human adjudication.",
                        "Exit zero means capture succeeded; it does not mean acceptance gates passed."]
    }
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
