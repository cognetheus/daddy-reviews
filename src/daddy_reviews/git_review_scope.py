"""Pinned Git-object inputs for committed reviews, without checkout or filters.

Revisions are resolved once in the target repository. Every later Git read runs
by object ID inside a temporary object-only repository that borrows the target's
object store through ``alternates``. That repository has no config, attributes,
grafts, replace refs, shallow boundary, hooks or worktree, so the captured scope
is a function of Git objects (and the Git version), not of local state.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import subprocess
import unicodedata
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic

from .diff import DiffError, MAX_PATCH_BYTES, parse_diff

MAX_FILES = 2000
MAX_FILE_BYTES = 1_000_000
MAX_SOURCE_BYTES = 32_000_000
MAX_TREE_BYTES = 2_000_000
MAX_COMPONENT_BYTES = 255
SCOPE_TIMEOUT = 60
WINDOWS_DEVICES = {'con', 'prn', 'aux', 'nul', 'conin$', 'conout$'} | {
    prefix + number for prefix in ('com', 'lpt') for number in '123456789¹²³'
}
OID = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z')
EMPTY_TREES = {40: '4b825dc642cb6eb9a060e54bf8d69288fbee4904',
               64: '6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321'}
REGULAR_MODES = {'100644', '100755'}
NULL_MODE = '000000'
FORMAT = 'daddy-reviews-committed-scope-v2'


class _ObjectRepository:
    """A temporary bare repository whose only content is borrowed objects."""

    def __init__(self, path: Path):
        self.path = path

    def __str__(self) -> str:
        return str(self.path)


def _git(root, args: list[str], limit: int, deadline: float,
         input_data: bytes | None = None) -> bytes:
    """Bound both pipes while Git runs; ignore ambient Git selectors/config."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
               GIT_ATTR_NOSYSTEM='1', GIT_NO_REPLACE_OBJECTS='1', GIT_GRAFT_FILE=os.devnull,
               GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0')
    location = (['--git-dir=' + str(root.path)] if isinstance(root, _ObjectRepository)
                else ['-C', str(root)])
    command = ['git', '--no-pager', *location, '-c', 'core.hooksPath=' + os.devnull,
               '-c', 'protocol.allow=never', '-c', 'core.attributesFile=' + os.devnull,
               '-c', 'core.fsmonitor=false', *args]
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise DiffError('Committed scope exceeded time budget')
    try:
        process = subprocess.Popen(command, env=env, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        raise DiffError('Git unavailable for committed scope') from exc
    output: dict[str, bytes] = {}

    def read_pipe(name, stream, maximum):
        output[name] = stream.read(maximum + 1)
        if len(output[name]) > maximum:
            process.kill()

    readers = [Thread(target=read_pipe, args=('stdout', process.stdout, limit), daemon=True),
               Thread(target=read_pipe, args=('stderr', process.stderr, 4096), daemon=True)]
    for reader in readers:
        reader.start()
    # The only supplied input is a bounded list of object IDs. Feed concurrently
    # because cat-file may fill stdout before it has consumed the complete list.
    def write_input():
        try:
            if input_data:
                process.stdin.write(input_data)
        except (BrokenPipeError, OSError):
            pass
        finally:
            process.stdin.close()
    writer = Thread(target=write_input, daemon=True)
    writer.start()
    timed_out = False
    try:
        process.wait(timeout=min(30, remaining))
    except subprocess.TimeoutExpired:
        timed_out = True
        process.kill()
        process.wait()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        writer.join()
        for reader in readers:
            reader.join()
        process.stdout.close()
        process.stderr.close()
    if timed_out:
        raise DiffError('Git timed out while capturing committed scope')
    if len(output['stdout']) > limit or len(output['stderr']) > 4096:
        raise DiffError('Git committed scope output exceeds safety limit')
    if process.returncode:
        # Do not reflect arbitrary repository/config text into diagnostics.
        raise DiffError('Git could not resolve or read committed review objects')
    return output['stdout']


def _revision(root, ref, deadline):
    if not isinstance(ref, str) or not ref or ref.startswith('-') or '\x00' in ref or len(ref) > 1024:
        raise DiffError('Invalid revision')
    value = _git(root, ['rev-parse', '--verify', '--end-of-options', ref + '^{commit}'],
                 200, deadline).decode('ascii').strip()
    if not OID.fullmatch(value):
        raise DiffError('Invalid resolved commit object')
    return value


@contextmanager
def _object_repository(root, oid_length: int, deadline: float):
    objects = _git(root, ['rev-parse', '--path-format=absolute', '--git-path', 'objects'],
                   8192, deadline).decode('utf-8', 'strict').strip()
    if not objects or '\n' in objects or not Path(objects).is_absolute() or not Path(objects).is_dir():
        raise DiffError('Git object store is unavailable')
    with TemporaryDirectory(prefix='daddy-objects-') as directory:
        path = Path(directory)
        (path / 'objects' / 'info').mkdir(parents=True)
        (path / 'refs').mkdir()
        (path / 'HEAD').write_text('ref: refs/heads/daddy-unused\n', encoding='ascii')
        config = '[core]\n\trepositoryformatversion = %d\n\tbare = true\n' % (1 if oid_length == 64 else 0)
        if oid_length == 64:
            config += '[extensions]\n\tobjectformat = sha256\n'
        (path / 'config').write_text(config, encoding='ascii')
        (path / 'objects' / 'info' / 'alternates').write_text(objects + '\n', encoding='utf-8')
        yield _ObjectRepository(path)


def _escapes(value: str) -> bool:
    """Paths that could escape, alias Git metadata or corrupt line-based output."""
    return (not value or len(value) > 1024 or value.startswith('/')
            or any(ord(c) < 32 or ord(c) == 127 for c in value)
            or any(p in {'', '.', '..'} or p.casefold().rstrip(' .') == '.git'
                   for p in value.split('/')))


def _portable(value: str) -> bool:
    path = PurePosixPath(value)
    return (not PureWindowsPath(value).drive and str(path) == value
            and not any(c in '\\:<>"|?*' for c in value)
            and all(not p.endswith((' ', '.')) and len(p.encode('utf-8')) <= MAX_COMPONENT_BYTES
                    and p.split('.', 1)[0].rstrip(' ').casefold() not in WINDOWS_DEVICES
                    for p in value.split('/')))


def _safe_path(value: str) -> bool:
    """True only for contained, portable paths that may be materialized."""
    return not _escapes(value) and _portable(value)


def _decode_path(raw: bytes) -> str:
    try:
        path = raw.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise DiffError('Unsafe Git source path: not UTF-8') from exc
    if _escapes(path):
        raise DiffError('Unsafe Git source path')
    return path


def _fold(value: str) -> str:
    """Canonical caseless key (Unicode D145) for case/normalization collisions."""
    return unicodedata.normalize('NFD', unicodedata.normalize('NFD', value).casefold())


def _is_text(raw: bytes) -> bool:
    if b'\x00' in raw:
        return False
    try:
        raw.decode('utf-8')
    except UnicodeDecodeError:
        return False
    return True


def _blob_sizes(repo, oids, deadline) -> dict[str, int]:
    output = _git(repo, ['cat-file', '--batch-check'], len(oids) * 100, deadline,
                  ''.join(oid + '\n' for oid in oids).encode('ascii'))
    lines = output.decode('ascii', 'strict').splitlines()
    if len(lines) != len(oids):
        raise DiffError('Git batch check mismatch')
    sizes = {}
    for oid, line in zip(oids, lines):
        parts = line.split()
        if len(parts) != 3 or parts[0] != oid or parts[1] != 'blob' or not parts[2].isdigit():
            raise DiffError('Git batch check mismatch')
        sizes[oid] = int(parts[2])
    return sizes


def _read_blobs(repo, oids, deadline) -> dict[str, bytes]:
    """Read blobs and verify every byte against its object identity."""
    unique = list(dict.fromkeys(oids))
    if not unique:
        return {}
    sizes = _blob_sizes(repo, unique, deadline)
    batch = _git(repo, ['cat-file', '--batch'], sum(sizes.values()) + len(unique) * 100, deadline,
                 ''.join(oid + '\n' for oid in unique).encode('ascii'))
    blobs, offset = {}, 0
    for oid in unique:
        size = sizes[oid]
        end = batch.find(b'\n', offset)
        if end < 0 or batch[offset:end] != f'{oid} blob {size}'.encode('ascii'):
            raise DiffError('Git batch object header mismatch')
        offset = end + 1
        raw = batch[offset:offset + size]
        offset += size
        if len(raw) != size or batch[offset:offset + 1] != b'\n':
            raise DiffError('Git batch object content mismatch')
        offset += 1
        object_hash = hashlib.sha1 if len(oid) == 40 else hashlib.sha256
        if object_hash(f'blob {size}\0'.encode('ascii') + raw).hexdigest() != oid:
            raise DiffError('Git blob bytes do not match their object identity')
        blobs[oid] = raw
    if offset != len(batch):
        raise DiffError('Unexpected trailing Git batch data')
    return blobs


def _raw_changes(repo, merge_base, head_id, deadline) -> list[dict]:
    raw = _git(repo, ['--attr-source=' + EMPTY_TREES[len(head_id)], 'diff', '--raw', '-z',
                      '--no-abbrev', '--no-ext-diff', '--no-textconv', '--find-renames',
                      '-l1000', '--ignore-submodules=none', merge_base, head_id, '--'],
               MAX_TREE_BYTES, deadline)
    fields = raw.split(b'\x00')
    if fields[-1] != b'':
        raise DiffError('Malformed Git raw diff')
    fields.pop()
    changes, index = [], 0
    while index < len(fields):
        meta = fields[index].decode('ascii', 'strict').split()
        if len(meta) != 5 or not meta[0].startswith(':'):
            raise DiffError('Malformed Git raw diff')
        old_mode, new_mode, old_oid, new_oid, status = meta[0][1:], *meta[1:]
        if not (OID.fullmatch(old_oid) and OID.fullmatch(new_oid)):
            raise DiffError('Malformed Git raw diff')
        letter = status[0]
        count = 2 if letter in 'RC' else 1
        if index + count >= len(fields):
            raise DiffError('Malformed Git raw diff')
        paths = [_decode_path(value) for value in fields[index + 1:index + 1 + count]]
        index += 1 + count
        old_path, new_path = (paths if count == 2 else (paths[0], paths[0]))
        status_name = {'A': 'added', 'D': 'deleted', 'R': 'renamed', 'C': 'copied',
                       'T': 'type_changed'}.get(letter, 'modified')
        if letter == 'A':
            old_path = ''
        if letter == 'D':
            new_path = ''
        changes.append({'old_path': old_path, 'new_path': new_path, 'status': status_name,
                        'old_mode': old_mode, 'new_mode': new_mode,
                        'old_oid': old_oid, 'new_oid': new_oid})
    return changes


def _mode_reason(mode: str) -> str | None:
    if mode == NULL_MODE or mode in REGULAR_MODES:
        return None
    return {'120000': 'symlink', '160000': 'gitlink'}.get(mode, 'unsupported_mode')


def _quote(path: str) -> str:
    """Git C-style quoting equivalent to core.quotePath=true."""
    if all(32 <= ord(c) < 127 and c not in '"\\' for c in path):
        return path
    escapes = {7: 'a', 8: 'b', 9: 't', 10: 'n', 11: 'v', 12: 'f', 13: 'r', 34: '"', 92: '\\'}
    out = []
    for byte in path.encode('utf-8'):
        if byte in escapes:
            out.append('\\' + escapes[byte])
        elif 32 <= byte < 127:
            out.append(chr(byte))
        else:
            out.append('\\%03o' % byte)
    return '"' + ''.join(out) + '"'


def _whole_file_hunk(text: str, added: bool) -> list[str]:
    lines = text.split('\n')
    missing_newline = bool(text) and not text.endswith('\n')
    if not missing_newline:
        lines.pop()
    if not lines:
        return []
    count = len(lines)
    span = '1' if count == 1 else f'1,{count}'
    header = f'@@ -0,0 +{span} @@' if added else f'@@ -{span} +0,0 @@'
    body = [('+' if added else '-') + line for line in lines]
    if missing_newline:
        body.append('\\ No newline at end of file')
    return [header, *body]


def _blob_hunks(repo, old_oid, new_oid, deadline, limit) -> list[str]:
    output = _git(repo, ['--attr-source=' + EMPTY_TREES[len(old_oid)], 'diff', '--text',
                         '--no-ext-diff', '--no-textconv', '--no-color', '--full-index',
                         '--diff-algorithm=myers', '--indent-heuristic', '--inter-hunk-context=0',
                         '--unified=0', '--output-indicator-new=+', '--output-indicator-old=-',
                         '--output-indicator-context= ', old_oid, new_oid], limit, deadline)
    try:
        lines = output.decode('utf-8').split('\n')
    except UnicodeDecodeError as exc:
        raise DiffError('Committed text diff is not UTF-8') from exc
    if lines and lines[-1] == '':
        lines.pop()
    start = next((i for i, line in enumerate(lines) if line.startswith('@@ ')), len(lines))
    hunks = []
    for line in lines[start:]:
        if line.startswith('@@ '):
            close = line.find(' @@', 3)
            if close < 0:
                raise DiffError('Malformed Git hunk header')
            line = line[:close + 3]  # function context depends on drivers; drop it
        hunks.append(line)
    return hunks


def _section(change: dict, hunks: list[str]) -> str:
    old, new = change['old_path'], change['new_path']
    status = change['status']
    lines = [f"diff --git {_quote('a/' + (old or new))} {_quote('b/' + (new or old))}"]
    if status == 'added':
        lines.append(f"new file mode {change['new_mode']}")
    elif status == 'deleted':
        lines.append(f"deleted file mode {change['old_mode']}")
    elif change['old_mode'] != change['new_mode']:
        lines += [f"old mode {change['old_mode']}", f"new mode {change['new_mode']}"]
    if status == 'renamed':
        lines += [f'rename from {_quote(old)}', f'rename to {_quote(new)}']
    if hunks:
        lines.append('--- ' + (_quote('a/' + old) if old else '/dev/null'))
        lines.append('+++ ' + (_quote('b/' + new) if new else '/dev/null'))
        lines += hunks
    return '\n'.join(lines) + '\n'


def _textual_patch(repo, changes, deadline, tree_exclusions):
    """Diff only verified UTF-8 regular-file pairs; record every other change.

    A change whose head path was excluded from materialization is excluded from
    the patch with the same reason, so hunks never cite unavailable source.
    Each pair is diffed blob-to-blob by object ID: no pathspecs or attributes.
    """
    excluded, candidates = [], []
    for change in changes:
        reason = (tree_exclusions.get(change['new_path'])
                  or _mode_reason(change['old_mode']) or _mode_reason(change['new_mode']))
        if reason:
            excluded.append((change, reason))
        else:
            candidates.append(change)
    real = lambda change: [oid for oid in (change['old_oid'], change['new_oid']) if set(oid) != {'0'}]
    oids = list(dict.fromkeys(oid for change in candidates for oid in real(change)))
    sizes = _blob_sizes(repo, oids, deadline) if oids else {}
    readable = []
    for change in candidates:
        if any(sizes[oid] > MAX_FILE_BYTES for oid in real(change)):
            excluded.append((change, 'file_size_limit'))
        else:
            readable.append(change)
    if sum(sizes[oid] for oid in dict.fromkeys(o for c in readable for o in real(c))) > MAX_SOURCE_BYTES:
        raise DiffError('Committed changed source exceeds aggregate byte limit')
    blobs = _read_blobs(repo, [oid for change in readable for oid in real(change)], deadline)
    sections, used = [], 0
    for change in sorted(readable, key=lambda c: (c['new_path'] or c['old_path'], c['old_path'])):
        if not all(_is_text(blobs[oid]) for oid in real(change)):
            excluded.append((change, 'binary_or_non_utf8'))
            continue
        if change['status'] == 'added':
            hunks = _whole_file_hunk(blobs[change['new_oid']].decode('utf-8'), True)
        elif change['status'] == 'deleted':
            hunks = _whole_file_hunk(blobs[change['old_oid']].decode('utf-8'), False)
        elif change['old_oid'] == change['new_oid']:
            hunks = []
        else:
            hunks = _blob_hunks(repo, change['old_oid'], change['new_oid'], deadline,
                                max(MAX_PATCH_BYTES - used, 0))
        section = _section(change, hunks)
        used += len(section.encode('utf-8'))
        if used > MAX_PATCH_BYTES:
            raise DiffError('Committed patch exceeds safety limit')
        sections.append((change, section))
    patch = ''.join(section for _, section in sections)
    touched = lambda old, new: tuple(sorted({old, new} - {''}))
    parsed = sorted(touched(item.old_path, item.new_path) for item in parse_diff(patch))
    expected = sorted(touched(c['old_path'], c['new_path']) for c, _ in sections)
    if parsed != expected:
        raise DiffError('Committed patch does not match classified text changes')
    records = sorted(({'old_path': change['old_path'], 'new_path': change['new_path'],
                       'status': change['status'], 'reason': reason} for change, reason in excluded),
                     key=lambda row: (row['new_path'] or row['old_path'], row['reason']))
    return patch, records


def _tree_entries(repo, head_id, deadline):
    tree = _git(repo, ['ls-tree', '-r', '-l', '-z', '--full-tree', head_id], MAX_TREE_BYTES, deadline)
    records = tree.split(b'\x00')
    if records[-1] != b'' or len(records) - 1 > MAX_FILES:
        raise DiffError('Committed tree exceeds file-count limit or is malformed')
    rows = []
    for record in records[:-1]:
        metadata, separator, raw_path = record.partition(b'\t')
        parts = metadata.decode('ascii', 'replace').split()
        if not separator or len(parts) != 4 or not OID.fullmatch(parts[2]):
            raise DiffError('Malformed Git tree object')
        mode, kind, oid, size_text = parts
        if size_text != '-' and not size_text.isdigit():
            raise DiffError('Invalid Git blob size')
        rows.append((_decode_path(raw_path), mode, kind, oid, int(size_text) if size_text != '-' else 0))
    # A key collides when spelled differently, when listed twice, or when it is
    # both a file and a directory prefix (possible in crafted trees).
    spellings: dict[str, set[str]] = {}
    files: dict[str, int] = {}
    directories: set[str] = set()
    for path, *_ in rows:
        parts = path.split('/')
        for index in range(1, len(parts) + 1):
            component = '/'.join(parts[:index])
            key = _fold(component)
            spellings.setdefault(key, set()).add(component)
            if index == len(parts):
                files[key] = files.get(key, 0) + 1
            else:
                directories.add(key)
    colliding = {key for key, values in spellings.items()
                 if len(values) > 1 or files.get(key, 0) > 1 or (key in files and key in directories)}
    entries, excluded, total = [], [], 0
    for path, mode, kind, oid, size in rows:
        parts = path.split('/')
        reason = ('path_collision' if any(_fold('/'.join(parts[:i])) in colliding
                                          for i in range(1, len(parts) + 1))
                  else 'nonportable_path' if not _portable(path)
                  else 'symlink' if mode == '120000' else 'gitlink' if mode == '160000'
                  else 'unsupported_mode' if mode not in REGULAR_MODES or kind != 'blob' else None)
        if not reason and size > MAX_FILE_BYTES:
            reason = 'file_size_limit'
        if reason:
            excluded.append({'path': path, 'reason': reason})
            continue
        total += size
        if total > MAX_SOURCE_BYTES:
            raise DiffError('Committed source exceeds aggregate byte limit')
        entries.append((path, oid, size))
    return entries, excluded


def _git_version(root, deadline) -> str:
    text = _git(root, ['version'], 200, deadline).decode('ascii', 'replace').strip()
    return text[:80]


@contextmanager
def committed_scope(root: Path, base: str = 'HEAD~1', head: str = 'HEAD'):
    """Yield an isolated source directory, patch and immutable input provenance.

    Source files are never executed. Symlinks, gitlinks, binary, non-UTF-8,
    nonportable, colliding and oversized files are explicitly omitted. Escaping
    paths, capacity and Git errors abort. Repository-local config, attributes,
    grafts, replace refs and the working tree cannot alter the capture. This
    authenticates source to local Git objects, not authorship or signatures.
    """
    root = Path(root).resolve()
    deadline = monotonic() + SCOPE_TIMEOUT
    base_id, head_id = _revision(root, base, deadline), _revision(root, head, deadline)
    if len(base_id) != len(head_id):
        raise DiffError('Mixed Git object formats')
    git_version = _git_version(root, deadline)
    with _object_repository(root, len(head_id), deadline) as repo:
        bases = _git(repo, ['merge-base', '--all', base_id, head_id], 1024, deadline).decode('ascii').splitlines()
        if len(bases) != 1 or not OID.fullmatch(bases[0]):
            raise DiffError('Committed scope requires one unambiguous merge base')
        merge_base = bases[0]
        entries, excluded = _tree_entries(repo, head_id, deadline)
        changes = _raw_changes(repo, merge_base, head_id, deadline)
        patch, excluded_changes = _textual_patch(repo, changes, deadline,
                                                 {row['path']: row['reason'] for row in excluded})
        blobs = _read_blobs(repo, [oid for _, oid, _ in entries], deadline)
    files = []
    with TemporaryDirectory(prefix='daddy-committed-review-') as directory:
        source_root = Path(directory)
        for path, oid, size in entries:
            raw = blobs[oid]
            if not _is_text(raw):
                excluded.append({'path': path, 'reason': 'binary_or_non_utf8'})
                continue
            target = source_root / path
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as stream:
                    stream.write(raw)
            except OSError as exc:
                raise DiffError('Committed source could not be materialized') from exc
            files.append({'path': path, 'git_blob': oid, 'sha256': hashlib.sha256(raw).hexdigest(),
                          'size_bytes': size})
        excluded.sort(key=lambda row: (row['path'], row['reason']))
        identity = {'head_commit': head_id, 'files': files, 'excluded_files': excluded}
        snapshot_id = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        patch_sha256 = hashlib.sha256(patch.encode()).hexdigest()
        review_identity = {'snapshot_id': snapshot_id, 'base_commit': base_id,
                           'merge_base_commit': merge_base, 'patch_sha256': patch_sha256,
                           'excluded_changes': excluded_changes}
        review_id = hashlib.sha256(json.dumps(review_identity, sort_keys=True,
                                              separators=(',', ':')).encode()).hexdigest()
        provenance = {'format': FORMAT, 'source_kind': 'git_commit_objects',
                      'patch_authenticated': True, 'base_commit': base_id, 'head_commit': head_id,
                      'merge_base_commit': merge_base, 'snapshot_id': snapshot_id,
                      'review_id': review_id, 'patch_sha256': patch_sha256, 'git_version': git_version,
                      'coverage': 'partial' if excluded or excluded_changes else 'complete',
                      'coverage_meaning': ('materialized head source and reviewable changes; '
                                           'analyzer coverage remains bounded'),
                      'files': files, 'excluded_files': excluded, 'excluded_changes': excluded_changes,
                      'limitations': ['Local Git object identity does not verify authorship or signatures.',
                                      'Working tree, index and untracked changes are outside committed scope.',
                                      'Repository config and attributes are ignored; text is classified '
                                      'from verified blob bytes and diffed with a pinned algorithm.']}
        if monotonic() > deadline:
            raise DiffError('Committed scope exceeded time budget')
        yield source_root, patch, provenance
