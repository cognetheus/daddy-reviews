"""Opt-in, source-hash-validated incremental module-edge index.

Unchanged files reuse previously resolved outgoing import edges when the
complete indexed path set and TS/JS configuration remain identical. A path or
configuration change forces a conservative full rebuild. Cache data is local,
schema-validated and never used as verified runtime evidence.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any

from .cache_io import CacheWriteError, atomic_write_cache, is_project_config, read_cache_bytes

from .graph import _files, build_graph
from .graph_delta import GraphSnapshotError, MAX_SNAPSHOT_BYTES, SHA256, validate_snapshot
from .inspect import EXCLUDE
from .tsconfig import MAX_CONFIG_BYTES

FORMAT = 'daddy-reviews-graph-cache-v2'
MAX_CONFIG_FILES = 256
MAX_CONFIG_TOTAL_BYTES = 2_000_000


class GraphCacheError(ValueError):
    """Unsafe cache destination or an invalid cache configuration."""


def _cache_path(path: Path) -> Path:
    path = path.absolute()
    if path.name in ('tsconfig.json', 'jsconfig.json') or path.suffix != '.json':
        raise GraphCacheError('Cache destination must be a .json file other than tsconfig.json/jsconfig.json')
    if path.is_symlink():
        raise GraphCacheError('Cache destination must not be a symlink')
    if not path.parent.is_dir():
        raise GraphCacheError('Cache parent directory must already exist')
    return path


def _update(hasher: Any, path: str, contents: bytes) -> None:
    # Length-prefix the name and digest to prevent concatenation ambiguities.
    name = path.encode('utf-8')
    hasher.update(len(name).to_bytes(4, 'big'))
    hasher.update(name)
    hasher.update(hashlib.sha256(contents).digest())


def _fingerprint(root: Path) -> tuple[str | None, str | None]:
    """Hash indexed source and all relevant config paths/bytes, with scan budgets."""
    files, warnings = _files(root)
    if warnings:
        return None, 'Source scan incomplete: ' + '; '.join(warnings[:3])
    h = hashlib.sha256()
    h.update(FORMAT.encode('ascii') + b'\0')
    h.update(str(root).encode('utf-8') + b'\0')
    h.update(f'python-{sys.version_info.major}.{sys.version_info.minor}'.encode('ascii') + b'\0')
    try:
        for file in files:
            if file.is_symlink():
                return None, 'Source symlink appeared during indexing'
            _update(h, file.relative_to(root).as_posix(), file.read_bytes())
        config_count = 0
        config_bytes = 0
        for directory, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in EXCLUDE and not (Path(directory) / d).is_symlink())
            for name in sorted(names):
                if name not in ('tsconfig.json', 'jsconfig.json'):
                    continue
                config = Path(directory) / name
                if config.is_symlink():
                    return None, 'Config symlink prevents cache validation'
                size = config.stat().st_size
                config_count += 1
                config_bytes += size
                if config_count > MAX_CONFIG_FILES or size > MAX_CONFIG_BYTES or config_bytes > MAX_CONFIG_TOTAL_BYTES:
                    return None, 'Config scan budget exhausted'
                _update(h, config.relative_to(root).as_posix(), config.read_bytes())
    except (OSError, UnicodeError, ValueError) as exc:
        return None, 'Unable to fingerprint source/config: ' + str(exc)
    return h.hexdigest(), None


def _resolution_context(root: Path) -> str | None:
    """Hash only module identities and resolution configs, not source contents.

    If this identity changes, even unchanged files must be re-resolved because
    a newly added/removed target or changed alias can redirect an import.
    """
    files, warnings = _files(root)
    if warnings:
        return None
    h = hashlib.sha256()
    h.update(b'daddy-reviews-resolution-context-v1\0')
    h.update(str(root).encode('utf-8') + b'\0')
    h.update(f'python-{sys.version_info.major}.{sys.version_info.minor}'.encode('ascii') + b'\0')
    for file in files:
        if file.is_symlink():
            return None
        name = file.relative_to(root).as_posix().encode('utf-8')
        h.update(len(name).to_bytes(4, 'big'))
        h.update(name)
    count = 0
    total = 0
    try:
        for directory, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in EXCLUDE and not (Path(directory) / d).is_symlink())
            for name in sorted(names):
                if name not in ('tsconfig.json', 'jsconfig.json'):
                    continue
                config = Path(directory) / name
                if config.is_symlink():
                    return None
                size = config.stat().st_size
                count += 1
                total += size
                if count > MAX_CONFIG_FILES or size > MAX_CONFIG_BYTES or total > MAX_CONFIG_TOTAL_BYTES:
                    return None
                _update(h, config.relative_to(root).as_posix(), config.read_bytes())
    except (OSError, UnicodeError, ValueError):
        return None
    return h.hexdigest()


def _read(path: Path) -> dict | None:
    """Validate a cache envelope even if its source fingerprint is now stale."""
    if is_project_config(path) or not path.exists():
        return None
    if path.is_symlink():
        raise GraphCacheError('Cache destination became a symlink')
    try:
        contents = read_cache_bytes(path, MAX_SNAPSHOT_BYTES)
        if contents is None:
            return None
        payload = json.loads(contents)
        if not isinstance(payload, dict) or payload.get('format') != FORMAT:
            return None
        fingerprint = payload.get('fingerprint')
        context = payload.get('resolution_context')
        if (not isinstance(fingerprint, str) or not SHA256.fullmatch(fingerprint) or
                not isinstance(context, str) or not SHA256.fullmatch(context)):
            return None
        graph = validate_snapshot(payload.get('graph'))
        if graph['warnings']:
            return None
        original = payload['graph']
        limitations = original.get('limitations', [])
        if (not isinstance(limitations, list) or len(limitations) > 30
                or any(not isinstance(item, str) or len(item) > 2000 for item in limitations)):
            return None
        graph['limitations'] = limitations
        return {'fingerprint': fingerprint, 'resolution_context': context, 'graph': graph}
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError,
            GraphSnapshotError, TypeError, ValueError):
        return None


def _write(path: Path, fingerprint: str, context: str, graph: dict) -> None:
    """Atomic replacement; no project source is executed and no cache is trusted."""
    payload = {'format': FORMAT, 'fingerprint': fingerprint, 'resolution_context': context, 'graph': graph}
    encoded = json.dumps(payload, separators=(',', ':')).encode('utf-8')
    try:
        atomic_write_cache(path, encoded, format_name=FORMAT, max_bytes=MAX_SNAPSHOT_BYTES,
                           required_fields=('fingerprint', 'graph'),
                           previous_formats=('daddy-reviews-graph-cache-v1',))
    except CacheWriteError as exc:
        raise GraphCacheError(str(exc)) from exc


def graph_with_cache(root: Path, cache_file: Path) -> tuple[dict, dict]:
    """Use full graph on exact hit; reparse only changed files on safe context hit."""
    root = root.resolve()
    cache = _cache_path(cache_file)
    fingerprint, reason = _fingerprint(root)
    if fingerprint is None:
        return build_graph(root), {'status': 'bypassed', 'reason': reason}
    previous = _read(cache)
    if previous is not None and previous['fingerprint'] == fingerprint:
        return previous['graph'], {'status': 'hit', 'fingerprint': fingerprint,
                                   'parsed_files': 0, 'reused_files': len(previous['graph']['nodes'])}
    context = _resolution_context(root)
    if context is None:
        return build_graph(root), {'status': 'bypassed', 'reason': 'Resolution context scan incomplete'}
    reusable = previous['graph'] if previous is not None and previous['resolution_context'] == context else None
    stats: dict = {}
    graph = build_graph(root, reuse_graph=reusable, reuse_stats=stats)
    if graph['warnings']:
        return graph, {'status': 'bypassed', 'reason': 'Graph warnings prevent caching', **stats}
    # Do not persist a graph if the tree changed while it was being indexed.
    after, reason = _fingerprint(root)
    if after is None or after != fingerprint:
        return graph, {'status': 'volatile', 'reason': reason or 'Repository changed during graph build', **stats}
    try:
        _write(cache, fingerprint, context, graph)
    except (OSError, GraphCacheError) as exc:
        return graph, {'status': 'write_failed', 'reason': str(exc), **stats}
    return graph, {'status': 'stored', 'fingerprint': fingerprint, **stats}
