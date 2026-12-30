"""Shared lightweight error envelope helpers for MWS gateway and child servers."""

from __future__ import annotations

from typing import Any, Dict, Literal, Optional

ErrorCode = Literal[
    "invalid_arguments",
    "authentication_failed",
    "authorization_denied",
    "not_found",
    "timeout",
    "dependency_unavailable",
    "execution_failed",
]

VALID_ERROR_CODES = frozenset(
    {
        "invalid_arguments",
        "authentication_failed",
        "authorization_denied",
        "not_found",
        "timeout",
        "dependency_unavailable",
        "execution_failed",
    }
)


def make_error_envelope(
    code: ErrorCode,
    message: str,
    *,
    server: Optional[str] = None,
    tool: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a backward-compatible structured error dictionary.

    Always includes ``isError: True``, ``error`` (human-readable message),
    and ``error_code`` (stable machine-readable category).
    """
    if code not in VALID_ERROR_CODES:
        raise ValueError(f"Unsupported error code: {code!r}")
    payload: Dict[str, Any] = {
        "isError": True,
        "error_code": code,
        "error": message,
    }
    if server is not None:
        payload["server"] = server
    if tool is not None:
        payload["tool"] = tool
    if details:
        payload["details"] = details
    return payload
