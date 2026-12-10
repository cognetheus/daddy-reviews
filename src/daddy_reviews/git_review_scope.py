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
import tempfile
import shutil
import signal
import threading
from threading import Thread
from time import monotonic

from .diff import DiffError, MAX_PATCH_BYTES, parse_diff

MAX_FILES = 20_000
MAX_FILE_BYTES = 1_000_000
MAX_SOURCE_BYTES = 200_000_000
MAX_TREE_BYTES = 8_000_000
MAX_COMPONENT_BYTES = 255
SCOPE_TIMEOUT = 120
MATERIALIZE_BATCH_BYTES = 16_000_000
MAX_ALTERNATE_DEPTH = 6  # Git reads alternates of stores up to depth 5
WINDOWS_DEVICES = {'con', 'prn', 'aux', 'nul', 'conin$', 'conout$'} | {
    prefix + number for prefix in ('com', 'lpt') for number in '123456789¹²³'
}
OID = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z')
EMPTY_TREES = {40: '4b825dc642cb6eb9a060e54bf8d69288fbee4904',
               64: '6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321'}
REGULAR_MODES = {'100644', '100755'}
NULL_MODE = '000000'
FORMAT = 'daddy-reviews-committed-scope-v2'
# Never materialize likely credentials; disclose the path instead (ADR-016).
SECRET_NAMES = {'.env', '.envrc', '.netrc', '_netrc', '.pgpass', '.npmrc', '.pypirc', '.git-credentials',
                '.htpasswd', '.vault-token', '.s3cfg', '.boto', '.dockercfg', '.terraformrc',
                'credentials.tfrc.json', 'application_default_credentials.json', 'secrets.yaml',
                'secrets.yml', 'secrets.json'}
SECRET_PATHS = ('.aws/credentials', '.docker/config.json', '.kube/config', '.ssh/identity')
SECRET_SUFFIXES = ('.pem', '.key', '.p12', '.pfx', '.jks', '.keystore', '.ppk', '.tfvars',
                   '.tfvars.json')
SSH_KEY = re.compile(r'id_(?:rsa|dsa|ecdsa|ed25519|xmss)(?:[-_.].*)?\Z', re.S)
PRIVATE_KEY = re.compile(rb'-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY( BLOCK)?-----'
                         rb'|PuTTY-User-Key-File-[0-9]+:')
ENV_TEMPLATES = {'example', 'sample', 'template', 'dist', 'defaults', 'schema'}


class _OutputLimit(DiffError):
    """Git output exceeded the caller's bound (the input itself is too large)."""


class _Timeout(DiffError):
    """One Git call ran past its time limit."""


class _ObjectRepository:
    """A temporary bare repository whose only content is borrowed objects."""

    def __init__(self, path: Path):
        self.path = path

    def __str__(self) -> str:
        return str(self.path)


