"""
Atomic, destination-aware, cross-process document transaction manager.

Guarantees:
- Locks BOTH source and destination paths in deterministic sorted order across
  threads AND separate MWS processes.
- Computes SHA-256 revision hash before reading and supports optional
  ``expected_hash`` optimistic concurrency checking.
- **Rechecks** the source SHA-256 hash immediately before committing so external
  modifications during a transaction abort cleanly instead of clobbering changes.
- Validates OOXML package integrity on the staged temp file before ``os.replace``.
- Preserves the original document untouched if any edit, validation, or commit fails.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from contextlib import contextmanager
from typing import Any, Callable, Generator, Optional

import docx
from mcp_win_stdio.word.engine.locking import file_locks
from mcp_win_stdio.word.engine.validation import DocxValidationResult, validate_docx_package
from typing_extensions import TypedDict


class SaveDocumentResult(TypedDict):
    file_path: str
    revision_hash: str
    backup_path: Optional[str]
    validation: Optional[DocxValidationResult]


class DocumentTransactionContext(TypedDict):
    doc: Any
    source_path: str
    destination_path: str
    initial_hash: str
    initial_destination_hash: Optional[str]
    dry_run: bool
    commit_result: Optional[SaveDocumentResult]


def compute_file_hash(file_path: str) -> str:
    """Return the hex SHA-256 hash of a file on disk."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class DocumentConflictError(RuntimeError):
    """Raised when the source file hash changed externally or missed ``expected_hash``."""


class DocumentValidationError(RuntimeError):
    """Raised when the staged output fails OOXML package integrity checks."""


def save_document_atomic(
    doc: Any,
    destination_path: str,
    *,
    create_backup: bool = False,
    validate: bool = True,
    pre_commit_check: Optional[Callable[[], None]] = None,
) -> SaveDocumentResult:
    """Save a ``python-docx`` Document atomically with optional backup, validation,
    and a pre-commit hook (used to recheck source hashes right before ``os.replace``).
    """
    abs_dest = os.path.abspath(destination_path.strip("\"'"))
    dest_dir = os.path.dirname(abs_dest) or "."
    os.makedirs(dest_dir, exist_ok=True)

    fd, stage_path = tempfile.mkstemp(prefix=".mws_word_", suffix=".docx", dir=dest_dir)
    os.close(fd)
    backup_path: Optional[str] = None
    moved = False

    try:
        doc.save(stage_path)

        validation_result: Optional[DocxValidationResult] = None
        if validate:
            validation_result = validate_docx_package(stage_path)
            if not validation_result["valid"]:
                raise DocumentValidationError(
                    "Staged document failed OOXML integrity validation: " + "; ".join(validation_result["errors"])
                )

        if pre_commit_check is not None:
            pre_commit_check()

        if create_backup and os.path.exists(abs_dest):
            backup_path = abs_dest + ".bak"
            shutil.copy2(abs_dest, backup_path)

        os.replace(stage_path, abs_dest)
        moved = True
        return {
            "file_path": abs_dest,
            "revision_hash": compute_file_hash(abs_dest),
            "backup_path": backup_path,
            "validation": validation_result,
        }
    finally:
        if not moved and os.path.exists(stage_path):
            try:
                os.remove(stage_path)
            except OSError:
                pass


