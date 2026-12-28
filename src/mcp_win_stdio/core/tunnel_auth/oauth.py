"""
OAuth 2.0 / 2.1 PKCE Authorization Server and Provider for MWS remote tunnels.
Implements RFC 8414, RFC 7636, RFC 7591, RFC 9728, and RFC 9700.
"""

import base64
import hashlib
import hmac
import html
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import threading
import time
import urllib.parse
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Generator, List, Mapping, NotRequired, Optional, Tuple, TypedDict, Union

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from mcp_win_stdio.core.config import TUNNEL_OAUTH_STATE_FILE
from mcp_win_stdio.core.hub.security import (
    WindowsSecurityError,
    _is_symlink_or_junction,
    interprocess_file_lock,
    read_secure_text_file,
    secure_directory,
    secure_file,
    verify_security_descriptor,
    write_secure_json_file,
)

from .base import AuthProvider
from .cimd import (
    ALLOWED_ASSERTION_ALGS,
    CLIENT_ASSERTION_TYPE_JWT_BEARER,
    CIMDError,
    CIMDResolver,
    is_cimd_client_id,
    resolve_client_auth_methods,
    validate_https_url,
    validate_jwks_payload,
    verify_client_assertion,
)
from .mfa import (
    MFA_POLICY_PIN_AND_TOTP,
    MFA_POLICY_PIN_ONLY,
    MFA_POLICY_PIN_OR_TOTP,
    MFA_POLICY_TOTP_REQUIRED,
    SUPPORTED_MFA_POLICIES,
    TOTP_DIGITS,
    MFACooldownError,
    MFAError,
    TOTPManager,
    is_valid_recovery_code_format,
    normalize_mfa_policy,
    normalize_recovery_code,
)

logger = logging.getLogger("mcp_win_stdio.tunnel.oauth")


class RefreshTokenRecord(TypedDict):
    """Persisted refresh-token metadata record validated by `_validate_refresh_token_record`."""

    token_hash: str
    client_id: str
    aud: str
    iss: NotRequired[Optional[str]]
    scope: str
    mode: str
    policy: str
    family_id: str
    issued_at: float
    expires_at: float
    max_expires_at: float
    last_used_at: Optional[float]
    status: str
    replaced_by: Optional[str]

# Standard MCP and OAuth Scopes
SCOPE_READ = "mcp:read"
SCOPE_WRITE = "mcp:write"
SCOPE_OFFLINE_ACCESS = "offline_access"
RESOURCE_SCOPES = {SCOPE_READ, SCOPE_WRITE, "read", "write", "read_only", "read_write"}
VALID_SCOPES = RESOURCE_SCOPES | {SCOPE_OFFLINE_ACCESS}

OAUTH_STATE_SCHEMA_VERSION = 1
SUPPORTED_GRANT_TYPES = {"authorization_code", "refresh_token"}
SUPPORTED_RESPONSE_TYPES = {"code"}
SUPPORTED_TOKEN_AUTH_METHODS = {"none", "private_key_jwt"}
SUPPORTED_REFRESH_POLICIES = {"rotating", "sliding"}
REFRESH_TOKEN_STATUSES = {"active", "rotated", "revoked"}


def _has_symlink_or_junction_ancestor(path_obj: Path) -> bool:
    """Return True if path_obj or any ancestor directory is a symlink or NTFS junction."""
    abs_path = Path(os.path.abspath(path_obj))
    if _is_symlink_or_junction(abs_path):
        return True
    for ancestor in abs_path.parents:
        if ancestor == ancestor.parent:
            continue
        if _is_symlink_or_junction(ancestor):
            return True
    return False


class OAuthStateError(RuntimeError):
    """Raised when persisted OAuth state is corrupted, insecure, or inaccessible."""


def is_valid_redirect_uri(uri: str) -> bool:
    """
    Validate redirect URI per RFC 8252 and OAuth security BCP (RFC 9700).
    Allows https:// URIs, or http:// URIs on loopback addresses (127.0.0.1, localhost, [::1]).
    Rejects javascript:, data:, file:, and malformed URIs.
    """
    if not uri or not isinstance(uri, str):
        return False
    uri = uri.strip()
    lower = uri.lower()
    if any(lower.startswith(bad) for bad in ("javascript:", "data:", "file:", "vbscript:", "about:")):
        return False
    try:
        parsed = urllib.parse.urlsplit(uri)
        if not parsed.scheme or not parsed.netloc:
            return False
        if parsed.scheme == "https":
            return True
        if parsed.scheme == "http":
            hostname = (parsed.hostname or "").lower()
            if hostname in ("127.0.0.1", "localhost", "::1", "[::1]"):
                return True
        return False
    except Exception:
        return False


def is_loopback_uri(uri: str) -> bool:
    """
    Check if a URI is an RFC 8252 loopback callback on any ephemeral port (1..65535).
    Scheme must be http, host must be 127.0.0.1, localhost, ::1, or [::1].
    """
    try:
        parsed = urllib.parse.urlsplit(uri)
        if parsed.scheme != "http":
            return False
        hostname = (parsed.hostname or "").lower()
        return hostname in ("127.0.0.1", "localhost", "::1", "[::1]")
    except Exception:
        return False


def build_redirect_url(redirect_uri: str, params: Mapping[str, Optional[str]]) -> str:
    """
    Safely append query parameters to a redirect URI per RFC 6749,
    preserving existing query strings and fragments without syntax corruption.
    """
    parsed = urllib.parse.urlsplit(redirect_uri)
    existing_query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    for k, v in params.items():
        if v is not None:
            existing_query.append((k, v))
    new_query = urllib.parse.urlencode(existing_query)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, new_query, parsed.fragment))


def normalize_resource_uri(uri: str) -> Optional[str]:
    """
    Validate and normalize an RFC 8707 resource URI.
    Must be an absolute http(s) URI with a valid authority (no userinfo, valid port),
    and no fragment. Normalizes scheme and hostname case while preserving the path
    exactly (including case and trailing slashes), explicit ports, and query.
    Returns normalized URI or None if invalid.
    """
    if not uri or not isinstance(uri, str):
        return None
    if any(c.isspace() or ord(c) < 32 for c in uri) or "#" in uri:
        return None
    try:
        parsed = urllib.parse.urlsplit(uri)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https") or not parsed.netloc or parsed.fragment:
            return None
        if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
            return None
        hostname = (parsed.hostname or "").lower()
        if not hostname:
            return None
        port = parsed.port
        if port is not None and not (1 <= port <= 65535):
            return None
        host_port_tail = parsed.netloc.rsplit("]", 1)[-1]
        if ":" in host_port_tail and port is None:
            return None
        authority = f"[{hostname}]" if ":" in hostname else hostname
        if port is not None:
            authority = f"{authority}:{port}"
        path = parsed.path
        return urllib.parse.urlunsplit((scheme, authority, path, parsed.query, ""))
    except Exception:
        return None


