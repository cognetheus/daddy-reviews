"""M09A.2 review scopes: immutable source snapshots for every review mode.

Modes:
- ``branch``: merge base of an explicit base and head, versus head objects.
- ``commit``: ``head^`` versus head objects.
- ``repo``: the whole head tree, with no patch (clean-checkout review).
- ``staged``: HEAD versus index objects.
- ``working``: HEAD versus captured working-tree bytes, including untracked,
  non-ignored files.

Every mode yields ``(source_root, patch, provenance)`` where the patch is
generated from exactly the bytes in ``source_root``. Git reads run in the
object-only repository from :mod:`git_review_scope`. Working bytes are hashed
in Python and written as loose objects only into that temporary repository,
never into the reviewed repository. Snapshots can be persisted read-only for
native agents, verified later, and released.
"""
from __future__ import annotations

from contextlib import contextmanager
import errno
import re
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
from tempfile import mkdtemp
from time import monotonic, time
import zlib

from . import git_review_scope as objects
from .diff import DiffError

MODES = ('working', 'staged', 'branch', 'commit', 'repo')
SCOPE_FORMAT = 'daddy-reviews-review-scope-v1'
SCOPE_DIR_FORMAT = 'daddy-reviews-scope-dir-v1'
MAX_SCOPE_JSON_BYTES = 32_000_000
MAX_HASH_BYTES = 256_000_000
SOURCE_KINDS = {'branch': 'git_commit_objects', 'commit': 'git_commit_objects',
                'repo': 'git_commit_objects', 'staged': 'git_index_objects',
                'working': 'working_tree_capture'}
LIMITATIONS = {
    'staged': ['Index objects only; unstaged and untracked bytes are outside staged scope.'],
    'working': ['Working bytes are captured once; later edits are detected by scope verification.',
                'Ignored files are outside working scope; rename detection is not applied.'],
    'repo': ['Repository scope has no patch; reviewers select bounded critical flows.'],
}


def _null(length: int) -> str:
    return '0' * length


def _toplevel(root: Path, deadline: float) -> Path:
    raw = objects._git(root, ['rev-parse', '--path-format=absolute', '--show-toplevel'],
                       8192, deadline).decode('utf-8', 'strict').strip()
    top = Path(raw)
    if not raw or '\n' in raw or not top.is_absolute() or not top.is_dir():
        raise DiffError('Review scope requires a Git working tree')
    return top.resolve()


def _object_format(top: Path, deadline: float) -> int:
    name = objects._git(top, ['rev-parse', '--show-object-format'], 64, deadline).decode('ascii').strip()
    if name not in ('sha1', 'sha256'):
        raise DiffError('Unsupported Git object format')
    return 40 if name == 'sha1' else 64


def _optional_head(top: Path, deadline: float) -> str | None:
    """HEAD commit, or None on an unborn branch (symbolic HEAD without a commit)."""
    try:
        return objects._revision(top, 'HEAD', deadline)
    except DiffError:
        objects._git(top, ['symbolic-ref', '-q', 'HEAD'], 4096, deadline)
        return None


def _tree_map(repo, head_id: str | None, deadline: float) -> dict[str, tuple[str, str]]:
    if head_id is None:
        return {}
    raw = objects._git(repo, ['ls-tree', '-r', '-z', '--full-tree', head_id],
                       objects.MAX_TREE_BYTES, deadline)
    result = {}
    for record in raw.split(b'\x00')[:-1]:
        metadata, separator, path = record.partition(b'\t')
        parts = metadata.decode('ascii', 'replace').split()
        if not separator or len(parts) != 3 or not objects.OID.fullmatch(parts[2]):
            raise DiffError('Malformed Git tree object')
        result[objects._decode_path(path)] = (parts[0], parts[2])
    return result


def _changes(old: dict, new: dict, length: int) -> list[dict]:
    changes = []
    for path in sorted(old.keys() | new.keys()):
        before, after = old.get(path), new.get(path)
        if before == after:
            continue
        old_mode, old_oid = before or (objects.NULL_MODE, _null(length))
        new_mode, new_oid = after or (objects.NULL_MODE, _null(length))
        status = ('added' if before is None else 'deleted' if after is None
                  else 'type_changed' if old_mode[:2] != new_mode[:2] else 'modified')
        changes.append({'old_path': '' if before is None else path,
                        'new_path': '' if after is None else path, 'status': status,
                        'old_mode': old_mode, 'new_mode': new_mode,
                        'old_oid': old_oid, 'new_oid': new_oid})
    return changes


def _write_loose(repo, raw: bytes, length: int) -> str:
    """Store bytes as a loose object in the temporary object repository only."""
    data = f'blob {len(raw)}\0'.encode('ascii') + raw
    oid = (hashlib.sha1 if length == 40 else hashlib.sha256)(data).hexdigest()
    target = repo.path / 'objects' / oid[:2] / oid[2:]
    if not target.exists():
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(zlib.compress(data))
    return oid


