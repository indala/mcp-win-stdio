"""
Shared atomic JSON persistence and cross-process advisory locking primitives.

Pure standard-library module so core and all independently installed child
packages can reuse one persistence contract without pulling in gateway modules.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Generator, Optional

logger = logging.getLogger(__name__)

_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: Dict[str, threading.RLock] = {}
_TX_LOCAL = threading.local()


class JsonStoreError(RuntimeError):
    """Raised when reading, validating, or atomically writing a JSON store fails."""


def _lock_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _get_thread_lock(lock_path: Path) -> threading.RLock:
    key = _lock_key(lock_path)
    with _LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[key] = lock
        return lock


@contextmanager
def file_lock(path: Path | str) -> Generator[None, None, None]:
    """
    Serialize read-modify-write transactions for `path` across threads and processes.

    Uses a per-path in-process RLock plus per-thread depth tracking so nested
    transactions on the same thread reuse the outer OS advisory lock without
    deadlocking on Windows `msvcrt.locking`.
    """
    target = Path(path)
    lock_path = target.with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    key = _lock_key(lock_path)
    thread_lock = _get_thread_lock(lock_path)

    with thread_lock:
        depths: Optional[Dict[str, int]] = getattr(_TX_LOCAL, "depths", None)
        if depths is None:
            depths = {}
            _TX_LOCAL.depths = depths

        depth = depths.get(key, 0)
        if depth > 0:
            depths[key] = depth + 1
            try:
                yield
            finally:
                depths[key] = depth
            return

        lock_file = open(lock_path, "a+b")
        locked = False
        try:
            lock_file.seek(0, os.SEEK_END)
            if lock_file.tell() == 0:
                lock_file.write(b"\0")
                lock_file.flush()

            if sys.platform == "win32":
                import msvcrt

                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
                locked = True
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                locked = True

            depths[key] = 1
            try:
                yield
            finally:
                depths.pop(key, None)
        finally:
            if locked:
                try:
                    if sys.platform == "win32":
                        import msvcrt

                        lock_file.seek(0)
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            try:
                lock_file.close()
            except OSError:
                pass


def read_json(
    path: Path | str,
    *,
    default: Any = None,
    expect_dict: bool = False,
    strict: bool = True,
) -> Any:
    """
    Read JSON from `path`.

    - If the file does not exist, returns `default` (shallow-copied when dict/list).
    - If `strict=True`, raises `JsonStoreError` on I/O, JSON decode, or root-type errors.
    - If `strict=False` (for rebuildable caches), logs a warning and returns `default`.
    """
    target = Path(path)

    def _default_copy() -> Any:
        if isinstance(default, dict):
            return dict(default)
        if isinstance(default, list):
            return list(default)
        return default

    if not target.exists():
        return _default_copy()

    try:
        raw_text = target.read_text(encoding="utf-8")
    except OSError as exc:
        msg = f"Failed to read JSON file {target}: {exc}"
        if strict:
            raise JsonStoreError(msg) from exc
        logger.warning("%s; falling back to default.", msg)
        return _default_copy()

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        msg = f"Malformed JSON in {target} (line {exc.lineno}, col {exc.colno}): {exc.msg}"
        if strict:
            raise JsonStoreError(msg) from exc
        logger.warning("%s; falling back to default.", msg)
        return _default_copy()

    if expect_dict and not isinstance(data, dict):
        msg = f"Invalid JSON in {target}: top-level value must be an object."
        if strict:
            raise JsonStoreError(msg)
        logger.warning("%s; falling back to default.", msg)
        return _default_copy()

    return data


def write_json_atomic(
    path: Path | str,
    data: Any,
    *,
    indent: int = 2,
    ensure_ascii: bool = False,
    trailing_newline: bool = True,
    backup: bool = False,
) -> Path:
    """
    Atomically write `data` as UTF-8 JSON to `path`.

    Writes to a temp file in the destination directory, flushes and fsyncs it,
    optionally creates a `.bak` copy of the existing file, and atomically replaces
    the destination using `os.replace()`. Cleans up the temp file on any error.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    if backup and target.exists():
        try:
            shutil.copy2(target, target.with_suffix(target.suffix + ".bak"))
        except OSError as exc:
            logger.warning("Failed to create backup for %s: %s", target, exc)

    tmp_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tf:
            tmp_path = tf.name
            json.dump(data, tf, indent=indent, ensure_ascii=ensure_ascii)
            if trailing_newline:
                tf.write("\n")
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
    except (OSError, TypeError, ValueError) as exc:
        raise JsonStoreError(f"Failed to write JSON file {target}: {exc}") from exc
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    return target


def update_json_atomic(
    path: Path | str,
    mutator: Callable[[Any], Any],
    *,
    default: Any = None,
    expect_dict: bool = True,
    strict: bool = True,
    indent: int = 2,
    ensure_ascii: bool = False,
    trailing_newline: bool = True,
    backup: bool = False,
) -> Any:
    """
    Perform a locked read-modify-write cycle on a JSON file and return the written value.
    """
    target = Path(path)
    with file_lock(target):
        current = read_json(target, default=default, expect_dict=expect_dict, strict=strict)
        updated = mutator(current)
        if updated is None:
            updated = current
        write_json_atomic(
            target,
            updated,
            indent=indent,
            ensure_ascii=ensure_ascii,
            trailing_newline=trailing_newline,
            backup=backup,
        )
        return updated
