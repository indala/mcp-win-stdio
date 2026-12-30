"""
Client ID Metadata Documents (CIMD) support for MWS OAuth 2.1 Authorization Server.
Implements IETF draft-ietf-oauth-client-id-metadata-document with strict SSRF
mitigations, DNS-pinned HTTP transport, bounded caching, and RFC 7523 private_key_jwt.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import math
import re
import socket
import ssl
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, AsyncIterator, Callable, Dict, List, Mapping, NotRequired, Optional, Tuple, Union

import httpcore
import httpx
import jwt
from jwt.algorithms import ECAlgorithm, OKPAlgorithm, RSAAlgorithm
from typing_extensions import TypedDict

MAX_CIMD_METADATA_BYTES = 5 * 1024  # 5 KB per IETF CIMD draft recommendation
MAX_JWKS_BYTES = 64 * 1024  # 64 KB for RSA/EC/EdDSA JWKS keysets
MAX_JWKS_KEYS = 32
DEFAULT_CONNECT_TIMEOUT_SECONDS = 3.0
DEFAULT_READ_TIMEOUT_SECONDS = 5.0
DEFAULT_REQUEST_TIMEOUT_SECONDS = 5.0
DEFAULT_CACHE_TTL_SECONDS = 300
MIN_DEFAULT_CACHE_TTL_SECONDS = 60
MAX_CACHE_TTL_SECONDS = 3600
MAX_CIMD_CACHE_ENTRIES = 256
MAX_JWKS_CACHE_ENTRIES = 128
MAX_CONCURRENT_FETCHES = 10

CLIENT_ASSERTION_TYPE_JWT_BEARER = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
ALLOWED_ASSERTION_ALGS = ("RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "EdDSA")
MAX_ASSERTION_LIFETIME_SECONDS = 300
ASSERTION_CLOCK_SKEW_SECONDS = 30
MIN_RSA_KEY_BITS = 2048
_EC_CURVE_TO_ALG = {"P-256": "ES256", "P-384": "ES384", "P-521": "ES512"}
_OKP_CURVES = frozenset({"Ed25519", "Ed448"})

CIMD_SUPPORTED_GRANT_TYPES = ("authorization_code", "refresh_token")
CIMD_SUPPORTED_RESPONSE_TYPES = ("code",)
CIMD_SUPPORTED_AUTH_METHODS = ("none", "private_key_jwt")
SYMMETRIC_AUTH_METHODS = frozenset({"client_secret_basic", "client_secret_post", "client_secret_jwt"})

# Explicit Python-version-independent IANA special-purpose IP deny lists (3.11 - 3.15).
PROHIBITED_IPV4_NETWORKS: Tuple[ipaddress.IPv4Network, ...] = (
    ipaddress.IPv4Network("0.0.0.0/8"),       # Unspecified / "This host"
    ipaddress.IPv4Network("10.0.0.0/8"),      # RFC 1918 private
    ipaddress.IPv4Network("100.64.0.0/10"),   # Shared Address Space / CGNAT
    ipaddress.IPv4Network("127.0.0.0/8"),     # Loopback
    ipaddress.IPv4Network("169.254.0.0/16"),  # Link-local / Cloud metadata
    ipaddress.IPv4Network("172.16.0.0/12"),   # RFC 1918 private
    ipaddress.IPv4Network("192.0.0.0/24"),    # IETF protocol assignments
    ipaddress.IPv4Network("192.0.2.0/24"),    # TEST-NET-1
    ipaddress.IPv4Network("192.88.99.0/24"),  # 6to4 relay anycast
    ipaddress.IPv4Network("192.168.0.0/16"),  # RFC 1918 private
    ipaddress.IPv4Network("198.18.0.0/15"),   # Benchmarking
    ipaddress.IPv4Network("198.51.100.0/24"), # TEST-NET-2
    ipaddress.IPv4Network("203.0.113.0/24"),  # TEST-NET-3
    ipaddress.IPv4Network("224.0.0.0/4"),     # Multicast
    ipaddress.IPv4Network("240.0.0.0/4"),     # Reserved & limited broadcast
)

PROHIBITED_IPV6_NETWORKS: Tuple[ipaddress.IPv6Network, ...] = (
    ipaddress.IPv6Network("::/128"),          # Unspecified
    ipaddress.IPv6Network("::1/128"),         # Loopback
    ipaddress.IPv6Network("::ffff:0:0/96"),   # IPv4-mapped (also unwrapped explicitly)
    ipaddress.IPv6Network("64:ff9b::/96"),    # NAT64 (embeds IPv4; SSRF vector)
    ipaddress.IPv6Network("64:ff9b:1::/48"),  # Local-use NAT64
    ipaddress.IPv6Network("100::/64"),        # Discard-Only
    ipaddress.IPv6Network("100:0:0:1::/64"),  # Dummy IPv6 Prefix
    ipaddress.IPv6Network("2001::/32"),       # Teredo transition
    ipaddress.IPv6Network("2001:2::/48"),     # Benchmarking
    ipaddress.IPv6Network("2001:5::/32"),     # EID Space for LISP
    ipaddress.IPv6Network("2001:10::/28"),    # Deprecated ORCHID
    ipaddress.IPv6Network("2001:db8::/32"),   # Documentation
    ipaddress.IPv6Network("2002::/16"),       # 6to4 transition (conservative SSRF block)
    ipaddress.IPv6Network("3fff::/20"),       # Documentation
    ipaddress.IPv6Network("5f00::/16"),       # Segment Routing (SRv6) SIDs
    ipaddress.IPv6Network("fc00::/7"),        # Unique Local Addresses (ULA)
    ipaddress.IPv6Network("fe80::/10"),       # Link-local
    ipaddress.IPv6Network("ff00::/8"),        # Multicast
)

# IANA 2001::/23 (IETF Protocol Assignments) is not globally reachable by default,
# except for explicitly designated globally-reachable allocations below.
_IETF_PROTOCOL_ASSIGNMENTS_V6 = ipaddress.IPv6Network("2001::/23")
IANA_2001_GLOBALLY_REACHABLE_EXCEPTIONS: Tuple[ipaddress.IPv6Network, ...] = (
    ipaddress.IPv6Network("2001:1::1/128"),   # Port Control Protocol Anycast
    ipaddress.IPv6Network("2001:1::2/128"),   # TURN Anycast
    ipaddress.IPv6Network("2001:1::3/128"),   # DNS-SD Service Registration Protocol Anycast
    ipaddress.IPv6Network("2001:3::/32"),     # AMT
    ipaddress.IPv6Network("2001:4:112::/48"), # AS112-v6
    ipaddress.IPv6Network("2001:20::/28"),    # ORCHIDv2
    ipaddress.IPv6Network("2001:30::/28"),    # Drone Remote ID Protocol (DRIP)
)

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


class CIMDError(RuntimeError):
    """Base error for CIMD resolution, validation, or SSRF rejection."""


class CIMDSSRFError(CIMDError):
    """Raised when a URL, DNS resolution, or IP destination violates SSRF policy."""


class CIMDFetchError(CIMDError):
    """Raised when outbound metadata/JWKS retrieval fails (timeout, status, size, content-type)."""


class CIMDValidationError(CIMDError):
    """Raised when a CIMD URL, metadata document, or JWKS payload fails validation."""


class CIMDClientRecord(TypedDict):
    """Validated CIMD client metadata record produced by `validate_cimd_metadata`."""

    client_id: str
    client_source: str
    client_domain: str
    client_name: str
    redirect_uris: List[str]
    grant_types: List[str]
    response_types: List[str]
    token_endpoint_auth_method: str
    token_endpoint_auth_methods_supported: List[str]
    jwks_uri: NotRequired[str]
    jwks: NotRequired[Dict[str, Any]]


def is_cimd_client_id(client_id: object) -> bool:
    """Return True if client_id looks like a URL-based client identifier (contains '://')."""
    return isinstance(client_id, str) and "://" in client_id


def validate_https_url(
    url: str,
    *,
    require_non_root_path: bool = True,
    allow_query: bool = False,
) -> urllib.parse.SplitResult:
    """
    Validate an HTTPS URL for CIMD or JWKS retrieval without normalizing the caller's string.
    Rejects non-HTTPS schemes, userinfo, fragments, dot segments, control characters,
    malformed authorities, and (by default) root-only paths and query strings.
    """
    if not isinstance(url, str) or not url or _CONTROL_CHAR_RE.search(url):
        raise CIMDValidationError("Client identifier URL is empty or contains control characters.")
    if any(ch.isspace() for ch in url):
        raise CIMDValidationError("Client identifier URL must not contain whitespace.")

    try:
        parsed = urllib.parse.urlsplit(url)
    except Exception as exc:
        raise CIMDValidationError(f"Malformed URL: {exc}") from exc

    if parsed.scheme != "https":
        raise CIMDSSRFError("URL scheme must be 'https'.")
    if not parsed.netloc or not parsed.hostname:
        raise CIMDValidationError("URL must include a valid host.")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise CIMDValidationError("URL must not contain userinfo.")
    if parsed.fragment:
        raise CIMDValidationError("URL must not contain a fragment.")
    if not allow_query and (parsed.query or "?" in url):
        raise CIMDValidationError("URL must not contain a query component.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise CIMDValidationError("URL contains an invalid port.") from exc
    if port is not None and not (1 <= port <= 65535):
        raise CIMDValidationError("URL port is out of range.")

    path = parsed.path or ""
    if require_non_root_path and path in ("", "/"):
        raise CIMDValidationError("CIMD client_id URL must include a non-root path.")

    for segment in path.split("/"):
        decoded = urllib.parse.unquote(segment)
        if segment in (".", "..") or decoded in (".", ".."):
            raise CIMDValidationError("URL path must not contain '.' or '..' segments.")

    return parsed


def is_prohibited_ip(ip_obj: Union[ipaddress.IPv4Address, ipaddress.IPv6Address]) -> bool:
    """
    Return True if ip_obj is prohibited for outbound CIMD/JWKS connections.
    Uses explicit IANA special-purpose network tables independently of Python's ip.is_global,
    with ip.is_global and related flags as additional defense-in-depth.
    """
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            return is_prohibited_ip(ip_obj.ipv4_mapped)
        if any(ip_obj in net for net in PROHIBITED_IPV6_NETWORKS):
            return True
        if ip_obj in _IETF_PROTOCOL_ASSIGNMENTS_V6:
            # Explicit IANA globally reachable exceptions take precedence over Python-version-specific is_global.
            if any(ip_obj in exc_net for exc_net in IANA_2001_GLOBALLY_REACHABLE_EXCEPTIONS):
                return False
            return True
    else:
        if any(ip_obj in net for net in PROHIBITED_IPV4_NETWORKS):
            return True

    if (
        not ip_obj.is_global
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return True
    return False


def validate_ip_string(ip_str: str) -> Union[ipaddress.IPv4Address, ipaddress.IPv6Address]:
    """Parse an IP address string (stripping any IPv6 zone ID) and reject prohibited ranges."""
    clean_ip = ip_str.split("%", 1)[0].strip("[]")
    try:
        ip_obj = ipaddress.ip_address(clean_ip)
    except ValueError as exc:
        raise CIMDSSRFError(f"Invalid IP address '{ip_str}': {exc}") from exc
    if is_prohibited_ip(ip_obj):
        raise CIMDSSRFError(f"Destination IP '{ip_obj}' is in a prohibited range.")
    return ip_obj


async def resolve_and_validate_host(host: str, port: int) -> str:
    """
    Resolve host once via getaddrinfo, validate EVERY returned A/AAAA record,
    and return the first validated IP string. Rejects if ANY record is prohibited.
    """
    clean_host = host.strip("[]")
    # Reject prohibited IP literals immediately before any DNS call
    try:
        literal_ip = ipaddress.ip_address(clean_host)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if is_prohibited_ip(literal_ip):
            raise CIMDSSRFError(f"Destination IP '{literal_ip}' is in a prohibited range.")
        return str(literal_ip)

    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(
            clean_host,
            port,
            family=socket.AF_UNSPEC,
            type=socket.SOCK_STREAM,
        )
    except OSError as exc:
        raise CIMDFetchError(f"DNS resolution failed for '{clean_host}': {exc}") from exc

    if not infos:
        raise CIMDFetchError(f"DNS resolution returned no addresses for '{clean_host}'.")

    validated_ips: List[str] = []
    for _family, _type, _proto, _canonname, sockaddr in infos:
        ip_str = str(sockaddr[0])
        ip_obj = validate_ip_string(ip_str)
        validated_ips.append(str(ip_obj))

    return validated_ips[0]


class _SSRFPinnedNetworkBackend(httpcore.AsyncNetworkBackend):
    """
    httpcore AsyncNetworkBackend that resolves DNS once, validates all A/AAAA results,
    and connects TCP directly to the validated IP while preserving original host for TLS SNI.
    """

    def __init__(self, inner: Optional[Any] = None) -> None:
        self._inner: Any = inner or httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: Optional[float] = None,
        local_address: Optional[str] = None,
        socket_options: Optional[Any] = None,
    ) -> httpcore.AsyncNetworkStream:
        pinned_ip = await resolve_and_validate_host(host, port)
        return await self._inner.connect_tcp(
            pinned_ip,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: Optional[float] = None,
        socket_options: Optional[Any] = None,
    ) -> httpcore.AsyncNetworkStream:
        raise CIMDSSRFError("Unix domain sockets are prohibited for CIMD/JWKS retrieval.")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class _AsyncCoreStream(httpx.AsyncByteStream):
    """Adapts an httpcore response stream to httpx.AsyncByteStream with guaranteed close."""

    def __init__(self, hc_response: httpcore.Response) -> None:
        self._hc_response = hc_response
        self._closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        try:
            async for chunk in self._hc_response.aiter_stream():
                yield chunk
        finally:
            await self.aclose()

    async def aclose(self) -> None:
        if not self._closed:
            self._closed = True
            await self._hc_response.aclose()


class _PinnedSSRFTransport(httpx.AsyncBaseTransport):
    """
    Public-API httpx.AsyncBaseTransport backed by httpcore.AsyncConnectionPool
    with DNS-pinned SSRF validation, no connection reuse across requests, and no retries.
    """

    def __init__(
        self,
        ssl_context: Optional[ssl.SSLContext] = None,
        network_backend: Optional[httpcore.AsyncNetworkBackend] = None,
        max_connections: int = 10,
    ) -> None:
        self._ssl_context = ssl_context or ssl.create_default_context()
        self._backend = network_backend or _SSRFPinnedNetworkBackend()
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=self._ssl_context,
            network_backend=self._backend,
            max_connections=max_connections,
            max_keepalive_connections=0,
            http1=True,
            http2=False,
            retries=0,
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        hc_req = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.raw_scheme,
                host=request.url.raw_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        hc_resp = await self._pool.handle_async_request(hc_req)
        try:
            return httpx.Response(
                status_code=hc_resp.status,
                headers=hc_resp.headers,
                stream=_AsyncCoreStream(hc_resp),
                extensions=hc_resp.extensions,
            )
        except BaseException:
            await hc_resp.aclose()
            raise

    async def aclose(self) -> None:
        await self._pool.aclose()


def _is_json_content_type(content_type: str) -> bool:
    """Accept application/json and application/*+json media types."""
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type == "application/json":
        return True
    if media_type.startswith("application/") and media_type.endswith("+json") and len(media_type) > len("application/+json"):
        return True
    return False


class _NonClosingTransport(httpx.AsyncBaseTransport):
    """Wraps a caller-owned transport so httpx.AsyncClient.__aexit__ does not close it."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        # Caller owns the lifecycle of the wrapped transport.
        return None


async def fetch_ssrf_safe_json(
    url: str,
    *,
    max_bytes: int = MAX_CIMD_METADATA_BYTES,
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT_SECONDS,
    read_timeout: float = DEFAULT_READ_TIMEOUT_SECONDS,
    total_timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
    require_non_root_path: bool = True,
    allow_query: bool = False,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    ssl_context: Optional[ssl.SSLContext] = None,
) -> Tuple[Dict[str, Any], httpx.Headers]:
    """
    Fetch a JSON object from an HTTPS URL using SSRF-safe DNS-pinned transport,
    a total request deadline, no redirects, no proxy env fallback, strict Content-Type,
    and streaming byte limit.
    """
    validate_https_url(url, require_non_root_path=require_non_root_path, allow_query=allow_query)

    owns_transport = transport is None
    owned_transport: Optional[httpx.AsyncBaseTransport] = (
        _PinnedSSRFTransport(ssl_context=ssl_context) if owns_transport else None
    )
    client_transport: httpx.AsyncBaseTransport = (
        owned_transport if owned_transport is not None else _NonClosingTransport(transport)  # type: ignore[arg-type]
    )
    timeout = httpx.Timeout(
        connect=connect_timeout,
        read=read_timeout,
        write=connect_timeout,
        pool=connect_timeout,
    )

    async def _perform_fetch() -> Tuple[Dict[str, Any], httpx.Headers]:
        async with httpx.AsyncClient(
            transport=client_transport,
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            async with client.stream(
                "GET",
                url,
                headers={"Accept": "application/json"},
            ) as response:
                if 300 <= response.status_code < 400:
                    raise CIMDFetchError(f"HTTP redirects are prohibited for CIMD/JWKS retrieval (status {response.status_code}).")
                if response.status_code != 200:
                    raise CIMDFetchError(f"Unexpected HTTP status {response.status_code} retrieving '{url}'.")

                content_type = response.headers.get("content-type", "")
                if not _is_json_content_type(content_type):
                    raise CIMDFetchError(f"Unsupported Content-Type '{content_type}' for '{url}'.")

                content_length = response.headers.get("content-length")
                if content_length is not None:
                    try:
                        if int(content_length) > max_bytes:
                            raise CIMDFetchError(f"Response Content-Length ({content_length}) exceeds {max_bytes} byte limit.")
                    except ValueError:
                        pass

                buf = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(buf) + len(chunk) > max_bytes:
                        raise CIMDFetchError(f"Response body exceeded {max_bytes} byte limit.")
                    buf.extend(chunk)

                try:
                    parsed = json.loads(buf.decode("utf-8"))
                except Exception as exc:
                    raise CIMDValidationError(f"Invalid JSON payload from '{url}': {exc}") from exc

                if not isinstance(parsed, dict):
                    raise CIMDValidationError(f"JSON payload from '{url}' must be a JSON object.")

                return parsed, response.headers

    try:
        return await asyncio.wait_for(_perform_fetch(), timeout=total_timeout)
    except CIMDError:
        raise
    except TimeoutError as exc:
        raise CIMDFetchError(f"Total request timeout ({total_timeout}s) exceeded retrieving '{url}': {exc}") from exc
    except (httpx.TimeoutException, httpcore.TimeoutException) as exc:
        raise CIMDFetchError(f"Timeout retrieving '{url}': {exc}") from exc
    except (httpx.HTTPError, httpcore.NetworkError, httpcore.ProtocolError, httpcore.ProxyError) as exc:
        raise CIMDFetchError(f"HTTP error retrieving '{url}': {exc}") from exc
    finally:
        if owned_transport is not None:
            await owned_transport.aclose()


def _to_ascii_hostname(hostname: str) -> str:
    """Convert a hostname to its ASCII/punycode representation for safe display."""
    try:
        return hostname.encode("idna").decode("ascii").lower()
    except Exception:
        return hostname.lower()


def _intersect_supported(declared: object, supported: Tuple[str, ...], field_name: str, required_member: str) -> List[str]:
    """Compute ordered intersection between client-declared and server-supported values."""
    if not isinstance(declared, list) or not declared or not all(isinstance(v, str) for v in declared):
        raise CIMDValidationError(f"'{field_name}' must be a non-empty list of strings.")
    intersection: List[str] = []
    for item in declared:
        if item in supported and item not in intersection:
            intersection.append(item)
    if not intersection or required_member not in intersection:
        raise CIMDValidationError(
            f"'{field_name}' intersection with server-supported values must include '{required_member}'."
        )
    return intersection


def resolve_client_auth_methods(doc: Mapping[str, object]) -> Tuple[str, List[str]]:
    """
    Resolve client token-endpoint authentication methods per IETF CIMD draft:
    - Prefer token_endpoint_auth_methods_supported (list).
    - If legacy singular token_endpoint_auth_method is also present, it MUST be in the plural list.
    - Use singular only when plural is absent.
    - Default to ['none'] when neither is present.
    - Reject symmetric-secret methods and unsupported methods.
    - Never downgrade 'private_key_jwt' to 'none'.
    """
    has_plural = "token_endpoint_auth_methods_supported" in doc
    has_singular = "token_endpoint_auth_method" in doc

    if has_plural:
        plural = doc["token_endpoint_auth_methods_supported"]
        if not isinstance(plural, list) or not plural or not all(isinstance(m, str) and m for m in plural):
            raise CIMDValidationError("'token_endpoint_auth_methods_supported' must be a non-empty list of strings.")
        if has_singular:
            singular = doc["token_endpoint_auth_method"]
            if not isinstance(singular, str) or singular not in plural:
                raise CIMDValidationError(
                    "'token_endpoint_auth_method' must be included in 'token_endpoint_auth_methods_supported'."
                )
        methods = list(dict.fromkeys(plural))
    elif has_singular:
        singular = doc["token_endpoint_auth_method"]
        if not isinstance(singular, str) or not singular:
            raise CIMDValidationError("'token_endpoint_auth_method' must be a non-empty string.")
        methods = [singular]
    else:
        methods = ["none"]

    for m in methods:
        if m in SYMMETRIC_AUTH_METHODS:
            raise CIMDValidationError(f"Symmetric auth method '{m}' is prohibited for public/CIMD metadata.")
        if m not in CIMD_SUPPORTED_AUTH_METHODS:
            raise CIMDValidationError(f"Unsupported token endpoint auth method '{m}'.")

    effective = "private_key_jwt" if "private_key_jwt" in methods else "none"
    return effective, methods


def _validate_informative_url(value: object, field_name: str) -> Optional[str]:
    """Validate optional informative URL fields without dereferencing them."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or _CONTROL_CHAR_RE.search(value):
        raise CIMDValidationError(f"Optional '{field_name}' must be a valid URL string.")
    parsed = urllib.parse.urlsplit(value.strip())
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise CIMDValidationError(f"Optional '{field_name}' must use https:// or http:// with a host.")
    return value.strip()


def validate_cimd_metadata(
    client_id: str,
    doc: Dict[str, Any],
    *,
    redirect_uri_validator: Callable[[str], bool],
    jwks_validator: Optional[Callable[[Any], Dict[str, Any]]] = None,
) -> CIMDClientRecord:
    """
    Validate a fetched CIMD metadata document against exact client_id, redirect_uris,
    grant/response intersections, auth methods, and JWKS/jwks_uri rules.
    """
    if not isinstance(doc, dict):
        raise CIMDValidationError("CIMD metadata must be a JSON object.")

    doc_client_id = doc.get("client_id")
    if not isinstance(doc_client_id, str) or doc_client_id != client_id:
        raise CIMDValidationError("Metadata 'client_id' must exactly match the requested CIMD URL.")

    redirect_uris = doc.get("redirect_uris")
    if not isinstance(redirect_uris, list) or not redirect_uris:
        raise CIMDValidationError("Metadata must include a non-empty 'redirect_uris' list.")
    validated_uris: List[str] = []
    for uri in redirect_uris:
        if (
            not isinstance(uri, str)
            or uri != uri.strip()
            or any(ch.isspace() for ch in uri)
            or not redirect_uri_validator(uri)
        ):
            raise CIMDValidationError(f"Invalid redirect_uri in CIMD metadata: {uri!r}")
        validated_uris.append(uri)

    raw_grants = doc.get("grant_types", ["authorization_code"])
    grant_types = _intersect_supported(raw_grants, CIMD_SUPPORTED_GRANT_TYPES, "grant_types", "authorization_code")

    raw_responses = doc.get("response_types", ["code"])
    response_types = _intersect_supported(raw_responses, CIMD_SUPPORTED_RESPONSE_TYPES, "response_types", "code")

    effective_auth_method, auth_methods = resolve_client_auth_methods(doc)

    has_jwks = "jwks" in doc and doc["jwks"] is not None
    has_jwks_uri = "jwks_uri" in doc and doc["jwks_uri"] is not None
    if has_jwks and has_jwks_uri:
        raise CIMDValidationError("Metadata must not specify both 'jwks' and 'jwks_uri'.")

    validated_jwks_uri: Optional[str] = None
    validated_jwks: Optional[Dict[str, Any]] = None
    if has_jwks_uri:
        jwks_uri_val = doc["jwks_uri"]
        if not isinstance(jwks_uri_val, str):
            raise CIMDValidationError("'jwks_uri' must be a string.")
        validate_https_url(jwks_uri_val, require_non_root_path=False, allow_query=False)
        validated_jwks_uri = jwks_uri_val
    if has_jwks:
        validator = jwks_validator or validate_jwks_payload
        validated_jwks = validator(doc["jwks"])

    if effective_auth_method == "private_key_jwt" and not (validated_jwks_uri or validated_jwks):
        raise CIMDValidationError("Clients declaring 'private_key_jwt' must provide 'jwks_uri' or 'jwks'.")

    # Validate optional informative URLs without dereferencing them
    for opt_url_field in ("client_uri", "logo_uri", "policy_uri", "tos_uri"):
        if opt_url_field in doc:
            _validate_informative_url(doc[opt_url_field], opt_url_field)

    parsed_cid = urllib.parse.urlsplit(client_id)
    ascii_domain = _to_ascii_hostname(parsed_cid.hostname or "")
    raw_name = doc.get("client_name")
    client_name = raw_name.strip()[:200] if isinstance(raw_name, str) and raw_name.strip() else ascii_domain

    record: CIMDClientRecord = {
        "client_id": client_id,
        "client_source": "cimd",
        "client_domain": ascii_domain,
        "client_name": client_name,
        "redirect_uris": validated_uris,
        "grant_types": grant_types,
        "response_types": response_types,
        "token_endpoint_auth_method": effective_auth_method,
        "token_endpoint_auth_methods_supported": auth_methods,
    }
    if validated_jwks_uri is not None:
        record["jwks_uri"] = validated_jwks_uri
    if validated_jwks is not None:
        record["jwks"] = validated_jwks
    return record


def parse_cache_ttl(
    headers: httpx.Headers,
    *,
    default_ttl: int = DEFAULT_CACHE_TTL_SECONDS,
    min_default_ttl: int = MIN_DEFAULT_CACHE_TTL_SECONDS,
    max_ttl: int = MAX_CACHE_TTL_SECONDS,
) -> Tuple[float, bool]:
    """
    Determine cache lifetime from HTTP Cache-Control and Age headers.
    Returns (ttl_seconds, must_evict_existing):
    - no-store or max-age<=0 -> (0.0, True) (evict any existing entry and do not cache)
    - no-cache -> (0.0, False) (requires revalidation on next use; do not serve stale)
    - explicit max-age=N -> min(max(0, N - age), max_ttl) (never inflate short max-age)
    - no explicit directive -> bounded default_ttl within [min_default_ttl, max_ttl]
    """
    cc_raw = headers.get("cache-control", "")
    directives: Dict[str, Optional[str]] = {}
    for part in cc_raw.split(","):
        token = part.strip()
        if not token:
            continue
        if "=" in token:
            k, v = token.split("=", 1)
            directives[k.strip().lower()] = v.strip().strip('"')
        else:
            directives[token.lower()] = None

    if "no-store" in directives:
        return 0.0, True

    if "no-cache" in directives:
        # no-cache requires revalidation even when a positive max-age is also present.
        return 0.0, False

    if "max-age" in directives:
        try:
            max_age_val = int(directives["max-age"] or "0")
        except ValueError:
            return 0.0, True
        if max_age_val <= 0:
            return 0.0, True

        age_val = 0
        age_raw = headers.get("age")
        if age_raw is not None:
            try:
                age_val = max(0, int(age_raw.strip()))
            except ValueError:
                age_val = 0

        remaining = max(0, max_age_val - age_val)
        if remaining <= 0:
            return 0.0, True
        return min(float(remaining), float(max_ttl)), False

    bounded_default = max(min_default_ttl, min(default_ttl, max_ttl))
    return float(bounded_default), False


@dataclass
class _CacheEntry:
    value: Dict[str, Any]
    cached_at: float
    expires_at: float


class CIMDResolver:
    """
    Bounded, single-flight, SSRF-safe resolver for CIMD client metadata and remote JWKS.
    """

    def __init__(
        self,
        *,
        redirect_uri_validator: Callable[[str], bool],
        jwks_validator: Optional[Callable[[Any], Dict[str, Any]]] = None,
        max_metadata_entries: int = MAX_CIMD_CACHE_ENTRIES,
        max_jwks_entries: int = MAX_JWKS_CACHE_ENTRIES,
        max_concurrent_fetches: int = MAX_CONCURRENT_FETCHES,
        default_cache_ttl: int = DEFAULT_CACHE_TTL_SECONDS,
        min_default_cache_ttl: int = MIN_DEFAULT_CACHE_TTL_SECONDS,
        max_cache_ttl: int = MAX_CACHE_TTL_SECONDS,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        ssl_context: Optional[ssl.SSLContext] = None,
        now_fn: Callable[[], float] = time.time,
    ) -> None:
        self._redirect_uri_validator = redirect_uri_validator
        self._jwks_validator = jwks_validator or validate_jwks_payload
        self._max_metadata_entries = max_metadata_entries
        self._max_jwks_entries = max_jwks_entries
        self._semaphore = asyncio.Semaphore(max_concurrent_fetches)
        self._default_cache_ttl = default_cache_ttl
        self._min_default_cache_ttl = min_default_cache_ttl
        self._max_cache_ttl = max_cache_ttl
        self._transport = transport
        self._ssl_context = ssl_context
        self._now_fn = now_fn

        self._metadata_cache: Dict[str, _CacheEntry] = {}
        self._jwks_cache: Dict[str, _CacheEntry] = {}
        self._in_flight: Dict[str, asyncio.Task[Dict[str, Any]]] = {}

    @staticmethod
    def _evict_if_needed(cache: Dict[str, _CacheEntry], max_entries: int, now: float) -> None:
        expired = [k for k, entry in cache.items() if now >= entry.expires_at]
        for k in expired:
            cache.pop(k, None)
        while len(cache) >= max_entries:
            oldest_key = min(cache.keys(), key=lambda k: cache[k].cached_at)
            cache.pop(oldest_key, None)

    async def _single_flight(
        self,
        flight_key: str,
        coro_factory: Callable[[], Any],
    ) -> Dict[str, Any]:
        task = self._in_flight.get(flight_key)
        if task is None:
            task = asyncio.create_task(coro_factory())
            self._in_flight[flight_key] = task
        try:
            return await asyncio.shield(task)
        finally:
            if self._in_flight.get(flight_key) is task and task.done():
                self._in_flight.pop(flight_key, None)

    async def resolve_client(self, client_id: str, *, force_refresh: bool = False) -> Dict[str, Any]:
        """Resolve and validate a CIMD client metadata document with bounded caching & single-flight."""
        validate_https_url(client_id, require_non_root_path=True, allow_query=False)
        now = self._now_fn()
        if not force_refresh:
            cached = self._metadata_cache.get(client_id)
            if cached is not None and now < cached.expires_at:
                return dict(cached.value)

        async def _fetch_and_store() -> Dict[str, Any]:
            async with self._semaphore:
                raw_doc, headers = await fetch_ssrf_safe_json(
                    client_id,
                    max_bytes=MAX_CIMD_METADATA_BYTES,
                    require_non_root_path=True,
                    allow_query=False,
                    transport=self._transport,
                    ssl_context=self._ssl_context,
                )
            record = validate_cimd_metadata(
                client_id,
                raw_doc,
                redirect_uri_validator=self._redirect_uri_validator,
                jwks_validator=self._jwks_validator,
            )
            fetch_now = self._now_fn()
            ttl, must_evict = parse_cache_ttl(
                headers,
                default_ttl=self._default_cache_ttl,
                min_default_ttl=self._min_default_cache_ttl,
                max_ttl=self._max_cache_ttl,
            )
            if must_evict or ttl <= 0.0:
                self._metadata_cache.pop(client_id, None)
            else:
                self._evict_if_needed(self._metadata_cache, self._max_metadata_entries, fetch_now)
                self._metadata_cache[client_id] = _CacheEntry(
                    value=dict(record),
                    cached_at=fetch_now,
                    expires_at=fetch_now + ttl,
                )
            return dict(record)

        return await self._single_flight(f"meta:{client_id}", _fetch_and_store)

    async def resolve_jwks(self, jwks_uri: str, *, force_refresh: bool = False) -> Dict[str, Any]:
        """Resolve and validate a remote JWKS document with bounded caching & single-flight."""
        validate_https_url(jwks_uri, require_non_root_path=False, allow_query=False)
        now = self._now_fn()
        if not force_refresh:
            cached = self._jwks_cache.get(jwks_uri)
            if cached is not None and now < cached.expires_at:
                return dict(cached.value)

        async def _fetch_and_store() -> Dict[str, Any]:
            async with self._semaphore:
                raw_jwks, headers = await fetch_ssrf_safe_json(
                    jwks_uri,
                    max_bytes=MAX_JWKS_BYTES,
                    require_non_root_path=False,
                    allow_query=False,
                    transport=self._transport,
                    ssl_context=self._ssl_context,
                )
            if self._jwks_validator is not None:
                validated = self._jwks_validator(raw_jwks)
            elif not isinstance(raw_jwks, dict) or not isinstance(raw_jwks.get("keys"), list) or not raw_jwks["keys"]:
                raise CIMDValidationError("JWKS payload must contain a non-empty 'keys' list.")
            else:
                validated = raw_jwks

            fetch_now = self._now_fn()
            ttl, must_evict = parse_cache_ttl(
                headers,
                default_ttl=self._default_cache_ttl,
                min_default_ttl=self._min_default_cache_ttl,
                max_ttl=self._max_cache_ttl,
            )
            if must_evict or ttl <= 0.0:
                self._jwks_cache.pop(jwks_uri, None)
            else:
                self._evict_if_needed(self._jwks_cache, self._max_jwks_entries, fetch_now)
                self._jwks_cache[jwks_uri] = _CacheEntry(
                    value=dict(validated),
                    cached_at=fetch_now,
                    expires_at=fetch_now + ttl,
                )
            return dict(validated)

        return await self._single_flight(f"jwks:{jwks_uri}", _fetch_and_store)


_PRIVATE_JWK_PARAMS: Dict[str, frozenset[str]] = {
    "RSA": frozenset({"d", "p", "q", "dp", "dq", "qi", "oth"}),
    "EC": frozenset({"d"}),
    "OKP": frozenset({"d"}),
}


def _load_and_validate_jwk(jwk: Any) -> Tuple[Any, str, Optional[str]]:
    """
    Validate a single public JWK dict for asymmetric signature verification.
    Rejects private key parameters and inconsistent key_ops.
    Returns (public_key_obj, expected_or_empty_alg, kid).
    """
    if not isinstance(jwk, dict):
        raise CIMDValidationError("Each JWK entry must be a JSON object.")

    kty = jwk.get("kty")
    if kty not in ("RSA", "EC", "OKP"):
        raise CIMDValidationError(f"Unsupported or symmetric JWK kty '{kty}'; only RSA, EC, and OKP are allowed.")

    private_fields = sorted(param for param in (_PRIVATE_JWK_PARAMS[kty] | {"k"}) if param in jwk)
    if private_fields:
        raise CIMDValidationError(
            f"Public JWK must not contain private key parameters: {', '.join(private_fields)}."
        )

    use = jwk.get("use")
    if use is not None and use != "sig":
        raise CIMDValidationError(f"JWK 'use' must be 'sig', got {use!r}.")

    key_ops = jwk.get("key_ops")
    if key_ops is not None:
        if (
            not isinstance(key_ops, list)
            or not key_ops
            or any(not isinstance(op, str) for op in key_ops)
            or set(key_ops) != {"verify"}
            or len(key_ops) != len(set(key_ops))
        ):
            raise CIMDValidationError("JWK 'key_ops' must only contain 'verify' when specified.")

    kid = jwk.get("kid")
    if kid is not None and (not isinstance(kid, str) or not kid):
        raise CIMDValidationError("JWK 'kid' must be a non-empty string when specified.")

    alg = jwk.get("alg")
    if alg is not None and (not isinstance(alg, str) or alg not in ALLOWED_ASSERTION_ALGS):
        raise CIMDValidationError(f"Unsupported JWK 'alg': {alg!r}.")

    try:
        jwk_json = json.dumps(jwk)
        if kty == "RSA":
            if alg is not None and not alg.startswith("RS"):
                raise CIMDValidationError(f"RSA JWK cannot declare algorithm '{alg}'.")
            pub_key = RSAAlgorithm.from_jwk(jwk_json)
            if getattr(pub_key, "key_size", 0) < MIN_RSA_KEY_BITS:
                raise CIMDValidationError(f"RSA key size must be at least {MIN_RSA_KEY_BITS} bits.")
            return pub_key, alg or "", kid

        if kty == "EC":
            crv = jwk.get("crv")
            expected_alg = _EC_CURVE_TO_ALG.get(crv) if isinstance(crv, str) else None
            if expected_alg is None:
                raise CIMDValidationError(f"Unsupported EC curve '{crv}'.")
            if alg is not None and alg != expected_alg:
                raise CIMDValidationError(f"EC curve '{crv}' requires algorithm '{expected_alg}', got '{alg}'.")
            pub_key = ECAlgorithm.from_jwk(jwk_json)
            return pub_key, expected_alg, kid

        # kty == "OKP"
        crv = jwk.get("crv")
        if crv not in _OKP_CURVES:
            raise CIMDValidationError(f"Unsupported OKP curve '{crv}'.")
        if alg is not None and alg != "EdDSA":
            raise CIMDValidationError(f"OKP curve '{crv}' requires algorithm 'EdDSA', got '{alg}'.")
        pub_key = OKPAlgorithm.from_jwk(jwk_json)
        return pub_key, "EdDSA", kid
    except CIMDValidationError:
        raise
    except Exception as exc:
        raise CIMDValidationError(f"Invalid JWK material: {exc}") from exc


def validate_jwks_payload(raw_jwks: object) -> Dict[str, Any]:
    """Validate an inline or remote JWKS object and all contained asymmetric signing keys."""
    if not isinstance(raw_jwks, dict):
        raise CIMDValidationError("JWKS must be a JSON object.")
    keys = raw_jwks.get("keys")
    if not isinstance(keys, list) or not keys:
        raise CIMDValidationError("JWKS must contain a non-empty 'keys' list.")
    if len(keys) > MAX_JWKS_KEYS:
        raise CIMDValidationError(f"JWKS exceeds maximum supported key count ({MAX_JWKS_KEYS}).")

    for jwk in keys:
        _load_and_validate_jwk(jwk)

    return {"keys": [dict(k) for k in keys]}


def _alg_matches_jwk(alg: str, jwk: Dict[str, Any], required_alg: str) -> bool:
    """Return True if JWT header `alg` is compatible with the candidate JWK."""
    if required_alg and alg != required_alg:
        return False
    kty = jwk.get("kty")
    if kty == "RSA":
        return alg in ("RS256", "RS384", "RS512")
    if kty == "EC":
        crv = jwk.get("crv")
        return isinstance(crv, str) and alg == _EC_CURVE_TO_ALG.get(crv)
    if kty == "OKP":
        return alg == "EdDSA"
    return False


def verify_client_assertion(
    assertion: str,
    *,
    client_id: str,
    token_endpoint_url: str,
    jwks: Dict[str, Any],
    now: Optional[float] = None,
    max_lifetime_seconds: int = MAX_ASSERTION_LIFETIME_SECONDS,
    clock_skew_seconds: int = ASSERTION_CLOCK_SKEW_SECONDS,
) -> Tuple[str, float]:
    """
    Verify an RFC 7523 private_key_jwt client assertion against a validated JWKS.
    Returns (replay_key_sha256, exp_timestamp) for atomic cross-process jti persistence.
    """
    if not isinstance(assertion, str) or not assertion:
        raise CIMDValidationError("client_assertion must be a non-empty JWT string.")

    try:
        header = jwt.get_unverified_header(assertion)
    except Exception as exc:
        raise CIMDValidationError(f"Malformed client_assertion header: {exc}") from exc

    alg = header.get("alg")
    if not isinstance(alg, str) or alg not in ALLOWED_ASSERTION_ALGS:
        raise CIMDValidationError(f"Unsupported or disallowed client_assertion algorithm: {alg!r}.")

    typ = header.get("typ")
    if typ is not None:
        if not isinstance(typ, str) or typ.lower() not in ("jwt", "client-authentication+jwt"):
            raise CIMDValidationError(f"Unsupported client_assertion typ: {typ!r}.")

    kid = header.get("kid")
    keys = jwks.get("keys", [])
    if not keys:
        raise CIMDValidationError("Client JWKS contains no keys.")

    if kid is not None:
        if not isinstance(kid, str) or not kid:
            raise CIMDValidationError("client_assertion 'kid' header must be a non-empty string.")
        candidates = [k for k in keys if k.get("kid") == kid]
        if not candidates:
            raise CIMDValidationError(f"No JWKS key matches kid '{kid}'.")
    else:
        if len(keys) > 1:
            raise CIMDValidationError("client_assertion must specify 'kid' when JWKS has multiple keys.")
        candidates = keys

    payload: Optional[Dict[str, Any]] = None
    last_err: Optional[Exception] = None
    for jwk in candidates:
        pub_key, required_alg, _ = _load_and_validate_jwk(jwk)
        if not _alg_matches_jwk(alg, jwk, required_alg):
            continue
        try:
            payload = jwt.decode(
                assertion,
                key=pub_key,
                algorithms=[alg],
                options={
                    "verify_signature": True,
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                    "verify_aud": False,
                    "require": ["iss", "sub", "aud", "exp", "iat", "jti"],
                },
            )
            break
        except Exception as exc:
            last_err = exc

    if payload is None:
        raise CIMDValidationError(f"client_assertion signature verification failed: {last_err or 'no compatible key'}.")

    if payload.get("iss") != client_id or payload.get("sub") != client_id:
        raise CIMDValidationError("client_assertion 'iss' and 'sub' must both equal client_id.")

    aud = payload.get("aud")
    aud_valid = (aud == token_endpoint_url) or (isinstance(aud, list) and token_endpoint_url in aud)
    if not aud_valid:
        raise CIMDValidationError("client_assertion 'aud' does not match the token endpoint URL.")

    exp = payload.get("exp")
    iat = payload.get("iat")
    if (
        isinstance(exp, bool)
        or isinstance(iat, bool)
        or not isinstance(exp, (int, float))
        or not isinstance(iat, (int, float))
        or not math.isfinite(exp)
        or not math.isfinite(iat)
    ):
        raise CIMDValidationError("client_assertion 'exp' and 'iat' must be finite numbers.")

    if exp <= iat:
        raise CIMDValidationError("client_assertion 'exp' must be greater than 'iat'.")
    if (exp - iat) > max_lifetime_seconds:
        raise CIMDValidationError(f"client_assertion lifetime exceeds {max_lifetime_seconds}s maximum.")

    check_now = time.time() if now is None else now
    if iat > check_now + clock_skew_seconds:
        raise CIMDValidationError("client_assertion 'iat' is too far in the future.")
    if check_now - clock_skew_seconds >= exp:
        raise CIMDValidationError("client_assertion has expired.")

    if "nbf" in payload:
        nbf = payload["nbf"]
        if isinstance(nbf, bool) or not isinstance(nbf, (int, float)) or not math.isfinite(nbf):
            raise CIMDValidationError("client_assertion 'nbf' must be a finite number.")
        if check_now + clock_skew_seconds < nbf:
            raise CIMDValidationError("client_assertion is not yet valid ('nbf').")

    jti = payload.get("jti")
    if not isinstance(jti, str) or not jti or len(jti) > 256:
        raise CIMDValidationError("client_assertion 'jti' must be a non-empty string (<= 256 chars).")

    replay_key = hashlib.sha256(f"{client_id}\0{jti}".encode("utf-8")).hexdigest()
    return replay_key, float(exp)
