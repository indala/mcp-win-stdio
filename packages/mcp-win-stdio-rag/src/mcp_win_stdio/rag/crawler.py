#!/usr/bin/env python3
"""
Playwright-powered Automated Section-Aware Documentation Crawler and Link Graph Builder.
Supports Single-Page API docs with Anchor ID deep-links (e.g. Zenodo, Slate, Redoc).
"""

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import re
import secrets
import socket
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import SplitResult, urljoin, urlparse, urlsplit

import networkx as nx
from playwright.async_api import async_playwright

from mcp_win_stdio.core.tunnel_auth.cimd import (
    CIMDSSRFError,
    is_prohibited_ip,
    validate_ip_string,
)

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_MAX_REDIRECTS = 5
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_MAX_PROXY_LINE_BYTES = 16 * 1024
_MAX_PROXY_HEADERS = 128
_MAX_PROXY_HEADER_BYTES = 64 * 1024
_PROXY_IO_TIMEOUT = 15.0
_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "upgrade",
    }
)

ConnectorFn = Callable[[str, int], Awaitable[Tuple[asyncio.StreamReader, asyncio.StreamWriter]]]
DNSResolverFn = Callable[..., List[Any]]


class CrawlerSSRFError(ValueError):
    """Raised when a crawl URL, redirect target, subresource, or DNS result violates SSRF policy."""


def _parse_alternate_ipv4(host: str) -> Optional[ipaddress.IPv4Address]:
    """Parse non-canonical decimal/octal/hex/short-form IPv4 literals browsers accept.

    Returns an IPv4Address when ``host`` looks like a numeric IPv4 representation
    (e.g. ``2130706433``, ``0x7f000001``, ``0177.0.0.1``, ``127.1``), else None.
    Raises CrawlerSSRFError for malformed numeric-looking IPv4 literals.
    """
    parts = host.split(".")
    if not parts or len(parts) > 4:
        return None
    if not all(parts):
        # Trailing dot is valid FQDN syntax; strip one trailing dot before checking
        if len(parts) > 1 and parts[-1] == "" and all(parts[:-1]):
            parts = parts[:-1]
        else:
            return None

    # Only treat as numeric IPv4 if every part matches decimal, 0x hex, or 0-prefixed octal syntax
    parsed_parts: List[int] = []
    for part in parts:
        try:
            if part.lower().startswith("0x"):
                val = int(part, 16)
            elif len(part) > 1 and part.startswith("0") and all(c in "01234567" for c in part):
                val = int(part, 8)
            elif part.isdigit():
                val = int(part, 10)
            else:
                return None
        except ValueError:
            return None
        if val < 0:
            raise CrawlerSSRFError(f"Malformed numeric IPv4 host '{host}'.")
        parsed_parts.append(val)

    # Combine per WHATWG IPv4 parser rules
    if len(parsed_parts) == 1:
        ip_int = parsed_parts[0]
        if ip_int > 0xFFFFFFFF:
            raise CrawlerSSRFError(f"Out-of-range numeric IPv4 host '{host}'.")
    else:
        for p in parsed_parts[:-1]:
            if p > 255:
                raise CrawlerSSRFError(f"Out-of-range numeric IPv4 octet in '{host}'.")
        last_bits = 8 * (5 - len(parsed_parts))
        if parsed_parts[-1] >= (1 << last_bits):
            raise CrawlerSSRFError(f"Out-of-range numeric IPv4 host '{host}'.")
        ip_int = parsed_parts[-1]
        for idx, p in enumerate(parsed_parts[:-1]):
            ip_int |= p << (8 * (3 - idx))

    return ipaddress.IPv4Address(ip_int)


def _effective_port(parsed: SplitResult) -> int:
    if parsed.port is not None:
        return parsed.port
    return 443 if parsed.scheme.lower() == "https" else 80


