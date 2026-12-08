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
"""Reproduce M00.1 semantic coverage and contract gaps using synthetic files only."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from daddy_reviews.context_engine import retrieve_context
from daddy_reviews.graph import build_graph, impact
from daddy_reviews.graph_cache import graph_with_cache
from daddy_reviews.graph_delta import GraphSnapshotError, validate_snapshot
from daddy_reviews.py_semantic import index_python
from daddy_reviews.review import review_patch
from daddy_reviews.semantic_contracts import capture_worktree, verify_worktree


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def crlf_source(root: Path) -> dict:
    (root / "target.py").write_bytes(b"def target():\r\n    return 1\r\n")
    write(root / "caller.py", "from target import target\ntarget()\n")
    snapshot = capture_worktree(root)
    verification = verify_worktree(root, snapshot)
    semantic = index_python(root, "target.py", "target", snapshot)
    context = retrieve_context(root, ["target.py"], "target", snapshot)
    assert verification["verified"]
    assert semantic["status"] == "complete"
    assert context["status"] == "stale"
    return {
        "manifest_verified": verification["verified"],
        "python_status": semantic["status"],
        "context_status": context["status"],
        "context_warnings": context["warnings"],
    }


def uncaptured_inputs(root: Path) -> dict:
    write(root / "target.py", "def target():\n    return 1\n")
    project_inputs = {
        "package.json": "{}\n",
        "package-lock.json": "{}\n",
        "tsconfig.base.json": "{}\n",
        "go.sum": "demo\n",
        "app.go": "package app\n",
        "App.csproj": "<Project />\n",
    }
    for path, contents in project_inputs.items():
        write(root / path, contents)
    snapshot = capture_worktree(root)
    cache_file = root / "cache.json"
    first = retrieve_context(root, ["target.py"], snapshot=snapshot, cache_file=cache_file)
    for path, contents in project_inputs.items():
        write(root / path, contents + "\n")
    verification = verify_worktree(root, snapshot)
    second = retrieve_context(root, ["target.py"], snapshot=snapshot, cache_file=cache_file)
    assert verification["verified"]
    assert first["cache"]["status"] == "stored"
    assert second["cache"]["status"] == "hit"
    return {
        "modified_paths": sorted(project_inputs),
        "manifest_paths": [entry["path"] for entry in snapshot["files"]],
        "manifest_verified": verification["verified"],
        "cache_statuses": [first["cache"]["status"], second["cache"]["status"]],
    }


def excluded_import_target(root: Path) -> dict:
    (root / "build").mkdir()
    write(root / "build" / "helper.mjs", "export const helper = 1;\n")
    write(root / "caller.mjs", "import { helper } from './build/helper.mjs';\n")
    graph = build_graph(root)
    try:
        validate_snapshot(graph)
    except GraphSnapshotError as exc:
        validation_error = str(exc)
    else:
        raise AssertionError("Expected invalid graph endpoint")
    cache_file = root / "graph-cache.json"
    states = [graph_with_cache(root, cache_file)[1]["status"] for _ in range(2)]
    assert graph["edges"][0]["target"] == "build/helper.mjs"
    assert states == ["stored", "stored"]
    return {
        "edge_target": graph["edges"][0]["target"],
        "node_paths": [node["path"] for node in graph["nodes"]],
        "graph_validation_error": validation_error,
        "cache_statuses": states,
    }


def impact_depth(root: Path) -> dict:
    write(root / "target.py", "x = 1\n")
    write(root / "direct.py", "from target import x\n")
    write(root / "indirect.py", "import direct\n")
    graph = build_graph(root)
    shallow = impact(graph, ["target.py"], max_depth=1)
    deep = impact(graph, ["target.py"], max_depth=2)
    assert not shallow["truncated"] and not shallow["transitive_consumers"]
    assert deep["transitive_consumers"][0]["path"] == "indirect.py"
    return {
        "depth_1_transitive": [entry["path"] for entry in shallow["transitive_consumers"]],
        "depth_1_truncated": shallow["truncated"],
        "depth_2_transitive": [entry["path"] for entry in deep["transitive_consumers"]],
    }


def patch_source_mismatch(root: Path) -> dict:
    write(root / "target.py", "def working_tree_only():\n    return 1\n")
    patch = (
        "diff --git a/target.py b/target.py\n"
        "--- a/target.py\n"
        "+++ b/target.py\n"
        "@@ -0,0 +1,2 @@\n"
        "+def committed_only():\n"
        "+    return 1\n"
    )
    result = review_patch(root, patch)
    symbols = [symbol["name"] for symbol in result["changed_python_symbols"]]
    assert symbols == ["working_tree_only"]
    return {"symbol_in_patch": "committed_only", "reported_changed_symbols": symbols}


def context_cache_destination(root: Path) -> dict:
    write(root / "target.py", "def target():\n    return 1\n")
    spec_path = root / "openapi.json"
    write(spec_path, '{"openapi":"3.0.3"}\n')
    original = json.loads(spec_path.read_text(encoding="utf-8"))
    result = retrieve_context(root, ["target.py"], cache_file=spec_path)
    replacement = json.loads(spec_path.read_text(encoding="utf-8"))
    assert replacement["format"] == "daddy-reviews-context-cache-v1"
    assert result["status"] == "stale"
    return {
        "destination": spec_path.name,
        "original_openapi_version": original["openapi"],
        "replacement_format": replacement["format"],
        "context_status": result["status"],
    }


def main() -> None:
    probes = (
        crlf_source,
        uncaptured_inputs,
        excluded_import_target,
        impact_depth,
        patch_source_mismatch,
        context_cache_destination,
    )
    observations = {}
    for probe in probes:
        with TemporaryDirectory(prefix="daddy-m00-semantic-") as temp:
            observations[probe.__name__] = probe(Path(temp))
    print(json.dumps(observations, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