_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def validate_oauth_issuer_url(issuer: str) -> str:
    """
    Validate and normalize a custom OAuth issuer URL.

    Requirements:
    - Must be a non-empty string with no whitespace or control characters.
    - Must use `https://` and have an explicit host (origin-only).
    - Host must be a valid DNS hostname or IPv4/IPv6 literal (no percent-encoding,
      malformed DNS labels, underscores, or invalid authority characters).
    - Must NOT contain userinfo, path (including trailing `/`), query, or fragment.
    - Normalizes scheme and hostname to lowercase while preserving an explicit port.

    Raises ValueError on any invalid input.
    """
    if not isinstance(issuer, str) or not issuer:
        raise ValueError("oauth_issuer must be a non-empty https:// origin URL.")
    if any(c.isspace() or ord(c) < 32 for c in issuer):
        raise ValueError("oauth_issuer must not contain whitespace or control characters.")
    if "?" in issuer or "#" in issuer:
        raise ValueError("oauth_issuer must not contain query parameters or fragments.")
    try:
        parsed = urllib.parse.urlsplit(issuer)
    except Exception as exc:
        raise ValueError(f"Invalid oauth_issuer URL: {exc}") from exc
    if parsed.scheme.lower() != "https":
        raise ValueError("oauth_issuer must use the https:// scheme.")
    if not parsed.netloc:
        raise ValueError("oauth_issuer must include a host.")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("oauth_issuer must not contain userinfo.")
    if "%" in parsed.netloc:
        raise ValueError("oauth_issuer host must not contain percent-encoding.")
    if parsed.path:
        raise ValueError("oauth_issuer must be an origin-only URL without a path or trailing slash.")
    if parsed.query or parsed.fragment:
        raise ValueError("oauth_issuer must not contain query parameters or fragments.")
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise ValueError("oauth_issuer must include a valid hostname.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"oauth_issuer has an invalid port: {exc}") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("oauth_issuer port must be between 1 and 65535.")
    host_port_tail = parsed.netloc.rsplit("]", 1)[-1]
    if ":" in host_port_tail and port is None:
        raise ValueError("oauth_issuer has a malformed port.")

    if parsed.netloc.startswith("["):
        if "]" not in parsed.netloc:
            raise ValueError("oauth_issuer has a malformed IPv6 literal.")
        bracket_host, after_bracket = parsed.netloc[1:].split("]", 1)
        if after_bracket and not after_bracket.startswith(":"):
            raise ValueError("oauth_issuer has invalid authority characters.")
        try:
            ip_obj = ipaddress.ip_address(bracket_host)
        except ValueError as exc:
            raise ValueError(f"oauth_issuer has an invalid IPv6 address: {exc}") from exc
        if not isinstance(ip_obj, ipaddress.IPv6Address):
            raise ValueError("oauth_issuer bracketed host must be an IPv6 address.")
        authority = f"[{ip_obj.compressed}]"
    else:
        if "]" in parsed.netloc:
            raise ValueError("oauth_issuer has invalid authority characters.")
        raw_host = parsed.netloc.split(":", 1)[0].lower()
        if raw_host != hostname:
            raise ValueError("oauth_issuer has invalid host characters.")
        try:
            ip_obj = ipaddress.ip_address(hostname)
            if not isinstance(ip_obj, ipaddress.IPv4Address):
                raise ValueError("oauth_issuer IPv6 literal must be bracketed.")
            authority = str(ip_obj)
        except ValueError:
            if len(hostname) > 253 or hostname.endswith("."):
                raise ValueError("oauth_issuer hostname is invalid.") from None
            labels = hostname.split(".")
            if any(not _DNS_LABEL_RE.match(label) for label in labels):
                raise ValueError("oauth_issuer hostname contains invalid DNS labels.")
            if len(labels) > 1 and labels[-1].isdigit():
                raise ValueError("oauth_issuer hostname has an invalid top-level label.")
            authority = hostname

    if port is not None:
        authority = f"{authority}:{port}"
    return f"https://{authority}"


def verify_pkce(code_verifier: str, code_challenge: str) -> bool:
    """
    Verify RFC 7636 S256 PKCE code_verifier against code_challenge using constant-time comparison.
    """
    if not code_verifier or not code_challenge:
        return False
    if not (43 <= len(code_verifier) <= 128):
        return False
    if not re.match(r"^[A-Za-z0-9\-._~]+$", code_verifier):
        return False
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    computed = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return secrets.compare_digest(computed, code_challenge)


def _safe_oauth_policy_label(policy: Optional[str]) -> str:
    if not isinstance(policy, str) or not policy.strip():
        return "configured"
    normalized = policy.strip().lower()
    if normalized == MFA_POLICY_PIN_ONLY:
        return MFA_POLICY_PIN_ONLY
    if normalized == MFA_POLICY_PIN_OR_TOTP:
        return MFA_POLICY_PIN_OR_TOTP
    if normalized == MFA_POLICY_TOTP_REQUIRED:
        return MFA_POLICY_TOTP_REQUIRED
    if normalized == MFA_POLICY_PIN_AND_TOTP:
        return MFA_POLICY_PIN_AND_TOTP
    return "configured"


class OAuthProvider(AuthProvider):
    """
    Complete OAuth 2.0 PKCE Authorization Server and Resource Server Provider.
    Enforces Host-Owner Proof (Terminal PIN) on consent approval, bounded in-memory state,
    RFC 7591 dynamic client registration, RFC 7636 S256 PKCE, and permission ceilings.
    """

    OAUTH_PATHS = {
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/mcp",
        "/oauth/register",
        "/oauth/authorize",
        "/oauth/approve",
        "/oauth/token",
        "/oauth/revoke",
    }

    def __init__(
        self,
        permission_mode: str = "read_only",
        public_url: Optional[str] = None,
        token_ttl_seconds: int = 3600,
        auth_code_ttl_seconds: int = 300,
        refresh_token_ttl_seconds: int = 30 * 86400,
        refresh_token_max_lifetime_seconds: int = 90 * 86400,
        refresh_policy: str = "rotating",
        client_refresh_policies: Optional[Dict[str, str]] = None,
        state_path: Optional[Union[str, Path]] = None,
        max_registered_clients: int = 200,
        max_revoked_tokens: int = 1000,
        max_refresh_tokens: int = 500,
        max_client_assertion_jtis: int = 1000,
        cimd_resolver: Optional[CIMDResolver] = None,
        oauth_issuer: Optional[str] = None,
        mfa_policy: str = MFA_POLICY_PIN_ONLY,
        mfa_manager: Optional[TOTPManager] = None,
        mfa_state_path: Optional[Union[str, Path]] = None,
        **kwargs: Any,
    ):
        super().__init__(auth_mode="oauth")
        self.permission_mode = (permission_mode or "read_only").lower().strip()
        self._public_url = (public_url or "").rstrip("/") if public_url else None
        self._oauth_issuer: Optional[str] = (
            validate_oauth_issuer_url(oauth_issuer) if oauth_issuer is not None else None
        )
        self.token_ttl_seconds = token_ttl_seconds
        self.auth_code_ttl_seconds = auth_code_ttl_seconds
        self.refresh_token_ttl_seconds = max(1, refresh_token_ttl_seconds)
        self.refresh_token_max_lifetime_seconds = max(
            self.refresh_token_ttl_seconds,
            refresh_token_max_lifetime_seconds,
        )
        normalized_policy = (refresh_policy or "rotating").lower().strip()
        if normalized_policy not in SUPPORTED_REFRESH_POLICIES:
            raise ValueError(f"Unsupported refresh_policy: {refresh_policy!r}")
        self.refresh_policy = normalized_policy
        validated_client_policies: Dict[str, str] = {}
        if client_refresh_policies is not None:
            if not isinstance(client_refresh_policies, dict):
                raise ValueError("client_refresh_policies must be a mapping of client_id to policy.")
            for cid, pol in client_refresh_policies.items():
                if not isinstance(cid, str) or not cid.strip():
                    raise ValueError(f"Invalid client_id in client_refresh_policies: {cid!r}")
                norm_pol = (pol or "").lower().strip() if isinstance(pol, str) else ""
                if norm_pol not in SUPPORTED_REFRESH_POLICIES:
                    raise ValueError(f"Unsupported refresh policy {pol!r} for client {cid!r}")
                validated_client_policies[cid.strip()] = norm_pol
        self.client_refresh_policies = validated_client_policies
        self.max_registered_clients = max(1, max_registered_clients)
        self.max_revoked_tokens = max(1, max_revoked_tokens)
        self.max_refresh_tokens = max(1, max_refresh_tokens)
        self.max_client_assertion_jtis = max(1, max_client_assertion_jtis)
        self._cimd_resolver = cimd_resolver or CIMDResolver(
            redirect_uri_validator=is_valid_redirect_uri,
            jwks_validator=validate_jwks_payload,
        )

        self.mfa_policy: str = normalize_mfa_policy(mfa_policy)
        if mfa_manager is not None:
            self._mfa_manager: Optional[TOTPManager] = mfa_manager
        elif self.mfa_policy == MFA_POLICY_PIN_ONLY:
            self._mfa_manager = None
        elif mfa_state_path is not None:
            self._mfa_manager = TOTPManager(state_path=Path(mfa_state_path))
        else:
            self._mfa_manager = TOTPManager()

        self._state_path = self._resolve_state_path(state_path)
        self._lock_path = self._state_path.parent / f"{self._state_path.name}.lock"
        self._state_lock = threading.RLock()

        # Ephemeral per-process state (consent PINs, single-use auth codes, active tracking)
        self._pending_authorizations: Dict[str, Dict[str, Any]] = {}
        self._auth_codes: Dict[str, Dict[str, Any]] = {}
        self._active_tokens: Dict[str, Dict[str, Any]] = {}

        # Persistent state (signing key, dynamic clients, unexpired revocations, refresh tokens, assertion jtis)
        self._signing_key: bytes = b""
        self._clients: Dict[str, Dict[str, Any]] = {}
        self._revoked_tokens: Dict[str, float] = {}
        self._refresh_tokens: Dict[str, RefreshTokenRecord] = {}
        self._used_assertion_jtis: Dict[str, float] = {}
        self._init_or_load_state()

    @property
    def mfa_manager(self) -> Optional[TOTPManager]:
        return self._mfa_manager

    @staticmethod
    def _resolve_state_path(state_path: Optional[Union[str, Path]]) -> Path:
        if state_path is not None:
            return Path(state_path)
        env_path = os.environ.get("MWS_OAUTH_STATE_FILE", "").strip()
        if env_path:
            return Path(env_path)
        return TUNNEL_OAUTH_STATE_FILE

    @staticmethod
    def _default_client_record() -> Dict[str, Any]:
        """Pre-configured default client strictly permitting RFC 8252 loopback callbacks."""
        return {
            "client_id": "mws-default-client",
            "client_name": "Default MCP Client",
            "redirect_uris": [
                "http://localhost/callback",
                "http://127.0.0.1/callback",
            ],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }

    @contextmanager
    def _locked_state(self) -> Generator[None, None, None]:
        """Acquire in-process RLock and cross-process file lock with symlink/ACL checks."""
        with self._state_lock:
            parent_dir = self._state_path.parent
            if _has_symlink_or_junction_ancestor(parent_dir):
                raise OAuthStateError("OAuth state directory must not be a symlink or junction.")
            if not parent_dir.exists():
                parent_dir.mkdir(parents=True, exist_ok=True)
            try:
                if not self._state_path.exists():
                    secure_directory(parent_dir)
                else:
                    verify_security_descriptor(parent_dir, is_directory=True)
            except WindowsSecurityError as exc:
                raise OAuthStateError(f"Insecure OAuth state directory permissions: {exc}") from exc

            if _has_symlink_or_junction_ancestor(self._lock_path):
                raise OAuthStateError("OAuth lock file must not be a symlink or junction.")

            try:
                with interprocess_file_lock(self._lock_path, timeout=10.0):
                    if _has_symlink_or_junction_ancestor(self._lock_path):
                        raise OAuthStateError("OAuth lock file became a symlink or junction.")
                    secure_file(self._lock_path)
                    yield
            except WindowsSecurityError as exc:
                raise OAuthStateError(f"Insecure OAuth lock file or symlink rejected: {exc}") from exc
            except TimeoutError as exc:
                raise OAuthStateError("Timed out acquiring OAuth state lock.") from exc

    @staticmethod
    def _validate_client_record(cid: object, record: object) -> Optional[Dict[str, Any]]:
        """Validate a persisted client registration record without trusting disk data."""
        if not isinstance(cid, str) or not cid or cid == "mws-default-client":
            return None
        if not isinstance(record, dict) or record.get("client_id") != cid:
            return None

        client_name = record.get("client_name")
        if not isinstance(client_name, str) or not client_name.strip():
            return None

        redirect_uris = record.get("redirect_uris")
        if not isinstance(redirect_uris, list) or not redirect_uris:
            return None
        validated_uris: List[str] = []
        for uri in redirect_uris:
            if not isinstance(uri, str) or not is_valid_redirect_uri(uri):
                return None
            validated_uris.append(uri.strip())

        grant_types = record.get("grant_types", ["authorization_code"])
        response_types = record.get("response_types", ["code"])
        created_at = record.get("created_at", 0.0)

        if (
            not isinstance(grant_types, list)
            or not grant_types
            or not all(isinstance(g, str) and g in SUPPORTED_GRANT_TYPES for g in grant_types)
        ):
            return None
        if (
            not isinstance(response_types, list)
            or not response_types
            or not all(isinstance(r, str) and r in SUPPORTED_RESPONSE_TYPES for r in response_types)
        ):
            return None
        try:
            effective_auth, auth_methods = resolve_client_auth_methods(record)
        except CIMDError:
            return None

        has_jwks = "jwks" in record and record["jwks"] is not None
        has_jwks_uri = "jwks_uri" in record and record["jwks_uri"] is not None
        if has_jwks and has_jwks_uri:
            return None
        validated_jwks_uri: Optional[str] = None
        validated_jwks: Optional[Dict[str, Any]] = None
        if has_jwks_uri:
            if not isinstance(record["jwks_uri"], str):
                return None
            try:
                validate_https_url(record["jwks_uri"], require_non_root_path=False, allow_query=False)
                validated_jwks_uri = record["jwks_uri"]
            except CIMDError:
                return None
        if has_jwks:
            try:
                validated_jwks = validate_jwks_payload(record["jwks"])
            except CIMDError:
                return None
        if effective_auth == "private_key_jwt" and not (validated_jwks_uri or validated_jwks):
            return None

        if isinstance(created_at, bool) or not isinstance(created_at, (int, float)) or not math.isfinite(created_at):
            return None

        validated_rec: Dict[str, Any] = {
            "client_id": cid,
            "client_name": client_name.strip(),
            "redirect_uris": validated_uris,
            "grant_types": list(grant_types),
            "response_types": list(response_types),
            "token_endpoint_auth_method": effective_auth,
            "token_endpoint_auth_methods_supported": auth_methods,
            "created_at": float(created_at),
        }
        if validated_jwks_uri is not None:
            validated_rec["jwks_uri"] = validated_jwks_uri
        if validated_jwks is not None:
            validated_rec["jwks"] = validated_jwks
        return validated_rec

    @staticmethod
    def _validate_refresh_token_record(jti: object, record: object) -> RefreshTokenRecord:
        """Strictly validate a persisted refresh-token metadata record; raise OAuthStateError on corruption."""
        if not isinstance(jti, str) or not jti:
            raise OAuthStateError("Persisted refresh_tokens contains an invalid token identifier.")
        if not isinstance(record, dict):
            raise OAuthStateError(f"Persisted refresh token {jti!r} must be a JSON object.")

        token_hash = record.get("token_hash")
        if not isinstance(token_hash, str) or len(token_hash) != 64:
            raise OAuthStateError(f"Persisted refresh token {jti!r} has invalid token_hash.")
        try:
            int(token_hash, 16)
        except ValueError as exc:
            raise OAuthStateError(f"Persisted refresh token {jti!r} has non-hex token_hash.") from exc

        client_id = record.get("client_id")
        aud = record.get("aud")
        iss = record.get("iss")
        scope = record.get("scope")
        mode = record.get("mode")
        policy = record.get("policy")
        family_id = record.get("family_id")
        status = record.get("status")
        replaced_by = record.get("replaced_by")

        if not isinstance(client_id, str) or not client_id:
            raise OAuthStateError(f"Persisted refresh token {jti!r} has invalid client_id.")
        if not isinstance(aud, str) or not normalize_resource_uri(aud):
            raise OAuthStateError(f"Persisted refresh token {jti!r} has invalid aud.")
        if iss is not None and (not isinstance(iss, str) or not iss):
            raise OAuthStateError(f"Persisted refresh token {jti!r} has invalid iss.")
        if scope not in (SCOPE_READ, SCOPE_WRITE):
            raise OAuthStateError(f"Persisted refresh token {jti!r} has invalid scope.")
        if mode not in ("read_only", "read_write"):
            raise OAuthStateError(f"Persisted refresh token {jti!r} has invalid mode.")
        if policy not in SUPPORTED_REFRESH_POLICIES:
            raise OAuthStateError(f"Persisted refresh token {jti!r} has invalid policy.")
        if not isinstance(family_id, str) or not family_id:
            raise OAuthStateError(f"Persisted refresh token {jti!r} has invalid family_id.")
        if status not in REFRESH_TOKEN_STATUSES:
            raise OAuthStateError(f"Persisted refresh token {jti!r} has invalid status.")
        if replaced_by is not None and (not isinstance(replaced_by, str) or not replaced_by):
            raise OAuthStateError(f"Persisted refresh token {jti!r} has invalid replaced_by.")

        for ts_field in ("issued_at", "expires_at", "max_expires_at"):
            val = record.get(ts_field)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                raise OAuthStateError(f"Persisted refresh token {jti!r} has invalid {ts_field}.")

        last_used_at = record.get("last_used_at")
        if last_used_at is not None and (
            isinstance(last_used_at, bool)
            or not isinstance(last_used_at, (int, float))
            or not math.isfinite(last_used_at)
        ):
            raise OAuthStateError(f"Persisted refresh token {jti!r} has invalid last_used_at.")

        return {
            "token_hash": token_hash,
            "client_id": client_id,
            "aud": aud,
            "iss": iss,
            "scope": scope,
            "mode": mode,
            "policy": policy,
            "family_id": family_id,
            "issued_at": float(record["issued_at"]),
            "expires_at": float(record["expires_at"]),
            "max_expires_at": float(record["max_expires_at"]),
            "last_used_at": float(last_used_at) if last_used_at is not None else None,
            "status": status,
            "replaced_by": replaced_by,
        }

    def _read_and_validate_state_unlocked(
        self,
    ) -> Tuple[bytes, Dict[str, Dict[str, Any]], Dict[str, float], Dict[str, RefreshTokenRecord]]:
        """Read, permission-check, and validate persisted OAuth state via handle-safe open."""
        if _has_symlink_or_junction_ancestor(self._state_path):
            raise OAuthStateError("OAuth state file must not be a symlink or junction.")

        try:
            raw_text = read_secure_text_file(self._state_path)
            data = json.loads(raw_text)
        except FileNotFoundError as exc:
            raise OAuthStateError("OAuth state file is missing; refusing to silently regenerate signing key.") from exc
        except WindowsSecurityError as exc:
            raise OAuthStateError(f"Insecure OAuth state file permissions: {exc}") from exc
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OAuthStateError("Persisted OAuth state file is unreadable or invalid JSON.") from exc

        if not isinstance(data, dict):
            raise OAuthStateError("Persisted OAuth state must be a JSON object.")

        version = data.get("schema_version")
        if isinstance(version, bool) or version != OAUTH_STATE_SCHEMA_VERSION:
            raise OAuthStateError(f"Unsupported OAuth state schema_version: {version!r}")

        key_b64 = data.get("signing_key_b64")
        if not isinstance(key_b64, str) or not key_b64:
            raise OAuthStateError("Persisted OAuth state is missing signing_key_b64.")
        try:
            padded = key_b64 + "=" * (-len(key_b64) % 4)
            signing_key = base64.urlsafe_b64decode(padded.encode("ascii"))
        except Exception as exc:
            raise OAuthStateError("Persisted OAuth signing_key_b64 is malformed.") from exc
        if len(signing_key) != 32:
            raise OAuthStateError("Persisted OAuth signing key has invalid length.")

        raw_revoked = data.get("revoked_tokens", {})
        if not isinstance(raw_revoked, dict):
            raise OAuthStateError("Persisted revoked_tokens must be a JSON object.")
        revoked_tokens: Dict[str, float] = {}
        for jti, exp_val in raw_revoked.items():
            if (
                not isinstance(jti, str)
                or not jti
                or isinstance(exp_val, bool)
                or not isinstance(exp_val, (int, float))
                or not math.isfinite(exp_val)
            ):
                raise OAuthStateError("Persisted revoked_tokens contains malformed entries.")
            revoked_tokens[jti] = float(exp_val)

        raw_clients = data.get("clients", {})
        if not isinstance(raw_clients, dict):
            raise OAuthStateError("Persisted clients must be a JSON object.")
        valid_clients: Dict[str, Dict[str, Any]] = {}
        for cid, record in raw_clients.items():
            validated = self._validate_client_record(cid, record)
            if validated is None:
                logger.warning("Ignoring malformed persisted OAuth client record (client_id=%r).", cid)
                continue
            valid_clients[cid] = validated

        raw_refresh = data.get("refresh_tokens", {})
        if not isinstance(raw_refresh, dict):
            raise OAuthStateError("Persisted refresh_tokens must be a JSON object.")
        refresh_tokens: Dict[str, RefreshTokenRecord] = {}
        for r_jti, r_record in raw_refresh.items():
            refresh_tokens[r_jti] = self._validate_refresh_token_record(r_jti, r_record)

        raw_jtis = data.get("used_client_assertion_jtis", {})
        if not isinstance(raw_jtis, dict):
            raise OAuthStateError("Persisted used_client_assertion_jtis must be a JSON object.")
        used_jtis: Dict[str, float] = {}
        for rk, exp_val in raw_jtis.items():
            if (
                not isinstance(rk, str)
                or not rk
                or isinstance(exp_val, bool)
                or not isinstance(exp_val, (int, float))
                or not math.isfinite(exp_val)
            ):
                raise OAuthStateError("Persisted used_client_assertion_jtis contains malformed entries.")
            used_jtis[rk] = float(exp_val)
        self._used_assertion_jtis = used_jtis

        return signing_key, valid_clients, revoked_tokens, refresh_tokens

    def _build_state_payload(
        self,
        signing_key: bytes,
        clients: Dict[str, Dict[str, Any]],
        revoked_tokens: Dict[str, float],
        refresh_tokens: Optional[Dict[str, RefreshTokenRecord]] = None,
        used_assertion_jtis: Optional[Dict[str, float]] = None,
    ) -> Dict[str, Any]:
        """Build serializable schema_version=1 OAuth state payload."""
        key_b64 = base64.urlsafe_b64encode(signing_key).decode("ascii").rstrip("=")
        persisted_clients = {
            cid: rec for cid, rec in clients.items() if cid != "mws-default-client"
        }
        now = time.time()
        raw_jtis = used_assertion_jtis if used_assertion_jtis is not None else self._used_assertion_jtis
        pruned_jtis = {k: exp_ts for k, exp_ts in raw_jtis.items() if now <= exp_ts}
        return {
            "schema_version": OAUTH_STATE_SCHEMA_VERSION,
            "signing_key_b64": key_b64,
            "clients": persisted_clients,
            "revoked_tokens": revoked_tokens,
            "refresh_tokens": refresh_tokens if refresh_tokens is not None else {},
            "used_client_assertion_jtis": pruned_jtis,
        }

    @staticmethod
    def _prune_refresh_tokens_unlocked(
        refresh_tokens: Dict[str, RefreshTokenRecord],
        now: float,
    ) -> Dict[str, RefreshTokenRecord]:
        """Prune only expired refresh-token records; never evict active or unexpired rotated/revoked entries."""
        pruned: Dict[str, RefreshTokenRecord] = {}
        for jti, rec in refresh_tokens.items():
            if now > rec["expires_at"] or now > rec["max_expires_at"]:
                continue
            pruned[jti] = rec
        return pruned

    def _resolve_client_refresh_policy(self, client_record: Dict[str, Any]) -> str:
        """
        Resolve refresh-token lifecycle policy from explicit server-side configuration.
        Precedence: per-client server config -> trusted client_record field -> provider default.
        Never infers policy from redirect URI domains or untrusted DCR metadata.
        """
        cid = client_record.get("client_id")
        if isinstance(cid, str) and cid in self.client_refresh_policies:
            return self.client_refresh_policies[cid]
        explicit_policy = client_record.get("refresh_policy")
        if isinstance(explicit_policy, str) and explicit_policy in SUPPORTED_REFRESH_POLICIES:
            return explicit_policy
        return self.refresh_policy

    @staticmethod
    def _client_type_label(client_record: Dict[str, Any], client_id: str) -> str:
        """Return non-sensitive client registration type label ('cimd' or 'dcr')."""
        source = client_record.get("client_source")
        if source in ("cimd", "dcr"):
            return str(source)
        return "cimd" if is_cimd_client_id(client_id) else "dcr"

    def _log_offline_access_diagnostic(
        self,
        *,
        stage: str,
        outcome: str,
        client_type: str,
        requested_scopes: List[str],
        offline_access_requested: bool,
        client_allows_refresh: bool,
        refresh_token_issued: Optional[bool],
        refresh_policy: str,
        warning: bool = False,
    ) -> None:
        """Emit structured, non-sensitive OAuth offline_access diagnostics.

        Never logs tokens, authorization codes, client assertions, PINs, or secrets.
        """
        issued_label = "pending" if refresh_token_issued is None else ("true" if refresh_token_issued else "false")
        scopes_label = " ".join(requested_scopes) if requested_scopes else "none"
        log_fn = logger.warning if warning else logger.info
        log_fn(
            "OAuth offline_access diagnostic: stage=%s outcome=%s client_type=%s "
            "requested_scopes=%s offline_access_requested=%s client_allows_refresh=%s "
            "refresh_token_issued=%s refresh_policy=%s",
            stage,
            outcome,
            client_type,
            scopes_label,
            str(offline_access_requested).lower(),
            str(client_allows_refresh).lower(),
            issued_label,
            refresh_policy,
        )

    def _log_refresh_diagnostic(
        self,
        *,
        event: str,
        outcome: str,
        client_type: str,
        refresh_policy: str,
        failure_category: Optional[str] = None,
        warning: bool = False,
    ) -> None:
        """Emit structured, non-sensitive OAuth refresh-token lifecycle diagnostics.

        Never logs tokens, JWT claims, authorization codes, client assertions, PINs,
        secrets, or raw request bodies.
        """
        log_fn = logger.warning if warning else logger.info
        if failure_category:
            log_fn(
                "OAuth refresh diagnostic: event=%s outcome=%s client_type=%s "
                "refresh_policy=%s failure_category=%s",
                event,
                outcome,
                client_type,
                refresh_policy,
                failure_category,
            )
        else:
            log_fn(
                "OAuth refresh diagnostic: event=%s outcome=%s client_type=%s "
                "refresh_policy=%s",
                event,
                outcome,
                client_type,
                refresh_policy,
            )

    def _init_or_load_state(self) -> None:
        """Initialize state file on first run or load and validate existing state."""
        with self._locked_state():
            if _has_symlink_or_junction_ancestor(self._state_path):
                raise OAuthStateError("OAuth state file must not be a symlink or junction.")
            if self._state_path.exists():
                signing_key, valid_clients, revoked_tokens, refresh_tokens = self._read_and_validate_state_unlocked()
                self._signing_key = signing_key
                self._clients = {"mws-default-client": self._default_client_record(), **valid_clients}
                self._revoked_tokens = revoked_tokens
                self._refresh_tokens = refresh_tokens
            else:
                signing_key = secrets.token_bytes(32)
                payload = self._build_state_payload(signing_key, {}, {}, {})
                try:
                    write_secure_json_file(self._state_path, payload)
                except WindowsSecurityError as exc:
                    raise OAuthStateError(f"Failed to persist initial OAuth state: {exc}") from exc
                self._signing_key = signing_key
                self._clients = {"mws-default-client": self._default_client_record()}
                self._revoked_tokens = {}
                self._refresh_tokens = {}

    def _prune_state(self) -> None:
        """Evict expired ephemeral items and enforce capacity bounds on in-memory maps."""
        now = time.time()
        # 1. Prune pending authorizations (TTL ~300s, max 50)
        expired_auths = [k for k, v in self._pending_authorizations.items() if now > v.get("expires_at", 0)]
        for k in expired_auths:
            self._pending_authorizations.pop(k, None)
        while len(self._pending_authorizations) >= 50:
            oldest_k = next(iter(self._pending_authorizations))
            self._pending_authorizations.pop(oldest_k, None)

        # 2. Prune auth codes (TTL ~300s, max 100)
        expired_codes = [k for k, v in self._auth_codes.items() if now > v.get("expires_at", 0)]
        for k in expired_codes:
            self._auth_codes.pop(k, None)
        while len(self._auth_codes) >= 100:
            oldest_k = next(iter(self._auth_codes))
            self._auth_codes.pop(oldest_k, None)

        # 3. Prune active tokens (max 500)
        expired_tokens = [k for k, v in self._active_tokens.items() if now > v.get("exp", 0)]
        for k in expired_tokens:
            self._active_tokens.pop(k, None)
        while len(self._active_tokens) >= 500:
            oldest_k = next(iter(self._active_tokens))
            self._active_tokens.pop(oldest_k, None)

        # 4. Enforce dynamic client cap in memory (counts dynamic clients only; never evicts mws-default-client)
        dynamic_clients = [k for k in self._clients if k != "mws-default-client"]
        while len(dynamic_clients) > self.max_registered_clients:
            oldest_cid = dynamic_clients.pop(0)
            self._clients.pop(oldest_cid, None)

        # 5. Prune expired revocations only (never evict unexpired revocations)
        expired_revoked = [k for k, exp_ts in self._revoked_tokens.items() if now > exp_ts]
        for k in expired_revoked:
            self._revoked_tokens.pop(k, None)

    def set_public_url(self, public_url: str) -> None:
        """Update public URL once discovered by Cloudflare Tunnel."""
        self._public_url = (public_url or "").rstrip("/")

    def is_oauth_path(self, path: str) -> bool:
        """Check if incoming request path belongs to OAuth protocol endpoints."""
        return path in self.OAUTH_PATHS

    def _has_unresolved_resource_with_custom_issuer(self) -> bool:
        """Return True when custom oauth_issuer is configured but canonical public_url is still unresolved."""
        return self._oauth_issuer is not None and not self._public_url

    @staticmethod
    def _resource_unavailable_response() -> JSONResponse:
        """Fail-closed 503 response when custom oauth_issuer is active without a resolved public_url."""
        return JSONResponse(
            {
                "error": "temporarily_unavailable",
                "error_description": "OAuth server is waiting for canonical MCP resource URL configuration.",
            },
            status_code=503,
            headers={"Access-Control-Allow-Origin": "*"},
        )

    def _get_resource_base_url(self, request: Request) -> str:
        """
        Resolve the canonical external base URL for the MCP resource server.

        Trust model:
        - When `public_url` is configured (or discovered), it is used directly and
          incoming `Host` / `X-Forwarded-Proto` headers are ignored.
        - When `oauth_issuer` is configured and `public_url` is unset, fail closed
          instead of inferring resource identity from request headers.
        - When `oauth_issuer` and `public_url` are both unset (single-domain fallback),
          `Host` and `X-Forwarded-Proto` are used; such deployments must run behind a
          trusted reverse proxy or tunnel that validates and overwrites those headers.
        """
        if self._public_url:
            return self._public_url
        if self._oauth_issuer is not None:
            raise RuntimeError("Canonical MCP resource URL is not configured while custom oauth_issuer is active.")
        host = request.headers.get("host") or "127.0.0.1"
        scheme = "https" if request.headers.get("x-forwarded-proto") == "https" else "http"
        return f"{scheme}://{host}"

    def _get_base_url(self, request: Request) -> str:
        """Backward-compatible alias for _get_resource_base_url."""
        return self._get_resource_base_url(request)

    def _get_issuer(self, request: Request) -> str:
        """
        Return the canonical OAuth Authorization Server issuer URL.
        Never reads request headers when `oauth_issuer` is configured.
        """
        if self._oauth_issuer is not None:
            return self._oauth_issuer
        return self._get_resource_base_url(request)

    def _get_canonical_resource(self, request: Request) -> str:
        """Return the canonical RFC 8707 / RFC 9728 MCP resource URI for this server."""
        return f"{self._get_resource_base_url(request)}/mcp"

    def _is_issuer_match(self, token_iss: object, expected_issuer: str) -> bool:
        """
        Validate a token's `iss` claim against `expected_issuer`.
        Legacy tokens without `iss` are accepted only in default single-domain mode.
        """
        if self._oauth_issuer is not None:
            return isinstance(token_iss, str) and token_iss == expected_issuer
        if token_iss is None:
            return True
        return isinstance(token_iss, str) and token_iss == expected_issuer

    def _is_refresh_issuer_match(self, jwt_iss: object, rec_iss: object, expected_issuer: str) -> bool:
        """
        Validate both the refresh JWT `iss` claim and persisted `refresh_tokens[jti].iss`
        against `expected_issuer`.
        """
        if self._oauth_issuer is not None:
            return (
                isinstance(jwt_iss, str)
                and isinstance(rec_iss, str)
                and jwt_iss == expected_issuer
                and rec_iss == expected_issuer
            )
        if rec_iss is not None:
            return isinstance(rec_iss, str) and rec_iss == expected_issuer and jwt_iss == rec_iss
        return jwt_iss is None

    def _mint_token(self, payload: Dict[str, Any]) -> str:
        """Mint a cryptographically signed HMAC-SHA256 Bearer access token."""
        payload_bytes = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).rstrip(b"=")
        sig = hmac.new(self._signing_key, payload_bytes, hashlib.sha256).digest()
        sig_str = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
        return f"{payload_bytes.decode('ascii')}.{sig_str}"

    def _verify_token(
        self,
        token: str,
        expected_resource: Optional[str] = None,
        expected_issuer: Optional[str] = None,
    ) -> Tuple[bool, Optional[Dict[str, Any]], Optional[str]]:
        """
        Verify signed HMAC-SHA256 Bearer access token, including RFC 8707 audience binding.
        Rejects refresh tokens so they cannot be used as Bearer access tokens.
        Returns (is_valid, payload, error_description).
        """
        if not token or "." not in token:
            return False, None, "Malformed token structure"
        parts = token.split(".")
        if len(parts) != 2:
            return False, None, "Malformed token parts"
        payload_part, sig_part = parts[0], parts[1]

        # Constant-time signature verification
        expected_sig = hmac.new(self._signing_key, payload_part.encode("ascii"), hashlib.sha256).digest()
        expected_sig_str = base64.urlsafe_b64encode(expected_sig).decode("ascii").rstrip("=")
        if not secrets.compare_digest(sig_part, expected_sig_str):
            return False, None, "Invalid token signature"

        # Decode payload
        try:
            padded_payload = payload_part + "=" * (-len(payload_part) % 4)
            payload = json.loads(base64.urlsafe_b64decode(padded_payload).decode("utf-8"))
        except Exception:
            return False, None, "Invalid token payload encoding"

        if not isinstance(payload, dict):
            return False, None, "Invalid token payload encoding"

        if payload.get("typ") == "refresh":
            return False, None, "Refresh token cannot be used as an access token"

        jti = payload.get("jti")
        if not jti or not isinstance(jti, str):
            return False, None, "Token has been revoked"

        exp = payload.get("exp", 0)
        if time.time() > exp:
            return False, None, "Token has expired"

        aud = payload.get("aud")
        if not aud or not isinstance(aud, str):
            return False, None, "Token missing audience (aud) claim"
        if expected_resource is not None:
            norm_aud = normalize_resource_uri(aud)
            norm_expected = normalize_resource_uri(expected_resource)
            if not norm_aud or not norm_expected or norm_aud != norm_expected:
                return False, None, "Token audience does not match this resource"

        if expected_issuer is not None and not self._is_issuer_match(payload.get("iss"), expected_issuer):
            return False, None, "Token issuer does not match this authorization server"

        # Cross-process revocation visibility: reload persisted revocation state under
        # the interprocess lock after fast-fail checks so revocations from other processes
        # are observed immediately without a stale in-memory cache.
        with self._locked_state():
            disk_key, _, disk_revoked, _ = self._read_and_validate_state_unlocked()
            if not secrets.compare_digest(disk_key, self._signing_key):
                raise OAuthStateError("Persisted OAuth signing key changed unexpectedly.")
            self._revoked_tokens = disk_revoked
            if jti in disk_revoked:
                return False, None, "Token has been revoked"

        return True, payload, None

    def _verify_refresh_token_crypto(
        self,
        token: str,
        expected_issuer: Optional[str] = None,
    ) -> Tuple[bool, Optional[Dict[str, Any]], Optional[str]]:
        """
        Cryptographically verify a refresh token's signature, structure, type, and core claims.
        Does NOT consult the revocation registry so the refresh handler can inspect
        rotated/family status under _locked_state().
        """
        if not token or not isinstance(token, str) or "." not in token:
            return False, None, "Malformed refresh token"
        parts = token.split(".")
        if len(parts) != 2:
            return False, None, "Malformed refresh token"
        payload_part, sig_part = parts[0], parts[1]

        expected_sig = hmac.new(self._signing_key, payload_part.encode("ascii"), hashlib.sha256).digest()
        expected_sig_str = base64.urlsafe_b64encode(expected_sig).decode("ascii").rstrip("=")
        if not secrets.compare_digest(sig_part, expected_sig_str):
            return False, None, "Invalid refresh token signature"

        try:
            padded_payload = payload_part + "=" * (-len(payload_part) % 4)
            payload = json.loads(base64.urlsafe_b64decode(padded_payload).decode("utf-8"))
        except Exception:
            return False, None, "Invalid refresh token payload"

        if not isinstance(payload, dict) or payload.get("typ") != "refresh":
            return False, None, "Token is not a refresh token"

        for key in ("jti", "sub", "aud", "family_id"):
            val = payload.get(key)
            if not isinstance(val, str) or not val:
                return False, None, f"Refresh token missing {key}"

        for num_key in ("iat", "exp"):
            val = payload.get(num_key)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                return False, None, f"Refresh token missing {num_key}"

        if expected_issuer is not None and not self._is_issuer_match(payload.get("iss"), expected_issuer):
            return False, None, "Refresh token issuer does not match this authorization server"

        return True, payload, None

    # ---------------------------------------------------------------------------
    # OAuth Protocol Endpoint Handlers
    # ---------------------------------------------------------------------------

    async def handle_oauth_request(self, request: Request) -> Response:
        """Dispatch incoming request to appropriate OAuth endpoint handler."""
        if request.method == "OPTIONS":
            return Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers": "Content-Type, Authorization",
                },
            )

        if self._has_unresolved_resource_with_custom_issuer():
            return self._resource_unavailable_response()

        path = request.url.path
        if path == "/.well-known/oauth-authorization-server":
            return self._handle_discovery_server(request)
        elif path in (
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/mcp",
        ):
            return self._handle_discovery_resource(request)
        elif path == "/oauth/register":
            return await self._handle_register(request)
        elif path == "/oauth/authorize":
            return await self._handle_authorize(request)
        elif path == "/oauth/approve":
            return await self._handle_approve(request)
        elif path == "/oauth/token":
            return await self._handle_token(request)
        elif path == "/oauth/revoke":
            return await self._handle_revoke(request)
        return JSONResponse({"error": "not_found"}, status_code=404)

    def _handle_discovery_server(self, request: Request) -> JSONResponse:
        """RFC 8414 Authorization Server Metadata endpoint."""
        issuer = self._get_issuer(request)
        metadata = {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/oauth/authorize",
            "token_endpoint": f"{issuer}/oauth/token",
            "registration_endpoint": f"{issuer}/oauth/register",
            "revocation_endpoint": f"{issuer}/oauth/revoke",
            "response_types_supported": ["code"],
            "response_modes_supported": ["query"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
            "token_endpoint_auth_signing_alg_values_supported": list(ALLOWED_ASSERTION_ALGS),
            "client_id_metadata_document_supported": True,
            "scopes_supported": [SCOPE_READ, SCOPE_WRITE, SCOPE_OFFLINE_ACCESS],
            "authorization_response_iss_parameter_supported": True,
        }
        return JSONResponse(metadata, headers={"Access-Control-Allow-Origin": "*"})

    def _handle_discovery_resource(self, request: Request) -> JSONResponse:
        """RFC 9728 Protected Resource Metadata endpoint."""
        resource_url = self._get_canonical_resource(request)
        issuer = self._get_issuer(request)
        metadata = {
            "resource": resource_url,
            "authorization_servers": [issuer],
            "scopes_supported": [SCOPE_READ, SCOPE_WRITE],
            "bearer_methods_supported": ["header"],
        }
        return JSONResponse(metadata, headers={"Access-Control-Allow-Origin": "*"})

    async def _handle_register(self, request: Request) -> Response:
        """
        RFC 7591 Dynamic Client Registration endpoint.
        Issues generated client_id bound to approved redirect_uris.
        """
        if request.method != "POST":
            return JSONResponse({"error": "invalid_request", "error_description": "POST required"}, status_code=405)

        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid_request", "error_description": "Valid JSON body required"}, status_code=400)

        redirect_uris = body.get("redirect_uris")
        if not redirect_uris or not isinstance(redirect_uris, list):
            return JSONResponse(
                {"error": "invalid_client_metadata", "error_description": "redirect_uris list is required"},
                status_code=400,
            )

        validated_uris = []
        for uri in redirect_uris:
            if not is_valid_redirect_uri(uri):
                return JSONResponse(
                    {
                        "error": "invalid_redirect_uri",
                        "error_description": f"Invalid redirect_uri: '{uri}'. Must be https:// or http:// loopback.",
                    },
                    status_code=400,
                )
            validated_uris.append(uri.strip())

        client_name = str(body.get("client_name") or "Registered MCP Client").strip()
        grant_types = body.get("grant_types", ["authorization_code"])
        response_types = body.get("response_types", ["code"])

        if (
            not isinstance(grant_types, list)
            or not grant_types
            or not all(isinstance(g, str) and g in SUPPORTED_GRANT_TYPES for g in grant_types)
            or "authorization_code" not in grant_types
        ):
            return JSONResponse(
                {
                    "error": "invalid_client_metadata",
                    "error_description": "grant_types must include 'authorization_code' and only supported grant types.",
                },
                status_code=400,
            )
        if (
            not isinstance(response_types, list)
            or not response_types
            or not all(isinstance(r, str) and r in SUPPORTED_RESPONSE_TYPES for r in response_types)
        ):
            return JSONResponse(
                {"error": "invalid_client_metadata", "error_description": "Unsupported or invalid response_types."},
                status_code=400,
            )

        try:
            effective_auth, auth_methods = resolve_client_auth_methods(body)
        except CIMDError as exc:
            return JSONResponse(
                {"error": "invalid_client_metadata", "error_description": str(exc)},
                status_code=400,
            )

        has_jwks = "jwks" in body and body["jwks"] is not None
        has_jwks_uri = "jwks_uri" in body and body["jwks_uri"] is not None
        if has_jwks and has_jwks_uri:
            return JSONResponse(
                {"error": "invalid_client_metadata", "error_description": "Cannot supply both 'jwks' and 'jwks_uri'."},
                status_code=400,
            )
        validated_jwks_uri: Optional[str] = None
        validated_jwks: Optional[Dict[str, Any]] = None
        if has_jwks_uri:
            if not isinstance(body["jwks_uri"], str):
                return JSONResponse(
                    {"error": "invalid_client_metadata", "error_description": "'jwks_uri' must be a string."},
                    status_code=400,
                )
            try:
                validate_https_url(body["jwks_uri"], require_non_root_path=False, allow_query=False)
                validated_jwks_uri = body["jwks_uri"]
            except CIMDError as exc:
                return JSONResponse(
                    {"error": "invalid_client_metadata", "error_description": str(exc)},
                    status_code=400,
                )
        if has_jwks:
            try:
                validated_jwks = validate_jwks_payload(body["jwks"])
            except CIMDError as exc:
                return JSONResponse(
                    {"error": "invalid_client_metadata", "error_description": str(exc)},
                    status_code=400,
                )
        if effective_auth == "private_key_jwt" and not (validated_jwks_uri or validated_jwks):
            return JSONResponse(
                {
                    "error": "invalid_client_metadata",
                    "error_description": "private_key_jwt requires 'jwks_uri' or 'jwks'.",
                },
                status_code=400,
            )

        client_id = f"mws_client_{secrets.token_hex(8)}"

        client_record: Dict[str, Any] = {
            "client_id": client_id,
            "client_name": client_name,
            "redirect_uris": validated_uris,
            "grant_types": list(grant_types),
            "response_types": list(response_types),
            "token_endpoint_auth_method": effective_auth,
            "token_endpoint_auth_methods_supported": auth_methods,
            "created_at": time.time(),
        }
        if validated_jwks_uri is not None:
            client_record["jwks_uri"] = validated_jwks_uri
        if validated_jwks is not None:
            client_record["jwks"] = validated_jwks

        with self._locked_state():
            disk_key, disk_clients, disk_revoked, disk_refresh = self._read_and_validate_state_unlocked()
            if not secrets.compare_digest(disk_key, self._signing_key):
                raise OAuthStateError("Persisted OAuth signing key changed unexpectedly.")
            now = time.time()
            pruned_revoked = {k: exp_ts for k, exp_ts in disk_revoked.items() if now <= exp_ts}
            pruned_refresh = self._prune_refresh_tokens_unlocked(disk_refresh, now)
            while len(disk_clients) >= self.max_registered_clients:
                oldest_k = next(iter(disk_clients))
                disk_clients.pop(oldest_k, None)
            disk_clients[client_id] = client_record

            payload = self._build_state_payload(disk_key, disk_clients, pruned_revoked, pruned_refresh)
            try:
                write_secure_json_file(self._state_path, payload)
            except WindowsSecurityError as exc:
                raise OAuthStateError(f"Failed to persist registered OAuth client: {exc}") from exc

            self._clients = {"mws-default-client": self._default_client_record(), **disk_clients}
            self._revoked_tokens = pruned_revoked
            self._refresh_tokens = pruned_refresh
            self._prune_state()

        return JSONResponse(client_record, status_code=201, headers={"Access-Control-Allow-Origin": "*"})

    async def _resolve_client(self, client_id: Any, *, force_cimd_refresh: bool = False) -> Optional[Dict[str, Any]]:
        """
        Resolve a client record from either CIMD (HTTPS metadata document, never persisted to DCR)
        or the local/persisted DCR + default client registry.
        """
        if not client_id or not isinstance(client_id, str):
            return None
        if is_cimd_client_id(client_id):
            return await self._cimd_resolver.resolve_client(client_id, force_refresh=force_cimd_refresh)
        client = self._clients.get(client_id)
        if client is None:
            with self._locked_state():
                _, disk_clients, _, _ = self._read_and_validate_state_unlocked()
                self._clients = {"mws-default-client": self._default_client_record(), **disk_clients}
                client = self._clients.get(client_id)
        return client

    async def _authenticate_token_client(
        self,
        request: Request,
        body: Any,
        client_record: Dict[str, Any],
    ) -> Optional[JSONResponse]:
        """
        Authenticate the client at /oauth/token according to its resolved auth method.
        Enforces RFC 7523 private_key_jwt with atomic cross-process jti replay prevention
        and never silently downgrades a private_key_jwt client to 'none'.
        """
        auth_method = client_record.get("token_endpoint_auth_method", "none")
        if auth_method == "none":
            if (
                "client_assertion" in body
                or "client_assertion_type" in body
                or "client_secret" in body
                or request.headers.get("authorization") is not None
            ):
                return self._token_error(
                    "invalid_client",
                    "Client registered with 'none' authentication must not submit client credentials.",
                    status_code=401,
                )
            return None
        if auth_method != "private_key_jwt":
            return self._token_error("invalid_client", "Unsupported client authentication method.", status_code=401)

        if request.headers.get("authorization") is not None or "client_secret" in body:
            return self._token_error(
                "invalid_client",
                "Multiple client authentication methods are not permitted; use private_key_jwt only.",
                status_code=401,
            )

        assertion_type = body.get("client_assertion_type")
        assertion = body.get("client_assertion")
        if assertion_type != CLIENT_ASSERTION_TYPE_JWT_BEARER or not isinstance(assertion, str) or not assertion:
            return self._token_error(
                "invalid_client",
                "private_key_jwt client_assertion is required.",
                status_code=401,
            )

        if "jwks" in client_record and isinstance(client_record["jwks"], dict):
            jwks = client_record["jwks"]
        elif "jwks_uri" in client_record and isinstance(client_record["jwks_uri"], str):
            try:
                jwks = await self._cimd_resolver.resolve_jwks(client_record["jwks_uri"])
            except CIMDError as exc:
                return self._token_error("invalid_client", f"Failed to retrieve client JWKS: {exc}", status_code=401)
        else:
            return self._token_error("invalid_client", "Client lacks JWKS configuration for private_key_jwt.", status_code=401)

        token_endpoint_url = f"{self._get_issuer(request)}/oauth/token"
        try:
            replay_key, exp_ts = verify_client_assertion(
                assertion,
                client_id=client_record["client_id"],
                token_endpoint_url=token_endpoint_url,
                jwks=jwks,
            )
        except CIMDError as exc:
            return self._token_error("invalid_client", str(exc), status_code=401)

        with self._locked_state():
            disk_key, disk_clients, disk_revoked, disk_refresh = self._read_and_validate_state_unlocked()
            if not secrets.compare_digest(disk_key, self._signing_key):
                raise OAuthStateError("Persisted OAuth signing key changed unexpectedly.")
            now = time.time()
            pruned_jtis = {k: ts for k, ts in self._used_assertion_jtis.items() if now <= ts}
            if replay_key in pruned_jtis:
                return self._token_error("invalid_client", "client_assertion jti has already been used.", status_code=401)
            if len(pruned_jtis) >= self.max_client_assertion_jtis:
                return self._token_error(
                    "temporarily_unavailable",
                    "Client assertion replay store is at capacity.",
                    status_code=503,
                )
            pruned_jtis[replay_key] = exp_ts
            pruned_revoked = {k: ts for k, ts in disk_revoked.items() if now <= ts}
            pruned_refresh = self._prune_refresh_tokens_unlocked(disk_refresh, now)
            payload = self._build_state_payload(
                disk_key,
                disk_clients,
                pruned_revoked,
                pruned_refresh,
                used_assertion_jtis=pruned_jtis,
            )
            try:
                write_secure_json_file(self._state_path, payload)
            except WindowsSecurityError as exc:
                raise OAuthStateError(f"Failed to persist client assertion jti: {exc}") from exc
            self._used_assertion_jtis = pruned_jtis

        return None

    async def _handle_authorize(self, request: Request) -> Response:
        """
        RFC 7636 Authorization Endpoint with mandatory S256 PKCE.
        Supports DCR clients and HTTPS CIMD URLs.
        Renders HTML consent page and prints Operator Approval PIN to terminal.
        """
        qp = request.query_params
        response_type = qp.get("response_type")
        client_id = qp.get("client_id")
        redirect_uri = qp.get("redirect_uri")
        code_challenge = qp.get("code_challenge")
        code_challenge_method = qp.get("code_challenge_method")
        scope = qp.get("scope", SCOPE_READ)
        state = qp.get("state")

        # RFC 9700 Security BCP: If client_id resolution fails or client_id is unknown, NEVER redirect
        try:
            client = await self._resolve_client(client_id)
        except CIMDError as exc:
            safe_client_id = html.escape(client_id or "")
            safe_err = html.escape(str(exc))
            return HTMLResponse(
                f"<h2>400 Bad Request: Invalid CIMD client_id</h2><p>Client '{safe_client_id}' failed metadata verification: {safe_err}</p>",
                status_code=400,
            )

        if not client_id or client is None:
            safe_client_id = html.escape(client_id or "")
            return HTMLResponse(
                f"<h2>400 Bad Request: Invalid client_id</h2><p>Client '{safe_client_id}' is not registered.</p>",
                status_code=400,
            )

        client_name = client.get("client_name", client_id)
        client_source = client.get("client_source", "dcr")
        client_domain = client.get("client_domain", "")

        if not redirect_uri or not is_valid_redirect_uri(redirect_uri):
            return HTMLResponse(
                "<h2>400 Bad Request: Invalid redirect_uri</h2><p>The redirect URI is invalid or malformed.</p>",
                status_code=400,
            )

        # Exact matching against registered redirect URIs (loopback port expansion only for non-CIMD)
        is_registered_uri = False
        parsed_req_uri = urllib.parse.urlsplit(redirect_uri)

        # RFC 8252 §7.3 loopback port allowance for native desktop clients on mws-default-client
        if client_id == "mws-default-client" and is_loopback_uri(redirect_uri):
            is_registered_uri = True
        elif client_source == "cimd":
            is_registered_uri = redirect_uri in client.get("redirect_uris", [])
        else:
            for reg_uri in client.get("redirect_uris", []):
                if reg_uri == redirect_uri:
                    is_registered_uri = True
                    break
                # RFC 8252 loopback port allowance for registered loopback clients
                parsed_reg = urllib.parse.urlsplit(reg_uri)
                if (
                    parsed_reg.scheme == parsed_req_uri.scheme == "http"
                    and (parsed_reg.hostname or "").lower() == (parsed_req_uri.hostname or "").lower() in ("127.0.0.1", "localhost", "::1")
                    and parsed_reg.path == parsed_req_uri.path
                ):
                    is_registered_uri = True
                    break

        if not is_registered_uri:
            return HTMLResponse(
                "<h2>400 Bad Request: Unregistered redirect_uri</h2><p>URI is not registered for this client.</p>",
                status_code=400,
            )

        issuer = self._get_issuer(request)
        canonical_resource = self._get_canonical_resource(request)

        # Enforce registered grant_types eligibility (RFC 6749 §4.1)
        if "authorization_code" not in client.get("grant_types", []):
            params = {
                "error": "unauthorized_client",
                "error_description": "Client is not registered for authorization_code grant.",
                "iss": issuer,
            }
            if state:
                params["state"] = state
            return RedirectResponse(build_redirect_url(redirect_uri, params), status_code=302)

        # Validate response_type
        if response_type != "code":
            params = {
                "error": "unsupported_response_type",
                "error_description": "Only response_type=code is supported",
                "iss": issuer,
            }
            if state:
                params["state"] = state
            return RedirectResponse(build_redirect_url(redirect_uri, params), status_code=302)

        # Validate mandatory S256 PKCE
        if not code_challenge or code_challenge_method != "S256":
            params = {
                "error": "invalid_request",
                "error_description": "Mandatory PKCE with code_challenge_method=S256 required",
                "iss": issuer,
            }
            if state:
                params["state"] = state
            return RedirectResponse(build_redirect_url(redirect_uri, params), status_code=302)

        # Validate RFC 8707 resource parameter if supplied.
        # Intentional backward compatibility: legacy clients that omit `resource`
        # bind to the canonical MCP resource for this server.
        if "resource" in qp:
            resource_values = qp.getlist("resource")
            norm_canonical = normalize_resource_uri(canonical_resource)
            if not resource_values or any(normalize_resource_uri(r) != norm_canonical for r in resource_values):
                params = {
                    "error": "invalid_target",
                    "error_description": "The requested resource does not match this MCP server.",
                    "iss": issuer,
                }
                if state:
                    params["state"] = state
                return RedirectResponse(build_redirect_url(redirect_uri, params), status_code=302)
        bound_resource = canonical_resource

        # Scope ceiling check: validate requested scopes and separate resource scopes from offline_access
        raw_scope = qp.get("scope")
        if raw_scope is None:
            scope_tokens = [SCOPE_READ]
        else:
            scope_tokens = [s for s in raw_scope.split() if s]
            if (
                not scope_tokens
                or any(s not in VALID_SCOPES for s in scope_tokens)
                or not any(s in RESOURCE_SCOPES for s in scope_tokens)
            ):
                params = {
                    "error": "invalid_scope",
                    "error_description": "Requested scope is invalid or missing a resource scope.",
                    "iss": issuer,
                }
                if state:
                    params["state"] = state
                return RedirectResponse(build_redirect_url(redirect_uri, params), status_code=302)

        requested_scope = (
            SCOPE_WRITE
            if any(s.lower() in (SCOPE_WRITE, "write", "read_write") for s in scope_tokens)
            else SCOPE_READ
        )
        offline_access_requested = SCOPE_OFFLINE_ACCESS in scope_tokens
        client_allows_refresh = "refresh_token" in client.get("grant_types", [])
        client_type = self._client_type_label(client, client_id)
        selected_refresh_policy = self._resolve_client_refresh_policy(client)

        if offline_access_requested and not client_allows_refresh:
            self._log_offline_access_diagnostic(
                stage="authorize",
                outcome="rejected_ineligible_offline_access",
                client_type=client_type,
                requested_scopes=scope_tokens,
                offline_access_requested=True,
                client_allows_refresh=False,
                refresh_token_issued=False,
                refresh_policy=selected_refresh_policy,
                warning=True,
            )
            params = {
                "error": "invalid_scope",
                "error_description": "offline_access requires the client to permit grant_type=refresh_token.",
                "iss": issuer,
            }
            if state:
                params["state"] = state
            return RedirectResponse(build_redirect_url(redirect_uri, params), status_code=302)

        effective_mode = "read_write" if (self.permission_mode == "read_write" and requested_scope == SCOPE_WRITE) else "read_only"
        display_scope = f"{requested_scope} {SCOPE_OFFLINE_ACCESS}" if offline_access_requested else requested_scope

        # Fail-closed MFA readiness check for non-pin_only policies before creating any transaction
        if self.mfa_policy != MFA_POLICY_PIN_ONLY:
            safe_policy = _safe_oauth_policy_label(self.mfa_policy)
            if self._mfa_manager is None:
                logger.error("OAuth authorization blocked: MFA manager is unavailable for policy '%s'.", safe_policy)
                return HTMLResponse(
                    "<h2>503 Service Unavailable: MFA Not Ready</h2>"
                    "<p>Operator multi-factor authentication is currently unavailable. "
                    "Check local MWS configuration and try again.</p>",
                    status_code=503,
                )
            try:
                self._mfa_manager.validate_policy_readiness(self.mfa_policy)
            except MFAError as exc:
                logger.warning(
                    "OAuth authorization blocked by MFA readiness check (policy=%s, error=%s).",
                    safe_policy,
                    type(exc).__name__,
                )
                return HTMLResponse(
                    "<h2>503 Service Unavailable: MFA Not Ready</h2>"
                    "<p>Operator multi-factor authentication is not enrolled or its state is unavailable. "
                    "Check your local MWS terminal and try again.</p>",
                    status_code=503,
                )

        # Generate high-entropy transaction ID, CSRF token, and conditional Host-Owner Approval PIN
        tx_id = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        pin: Optional[str] = (
            None
            if self.mfa_policy == MFA_POLICY_TOTP_REQUIRED
            else "".join(secrets.choice("0123456789") for _ in range(6))
        )
        dest_host = parsed_req_uri.netloc or redirect_uri

        self._prune_state()
        self._pending_authorizations[tx_id] = {
            "tx_id": tx_id,
            "csrf_token": csrf_token,
            "pin": pin,
            "mfa_policy": self.mfa_policy,
            "client_id": client_id,
            "client_name": client_name,
            "redirect_uri": redirect_uri,
            "dest_host": dest_host,
            "scope": requested_scope,
            "offline_access": offline_access_requested,
            "effective_mode": effective_mode,
            "resource": bound_resource,
            "issuer": issuer,
            "code_challenge": code_challenge,
            "state": state,
            "attempts": 0,
            "expires_at": time.time() + self.auth_code_ttl_seconds,
        }

        self._log_offline_access_diagnostic(
            stage="authorize",
            outcome="consent_page_rendered",
            client_type=client_type,
            requested_scopes=scope_tokens,
            offline_access_requested=offline_access_requested,
            client_allows_refresh=client_allows_refresh,
            refresh_token_issued=None,
            refresh_policy=selected_refresh_policy,
        )

        # Prominently print authorization details and conditional Host-Owner PIN to operator terminal
        print("\n" + "=" * 64)
        print(" 🔐  MWS REMOTE TUNNEL: OAUTH AUTHORIZATION REQUEST")
        print("=" * 64)
        if client_source == "cimd" and client_domain:
            print(f" • Client Domain: {client_domain} (Metadata URL — unverified display name: {client_name})")
        print(f" • Client ID:     {client_id}")
        print(f" • Client Name:   {client_name}")
        print(f" • Target Host:   {dest_host}")
        print(f" • Requested:     {display_scope} (Effective Mode: {effective_mode.upper()})")
        print(f" • Redirect URI:  {redirect_uri}")
        if self.mfa_policy == MFA_POLICY_TOTP_REQUIRED:
            print(" 🔐 MFA Policy:    Authenticator (TOTP) or recovery code required (no terminal PIN)")
        elif self.mfa_policy == MFA_POLICY_PIN_OR_TOTP:
            print(f" 👉 Operator Approval PIN: [ {pin} ]")
            print("    (Enter this 6-digit PIN or your authenticator/recovery code in your browser to approve)")
        elif self.mfa_policy == MFA_POLICY_PIN_AND_TOTP:
            print(f" 👉 Operator Approval PIN: [ {pin} ]")
            print("    (Dual-control active: enter BOTH this 6-digit PIN and your authenticator/recovery code)")
        else:
            print(f" 👉 Operator Approval PIN: [ {pin} ]")
            print("    (Enter this 6-digit PIN in your browser to approve connection)")
        print("=" * 64 + "\n", flush=True)

        # Render HTML Consent Page
        safe_client_name = html.escape(client_name)
        safe_client_id = html.escape(client_id)
        safe_client_domain = html.escape(client_domain)
        safe_domain_row = (
            f"<div><strong>Metadata Domain (ASCII):</strong> <span class=\"target-host\">{safe_client_domain}</span></div>\n            "
            if client_source == "cimd" and safe_client_domain
            else ""
        )
        safe_dest_host = html.escape(dest_host)
        safe_requested_scope = html.escape(display_scope)
        safe_effective_mode = html.escape(effective_mode)
        safe_redirect_uri = html.escape(redirect_uri)
        safe_tx_id = html.escape(tx_id)
        safe_csrf_token = html.escape(csrf_token)

        if self.mfa_policy == MFA_POLICY_TOTP_REQUIRED:
            auth_inputs_html = """<div class="pin-box">
                <p><strong>Authenticator Approval Required:</strong> Verification with your authenticator app (TOTP) or recovery code is required to approve this connection.</p>
                <label for="mfa_code">Enter 6-digit TOTP or 8-character Recovery Code:</label>
                <input type="text" id="mfa_code" name="mfa_code" maxlength="64" required autofocus placeholder="123456 or XXXX-XXXX" autocomplete="off">
            </div>"""
        elif self.mfa_policy == MFA_POLICY_PIN_OR_TOTP:
            auth_inputs_html = """<div class="pin-box">
                <label for="operator_pin">Enter 6-digit Operator PIN from your MWS terminal:</label>
                <input type="text" id="operator_pin" name="operator_pin" maxlength="6" pattern="[0-9]{6}" autofocus placeholder="123456" autocomplete="off">
                <label for="mfa_code" style="margin-top: 12px;">Or enter 6-digit TOTP / 8-character Recovery Code:</label>
                <input type="text" id="mfa_code" name="mfa_code" maxlength="64" placeholder="123456 or XXXX-XXXX" autocomplete="off">
                <p>Alternative approval policy: either the terminal PIN or authenticator (TOTP / recovery code) approval will be accepted.</p>
            </div>"""
        elif self.mfa_policy == MFA_POLICY_PIN_AND_TOTP:
            auth_inputs_html = """<div class="pin-box">
                <label for="operator_pin">Enter 6-digit Operator PIN from your MWS terminal:</label>
                <input type="text" id="operator_pin" name="operator_pin" maxlength="6" pattern="[0-9]{6}" required autofocus placeholder="123456" autocomplete="off">
                <label for="mfa_code" style="margin-top: 12px;">Enter 6-digit TOTP or 8-character Recovery Code:</label>
                <input type="text" id="mfa_code" name="mfa_code" maxlength="64" required placeholder="123456 or XXXX-XXXX" autocomplete="off">
                <p>Dual-control policy: both your 6-digit terminal PIN and authenticator (TOTP / recovery code) approval are required.</p>
            </div>"""
        else:
            auth_inputs_html = """<div class="pin-box">
                <label for="operator_pin">Enter 6-digit Operator PIN from your MWS terminal:</label>
                <input type="text" id="operator_pin" name="operator_pin" maxlength="6" pattern="[0-9]{6}" required autofocus placeholder="123456" autocomplete="off">
            </div>"""

        html_body = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Authorize MCP Client — MWS</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #0f172a; color: #f8fafc; display: flex; align-items: center; justify-content: center; min-height: 100vh; margin: 0; }}
        .card {{ background: #1e293b; border-radius: 12px; box-shadow: 0 10px 25px rgba(0,0,0,0.5); padding: 32px; width: 100%; max-width: 480px; border: 1px solid #334155; }}
        h1 {{ font-size: 22px; margin-top: 0; color: #38bdf8; }}
        .badge {{ display: inline-block; padding: 4px 10px; border-radius: 9999px; font-size: 12px; font-weight: 600; background: #0369a1; color: #e0f2fe; margin-bottom: 16px; }}
        .badge.read_write {{ background: #b45309; color: #fef3c7; }}
        p {{ font-size: 14px; line-height: 1.5; color: #94a3b8; }}
        .info {{ background: #0f172a; border-radius: 8px; padding: 12px 16px; margin: 16px 0; border: 1px solid #334155; font-size: 13px; }}
        .info div {{ margin-bottom: 6px; }}
        .info strong {{ color: #cbd5e1; }}
        .target-host {{ color: #38bdf8; font-weight: 600; }}
        .pin-box {{ margin: 20px 0; }}
        .pin-box label {{ display: block; font-size: 13px; font-weight: 600; color: #38bdf8; margin-bottom: 8px; }}
        .pin-box input {{ width: 100%; box-sizing: border-box; padding: 12px; font-size: 20px; letter-spacing: 4px; text-align: center; border-radius: 6px; border: 2px solid #38bdf8; background: #0f172a; color: #fff; }}
        .actions {{ display: flex; gap: 12px; margin-top: 24px; }}
        button {{ flex: 1; padding: 12px; border-radius: 6px; font-size: 14px; font-weight: 600; cursor: pointer; border: none; }}
        .btn-approve {{ background: #0284c7; color: white; }}
        .btn-approve:hover {{ background: #0369a1; }}
        .btn-deny {{ background: #334155; color: #94a3b8; }}
        .btn-deny:hover {{ background: #475569; color: white; }}
    </style>
</head>
<body>
    <div class="card">
        <h1>Authorize Client</h1>
        <div class="badge {safe_effective_mode}">PERMISSION CEILING: {safe_effective_mode.upper()}</div>
        <p><strong>{safe_client_name}</strong> is requesting access to execute tools through your MWS remote tunnel.</p>
        
        <div class="info">
            {safe_domain_row}<div><strong>Client ID:</strong> <code>{safe_client_id}</code></div>
            <div><strong>Declared Name (untrusted):</strong> <span>{safe_client_name}</span></div>
            <div><strong>Target Host:</strong> <span class="target-host">{safe_dest_host}</span></div>
            <div><strong>Requested Scope:</strong> <code>{safe_requested_scope}</code></div>
            <div><strong>Effective Mode:</strong> <code>{safe_effective_mode}</code></div>
            <div><strong>Redirect URI:</strong> <code>{safe_redirect_uri}</code></div>
        </div>

        <form method="POST" action="/oauth/approve">
            <input type="hidden" name="tx_id" value="{safe_tx_id}">
            <input type="hidden" name="csrf_token" value="{safe_csrf_token}">
            {auth_inputs_html}
            <div class="actions">
                <button type="submit" name="action" value="deny" class="btn-deny">Deny</button>
                <button type="submit" name="action" value="approve" class="btn-approve">Approve Access</button>
            </div>
        </form>
    </div>
</body>
</html>"""
        return HTMLResponse(html_body)

    def _verify_pin_factor(self, tx_id: str, tx: Dict[str, Any], operator_pin: str) -> Optional[HTMLResponse]:
        expected_pin = tx.get("pin")
        pin_matched = isinstance(expected_pin, str) and bool(expected_pin) and secrets.compare_digest(operator_pin, expected_pin)
        if pin_matched:
            return None
        tx["attempts"] = int(tx.get("attempts", 0)) + 1
        remaining = 3 - tx["attempts"]
        if remaining <= 0:
            self._pending_authorizations.pop(tx_id, None)
            return HTMLResponse(
                "<h2>403 Forbidden: Too Many Failed PIN Attempts</h2>"
                "<p>Maximum PIN attempts exceeded. This authorization session has been terminated.</p>",
                status_code=403,
            )
        return HTMLResponse(
            f"<h2>403 Forbidden: Invalid Operator PIN</h2>"
            f"<p>The entered PIN was incorrect. You have <strong>{remaining}</strong> attempt(s) remaining.</p>"
            f"<p><a href='javascript:history.back()'>Click here to return and try again</a></p>",
            status_code=403,
        )

    def _verify_mfa_factor(self, tx_policy: str, mfa_code: str) -> Optional[HTMLResponse]:
        if not mfa_code:
            return HTMLResponse(
                "<h2>403 Forbidden: MFA Code Required</h2>"
                "<p>An authenticator (TOTP) or recovery code is required to approve this request.</p>",
                status_code=403,
            )
        assert self._mfa_manager is not None
        cleaned_totp = "".join(mfa_code.split())
        normalized_recovery = normalize_recovery_code(mfa_code)
        try:
            if len(cleaned_totp) == TOTP_DIGITS and cleaned_totp.isdigit():
                matched = self._mfa_manager.verify_totp(mfa_code)
            elif is_valid_recovery_code_format(normalized_recovery):
                matched = self._mfa_manager.verify_recovery_code(mfa_code)
            else:
                return HTMLResponse(
                    "<h2>403 Forbidden: Invalid MFA Code</h2>"
                    "<p>Enter a valid 6-digit authenticator code or 8-character recovery code.</p>",
                    status_code=403,
                )
        except MFACooldownError as exc:
            retry_after = max(1, math.ceil(exc.retry_after_seconds))
            return HTMLResponse(
                "<h2>429 Too Many Requests: MFA Cooldown Active</h2>"
                "<p>Too many failed verification attempts. Please wait before retrying, or use a valid recovery code.</p>",
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
        except MFAError as exc:
            safe_tx_policy = tx_policy if tx_policy in SUPPORTED_MFA_POLICIES else "configured"
            logger.warning(
                "OAuth approval blocked by MFA error (policy=%s, error=%s).",
                safe_tx_policy,
                type(exc).__name__,
            )
            return HTMLResponse(
                "<h2>503 Service Unavailable: MFA Unavailable</h2>"
                "<p>Operator multi-factor authentication is currently unavailable. "
                "Check your local MWS terminal and try again.</p>",
                status_code=503,
            )

        if not matched:
            return HTMLResponse(
                "<h2>403 Forbidden: Invalid MFA Code</h2>"
                "<p>The authenticator or recovery code was invalid or already used. Please try again.</p>",
                status_code=403,
            )
        return None

    def _check_mfa_readiness_for_approval(self, tx_policy: str) -> Optional[HTMLResponse]:
        safe_tx_policy = tx_policy if tx_policy in SUPPORTED_MFA_POLICIES else "configured"
        if self._mfa_manager is None:
            logger.error("OAuth approval blocked: MFA manager is unavailable for policy '%s'.", safe_tx_policy)
            return HTMLResponse(
                "<h2>503 Service Unavailable: MFA Unavailable</h2>"
                "<p>Operator multi-factor authentication is currently unavailable. "
                "Check your local MWS terminal and try again.</p>",
                status_code=503,
            )
        try:
            self._mfa_manager.validate_policy_readiness(tx_policy)
        except MFAError as exc:
            logger.warning(
                "OAuth approval blocked by MFA readiness check (policy=%s, error=%s).",
                safe_tx_policy,
                type(exc).__name__,
            )
            return HTMLResponse(
                "<h2>503 Service Unavailable: MFA Unavailable</h2>"
                "<p>Operator multi-factor authentication is not enrolled or its state is unavailable. "
                "Check your local MWS terminal and try again.</p>",
                status_code=503,
            )
        return None

    async def _handle_approve(self, request: Request) -> Response:
        """
        Processes consent approval form with Host-Owner Proof (PIN and/or MFA) and CSRF protection.
        Enforces the transaction-bound MFA policy, up to 3 PIN attempts, and single-use transaction consumption.
        """
        if request.method != "POST":
            return JSONResponse({"error": "invalid_request", "error_description": "POST required"}, status_code=405)

        form = await request.form()
        tx_id = str(form.get("tx_id", "")).strip()
        action = str(form.get("action", "")).strip().lower()
        operator_pin = str(form.get("operator_pin", "")).strip()
        mfa_code = str(form.get("mfa_code", "")).strip()
        csrf_token = str(form.get("csrf_token", "")).strip()

        # 1. Action whitelist check
        if action not in ("approve", "deny"):
            return HTMLResponse(
                "<h2>400 Bad Request: Invalid Action</h2><p>Action must be 'approve' or 'deny'.</p>",
                status_code=400,
            )

        # 2. Lookup pending authorization transaction
        tx = self._pending_authorizations.get(tx_id)
        if not tx or time.time() > tx["expires_at"]:
            self._pending_authorizations.pop(tx_id, None)
            return HTMLResponse(
                "<h2>400 Bad Request: Expired or Invalid Request</h2><p>This authorization transaction has expired or already been consumed. Please retry from your client.</p>",
                status_code=400,
            )

        redirect_uri = tx["redirect_uri"]
        state = tx.get("state")

        # 3. CSRF token validation before performing any action
        expected_csrf = tx.get("csrf_token", "")
        if not expected_csrf or not secrets.compare_digest(csrf_token, expected_csrf):
            return HTMLResponse(
                "<h2>403 Forbidden: Invalid or Missing CSRF Token</h2><p>Cross-site request forgery verification failed.</p>",
                status_code=403,
            )

        # 4. Issuer validation and user denial handling
        expected_issuer = self._get_issuer(request)
        if tx.get("issuer") != expected_issuer:
            self._pending_authorizations.pop(tx_id, None)
            return HTMLResponse(
                "<h2>400 Bad Request: Issuer Mismatch</h2><p>Authorization session issuer does not match.</p>",
                status_code=400,
            )

        if action == "deny":
            self._pending_authorizations.pop(tx_id, None)
            params = {
                "error": "access_denied",
                "error_description": "User denied authorization",
                "iss": tx.get("issuer") or expected_issuer,
            }
            if state:
                params["state"] = state
            return RedirectResponse(build_redirect_url(redirect_uri, params), status_code=302)

        # 5. Validate immutable transaction-bound MFA policy (fail closed; never default to pin_only)
        tx_policy = tx.get("mfa_policy")
        if not isinstance(tx_policy, str) or tx_policy not in SUPPORTED_MFA_POLICIES:
            self._pending_authorizations.pop(tx_id, None)
            return HTMLResponse(
                "<h2>400 Bad Request: Invalid Transaction Policy</h2>"
                "<p>Authorization transaction MFA policy is missing or unsupported.</p>",
                status_code=400,
            )

        # 6. Policy-specific Host-Owner Proof verification and readiness checks
        if tx_policy == MFA_POLICY_PIN_ONLY:
            err = self._verify_pin_factor(tx_id, tx, operator_pin)
            if err is not None:
                return err
        elif tx_policy == MFA_POLICY_PIN_OR_TOTP:
            err = self._check_mfa_readiness_for_approval(tx_policy)
            if err is not None:
                return err
            if mfa_code:
                err = self._verify_mfa_factor(tx_policy, mfa_code)
                if err is not None:
                    return err
            elif operator_pin:
                err = self._verify_pin_factor(tx_id, tx, operator_pin)
                if err is not None:
                    return err
            else:
                return HTMLResponse(
                    "<h2>403 Forbidden: Verification Required</h2>"
                    "<p>Provide either your 6-digit Operator PIN or an authenticator/recovery code.</p>",
                    status_code=403,
                )
        elif tx_policy == MFA_POLICY_TOTP_REQUIRED:
            err = self._check_mfa_readiness_for_approval(tx_policy)
            if err is not None:
                return err
            err = self._verify_mfa_factor(tx_policy, mfa_code)
            if err is not None:
                return err
        elif tx_policy == MFA_POLICY_PIN_AND_TOTP:
            err = self._verify_pin_factor(tx_id, tx, operator_pin)
            if err is not None:
                return err
            err = self._check_mfa_readiness_for_approval(tx_policy)
            if err is not None:
                return err
            err = self._verify_mfa_factor(tx_policy, mfa_code)
            if err is not None:
                return err

        # 7. All required checks succeeded: burn transaction session & mint single-use authorization code
        self._pending_authorizations.pop(tx_id, None)
        code = f"mws_code_{secrets.token_urlsafe(32)}"
        self._prune_state()
        self._auth_codes[code] = {
            "code": code,
            "client_id": tx["client_id"],
            "redirect_uri": redirect_uri,
            "code_challenge": tx["code_challenge"],
            "scope": tx["scope"],
            "offline_access": bool(tx.get("offline_access", False)),
            "effective_mode": tx["effective_mode"],
            "resource": tx.get("resource") or self._get_canonical_resource(request),
            "issuer": tx.get("issuer") or expected_issuer,
            "expires_at": time.time() + self.auth_code_ttl_seconds,
        }

        params = {
            "code": code,
            "iss": tx.get("issuer") or expected_issuer,
        }
        if state:
            params["state"] = state
        success_url = build_redirect_url(redirect_uri, params)

        print(f"✅ OAuth authorization approved for {tx['client_name']} (Mode: {tx['effective_mode']})", flush=True)
        return RedirectResponse(success_url, status_code=302)

    def _issue_access_token(
        self,
        client_id: str,
        bound_resource: str,
        scope: str,
        effective_mode: str,
        issuer: str,
    ) -> str:
        """Mint and track a signed HMAC-SHA256 Bearer access token (resource scopes only)."""
        jti = secrets.token_hex(16)
        exp = int(time.time()) + self.token_ttl_seconds
        token_payload = {
            "typ": "access",
            "iss": issuer,
            "sub": client_id,
            "aud": bound_resource,
            "scope": scope,
            "mode": effective_mode,
            "exp": exp,
            "jti": jti,
        }
        access_token = self._mint_token(token_payload)
        self._prune_state()
        self._active_tokens[jti] = token_payload
        return access_token

    @staticmethod
    def _token_error(error: str, description: str, status_code: int = 400) -> JSONResponse:
        return JSONResponse(
            {"error": error, "error_description": description},
            status_code=status_code,
            headers={
                "Cache-Control": "no-store",
                "Pragma": "no-cache",
                "Access-Control-Allow-Origin": "*",
            },
        )

    @staticmethod
    def _token_success(data: Dict[str, Any]) -> JSONResponse:
        return JSONResponse(
            data,
            headers={
                "Cache-Control": "no-store",
                "Pragma": "no-cache",
                "Access-Control-Allow-Origin": "*",
            },
        )

    def _revoke_refresh_family_unlocked(
        self,
        refresh_tokens: Dict[str, RefreshTokenRecord],
        revoked_tokens: Dict[str, float],
        family_id: str,
    ) -> bool:
        """
        Revoke all active/rotated refresh tokens in family_id (caller holds _locked_state).
        Returns False without mutating state if adding the family's unexpired revocations
        would exceed max_revoked_tokens.
        """
        family_members = [
            (f_jti, f_rec)
            for f_jti, f_rec in refresh_tokens.items()
            if f_rec.get("family_id") == family_id and f_rec.get("status") != "revoked"
        ]
        new_revocations = [
            (f_jti, float(f_rec["expires_at"]))
            for f_jti, f_rec in family_members
            if f_jti not in revoked_tokens
        ]
        if len(revoked_tokens) + len(new_revocations) > self.max_revoked_tokens:
            return False
        for f_jti, f_rec in family_members:
            f_rec["status"] = "revoked"
        for f_jti, exp_ts in new_revocations:
            revoked_tokens[f_jti] = exp_ts
        return True

    async def _handle_token(self, request: Request) -> JSONResponse:
        """
        RFC 7636 / OAuth 2.1 Token Endpoint supporting authorization_code and refresh_token grants.
        """
        if request.method != "POST":
            return self._token_error("invalid_request", "POST required", status_code=405)

        content_type = request.headers.get("content-type", "")
        if "application/json" in content_type:
            try:
                body = await request.json()
            except Exception:
                body = {}
        else:
            body = await request.form()

        grant_type = body.get("grant_type")
        if grant_type == "authorization_code":
            return await self._handle_authorization_code_grant(request, body)
        if grant_type == "refresh_token":
            return await self._handle_refresh_token_grant(request, body)
        return self._token_error(
            "unsupported_grant_type",
            "grant_type must be 'authorization_code' or 'refresh_token'",
        )

    async def _handle_authorization_code_grant(self, request: Request, body: Any) -> JSONResponse:
        """Handle grant_type=authorization_code with atomic single-use code consumption and S256 PKCE."""
        code = body.get("code")
        redirect_uri = body.get("redirect_uri")
        client_id = body.get("client_id")
        code_verifier = body.get("code_verifier")

        if not code:
            return self._token_error("invalid_request", "code is required")

        # ATOMIC SINGLE-USE CODE CONSUMPTION & REPLAY DETECTION
        # The authorization code is popped immediately; failure on any subsequent check leaves it burned.
        auth_record = self._auth_codes.pop(code, None)
        if not auth_record:
            return self._token_error(
                "invalid_grant",
                "Authorization code is invalid, expired, or has already been used.",
            )

        if time.time() > auth_record["expires_at"]:
            return self._token_error("invalid_grant", "Authorization code has expired.")

        if not client_id or auth_record["client_id"] != client_id:
            return self._token_error("invalid_grant", "client_id mismatch or missing.")

        if not redirect_uri or auth_record["redirect_uri"] != redirect_uri:
            return self._token_error("invalid_grant", "redirect_uri mismatch.")

        if not code_verifier or not verify_pkce(code_verifier, auth_record["code_challenge"]):
            return self._token_error("invalid_grant", "PKCE verification failed.")

        canonical_resource = self._get_canonical_resource(request)
        issuer = self._get_issuer(request)
        if not self._is_issuer_match(auth_record.get("issuer"), issuer):
            return self._token_error("invalid_grant", "Authorization code issuer mismatch.")
        bound_resource = auth_record.get("resource") or canonical_resource
        if "resource" in body:
            raw_resource = body.get("resource")
            norm_req_res = normalize_resource_uri(raw_resource) if isinstance(raw_resource, str) else None
            if (
                not norm_req_res
                or norm_req_res != normalize_resource_uri(bound_resource)
                or norm_req_res != normalize_resource_uri(canonical_resource)
            ):
                return self._token_error(
                    "invalid_target",
                    "The requested resource does not match the authorized MCP resource.",
                )

        scope = auth_record["scope"]
        effective_mode = auth_record["effective_mode"]
        offline_access = bool(auth_record.get("offline_access", False))

        try:
            client_record = await self._resolve_client(client_id)
        except CIMDError as exc:
            return self._token_error("invalid_client", f"Client metadata validation failed: {exc}", status_code=401)

        if not client_record or "authorization_code" not in client_record.get("grant_types", []):
            return self._token_error(
                "unauthorized_client",
                "Client is not authorized to use grant_type=authorization_code.",
            )

        if is_cimd_client_id(client_id) and redirect_uri not in client_record.get("redirect_uris", []):
            return self._token_error(
                "invalid_grant",
                "redirect_uri is no longer authorized by client metadata.",
            )

        auth_err = await self._authenticate_token_client(request, body, client_record)
        if auth_err is not None:
            return auth_err

        client_allows_refresh = "refresh_token" in client_record.get("grant_types", [])
        client_type = self._client_type_label(client_record, client_id)
        policy = self._resolve_client_refresh_policy(client_record)
        authorized_scopes = [scope, SCOPE_OFFLINE_ACCESS] if offline_access else [scope]

        if offline_access and not client_allows_refresh:
            self._log_offline_access_diagnostic(
                stage="token",
                outcome="rejected_ineligible_offline_access",
                client_type=client_type,
                requested_scopes=authorized_scopes,
                offline_access_requested=True,
                client_allows_refresh=False,
                refresh_token_issued=False,
                refresh_policy=policy,
                warning=True,
            )
            return self._token_error(
                "invalid_scope",
                "offline_access requires the client to permit grant_type=refresh_token.",
            )

        refresh_token: Optional[str] = None
        if offline_access and client_allows_refresh:
            with self._locked_state():
                disk_key, disk_clients, disk_revoked, disk_refresh = self._read_and_validate_state_unlocked()
                if not secrets.compare_digest(disk_key, self._signing_key):
                    raise OAuthStateError("Persisted OAuth signing key changed unexpectedly.")
                now = time.time()
                pruned_revoked = {k: exp_ts for k, exp_ts in disk_revoked.items() if now <= exp_ts}
                pruned_refresh = self._prune_refresh_tokens_unlocked(disk_refresh, now)
                if len(pruned_refresh) >= self.max_refresh_tokens:
                    logger.warning(
                        "OAuth refresh-token store reached capacity (%d); rejecting issuance.",
                        self.max_refresh_tokens,
                    )
                    return self._token_error(
                        "temporarily_unavailable",
                        "Refresh token store is at capacity.",
                        status_code=503,
                    )

                r_jti = secrets.token_hex(16)
                family_id = secrets.token_hex(16)
                issued_at = now
                expires_at = issued_at + self.refresh_token_ttl_seconds
                max_expires_at = issued_at + self.refresh_token_max_lifetime_seconds
                refresh_payload = {
                    "typ": "refresh",
                    "iss": issuer,
                    "sub": client_id,
                    "aud": bound_resource,
                    "scope": scope,
                    "mode": effective_mode,
                    "family_id": family_id,
                    "iat": int(issued_at),
                    "exp": int(expires_at),
                    "jti": r_jti,
                }
                refresh_token = self._mint_token(refresh_payload)
                token_hash = hashlib.sha256(refresh_token.encode("utf-8")).hexdigest()
                pruned_refresh[r_jti] = {
                    "token_hash": token_hash,
                    "client_id": client_id,
                    "aud": bound_resource,
                    "iss": issuer,
                    "scope": scope,
                    "mode": effective_mode,
                    "policy": policy,
                    "family_id": family_id,
                    "issued_at": float(issued_at),
                    "expires_at": float(expires_at),
                    "max_expires_at": float(max_expires_at),
                    "last_used_at": None,
                    "status": "active",
                    "replaced_by": None,
                }
                state_payload = self._build_state_payload(disk_key, disk_clients, pruned_revoked, pruned_refresh)
                try:
                    write_secure_json_file(self._state_path, state_payload)
                except WindowsSecurityError as exc:
                    raise OAuthStateError(f"Failed to persist OAuth refresh token: {exc}") from exc
                self._revoked_tokens = pruned_revoked
                self._refresh_tokens = pruned_refresh

        access_token = self._issue_access_token(client_id, bound_resource, scope, effective_mode, issuer=issuer)
        self._log_offline_access_diagnostic(
            stage="token",
            outcome="token_issued",
            client_type=client_type,
            requested_scopes=authorized_scopes,
            offline_access_requested=offline_access,
            client_allows_refresh=client_allows_refresh,
            refresh_token_issued=bool(refresh_token),
            refresh_policy=policy,
        )
        resp_data: Dict[str, Any] = {
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": self.token_ttl_seconds,
            "scope": f"{scope} {SCOPE_OFFLINE_ACCESS}" if refresh_token else scope,
        }
        if refresh_token:
            resp_data["refresh_token"] = refresh_token
        return self._token_success(resp_data)

    async def _handle_refresh_token_grant(self, request: Request, body: Any) -> JSONResponse:
        """Handle grant_type=refresh_token with policy-aware rotation/sliding expiry and replay detection."""
        raw_req_client_id = body.get("client_id")
        initial_client_type = (
            "cimd"
            if isinstance(raw_req_client_id, str) and is_cimd_client_id(raw_req_client_id)
            else ("dcr" if isinstance(raw_req_client_id, str) and raw_req_client_id.strip() else "unknown")
        )
        self._log_refresh_diagnostic(
            event="refresh_request_received",
            outcome="received",
            client_type=initial_client_type,
            refresh_policy="unknown",
        )

        raw_refresh_token = body.get("refresh_token")
        if not raw_refresh_token or not isinstance(raw_refresh_token, str):
            self._log_refresh_diagnostic(
                event="refresh_failed",
                outcome="failed",
                client_type=initial_client_type,
                refresh_policy="unknown",
                failure_category="missing_refresh_token",
                warning=True,
            )
            return self._token_error("invalid_request", "refresh_token is required")

        issuer = self._get_issuer(request)
        is_valid, payload, _ = self._verify_refresh_token_crypto(raw_refresh_token, expected_issuer=issuer)
        if not is_valid or not payload:
            self._log_refresh_diagnostic(
                event="refresh_token_rejected",
                outcome="rejected",
                client_type=initial_client_type,
                refresh_policy="unknown",
                failure_category="invalid_or_malformed_token",
                warning=True,
            )
            return self._token_error("invalid_grant", "Refresh token is invalid or malformed.")

        req_client_id = body.get("client_id")
        if not isinstance(req_client_id, str) or not req_client_id.strip() or req_client_id != payload["sub"]:
            self._log_refresh_diagnostic(
                event="refresh_failed",
                outcome="failed",
                client_type=initial_client_type,
                refresh_policy="unknown",
                failure_category="client_id_mismatch",
                warning=True,
            )
            return self._token_error("invalid_grant", "client_id is required and must match the token client.")

        client_type = "cimd" if is_cimd_client_id(req_client_id) else "dcr"
        canonical_resource = self._get_canonical_resource(request)
        norm_canonical = normalize_resource_uri(canonical_resource)
        norm_aud = normalize_resource_uri(payload["aud"])
        if not norm_aud or not norm_canonical or norm_aud != norm_canonical:
            self._log_refresh_diagnostic(
                event="refresh_token_rejected",
                outcome="rejected",
                client_type=client_type,
                refresh_policy="unknown",
                failure_category="audience_mismatch",
                warning=True,
            )
            return self._token_error("invalid_target", "Refresh token audience does not match this resource.")

        if "resource" in body:
            raw_resource = body.get("resource")
            norm_req_res = normalize_resource_uri(raw_resource) if isinstance(raw_resource, str) else None
            if not norm_req_res or norm_req_res != norm_aud or norm_req_res != norm_canonical:
                self._log_refresh_diagnostic(
                    event="refresh_failed",
                    outcome="failed",
                    client_type=client_type,
                    refresh_policy="unknown",
                    failure_category="resource_mismatch",
                    warning=True,
                )
                return self._token_error(
                    "invalid_target",
                    "The requested resource does not match the authorized MCP resource.",
                )

        token_hash = hashlib.sha256(raw_refresh_token.encode("utf-8")).hexdigest()
        r_jti = payload["jti"]
        req_scope_raw = body.get("scope")

        try:
            pre_client_record = await self._resolve_client(req_client_id)
        except CIMDError as exc:
            self._log_refresh_diagnostic(
                event="refresh_failed",
                outcome="failed",
                client_type=client_type,
                refresh_policy="unknown",
                failure_category="client_metadata_resolution_failed",
                warning=True,
            )
            return self._token_error("invalid_client", f"Client metadata validation failed: {exc}", status_code=401)

        if not pre_client_record or "refresh_token" not in pre_client_record.get("grant_types", []):
            self._log_refresh_diagnostic(
                event="refresh_failed",
                outcome="failed",
                client_type=client_type,
                refresh_policy=self._resolve_client_refresh_policy(pre_client_record) if pre_client_record else "unknown",
                failure_category="client_not_eligible_for_refresh",
                warning=True,
            )
            return self._token_error("unauthorized_client", "Client is not eligible for refresh_token grant.")

        client_type = self._client_type_label(pre_client_record, req_client_id)
        resolved_policy = self._resolve_client_refresh_policy(pre_client_record)

        auth_err = await self._authenticate_token_client(request, body, pre_client_record)
        if auth_err is not None:
            self._log_refresh_diagnostic(
                event="refresh_failed",
                outcome="failed",
                client_type=client_type,
                refresh_policy=resolved_policy,
                failure_category="client_authentication_failed",
                warning=True,
            )
            return auth_err

        self._log_refresh_diagnostic(
            event="refresh_client_eligible",
            outcome="eligible",
            client_type=client_type,
            refresh_policy=resolved_policy,
        )

        with self._locked_state():
            disk_key, disk_clients, disk_revoked, disk_refresh = self._read_and_validate_state_unlocked()
            if not secrets.compare_digest(disk_key, self._signing_key):
                raise OAuthStateError("Persisted OAuth signing key changed unexpectedly.")
            all_clients = {"mws-default-client": self._default_client_record(), **disk_clients}
            self._clients = all_clients

            record = disk_refresh.get(r_jti)
            if not record or not secrets.compare_digest(token_hash, record["token_hash"]):
                self._log_refresh_diagnostic(
                    event="refresh_token_rejected",
                    outcome="rejected",
                    client_type=client_type,
                    refresh_policy=resolved_policy,
                    failure_category="token_unrecognized",
                    warning=True,
                )
                return self._token_error("invalid_grant", "Refresh token is invalid or unrecognized.")

            policy = record["policy"]
            bound_client_id = record["client_id"]
            if req_client_id != bound_client_id:
                self._log_refresh_diagnostic(
                    event="refresh_token_rejected",
                    outcome="rejected",
                    client_type=client_type,
                    refresh_policy=policy,
                    failure_category="client_id_mismatch",
                    warning=True,
                )
                return self._token_error("invalid_grant", "client_id mismatch.")

            client_record = (
                pre_client_record if is_cimd_client_id(bound_client_id) else all_clients.get(bound_client_id)
            )
            if not client_record or "refresh_token" not in client_record.get("grant_types", []):
                self._log_refresh_diagnostic(
                    event="refresh_failed",
                    outcome="failed",
                    client_type=client_type,
                    refresh_policy=policy,
                    failure_category="client_not_eligible_for_refresh",
                    warning=True,
                )
                return self._token_error("unauthorized_client", "Client is not eligible for refresh_token grant.")

            if normalize_resource_uri(record["aud"]) != norm_canonical:
                self._log_refresh_diagnostic(
                    event="refresh_token_rejected",
                    outcome="rejected",
                    client_type=client_type,
                    refresh_policy=policy,
                    failure_category="audience_mismatch",
                    warning=True,
                )
                return self._token_error("invalid_target", "Refresh token audience does not match this resource.")

            if not self._is_refresh_issuer_match(payload.get("iss"), record.get("iss"), issuer):
                self._log_refresh_diagnostic(
                    event="refresh_token_rejected",
                    outcome="rejected",
                    client_type=client_type,
                    refresh_policy=policy,
                    failure_category="issuer_mismatch",
                    warning=True,
                )
                return self._token_error("invalid_grant", "Refresh token issuer does not match this authorization server.")

            now = time.time()
            # Replay detection: rotated token reuse revokes the entire active family
            if record["status"] == "rotated":
                pruned_revoked = {k: exp_ts for k, exp_ts in disk_revoked.items() if now <= exp_ts}
                if not self._revoke_refresh_family_unlocked(disk_refresh, pruned_revoked, record["family_id"]):
                    logger.warning(
                        "OAuth revocation store reached capacity (%d); cannot persist family revocation.",
                        self.max_revoked_tokens,
                    )
                    self._log_refresh_diagnostic(
                        event="refresh_failed",
                        outcome="failed",
                        client_type=client_type,
                        refresh_policy=policy,
                        failure_category="capacity_exceeded",
                        warning=True,
                    )
                    return self._token_error(
                        "temporarily_unavailable",
                        "Token revocation store is at capacity.",
                        status_code=503,
                    )
                pruned_refresh = self._prune_refresh_tokens_unlocked(disk_refresh, now)
                state_payload = self._build_state_payload(disk_key, disk_clients, pruned_revoked, pruned_refresh)
                try:
                    write_secure_json_file(self._state_path, state_payload)
                except WindowsSecurityError as exc:
                    raise OAuthStateError(f"Failed to persist refresh-token family revocation: {exc}") from exc
                self._revoked_tokens = pruned_revoked
                self._refresh_tokens = pruned_refresh
                self._log_refresh_diagnostic(
                    event="refresh_token_rejected",
                    outcome="rejected",
                    client_type=client_type,
                    refresh_policy=policy,
                    failure_category="rotated_token_reuse",
                    warning=True,
                )
                return self._token_error("invalid_grant", "Refresh token has already been rotated.")

            if record["status"] == "revoked" or r_jti in disk_revoked:
                self._log_refresh_diagnostic(
                    event="refresh_token_rejected",
                    outcome="rejected",
                    client_type=client_type,
                    refresh_policy=policy,
                    failure_category="token_revoked",
                    warning=True,
                )
                return self._token_error("invalid_grant", "Refresh token has been revoked.")

            if now > record["expires_at"] or now > record["max_expires_at"]:
                self._log_refresh_diagnostic(
                    event="refresh_token_rejected",
                    outcome="rejected",
                    client_type=client_type,
                    refresh_policy=policy,
                    failure_category="token_expired",
                    warning=True,
                )
                return self._token_error("invalid_grant", "Refresh token has expired.")

            # Scope subset enforcement (no escalation; require at least one resource scope)
            granted_resource_scope = record["scope"]
            if req_scope_raw is not None:
                if not isinstance(req_scope_raw, str):
                    self._log_refresh_diagnostic(
                        event="refresh_failed",
                        outcome="failed",
                        client_type=client_type,
                        refresh_policy=policy,
                        failure_category="invalid_scope",
                        warning=True,
                    )
                    return self._token_error("invalid_scope", "Invalid scope parameter.")
                req_tokens = [s for s in req_scope_raw.split() if s]
                allowed_resource_scopes = {SCOPE_READ, SCOPE_WRITE} if granted_resource_scope == SCOPE_WRITE else {SCOPE_READ}
                allowed_all = allowed_resource_scopes | {SCOPE_OFFLINE_ACCESS}
                if not req_tokens or any(s not in allowed_all for s in req_tokens):
                    self._log_refresh_diagnostic(
                        event="refresh_failed",
                        outcome="failed",
                        client_type=client_type,
                        refresh_policy=policy,
                        failure_category="invalid_scope",
                        warning=True,
                    )
                    return self._token_error("invalid_scope", "Requested scope exceeds original grant.")
                has_resource_scope = any(s in allowed_resource_scopes for s in req_tokens)
                if not has_resource_scope:
                    self._log_refresh_diagnostic(
                        event="refresh_failed",
                        outcome="failed",
                        client_type=client_type,
                        refresh_policy=policy,
                        failure_category="invalid_scope",
                        warning=True,
                    )
                    return self._token_error(
                        "invalid_scope",
                        "Requested scope must include a resource permission (mcp:read or mcp:write).",
                    )
                if SCOPE_WRITE in req_tokens:
                    granted_resource_scope = SCOPE_WRITE
                elif SCOPE_READ in req_tokens:
                    granted_resource_scope = SCOPE_READ

            self._log_refresh_diagnostic(
                event="refresh_token_accepted",
                outcome="accepted",
                client_type=client_type,
                refresh_policy=policy,
            )

            granted_mode = (
                "read_write"
                if (self.permission_mode == "read_write" and granted_resource_scope == SCOPE_WRITE)
                else "read_only"
            )

            pruned_revoked = {k: exp_ts for k, exp_ts in disk_revoked.items() if now <= exp_ts}
            pruned_refresh = self._prune_refresh_tokens_unlocked(disk_refresh, now)

            if policy == "rotating":
                if len(pruned_refresh) >= self.max_refresh_tokens:
                    self._log_refresh_diagnostic(
                        event="refresh_failed",
                        outcome="failed",
                        client_type=client_type,
                        refresh_policy=policy,
                        failure_category="capacity_exceeded",
                        warning=True,
                    )
                    return self._token_error(
                        "temporarily_unavailable",
                        "Refresh token store is at capacity.",
                        status_code=503,
                    )
                if r_jti not in pruned_revoked and len(pruned_revoked) >= self.max_revoked_tokens:
                    self._log_refresh_diagnostic(
                        event="refresh_failed",
                        outcome="failed",
                        client_type=client_type,
                        refresh_policy=policy,
                        failure_category="capacity_exceeded",
                        warning=True,
                    )
                    return self._token_error(
                        "temporarily_unavailable",
                        "Token revocation store is at capacity.",
                        status_code=503,
                    )

                new_r_jti = secrets.token_hex(16)
                new_expires_at = min(now + self.refresh_token_ttl_seconds, record["max_expires_at"])
                new_refresh_payload = {
                    "typ": "refresh",
                    "iss": issuer,
                    "sub": bound_client_id,
                    "aud": record["aud"],
                    "scope": granted_resource_scope,
                    "mode": granted_mode,
                    "family_id": record["family_id"],
                    "iat": int(now),
                    "exp": int(new_expires_at),
                    "jti": new_r_jti,
                }
                returned_refresh_token = self._mint_token(new_refresh_payload)
                new_hash = hashlib.sha256(returned_refresh_token.encode("utf-8")).hexdigest()

                if r_jti in pruned_refresh:
                    pruned_refresh[r_jti]["status"] = "rotated"
                    pruned_refresh[r_jti]["replaced_by"] = new_r_jti
                    pruned_refresh[r_jti]["last_used_at"] = float(now)
                pruned_revoked[r_jti] = float(record["expires_at"])

                pruned_refresh[new_r_jti] = {
                    "token_hash": new_hash,
                    "client_id": bound_client_id,
                    "aud": record["aud"],
                    "iss": issuer,
                    "scope": granted_resource_scope,
                    "mode": granted_mode,
                    "policy": "rotating",
                    "family_id": record["family_id"],
                    "issued_at": float(now),
                    "expires_at": float(new_expires_at),
                    "max_expires_at": float(record["max_expires_at"]),
                    "last_used_at": None,
                    "status": "active",
                    "replaced_by": None,
                }
            else:
                # Sliding policy (e.g. Gemini Connected Apps Persistent Linking):
                # Return the exact same refresh_token and extend backend expires_at up to max_expires_at.
                new_expires_at = min(now + self.refresh_token_ttl_seconds, record["max_expires_at"])
                if r_jti in pruned_refresh:
                    pruned_refresh[r_jti]["expires_at"] = float(new_expires_at)
                    pruned_refresh[r_jti]["last_used_at"] = float(now)
                returned_refresh_token = raw_refresh_token

            state_payload = self._build_state_payload(disk_key, disk_clients, pruned_revoked, pruned_refresh)
            try:
                write_secure_json_file(self._state_path, state_payload)
            except WindowsSecurityError as exc:
                raise OAuthStateError(f"Failed to persist OAuth refresh-token update: {exc}") from exc
            self._revoked_tokens = pruned_revoked
            self._refresh_tokens = pruned_refresh

        access_token = self._issue_access_token(
            bound_client_id,
            record["aud"],
            granted_resource_scope,
            granted_mode,
            issuer=issuer,
        )
        self._log_refresh_diagnostic(
            event="refresh_succeeded",
            outcome="succeeded",
            client_type=client_type,
            refresh_policy=policy,
        )
        return self._token_success(
            {
                "access_token": access_token,
                "token_type": "Bearer",
                "expires_in": self.token_ttl_seconds,
                "scope": granted_resource_scope,
                "refresh_token": returned_refresh_token,
            }
        )

    async def _handle_revoke(self, request: Request) -> JSONResponse:
        """RFC 7009 Token Revocation endpoint supporting both access and refresh tokens."""
        if request.method != "POST":
            return JSONResponse(
                {"error": "invalid_request"},
                status_code=405,
                headers={"Access-Control-Allow-Origin": "*"},
            )

        content_type = request.headers.get("content-type", "")
        if "application/json" in content_type:
            try:
                body = await request.json()
            except Exception:
                body = {}
        else:
            body = await request.form()

        token = body.get("token")
        if token and isinstance(token, str):
            canonical_resource = self._get_canonical_resource(request)
            norm_canonical = normalize_resource_uri(canonical_resource)
            issuer = self._get_issuer(request)

            # Check if it's a refresh token first
            is_refresh, r_payload, _ = self._verify_refresh_token_crypto(token, expected_issuer=issuer)
            if is_refresh and r_payload and normalize_resource_uri(r_payload["aud"]) == norm_canonical:
                r_jti = r_payload["jti"]
                with self._locked_state():
                    disk_key, disk_clients, disk_revoked, disk_refresh = self._read_and_validate_state_unlocked()
                    if not secrets.compare_digest(disk_key, self._signing_key):
                        raise OAuthStateError("Persisted OAuth signing key changed unexpectedly.")
                    now = time.time()
                    pruned_revoked = {k: exp_ts for k, exp_ts in disk_revoked.items() if now <= exp_ts}
                    pruned_refresh = self._prune_refresh_tokens_unlocked(disk_refresh, now)
                    record = pruned_refresh.get(r_jti)
                    if record is not None and self._is_refresh_issuer_match(
                        r_payload.get("iss"),
                        record.get("iss"),
                        issuer,
                    ):
                        exp_ts = float(record["expires_at"])
                        if not self._revoke_refresh_family_unlocked(pruned_refresh, pruned_revoked, record["family_id"]):
                            logger.warning(
                                "OAuth revocation store reached capacity (%d); rejecting new revocation.",
                                self.max_revoked_tokens,
                            )
                            return JSONResponse(
                                {
                                    "error": "temporarily_unavailable",
                                    "error_description": "Token revocation store is at capacity.",
                                },
                                status_code=503,
                                headers={"Access-Control-Allow-Origin": "*"},
                            )
                        if r_jti not in pruned_revoked and len(pruned_revoked) >= self.max_revoked_tokens:
                            logger.warning(
                                "OAuth revocation store reached capacity (%d); rejecting new revocation.",
                                self.max_revoked_tokens,
                            )
                            return JSONResponse(
                                {
                                    "error": "temporarily_unavailable",
                                    "error_description": "Token revocation store is at capacity.",
                                },
                                status_code=503,
                                headers={"Access-Control-Allow-Origin": "*"},
                            )
                        pruned_revoked[r_jti] = max(exp_ts, pruned_revoked.get(r_jti, 0.0))
                        state_payload = self._build_state_payload(disk_key, disk_clients, pruned_revoked, pruned_refresh)
                        try:
                            write_secure_json_file(self._state_path, state_payload)
                        except WindowsSecurityError as exc:
                            raise OAuthStateError(f"Failed to persist OAuth token revocation: {exc}") from exc
                        self._revoked_tokens = pruned_revoked
                        self._refresh_tokens = pruned_refresh
                return JSONResponse({"status": "revoked"}, headers={"Access-Control-Allow-Origin": "*"})

            # Otherwise check access token
            is_valid, payload, _ = self._verify_token(
                token,
                expected_resource=canonical_resource,
                expected_issuer=issuer,
            )
            if is_valid and payload:
                jti = payload.get("jti")
                if jti:
                    with self._locked_state():
                        disk_key, disk_clients, disk_revoked, disk_refresh = self._read_and_validate_state_unlocked()
                        if not secrets.compare_digest(disk_key, self._signing_key):
                            raise OAuthStateError("Persisted OAuth signing key changed unexpectedly.")
                        now = time.time()
                        pruned_revoked = {k: exp_ts for k, exp_ts in disk_revoked.items() if now <= exp_ts}
                        pruned_refresh = self._prune_refresh_tokens_unlocked(disk_refresh, now)
                        if jti not in pruned_revoked and len(pruned_revoked) >= self.max_revoked_tokens:
                            logger.warning("OAuth revocation store reached capacity (%d); rejecting new revocation.", self.max_revoked_tokens)
                            return JSONResponse(
                                {
                                    "error": "temporarily_unavailable",
                                    "error_description": "Token revocation store is at capacity.",
                                },
                                status_code=503,
                                headers={"Access-Control-Allow-Origin": "*"},
                            )
                        exp_ts = float(payload.get("exp", now + self.token_ttl_seconds))
                        pruned_revoked[jti] = exp_ts
                        state_payload = self._build_state_payload(disk_key, disk_clients, pruned_revoked, pruned_refresh)
                        try:
                            write_secure_json_file(self._state_path, state_payload)
                        except WindowsSecurityError as exc:
                            raise OAuthStateError(f"Failed to persist OAuth token revocation: {exc}") from exc
                        self._revoked_tokens = pruned_revoked
                        self._refresh_tokens = pruned_refresh
                        self._active_tokens.pop(jti, None)
        return JSONResponse({"status": "revoked"}, headers={"Access-Control-Allow-Origin": "*"})

    # ---------------------------------------------------------------------------
    # MCP Protected Endpoint Authentication & Permission Management
    # ---------------------------------------------------------------------------

    async def authenticate(self, request: Any) -> Optional[Any]:
        """
        Validate Bearer access token on protected MCP endpoints.
        Returns None if accepted, or JSONResponse 401 with WWW-Authenticate header.
        """
        path = getattr(getattr(request, "url", None), "path", "")
        if self.is_oauth_path(path):
            return None

        if self._has_unresolved_resource_with_custom_issuer():
            return self._resource_unavailable_response()

        auth_header = ""
        if hasattr(request, "headers") and request.headers is not None:
            for k, v in request.headers.items():
                if k.lower() == "authorization":
                    auth_header = v or ""
                    break

        resource_base = self._get_resource_base_url(request)
        resource_metadata_url = f"{resource_base}/.well-known/oauth-protected-resource/mcp"

        if not auth_header.startswith("Bearer "):
            headers = {
                "WWW-Authenticate": f'Bearer realm="mcp-win-stdio", resource_metadata="{resource_metadata_url}"',
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Expose-Headers": "WWW-Authenticate, Mcp-Session-Id, Content-Type",
            }
            return JSONResponse(
                {
                    "error": "unauthorized",
                    "message": "Authentication required. Please authenticate via OAuth 2.0 PKCE.",
                },
                status_code=401,
                headers=headers,
            )

        token = auth_header[7:].strip()
        is_valid, payload, err_desc = self._verify_token(
            token,
            expected_resource=self._get_canonical_resource(request),
            expected_issuer=self._get_issuer(request),
        )

        if not is_valid or not payload:
            headers = {
                "WWW-Authenticate": f'Bearer error="invalid_token", error_description="{err_desc or "Invalid token"}", resource_metadata="{resource_metadata_url}"',
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Expose-Headers": "WWW-Authenticate, Mcp-Session-Id, Content-Type",
            }
            return JSONResponse(
                {
                    "error": "unauthorized",
                    "message": f"Authentication failed: {err_desc or 'Invalid access token'}.",
                },
                status_code=401,
                headers=headers,
            )

        # Attach claims to request state for request-scoped permission resolution
        if hasattr(request, "state"):
            setattr(request.state, "oauth_claims", payload)

        return None

    def get_request_permission_mode(self, request: Any, default_mode: str = "read_only") -> str:
        """
        Compute effective permission mode for request bounded by server ceiling.
        effective_mode = min(server_configured_mode, token_scope_mode)
        """
        claims = getattr(getattr(request, "state", None), "oauth_claims", None)
        if not claims or not isinstance(claims, dict):
            return default_mode

        token_mode = claims.get("mode") or ("read_write" if claims.get("scope") == SCOPE_WRITE else "read_only")
        if default_mode == "read_only" or token_mode != "read_write":
            return "read_only"
        return "read_write"

    def get_client_config(self, public_url: str) -> Dict[str, Any]:
        """Generate client configuration dictionary and setup guide for OAuth."""
        base_url = (public_url or "").rstrip("/")
        mcp_endpoint = f"{base_url}/mcp" if base_url else ""
        return {
            "mcpServers": {
                "mws": {
                    "url": mcp_endpoint,
                }
            },
            "auth": {
                "type": "oauth2",
                "authorization_server": base_url,
                "discovery_url": f"{base_url}/.well-known/oauth-authorization-server",
                "protected_resource_url": f"{base_url}/.well-known/oauth-protected-resource",
            },
        }

    async def shutdown(self) -> None:
        """Clean up ephemeral in-memory state upon tunnel termination; preserve persisted revocations."""
        self._pending_authorizations.clear()
        self._auth_codes.clear()
        self._active_tokens.clear()
