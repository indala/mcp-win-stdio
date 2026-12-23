"""
Destination-aware, thread-safe, and cross-process file locking for Word documents.

Acquires locks in deterministic sorted path order to avoid deadlocks when
multiple operations touch overlapping source/destination paths (e.g., two
different sources writing to the same destination, or concurrent MWS processes).

Cross-process lock files are stored under the OS temp directory (keyed by
SHA-256 of the normalized path) so user document folders stay clean.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from typing import Dict, Generator, Iterable, List

_REGISTRY_GUARD = threading.Lock()
_THREAD_LOCKS: Dict[str, threading.RLock] = {}
_LOCK_DIR = os.path.join(tempfile.gettempdir(), "mws_word_locks")


def normalize_lock_key(file_path: str) -> str:
    return os.path.normcase(os.path.abspath(file_path.strip("\"'")))


def get_file_lock(file_path: str) -> threading.RLock:
    """Return a re-entrant in-process lock unique to the normalized file path."""
    key = normalize_lock_key(file_path)
    with _REGISTRY_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[key] = lock
        return lock


def _process_lock_path(norm_key: str) -> str:
    os.makedirs(_LOCK_DIR, exist_ok=True)
    digest = hashlib.sha256(norm_key.encode("utf-8")).hexdigest()
    return os.path.join(_LOCK_DIR, f"{digest}.lock")


@contextmanager
def _acquire_cross_process_lock(norm_key: str, timeout_seconds: float = 30.0) -> Generator[None, None, None]:
    """Acquire an OS-level advisory lock across separate processes."""
    lock_file = _process_lock_path(norm_key)
    deadline = time.monotonic() + timeout_seconds
    fd = os.open(lock_file, os.O_CREAT | os.O_RDWR)
    locked = False
    try:
        while not locked:
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"Timed out after {timeout_seconds:.1f}s waiting for cross-process lock on '{norm_key}'."
                    )
                time.sleep(0.02)
        yield
    finally:
        if locked:
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        try:
            os.close(fd)
        except OSError:
            pass


@contextmanager
def file_lock(file_path: str, *, timeout_seconds: float = 30.0) -> Generator[None, None, None]:
    """Acquire both in-process and cross-process locks for one path."""
    with file_locks([file_path], timeout_seconds=timeout_seconds):
        yield


@contextmanager
def file_locks(paths: Iterable[str], *, timeout_seconds: float = 30.0) -> Generator[None, None, None]:
    """Acquire locks for one or more paths in deterministic sorted order.

    Deduplicates normalized paths and acquires thread locks before OS-level
    process locks so concurrent threads and separate MWS processes serialize safely.
    """
    unique_keys: List[str] = sorted({normalize_lock_key(p) for p in paths if p})
    with ExitStack() as stack:
        for key in unique_keys:
            rlock = get_file_lock(key)
            rlock.acquire()
            stack.callback(rlock.release)
        for key in unique_keys:
            stack.enter_context(_acquire_cross_process_lock(key, timeout_seconds=timeout_seconds))
        yield
