"""A requested cache path never authorizes replacement of unrelated data."""
import json
import os
import stat
import subprocess
import sys

import pytest

from daddy_reviews.context_engine import retrieve_context
from daddy_reviews.graph_cache import graph_with_cache


def run_cache(kind, root, path):
    if kind == "graph":
        graph, cache = graph_with_cache(root, path)
        assert graph["nodes"]
        return cache["status"]
    result = retrieve_context(root, ["app.py"], cache_file=path)
    assert result["status"] == "complete"
    return result["cache"]["status"]


@pytest.fixture
def root(tmp_path):
    (tmp_path / "app.py").write_text("value = 1\n")
    return tmp_path


@pytest.mark.parametrize("kind,denied", [("graph", "write_failed"), ("context", "not_stored")])
@pytest.mark.parametrize("name,contents", [
    ("openapi.json", '{"openapi":"3.0.3"}\n'),
    ("settings.json", '{"database":"important"}\n'),
    ("output.json", "not valid json; still user data\n"),
])
def test_unrelated_cache_destination_preserved(kind, denied, name, contents, root):
    path = root / name
    path.write_text(contents)
    assert run_cache(kind, root, path) == denied
    assert path.read_text() == contents


@pytest.mark.parametrize("kind,denied", [("graph", "write_failed"), ("context", "not_stored")])
def test_unrecognizable_corrupt_cache_falls_back_without_replacement(kind, denied, root):
    path = root / "cache.json"
    assert run_cache(kind, root, path) == "stored"
    path.write_text("{broken")
    assert run_cache(kind, root, path) == denied
    assert path.read_text() == "{broken"


@pytest.mark.parametrize("kind", ["graph", "context"])
def test_owned_cache_can_be_refreshed_and_reused(kind, root):
    path = root / "cache.json"
    assert run_cache(kind, root, path) == "stored"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert run_cache(kind, root, path) == "hit"
    (root / "app.py").write_text("value = 2\n")
    assert run_cache(kind, root, path) in {"stored", "rebuilt"}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert run_cache(kind, root, path) == "hit"


@pytest.mark.parametrize("kind,denied", [("graph", "write_failed"), ("context", "not_stored")])
def test_project_manifest_name_never_becomes_cache_output(kind, denied, root):
    cache = root / "cache.json"
    assert run_cache(kind, root, cache) == "stored"
    protected = root / "openapi.json"
    contents = cache.read_bytes()
    protected.write_bytes(contents)
    assert run_cache(kind, root, protected) == denied
    assert protected.read_bytes() == contents


@pytest.mark.parametrize("kind,denied", [("graph", "write_failed"), ("context", "not_stored")])
def test_destination_created_during_analysis_is_preserved(kind, denied, root, monkeypatch):
    import daddy_reviews.context_engine as context_module
    import daddy_reviews.graph_cache as graph_module
    path = root / "cache.json"
    module = graph_module if kind == "graph" else context_module
    original = module.build_graph

    def concurrently_created(*args, **kwargs):
        result = original(*args, **kwargs)
        path.write_text(json.dumps({"unrelated": "created during analysis"}))
        return result

    monkeypatch.setattr(module, "build_graph", concurrently_created)
    assert run_cache(kind, root, path) == denied
    assert json.loads(path.read_text()) == {"unrelated": "created during analysis"}


@pytest.mark.parametrize("kind,denied", [("graph", "write_failed"), ("context", "not_stored")])
@pytest.mark.parametrize("existing", [False, True])
def test_cache_destination_changed_during_staging_is_preserved(kind, denied, existing, root, monkeypatch):
    import os
    path = root / "cache.json"
    replacement = {"unrelated": "edited while cache was being written"}
    if existing:
        assert run_cache(kind, root, path) == "stored"
        replacement["format"] = json.loads(path.read_text())["format"]
        (root / "app.py").write_text("value = 2\n")
    original = os.fsync

    def edit_before_publication(fd):
        original(fd)
        path.write_text(json.dumps(replacement))

    monkeypatch.setattr(os, "fsync", edit_before_publication)
    assert run_cache(kind, root, path) == denied
    assert json.loads(path.read_text()) == replacement
    assert not list(root.glob(".daddy-*.tmp"))


@pytest.mark.parametrize("kind,denied", [("graph", "write_failed"), ("context", "not_stored")])
def test_format_marker_alone_does_not_authorize_replacement(kind, denied, root):
    path = root / "cache.json"
    assert run_cache(kind, root, path) == "stored"
    value = {"format": json.loads(path.read_text())["format"], "note": "user data"}
    contents = json.dumps(value)
    path.write_text(contents)
    assert run_cache(kind, root, path) == denied
    assert path.read_text() == contents


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO is POSIX-only")
@pytest.mark.parametrize("kind,denied", [("graph", "write_failed"), ("context", "not_stored")])
def test_special_file_cache_never_blocks_reader(kind, denied, root):
    path = root / "cache.json"
    os.mkfifo(path)
    # A deadline keeps this regression bounded even if the reader blocks.
    program = """
from pathlib import Path
import sys
from daddy_reviews.context_engine import retrieve_context
from daddy_reviews.graph_cache import graph_with_cache
root, path = Path(sys.argv[2]), Path(sys.argv[3])
if sys.argv[1] == 'graph':
    graph, cache = graph_with_cache(root, path)
    assert graph['nodes']
else:
    result = retrieve_context(root, ['app.py'], cache_file=path)
    assert result['status'] == 'complete'
    cache = result['cache']
print(cache['status'])
"""
    result = subprocess.run([sys.executable, "-c", program, kind, str(root), str(path)],
                            capture_output=True, text=True, timeout=3)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == denied
    assert stat.S_ISFIFO(path.lstat().st_mode)


@pytest.mark.parametrize("kind,denied", [("graph", "write_failed"), ("context", "not_stored")])
def test_file_created_at_atomic_publication_is_not_clobbered(kind, denied, root, monkeypatch):
    path = root / "cache.json"
    original = os.link

    def collision(source, destination, *args, **kwargs):
        path.write_text("concurrent user data")
        return original(source, destination, *args, **kwargs)

    monkeypatch.setattr(os, "link", collision)
    assert run_cache(kind, root, path) == denied
    assert path.read_text() == "concurrent user data"
    assert not list(root.glob(".daddy-*.tmp"))


@pytest.mark.parametrize("kind", ["graph", "context"])
def test_cache_write_on_platform_without_fchmod(kind, root, monkeypatch):
    monkeypatch.delattr(os, "fchmod", raising=False)
    assert run_cache(kind, root, root / "cache.json") == "stored"