def _git(root, args: list[str], limit: int, deadline: float,
         input_data: bytes | None = None, global_config: bool = False, timeout: float = 30) -> bytes:
    """Bound both pipes while Git runs; ignore ambient Git selectors/config.

    ``global_config`` keeps the user's global config readable; only the working
    scope listing uses it, so user-level ignore rules (often secrets) apply.
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_ATTR_NOSYSTEM='1', GIT_NO_REPLACE_OBJECTS='1', GIT_GRAFT_FILE=os.devnull,
               GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0')
    if not global_config:
        env['GIT_CONFIG_GLOBAL'] = os.devnull
    location = (['--git-dir=' + str(root.path)] if isinstance(root, _ObjectRepository)
                else ['-C', str(root)])
    command = ['git', '--no-pager', *location, '-c', 'core.hooksPath=' + os.devnull,
               '-c', 'protocol.allow=never', '-c', 'core.attributesFile=' + os.devnull,
               '-c', 'core.fsmonitor=false', '-c', 'core.commitGraph=false', *args]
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
    # Wait on the pipes (EOF wakes the readers at once) rather than polling.
    end = monotonic() + min(timeout, remaining)
    timed_out = False
    try:
        for reader in readers:
            reader.join(max(end - monotonic(), 0))
        timed_out = any(reader.is_alive() for reader in readers)
        if not timed_out:
            process.wait(timeout=max(end - monotonic(), 0.001))
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        if timed_out:
            process.kill()
            process.wait()
        if process.poll() is None:
            process.kill()
            process.wait()
        writer.join()
        for reader in readers:
            reader.join()
        process.stdout.close()
        process.stderr.close()
    if timed_out:
        raise _Timeout('Git timed out while capturing committed scope')
    if len(output['stdout']) > limit:
        raise _OutputLimit('Git committed scope output exceeds safety limit')
    if len(output['stderr']) > 4096:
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


def _alternate_dirs(objects: Path) -> list[Path]:
    """Flatten the target's alternates so every store is one hop from the temp repo."""
    from .diff import _path as unquote
    found, queue = [], [(objects, 0)]
    while queue:
        directory, depth = queue.pop(0)
        directory = directory.resolve()
        if directory in found:
            continue
        found.append(directory)
        listing = directory / 'info' / 'alternates'
        if depth >= MAX_ALTERNATE_DEPTH or not listing.is_file():
            continue
        for line in listing.read_text(encoding='utf-8', errors='strict').splitlines():
            if not line or line.startswith('#'):
                continue
            target = Path(unquote(line) if line.startswith('"') else line)
            queue.append(((directory / target) if not target.is_absolute() else target, depth + 1))
    return found


def _within(path, ancestor) -> bool:
    """True when ``path`` is ``ancestor`` or lies beneath it, by file identity.

    Comparing device and inode rather than spelling makes the check immune to
    case-insensitive volumes, symlinks and ``..`` components.
    """
    try:
        target = os.stat(ancestor)
    except OSError:
        return False
    current = os.path.realpath(path)
    while True:
        try:
            if os.path.samestat(os.stat(current), target):
                return True
        except OSError:
            pass
        parent = os.path.dirname(current)
        if parent == current:
            return False
        current = parent


@contextmanager
def _signals_deferred():
    """Hold SIGTERM/SIGHUP/SIGINT until the block ends (POSIX), so cleanup completes."""
    held = {getattr(signal, name) for name in ('SIGTERM', 'SIGHUP', 'SIGINT') if hasattr(signal, name)}
    if not hasattr(signal, 'pthread_sigmask') or threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, held)
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


def _discard(path) -> None:
    """Remove a scratch or snapshot tree completely, even if a signal arrives meanwhile."""
    def unlock(function, target, info):
        os.chmod(os.path.dirname(target), 0o700)
        if os.path.isdir(target) and not os.path.islink(target):
            os.chmod(target, 0o700)
            shutil.rmtree(target, onerror=unlock)
        else:
            os.unlink(target)
    with _signals_deferred():
        if os.path.lexists(path):
            shutil.rmtree(path, onerror=unlock)


@contextmanager
def _scratch(prefix: str, parent: str | None):
    """A private temporary directory removed on exit with signals deferred."""
    directory = tempfile.mkdtemp(prefix=prefix, dir=parent)
    try:
        yield directory
    finally:
        _discard(directory)


def _scratch_parent(root, deadline: float) -> str | None:
    """Where temporary capture directories go: never inside the reviewed worktree.

    Normally the system temp directory. If ``TMPDIR`` points into the worktree,
    a private directory under the Git directory is used instead, so scratch
    files can never be captured as untracked source.
    """
    temp = tempfile.gettempdir()
    try:
        top = _git(root, ['rev-parse', '--path-format=absolute', '--show-toplevel'], 8192,
                   deadline).decode('utf-8', 'strict').strip()
    except (DiffError, UnicodeError):
        bare = _git(root, ['rev-parse', '--is-bare-repository'], 64, deadline).decode('ascii', 'replace').strip()
        if bare == 'true':
            return None  # a bare repository has no worktree to protect
        top = ''  # inside a Git directory: the worktree is unknown, so stay in the Git directory
    if top and not _within(temp, top):
        return None
    common = _git(root, ['rev-parse', '--path-format=absolute', '--git-common-dir'], 8192,
                  deadline).decode('utf-8', 'strict').strip()
    parent = Path(common) / 'daddy-reviews' / 'tmp'
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    return str(parent)


