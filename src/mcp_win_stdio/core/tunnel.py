"""
MWS Remote Tunnel Manager.
Exposes the local Streamable HTTP MCP endpoint to the public Internet via Cloudflare Tunnel (cloudflared),
ngrok, or direct HTTP/HTTPS binding, enabling ChatGPT, Gemini, Claude Web, and remote agent platforms
to access local mws tools securely.
"""

import collections
import ipaddress
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence, Tuple
from urllib.parse import urlsplit

import uvicorn
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from mcp_win_stdio.core.config import (
    CERTS_DIR,
    CURRENT_PERMISSION_MODE,
)
from mcp_win_stdio.core.hub.secrets import redact_sensitive_data
from mcp_win_stdio.core.hub.security import (
    _reject_symlink_or_junction_ancestors,
    secure_directory,
    secure_file,
    verify_security_descriptor,
)
from mcp_win_stdio.core.permissions import (
    CURRENT_ALLOW_SENSITIVE_READS,
    CURRENT_AUTH_MODE,
    CURRENT_AUTHENTICATED,
    CURRENT_PRINCIPAL_ID,
    CURRENT_SCOPE_FILTER,
    ToolScopeFilter,
)
from mcp_win_stdio.core.tunnel_auth import (
    AuthProvider,
    BearerAuthProvider,
    create_auth_provider,
    validate_oauth_issuer_url,
)
from mcp_win_stdio.core.tunnel_auth.mfa import TOTPManager
from mcp_win_stdio.server.server import mcp

logger = logging.getLogger("mcp_win_stdio.tunnel")


class _ReadableStream(Protocol):
    """Readable text or byte stream used for provider stdout/stderr draining."""

    def readline(self, size: int = -1, /) -> str | bytes: ...
    def read(self) -> str | bytes: ...


class _ProcessWithPipes(Protocol):
    """Process-like object exposing optional stdout and stderr streams."""

    @property
    def stdout(self) -> Optional[_ReadableStream]: ...
    @property
    def stderr(self) -> Optional[_ReadableStream]: ...


_DNS_HOSTNAME_RE = re.compile(
    r"\A(?=.{1,253}\Z)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\Z"
)
_MAX_CERT_VALIDITY_DAYS = 825


def _normalize_origin(origin: str) -> Optional[str]:
    """Normalize an HTTP(S) Origin header value to 'scheme://host[:port]', rejecting wildcards."""
    if not isinstance(origin, str):
        return None
    raw = origin.strip()
    if not raw or raw == "*" or any(ch.isspace() for ch in raw):
        return None
    try:
        parsed = urlsplit(raw)
    except Exception:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        return None
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return None
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    host = parsed.hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def parse_allowed_cors_origins(allowed_origins: Optional[Sequence[str]] = None) -> Tuple[str, ...]:
    """Build an explicit normalized CORS allowlist (never allowing '*')."""
    raw_items: List[str] = []
    if allowed_origins is not None:
        raw_items.extend(str(item) for item in allowed_origins)
    else:
        env_raw = os.environ.get("MWS_TUNNEL_ALLOWED_ORIGINS", "")
        if env_raw:
            raw_items.extend(part.strip() for part in env_raw.split(",") if part.strip())
    normalized: List[str] = []
    for item in raw_items:
        norm = _normalize_origin(item)
        if norm and norm not in normalized:
            normalized.append(norm)
    return tuple(normalized)


def _validate_cert_host_or_san(value: str, *, label: str = "hostname/IP") -> Tuple[str, Any]:
    """Validate a TLS certificate CN/SAN target as a strict IP address or RFC 1123 DNS name.

    Prevents OpenSSL -subj / -addext option injection and malformed SAN entries.
    """
    if not isinstance(value, str):
        raise ValueError(f"Invalid TLS {label}: must be a string.")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"Invalid TLS {label}: must not be empty.")
    if any(ch in cleaned for ch in ("/", "\\", ",", ";", "=", "@", '"', "'", "\x00", "\n", "\r")) or any(
        ch.isspace() for ch in cleaned
    ):
        raise ValueError(f"Invalid TLS {label} {value!r}: contains disallowed characters.")
    if cleaned.startswith("-"):
        raise ValueError(f"Invalid TLS {label} {value!r}: must not start with '-'.")

    try:
        ip_obj = ipaddress.ip_address(cleaned)
        return ("ip", ip_obj)
    except ValueError:
        pass

    if not _DNS_HOSTNAME_RE.match(cleaned):
        raise ValueError(
            f"Invalid TLS {label} {value!r}: must be a valid IP address or RFC 1123 DNS hostname."
        )
    return ("dns", cleaned.lower())