def validate_crawl_url(url: str) -> SplitResult:
    """Validate URL syntax, scheme, authority, and literal IP safety for crawling."""
    if not isinstance(url, str) or not url or _CONTROL_CHAR_RE.search(url):
        raise CrawlerSSRFError("Crawl URL is empty or contains control characters.")
    if any(ch.isspace() for ch in url):
        raise CrawlerSSRFError("Crawl URL must not contain whitespace.")
    if "\\" in url:
        raise CrawlerSSRFError("Crawl URL must not contain backslashes.")

    try:
        parsed = urlsplit(url)
    except Exception as exc:
        raise CrawlerSSRFError(f"Malformed crawl URL: {exc}") from exc

    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise CrawlerSSRFError(f"Unsupported URL scheme '{parsed.scheme}'; only http and https are allowed.")
    if not parsed.netloc or not parsed.hostname:
        raise CrawlerSSRFError("Crawl URL must include a valid host.")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise CrawlerSSRFError("Crawl URL must not contain embedded credentials or userinfo.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise CrawlerSSRFError("Crawl URL contains an invalid port.") from exc
    if port is not None and not (1 <= port <= 65535):
        raise CrawlerSSRFError("Crawl URL port is out of range.")

    raw_host = parsed.hostname.strip()
    if "%" in raw_host:
        raise CrawlerSSRFError("IPv6 zone identifiers are not permitted in crawl URLs.")

    clean_host = raw_host.strip("[]").rstrip(".").lower()
    if not clean_host:
        raise CrawlerSSRFError("Crawl URL host is empty.")
    if clean_host == "localhost" or clean_host.endswith(".localhost"):
        raise CrawlerSSRFError(f"Localhost destination '{clean_host}' is prohibited.")

    # Reject alternate numeric IPv4 encodings (decimal/octal/hex/short-form) if prohibited
    alt_v4 = _parse_alternate_ipv4(raw_host)
    if alt_v4 is not None:
        if is_prohibited_ip(alt_v4):
            raise CrawlerSSRFError(f"Destination IP '{alt_v4}' (from '{raw_host}') is in a prohibited range.")
        if raw_host != str(alt_v4):
            raise CrawlerSSRFError(
                f"Non-canonical numeric IPv4 host '{raw_host}' is prohibited; use canonical dotted-quad form."
            )

    # Check standard IPv4 / IPv6 literals directly
    try:
        literal_ip = ipaddress.ip_address(clean_host)
    except ValueError:
        literal_ip = None
    if literal_ip is not None and is_prohibited_ip(literal_ip):
        raise CrawlerSSRFError(f"Destination IP '{literal_ip}' is in a prohibited range.")

    return parsed


def resolve_and_validate_destination(
    url: str,
    *,
    allowed_origin: Optional[Tuple[str, int]] = None,
    pinned_ips: Optional[Dict[Tuple[str, int], Set[str]]] = None,
    dns_resolver: Optional[DNSResolverFn] = None,
) -> List[str]:
    """Validate URL, optional origin boundary, and EVERY DNS-resolved IP address.

    Fails closed if DNS resolution fails, returns no records, resolves to any
    prohibited/special-use IP, or mutates to an unapproved IP relative to an
    earlier validated resolution for the same host/port.
    """
    parsed = validate_crawl_url(url)
    assert parsed.hostname is not None
    clean_host = parsed.hostname.strip().strip("[]").rstrip(".").lower()
    port = _effective_port(parsed)

    if allowed_origin is not None:
        allowed_host, allowed_port = allowed_origin
        if clean_host != allowed_host or port != allowed_port:
            raise CrawlerSSRFError(
                f"Cross-origin navigation blocked: '{clean_host}:{port}' does not match "
                f"allowed origin '{allowed_host}:{allowed_port}'."
            )

    # Literal IP fast-path (already checked against is_prohibited_ip in validate_crawl_url)
    try:
        literal_ip = ipaddress.ip_address(clean_host)
    except ValueError:
        literal_ip = None
    if literal_ip is not None:
        return [str(literal_ip)]

    resolver = dns_resolver or socket.getaddrinfo
    try:
        infos = resolver(
            clean_host,
            port,
            family=socket.AF_UNSPEC,
            type=socket.SOCK_STREAM,
        )
    except OSError as exc:
        raise CrawlerSSRFError(f"DNS resolution failed for '{clean_host}': {exc}") from exc

    if not infos:
        raise CrawlerSSRFError(f"DNS resolution returned no addresses for '{clean_host}'.")

    resolved_ips: List[str] = []
    for _family, _type, _proto, _canonname, sockaddr in infos:
        ip_str = str(sockaddr[0])
        try:
            validated_ip = validate_ip_string(ip_str)
        except CIMDSSRFError as exc:
            raise CrawlerSSRFError(str(exc)) from exc
        resolved_ips.append(str(validated_ip))

    # Pin validated IP set per (host, port) for the crawl session
    ip_set = set(resolved_ips)
    if pinned_ips is not None:
        key = (clean_host, port)
        previous = pinned_ips.get(key)
        if previous is None:
            pinned_ips[key] = ip_set
        elif not ip_set.issubset(previous):
            raise CrawlerSSRFError(
                f"DNS resolution changed for '{clean_host}:{port}' (possible DNS rebinding)."
            )

    return resolved_ips


def _parse_connect_authority(target: str) -> Tuple[str, int]:
    """Parse ``host:port`` authority from an HTTP CONNECT request target."""
    if not target or any(ch.isspace() for ch in target) or _CONTROL_CHAR_RE.search(target):
        raise CrawlerSSRFError("Malformed CONNECT authority.")
    if "@" in target or "/" in target or "\\" in target:
        raise CrawlerSSRFError("Invalid characters in CONNECT authority.")
    if target.startswith("["):
        end_bracket = target.find("]")
        if end_bracket == -1 or end_bracket + 1 >= len(target) or target[end_bracket + 1] != ":":
            raise CrawlerSSRFError("Malformed IPv6 CONNECT authority.")
        host = target[: end_bracket + 1]
        port_str = target[end_bracket + 2 :]
    else:
        host, sep, port_str = target.rpartition(":")
        if not sep or not host:
            raise CrawlerSSRFError("CONNECT target must include an explicit port.")
    try:
        port = int(port_str)
    except ValueError as exc:
        raise CrawlerSSRFError(f"Invalid CONNECT port {port_str!r}.") from exc
    if not (1 <= port <= 65535):
        raise CrawlerSSRFError(f"CONNECT port {port} is out of range.")
    return host, port


async def _default_pinned_connector(ip: str, port: int) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Open a TCP connection strictly to a validated IP literal (no DNS lookup)."""
    # Confirm caller supplied a literal IP so the OS resolver is never invoked.
    ipaddress.ip_address(ip.strip("[]"))
    return await asyncio.wait_for(asyncio.open_connection(ip.strip("[]"), port), timeout=_PROXY_IO_TIMEOUT)


async def _read_http_headers(
    reader: asyncio.StreamReader,
) -> Tuple[Optional[str], List[Tuple[str, str]]]:
    """Read an HTTP start-line and bounded headers."""
    raw_start = await asyncio.wait_for(reader.readline(), timeout=_PROXY_IO_TIMEOUT)
    if not raw_start:
        return None, []
    if len(raw_start) > _MAX_PROXY_LINE_BYTES:
        raise CrawlerSSRFError("HTTP start-line exceeds maximum length.")
    start_line = raw_start.decode("latin-1").rstrip("\r\n")
    headers: List[Tuple[str, str]] = []
    total_bytes = len(raw_start)
    while True:
        raw_line = await asyncio.wait_for(reader.readline(), timeout=_PROXY_IO_TIMEOUT)
        if not raw_line:
            break
        total_bytes += len(raw_line)
        if len(raw_line) > _MAX_PROXY_LINE_BYTES or total_bytes > _MAX_PROXY_HEADER_BYTES:
            raise CrawlerSSRFError("HTTP headers exceed maximum allowed size.")
        if raw_line in (b"\r\n", b"\n"):
            break
        if len(headers) >= _MAX_PROXY_HEADERS:
            raise CrawlerSSRFError("Too many HTTP headers.")
        text = raw_line.decode("latin-1").rstrip("\r\n")
        if ":" not in text:
            raise CrawlerSSRFError("Malformed HTTP header line.")
        name, val = text.split(":", 1)
        headers.append((name.strip(), val.strip()))
    return start_line, headers


async def _pipe_stream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except (OSError, asyncio.CancelledError):
        pass
    finally:
        try:
            if writer.can_write_eof():
                writer.write_eof()
        except Exception:
            pass


class DNSPinnedEgressProxy:
    """Loopback-only HTTP/HTTPS egress proxy enforcing DNS-pinned outbound connections.

    - Validates every destination host and ALL resolved A/AAAA records before dialing.
    - Dials the approved IP literal directly (never passing hostnames to ``open_connection``),
      eliminating TOCTOU DNS rebinding between validation and socket creation.
    - Uses raw TCP tunneling for HTTPS ``CONNECT``, preserving end-to-end TLS SNI,
      hostname-based certificate verification, and HTTP ``Host``.
    - Revalidates HTTP redirect ``Location`` headers before forwarding 3xx responses.
    - Requires loopback peer and optional ephemeral Basic proxy auth token.
    """

    def __init__(
        self,
        *,
        allowed_origin: Optional[Tuple[str, int]] = None,
        pinned_ips: Optional[Dict[Tuple[str, int], Set[str]]] = None,
        require_auth: bool = True,
        connector: Optional[ConnectorFn] = None,
        dns_resolver: Optional[DNSResolverFn] = None,
    ) -> None:
        self.allowed_origin = allowed_origin
        self.pinned_ips: Dict[Tuple[str, int], Set[str]] = pinned_ips if pinned_ips is not None else {}
        self.require_auth = require_auth
        self.username = "mws" if require_auth else ""
        self.password = secrets.token_urlsafe(24) if require_auth else ""
        self._expected_auth_header = (
            "Basic " + base64.b64encode(f"{self.username}:{self.password}".encode("ascii")).decode("ascii")
            if require_auth
            else None
        )
        self._connector: ConnectorFn = connector or _default_pinned_connector
        self._dns_resolver: Optional[DNSResolverFn] = dns_resolver
        self._server: Optional[asyncio.AbstractServer] = None
        self.port: Optional[int] = None
        self.last_approved_connections: List[Tuple[str, int]] = []

    @property
    def url(self) -> str:
        if self.port is None:
            raise CrawlerSSRFError("DNS-pinned egress proxy is not started.")
        return f"http://127.0.0.1:{self.port}"

    async def start(self) -> None:
        if self._server is not None:
            return
        try:
            self._server = await asyncio.start_server(
                self._handle_client,
                host="127.0.0.1",
                port=0,
            )
            sockets = self._server.sockets or []
            if not sockets:
                raise CrawlerSSRFError("DNS-pinned egress proxy failed to bind a loopback socket.")
            self.port = int(sockets[0].getsockname()[1])
        except CrawlerSSRFError:
            await self.stop()
            raise
        except Exception as exc:
            await self.stop()
            raise CrawlerSSRFError(f"Failed to start DNS-pinned egress proxy: {exc}") from exc

    async def stop(self) -> None:
        server = self._server
        self._server = None
        self.port = None
        if server is not None:
            server.close()
            try:
                await asyncio.wait_for(server.wait_closed(), timeout=3.0)
            except Exception:
                pass

    def _is_authorized(self, headers: List[Tuple[str, str]]) -> bool:
        if not self.require_auth or self._expected_auth_header is None:
            return True
        for name, val in headers:
            if name.lower() == "proxy-authorization":
                return hmac.compare_digest(val, self._expected_auth_header)
        return False

    @staticmethod
    async def _send_error(
        writer: asyncio.StreamWriter,
        status: int,
        reason: str,
        extra_headers: Optional[List[Tuple[str, str]]] = None,
    ) -> None:
        hdrs = [("Content-Length", "0"), ("Connection", "close")]
        if extra_headers:
            hdrs.extend(extra_headers)
        blob = f"HTTP/1.1 {status} {reason}\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs) + "\r\n"
        try:
            writer.write(blob.encode("latin-1"))
            await writer.drain()
        except OSError:
            pass

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            peer = writer.get_extra_info("peername")
            if not peer or str(peer[0]) not in ("127.0.0.1", "::1"):
                await self._send_error(writer, 403, "Forbidden")
                return

            start_line, headers = await _read_http_headers(reader)
            if not start_line:
                return
            parts = start_line.split(" ")
            if len(parts) != 3:
                await self._send_error(writer, 400, "Bad Request")
                return
            method, target, version = parts

            if not self._is_authorized(headers):
                await self._send_error(
                    writer,
                    407,
                    "Proxy Authentication Required",
                    extra_headers=[("Proxy-Authenticate", 'Basic realm="mws-crawler-proxy"')],
                )
                return

            if method.upper() == "CONNECT":
                await self._handle_connect(target, reader, writer)
            else:
                await self._handle_http(method, target, version, headers, reader, writer)
        except CrawlerSSRFError:
            await self._send_error(writer, 403, "Forbidden")
        except (asyncio.TimeoutError, OSError):
            await self._send_error(writer, 502, "Bad Gateway")
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _handle_connect(
        self,
        target: str,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        host, port = _parse_connect_authority(target)
        validation_url = f"https://{host}:{port}/"
        approved_ips = resolve_and_validate_destination(
            validation_url,
            pinned_ips=self.pinned_ips,
            dns_resolver=self._dns_resolver,
        )
        pinned_ip = approved_ips[0]

        try:
            up_reader, up_writer = await self._connector(pinned_ip, port)
        except Exception:
            await self._send_error(client_writer, 502, "Bad Gateway")
            return

        self.last_approved_connections.append((pinned_ip, port))
        try:
            client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await client_writer.drain()
            await asyncio.gather(
                _pipe_stream(client_reader, up_writer),
                _pipe_stream(up_reader, client_writer),
            )
        finally:
            try:
                up_writer.close()
                await up_writer.wait_closed()
            except Exception:
                pass

    async def _handle_http(
        self,
        method: str,
        target: str,
        version: str,
        headers: List[Tuple[str, str]],
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        if version not in ("HTTP/1.0", "HTTP/1.1"):
            await self._send_error(client_writer, 505, "HTTP Version Not Supported")
            return

        is_nav = False
        has_host = False
        content_length = 0
        fwd_headers: List[Tuple[str, str]] = []
        for name, val in headers:
            low = name.lower()
            if low == "sec-fetch-mode" and val.lower() == "navigate":
                is_nav = True
            elif low == "sec-fetch-dest" and val.lower() in ("document", "iframe", "frame"):
                is_nav = True
            elif low == "upgrade-insecure-requests" and val.strip() == "1":
                is_nav = True
            elif low == "content-length":
                try:
                    content_length = int(val)
                except ValueError as exc:
                    raise CrawlerSSRFError("Invalid Content-Length header.") from exc
                if content_length < 0:
                    raise CrawlerSSRFError("Negative Content-Length header.")
                fwd_headers.append((name, val))
            elif low in _HOP_BY_HOP_HEADERS:
                continue
            else:
                if low == "host":
                    has_host = True
                fwd_headers.append((name, val))

        origin_boundary = self.allowed_origin if is_nav else None
        parsed = validate_crawl_url(target)
        approved_ips = resolve_and_validate_destination(
            target,
            allowed_origin=origin_boundary,
            pinned_ips=self.pinned_ips,
            dns_resolver=self._dns_resolver,
        )
        pinned_ip = approved_ips[0]
        port = _effective_port(parsed)
        if not has_host:
            fwd_headers.insert(0, ("Host", parsed.netloc))
        fwd_headers.append(("Connection", "close"))

        rel_target = parsed.path or "/"
        if parsed.query:
            rel_target = f"{rel_target}?{parsed.query}"

        body = b""
        if content_length > 0:
            body = await asyncio.wait_for(client_reader.readexactly(content_length), timeout=_PROXY_IO_TIMEOUT)

        try:
            up_reader, up_writer = await self._connector(pinned_ip, port)
        except Exception:
            await self._send_error(client_writer, 502, "Bad Gateway")
            return

        self.last_approved_connections.append((pinned_ip, port))
        try:
            req_head = f"{method} {rel_target} HTTP/1.1\r\n" + "".join(
                f"{k}: {v}\r\n" for k, v in fwd_headers
            ) + "\r\n"
            up_writer.write(req_head.encode("latin-1") + body)
            await up_writer.drain()

            status_line, resp_headers = await _read_http_headers(up_reader)
            if not status_line:
                await self._send_error(client_writer, 502, "Bad Gateway")
                return

            status_parts = status_line.split(" ", 2)
            status_code = int(status_parts[1]) if len(status_parts) >= 2 and status_parts[1].isdigit() else 0
            if 300 <= status_code < 400:
                for h_name, h_val in resp_headers:
                    if h_name.lower() == "location" and h_val:
                        next_url = urljoin(target, h_val)
                        resolve_and_validate_destination(
                            next_url,
                            allowed_origin=origin_boundary,
                            pinned_ips=self.pinned_ips,
                            dns_resolver=self._dns_resolver,
                        )
                        break

            resp_head = status_line + "\r\n" + "".join(
                f"{k}: {v}\r\n" for k, v in resp_headers if k.lower() not in _HOP_BY_HOP_HEADERS
            ) + "Connection: close\r\n\r\n"
            client_writer.write(resp_head.encode("latin-1"))
            await client_writer.drain()
            await _pipe_stream(up_reader, client_writer)
        finally:
            try:
                up_writer.close()
                await up_writer.wait_closed()
            except Exception:
                pass


def get_domain_hash(url: str) -> str:
    """Generate a stable folder hash for a target URL domain."""
    parsed = urlparse(url)
    domain = parsed.netloc or parsed.path
    return hashlib.md5(domain.encode("utf-8")).hexdigest()[:12]


def normalize_canonical_url(url: str, base_url: str) -> str:
    """Normalize URL, enforce HTTPS for HTTP(S), strip tracking params and URL fragments."""
    joined = urljoin(base_url, url)
    parsed = validate_crawl_url(joined)
    scheme = "https" if parsed.scheme.lower() in _ALLOWED_SCHEMES else parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/")
    if not path:
        path = "/"
    return f"{scheme}://{netloc}{path}"


class AsyncPlaywrightCrawler:
    """Async Web Crawler with Section & Anchor-Aware Knowledge Graph Generation."""

    def __init__(self, target_url: str, max_depth: int = 2, max_pages: int = 40):
        parsed_target = validate_crawl_url(target_url)
        assert parsed_target.hostname is not None
        self.target_url = target_url
        self.max_depth = max_depth
        self.max_pages = max_pages
        self._origin_host = parsed_target.hostname.strip().strip("[]").rstrip(".").lower()
        self._origin_port = _effective_port(parsed_target)
        self.domain = parsed_target.netloc.lower()
        self._pinned_ips: Dict[Tuple[str, int], Set[str]] = {}
        self.visited_urls: Set[str] = set()
        self.graph = nx.DiGraph()
        self.pages_data: List[Dict[str, Any]] = []

    def _is_same_domain(self, url: str) -> bool:
        try:
            parsed = validate_crawl_url(url)
        except CrawlerSSRFError:
            return False
        assert parsed.hostname is not None
        host = parsed.hostname.strip().strip("[]").rstrip(".").lower()
        port = _effective_port(parsed)
        return host == self._origin_host and port == self._origin_port

    async def _handle_route(self, route: Any) -> None:
        """Gate every browser request before continuing strictly through the DNS-pinned proxy."""
        request = route.request
        req_url = request.url
        is_nav = request.is_navigation_request()
        allowed_origin = (self._origin_host, self._origin_port) if is_nav else None

        try:
            resolve_and_validate_destination(
                req_url,
                allowed_origin=allowed_origin,
                pinned_ips=self._pinned_ips,
            )
        except CrawlerSSRFError:
            await route.abort("blockedbyclient")
            return

        await route.continue_()

    async def crawl(self) -> Dict[str, Any]:
        """Crawl target site through a loopback DNS-pinned proxy with direct DNS disabled in Chromium."""
        # Fail closed before starting proxy or launching Chromium if entry URL/DNS is prohibited
        resolve_and_validate_destination(
            self.target_url,
            allowed_origin=(self._origin_host, self._origin_port),
            pinned_ips=self._pinned_ips,
        )

        proxy = DNSPinnedEgressProxy(
            allowed_origin=(self._origin_host, self._origin_port),
            pinned_ips=self._pinned_ips,
            require_auth=True,
        )
        await proxy.start()

        queue: List[Tuple[str, int, Optional[str]]] = [(self.target_url, 0, None)]
        total_sections_count = 0

        try:
            async with async_playwright() as p:
                launch_kwargs: Dict[str, Any] = {
                    "headless": True,
                    "proxy": {
                        "server": proxy.url,
                        "username": proxy.username,
                        "password": proxy.password,
                        "bypass": "",
                    },
                    "args": [
                        "--proxy-bypass-list=<-loopback>",
                        "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1",
                    ],
                }
                try:
                    browser = await p.chromium.launch(**launch_kwargs)
                except Exception as e:
                    err_text = str(e)
                    if "Executable doesn't exist" in err_text or "playwright install" in err_text:
                        raise RuntimeError(
                            "Playwright Chromium browser is not installed. "
                            "Run 'python -m playwright install chromium' during setup before crawling."
                        ) from e
                    raise
                try:
                    context = await browser.new_context(
                        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) Antigravity-RAG-Crawler/1.0",
                        service_workers="block",
                    )
                    await context.route("**/*", self._handle_route)
                    page = await context.new_page()

                    while queue and len(self.visited_urls) < self.max_pages:
                        current_url, depth, parent_url = queue.pop(0)
                        try:
                            norm_url = normalize_canonical_url(current_url, self.target_url)
                            resolve_and_validate_destination(
                                norm_url,
                                allowed_origin=(self._origin_host, self._origin_port),
                                pinned_ips=self._pinned_ips,
                            )
                        except CrawlerSSRFError as e:
                            self.pages_data.append(
                                {"url": current_url, "title": f"Blocked {current_url}", "error": str(e), "sections": []}
                            )
                            continue

                        if norm_url in self.visited_urls or depth > self.max_depth:
                            continue

                        self.visited_urls.add(norm_url)
                        self.graph.add_node(norm_url, depth=depth)

                        if parent_url:
                            self.graph.add_edge(parent_url, norm_url)

                        try:
                            await page.goto(norm_url, timeout=18000, wait_until="domcontentloaded")
                            if not self._is_same_domain(page.url):
                                raise CrawlerSSRFError(
                                    f"Redirect escaped allowed origin: landed on '{page.url}'."
                                )
                            title = await page.title()

                            # Extract all sections with their anchor IDs via JavaScript DOM traversal
                            sections_data = await page.evaluate("""
                                () => {
                                    const headings = Array.from(document.querySelectorAll('h1, h2, h3, h4, section[id], article[id]'));
                                    const results = [];

                                    if (headings.length === 0) {
                                        // Fallback for pages without standard headings
                                        results.push({
                                            anchor_id: '',
                                            section_title: document.title || 'Main',
                                            text: document.body ? document.body.innerText.trim() : ''
                                        });
                                        return results;
                                    }

                                    for (let i = 0; i < headings.length; i++) {
                                        const current = headings[i];
                                        const anchor_id = current.id || current.getAttribute('name') || '';
                                        const section_title = current.innerText.trim();

                                        // Collect text content between this heading and the next heading
                                        let textContent = [];
                                        let nextNode = current.nextElementSibling;

                                        while (nextNode && !['H1','H2','H3','H4','SECTION','ARTICLE'].includes(nextNode.tagName)) {
                                            if (nextNode.innerText && nextNode.innerText.trim()) {
                                                textContent.push(nextNode.innerText.trim());
                                            }
                                            nextNode = nextNode.nextElementSibling;
                                        }

                                        const sectionBody = textContent.join('\\n\\n').trim();
                                        if (section_title || sectionBody) {
                                            results.push({
                                                anchor_id: anchor_id,
                                                section_title: section_title,
                                                text: sectionBody ? `${section_title}\\n\\n${sectionBody}` : section_title
                                            });
                                        }
                                    }
                                    return results;
                                }
                            """)

                            # Extract internal links for continued crawling
                            hrefs = await page.eval_on_selector_all(
                                "a[href]", "elements => elements.map(el => el.getAttribute('href'))"
                            )

                            total_sections_count += len(sections_data)
                            page_info = {
                                "url": norm_url,
                                "title": title,
                                "depth": depth,
                                "parent": parent_url,
                                "sections": sections_data,
                                "sections_count": len(sections_data),
                            }
                            self.pages_data.append(page_info)

                            # Enqueue child links
                            if depth < self.max_depth:
                                for href in hrefs:
                                    if not href or href.startswith(("javascript:", "mailto:", "tel:")) or href.startswith("#"):
                                        continue
                                    try:
                                        child_norm = normalize_canonical_url(href, norm_url)
                                    except CrawlerSSRFError:
                                        continue
                                    if self._is_same_domain(child_norm) and child_norm not in self.visited_urls:
                                        queue.append((child_norm, depth + 1, norm_url))

                        except Exception as e:
                            self.pages_data.append(
                                {"url": norm_url, "title": f"Error loading {norm_url}", "error": str(e), "sections": []}
                            )
                finally:
                    await browser.close()
        finally:
            await proxy.stop()

        tree_structure = nx.node_link_data(self.graph)
        is_single_page = len(self.visited_urls) == 1 and total_sections_count > 5

        return {
            "target_url": self.target_url,
            "total_pages_crawled": len(self.visited_urls),
            "total_sections_extracted": total_sections_count,
            "is_single_page_doc": is_single_page,
            "pages": self.pages_data,
            "site_graph": tree_structure,
        }