@contextmanager
def _object_repository(root, oid_length: int, deadline: float):
    objects = _git(root, ['rev-parse', '--path-format=absolute', '--git-path', 'objects'],
                   8192, deadline).decode('utf-8', 'strict').strip()
    if not objects or '\n' in objects or not Path(objects).is_absolute() or not Path(objects).is_dir():
        raise DiffError('Git object store is unavailable')
    try:
        stores = _alternate_dirs(Path(objects))
    except (OSError, UnicodeError, DiffError) as exc:
        raise DiffError('Git alternates could not be read') from exc
    if any('\n' in str(store) or str(store).startswith(('#', '"')) for store in stores):
        raise DiffError('Unsupported Git object store path')
    with _scratch('daddy-objects-', _scratch_parent(root, deadline)) as directory:
        path = Path(directory)
        (path / 'objects' / 'info').mkdir(parents=True)
        (path / 'refs').mkdir()
        (path / 'HEAD').write_text('ref: refs/heads/daddy-unused\n', encoding='ascii')
        # commit-graph caches are local derived state; read commit objects instead.
        config = ('[core]\n\trepositoryformatversion = %d\n\tbare = true\n\tcommitGraph = false\n'
                  % (1 if oid_length == 64 else 0))
        if oid_length == 64:
            config += '[extensions]\n\tobjectformat = sha256\n'
        (path / 'config').write_text(config, encoding='ascii')
        (path / 'objects' / 'info' / 'alternates').write_text(
            ''.join(f'{store}\n' for store in stores), encoding='utf-8')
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


def _quote(path: str | bytes) -> str:
    """Git C-style quoting equivalent to core.quotePath=true (also for raw bytes)."""
    raw = path if isinstance(path, bytes) else path.encode('utf-8')
    if all(32 <= byte < 127 and byte not in b'"\\' for byte in raw):
        return raw.decode('ascii')
    escapes = {7: 'a', 8: 'b', 9: 't', 10: 'n', 11: 'v', 12: 'f', 13: 'r', 34: '"', 92: '\\'}
    out = []
    for byte in raw:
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


DIFF_OPTIONS = ['--text', '--no-ext-diff', '--no-textconv', '--no-color', '--full-index',
                '--diff-algorithm=myers', '--indent-heuristic', '--inter-hunk-context=0',
                '--unified=0', '--output-indicator-new=+', '--output-indicator-old=-',
                '--output-indicator-context= ']
DIFF_BATCH = 2000


def _hunks_from(lines: list[str]) -> list[str]:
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


def _diff_trees(repo, pairs: list[tuple[int, tuple[str, str]]], deadline: float,
                limit: int) -> dict[int, list[str]]:
    """One ``diff-tree`` over synthetic trees whose entries are named by index."""
    trees = []
    for side in (0, 1):
        listing = b''.join(f'100644 blob {pair[side]}\t{index:07d}'.encode('ascii') + b'\0'
                           for index, pair in pairs)
        tree = _git(repo, ['mktree', '-z'], 200, deadline, listing).decode('ascii').strip()
        if not OID.fullmatch(tree):
            raise DiffError('Git could not build a comparison tree')
        trees.append(tree)
    output = _git(repo, ['--attr-source=' + EMPTY_TREES[len(trees[0])], 'diff-tree', '-r', '-p',
                         '--no-renames', *DIFF_OPTIONS, *trees], limit, deadline, timeout=DIFF_CALL_SECONDS)
    try:
        lines = output.decode('utf-8').split('\n')
    except UnicodeDecodeError as exc:
        raise DiffError('Committed text diff is not UTF-8') from exc
    if lines and lines[-1] == '':
        lines.pop()
    result: dict[int, list[str]] = {}
    current, block = None, []
    for line in [*lines, None]:
        if line is None or line.startswith('diff --git '):
            if current is not None:
                result[current] = _hunks_from(block)
            if line is None:
                break
            name = line.split(' ')[2][2:]
            if not name.isdigit() or int(name) in result:
                raise DiffError('Unexpected entry in batched Git diff')
            current, block = int(name), []
        elif current is None:
            raise DiffError('Malformed batched Git diff')
        else:
            block.append(line)
    if set(result) != {index for index, _ in pairs}:
        raise DiffError('Batched Git diff omitted a changed pair')
    return result