def _write_secure_private_key(path: Path, data: bytes) -> None:
    """Atomically write a TLS private key with restrictive ACLs/0600 applied BEFORE secrets touch disk."""
    target = Path(os.path.abspath(path))
    _reject_symlink_or_junction_ancestors(target, "TLS private key path")
    secure_directory(target.parent)

    rand_suffix = os.urandom(12).hex()
    tmp_path = target.parent / f".tmp.{target.name}.{os.getpid()}.{rand_suffix}.tmp"
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if sys.platform == "win32":
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
    else:
        if not hasattr(os, "O_NOFOLLOW"):
            raise RuntimeError("Platform lacks os.O_NOFOLLOW required for safe private key creation.")
        flags |= os.O_NOFOLLOW

    try:
        fd = os.open(str(tmp_path), flags, 0o600)
        os.close(fd)
        secure_file(tmp_path)
        with open(tmp_path, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        secure_file(tmp_path)
        _reject_symlink_or_junction_ancestors(target, "TLS private key path")
        tmp_path.replace(target)
        secure_file(target)
        verify_security_descriptor(target, is_directory=False)
    except BaseException:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _verify_private_key_permissions(path: Path) -> None:
    """Fail closed if a TLS private key is a symlink/junction or has permissive ACLs/mode."""
    target = Path(os.path.abspath(path))
    _reject_symlink_or_junction_ancestors(target, "TLS private key path")
    verify_security_descriptor(target, is_directory=False)


def get_stored_direct_certs(certs_dir: Optional[Path] = None) -> Optional[Tuple[Path, Path]]:
    """Return (cert_path, key_path) from ~/.mcp-win-stdio/certs if both exist and key perms are secure."""
    base = certs_dir or CERTS_DIR
    cert_path = base / "direct_cert.pem"
    key_path = base / "direct_key.pem"
    if cert_path.is_file() and key_path.is_file():
        _verify_private_key_permissions(key_path)
        return cert_path, key_path
    return None


def import_direct_certs(cert_src: Path, key_src: Path, certs_dir: Optional[Path] = None) -> Tuple[Path, Path]:
    """Copy user-provided TLS cert and key into ~/.mcp-win-stdio/certs/ with hardened key permissions."""
    cert_src = Path(cert_src).expanduser()
    key_src = Path(key_src).expanduser()
    if not cert_src.is_file():
        raise FileNotFoundError(f"Certificate file not found: {cert_src}")
    if not key_src.is_file():
        raise FileNotFoundError(f"Private key file not found: {key_src}")

    base = certs_dir or CERTS_DIR
    secure_directory(base)
    cert_dst = base / "direct_cert.pem"
    key_dst = base / "direct_key.pem"
    _reject_symlink_or_junction_ancestors(cert_dst, "TLS certificate path")
    key_bytes = key_src.read_bytes()
    _write_secure_private_key(key_dst, key_bytes)
    shutil.copy2(cert_src, cert_dst)
    return cert_dst, key_dst


def generate_direct_self_signed_cert(
    host_or_ip: str,
    certs_dir: Optional[Path] = None,
    days: int = 90,
    extra_sans: Optional[Sequence[str]] = None,
) -> Tuple[Path, Path]:
    """
    Generate a self-signed TLS certificate + key in ~/.mcp-win-stdio/certs/
    with strict input validation and hardened private-key permissions.
    Uses OpenSSL CLI if available, falling back to Python cryptography.
    """
    if not isinstance(days, int) or isinstance(days, bool) or not (1 <= days <= _MAX_CERT_VALIDITY_DAYS):
        raise ValueError(
            f"Invalid certificate validity period {days!r}: must be an integer between 1 and {_MAX_CERT_VALIDITY_DAYS}."
        )

    raw_target = (host_or_ip if host_or_ip is not None else "127.0.0.1").strip() or "127.0.0.1"
    target_kind, target_val = _validate_cert_host_or_san(raw_target, label="subject host/IP")
    target = str(target_val)

    parsed_sans: List[Tuple[str, Any]] = [(target_kind, target_val)]
    seen_sans = {(target_kind, str(target_val))}
    for extra in extra_sans or ():
        if not isinstance(extra, str) or not extra.strip():
            raise ValueError(f"Invalid TLS SAN entry {extra!r}: must be a non-empty string.")
        kind, val = _validate_cert_host_or_san(extra, label="SAN")
        sig = (kind, str(val))
        if sig not in seen_sans:
            seen_sans.add(sig)
            parsed_sans.append((kind, val))

    base = certs_dir or CERTS_DIR
    secure_directory(base)
    cert_path = base / "direct_cert.pem"
    key_path = base / "direct_key.pem"
    _reject_symlink_or_junction_ancestors(cert_path, "TLS certificate path")

    if shutil.which("openssl"):
        openssl_sans = [
            f"IP:{val}" if kind == "ip" else f"DNS:{val}"
            for kind, val in parsed_sans
        ]
        # Generate inside an isolated user-only temporary directory so the key is never world-readable
        with tempfile.TemporaryDirectory(prefix="mws_tls_", dir=str(base)) as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)
            secure_directory(tmp_dir)
            tmp_key = tmp_dir / "key.pem"
            tmp_cert = tmp_dir / "cert.pem"
            cmd = [
                "openssl", "req", "-x509",
                "-newkey", "rsa:2048",
                "-keyout", str(tmp_key),
                "-out", str(tmp_cert),
                "-days", str(days),
                "-nodes",
                "-subj", f"/CN={target}",
                "-addext", f"subjectAltName={','.join(openssl_sans)}",
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=15.0)
            if res.returncode == 0 and tmp_cert.is_file() and tmp_key.is_file():
                _write_secure_private_key(key_path, tmp_key.read_bytes())
                cert_path.write_bytes(tmp_cert.read_bytes())
                return cert_path, key_path

    # Fallback: pure-Python cryptography (works even when openssl CLI is not in PATH)
    from datetime import datetime, timedelta

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, target)])
    san_entries = [
        x509.IPAddress(val) if kind == "ip" else x509.DNSName(val)
        for kind, val in parsed_sans
    ]
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .sign(key, hashes.SHA256())
    )
    key_bytes = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )
    _write_secure_private_key(key_path, key_bytes)
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