def _blob_oid(raw: bytes, length: int) -> str:
    data = f'blob {len(raw)}\0'.encode('ascii') + raw
    return (hashlib.sha1 if length == 40 else hashlib.sha256)(data).hexdigest()


ITA_FLAG = 0x20000000  # CE_INTENT_TO_ADD in Git's index entry flags


def _index_stats(top: Path, deadline: float) -> dict[str, tuple[int, int, int, int]]:
    """Stage-0 index stat data: ``path -> (mtime_s, mtime_ns, size, flags)`` from ``ls-files --debug``."""
    raw = objects._git(top, ['ls-files', '-z', '--debug', '--full-name'], objects.MAX_TREE_BYTES * 8,
                       deadline)
    found, position = {}, 0
    while position < len(raw):
        end = raw.find(b'\x00', position)
        stop = raw.find(b'\n', raw.find(b'flags: ', end))
        if end < 0 or stop < 0:
            raise DiffError('Malformed Git index listing')
        fields = dict(re.findall(rb'(\w+): ([0-9a-f:]+)', raw[end + 1:stop + 1]))
        try:
            seconds, nanos = (int(part) for part in fields[b'mtime'].split(b':'))
            stats = (seconds, nanos, int(fields[b'size']), int(fields[b'flags'], 16))
        except (KeyError, ValueError) as exc:
            raise DiffError('Malformed Git index listing') from exc
        path_bytes = raw[position:end]
        try:
            found[objects._decode_path(path_bytes)] = stats
        except DiffError:
            if stats[3] & ITA_FLAG:
                raise
        position = stop + 1
    return found


def _intent_to_add(top: Path, deadline: float) -> set[str]:
    """Paths added with ``git add -N``: listed in the index, but not staged content."""
    return {path for path, stats in _index_stats(top, deadline).items() if stats[3] & ITA_FLAG}


def _staged(top: Path, repo, length: int, head_id, source_root: Path, deadline: float):
    raw = objects._git(top, ['ls-files', '-s', '-z', '--full-name'], objects.MAX_TREE_BYTES, deadline)
    intent = _intent_to_add(top, deadline)
    index, unmerged = {}, set()
    for record in raw.split(b'\x00')[:-1]:
        metadata, separator, path_bytes = record.partition(b'\t')
        parts = metadata.decode('ascii', 'replace').split()
        if not separator or len(parts) != 3 or not objects.OID.fullmatch(parts[1]):
            raise DiffError('Malformed Git index listing')
        path = objects._decode_path(path_bytes)
        if parts[2] != '0':
            unmerged.add(path)
        elif path not in intent:
            index[path] = (parts[0], parts[1])
    if len(index) + len(unmerged) > objects.MAX_FILES:
        raise DiffError('Staged scope exceeds file-count limit')
    regular = [oid for mode, oid in index.values() if mode in objects.REGULAR_MODES]
    sizes = objects._blob_sizes(repo, list(dict.fromkeys(regular)), deadline) if regular else {}
    rows = [(path, mode, 'blob' if mode != '160000' else 'commit', oid, sizes.get(oid, 0))
            for path, (mode, oid) in sorted(index.items())]
    entries, excluded = objects._apply_path_policy(rows)
    excluded += [{'path': path, 'reason': 'unmerged'} for path in sorted(unmerged)]
    head = _tree_map(repo, head_id, deadline)
    new = dict(index)
    for path in unmerged:
        new[path] = ('100644', _null(length))
    changes = _changes(head, new, length)
    files, more = objects._materialize_blobs(repo, objects._materialization_order(entries, changes),
                                             source_root, deadline)
    return files, excluded + more, changes, {}


_DIR_FLAGS = (os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
              | getattr(os, 'O_CLOEXEC', 0))
_FILE_FLAGS = (os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
               | getattr(os, 'O_CLOEXEC', 0))
_ABSENT = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP)


class _Unstable(Exception):
    """The entry changed or became unreadable while it was being captured."""


def _beneath(top_fd: int, path: str, action):
    """Run ``action(dir_fd, name)`` on ``path`` without following any link.

    Every parent component is opened with ``O_NOFOLLOW | O_DIRECTORY`` relative
    to the previous one, so a symlinked or replaced parent directory reads as
    absent (as Git treats paths beyond a symbolic link), never as outside bytes.
    Returns None when the path is absent.
    """
    *parents, name = path.split('/')
    current = top_fd
    try:
        for part in parents:
            following = os.open(part, _DIR_FLAGS, dir_fd=current)
            if current != top_fd:
                os.close(current)
            current = following
        return action(current, name)
    except OSError as exc:
        if exc.errno in _ABSENT:
            return None
        raise _Unstable(path) from exc
    finally:
        if current != top_fd:
            os.close(current)