@contextmanager
def document_transaction(
    file_path: str,
    *,
    loader: Callable[[str], Any] = docx.Document,
    output_path: Optional[str] = None,
    overwrite: bool = False,
    expected_hash: Optional[str] = None,
    expected_destination_hash: Optional[str] = None,
    dry_run: bool = False,
    backup: bool = False,
) -> Generator[DocumentTransactionContext, None, None]:
    """Run a destination-aware, locked, validated, atomic edit transaction.

    Overwrite and concurrency guarantees:
    - Locks both source and destination paths in deterministic sorted order across
      threads and processes.
    - When ``overwrite=False`` and ``dry_run=False``, refuses to overwrite EITHER
      the source file (in-place) OR an already-existing separate ``output_path``.
    - Records both ``initial_hash`` (source) and ``initial_destination_hash``
      (existing destination, or ``None`` if absent) under the locks.
    - Supports optimistic checks via ``expected_hash`` and
      ``expected_destination_hash``.
    - Immediately before ``os.replace``, rechecks BOTH source hash and destination
      existence/hash; aborts with ``DocumentConflictError`` if either changed
      externally during the transaction, preserving pre-existing destination data.
    """
    abs_src = os.path.abspath(file_path.strip("\"'"))
    if not os.path.exists(abs_src):
        raise FileNotFoundError(f"File not found: {abs_src}")

    abs_dest = os.path.abspath(output_path.strip("\"'")) if output_path else abs_src
    is_in_place = os.path.normcase(abs_dest) == os.path.normcase(abs_src)

    if not dry_run and is_in_place and not overwrite:
        raise PermissionError(
            "Overwriting the original file requires 'overwrite=True' or specifying a different 'output_path'."
        )

    lock_targets = [abs_src, abs_dest] if not is_in_place else [abs_src]
    with file_locks(lock_targets):
        initial_hash = compute_file_hash(abs_src)
        if expected_hash and expected_hash.strip().lower() != initial_hash.lower():
            raise DocumentConflictError(
                f"Document hash mismatch: expected '{expected_hash}', found '{initial_hash}'. "
                "Re-read the document before applying edits."
            )

        dest_exists_initially = os.path.exists(abs_dest)
        if not dry_run and not is_in_place and dest_exists_initially and not overwrite:
            raise PermissionError(
                f"Destination file '{abs_dest}' already exists. "
                "Set 'overwrite=True' to replace it or specify a different 'output_path'."
            )

        initial_destination_hash: Optional[str] = (
            compute_file_hash(abs_dest) if dest_exists_initially else None
        )
        if expected_destination_hash is not None:
            exp_dest = expected_destination_hash.strip().lower()
            if initial_destination_hash is None:
                raise DocumentConflictError(
                    f"Destination hash mismatch: expected '{expected_destination_hash}', "
                    f"but destination '{abs_dest}' does not exist."
                )
            if exp_dest != initial_destination_hash.lower():
                raise DocumentConflictError(
                    f"Destination hash mismatch: expected '{expected_destination_hash}', "
                    f"found '{initial_destination_hash}'. Re-read the destination before overwriting."
                )

        doc = loader(abs_src)
        ctx: DocumentTransactionContext = {
            "doc": doc,
            "source_path": abs_src,
            "destination_path": abs_dest,
            "initial_hash": initial_hash,
            "initial_destination_hash": initial_destination_hash,
            "dry_run": dry_run,
            "commit_result": None,
        }
        yield ctx

        if not dry_run:
            def _recheck_pre_commit() -> None:
                if not os.path.exists(abs_src):
                    raise DocumentConflictError(
                        f"Source document '{abs_src}' was removed externally during transaction."
                    )
                current_hash = compute_file_hash(abs_src)
                if current_hash != initial_hash:
                    raise DocumentConflictError(
                        f"Source document was modified externally during transaction "
                        f"(expected '{initial_hash}', found '{current_hash}'). Aborting commit."
                    )
                if not is_in_place:
                    dest_exists_now = os.path.exists(abs_dest)
                    if initial_destination_hash is None and dest_exists_now:
                        raise DocumentConflictError(
                            f"Destination document '{abs_dest}' was created externally during transaction. "
                            "Aborting commit to preserve pre-existing destination data."
                        )
                    if initial_destination_hash is not None:
                        if not dest_exists_now:
                            raise DocumentConflictError(
                                f"Destination document '{abs_dest}' was deleted externally during transaction. "
                                "Aborting commit."
                            )
                        current_dest_hash = compute_file_hash(abs_dest)
                        if current_dest_hash != initial_destination_hash:
                            raise DocumentConflictError(
                                f"Destination document '{abs_dest}' was modified externally during transaction "
                                f"(expected '{initial_destination_hash}', found '{current_dest_hash}'). "
                                "Aborting commit to preserve existing destination data."
                            )

            ctx["commit_result"] = save_document_atomic(
                doc,
                abs_dest,
                create_backup=(backup and is_in_place),
                validate=True,
                pre_commit_check=_recheck_pre_commit,
            )