DIFF_CALL_SECONDS = 10  # one diff-tree call; a slower window is bisected
DIFF_SHARE = 0.5  # share of the scope's time budget that diffing may use


def _batch_hunks(repo, pairs: list[tuple[str, str]], deadline: float, limit: int | None = None,
                 stop: float | None = None) -> dict[int, list[str] | str]:
    """Diff many blob pairs with few Git processes, without any repository path.

    Returns hunks per pair index, or the reason a pair was left out: a window
    whose output passes ``limit`` or whose diff runs past ``DIFF_CALL_SECONDS``
    is bisected; a single such pair is ``patch_size_limit`` or
    ``diff_time_limit``; after ``stop`` nothing more is diffed.
    """
    limit = 2 * MAX_PATCH_BYTES if limit is None else limit
    result: dict[int, list[str] | str] = {}

    def run(chunk):
        if stop is not None and monotonic() >= stop:
            result.update({index: 'diff_time_limit' for index, _ in chunk})
            return
        try:
            result.update(_diff_trees(repo, chunk, deadline, limit))
        except (_OutputLimit, _Timeout) as exc:
            if len(chunk) > 1:
                run(chunk[:len(chunk) // 2])
                run(chunk[len(chunk) // 2:])
            else:
                result[chunk[0][0]] = ('diff_time_limit' if isinstance(exc, _Timeout)
                                       else 'patch_size_limit')

    indexed = list(enumerate(pairs))
    for start in range(0, len(indexed), DIFF_BATCH):
        run(indexed[start:start + DIFF_BATCH])
    return result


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


CLASSIFY_BATCH_BYTES = 16_000_000


def _materialization_order(entries, changes):
    """Order ``(path, oid, size)`` entries so the source budget serves changes first.

    Changed files come first, by the same priority as patch admission (class,
    then size, then path); unchanged context follows in path order.
    """
    changed = {change['new_path']: change for change in changes if change['new_path']}
    return sorted(entries, key=lambda entry: (
        (0, *_priority(changed[entry[0]], entry[2])) if entry[0] in changed else (1, 0, 0, entry[0], '')))


def _priority(change: dict, size: int = 0):
    """Order of admission when capacity runs out.

    Edits to existing files first, then tracked additions, then untracked
    additions; within a class smaller changes first (so one large generated
    edit cannot crowd out many small ones), then path order.
    """
    rank = 0 if change['status'] != 'added' else 2 if change.get('untracked') else 1
    return (rank, size, change['new_path'] or change['old_path'], change['old_path'])


def _textual_patch(repo, changes, deadline, tree_exclusions):
    """Diff only verified UTF-8 regular-file pairs; record every other change.

    A change whose path on either side was excluded from materialization, or
    whose bytes are secret, binary or over a limit, is excluded from the patch
    with its reason, so hunks never cite unavailable source. Each pair is diffed
    blob-to-blob by object ID: no pathspecs or attributes. Returns the patch,
    the disclosed exclusions and a digest of the excluded objects (for drift).
    """
    excluded, candidates = [], []
    for change in changes:
        # Both sides are checked: a deleted or renamed-away credential would
        # otherwise be published whole as removed lines.
        reason = (tree_exclusions.get(change['new_path']) or tree_exclusions.get(change['old_path'])
                  or _path_reason(change['old_path']) or _path_reason(change['new_path'])
                  or _mode_reason(change['old_mode']) or _mode_reason(change['new_mode']))
        if reason:
            excluded.append((change, reason))
        else:
            candidates.append(change)
    real = lambda change: [oid for oid in (change['old_oid'], change['new_oid']) if set(oid) != {'0'}]
    oids = list(dict.fromkeys(oid for change in candidates for oid in real(change)))
    sizes = _blob_sizes(repo, oids, deadline) if oids else {}
    weight = lambda change: sum(sizes[oid] for oid in real(change))
    pending = []
    for change in sorted(candidates, key=lambda change: _priority(change, weight(change))):
        if any(sizes[oid] > MAX_FILE_BYTES for oid in real(change)):
            excluded.append((change, 'file_size_limit'))
        else:
            pending.append(change)
    # Classify in bounded chunks; only text counts against the source budget,
    # and only whole-file bodies are kept in memory.
    textual, bodies, budget, charged = [], {}, 0, set()
    position = 0
    while position < len(pending):
        chunk, chunk_bytes = [], 0
        while position < len(pending) and (not chunk or chunk_bytes < CLASSIFY_BATCH_BYTES):
            chunk.append(pending[position])
            chunk_bytes += sum(sizes[oid] for oid in real(pending[position]))
            position += 1
        blobs = _read_blobs(repo, [oid for change in chunk for oid in real(change)], deadline)
        for change in chunk:
            sides = real(change)
            if any(_secret_content(blobs[oid]) for oid in sides):
                excluded.append((change, 'secret_candidate'))
                continue
            if not all(_is_text(blobs[oid]) for oid in sides):
                excluded.append((change, 'binary_or_non_utf8'))
                continue
            # Charge what the snapshot holds (the new side), or the removed text
            # of a deletion; old sides of edits are bounded per file instead.
            charge = [change['new_oid']] if change['status'] != 'deleted' else sides
            cost = sum(sizes[oid] for oid in charge if oid not in charged)
            if budget + cost > MAX_SOURCE_BYTES:
                excluded.append((change, 'source_size_limit'))
                continue
            budget += cost
            charged.update(charge)
            textual.append(change)
            if change['status'] in ('added', 'deleted'):
                bodies[id(change)] = blobs[sides[0]].decode('utf-8')
        del blobs
    is_pair = lambda change: (change['status'] not in ('added', 'deleted')
                              and change['old_oid'] != change['new_oid'])
    # A change that does not fit is disclosed and admission continues, so one
    # large edit cannot hide small ones. Diff work stays bounded: a pair far
    # larger than the remaining room, or beyond a total of four patch budgets of
    # diffed blob bytes, is excluded without diffing, and admission stops once
    # the room left is negligible.
    hopeless = lambda change: (weight(change) > 4 * (MAX_PATCH_BYTES - used) + min(65_536, MAX_PATCH_BYTES // 4)
                               or work + weight(change) > 4 * MAX_PATCH_BYTES)
    sections, used, diffed, work = [], 0, {}, 0
    diff_stop = monotonic() + SCOPE_TIMEOUT * DIFF_SHARE
    for position, change in enumerate(textual):
        if MAX_PATCH_BYTES - used < max(256, MAX_PATCH_BYTES // 1000) or (
                is_pair(change) and id(change) not in diffed and hopeless(change)):
            excluded.append((change, 'patch_size_limit'))
            continue
        if is_pair(change) and id(change) not in diffed:
            # Diff the next window of pairs together, only once they are needed,
            # and only as many as the remaining patch budget could plausibly hold.
            window, planned = [], 0
            for candidate in textual[position:]:
                if len(window) >= DIFF_BATCH or (window and planned > min(2 * (MAX_PATCH_BYTES - used),
                                                                           MAX_PATCH_BYTES)):
                    break
                if is_pair(candidate) and id(candidate) not in diffed and not hopeless(candidate):
                    window.append(candidate)
                    planned += weight(candidate)
                    work += weight(candidate)
            found = _batch_hunks(repo, [(c['old_oid'], c['new_oid']) for c in window], deadline,
                                 limit=max(2 * (MAX_PATCH_BYTES - used), 4096), stop=diff_stop)
            diffed.update({id(c): found.get(index, 'patch_size_limit') for index, c in enumerate(window)})
        if change['status'] == 'added':
            hunks = _whole_file_hunk(bodies.pop(id(change)), True)
        elif change['status'] == 'deleted':
            hunks = _whole_file_hunk(bodies.pop(id(change)), False)
        elif not is_pair(change):
            hunks = []
        else:
            hunks = diffed.pop(id(change))
            if isinstance(hunks, str):  # the reason the pair could not be diffed
                excluded.append((change, hunks))
                continue
        section = _section(change, hunks)
        size = len(section.encode('utf-8'))
        if used + size > MAX_PATCH_BYTES:
            excluded.append((change, 'patch_size_limit'))
            continue
        used += size
        sections.append((change, section))
    sections.sort(key=lambda item: (item[0]['new_path'] or item[0]['old_path'], item[0]['old_path']))
    patch = ''.join(section for _, section in sections)
    touched = lambda old, new: tuple(sorted({old, new} - {''}))
    parsed = sorted(touched(item.old_path, item.new_path) for item in parse_diff(patch))
    expected = sorted(touched(c['old_path'], c['new_path']) for c, _ in sections)
    if parsed != expected:
        raise DiffError('Committed patch does not match classified text changes')
    records = sorted(({'old_path': change['old_path'], 'new_path': change['new_path'],
                       'status': change['status'], 'reason': reason} for change, reason in excluded),
                     key=lambda row: (row['new_path'] or row['old_path'], row['reason']))
    # Object identities of excluded changes bind review_id (so drift in an
    # excluded file is detected) without publishing per-file object IDs.
    digest = hashlib.sha256(json.dumps(sorted(
        [change['old_path'], change['new_path'], change['old_mode'], change['new_mode'],
         change['old_oid'], change['new_oid'], reason] for change, reason in excluded),
        separators=(',', ':')).encode()).hexdigest()
    return patch, records, digest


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
    return _apply_path_policy(rows)


def _secret_candidate(path: str) -> bool:
    folded = path.casefold()
    name = folded.rsplit('/', 1)[-1]
    if (name in SECRET_NAMES or name.endswith(SECRET_SUFFIXES)
            or any(folded == item or folded.endswith('/' + item) for item in SECRET_PATHS)):
        return True
    if SSH_KEY.match(name):
        return not name.endswith('.pub')
    if name.startswith(('.env.', '.env-', '.env_')):
        return re.split(r'[-_.]', name[5:])[-1] not in ENV_TEMPLATES
    return False


def _secret_content(raw: bytes) -> bool:
    """Private key material is withheld whatever the file is called."""
    return PRIVATE_KEY.search(raw) is not None


def _path_reason(path: str) -> str | None:
    """Exclusion reason that depends only on one path (no tree context)."""
    if not path:
        return None
    return ('nonportable_path' if not _portable(path)
            else 'secret_candidate' if _secret_candidate(path) else None)


def _apply_path_policy(rows):
    """Shared exclusion policy for (path, mode, kind, oid, size) rows of any scope."""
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
    entries, excluded = [], []
    for path, mode, kind, oid, size in rows:
        parts = path.split('/')
        reason = ('path_collision' if any(_fold('/'.join(parts[:i])) in colliding
                                          for i in range(1, len(parts) + 1))
                  else 'nonportable_path' if not _portable(path)
                  else 'secret_candidate' if _secret_candidate(path)
                  else 'symlink' if mode == '120000' else 'gitlink' if mode == '160000'
                  else 'unsupported_mode' if mode not in REGULAR_MODES or kind != 'blob' else None)
        if not reason and size > MAX_FILE_BYTES:
            reason = 'file_size_limit'
        if reason:
            excluded.append({'path': path, 'reason': reason})
            continue
        entries.append((path, oid, size))
    return entries, excluded


def _materialize_blobs(repo, entries, source_root: Path, deadline: float):
    """Write verified text blobs in bounded batches; return records and exclusions."""
    files, excluded, batch, used = [], [], [], 0
    budget = [0]

    def flush():
        blobs = _read_blobs(repo, [oid for _, oid, _ in batch], deadline)
        for path, oid, size in batch:
            raw = blobs[oid]
            reason = ('secret_candidate' if _secret_content(raw)
                      else 'binary_or_non_utf8' if not _is_text(raw)
                      else 'source_size_limit' if budget[0] + size > MAX_SOURCE_BYTES else None)
            if reason:
                excluded.append({'path': path, 'reason': reason})
                continue
            budget[0] += size
            _write_source(source_root, path, raw)
            files.append({'path': path, 'git_blob': oid,
                          'sha256': hashlib.sha256(raw).hexdigest(), 'size_bytes': size})

    for entry in entries:
        batch.append(entry)
        used += entry[2]
        if used >= MATERIALIZE_BATCH_BYTES or len(batch) >= 2000:
            flush()
            batch, used = [], 0
    if batch:
        flush()
    return files, excluded


def _write_source(source_root: Path, path: str, raw: bytes) -> None:
    target = source_root / path
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(raw)
    except OSError as exc:
        raise DiffError('Review source could not be materialized') from exc


def _git_version(root, deadline) -> str:
    text = _git(root, ['version'], 200, deadline).decode('ascii', 'replace').strip()
    return text[:80]


@contextmanager
def committed_scope(root: Path, base: str | None = 'HEAD~1', head: str = 'HEAD'):
    """Yield an isolated source directory, patch and immutable input provenance.

    Source files are never executed. Symlinks, gitlinks, binary, non-UTF-8,
    nonportable, colliding and oversized files are explicitly omitted. Escaping
    paths, capacity and Git errors abort. Repository-local config, attributes,
    grafts, replace refs and the working tree cannot alter the capture. This
    authenticates source to local Git objects, not authorship or signatures.
    ``base=None`` compares against the empty tree (a root commit's own changes).
    """
    root = Path(root).resolve()
    deadline = monotonic() + SCOPE_TIMEOUT
    head_id = _revision(root, head, deadline)
    base_id = None if base is None else _revision(root, base, deadline)
    if base_id is not None and len(base_id) != len(head_id):
        raise DiffError('Mixed Git object formats')
    git_version = _git_version(root, deadline)
    with _scratch('daddy-committed-review-', _scratch_parent(root, deadline)) as directory:
        source_root = Path(directory)
        with _object_repository(root, len(head_id), deadline) as repo:
            if base_id is None:  # root commit: everything in it is new
                merge_base = None
            else:
                bases = _git(repo, ['merge-base', '--all', base_id, head_id], 1024,
                             deadline).decode('ascii').splitlines()
                if len(bases) != 1 or not OID.fullmatch(bases[0]):
                    raise DiffError('Committed scope requires one unambiguous merge base')
                merge_base = bases[0]
            entries, excluded = _tree_entries(repo, head_id, deadline)
            changes = _raw_changes(repo, merge_base or EMPTY_TREES[len(head_id)], head_id, deadline)
            # Changed files are materialized first so the source budget serves them;
            # the patch then excludes whatever materialization could not provide.
            entries = _materialization_order(entries, changes)
            files, unreadable = _materialize_blobs(repo, entries, source_root, deadline)
            excluded += unreadable
            patch, excluded_changes, excluded_digest = _textual_patch(
                repo, changes, deadline, {row['path']: row['reason'] for row in excluded})
        files.sort(key=lambda row: row['path'])
        excluded.sort(key=lambda row: (row['path'], row['reason']))
        identity = {'head_commit': head_id, 'files': files, 'excluded_files': excluded}
        snapshot_id = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        patch_sha256 = hashlib.sha256(patch.encode()).hexdigest()
        review_identity = {'snapshot_id': snapshot_id, 'base_commit': base_id,
                           'merge_base_commit': merge_base, 'patch_sha256': patch_sha256,
                           'excluded_changes': excluded_changes, 'excluded_objects': excluded_digest}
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