def _read_stable(dir_fd: int, name: str, size: int) -> bytes:
    """Read a regular file without following links; raise if it changes."""
    descriptor = os.open(name, _FILE_FLAGS, dir_fd=dir_fd)
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_size != size:
            raise _Unstable(name)
        chunks, remaining = [], size + 1
        while remaining > 0:
            chunk = os.read(descriptor, min(remaining, 1 << 20))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        after = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    data = b''.join(chunks)
    if (len(data) != size or after.st_size != size or after.st_mtime_ns != before.st_mtime_ns
            or after.st_ino != before.st_ino):
        raise _Unstable(name)
    return data


def _stream_oid(dir_fd: int, name: str, size: int, length: int) -> str:
    """Hash an excluded file without retaining its bytes."""
    if size > MAX_HASH_BYTES:
        raise _Unstable(name)
    digest = (hashlib.sha1 if length == 40 else hashlib.sha256)(f'blob {size}\0'.encode('ascii'))
    descriptor = os.open(name, _FILE_FLAGS, dir_fd=dir_fd)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise _Unstable(name)
        read = 0
        while chunk := os.read(descriptor, 1 << 20):
            digest.update(chunk)
            read += len(chunk)
            if read > size:
                raise _Unstable(name)
    finally:
        os.close(descriptor)
    if read != size:
        raise _Unstable(name)
    return digest.hexdigest()


def _index_entries(top: Path, deadline: float):
    """Stage-0 index entries ``path -> (tag, mode, oid)`` and unmerged paths."""
    raw = objects._git(top, ['ls-files', '-s', '-t', '-z', '--full-name'], objects.MAX_TREE_BYTES,
                       deadline)
    entries, unmerged = {}, set()
    for record in raw.split(b'\x00')[:-1]:
        metadata, separator, path_bytes = record.partition(b'\t')
        parts = metadata.decode('ascii', 'replace').split()
        if not separator or len(parts) != 4 or not objects.OID.fullmatch(parts[2]):
            raise DiffError('Malformed Git index listing')
        path = objects._decode_path(path_bytes)
        if parts[3] != '0':
            unmerged.add(path)
        else:
            entries[path] = (parts[0], parts[1], parts[2])
    return entries, unmerged


def _config(top: Path, key: str, kind: str, default: str, deadline: float) -> str:
    """Read one Git setting as typed text; reading config never runs commands."""
    raw = objects._git(top, ['config', '--type=' + kind, '--default', default, '--get', key], 256,
                       deadline, global_config=True)
    return raw.decode('utf-8', 'replace').strip().casefold()


def _eol_state(data: bytes, entry, length: int):
    """Decide checkout CRLF normalization of a tracked file the way Git's clean side would.

    Returns None (keep bytes), the normalized bytes (they reproduce the indexed
    blob), or ``'lookup'`` when the indexed text must be read: CRLF is then
    normalized only if that text contains no CR (Git's safe-autocrlf rule).
    This covers ``core.autocrlf`` at any config level and ``eol``/``text``
    attributes without reading either, except for indexed text that already
    holds a CR. A pure line-ending change to an LF file is therefore not
    reviewed; such files are listed in ``eol_normalized_files``. Untracked
    files are captured as they are.
    """
    if entry is None or entry[1] not in objects.REGULAR_MODES or b'\r\n' not in data:
        return None
    if _blob_oid(data, length) == entry[2]:
        return None  # committed with CRLF and unchanged
    normalized = data.replace(b'\r\n', b'\n')
    if _blob_oid(normalized, length) == entry[2]:
        return normalized
    return 'lookup'


def _read_bounded(repo, oids, deadline: float) -> dict[str, bytes]:
    """Read blobs in batches of bounded size."""
    unique = list(dict.fromkeys(oids))
    if not unique:
        return {}
    sizes = objects._blob_sizes(repo, unique, deadline)
    result, batch, used = {}, [], 0
    for oid in unique + [None]:
        if oid is None or (batch and used + sizes[oid] > objects.MATERIALIZE_BATCH_BYTES):
            result.update(objects._read_blobs(repo, batch, deadline))
            batch, used = [], 0
        if oid is not None:
            batch.append(oid)
            used += sizes[oid]
    return result


