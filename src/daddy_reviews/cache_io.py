"""Bounded cache publication that preserves unrelated destination contents.

Recognizing a cache envelope authorizes refreshing that output, not trusting its
payload as evidence. New-file creation cannot clobber a concurrent file. Refresh
detects changes up to the final recheck, but filesystem APIs do not offer portable
compare-and-swap: writers must exclusively own cache paths during refresh. The
final check/replace window and parent-directory mutation are not sandboxed.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

PROJECT_JSON_NAMES = {"package.json", "package-lock.json", "openapi.json",
                      "openapi-v3.json", "swagger.json"}


class CacheWriteError(ValueError):
    """The destination cannot safely be used for this cache output."""


def _identity(info: os.stat_result) -> tuple:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def is_project_config(path: Path) -> bool:
    name = path.name.lower()
    return name in PROJECT_JSON_NAMES or (name.startswith(("tsconfig", "jsconfig")) and name.endswith(".json"))


def _read_regular(path: Path, max_bytes: int) -> tuple[bytes, tuple] | None:
    try:
        before = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(before.st_mode) or before.st_size > max_bytes:
        raise CacheWriteError("Cache destination is not a bounded regular cache file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or _identity(opened) != _identity(before):
                raise CacheWriteError("Cache destination changed while opening")
            contents = stream.read(max_bytes + 1)
            if len(contents) > max_bytes or _identity(os.fstat(stream.fileno())) != _identity(opened):
                raise CacheWriteError("Cache destination changed or exceeds its budget")
        if _identity(path.lstat()) != _identity(opened):
            raise CacheWriteError("Cache path changed while reading")
    except OSError as exc:
        raise CacheWriteError("Cache file could not be read safely") from exc
    return contents, _identity(opened)


def read_cache_bytes(path: Path, max_bytes: int) -> bytes | None:
    """Read at most the cache budget, without following symlinks or opening FIFOs."""
    result = _read_regular(path, max_bytes)
    return result[0] if result is not None else None


def _stamp(path: Path, formats: frozenset[str], max_bytes: int,
           required_fields: tuple[str, ...]) -> tuple | None:
    result = _read_regular(path, max_bytes)
    if result is None:
        return None
    contents, identity = result
    try:
        value = json.loads(contents)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise CacheWriteError("Existing destination is not a recognizable cache; preserved") from exc
    if (not isinstance(value, dict) or not isinstance(value.get("format"), str)
            or value["format"] not in formats or not set(required_fields).issubset(value)):
        raise CacheWriteError("Existing destination belongs to other data; preserved")
    return (*identity, hashlib.sha256(contents).hexdigest())


def atomic_write_cache(path: Path, contents: bytes, *, format_name: str, max_bytes: int,
                       required_fields: tuple[str, ...],
                       previous_formats: tuple[str, ...] = ()) -> None:
    """Create without clobbering, or atomically refresh a recognized stable cache.

    Unrecognizable corruption is preserved. The caller can recompute from source
    and report that persistence was unavailable, rather than guessing ownership.
    """
    if is_project_config(path):
        raise CacheWriteError("Project configuration cannot be used as cache output")
    if len(contents) > max_bytes:
        raise CacheWriteError("Cache output exceeds its persistence budget")
    if not path.parent.is_dir() or path.parent.is_symlink():
        raise CacheWriteError("Cache parent must be an existing non-symlinked directory")
    formats = frozenset((format_name, *previous_formats))
    before = _stamp(path, formats, max_bytes, required_fields)
    temporary = None
    try:
        fd, name = tempfile.mkstemp(prefix=".daddy-cache-", suffix=".tmp", dir=path.parent)
        temporary = Path(name)
        with os.fdopen(fd, "wb") as stream:
            if hasattr(os, "fchmod"):
                os.fchmod(stream.fileno(), 0o600)
            else:
                os.chmod(temporary, 0o600)
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        if _stamp(path, formats, max_bytes, required_fields) != before:
            raise CacheWriteError("Cache destination changed before publication; preserved")
        if before is None:
            # Unlike replace(), link() cannot overwrite a newly created file.
            os.link(temporary, path)
        else:
            # Recheck the name after parsing/hashing, minimizing the unavoidable
            # check/replace window. Concurrent refresh requires exclusive ownership.
            if _identity(path.lstat()) != before[:-1]:
                raise CacheWriteError("Cache path changed before replacement; preserved")
            os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