class TunnelAuthMiddleware(BaseHTTPMiddleware):
    """
    Generic authentication and permission isolation middleware delegating verification to an AuthProvider.
    Bypasses authentication strictly for health and status endpoints.
    Establishes request-scoped permission context (CURRENT_PERMISSION_MODE) for the lifetime of the request.
    """

    def __init__(
        self,
        app: Any,
        auth_provider: AuthProvider,
        permission_mode: str = "read_only",
        scope_filter: Optional[ToolScopeFilter] = None,
        allowed_origins: Optional[Sequence[str]] = None,
    ):
        super().__init__(app)
        self.auth_provider = auth_provider
        # Ensure middleware always has an initialized ToolScopeFilter (defaulting to clean pass-through if omitted)
        self.scope_filter = scope_filter if scope_filter is not None else ToolScopeFilter()
        self.allowed_origins = parse_allowed_cors_origins(allowed_origins)
        self._start_time = time.time()
        if auth_provider.requires_read_only:
            self.permission_mode = "read_only"
        else:
            self.permission_mode = (permission_mode or "read_only").lower().strip()

    def _allowed_origin_for(self, request: Any) -> Optional[str]:
        raw_origin = request.headers.get("origin")
        if not raw_origin:
            return None
        norm = _normalize_origin(raw_origin)
        if norm and norm in self.allowed_origins:
            return norm
        return None

    def _apply_cors_headers(self, request: Any, response: Any) -> None:
        if not hasattr(response, "headers"):
            return
        # Replace any wildcard origin header set downstream on authenticated endpoints
        if response.headers.get("access-control-allow-origin") == "*":
            del response.headers["access-control-allow-origin"]
        allowed = self._allowed_origin_for(request)
        if allowed:
            response.headers["Access-Control-Allow-Origin"] = allowed
            existing_vary = response.headers.get("vary", "")
            vary_parts = [p.strip() for p in existing_vary.split(",") if p.strip()]
            if not any(p.lower() == "origin" for p in vary_parts):
                vary_parts.append("Origin")
                response.headers["Vary"] = ", ".join(vary_parts)
            response.headers["Access-Control-Expose-Headers"] = "Mcp-Session-Id, WWW-Authenticate, Content-Type"

    async def dispatch(self, request: Any, call_next: Callable[..., Any]) -> Any:
        from starlette.responses import Response

        # Handle CORS preflight requests using explicit origin allowlist (no wildcard '*')
        if request.method == "OPTIONS":
            allowed = self._allowed_origin_for(request)
            if not allowed:
                return Response(
                    status_code=403,
                    headers={"Vary": "Origin"},
                )
            req_headers = request.headers.get(
                "access-control-request-headers",
                "Authorization, Content-Type, Mcp-Session-Id, Last-Event-Id, Accept",
            )
            return Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": allowed,
                    "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS, PUT",
                    "Access-Control-Allow-Headers": req_headers,
                    "Access-Control-Expose-Headers": "Mcp-Session-Id, WWW-Authenticate, Content-Type",
                    "Access-Control-Max-Age": "86400",
                    "Vary": "Origin",
                },
            )

        path = request.url.path

        # Seamlessly map root path '/' to '/mcp' so clients connecting to either URL succeed
        if path == "/":
            request.scope["path"] = "/mcp"
            path = "/mcp"

        if path in ("/health", "/status"):
            uptime = time.time() - getattr(self, "_start_time", time.time())
            resp = JSONResponse({
                "status": "ok",
                "service": "mws-tunnel",
                "uptime_seconds": round(uptime, 2),
                "timestamp": time.time(),
            }, headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
            })
            self._apply_cors_headers(request, resp)
            return resp

        # Intercept OAuth endpoints (discovery, registration, authorization, token, revocation)
        if hasattr(self.auth_provider, "is_oauth_path") and self.auth_provider.is_oauth_path(path):
            oauth_handler = getattr(self.auth_provider, "handle_oauth_request")
            resp = await oauth_handler(request)
            self._apply_cors_headers(request, resp)
            return resp

        auth_response = await self.auth_provider.authenticate(request)
        if auth_response is not None:
            self._apply_cors_headers(request, auth_response)
            return auth_response

        # Request-scoped permission context isolation: calculate effective permission bounded by server ceiling
        effective_perm = (
            self.auth_provider.get_request_permission_mode(request, default_mode=self.permission_mode)
            if hasattr(self.auth_provider, "get_request_permission_mode")
            else self.permission_mode
        )
        perm_token = CURRENT_PERMISSION_MODE.set(effective_perm)
        auth_token = CURRENT_AUTH_MODE.set(self.auth_provider.auth_mode)
        principal_id = self.auth_provider.get_request_principal(request)
        principal_token = CURRENT_PRINCIPAL_ID.set(principal_id)
        authenticated_token = CURRENT_AUTHENTICATED.set(self.auth_provider.auth_mode != "none")
        allow_sens = getattr(self.auth_provider, "allow_sensitive_reads", False)
        sens_token = CURRENT_ALLOW_SENSITIVE_READS.set(allow_sens)

        # Clone request-scoped filter instance and bound its lifecycle strictly to this request
        request_scope = self.scope_filter.clone()
        scope_token = CURRENT_SCOPE_FILTER.set(request_scope)
        try:
            response = await call_next(request)
            # Attach cleanup to response.background so SSE streaming bodies complete BEFORE revocation
            from starlette.background import BackgroundTask
            from starlette.responses import Response

            if isinstance(response, Response):
                self._apply_cors_headers(request, response)
                # Prevent reverse proxy buffering on StreamableHTTP / SSE
                response.headers["X-Accel-Buffering"] = "no"
                orig_bg = getattr(response, "background", None)

                async def _on_request_cleanup() -> None:
                    request_scope.revoke()
                    if orig_bg:
                        await orig_bg()

                response.background = BackgroundTask(_on_request_cleanup)
            else:
                # If non-Response object (e.g. mock test handler), revoke immediately
                request_scope.revoke()
            return response
        finally:
            CURRENT_SCOPE_FILTER.reset(scope_token)
            CURRENT_ALLOW_SENSITIVE_READS.reset(sens_token)
            CURRENT_AUTHENTICATED.reset(authenticated_token)
            CURRENT_PRINCIPAL_ID.reset(principal_token)
            CURRENT_AUTH_MODE.reset(auth_token)
            CURRENT_PERMISSION_MODE.reset(perm_token)


class BearerAuthMiddleware(TunnelAuthMiddleware):
    """
    Backward-compatibility alias for BearerAuthMiddleware.
    """

    def __init__(self, app: Any, token: str, permission_mode: str = "read_only"):
        super().__init__(app, auth_provider=BearerAuthProvider(token=token), permission_mode=permission_mode)