def _working(top: Path, repo, length: int, head_id, source_root: Path, deadline: float):
    listing = objects._git(top, ['ls-files', '-z', '--cached', '--others', '--exclude-standard',
                                 '--full-name', '--deduplicate'], objects.MAX_TREE_BYTES, deadline,
                           global_config=True)
    index, unmerged = _index_entries(top, deadline)
    tracked = {path.encode('utf-8') for path in (*index, *unmerged)}
    paths = list(dict.fromkeys(listing.split(b'\x00')[:-1]))
    if len(paths) > objects.MAX_FILES:
        raise DiffError('Working scope exceeds file-count limit')
    file_mode = _config(top, 'core.fileMode', 'bool', 'true', deadline) == 'true'
    symlinks = _config(top, 'core.symlinks', 'bool', 'true', deadline) == 'true'
    rows, untracked, extra_excluded, current, from_index = [], [], [], {}, {}
    normalized_eol, stats = [], {}
    index_stats = _index_stats(top, deadline)
    top_fd = os.open(top, _DIR_FLAGS)
    try:
        for raw_path in paths:
            try:
                path = objects._decode_path(raw_path.rstrip(b'/'))
            except DiffError:
                # A tracked unsafe path aborts as in committed scopes. An untracked
                # one (e.g. macOS 'Icon\\r') is disclosed by its quoted name instead.
                if raw_path in tracked:
                    raise
                extra_excluded.append({'path': objects._quote(raw_path.rstrip(b'/')), 'reason': 'unsafe_path'})
                continue
            if raw_path.endswith(b'/'):
                extra_excluded.append({'path': path, 'reason': 'nested_repository'})
                continue
            entry = index.get(path)
            if entry is not None and entry[0] == 'S':
                from_index[path] = entry  # skip-worktree: Git compares the index entry
                continue
            try:
                info = _beneath(top_fd, path, lambda fd, name: os.stat(name, dir_fd=fd,
                                                                        follow_symlinks=False))
                if info is None:
                    continue  # deleted, or beyond a symlinked/replaced parent
                stats[path] = info
                if entry is None and path not in unmerged:
                    untracked.append(path)
                if stat.S_ISLNK(info.st_mode):
                    target = _beneath(top_fd, path, lambda fd, name: os.readlink(name, dir_fd=fd))
                    if target is None:
                        raise _Unstable(path)
                    target = os.fsencode(target)
                    rows.append((path, '120000', 'blob', _blob_oid(target, length), len(target)))
                elif stat.S_ISDIR(info.st_mode):
                    if entry is not None and entry[1] == '160000':
                        rows.append((path, '160000', 'commit', entry[2], 0))
                    # A directory at a tracked file path means that file was deleted;
                    # Git lists the directory's own files separately.
                elif (stat.S_ISREG(info.st_mode) and not symlinks and entry is not None
                      and entry[1] == '120000' and info.st_size <= 4096):
                    # core.symlinks=false checks a link out as a file holding its target.
                    target = _beneath(top_fd, path, lambda fd, name: _read_stable(fd, name, info.st_size))
                    if target is None:
                        raise _Unstable(path)
                    rows.append((path, '120000', 'blob', _blob_oid(target, length), len(target)))
                elif stat.S_ISREG(info.st_mode):
                    mode = '100755' if info.st_mode & stat.S_IXUSR else '100644'
                    if not file_mode and entry is not None and entry[1] in objects.REGULAR_MODES:
                        mode = entry[1]
                    rows.append((path, mode, 'blob', '', info.st_size))
                else:
                    rows.append((path, 'special', 'special', _null(length), 0))
            except _Unstable:
                extra_excluded.append({'path': path, 'reason': 'changed_during_capture'})
                current[path] = ((entry[1] if entry else '100644'), _null(length))
        regular = [entry[2] for entry in from_index.values() if entry[1] in objects.REGULAR_MODES]
        sizes = objects._blob_sizes(repo, list(dict.fromkeys(regular)), deadline) if regular else {}
        rows += [(path, mode, 'blob' if mode != '160000' else 'commit', oid, sizes.get(oid, 0))
                 for path, (_, mode, oid) in from_index.items()]
        entries, excluded = objects._apply_path_policy(rows)
        entry_paths = {path for path, _, _ in entries}
        staged = [row for row in entries if row[0] in from_index]  # (path, oid, size) to materialize
        deferred = []  # CRLF files whose indexed blob decides normalization

        def stage(path, data):
            """Classify captured bytes; text goes to the object repository for later materialization."""
            reason = ('secret_candidate' if objects._secret_content(data)
                      else 'binary_or_non_utf8' if not objects._is_text(data) else None)
            if reason:
                excluded.append({'path': path, 'reason': reason})
                return _blob_oid(data, length)
            oid = _write_loose(repo, data, length)
            staged.append((path, oid, len(data)))
            return oid

        def touched(path):
            """Git would look at this file's bytes: its stat no longer matches the index."""
            recorded, info = index_stats.get(path), stats.get(path)
            return recorded is None or info is None or (recorded[0], recorded[1], recorded[2]) != (
                int(info.st_mtime), info.st_mtime_ns % 1_000_000_000, info.st_size)

        excluded_paths = {row['path'] for row in excluded}
        for path, mode, kind, oid, size in rows:
            if path in from_index:
                current[path] = (mode, oid)
                continue
            if kind == 'blob' and mode in objects.REGULAR_MODES:
                entry = index.get(path)
                try:
                    if path in entry_paths:
                        data = _beneath(top_fd, path, lambda fd, name: _read_stable(fd, name, size))
                        if data is None:
                            raise _Unstable(path)
                    else:
                        oid = _beneath(top_fd, path, lambda fd, name: _stream_oid(fd, name, size, length))
                        if oid is None:
                            raise _Unstable(path)
                        data = None
                        if (entry is not None and oid != entry[2] and size <= objects.MAX_FILE_BYTES * 16):
                            # An excluded file is never kept, but its identity must still
                            # follow checkout normalization, or it reads as changed.
                            data = _beneath(top_fd, path, lambda fd, name: _read_stable(fd, name, size))
                            if data is None:
                                raise _Unstable(path)
                except _Unstable:
                    if path not in excluded_paths:
                        excluded.append({'path': path, 'reason': 'changed_during_capture'})
                    current[path] = (mode, _null(length))
                    continue
                if data is not None:
                    state = _eol_state(data, entry, length)
                    if state == 'lookup':
                        deferred.append((path, mode, data, entry, path in entry_paths))
                        continue
                    if state is not None:
                        if touched(path):  # a line-ending-only difference Git would report
                            normalized_eol.append(path)
                        data = state
                    oid = stage(path, data) if path in entry_paths else _blob_oid(data, length)
            current[path] = (mode if mode != 'special' else '000000', oid)
        # One batched read of the indexed blobs decides every deferred CRLF file;
        # indexed blobs too large to review are not read just to look for a CR.
        lookups = list(dict.fromkeys(item[3][2] for item in deferred))
        sizes = objects._blob_sizes(repo, lookups, deadline) if lookups else {}
        indexed = _read_bounded(repo, [oid for oid in lookups if sizes[oid] <= objects.MAX_FILE_BYTES], deadline)
        for path, mode, data, entry, kept in deferred:
            if entry[2] in indexed and b'\r' not in indexed[entry[2]]:
                data = data.replace(b'\r\n', b'\n')  # a content edit, reviewed as LF text
            current[path] = (mode, stage(path, data) if kept else _blob_oid(data, length))
        changes_now = _changes(_tree_map(repo, head_id, deadline), current, length)
        files, more = objects._materialize_blobs(repo, objects._materialization_order(staged, changes_now),
                                                 source_root, deadline)
        excluded += more
    finally:
        os.close(top_fd)
    head = _tree_map(repo, head_id, deadline)
    changes = _changes(head, current, length)
    fresh = set(untracked)
    for change in changes:
        if change['status'] == 'added' and change['new_path'] in fresh:
            change['untracked'] = True  # ranks below tracked additions under capacity limits
    # Untracked entries that cannot be captured at all are still changes in this
    # scope: disclose them as excluded changes, never as an empty scope.
    uncapturable = [row for row in extra_excluded if row['reason'] in ('unsafe_path', 'nested_repository')]
    unlisted = [{'old_path': '', 'new_path': row['path'], 'status': 'added', 'reason': row['reason']}
                for row in uncapturable]
    return files, excluded + extra_excluded, changes, {
        'untracked_files': sorted(set(untracked) | {row['path'] for row in uncapturable}),
        'eol_normalized_files': sorted(normalized_eol), '_excluded_changes': unlisted}


