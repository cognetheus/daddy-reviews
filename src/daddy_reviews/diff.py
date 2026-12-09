"""Deterministic unified Git diff parsing (read-only, independent of GitHub APIs)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
import subprocess
from pathlib import Path

HUNK = re.compile(r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@')
MAX_PATCH_BYTES = 8_000_000


class DiffError(ValueError):
    """Invalid, unsupported or unsafe diff input."""


@dataclass(frozen=True)
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int


@dataclass
class FileDiff:
    old_path: str
    new_path: str
    status: str = "modified"
    hunks: list[Hunk] = field(default_factory=list)
    added_lines: list[int] = field(default_factory=list)
    deleted_lines: list[int] = field(default_factory=list)
    binary: bool = False

    def as_dict(self) -> dict:
        return asdict(self)


def _path(raw: str, prefix: str = "") -> str:
    """Decode Git C quoting, preserving whitespace and UTF-8 octal bytes."""
    value = raw
    if raw.startswith('"'):
        if not raw.endswith('"') or len(raw) < 2:
            raise DiffError('Unterminated quoted Git path')
        data = bytearray()
        index = 1
        escapes = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11,
                   "f": 12, "r": 13, '"': 34, "\\": 92}
        while index < len(raw) - 1:
            char = raw[index]
            if char == '"':
                raise DiffError('Unexpected quote in Git path')
            if char != "\\":
                data.extend(char.encode('utf-8'))
                index += 1
                continue
            index += 1
            if index >= len(raw) - 1:
                raise DiffError('Incomplete Git path escape')
            char = raw[index]
            if char in escapes:
                data.append(escapes[char])
                index += 1
            elif re.fullmatch(r'[0-3][0-7]{2}', raw[index:index + 3]):
                data.append(int(raw[index:index + 3], 8))
                index += 3
            else:
                raise DiffError('Invalid Git path escape')
        try:
            value = data.decode('utf-8')
        except UnicodeDecodeError as exc:
            raise DiffError('Git path is not UTF-8') from exc
    if not value or "\x00" in value:
        raise DiffError('Empty or NUL Git path')
    if value == "/dev/null":
        return ""
    if prefix:
        if not value.startswith(prefix) or len(value) == len(prefix):
            raise DiffError('Missing Git path prefix')
        return value[len(prefix):]
    return value


def _header_paths(raw: str) -> list[tuple[str, str]]:
    # Unquoted Git headers allow spaces, including the apparent separator " b/".
    # Keep possible splits until authoritative file/rename headers disambiguate.
    if len(raw) > 8192:
        raise DiffError('Git path header exceeds safety limit')
    candidates = []
    splits = 0
    for match in re.finditer(r' (?=(?:b/|"b/))', raw):
        splits += 1
        if splits > 128:
            raise DiffError('Git path ambiguity exceeds safety limit')
        try:
            pair = (_path(raw[:match.start()], 'a/'),
                    _path(raw[match.end():], 'b/'))
        except DiffError:
            continue
        candidates.append(pair)
    if not candidates:
        raise DiffError('Malformed diff header')
    return candidates


def parse_diff(patch: str) -> list[FileDiff]:
    """Parse changed lines and file status without making claims about behavior.

    Only actual '+'/'-' lines are counted, not hunk context or header lines.
    FileDiff line numbers refer to the new file for additions and old for removals.
    """
    if len(patch.encode('utf-8')) > MAX_PATCH_BYTES:
        raise DiffError("Patch exceeds safety limit")
    results: list[FileDiff] = []
    current: FileDiff | None = None
    old_line = new_line = 0
    in_hunk = False
    candidates: list[tuple[str, str]] = []
    observed_old: str | None = None
    observed_new: str | None = None

    def finish() -> None:
        if current is None:
            return
        matches = [(old, new) for old, new in candidates
                   if (not observed_old or old == observed_old)
                   and (not observed_new or new == observed_new)]
        if len(matches) > 1 and observed_old is None and observed_new is None:
            matches = [(old, new) for old, new in matches if old == new]
        if len(matches) != 1:
            raise DiffError('Ambiguous or inconsistent Git path headers')
        old, new = matches[0]
        current.old_path = old if observed_old is None else observed_old
        current.new_path = new if observed_new is None else observed_new

    for line in patch.split('\n'):
        if line.startswith('diff --git '):
            finish()
            candidates = _header_paths(line[len('diff --git '):])
            observed_old = observed_new = None
            current = FileDiff(*candidates[0])
            results.append(current)
            in_hunk = False
            continue
        if current is None:
            continue
        if line.startswith('new file mode '):
            current.status = 'added'
        elif line.startswith('deleted file mode '):
            current.status = 'deleted'
        elif line.startswith('rename from '):
            current.status = 'renamed'
            observed_old = _path(line[len('rename from '):])
        elif line.startswith('rename to '):
            observed_new = _path(line[len('rename to '):])
        elif line.startswith('Binary files ') or line == 'GIT binary patch':
            current.binary = True
            in_hunk = False
        elif not in_hunk and line.startswith('--- '):
            observed_old = _path(line[4:].removesuffix('\t'), 'a/')
        elif not in_hunk and line.startswith('+++ '):
            observed_new = _path(line[4:].removesuffix('\t'), 'b/')
        elif (match := HUNK.match(line)):
            old_line = int(match[1])
            new_line = int(match[3])
            current.hunks.append(Hunk(old_line, int(match[2] or 1), new_line, int(match[4] or 1)))
            in_hunk = True
        elif in_hunk:
            if line.startswith('+'):
                current.added_lines.append(new_line)
                new_line += 1
            elif line.startswith('-'):
                current.deleted_lines.append(old_line)
                old_line += 1
            elif line.startswith(' '):
                old_line += 1
                new_line += 1
            elif line.startswith('\\ No newline at end of file'):
                continue
            else:
                in_hunk = False
    finish()
    return results


def _git(root: Path, *args: str) -> str:
    try:
        result = subprocess.run(['git', '-C', str(root), *args], text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DiffError(f'Git unavailable or timed out: {type(exc).__name__}') from exc
    if result.returncode != 0:
        raise DiffError(f"Git command failed: {result.stderr.strip()[:400]}")
    if len(result.stdout.encode('utf-8')) > MAX_PATCH_BYTES:
        raise DiffError('Git output exceeds safety limit')
    return result.stdout.strip() if args and args[0]=='rev-parse' else result.stdout


def git_diff(root: Path, base: str = 'HEAD~1', head: str = 'HEAD') -> str:
    """Read diff between revisions. No shell execution, network, or Git writes."""
    for ref in (base, head):
        if not ref or ref.startswith('-') or '\x00' in ref:
            raise DiffError('Invalid revision')
    root = root.resolve()
    base_sha = _git(root, 'rev-parse', '--verify', '--end-of-options', base + '^{commit}')
    head_sha = _git(root, 'rev-parse', '--verify', '--end-of-options', head + '^{commit}')
    return _git(root, '-c', 'core.quotePath=false', 'diff', '--no-ext-diff',
                '--no-textconv', '--find-renames', '--unified=0',
                f'{base_sha}...{head_sha}', '--')