class MwsTunnelManager:
    """
    Orchestrates the local uvicorn StreamableHTTP server, auth provider, and remote tunnel (cloudflared, ngrok, or direct).
    """

    def __init__(
        self,
        port: int = 8080,
        mode: str = "read_only",
        token: Optional[str] = None,
        auth_mode: str = "bearer",
        host: str = "127.0.0.1",
        workspace_dir: Optional[Path] = None,
        allow_sensitive_reads: bool = False,
        scope_filter: Optional[ToolScopeFilter] = None,
        provider: str = "cloudflare",
        domain: Optional[str] = None,
        public_url: Optional[str] = None,
        ssl_certfile: Optional[str] = None,
        ssl_keyfile: Optional[str] = None,
        oauth_issuer: Optional[str] = None,
        mfa_policy: Optional[str] = None,
        mfa_manager: Optional[TOTPManager] = None,
        refresh_policy: str = "rotating",
        client_refresh_policies: Optional[Dict[str, str]] = None,
        stateless_http: bool = False,
        allowed_origins: Optional[Sequence[str]] = None,
    ):
        if not isinstance(stateless_http, bool):
            raise ValueError("stateless_http must be a boolean.")
        self.port = port
        self.mode = mode.lower().strip()
        self.auth_mode = (auth_mode or "bearer").lower().strip()
        self.host = host
        self.workspace_dir = workspace_dir
        self.allow_sensitive_reads = allow_sensitive_reads
        self.allowed_origins = parse_allowed_cors_origins(allowed_origins)
        self.provider = (provider or "cloudflare").lower().strip()
        self.stateless_http = stateless_http
        self.domain = domain.strip() if isinstance(domain, str) and domain.strip() else None
        self.configured_public_url = public_url.rstrip("/") if isinstance(public_url, str) and public_url.strip() else None
        self.oauth_issuer: Optional[str] = (
            validate_oauth_issuer_url(oauth_issuer) if oauth_issuer is not None else None
        )
        self.ssl_certfile = ssl_certfile.strip() if isinstance(ssl_certfile, str) and ssl_certfile.strip() else None
        self.ssl_keyfile = ssl_keyfile.strip() if isinstance(ssl_keyfile, str) and ssl_keyfile.strip() else None
        if bool(self.ssl_certfile) != bool(self.ssl_keyfile):
            raise ValueError("Both ssl_certfile and ssl_keyfile must be provided together.")
        if self.ssl_certfile and not Path(self.ssl_certfile).is_file():
            raise FileNotFoundError(f"SSL certificate file not found: {self.ssl_certfile}")
        if self.ssl_keyfile:
            key_path_obj = Path(self.ssl_keyfile)
            if not key_path_obj.is_file():
                raise FileNotFoundError(f"SSL key file not found: {self.ssl_keyfile}")
            _verify_private_key_permissions(key_path_obj)
        # Ensure tunnel bridge always holds an explicit ToolScopeFilter instance (never uninitialized None)
        self.scope_filter = scope_filter if scope_filter is not None else ToolScopeFilter()

        # Initialize modular AuthProvider
        self.auth_provider = create_auth_provider(
            self.auth_mode,
            token=token,
            permission_mode=self.mode,
            allow_sensitive_reads=self.allow_sensitive_reads,
            public_url=self.configured_public_url,
            oauth_issuer=self.oauth_issuer,
            mfa_policy=mfa_policy,
            mfa_manager=mfa_manager,
            refresh_policy=refresh_policy,
            client_refresh_policies=client_refresh_policies,
        )

        # Enforce read_only if auth provider requires it (e.g. unauthenticated 'none' mode)
        if self.auth_provider.requires_read_only and self.mode != "read_only":
            logger.warning("Auth mode '%s' mandates 'read_only' permissions. Overriding mode to 'read_only'.", self.auth_mode)
            self.mode = "read_only"

        # Expose token property for backward compatibility (None in 'none' mode)
        self.token = getattr(self.auth_provider, "token", None)

        self._uvicorn_server: Optional[uvicorn.Server] = None
        self._uvicorn_thread: Optional[threading.Thread] = None
        self._cf_proc: Optional[subprocess.Popen] = None
        self._public_url: Optional[str] = None
        self._stop_event = threading.Event()
        self._proc_stdout_buffer: collections.deque[str] = collections.deque(maxlen=200)
        self._proc_stderr_buffer: collections.deque[str] = collections.deque(maxlen=200)
        self._proc_log_lock = threading.Lock()
        self._stdout_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None

    @staticmethod
    def is_cloudflared_installed() -> bool:
        """Check if cloudflared binary is discoverable in PATH."""
        return shutil.which("cloudflared") is not None

    @staticmethod
    def get_cloudflared_version() -> Optional[str]:
        """Return the installed cloudflared version string, or None if not found."""
        if not MwsTunnelManager.is_cloudflared_installed():
            return None
        try:
            res = subprocess.run(
                ["cloudflared", "--version"],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            if res.returncode == 0:
                first_line = res.stdout.strip().split("\n")[0]
                return first_line.replace("cloudflared version ", "v").split(" (")[0].strip()
        except Exception:
            pass
        return "Installed"

    @staticmethod
    def try_install_cloudflared() -> bool:
        """Attempt to install cloudflared using system package manager (winget on Windows, brew on macOS)."""
        if sys.platform == "win32":
            if shutil.which("winget"):
                try:
                    res = subprocess.run(
                        [
                            "winget",
                            "install",
                            "--id",
                            "Cloudflare.cloudflared",
                            "-e",
                            "--accept-source-agreements",
                            "--accept-package-agreements",
                        ],
                        timeout=180.0,
                    )
                    return res.returncode == 0
                except Exception:
                    return False
        elif sys.platform == "darwin":
            if shutil.which("brew"):
                try:
                    res = subprocess.run(["brew", "install", "cloudflared"], timeout=180.0)
                    return res.returncode == 0
                except Exception:
                    return False
        return False

    @staticmethod
    def is_ngrok_installed() -> bool:
        """Check if ngrok binary is discoverable in PATH."""
        return shutil.which("ngrok") is not None

    @staticmethod
    def has_ngrok_authtoken() -> bool:
        """Check if ngrok has an authtoken configured in env or ngrok.yml."""
        if os.environ.get("NGROK_AUTHTOKEN"):
            return True

        candidate_paths = []
        if sys.platform == "win32":
            local_app = os.environ.get("LOCALAPPDATA")
            if local_app:
                candidate_paths.append(Path(local_app) / "ngrok" / "ngrok.yml")
        elif sys.platform == "darwin":
            candidate_paths.append(Path.home() / "Library" / "Application Support" / "ngrok" / "ngrok.yml")
        else:
            xdg = os.environ.get("XDG_CONFIG_HOME")
            if xdg:
                candidate_paths.append(Path(xdg) / "ngrok" / "ngrok.yml")
            candidate_paths.append(Path.home() / ".config" / "ngrok" / "ngrok.yml")
        candidate_paths.append(Path.home() / ".ngrok2" / "ngrok.yml")

        for cfg_path in candidate_paths:
            if cfg_path.is_file():
                try:
                    content = cfg_path.read_text(encoding="utf-8", errors="ignore")
                    if re.search(r"^\s*authtoken\s*:\s*\S+", content, re.MULTILINE):
                        return True
                except OSError:
                    pass
        return False

    @staticmethod
    def configure_ngrok_authtoken(token: str) -> bool:
        """Persist ngrok authtoken using 'ngrok config add-authtoken'."""
        cleaned = (token or "").strip()
        if not cleaned or not MwsTunnelManager.is_ngrok_installed():
            return False
        try:
            res = subprocess.run(
                ["ngrok", "config", "add-authtoken", cleaned],
                capture_output=True,
                text=True,
                timeout=10.0,
            )
            return res.returncode == 0
        except Exception:
            return False

    @staticmethod
    def get_ngrok_version() -> Optional[str]:
        """Return the installed ngrok version string, or None if not found."""
        if not MwsTunnelManager.is_ngrok_installed():
            return None
        try:
            res = subprocess.run(
                ["ngrok", "version"],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            if res.returncode == 0:
                first_line = res.stdout.strip().split("\n")[0]
                return first_line.replace("ngrok version ", "v").strip()
        except Exception:
            pass
        return "Installed"

    @staticmethod
    def try_install_ngrok() -> bool:
        """Attempt to install ngrok using system package manager (winget on Windows, brew on macOS)."""
        if sys.platform == "win32":
            if shutil.which("winget"):
                try:
                    res = subprocess.run(
                        [
                            "winget",
                            "install",
                            "--id",
                            "Ngrok.Ngrok",
                            "-e",
                            "--accept-source-agreements",
                            "--accept-package-agreements",
                        ],
                        timeout=180.0,
                    )
                    return res.returncode == 0
                except Exception:
                    return False
        elif sys.platform == "darwin":
            if shutil.which("brew"):
                try:
                    res = subprocess.run(["brew", "install", "ngrok/ngrok/ngrok"], timeout=180.0)
                    return res.returncode == 0
                except Exception:
                    return False
        return False

    def _redact_and_buffer_line(self, stream_name: str, line: str) -> str:
        """Redact sensitive tokens from provider log output and append to a bounded ring buffer."""
        try:
            safe_line = redact_sensitive_data(line)
        except Exception:
            safe_line = "[log redaction failed]\n"
        if len(safe_line) > 4096:
            safe_line = safe_line[-4096:]
        with self._proc_log_lock:
            buf = self._proc_stdout_buffer if stream_name == "stdout" else self._proc_stderr_buffer
            buf.append(safe_line)
        return safe_line

    def _start_provider_drainers(
        self,
        proc: _ProcessWithPipes,
        line_queue: Optional["queue.Queue[Tuple[str, str]]"] = None,
        stop_queue_event: Optional[threading.Event] = None,
    ) -> None:
        """
        Continuously drain both stdout and stderr pipes on background daemon threads
        so provider logging never fills an OS pipe buffer and stalls the child process.
        """
        with self._proc_log_lock:
            self._proc_stdout_buffer.clear()
            self._proc_stderr_buffer.clear()

        def _drain_stream(stream: Optional[_ReadableStream], stream_name: str) -> None:
            if not stream:
                return
            try:
                while not self._stop_event.is_set():
                    try:
                        try:
                            chunk = stream.readline(65536)
                        except TypeError:
                            chunk = stream.readline()
                    except (ValueError, OSError, StopIteration):
                        break

                    if not chunk:
                        break
                    # Guard against unconfigured MagicMock streams returning MagicMock objects
                    if not isinstance(chunk, (str, bytes)):
                        break
                    if isinstance(chunk, bytes):
                        chunk = chunk.decode("utf-8", errors="replace")

                    safe_line = self._redact_and_buffer_line(stream_name, chunk)
                    if line_queue is not None and not (stop_queue_event and stop_queue_event.is_set()):
                        try:
                            line_queue.put_nowait((stream_name, safe_line))
                        except queue.Full:
                            pass
                        except Exception:
                            pass
            except Exception:
                pass

        self._stdout_thread = threading.Thread(
            target=_drain_stream,
            args=(getattr(proc, "stdout", None), "stdout"),
            name=f"mws-tunnel-{self.provider}-stdout",
            daemon=True,
        )
        self._stderr_thread = threading.Thread(
            target=_drain_stream,
            args=(getattr(proc, "stderr", None), "stderr"),
            name=f"mws-tunnel-{self.provider}-stderr",
            daemon=True,
        )
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _collect_provider_logs(self, proc: _ProcessWithPipes) -> str:
        """Collect buffered/remaining stdout & stderr logs safely when a provider exits or times out."""
        with self._proc_log_lock:
            lines = [l.strip() for l in list(self._proc_stdout_buffer) + list(self._proc_stderr_buffer) if l.strip()]

        if not lines:
            for stream in (getattr(proc, "stderr", None), getattr(proc, "stdout", None)):
                if stream:
                    try:
                        rem = stream.read()
                        if isinstance(rem, bytes):
                            rem = rem.decode("utf-8", errors="replace")
                        if isinstance(rem, str) and rem.strip():
                            try:
                                safe_rem = redact_sensitive_data(rem)
                            except Exception:
                                safe_rem = "[log redaction failed]"
                            lines.extend(safe_rem.strip().splitlines())
                    except Exception:
                        pass
        return "\n".join(lines[-50:]).strip()

    def start_local_bridge(self) -> None:
        """Launch uvicorn StreamableHTTP server with configured auth provider in a worker thread."""
        from mcp.server.transport_security import TransportSecuritySettings

        self._validate_mfa_readiness()

        if self.provider == "direct":
            allowed_hosts: List[str] = ["localhost:*", "127.0.0.1:*", "[::1]:*"]
            if self.configured_public_url:
                parsed = urlsplit(self.configured_public_url)
                if parsed.hostname:
                    allowed_hosts.extend([parsed.hostname, f"{parsed.hostname}:*"])
                if parsed.netloc and parsed.netloc not in allowed_hosts:
                    allowed_hosts.append(parsed.netloc)
            if self.oauth_issuer:
                issuer_parsed = urlsplit(self.oauth_issuer)
                if issuer_parsed.hostname:
                    allowed_hosts.extend([issuer_parsed.hostname, f"{issuer_parsed.hostname}:*"])
                if issuer_parsed.netloc and issuer_parsed.netloc not in allowed_hosts:
                    allowed_hosts.append(issuer_parsed.netloc)
            if self.host and self.host not in ("0.0.0.0", "::", ""):
                allowed_hosts.extend([self.host, f"{self.host}:*"])
            else:
                detected_ip = self._detect_local_ip()
                if detected_ip:
                    allowed_hosts.extend([detected_ip, f"{detected_ip}:*"])
            sec = TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=list(dict.fromkeys(allowed_hosts)),
            )
        else:
            # Disable DNS rebinding protections for reverse-proxy providers (Cloudflare / ngrok)
            # whose edge proxies rewrite incoming Host headers.
            sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
        import inspect

        app_kwargs: Dict[str, Any] = {"transport_security": sec}
        try:
            http_params = inspect.signature(mcp.streamable_http_app).parameters
            if "session_idle_timeout" in http_params:
                # Keep long-lived tunnel sessions (e.g. Gemini Connected Apps) from being
                # evicted after the 30-minute SDK default idle timeout.
                app_kwargs["session_idle_timeout"] = None
            if self.stateless_http:
                if "stateless_http" not in http_params:
                    raise RuntimeError(
                        "stateless_http=True was requested, but the installed MCP SDK "
                        "streamable_http_app() does not support the stateless_http parameter."
                    )
                app_kwargs["stateless_http"] = True
                logger.warning(
                    "Tunnel bridge started with stateless_http=True. Cross-request session context "
                    "(manage_context, session-scoped db/excel-db profiles, and terminal workspace defaults) "
                    "will not persist across HTTP requests; pass explicit tool arguments instead."
                )
        except (TypeError, ValueError) as exc:
            if self.stateless_http:
                raise RuntimeError(
                    "stateless_http=True was requested, but MCP SDK streamable_http_app() "
                    f"capabilities could not be inspected: {exc}"
                ) from exc
        base_app = mcp.streamable_http_app(**app_kwargs)
        base_app.add_middleware(
            TunnelAuthMiddleware,
            auth_provider=self.auth_provider,
            permission_mode=self.mode,
            scope_filter=self.scope_filter,
            allowed_origins=self.allowed_origins,
        )

        config_kwargs: Dict[str, Any] = {
            "app": base_app,
            "host": self.host,
            "port": self.port,
            "log_level": "warning",
            "access_log": False,
        }
        if self.ssl_certfile and self.ssl_keyfile:
            config_kwargs["ssl_certfile"] = self.ssl_certfile
            config_kwargs["ssl_keyfile"] = self.ssl_keyfile

        config = uvicorn.Config(**config_kwargs)
        server = uvicorn.Server(config)
        self._uvicorn_server = server

        def _runner():
            try:
                server.run()
            except Exception as e:
                logger.error("Uvicorn tunnel bridge exited with error: %s", e)

        self._uvicorn_thread = threading.Thread(target=_runner, name="mws-tunnel-bridge", daemon=True)
        self._uvicorn_thread.start()

        try:
            from mcp_win_stdio.server.process_pool import GLOBAL_POOL

            GLOBAL_POOL.start_background_reaper()
        except Exception:
            pass

        # Wait for listener to bind
        deadline = time.time() + 3.0
        while time.time() < deadline:
            if getattr(self._uvicorn_server, "started", False):
                break
            time.sleep(0.05)

        if not getattr(self._uvicorn_server, "started", False):
            raise RuntimeError(
                f"Failed to bind local tunnel bridge on {self.host}:{self.port} "
                "(port may already be in use by another application)."
            )

    def start_cloudflare_tunnel(self, timeout: float = 15.0) -> str:
        """
        Spawn cloudflared quick tunnel and parse the generated public trycloudflare.com URL.
        """
        self._validate_mfa_readiness()
        if not self.is_cloudflared_installed():
            raise FileNotFoundError(
                "cloudflared binary not found in PATH. "
                "Please install Cloudflare Tunnel CLI from: https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"
            )

        local_target = f"http://{self.host}:{self.port}"
        cmd = ["cloudflared", "tunnel", "--url", local_target]

        self._cf_proc = subprocess.Popen(
            cmd,
            stderr=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
            stdin=subprocess.DEVNULL,
        )

        discovered_url = None
        deadline = time.time() + timeout
        output_lines: List[str] = []

        if self._cf_proc.poll() is not None:
            full_log = self._collect_provider_logs(self._cf_proc)
            hint = ""
            if any(k in full_log.lower() for k in ("wsarecv", "connection was forcibly closed", "connection reset", "handshake")):
                hint = (
                    "\n\n💡 DIAGNOSIS: Connection to Cloudflare's quick tunnel service (api.trycloudflare.com) was reset.\n"
                    "   This occurs when an ISP or local firewall restricts *.trycloudflare.com via SNI inspection.\n"
                    "   Suggested remedies:\n"
                    "     • Enable a VPN or switch to an alternate internet connection (e.g. mobile hotspot).\n"
                    "     • Or run local MCP without a remote tunnel using: 'mws server'"
                )
            raise RuntimeError(
                f"cloudflared process terminated unexpectedly (exit code {self._cf_proc.poll()}):\n{full_log}{hint}"
            )

        line_queue: "queue.Queue[Tuple[str, str]]" = queue.Queue(maxsize=256)
        stop_queue_event = threading.Event()
        self._start_provider_drainers(self._cf_proc, line_queue=line_queue, stop_queue_event=stop_queue_event)

        try:
            while time.time() < deadline:
                try:
                    _, line = line_queue.get(timeout=0.05)
                    output_lines.append(line.strip())
                    m = re.search(r"https://([a-zA-Z0-9-]+)\.trycloudflare\.com", line)
                    if m:
                        subdomain = m.group(1).lower()
                        if subdomain != "api":
                            discovered_url = m.group(0)
                            break
                except queue.Empty:
                    if self._cf_proc.poll() is not None:
                        if self._stdout_thread:
                            self._stdout_thread.join(timeout=0.3)
                        if self._stderr_thread:
                            self._stderr_thread.join(timeout=0.3)
                        while not line_queue.empty():
                            _, rem_line = line_queue.get_nowait()
                            output_lines.append(rem_line.strip())
                        full_log = "\n".join(output_lines).strip() or self._collect_provider_logs(self._cf_proc)

                        hint = ""
                        if any(k in full_log.lower() for k in ("wsarecv", "connection was forcibly closed", "connection reset", "handshake")):
                            hint = (
                                "\n\n💡 DIAGNOSIS: Connection to Cloudflare's quick tunnel service (api.trycloudflare.com) was reset.\n"
                                "   This occurs when an ISP or local firewall restricts *.trycloudflare.com via SNI inspection.\n"
                                "   Suggested remedies:\n"
                                "     • Enable a VPN or switch to an alternate internet connection (e.g. mobile hotspot).\n"
                                "     • Or run local MCP without a remote tunnel using: 'mws server'"
                            )
                        raise RuntimeError(
                            f"cloudflared process terminated unexpectedly (exit code {self._cf_proc.poll()}):\n{full_log}{hint}"
                        )
        finally:
            stop_queue_event.set()

        if not discovered_url:
            self.stop()
            recent_logs = "\n".join(output_lines[-8:])
            raise TimeoutError(
                f"cloudflared did not produce a trycloudflare.com URL within {timeout}s.\nRecent logs:\n{recent_logs}"
            )

        self._public_url = discovered_url
        if hasattr(self.auth_provider, "set_public_url"):
            self.auth_provider.set_public_url(discovered_url)
        return discovered_url

    def start_ngrok_tunnel(self, timeout: float = 15.0) -> str:
        """
        Spawn ngrok HTTP tunnel and parse the generated public HTTPS URL from JSON logs.
        """
        self._validate_mfa_readiness()
        if not self.is_ngrok_installed():
            raise FileNotFoundError(
                "ngrok binary not found in PATH. "
                "Please install ngrok CLI from: https://ngrok.com/download"
            )

        local_target = f"{self.host}:{self.port}"
        cmd = ["ngrok", "http", local_target, "--log", "stdout", "--log-format", "json"]
        if self.domain:
            cmd.extend(["--domain", self.domain])

        self._cf_proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            stdin=subprocess.DEVNULL,
        )

        discovered_url = None
        deadline = time.time() + timeout
        output_lines: List[str] = []

        if self._cf_proc.poll() is not None:
            full_log = self._collect_provider_logs(self._cf_proc)
            hint = ""
            low_log = full_log.lower()
            if "err_ngrok_4018" in low_log or "authtoken" in low_log:
                hint = (
                    "\n\n💡 DIAGNOSIS: ngrok requires a free authtoken to start tunnels.\n"
                    "   1. Sign up / log in at https://dashboard.ngrok.com/get-started/your-authtoken\n"
                    "   2. Run: ngrok config add-authtoken <YOUR_TOKEN>\n"
                    "   3. Re-run: mws tunnel --type ngrok"
                )
            elif any(k in low_log for k in ("connection reset", "dial tcp", "eof", "timeout")):
                hint = (
                    "\n\n💡 DIAGNOSIS: ngrok could not connect to the ngrok edge network.\n"
                    "   Check your internet connection, proxy settings, or firewall rules."
                )
            raise RuntimeError(
                f"ngrok process terminated unexpectedly (exit code {self._cf_proc.poll()}):\n{full_log}{hint}"
            )

        line_queue: "queue.Queue[Tuple[str, str]]" = queue.Queue(maxsize=256)
        stop_queue_event = threading.Event()
        self._start_provider_drainers(self._cf_proc, line_queue=line_queue, stop_queue_event=stop_queue_event)

        try:
            while time.time() < deadline:
                try:
                    _, line = line_queue.get(timeout=0.05)
                    stripped = line.strip()
                    output_lines.append(stripped)
                    try:
                        data = json.loads(stripped)
                        url_val = data.get("url")
                        if isinstance(url_val, str) and url_val.startswith("https://"):
                            discovered_url = url_val.rstrip("/")
                            break
                    except (ValueError, TypeError):
                        m = re.search(r"https://[a-zA-Z0-9.-]+\.ngrok[-a-zA-Z0-9.]*", stripped)
                        if m:
                            discovered_url = m.group(0).rstrip("/")
                            break
                except queue.Empty:
                    if self._cf_proc.poll() is not None:
                        if self._stdout_thread:
                            self._stdout_thread.join(timeout=0.3)
                        if self._stderr_thread:
                            self._stderr_thread.join(timeout=0.3)
                        while not line_queue.empty():
                            _, rem_line = line_queue.get_nowait()
                            output_lines.append(rem_line.strip())
                        full_log = "\n".join(output_lines).strip() or self._collect_provider_logs(self._cf_proc)

                        hint = ""
                        low_log = full_log.lower()
                        if "err_ngrok_4018" in low_log or "authtoken" in low_log:
                            hint = (
                                "\n\n💡 DIAGNOSIS: ngrok requires a free authtoken to start tunnels.\n"
                                "   1. Sign up / log in at https://dashboard.ngrok.com/get-started/your-authtoken\n"
                                "   2. Run: ngrok config add-authtoken <YOUR_TOKEN>\n"
                                "   3. Re-run: mws tunnel --type ngrok"
                            )
                        elif any(k in low_log for k in ("connection reset", "dial tcp", "eof", "timeout")):
                            hint = (
                                "\n\n💡 DIAGNOSIS: ngrok could not connect to the ngrok edge network.\n"
                                "   Check your internet connection, proxy settings, or firewall rules."
                            )
                        raise RuntimeError(
                            f"ngrok process terminated unexpectedly (exit code {self._cf_proc.poll()}):\n{full_log}{hint}"
                        )
        finally:
            stop_queue_event.set()

        if not discovered_url:
            self.stop()
            recent_logs = "\n".join(output_lines[-8:])
            raise TimeoutError(
                f"ngrok did not produce a public HTTPS URL within {timeout}s.\nRecent logs:\n{recent_logs}"
            )

        self._public_url = discovered_url
        if hasattr(self.auth_provider, "set_public_url"):
            self.auth_provider.set_public_url(discovered_url)
        return discovered_url

    @staticmethod
    def _detect_local_ip() -> str:
        """Best-effort detection of the host's primary LAN IPv4 address."""
        import socket

        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("8.8.8.8", 80))
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127."):
                    return ip
        except Exception:
            pass
        return "127.0.0.1"

    def start_direct_tunnel(self, public_url: Optional[str] = None) -> str:
        """
        Configure direct HTTP/HTTPS exposure without a third-party tunnel binary.
        """
        self._validate_mfa_readiness()
        explicit = (public_url or self.configured_public_url or "").strip().rstrip("/")
        if explicit:
            resolved_url = explicit
        else:
            scheme = "https" if (self.ssl_certfile and self.ssl_keyfile) else "http"
            effective_host = self._detect_local_ip() if self.host in ("0.0.0.0", "::", "") else self.host
            resolved_url = f"{scheme}://{effective_host}:{self.port}"

        self._public_url = resolved_url
        if hasattr(self.auth_provider, "set_public_url"):
            self.auth_provider.set_public_url(resolved_url)
        return resolved_url

    def start_tunnel(self, timeout: float = 15.0) -> str:
        """Start the configured tunnel provider (cloudflare, ngrok, or direct)."""
        if self.provider == "ngrok":
            return self.start_ngrok_tunnel(timeout=timeout)
        if self.provider == "direct":
            return self.start_direct_tunnel()
        return self.start_cloudflare_tunnel(timeout=timeout)

    def _validate_mfa_readiness(self) -> None:
        """Fail closed before creating a local bridge or exposing a tunnel."""
        if self.auth_mode != "oauth":
            return

        from mcp_win_stdio.core.tunnel_auth.mfa import MFA_POLICY_PIN_ONLY, MFAPolicyError

        policy = getattr(self.auth_provider, "mfa_policy", None)
        if policy is None:
            raise MFAPolicyError("OAuth provider MFA policy is unavailable.")
        if policy == MFA_POLICY_PIN_ONLY:
            return

        mfa_manager = getattr(self.auth_provider, "mfa_manager", None)
        if mfa_manager is None:
            raise MFAPolicyError(f"MFA manager is unavailable for policy '{policy}'.")
        mfa_manager.validate_policy_readiness(policy)

    def get_client_config(self) -> Dict[str, Any]:
        """Generate ready-to-paste client JSON configurations for ChatGPT, Gemini, Claude, Cursor."""
        return self.auth_provider.get_client_config(self._public_url or "")

    def stop(self) -> None:
        """Gracefully shut down Cloudflare tunnel, local uvicorn bridge, and auth provider."""
        self._stop_event.set()

        try:
            from mcp_win_stdio.server.process_pool import GLOBAL_POOL

            GLOBAL_POOL.stop_background_reaper()
        except Exception:
            pass

        # Shutdown auth provider
        try:
            import asyncio
            try:
                loop = asyncio.get_running_loop()
                shutdown_task = loop.create_task(self.auth_provider.shutdown())
                self._shutdown_task = shutdown_task
                shutdown_task.add_done_callback(lambda _: setattr(self, "_shutdown_task", None))
            except RuntimeError:
                asyncio.run(self.auth_provider.shutdown())
        except Exception:
            pass

        if self._cf_proc:
            proc = self._cf_proc
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            for pipe in (getattr(proc, "stdin", None), getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
                if pipe and not getattr(pipe, "closed", True):
                    try:
                        pipe.close()
                    except Exception:
                        pass
            self._cf_proc = None

        for t_attr in ("_stdout_thread", "_stderr_thread"):
            t = getattr(self, t_attr, None)
            if t and t.is_alive() and threading.current_thread() is not t:
                t.join(timeout=1.0)
            setattr(self, t_attr, None)

        if self._uvicorn_server:
            try:
                self._uvicorn_server.should_exit = True
            except Exception:
                pass
            self._uvicorn_server = None

        if self._uvicorn_thread and self._uvicorn_thread.is_alive():
            self._uvicorn_thread.join(timeout=2)
            self._uvicorn_thread = None

    def wait(self) -> None:
        """Block until interrupted or stopped, actively monitoring tunnel health and auto-reconnecting if dropped."""
        provider_label = "ngrok" if self.provider == "ngrok" else "Cloudflare"
        try:
            while not self._stop_event.is_set():
                if self._cf_proc is not None and self._cf_proc.poll() is not None:
                    code = self._cf_proc.poll()
                    if not self._stop_event.is_set():
                        logger.warning(
                            "%s tunnel process terminated unexpectedly (exit code %s). "
                            "Local StreamableHTTP bridge remains active on %s:%s.",
                            provider_label, code, self.host, self.port,
                        )
                        # Attempt automatic tunnel recovery
                        try:
                            logger.info("Attempting automatic %s tunnel reconnection...", provider_label)
                            new_url = self.start_tunnel(timeout=10.0)
                            logger.info("Tunnel reconnected successfully at: %s", new_url)
                            print(f"\n🔄 {provider_label} tunnel automatically reconnected: {new_url}")
                        except Exception as rec_err:
                            logger.error("Tunnel auto-reconnection failed: %s", rec_err)
                            print(f"\n⚠️  {provider_label} tunnel dropped (code {code}). Reconnection attempt failed: {rec_err}")
                            break
                time.sleep(0.5)
        except (KeyboardInterrupt, SystemExit):
            pass
        finally:
            self.stop()