def _identity(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _require_repository(root: Path) -> None:
    """Fail with a specific message when ``root`` is not inside a Git repository."""
    try:
        objects._git(root, ['rev-parse', '--git-dir'], 8192, monotonic() + 30)
    except DiffError as exc:
        raise DiffError('Review root is not inside a Git repository') from exc


def _require_parent(root: Path, head: str) -> None:
    """Commit scope needs the parent object; a shallow clone may not have it."""
    deadline = monotonic() + 30
    try:
        objects._revision(root, head + '^', deadline)
    except DiffError as exc:
        shallow = objects._git(root, ['rev-parse', '--is-shallow-repository'], 64,
                               deadline).decode('ascii', 'replace').strip()
        if shallow == 'true':
            raise DiffError('Commit scope needs the parent commit, which this shallow clone '
                            'lacks; fetch more history') from exc
        raise


def _is_root(root: Path, head: str) -> bool:
    """True when the raw commit object has no parent header.

    The raw object is read, so grafts, replace refs and shallow boundaries
    cannot make a commit look parentless (a shallow parent still fails closed).
    """
    deadline = monotonic() + 30
    commit = objects._revision(root, head, deadline)
    raw = objects._git(root, ['cat-file', 'commit', commit], 1_000_000, deadline)
    header = raw.split(b'\n\n', 1)[0].split(b'\n')
    return not any(line.startswith(b'parent ') for line in header)


@contextmanager
def review_scope(root: Path, mode: str, base: str | None = None, head: str = 'HEAD'):
    """Yield ``(source_root, patch, provenance)`` for one review mode."""
    if mode not in MODES:
        raise DiffError(f'Unsupported review scope mode; choose one of {", ".join(MODES)}')
    root = Path(root).resolve()
    _require_repository(root)
    if mode in ('branch', 'commit', 'repo'):
        if mode == 'branch' and not base:
            raise DiffError('Branch scope requires an explicit base revision')
        if mode != 'branch' and base:
            raise DiffError(f'{mode} scope does not accept a base revision')
        selected = base if mode == 'branch' else (head + '^' if mode == 'commit' else head)
        if mode == 'commit' and _is_root(root, head):
            selected = None
        elif mode == 'commit':
            _require_parent(root, head)
        with objects.committed_scope(root, selected, head) as (source_root, patch, provenance):
            provenance = {**provenance, 'mode': mode, 'scope_format': SCOPE_FORMAT,
                          'limitations': provenance['limitations'] + LIMITATIONS.get(mode, [])}
            yield source_root, patch, provenance
        return
    if base:
        raise DiffError(f'{mode} scope compares against HEAD and does not accept a base revision')
    if head != 'HEAD':
        raise DiffError(f'{mode} scope always compares against HEAD; --head applies to committed scopes')
    deadline = monotonic() + objects.SCOPE_TIMEOUT
    top = _toplevel(root, deadline)
    length = _object_format(top, deadline)
    head_id = _optional_head(top, deadline)
    git_version = objects._git_version(top, deadline)
    with objects._scratch('daddy-review-scope-', objects._scratch_parent(top, deadline)) as directory:
        source_root = Path(directory)
        with objects._object_repository(top, length, deadline) as repo:
            capture = _working if mode == 'working' else _staged
            files, excluded, changes, extra = capture(top, repo, length, head_id, source_root, deadline)
            exclusions = {row['path']: row['reason'] for row in excluded}
            patch, excluded_changes, excluded_digest = objects._textual_patch(
                repo, changes, deadline, exclusions)
            excluded_changes = sorted(excluded_changes + extra.pop('_excluded_changes', []),
                                      key=lambda row: (row['new_path'] or row['old_path'], row['reason']))
        files.sort(key=lambda row: row['path'])
        excluded.sort(key=lambda row: (row['path'], row['reason']))
        snapshot_id = _identity({'mode': mode, 'head_commit': head_id, 'files': files,
                                 'excluded_files': excluded,
                                 'eol_normalized_files': extra.get('eol_normalized_files', [])})
        patch_sha256 = hashlib.sha256(patch.encode()).hexdigest()
        review_id = _identity({'snapshot_id': snapshot_id, 'base_commit': head_id,
                               'patch_sha256': patch_sha256, 'excluded_changes': excluded_changes,
                               'excluded_objects': excluded_digest})
        provenance = {'format': objects.FORMAT, 'scope_format': SCOPE_FORMAT, 'mode': mode,
                      'source_kind': SOURCE_KINDS[mode], 'patch_authenticated': True,
                      'patch_source': 'generated_from_snapshot_bytes',
                      'base_commit': head_id, 'head_commit': head_id, 'merge_base_commit': None,
                      'snapshot_id': snapshot_id, 'review_id': review_id, 'patch_sha256': patch_sha256,
                      'git_version': git_version,
                      'coverage': 'partial' if excluded or excluded_changes else 'complete',
                      'coverage_meaning': ('materialized snapshot source and reviewable changes; '
                                           'analyzer coverage remains bounded'),
                      'files': files, 'excluded_files': excluded, 'excluded_changes': excluded_changes,
                      **extra,
                      'limitations': ['Local Git object identity does not verify authorship or signatures.',
                                      'Repository config and attributes are ignored; text is classified '
                                      'from verified bytes and diffed with a pinned algorithm.',
                                      *LIMITATIONS[mode]]}
        if monotonic() > deadline:
            raise DiffError('Review scope exceeded time budget')
        yield source_root, patch, provenance


def _git_dir_parent(root: Path) -> Path:
    deadline = monotonic() + 30
    raw = objects._git(root, ['rev-parse', '--path-format=absolute', '--git-common-dir'],
                       8192, deadline).decode('utf-8', 'strict').strip()
    return Path(raw).resolve() / 'daddy-reviews' / 'scopes'


def _set_read_only(directory: Path) -> None:
    for current, dirs, names in os.walk(directory, topdown=False):
        for name in names:
            os.chmod(Path(current) / name, 0o444)
        os.chmod(current, 0o555)


SCOPE_PREFIX = 'daddy-scope-'
SCOPE_ENTRIES = {'source', 'review.patch', 'scope.json', 'scope.json.tmp'}


def _write_record(directory: Path, record: dict) -> None:
    """Replace ``scope.json`` atomically: a kill mid-write never corrupts the marker."""
    staging = directory / 'scope.json.tmp'
    staging.write_text(json.dumps(record, indent=1, sort_keys=True), encoding='utf-8')
    os.replace(staging, directory / 'scope.json')


def _refuse_inside(directory: Path, top: Path | None, git_dir: Path) -> None:
    if top is not None and objects._within(directory, top) and not objects._within(directory, git_dir):
        raise DiffError('Scope snapshots must be stored outside the working tree')


def materialize_scope(root: Path, mode: str, base: str | None = None, head: str = 'HEAD',
                      parent: Path | None = None, location: str = 'temp') -> dict:
    """Persist a read-only snapshot for native agents; caller must release it."""
    root = Path(root).resolve()
    deadline = monotonic() + 30
    _require_repository(root)
    try:
        top = _toplevel(root, deadline)
    except DiffError:
        bare = objects._git(root, ['rev-parse', '--is-bare-repository'], 64, deadline).decode('ascii', 'replace')
        if bare.strip() != 'true':
            # Inside a non-bare repository's Git directory the worktree is unknown,
            # so containment could not be checked: refuse instead of guessing.
            raise DiffError('Run the review from the working tree, not from inside the Git directory') from None
        if mode not in ('branch', 'commit', 'repo'):
            raise DiffError(f'{mode} scope requires a Git working tree; this repository is bare') from None
        top = None  # bare repository: committed scopes need no worktree
    git_dir = _git_dir_parent(root).parent.parent
    if location not in ('temp', 'git-dir'):
        raise DiffError('Scope location must be temp or git-dir')
    if parent is None and location == 'git-dir':
        parent = _git_dir_parent(root)
    if parent is not None:
        parent = Path(parent).absolute()
        if '..' in parent.parts:
            raise DiffError('Scope parent must not contain ".." components')
        _refuse_inside(parent, top, git_dir)
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory = Path(mkdtemp(prefix=SCOPE_PREFIX, dir=parent or objects._scratch_parent(root, deadline)))
    try:
        # Checked again on the created path: links and TMPDIR are resolved now.
        _refuse_inside(directory, top, git_dir)
        os.chmod(directory, 0o700)
        # A marker exists from the start, so a capture killed outright (SIGKILL)
        # leaves a directory that scope-sweep can still recognize and remove.
        marker = {'format': SCOPE_DIR_FORMAT, 'state': 'incomplete', 'mode': mode,
                  'scope_dir': os.path.realpath(directory), 'provenance': {}}
        _write_record(directory, marker)
        with review_scope(root, mode, base, head) as (source_root, patch, provenance):
            shutil.copytree(source_root, directory / 'source', symlinks=True)
        (directory / 'review.patch').write_bytes(patch.encode('utf-8'))
        record = {'format': SCOPE_DIR_FORMAT, 'state': 'complete', 'repository_root': str(top or root),
                  'mode': mode,
                  'scope_dir': os.path.realpath(directory),
                  'patch_file': 'review.patch', 'source_dir': 'source', 'provenance': provenance}
        _write_record(directory, record)
        _set_read_only(directory / 'source')
        for name in ('review.patch', 'scope.json'):
            os.chmod(directory / name, 0o444)
    except BaseException:
        _remove(directory)
        raise
    return {'scope_dir': str(directory), 'source_root': str(directory / 'source'),
            'patch_file': str(directory / 'review.patch'), 'patch': patch, 'provenance': provenance}


def _read_record(directory: Path) -> dict:
    """Load ``scope.json`` only from a directory this module created.

    The directory must carry the scope prefix, hold nothing but snapshot
    entries, and be the very path recorded at creation: a copied or forged
    record never makes an arbitrary directory releasable.
    """
    refuse = DiffError('Directory is not a Daddy Reviews scope')
    record_path = directory / 'scope.json'
    if (not directory.name.startswith(SCOPE_PREFIX) or directory.is_symlink()
            or not directory.is_dir() or record_path.is_symlink() or not record_path.is_file()
            or record_path.stat().st_size > MAX_SCOPE_JSON_BYTES):
        raise refuse
    if not set(os.listdir(directory)) <= SCOPE_ENTRIES:
        raise refuse
    try:
        record = json.loads(record_path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError) as exc:
        raise refuse from exc
    if (not isinstance(record, dict) or record.get('format') != SCOPE_DIR_FORMAT
            or not isinstance(record.get('provenance'), dict)
            or not _same_directory(record.get('scope_dir'), directory)):
        raise refuse
    return record


def _same_directory(recorded, directory: Path) -> bool:
    """Compare by identity, so case or link spelling of the same path still matches."""
    if not isinstance(recorded, str) or not os.path.isabs(recorded):
        return False
    try:
        return os.path.samefile(recorded, directory)
    except OSError:
        return False


def verify_scope(directory: Path) -> dict:
    """Re-hash a persisted snapshot; report modified, added and removed files."""
    directory = Path(directory).absolute()
    record = _read_record(directory)
    if record.get('state', 'complete') != 'complete':
        raise DiffError('Review scope capture did not complete')
    provenance = record['provenance']
    expected = {row['path']: row['sha256'] for row in provenance.get('files', [])}
    source = directory / 'source'
    observed, unexpected = {}, []
    for current, dirs, names in os.walk(source, followlinks=False):
        for name in list(dirs):
            if (Path(current) / name).is_symlink():
                unexpected.append((Path(current) / name).relative_to(source).as_posix())
                dirs.remove(name)
        for name in names:
            path = Path(current) / name
            relative = path.relative_to(source).as_posix()
            if path.is_symlink() or not path.is_file():
                unexpected.append(relative)
                continue
            observed[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    patch_path = directory / 'review.patch'
    patch_ok = (patch_path.is_file() and not patch_path.is_symlink()
                and hashlib.sha256(patch_path.read_bytes()).hexdigest() == provenance.get('patch_sha256'))
    modified = sorted(p for p in expected.keys() & observed.keys() if expected[p] != observed[p])
    added = sorted((observed.keys() - expected.keys()) | set(unexpected))
    removed = sorted(expected.keys() - observed.keys())
    verified = patch_ok and not (modified or added or removed)
    return {'verified': verified, 'scope_dir': str(directory), 'mode': record.get('mode'),
            'snapshot_id': provenance.get('snapshot_id'), 'review_id': provenance.get('review_id'),
            'patch_verified': patch_ok, 'modified': modified, 'added': added, 'removed': removed}


def load_scope(directory: Path) -> tuple[Path, str, dict]:
    """Return verified ``(source_root, patch, provenance)`` from a persisted scope."""
    directory = Path(directory).absolute()
    result = verify_scope(directory)
    if not result['verified']:
        raise DiffError('Review scope snapshot changed since capture')
    record = _read_record(directory)
    # Bytes, not text mode: universal newlines would turn a lone CR into a line break.
    patch = (directory / 'review.patch').read_bytes().decode('utf-8')
    return directory / 'source', patch, record['provenance']


def _remove(directory: Path) -> None:
    """Delete a snapshot, removing its ``scope.json`` marker last.

    An interrupted removal leaves a directory that is still recognizably a
    scope, so a later release can finish it.
    """
    os.chmod(directory, 0o700)
    with objects._signals_deferred():
        for current, dirs, names in os.walk(directory, followlinks=False):
            for name in dirs:  # unlock children before the walk descends into them
                child = os.path.join(current, name)
                if not os.path.islink(child):
                    os.chmod(child, 0o700)
        for name in sorted(os.listdir(directory)):
            if name == 'scope.json':
                continue
            path = directory / name
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
        marker = directory / 'scope.json'
        if marker.exists() or marker.is_symlink():
            marker.unlink()
        directory.rmdir()


def release_scope(directory: Path) -> dict:
    directory = Path(directory).absolute()
    _read_record(directory)
    _remove(directory)
    return {'released': str(directory)}


SCRATCH_PREFIXES = ('daddy-review-scope-', 'daddy-objects-', 'daddy-committed-review-')


def sweep_scopes(root: Path, older_than_seconds: float = 6 * 3600) -> dict:
    """Release snapshots and scratch directories orphaned by killed reviews.

    Snapshots under ``<git-common-dir>/daddy-reviews/scopes`` are removed only
    if they pass the full scope check (or are empty, i.e. killed before their
    marker existed). Capture scratch directories are removed from that Git
    directory's ``tmp`` and from the system temp directory when they carry a
    Daddy Reviews prefix and belong to this user. Everything younger than the
    threshold is kept, so concurrent reviews are untouched.
    """
    root = Path(root).resolve()
    _require_repository(root)
    parent = _git_dir_parent(root)
    released, kept, scratch = [], [], []
    now = time()
    old = lambda path: now - path.lstat().st_mtime >= older_than_seconds
    if parent.is_dir():
        for directory in sorted(parent.iterdir()):
            try:
                if (directory.name.startswith(SCOPE_PREFIX) and not directory.is_symlink()
                        and directory.is_dir() and not any(directory.iterdir())):
                    if old(directory):
                        directory.rmdir()
                        released.append(str(directory))
                    else:
                        kept.append(str(directory))
                    continue
                _read_record(directory)
                if not old(directory):
                    kept.append(str(directory))
                    continue
                _remove(directory)
                released.append(str(directory))
            except (DiffError, OSError):
                kept.append(str(directory))
    uid = os.getuid() if hasattr(os, 'getuid') else None
    for base in (parent.parent / 'tmp', Path(tempfile.gettempdir())):
        if not base.is_dir():
            continue
        for directory in sorted(base.iterdir()):
            try:
                info = directory.lstat()
                if (directory.name.startswith(SCRATCH_PREFIXES) and stat.S_ISDIR(info.st_mode)
                        and (uid is None or info.st_uid == uid) and old(directory)):
                    objects._discard(directory)
                    scratch.append(str(directory))
            except OSError:
                continue
    return {'released': released, 'kept': kept, 'scratch_released': scratch}
