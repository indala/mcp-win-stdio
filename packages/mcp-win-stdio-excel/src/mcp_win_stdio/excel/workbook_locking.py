"""Re-entrant thread and cross-process locks for Excel workbook transactions."""
from __future__ import annotations

import hashlib
import os
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from typing import Dict, Generator, Iterable, List

_LOCK_DIR = os.path.join(tempfile.gettempdir(), "mws_excel_locks")
_REGISTRY_GUARD = threading.Lock()
_THREAD_LOCKS: Dict[str, threading.RLock] = {}
_LOCAL = threading.local()


def normalize_lock_key(path: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(os.path.expanduser(path))))


def _thread_lock(key: str) -> threading.RLock:
    with _REGISTRY_GUARD:
        return _THREAD_LOCKS.setdefault(key, threading.RLock())


def _lock_file_path(key: str) -> str:
    os.makedirs(_LOCK_DIR, exist_ok=True)
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return os.path.join(_LOCK_DIR, digest + ".lock")


@contextmanager
def _os_lock(key: str, timeout_seconds: float) -> Generator[None, None, None]:
    fd = os.open(_lock_file_path(key), os.O_CREAT | os.O_RDWR, 0o600)
    locked = False
    deadline = time.monotonic() + timeout_seconds
    try:
        while not locked:
            try:
                if os.name == "nt":
                    import msvcrt
                    if os.fstat(fd).st_size == 0:
                        os.write(fd, b"0")
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except (OSError, BlockingIOError):
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out after {timeout_seconds:.1f}s waiting for workbook lock: {key}")
                time.sleep(0.05)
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
        os.close(fd)


@contextmanager
def file_locks(paths: Iterable[str], *, timeout_seconds: float = 30.0) -> Generator[None, None, None]:
    """Acquire deterministic, re-entrant locks across threads and processes."""
    keys: List[str] = sorted({normalize_lock_key(p) for p in paths if p})
    if not keys:
        yield
        return
    held: Dict[str, int] = getattr(_LOCAL, "held", {})
    newly_acquired = [key for key in keys if key not in held]
    if held and newly_acquired and min(newly_acquired) < max(held):
        raise RuntimeError("Nested workbook lock acquisition would violate deterministic lock ordering")
    with ExitStack() as stack:
        for key in keys:
            lock = _thread_lock(key)
            lock.acquire()
            stack.callback(lock.release)
        for key in newly_acquired:
            stack.enter_context(_os_lock(key, timeout_seconds))
        previous = dict(held)
        for key in keys:
            held[key] = held.get(key, 0) + 1
        _LOCAL.held = held
        try:
            yield
        finally:
            _LOCAL.held = previous

