"""Pinned Git-object inputs for committed reviews, without checkout or filters."""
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

from .diff import DiffError, MAX_PATCH_BYTES

MAX_FILES = 2000
MAX_FILE_BYTES = 1_000_000
MAX_SOURCE_BYTES = 32_000_000
MAX_TREE_BYTES = 2_000_000
SCOPE_TIMEOUT = 60
WINDOWS_DEVICES = {'con', 'prn', 'aux', 'nul', 'conin$', 'conout$'} | {
    prefix + number for prefix in ('com', 'lpt') for number in '123456789¹²³'
}
OID = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z')


def _git(root: Path, args: list[str], limit: int, deadline: float,
         input_data: bytes | None = None) -> bytes:
    """Bound both pipes while Git runs; ignore ambient Git selectors/config."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
               GIT_ATTR_NOSYSTEM='1', GIT_NO_REPLACE_OBJECTS='1',
               GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0')
    command = ['git', '--no-pager', '-C', str(root), '-c', 'core.hooksPath=' + os.devnull,
               '-c', 'protocol.allow=never', *args]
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


def _safe_path(value: str) -> bool:
    path = PurePosixPath(value)
    return (bool(value) and len(value) <= 1024 and not path.is_absolute()
            and not PureWindowsPath(value).drive and str(path) == value
            and not any(ord(c) < 32 or c in '\\:<>"|?*' for c in value)
            and all(p not in {'', '.', '..'} and p.casefold() != '.git'
                    and not p.endswith((' ', '.'))
                    and p.split('.', 1)[0].rstrip(' ').casefold() not in WINDOWS_DEVICES
                    for p in value.split('/')))


@contextmanager
def committed_scope(root: Path, base: str = 'HEAD~1', head: str = 'HEAD'):
    """Yield an isolated source directory, patch and immutable input provenance.

    Source files are never executed. Symlinks, gitlinks, binary and oversized
    files are explicitly omitted. Capacity, unsafe paths and Git errors abort.
    This authenticates source to local Git objects, not authorship or signatures.
    """
    root = Path(root).resolve()
    deadline = monotonic() + SCOPE_TIMEOUT
    base_id, head_id = _revision(root, base, deadline), _revision(root, head, deadline)
    bases = _git(root, ['merge-base', '--all', base_id, head_id], 1024, deadline).decode('ascii').splitlines()
    if len(bases) != 1 or not OID.fullmatch(bases[0]):
        raise DiffError('Committed scope requires one unambiguous merge base')
    merge_base = bases[0]
    patch = _git(root, ['-c', 'core.quotePath=true', 'diff', '--no-ext-diff', '--no-textconv',
                       '--no-color', '--no-relative', '--src-prefix=a/', '--dst-prefix=b/', '--find-renames',
                       '--output-indicator-new=+', '--output-indicator-old=-',
                       '--output-indicator-context= ', '--ignore-submodules=none',
                       '--unified=0', merge_base, head_id, '--'], MAX_PATCH_BYTES, deadline).decode('utf-8')
    tree = _git(root, ['ls-tree', '-r', '-l', '-z', '--full-tree', head_id], MAX_TREE_BYTES, deadline)
    records = tree.split(b'\x00')
    if records[-1] != b'' or len(records) - 1 > MAX_FILES:
        raise DiffError('Committed tree exceeds file-count limit or is malformed')
    entries, excluded, seen = [], [], {}
    total = 0
    for record in records[:-1]:
        metadata, raw_path = record.split(b'\t', 1)
        path = raw_path.decode('utf-8')
        if not _safe_path(path):
            raise DiffError('Unsafe Git source path')
        parts = path.split('/')
        for index in range(1, len(parts) + 1):
            component = '/'.join(parts[:index])
            canonical = unicodedata.normalize('NFC', component).casefold()
            if canonical in seen and seen[canonical] != component:
                raise DiffError('Case or Unicode-colliding Git source paths')
            seen[canonical] = component
        mode, kind, oid, size_text = metadata.decode('ascii').split()
        if not OID.fullmatch(oid):
            raise DiffError('Malformed Git tree object')
        reason = ('symlink' if mode == '120000' else 'gitlink' if mode == '160000'
                  else 'unsupported_mode' if mode not in {'100644', '100755'} or kind != 'blob' else None)
        size = int(size_text) if size_text != '-' else 0
        if size < 0:
            raise DiffError('Invalid Git blob size')
        if not reason and size > MAX_FILE_BYTES:
            reason = 'file_size_limit'
        if reason:
            excluded.append({'path': path, 'reason': reason})
            continue
        total += size
        if total > MAX_SOURCE_BYTES:
            raise DiffError('Committed source exceeds aggregate byte limit')
        entries.append((path, oid, size))
    batch = _git(root, ['cat-file', '--batch'], total + len(entries) * 100, deadline,
                 ''.join(oid + '\n' for _, oid, _ in entries).encode('ascii')) if entries else b''
    offset = 0
    files = []
    with TemporaryDirectory(prefix='daddy-committed-review-') as directory:
        source_root = Path(directory)
        for path, oid, size in entries:
            end = batch.find(b'\n', offset)
            expected = f'{oid} blob {size}'.encode('ascii')
            if end < 0 or batch[offset:end] != expected:
                raise DiffError('Git batch object header mismatch')
            offset = end + 1
            raw = batch[offset:offset + size]
            offset += size
            if len(raw) != size or batch[offset:offset + 1] != b'\n':
                raise DiffError('Git batch object content mismatch')
            offset += 1
            git_header = f'blob {size}\0'.encode('ascii')
            object_hash = hashlib.sha1 if len(oid) == 40 else hashlib.sha256
            if object_hash(git_header + raw).hexdigest() != oid:
                raise DiffError('Git blob bytes do not match their object identity')
            try:
                raw.decode('utf-8')
                is_text = b'\x00' not in raw
            except UnicodeDecodeError:
                is_text = False
            if not is_text:
                excluded.append({'path': path, 'reason': 'binary_or_non_utf8'})
                continue
            target = source_root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as stream:
                stream.write(raw)
            files.append({'path': path, 'git_blob': oid, 'sha256': hashlib.sha256(raw).hexdigest(),
                          'size_bytes': size})
        if offset != len(batch):
            raise DiffError('Unexpected trailing Git batch data')
        identity = {'head_commit': head_id, 'files': files, 'excluded_files': excluded}
        snapshot_id = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        provenance = {'format': 'daddy-reviews-committed-scope-v1', 'source_kind': 'git_commit_objects',
                      'patch_authenticated': True, 'base_commit': base_id, 'head_commit': head_id,
                      'merge_base_commit': merge_base, 'snapshot_id': snapshot_id,
                      'patch_sha256': hashlib.sha256(patch.encode()).hexdigest(),
                      'coverage': 'partial' if excluded else 'complete',
                      'coverage_meaning': 'materialized source coverage; analyzer coverage remains bounded',
                      'files': files, 'excluded_files': excluded,
                      'limitations': ['Local Git object identity does not verify authorship or signatures.',
                                      'Working tree, index and untracked changes are outside committed scope.']}
        if monotonic() > deadline:
            raise DiffError('Committed scope exceeded time budget')
        yield source_root, patch, provenance
