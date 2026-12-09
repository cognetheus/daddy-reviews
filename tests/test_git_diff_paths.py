"""Parse real Git output rather than hand-quoting filenames in fixtures."""
import subprocess

import pytest

from daddy_reviews.diff import git_diff, parse_diff


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), "-c", "core.hooksPath=/dev/null",
         "-c", "commit.gpgsign=false", "-c", "user.name=Diff fixture",
         "-c", "user.email=fixture@example.invalid", *args],
        check=True, capture_output=True, text=True, timeout=15,
    ).stdout


@pytest.fixture
def root(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "commit", "--allow-empty", "-qm", "test: base")
    return tmp_path


@pytest.mark.parametrize("name", ["space name.py", "part b/space name.py", " leading.py",
                                  "trailing.py ", 'quote"name.py', "back\\slash.py", "café.py"])
def test_actual_git_added_path_preserved(root, name):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("value = 1\n")
    git(root, "add", "--", name)
    git(root, "commit", "-qm", "test: add source")
    changes = parse_diff(git_diff(root))
    assert len(changes) == 1
    assert changes[0].new_path == name
    assert changes[0].old_path == ""
    assert changes[0].added_lines == [1]


def test_octal_utf8_paths_from_git_quote_path_true(root):
    (root / "café.py").write_text("value = 1\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "test: unicode source")
    patch = git(root, "-c", "core.quotePath=true", "diff", "--no-ext-diff", "--no-textconv", "HEAD~1", "HEAD")
    assert "\\303\\251" in patch
    assert parse_diff(patch)[0].new_path == "café.py"


def test_real_rename_paths_with_spaces_and_header_separators(root):
    old, new = "part b/old name.py", "second b/new name.py"
    (root / old).parent.mkdir()
    (root / old).write_text("value = 1\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "test: original source")
    (root / new).parent.mkdir()
    git(root, "mv", "--", old, new)
    git(root, "commit", "-qm", "test: rename source")
    change = parse_diff(git_diff(root))[0]
    assert (change.status, change.old_path, change.new_path) == ("renamed", old, new)


def test_header_like_hunk_content_is_not_a_path_header(root):
    (root / "app.py").write_text("-- value\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "test: old expression")
    (root / "app.py").write_text("++ value\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "test: new expression")
    change = parse_diff(git_diff(root))[0]
    assert (change.old_path, change.new_path) == ("app.py", "app.py")
    assert change.deleted_lines == change.added_lines == [1]


def test_excessively_ambiguous_header_is_rejected_before_candidate_allocation():
    from daddy_reviews.diff import DiffError
    with pytest.raises(DiffError, match="limit"):
        parse_diff("diff --git a/" + " b/x" * 2000 + "\n")


@pytest.mark.parametrize("header", ["a/ b/", '"a/\\000.py" "b/\\000.py"'])
def test_empty_and_nul_paths_are_rejected(header):
    from daddy_reviews.diff import DiffError
    with pytest.raises(DiffError):
        parse_diff("diff --git " + header + "\n")
