"""
Tests for Phase 5 CIMD (Client ID Metadata Documents):
- Stage 1: URL validation, Python-version-independent IP deny policy, DNS-pinned
  httpx/httpcore transport, streaming 5 KB limit, proxy/redirect blocking, stream lifecycle.
"""

from __future__ import annotations

import asyncio
import datetime
import ipaddress
import re
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, List, Tuple

import httpcore
import httpx
import jwt.algorithms  # noqa: F401
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from mcp_win_stdio.core.tunnel_auth.cimd import (
    MAX_CIMD_METADATA_BYTES,
    CIMDFetchError,
    CIMDResolver,
    CIMDSSRFError,
    CIMDValidationError,
    _AsyncCoreStream,
    _PinnedSSRFTransport,
    _SSRFPinnedNetworkBackend,
    fetch_ssrf_safe_json,
    is_cimd_client_id,
    is_prohibited_ip,
    parse_cache_ttl,
    resolve_and_validate_host,
    resolve_client_auth_methods,
    validate_cimd_metadata,
    validate_https_url,
    validate_jwks_payload,
    verify_client_assertion,
)
from mcp_win_stdio.core.tunnel_auth.oauth import is_valid_redirect_uri


def _create_ephemeral_https_server(tmp_path, hostname: str, handler_cls: type[BaseHTTPRequestHandler]):
    """Create a local HTTPS server with an ephemeral cert for `hostname` bound to 127.0.0.1."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(minutes=15))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "test_cert.pem"
    key_path = tmp_path / "test_key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )

    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    srv_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    srv_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    srv_ctx.load_cert_chain(str(cert_path), str(key_path))
    srv.socket = srv_ctx.wrap_socket(srv.socket, server_side=True)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    client_ssl = ssl.create_default_context(cafile=str(cert_path))
    return srv, port, client_ssl


def test_stage1_cimd_url_validation():
    assert is_cimd_client_id("https://chatgpt.com/oauth/client.json")
    assert not is_cimd_client_id("mws-default-client")
    assert not is_cimd_client_id("mws_client_123456")

    # Valid HTTPS CIMD URLs
    assert validate_https_url("https://chatgpt.com/oauth/client.json").hostname == "chatgpt.com"
    assert validate_https_url("https://client.customer.example/app/metadata.json").path == "/app/metadata.json"

    # Reject HTTP (including loopback) and non-HTTPS schemes
    for bad_scheme in (
        "http://chatgpt.com/oauth/client.json",
        "http://127.0.0.1:8080/client.json",
        "http://localhost/client.json",
        "http://[::1]/client.json",
        "file:///etc/passwd",
        "javascript:alert(1)",
    ):
        with pytest.raises((CIMDSSRFError, CIMDValidationError)):
            validate_https_url(bad_scheme)

    # Reject userinfo, fragments, root-only paths, dot segments, queries, whitespace
    for malformed in (
        "https://user:pass@example.com/client.json",
        "https://example.com/client.json#frag",
        "https://example.com",
        "https://example.com/",
        "https://example.com/./client.json",
        "https://example.com/a/../client.json",
        "https://example.com/%2e%2e/client.json",
        "https://example.com/client.json?foo=bar",
        "https://example.com/client.json ",
        "https://example.com/cli\nent.json",
    ):
        with pytest.raises(CIMDValidationError):
            validate_https_url(malformed)


@pytest.mark.parametrize(
    "ip_text,expected_prohibited",
    [
        ("127.0.0.1", True),
        ("10.0.0.1", True),
        ("172.16.0.1", True),
        ("192.168.1.1", True),
        ("169.254.169.254", True),
        ("100.64.0.1", True),
        ("0.0.0.0", True),
        ("224.0.0.1", True),
        ("240.0.0.1", True),
        ("192.0.2.1", True),
        ("198.18.0.1", True),
        ("::1", True),
        ("::", True),
        ("fc00::1", True),
        ("fd12:3456::1", True),
        ("fe80::1", True),
        ("ff02::1", True),
        ("::ffff:127.0.0.1", True),
        ("::ffff:169.254.169.254", True),
        ("::ffff:10.0.0.1", True),
        ("2001:db8::1", True),
        ("64:ff9b::1", True),
        ("100:0:0:1::1", True),       # Dummy IPv6 Prefix
        ("3fff::1", True),            # Documentation
        ("5f00::1", True),            # Segment Routing SIDs
        ("2002:0808:0808::1", True),  # 6to4 transition (conservative block)
        ("2001::1", True),            # Teredo
        ("2001:2::1", True),          # Benchmarking
        ("2001:5::1", True),          # LISP EID
        ("2001:10::1", True),         # Deprecated ORCHID
        ("2001:100::1", True),        # Other 2001::/23 without exception
        ("2001:1::1", False),         # PCP Anycast (IANA globally reachable exception)
        ("2001:1::2", False),         # TURN Anycast (IANA globally reachable exception)
        ("2001:1::3", False),         # DNS-SD SRP Anycast (IANA globally reachable exception)
        ("2001:3::1", False),         # AMT (IANA globally reachable exception)
        ("2001:4:112::1", False),     # AS112-v6 (IANA globally reachable exception)
        ("2001:20::1", False),        # ORCHIDv2 (IANA globally reachable exception)
        ("2001:30::1", False),        # DRIP (IANA globally reachable exception)
        ("93.184.216.34", False),
        ("2606:2800:220:1:248:1893:25c8:1946", False),
    ],
)
def test_stage1_ip_deny_policy(ip_text: str, expected_prohibited: bool):
    assert is_prohibited_ip(ipaddress.ip_address(ip_text)) is expected_prohibited


def test_stage1_dns_resolution_rejects_mixed_public_and_private(monkeypatch):
    async def _run():
        class _FakeLoop:
            async def getaddrinfo(self, host, port, family=0, type=0):
                return [
                    (2, 1, 6, "", ("93.184.216.34", port)),
                    (2, 1, 6, "", ("127.0.0.1", port)),
                ]

        monkeypatch.setattr(asyncio, "get_running_loop", lambda: _FakeLoop())
        with pytest.raises(CIMDSSRFError, match="prohibited"):
            await resolve_and_validate_host("dual.example.com", 443)

    asyncio.run(_run())


def test_stage1_pinned_transport_tls_proxy_redirect_streaming_and_lifecycle(tmp_path, monkeypatch):
    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/valid.json":
                body = b'{"client_id":"https://cimd.example.test/valid.json","redirect_uris":["https://app.example/cb"]}'
                self.send_response(200)
                self.send_header("Content-Type", "application/oauth-client+json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/redirect.json":
                self.send_response(302)
                self.send_header("Location", "https://127.0.0.1/secret")
                self.end_headers()
            elif self.path == "/toolarge.json":
                body = b'{"pad":"' + (b"x" * (MAX_CIMD_METADATA_BYTES + 100)) + b'"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/badtype.json":
                body = b"<html>not json</html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(body)

        def log_message(self, format: str, *args) -> None:
            pass

    srv, port, client_ssl = _create_ephemeral_https_server(tmp_path, "cimd.example.test", _Handler)
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")

    # Stub only DNS resolution in test to point cimd.example.test -> 127.0.0.1 while keeping real TLS & TCP connect
    connected_targets: List[Tuple[str, int]] = []
    inner_backend: Any = httpcore.AnyIOBackend()

    class _TrackingInnerBackend(httpcore.AsyncNetworkBackend):
        async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            connected_targets.append((host, port))
            return await inner_backend.connect_tcp(host, port, timeout=timeout, local_address=local_address, socket_options=socket_options)

        async def sleep(self, seconds):
            await inner_backend.sleep(seconds)

    async def _fake_resolve(host: str, target_port: int) -> str:
        if host == "cimd.example.test":
            return "127.0.0.1"
        raise AssertionError(f"Unexpected DNS lookup for {host}")

    monkeypatch.setattr("mcp_win_stdio.core.tunnel_auth.cimd.resolve_and_validate_host", _fake_resolve)

    try:
        async def _run():
            backend = _SSRFPinnedNetworkBackend(inner=_TrackingInnerBackend())
            transport = _PinnedSSRFTransport(ssl_context=client_ssl, network_backend=backend)
            try:
                # 1) Valid HTTPS fetch: connects to pinned 127.0.0.1, verifies TLS SAN for cimd.example.test, ignores HTTPS_PROXY
                data, _ = await fetch_ssrf_safe_json(
                    f"https://cimd.example.test:{port}/valid.json",
                    transport=transport,
                    connect_timeout=10.0,
                    read_timeout=10.0,
                    total_timeout=15.0,
                )
                assert data["client_id"] == "https://cimd.example.test/valid.json"
                assert connected_targets[-1] == ("127.0.0.1", port)

                # 2) Redirects are rejected (not followed)
                with pytest.raises(CIMDFetchError, match="redirects are prohibited"):
                    await fetch_ssrf_safe_json(
                        f"https://cimd.example.test:{port}/redirect.json",
                        transport=transport,
                        connect_timeout=10.0,
                        read_timeout=10.0,
                        total_timeout=15.0,
                    )

                # 3) Streaming size limit (>5 KB) aborts
                with pytest.raises(CIMDFetchError, match="exceeded"):
                    await fetch_ssrf_safe_json(
                        f"https://cimd.example.test:{port}/toolarge.json",
                        transport=transport,
                        connect_timeout=10.0,
                        read_timeout=10.0,
                        total_timeout=15.0,
                    )

                # 4) Non-JSON Content-Type rejected
                with pytest.raises(CIMDFetchError, match="Content-Type"):
                    await fetch_ssrf_safe_json(
                        f"https://cimd.example.test:{port}/badtype.json",
                        transport=transport,
                        connect_timeout=10.0,
                        read_timeout=10.0,
                        total_timeout=15.0,
                    )
            finally:
                await transport.aclose()

        asyncio.run(_run())
    finally:
        srv.shutdown()
        srv.server_close()


def test_stage1_stream_lifecycle_closes_on_exception_and_cancellation():
    class _FakeHCResp:
        def __init__(self) -> None:
            self.closed_count = 0

        async def aiter_stream(self):
            yield b"part1"
            await asyncio.sleep(0.05)
            yield b"part2"

        async def aclose(self) -> None:
            self.closed_count += 1

    async def _run():
        # Early break followed by stream.aclose() (as httpx.Response.aclose() does) closes once
        hc1 = _FakeHCResp()
        s1 = _AsyncCoreStream(hc1)  # type: ignore[arg-type]
        try:
            async for _chunk in s1:
                break
        finally:
            await s1.aclose()
        assert hc1.closed_count == 1

        # Cancellation closes underlying httpcore response
        hc2 = _FakeHCResp()
        s2 = _AsyncCoreStream(hc2)  # type: ignore[arg-type]

        async def _consume():
            async for _chunk in s2:
                pass

        task = asyncio.create_task(_consume())
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert hc2.closed_count == 1

    asyncio.run(_run())


def test_stage2_metadata_validation_auth_methods_and_intersections():
    cid = "https://chatgpt.com/oauth/client.json"
    base = {
        "client_id": cid,
        "client_name": "ChatGPT",
        "redirect_uris": ["https://chatgpt.com/connector_platform_oauth_redirect"],
        "grant_types": ["authorization_code", "refresh_token", "client_credentials"],
        "response_types": ["code", "token"],
        "token_endpoint_auth_methods_supported": ["private_key_jwt", "none"],
        "jwks_uri": "https://chatgpt.com/oauth/jwks.json",
        "client_uri": "https://chatgpt.com",
    }
    rec = validate_cimd_metadata(cid, base, redirect_uri_validator=is_valid_redirect_uri)
    assert rec["client_id"] == cid
    assert rec["client_source"] == "cimd"
    assert rec["client_domain"] == "chatgpt.com"
    assert rec["grant_types"] == ["authorization_code", "refresh_token"]
    assert rec["response_types"] == ["code"]
    assert rec["token_endpoint_auth_method"] == "private_key_jwt"

    # Exact client_id comparison (no normalization)
    with pytest.raises(CIMDValidationError, match="exactly match"):
        validate_cimd_metadata(
            cid,
            {**base, "client_id": "https://ChatGPT.com/oauth/client.json"},
            redirect_uri_validator=is_valid_redirect_uri,
        )

    # Empty grant intersection rejected
    with pytest.raises(CIMDValidationError, match="intersection"):
        validate_cimd_metadata(
            cid,
            {**base, "grant_types": ["client_credentials"]},
            redirect_uri_validator=is_valid_redirect_uri,
        )

    # Singular token_endpoint_auth_method must be in plural list when both present
    with pytest.raises(CIMDValidationError, match="must be included"):
        resolve_client_auth_methods(
            {
                "token_endpoint_auth_methods_supported": ["private_key_jwt"],
                "token_endpoint_auth_method": "none",
            }
        )

    # Symmetric methods rejected
    for sym in ("client_secret_basic", "client_secret_post", "client_secret_jwt"):
        with pytest.raises(CIMDValidationError, match="prohibited"):
            resolve_client_auth_methods({"token_endpoint_auth_method": sym})

    # Default when neither auth method field is present
    assert resolve_client_auth_methods({}) == ("none", ["none"])

    # Both jwks and jwks_uri rejected
    with pytest.raises(CIMDValidationError, match="both"):
        validate_cimd_metadata(
            cid,
            {**base, "jwks": {"keys": [{"kty": "RSA"}]}},
            redirect_uri_validator=is_valid_redirect_uri,
        )


def test_stage2_cache_directives_single_flight_and_metadata_changes():
    # Cache-Control + Age parsing
    assert parse_cache_ttl(httpx.Headers({"Cache-Control": "max-age=5"})) == (5.0, False)
    assert parse_cache_ttl(httpx.Headers({"Cache-Control": "max-age=10", "Age": "4"})) == (6.0, False)
    assert parse_cache_ttl(httpx.Headers({"Cache-Control": "max-age=10", "Age": "12"})) == (0.0, True)
    assert parse_cache_ttl(httpx.Headers({"Cache-Control": "no-store"})) == (0.0, True)
    assert parse_cache_ttl(httpx.Headers({"Cache-Control": "no-store, max-age=300"})) == (0.0, True)
    assert parse_cache_ttl(httpx.Headers({"Cache-Control": "max-age=0"})) == (0.0, True)
    assert parse_cache_ttl(httpx.Headers({"Cache-Control": "no-cache"})) == (0.0, False)
    assert parse_cache_ttl(httpx.Headers({"Cache-Control": "no-cache, max-age=300"})) == (0.0, False)
    assert parse_cache_ttl(httpx.Headers({"Cache-Control": "max-age=300, no-cache"})) == (0.0, False)
    assert parse_cache_ttl(httpx.Headers({})) == (300.0, False)

    fake_now = [1000.0]
    fetch_count = 0
    mode = ["v1"]

    class _MockTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal fetch_count
            fetch_count += 1
            await asyncio.sleep(0.02)
            url_str = str(request.url)
            if mode[0] == "fail":
                return httpx.Response(503, headers={"Content-Type": "application/json"}, json={"error": "down"})
            if mode[0] == "no_store":
                return httpx.Response(
                    200,
                    headers={"Content-Type": "application/json", "Cache-Control": "no-store"},
                    json={"client_id": url_str, "redirect_uris": ["https://app.example/cb_nostore"]},
                )
            cb = "https://app.example/cb1" if mode[0] == "v1" else "https://app.example/cb2"
            return httpx.Response(
                200,
                headers={"Content-Type": "application/json", "Cache-Control": "max-age=10"},
                json={"client_id": url_str, "redirect_uris": [cb]},
            )

    async def _run():
        resolver = CIMDResolver(
            redirect_uri_validator=is_valid_redirect_uri,
            max_metadata_entries=2,
            transport=_MockTransport(),
            now_fn=lambda: fake_now[0],
        )
        cid = "https://client.example/oauth/client.json"

        # 15 concurrent requests trigger exactly 1 fetch
        results = await asyncio.gather(*(resolver.resolve_client(cid) for _ in range(15)))
        assert fetch_count == 1
        assert all(r["redirect_uris"] == ["https://app.example/cb1"] for r in results)
        assert not resolver._in_flight

        # Cache hit before expiry
        r2 = await resolver.resolve_client(cid)
        assert fetch_count == 1
        assert r2["redirect_uris"] == ["https://app.example/cb1"]

        # Advance past max-age=10; metadata change is picked up
        fake_now[0] += 11.0
        mode[0] = "v2"
        r3 = await resolver.resolve_client(cid)
        assert fetch_count == 2
        assert r3["redirect_uris"] == ["https://app.example/cb2"]

        # no-store evicts existing entry on refresh
        fake_now[0] += 11.0
        mode[0] = "no_store"
        r4 = await resolver.resolve_client(cid)
        assert r4["redirect_uris"] == ["https://app.example/cb_nostore"]
        assert cid not in resolver._metadata_cache

        # Failed fetch is never cached and fails closed
        mode[0] = "fail"
        with pytest.raises(CIMDFetchError):
            await resolver.resolve_client(cid)
        assert cid not in resolver._metadata_cache

    asyncio.run(_run())


def test_stage3_jwks_validation_and_private_key_jwt_assertions():
    import json as _json
    import time as _time

    import jwt as _jwt
    from cryptography.hazmat.primitives.asymmetric import ec

    # Generate valid ES256 and RSA-2048 keys
    ec_priv = ec.generate_private_key(ec.SECP256R1())
    ec_jwk = _json.loads(jwt.algorithms.ECAlgorithm.to_jwk(ec_priv.public_key()))
    ec_jwk.update({"kid": "k1", "use": "sig", "alg": "ES256", "key_ops": ["verify"]})

    rsa_weak = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    rsa_weak_jwk = _json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(rsa_weak.public_key()))
    rsa_weak_jwk.update({"kid": "weak", "use": "sig", "alg": "RS256"})

    # Reject symmetric oct, weak RSA 1024, wrong use, missing verify key_op, mismatched curve/alg
    with pytest.raises(CIMDValidationError, match="symmetric"):
        validate_jwks_payload({"keys": [{"kty": "oct", "k": "secret"}]})
    with pytest.raises(CIMDValidationError, match="2048"):
        validate_jwks_payload({"keys": [rsa_weak_jwk]})
    with pytest.raises(CIMDValidationError, match="sig"):
        validate_jwks_payload({"keys": [{**ec_jwk, "use": "enc"}]})
    with pytest.raises(CIMDValidationError, match="verify"):
        validate_jwks_payload({"keys": [{**ec_jwk, "key_ops": ["sign"]}]})
    with pytest.raises(CIMDValidationError, match="ES256"):
        validate_jwks_payload({"keys": [{**ec_jwk, "alg": "ES384"}]})

    jwks = validate_jwks_payload({"keys": [ec_jwk]})
    cid = "https://chatgpt.com/oauth/client.json"
    tok_url = "https://tunnel.example.com/oauth/token"
    now = _time.time()

    def _sign(claims: dict, headers: dict | None = None) -> str:
        return _jwt.encode(
            claims,
            ec_priv,
            algorithm="ES256",
            headers={"kid": "k1", "typ": "client-authentication+jwt", **(headers or {})},
        )

    valid_claims = {
        "iss": cid,
        "sub": cid,
        "aud": tok_url,
        "iat": now,
        "exp": now + 60,
        "jti": "jti_1",
    }
    rk, exp_ts = verify_client_assertion(_sign(valid_claims), client_id=cid, token_endpoint_url=tok_url, jwks=jwks, now=now)
    assert len(rk) == 64
    assert exp_ts == pytest.approx(now + 60, abs=1.0)

    # Reject wrong aud, iss/sub mismatch, exp<=iat, future iat, excessive lifetime, bad typ, HS256 alg
    for bad_claims in (
        {**valid_claims, "aud": "https://other.example/oauth/token"},
        {**valid_claims, "iss": "https://evil.example/c.json"},
        {**valid_claims, "sub": "https://evil.example/c.json"},
        {**valid_claims, "exp": now, "iat": now},
        {**valid_claims, "iat": now + 120, "exp": now + 200},
        {**valid_claims, "exp": now + 600},
    ):
        with pytest.raises(CIMDValidationError):
            verify_client_assertion(_sign(bad_claims), client_id=cid, token_endpoint_url=tok_url, jwks=jwks, now=now)

    with pytest.raises(CIMDValidationError, match="typ"):
        verify_client_assertion(_sign(valid_claims, {"typ": "at+jwt"}), client_id=cid, token_endpoint_url=tok_url, jwks=jwks, now=now)

    hs_tok = _jwt.encode(valid_claims, "s" * 32, algorithm="HS256", headers={"kid": "k1"})
    with pytest.raises(CIMDValidationError, match="algorithm"):
        verify_client_assertion(hs_tok, client_id=cid, token_endpoint_url=tok_url, jwks=jwks, now=now)


def test_stage4_cimd_discovery_chatgpt_e2e_private_key_jwt_and_refresh(tmp_path):
    """
    Stage 4 E2E:
    - Discovery advertises client_id_metadata_document_supported=True and private_key_jwt.
    - ChatGPT stable CIMD URL resolves via CIMDResolver (never persisted in DCR clients).
    - Consent screen displays ASCII metadata domain separately from untrusted client_name.
    - Token endpoint requires private_key_jwt without silent downgrade to 'none',
      persists jti replay protection across provider instances, enforces server-side
      rotating refresh policy, binds aud/iss, and grants /mcp access.
    """
    import hashlib
    import json as _json
    import time as _time
    import urllib.parse
    from base64 import urlsafe_b64encode

    import jwt as _jwt
    from cryptography.hazmat.primitives.asymmetric import ec
    from starlette.testclient import TestClient

    from mcp_win_stdio.core.tunnel import TunnelAuthMiddleware
    from mcp_win_stdio.core.tunnel_auth.oauth import OAuthProvider
    from mcp_win_stdio.server.server import mcp

    ec_priv = ec.generate_private_key(ec.SECP256R1())
    ec_jwk = _json.loads(jwt.algorithms.ECAlgorithm.to_jwk(ec_priv.public_key()))
    ec_jwk.update({"kid": "chatgpt-k1", "use": "sig", "alg": "ES256", "key_ops": ["verify"]})

    chatgpt_cid = "https://chatgpt.com/oauth/client.json"
    chatgpt_cb = "https://chatgpt.com/connector_platform_oauth_redirect"
    chatgpt_jwks_uri = "https://chatgpt.com/oauth/jwks.json"

    class _CIMDTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if u == chatgpt_cid:
                return httpx.Response(
                    200,
                    headers={"Content-Type": "application/json", "Cache-Control": "max-age=60"},
                    json={
                        "client_id": chatgpt_cid,
                        "client_name": "ChatGPT",
                        "redirect_uris": [chatgpt_cb],
                        "grant_types": ["authorization_code", "refresh_token"],
                        "response_types": ["code"],
                        "token_endpoint_auth_methods_supported": ["private_key_jwt", "none"],
                        "jwks_uri": chatgpt_jwks_uri,
                        "refresh_policy": "sliding",  # must be ignored by server
                    },
                )
            if u == chatgpt_jwks_uri:
                return httpx.Response(
                    200,
                    headers={"Content-Type": "application/json", "Cache-Control": "max-age=60"},
                    json={"keys": [ec_jwk]},
                )
            return httpx.Response(404, headers={"Content-Type": "application/json"}, json={"error": "not_found"})

    state_file = tmp_path / "oauth_p5_cimd.json"
    public_url = "https://tunnel.example.com"
    resolver = CIMDResolver(redirect_uri_validator=is_valid_redirect_uri, transport=_CIMDTransport())
    prov = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        state_path=state_file,
        cimd_resolver=resolver,
    )
    app = mcp.streamable_http_app()
    app.add_middleware(TunnelAuthMiddleware, auth_provider=prov, permission_mode="read_only")

    verifier = "v_" + "a" * 48
    challenge = urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")

    def _assert_jwt(jti: str) -> str:
        now = _time.time()
        return _jwt.encode(
            {
                "iss": chatgpt_cid,
                "sub": chatgpt_cid,
                "aud": f"{public_url}/oauth/token",
                "iat": now,
                "exp": now + 60,
                "jti": jti,
            },
            ec_priv,
            algorithm="ES256",
            headers={"kid": "chatgpt-k1", "typ": "client-authentication+jwt"},
        )

    with TestClient(app) as client:
        disc = client.get("/.well-known/oauth-authorization-server").json()
        assert disc["client_id_metadata_document_supported"] is True
        assert disc["token_endpoint_auth_methods_supported"] == ["none", "private_key_jwt"]

        auth_res = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": chatgpt_cid,
                "redirect_uri": chatgpt_cb,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "mcp:read offline_access",
                "resource": f"{public_url}/mcp",
                "state": "st_chatgpt",
            },
        )
        assert auth_res.status_code == 200
        assert "Metadata Domain (ASCII):" in auth_res.text
        assert re.search(r"Metadata Domain \(ASCII\):(?:[^<]|<[^>]+>)*\bchatgpt\.com\b", auth_res.text)
        assert "Declared Name (untrusted):" in auth_res.text

        # CIMD client must NOT enter persisted DCR clients
        assert chatgpt_cid not in prov._clients

        tx_id = next(iter(prov._pending_authorizations))
        tx = prov._pending_authorizations[tx_id]
        app_res = client.post(
            "/oauth/approve",
            data={"tx_id": tx_id, "csrf_token": tx["csrf_token"], "operator_pin": tx["pin"], "action": "approve"},
            follow_redirects=False,
        )
        assert app_res.status_code == 302
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(app_res.headers["location"]).query)
        assert qs["iss"] == [public_url]
        code = qs["code"][0]

        # Omitting client_assertion must fail (no silent downgrade to none)
        no_assert = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": chatgpt_cb,
                "client_id": chatgpt_cid,
                "code_verifier": verifier,
            },
        )
        assert no_assert.status_code == 401
        assert no_assert.json()["error"] == "invalid_client"

        # Re-authorize and exchange with valid private_key_jwt assertion
        auth_res2 = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": chatgpt_cid,
                "redirect_uri": chatgpt_cb,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "mcp:read offline_access",
                "resource": f"{public_url}/mcp",
                "state": "st_chatgpt_2",
            },
        )
        assert auth_res2.status_code == 200
        tx2 = prov._pending_authorizations[next(iter(prov._pending_authorizations))]
        code2 = urllib.parse.parse_qs(
            urllib.parse.urlsplit(
                client.post(
                    "/oauth/approve",
                    data={"tx_id": tx2["tx_id"], "csrf_token": tx2["csrf_token"], "operator_pin": tx2["pin"], "action": "approve"},
                    follow_redirects=False,
                ).headers["location"]
            ).query
        )["code"][0]

        tok_res = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code2,
                "redirect_uri": chatgpt_cb,
                "client_id": chatgpt_cid,
                "code_verifier": verifier,
                "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                "client_assertion": _assert_jwt("jti_once_1"),
            },
        )
        assert tok_res.status_code == 200
        tok_body = tok_res.json()
        access_tok = tok_body["access_token"]
        refresh_tok = tok_body["refresh_token"]

        # Access /mcp with issued token (Host header satisfies MCP transport_security)
        mcp_res = client.post(
            "/mcp",
            headers={
                "Host": "127.0.0.1:8000",
                "Authorization": f"Bearer {access_tok}",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert mcp_res.status_code not in (401, 403, 421)

    # Cross-process reload: replaying jti_once_1 on refresh fails closed; fresh jti rotates (not sliding!)
    resolver2 = CIMDResolver(redirect_uri_validator=is_valid_redirect_uri, transport=_CIMDTransport())
    prov2 = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        state_path=state_file,
        cimd_resolver=resolver2,
    )
    app2 = mcp.streamable_http_app()
    app2.add_middleware(TunnelAuthMiddleware, auth_provider=prov2, permission_mode="read_only")
    with TestClient(app2) as client2:
        assert chatgpt_cid not in prov2._clients
        replay_ref = client2.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_tok,
                "client_id": chatgpt_cid,
                "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                "client_assertion": _assert_jwt("jti_once_1"),
            },
        )
        assert replay_ref.status_code == 401
        assert replay_ref.json()["error"] == "invalid_client"

        ok_ref = client2.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_tok,
                "client_id": chatgpt_cid,
                "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                "client_assertion": _assert_jwt("jti_fresh_2"),
            },
        )
        assert ok_ref.status_code == 200
        assert ok_ref.json()["refresh_token"] != refresh_tok


def test_stage4_cimd_metadata_change_at_token_exchange_and_dcr_private_key_jwt(tmp_path):
    """
    Stage 4:
    - Metadata failure at /oauth/authorize fails closed with 400 HTMLResponse (no redirect).
    - Metadata change removing redirect_uri before /oauth/token rejects the exchange.
    - Existing DCR 'none' clients keep working; DCR 'private_key_jwt' requires JWKS and assertion.
    """
    import hashlib
    import json as _json
    import time as _time
    import urllib.parse
    from base64 import urlsafe_b64encode

    import jwt as _jwt
    from cryptography.hazmat.primitives.asymmetric import ec
    from starlette.testclient import TestClient

    from mcp_win_stdio.core.tunnel import TunnelAuthMiddleware
    from mcp_win_stdio.core.tunnel_auth.oauth import OAuthProvider
    from mcp_win_stdio.server.server import mcp

    cid = "https://customer.example.com/oauth/app.json"
    cb1 = "https://customer.example.com/cb1"
    cb2 = "https://customer.example.com/cb2"
    active_cb = [cb1]

    class _ChangingTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if str(request.url) == cid:
                return httpx.Response(
                    200,
                    headers={"Content-Type": "application/json", "Cache-Control": "no-store"},
                    json={"client_id": cid, "redirect_uris": [active_cb[0]]},
                )
            return httpx.Response(404, headers={"Content-Type": "application/json"}, json={"error": "not_found"})

    state_file = tmp_path / "oauth_p5_dcr.json"
    public_url = "https://tunnel.example.com"
    resolver = CIMDResolver(redirect_uri_validator=is_valid_redirect_uri, transport=_ChangingTransport())
    prov = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        state_path=state_file,
        cimd_resolver=resolver,
    )
    app = mcp.streamable_http_app()
    app.add_middleware(TunnelAuthMiddleware, auth_provider=prov, permission_mode="read_only")

    verifier = "v_" + "b" * 48
    challenge = urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")

    with TestClient(app) as client:
        # Unreachable/404 CIMD URL fails closed without redirect
        bad_auth = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": "https://missing.example.com/client.json",
                "redirect_uri": "https://evil.example.com/cb",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
            follow_redirects=False,
        )
        assert bad_auth.status_code == 400

        # Authorize with cb1, then metadata changes to cb2 before token exchange
        assert (
            client.get(
                "/oauth/authorize",
                params={
                    "response_type": "code",
                    "client_id": cid,
                    "redirect_uri": cb1,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                },
            ).status_code
            == 200
        )
        tx = prov._pending_authorizations[next(iter(prov._pending_authorizations))]
        code = urllib.parse.parse_qs(
            urllib.parse.urlsplit(
                client.post(
                    "/oauth/approve",
                    data={"tx_id": tx["tx_id"], "csrf_token": tx["csrf_token"], "operator_pin": tx["pin"], "action": "approve"},
                    follow_redirects=False,
                ).headers["location"]
            ).query
        )["code"][0]

        active_cb[0] = cb2
        tok_changed = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": cb1,
                "client_id": cid,
                "code_verifier": verifier,
            },
        )
        assert tok_changed.status_code == 400
        assert tok_changed.json()["error"] == "invalid_grant"

        # DCR: private_key_jwt without jwks/jwks_uri is rejected
        bad_dcr = client.post(
            "/oauth/register",
            json={
                "client_name": "BadJWT",
                "redirect_uris": ["https://dcr.example/cb"],
                "token_endpoint_auth_method": "private_key_jwt",
            },
        )
        assert bad_dcr.status_code == 400
        assert bad_dcr.json()["error"] == "invalid_client_metadata"

        # DCR: private_key_jwt with valid inline jwks succeeds and authenticates
        ec_priv = ec.generate_private_key(ec.SECP256R1())
        ec_jwk = _json.loads(jwt.algorithms.ECAlgorithm.to_jwk(ec_priv.public_key()))
        ec_jwk.update({"kid": "dcr-k1", "use": "sig", "alg": "ES256"})
        dcr_jwt = client.post(
            "/oauth/register",
            json={
                "client_name": "DCR JWT Client",
                "redirect_uris": ["https://dcr.example/cb"],
                "token_endpoint_auth_method": "private_key_jwt",
                "jwks": {"keys": [ec_jwk]},
            },
        )
        assert dcr_jwt.status_code == 201
        dcr_cid = dcr_jwt.json()["client_id"]
        assert dcr_cid in prov._clients

        assert (
            client.get(
                "/oauth/authorize",
                params={
                    "response_type": "code",
                    "client_id": dcr_cid,
                    "redirect_uri": "https://dcr.example/cb",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                },
            ).status_code
            == 200
        )
        tx_dcr = prov._pending_authorizations[next(iter(prov._pending_authorizations))]
        dcr_code = urllib.parse.parse_qs(
            urllib.parse.urlsplit(
                client.post(
                    "/oauth/approve",
                    data={"tx_id": tx_dcr["tx_id"], "csrf_token": tx_dcr["csrf_token"], "operator_pin": tx_dcr["pin"], "action": "approve"},
                    follow_redirects=False,
                ).headers["location"]
            ).query
        )["code"][0]
        now = _time.time()
        dcr_assertion = _jwt.encode(
            {"iss": dcr_cid, "sub": dcr_cid, "aud": f"{public_url}/oauth/token", "iat": now, "exp": now + 60, "jti": "dcr_jti_1"},
            ec_priv,
            algorithm="ES256",
            headers={"kid": "dcr-k1"},
        )
        dcr_tok = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": dcr_code,
                "redirect_uri": "https://dcr.example/cb",
                "client_id": dcr_cid,
                "code_verifier": verifier,
                "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                "client_assertion": dcr_assertion,
            },
        )
        assert dcr_tok.status_code == 200
        assert "access_token" in dcr_tok.json()


def test_security_total_request_deadline_and_cleanup():
    stream_closed = False

    class _SlowBodyStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"client_id": "https://slow.example/client.json",'
            await asyncio.sleep(0.5)
            yield b'"redirect_uris": ["https://app.example/cb"]}'

        async def aclose(self):
            nonlocal stream_closed
            stream_closed = True

    class _SlowTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"Content-Type": "application/json"},
                stream=_SlowBodyStream(),
            )

    async def _run():
        with pytest.raises(CIMDFetchError, match="Total request timeout"):
            await fetch_ssrf_safe_json(
                "https://slow.example/client.json",
                total_timeout=0.05,
                read_timeout=5.0,
                transport=_SlowTransport(),
            )
        assert stream_closed  # type: ignore[unnecessary-comparison]

    asyncio.run(_run())


def test_security_injected_transport_reusable_not_closed():
    close_calls = 0
    request_calls = 0

    class _ReusableTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal request_calls
            request_calls += 1
            return httpx.Response(
                200,
                headers={"Content-Type": "application/json"},
                json={"client_id": str(request.url), "redirect_uris": ["https://app.example/cb"]},
            )

        async def aclose(self):
            nonlocal close_calls
            close_calls += 1

    async def _run():
        transport = _ReusableTransport()
        for i in range(3):
            doc, _ = await fetch_ssrf_safe_json(
                f"https://client{i}.example/oauth/client.json",
                transport=transport,
            )
            assert doc["client_id"] == f"https://client{i}.example/oauth/client.json"
        assert request_calls == 3
        assert close_calls == 0

    asyncio.run(_run())


def test_security_reject_private_jwk_material_and_invalid_key_ops():
    import json as _json

    from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

    rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    rsa_priv_jwk = _json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(rsa_priv))
    rsa_pub_jwk = _json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(rsa_priv.public_key()))
    for priv_field in ("d", "p", "q", "dp", "dq", "qi"):
        bad_rsa = dict(rsa_pub_jwk)
        bad_rsa[priv_field] = rsa_priv_jwk[priv_field]
        with pytest.raises(CIMDValidationError, match="private key parameters"):
            validate_jwks_payload({"keys": [bad_rsa]})
    bad_rsa_oth = dict(rsa_pub_jwk)
    bad_rsa_oth["oth"] = []
    with pytest.raises(CIMDValidationError, match="private key parameters"):
        validate_jwks_payload({"keys": [bad_rsa_oth]})

    ec_priv = ec.generate_private_key(ec.SECP256R1())
    ec_priv_jwk = _json.loads(jwt.algorithms.ECAlgorithm.to_jwk(ec_priv))
    with pytest.raises(CIMDValidationError, match="private key parameters"):
        validate_jwks_payload({"keys": [ec_priv_jwk]})

    okp_priv = ed25519.Ed25519PrivateKey.generate()
    okp_priv_jwk = _json.loads(jwt.algorithms.OKPAlgorithm.to_jwk(okp_priv))
    with pytest.raises(CIMDValidationError, match="private key parameters"):
        validate_jwks_payload({"keys": [okp_priv_jwk]})

    # key_ops must strictly be ["verify"] when specified
    ec_pub_jwk = _json.loads(jwt.algorithms.ECAlgorithm.to_jwk(ec_priv.public_key()))
    for bad_ops in (["sign"], ["verify", "sign"], ["decrypt"], ["verify", "verify"], []):
        bad_jwk = dict(ec_pub_jwk, key_ops=bad_ops)
        with pytest.raises(CIMDValidationError, match="key_ops"):
            validate_jwks_payload({"keys": [bad_jwk]})

    good_jwk = dict(ec_pub_jwk, key_ops=["verify"])
    assert len(validate_jwks_payload({"keys": [good_jwk]})["keys"]) == 1


def test_security_reject_redirect_uri_whitespace():
    cid = "https://client.example/oauth/client.json"
    for bad_uri in (
        " https://app.example/cb",
        "https://app.example/cb ",
        " https://app.example/cb ",
        "https://app.example/cb\n",
    ):
        with pytest.raises(CIMDValidationError, match="Invalid redirect_uri"):
            validate_cimd_metadata(
                cid,
                {"client_id": cid, "redirect_uris": [bad_uri]},
                redirect_uri_validator=lambda u: is_valid_redirect_uri(u.strip()),
            )


def test_security_reject_auth_params_for_none_clients(tmp_path):
    import base64 as _b64
    import hashlib
    import urllib.parse

    from starlette.testclient import TestClient

    from mcp_win_stdio.core.tunnel import TunnelAuthMiddleware
    from mcp_win_stdio.core.tunnel_auth.oauth import OAuthProvider
    from mcp_win_stdio.server.server import mcp

    cid = "https://chatgpt.com/connector_platform_oauth_metadata.json"
    cb = "https://chatgpt.com/connector_platform_oauth_redirect"

    class _NoneCIMDTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"Content-Type": "application/json"},
                json={
                    "client_id": cid,
                    "client_name": "ChatGPT None",
                    "redirect_uris": [cb],
                    "token_endpoint_auth_method": "none",
                },
            )

    public_url = "https://tunnel.trycloudflare.com"
    prov = OAuthProvider(
        permission_mode="read_write",
        public_url=public_url,
        state_path=tmp_path / "oauth_state.json",
        cimd_resolver=CIMDResolver(
            redirect_uri_validator=is_valid_redirect_uri,
            transport=_NoneCIMDTransport(),
        ),
    )
    app = mcp.streamable_http_app()
    app.add_middleware(TunnelAuthMiddleware, auth_provider=prov, permission_mode="read_write")
    client = TestClient(app)

    verifier = "v_" + ("z" * 48)
    challenge = _b64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()

    def _get_code(client_id_val: str, redirect_val: str) -> str:
        assert (
            client.get(
                "/oauth/authorize",
                params={
                    "response_type": "code",
                    "client_id": client_id_val,
                    "redirect_uri": redirect_val,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                },
            ).status_code
            == 200
        )
        tx = prov._pending_authorizations[next(iter(prov._pending_authorizations))]
        resp = client.post(
            "/oauth/approve",
            data={"tx_id": tx["tx_id"], "csrf_token": tx["csrf_token"], "operator_pin": tx["pin"], "action": "approve"},
            follow_redirects=False,
        )
        return urllib.parse.parse_qs(urllib.parse.urlsplit(resp.headers["location"]).query)["code"][0]

    # 1. CIMD 'none' client submitting client_assertion / Authorization header is rejected
    cimd_code = _get_code(cid, cb)
    r1 = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": cimd_code,
            "redirect_uri": cb,
            "client_id": cid,
            "code_verifier": verifier,
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": "unexpected.jwt.token",
        },
    )
    assert r1.status_code == 401
    assert r1.json()["error"] == "invalid_client"

    cimd_code2 = _get_code(cid, cb)
    r2 = client.post(
        "/oauth/token",
        headers={"Authorization": "Basic dXNlcjpwYXNz"},
        data={
            "grant_type": "authorization_code",
            "code": cimd_code2,
            "redirect_uri": cb,
            "client_id": cid,
            "code_verifier": verifier,
        },
    )
    assert r2.status_code == 401
    assert r2.json()["error"] == "invalid_client"

    # Unauthenticated CIMD 'none' request still succeeds
    cimd_code3 = _get_code(cid, cb)
    r3 = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": cimd_code3,
            "redirect_uri": cb,
            "client_id": cid,
            "code_verifier": verifier,
        },
    )
    assert r3.status_code == 200
    assert "access_token" in r3.json()

    # 2. DCR 'none' client submitting client_assertion or Basic auth is rejected
    dcr_reg = client.post(
        "/oauth/register",
        json={"client_name": "DCR None", "redirect_uris": ["https://dcr.example/cb"], "token_endpoint_auth_method": "none"},
    )
    assert dcr_reg.status_code == 201
    dcr_cid = dcr_reg.json()["client_id"]
    dcr_code = _get_code(dcr_cid, "https://dcr.example/cb")
    r4 = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": dcr_code,
            "redirect_uri": "https://dcr.example/cb",
            "client_id": dcr_cid,
            "code_verifier": verifier,
            "client_assertion": "unexpected",
        },
    )
    assert r4.status_code == 401
    assert r4.json()["error"] == "invalid_client"


def test_security_reject_multiple_auth_methods_for_private_key_jwt(tmp_path):
    import base64 as _b64
    import hashlib
    import json as _json
    import time as _time
    import urllib.parse

    import jwt as _jwt
    from cryptography.hazmat.primitives.asymmetric import ec
    from starlette.testclient import TestClient

    from mcp_win_stdio.core.tunnel import TunnelAuthMiddleware
    from mcp_win_stdio.core.tunnel_auth.oauth import OAuthProvider
    from mcp_win_stdio.server.server import mcp

    ec_priv = ec.generate_private_key(ec.SECP256R1())
    ec_pub_jwk = _json.loads(jwt.algorithms.ECAlgorithm.to_jwk(ec_priv.public_key()))
    ec_pub_jwk.update({"kid": "k1", "use": "sig", "alg": "ES256", "key_ops": ["verify"]})

    cid = "https://chatgpt.com/oauth/exclusive-jwt-client.json"
    cb = "https://chatgpt.com/connector_platform_oauth_redirect"

    class _JWTCIMDTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"Content-Type": "application/json"},
                json={
                    "client_id": cid,
                    "client_name": "ChatGPT JWT",
                    "redirect_uris": [cb],
                    "token_endpoint_auth_method": "private_key_jwt",
                    "jwks": {"keys": [ec_pub_jwk]},
                },
            )

    public_url = "https://tunnel.trycloudflare.com"
    prov = OAuthProvider(
        permission_mode="read_write",
        public_url=public_url,
        state_path=tmp_path / "oauth_state.json",
        cimd_resolver=CIMDResolver(
            redirect_uri_validator=is_valid_redirect_uri,
            transport=_JWTCIMDTransport(),
        ),
    )
    app = mcp.streamable_http_app()
    app.add_middleware(TunnelAuthMiddleware, auth_provider=prov, permission_mode="read_write")
    client = TestClient(app)

    verifier = "v_" + ("x" * 48)
    challenge = _b64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()

    def _get_code(client_id_val: str, redirect_val: str) -> str:
        assert (
            client.get(
                "/oauth/authorize",
                params={
                    "response_type": "code",
                    "client_id": client_id_val,
                    "redirect_uri": redirect_val,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                },
            ).status_code
            == 200
        )
        tx = prov._pending_authorizations[next(iter(prov._pending_authorizations))]
        resp = client.post(
            "/oauth/approve",
            data={"tx_id": tx["tx_id"], "csrf_token": tx["csrf_token"], "operator_pin": tx["pin"], "action": "approve"},
            follow_redirects=False,
        )
        return urllib.parse.parse_qs(urllib.parse.urlsplit(resp.headers["location"]).query)["code"][0]

    def _assertion(sub_cid: str, jti: str) -> str:
        now = _time.time()
        return _jwt.encode(
            {"iss": sub_cid, "sub": sub_cid, "aud": f"{public_url}/oauth/token", "iat": now, "exp": now + 60, "jti": jti},
            ec_priv,
            algorithm="ES256",
            headers={"kid": "k1"},
        )

    # 1. CIMD private_key_jwt + Authorization: Basic header -> rejected
    c1 = _get_code(cid, cb)
    r_basic = client.post(
        "/oauth/token",
        headers={"Authorization": "Basic dXNlcjpwYXNz"},
        data={
            "grant_type": "authorization_code",
            "code": c1,
            "redirect_uri": cb,
            "client_id": cid,
            "code_verifier": verifier,
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": _assertion(cid, "excl_cimd_1"),
        },
    )
    assert r_basic.status_code == 401
    assert r_basic.json()["error"] == "invalid_client"

    # 2. CIMD private_key_jwt + client_secret -> rejected
    c2 = _get_code(cid, cb)
    r_secret = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": c2,
            "redirect_uri": cb,
            "client_id": cid,
            "code_verifier": verifier,
            "client_secret": "extra-secret",
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": _assertion(cid, "excl_cimd_2"),
        },
    )
    assert r_secret.status_code == 401
    assert r_secret.json()["error"] == "invalid_client"

    # 3. CIMD private_key_jwt alone -> succeeds
    c3 = _get_code(cid, cb)
    r_ok = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": c3,
            "redirect_uri": cb,
            "client_id": cid,
            "code_verifier": verifier,
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": _assertion(cid, "excl_cimd_3"),
        },
    )
    assert r_ok.status_code == 200
    assert "access_token" in r_ok.json()

    # 4. DCR private_key_jwt + Authorization: Basic or client_secret -> rejected, alone -> succeeds
    dcr_reg = client.post(
        "/oauth/register",
        json={
            "client_name": "DCR JWT Exclusive",
            "redirect_uris": ["https://dcr.example/cb"],
            "token_endpoint_auth_method": "private_key_jwt",
            "jwks": {"keys": [ec_pub_jwk]},
        },
    )
    assert dcr_reg.status_code == 201
    dcr_cid = dcr_reg.json()["client_id"]

    d1 = _get_code(dcr_cid, "https://dcr.example/cb")
    r_dcr_basic = client.post(
        "/oauth/token",
        headers={"Authorization": "Basic dXNlcjpwYXNz"},
        data={
            "grant_type": "authorization_code",
            "code": d1,
            "redirect_uri": "https://dcr.example/cb",
            "client_id": dcr_cid,
            "code_verifier": verifier,
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": _assertion(dcr_cid, "excl_dcr_1"),
        },
    )
    assert r_dcr_basic.status_code == 401
    assert r_dcr_basic.json()["error"] == "invalid_client"

    d2 = _get_code(dcr_cid, "https://dcr.example/cb")
    r_dcr_secret = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": d2,
            "redirect_uri": "https://dcr.example/cb",
            "client_id": dcr_cid,
            "code_verifier": verifier,
            "client_secret": "extra-secret",
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": _assertion(dcr_cid, "excl_dcr_2"),
        },
    )
    assert r_dcr_secret.status_code == 401
    assert r_dcr_secret.json()["error"] == "invalid_client"

    d3 = _get_code(dcr_cid, "https://dcr.example/cb")
    r_dcr_ok = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": d3,
            "redirect_uri": "https://dcr.example/cb",
            "client_id": dcr_cid,
            "code_verifier": verifier,
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": _assertion(dcr_cid, "excl_dcr_3"),
        },
    )
    assert r_dcr_ok.status_code == 200
    assert "access_token" in r_dcr_ok.json()


def test_phase6_cimd_private_key_jwt_aud_uses_custom_issuer(tmp_path):
    """Phase 6: private_key_jwt aud must match oauth_issuer/oauth/token, not public_url/oauth/token."""
    import base64 as _b64
    import hashlib
    import json as _json
    import time as _time
    import urllib.parse

    import jwt as _jwt
    from cryptography.hazmat.primitives.asymmetric import ec
    from starlette.testclient import TestClient

    from mcp_win_stdio.core.tunnel import TunnelAuthMiddleware
    from mcp_win_stdio.core.tunnel_auth.oauth import OAuthProvider
    from mcp_win_stdio.server.server import mcp

    ec_priv = ec.generate_private_key(ec.SECP256R1())
    ec_pub_jwk = _json.loads(jwt.algorithms.ECAlgorithm.to_jwk(ec_priv.public_key()))
    ec_pub_jwk.update({"kid": "k-p6", "use": "sig", "alg": "ES256", "key_ops": ["verify"]})

    cid = "https://chatgpt.com/oauth/p6-jwt-client.json"
    cb = "https://chatgpt.com/connector_platform_oauth_redirect"

    class _JWTCIMDTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"Content-Type": "application/json"},
                json={
                    "client_id": cid,
                    "client_name": "ChatGPT P6 JWT",
                    "redirect_uris": [cb],
                    "token_endpoint_auth_method": "private_key_jwt",
                    "jwks": {"keys": [ec_pub_jwk]},
                },
            )

    public_url = "https://mcp.example.com"
    oauth_issuer = "https://auth.example.com"
    prov = OAuthProvider(
        permission_mode="read_write",
        public_url=public_url,
        oauth_issuer=oauth_issuer,
        state_path=tmp_path / "oauth_p6_cimd.json",
        cimd_resolver=CIMDResolver(
            redirect_uri_validator=is_valid_redirect_uri,
            transport=_JWTCIMDTransport(),
        ),
    )
    app = mcp.streamable_http_app()
    app.add_middleware(TunnelAuthMiddleware, auth_provider=prov, permission_mode="read_write")
    client = TestClient(app)

    verifier = "v_" + ("p" * 48)
    challenge = _b64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()

    def _get_code() -> str:
        assert (
            client.get(
                "/oauth/authorize",
                params={
                    "response_type": "code",
                    "client_id": cid,
                    "redirect_uri": cb,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "resource": f"{public_url}/mcp",
                },
            ).status_code
            == 200
        )
        tx = prov._pending_authorizations[next(iter(prov._pending_authorizations))]
        resp = client.post(
            "/oauth/approve",
            data={"tx_id": tx["tx_id"], "csrf_token": tx["csrf_token"], "operator_pin": tx["pin"], "action": "approve"},
            follow_redirects=False,
        )
        return urllib.parse.parse_qs(urllib.parse.urlsplit(resp.headers["location"]).query)["code"][0]

    def _assertion(aud_url: str, jti: str) -> str:
        now = _time.time()
        return _jwt.encode(
            {"iss": cid, "sub": cid, "aud": aud_url, "iat": now, "exp": now + 60, "jti": jti},
            ec_priv,
            algorithm="ES256",
            headers={"kid": "k-p6"},
        )

    # Wrong aud (resource URL instead of issuer URL) must be rejected
    c1 = _get_code()
    r_bad = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": c1,
            "redirect_uri": cb,
            "client_id": cid,
            "code_verifier": verifier,
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": _assertion(f"{public_url}/oauth/token", "p6_bad_aud"),
        },
    )
    assert r_bad.status_code == 401
    assert r_bad.json()["error"] == "invalid_client"

    # Correct aud (oauth_issuer/oauth/token) succeeds
    c2 = _get_code()
    r_ok = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": c2,
            "redirect_uri": cb,
            "client_id": cid,
            "code_verifier": verifier,
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": _assertion(f"{oauth_issuer}/oauth/token", "p6_ok_aud"),
        },
    )
    assert r_ok.status_code == 200
    ok_acc, claims, _ = prov._verify_token(
        r_ok.json()["access_token"],
        expected_resource=f"{public_url}/mcp",
        expected_issuer=oauth_issuer,
    )
    assert ok_acc is True
    assert claims is not None
    assert claims["iss"] == oauth_issuer
    assert claims["aud"] == f"{public_url}/mcp"


def test_cimd_offline_access_grant_type_drop_and_diagnostics(tmp_path, caplog):
    """
    CIMD offline_access eligibility & diagnostics:
    - CIMD client without refresh_token grant requesting offline_access is rejected at /oauth/authorize.
    - CIMD client dropping refresh_token between /oauth/authorize and /oauth/token is rejected with
      invalid_scope at /oauth/token rather than silently omitting refresh_token.
    - Logs identify client_type=cimd and never expose authorization codes or tokens.
    """
    import hashlib
    import logging
    import urllib.parse
    from base64 import urlsafe_b64encode

    from starlette.testclient import TestClient

    from mcp_win_stdio.core.tunnel import TunnelAuthMiddleware
    from mcp_win_stdio.core.tunnel_auth.oauth import OAuthProvider
    from mcp_win_stdio.server.server import mcp

    cid = "https://cimd-offline.example.com/oauth/client.json"
    cb = "https://cimd-offline.example.com/callback"
    active_grants = [["authorization_code"]]

    class _GrantSwitchingTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if str(request.url) == cid:
                return httpx.Response(
                    200,
                    headers={"Content-Type": "application/json", "Cache-Control": "no-store"},
                    json={
                        "client_id": cid,
                        "client_name": "CIMD Offline Test",
                        "redirect_uris": [cb],
                        "grant_types": active_grants[0],
                        "token_endpoint_auth_method": "none",
                    },
                )
            return httpx.Response(404, headers={"Content-Type": "application/json"}, json={"error": "not_found"})

    state_file = tmp_path / "oauth_cimd_offline.json"
    public_url = "https://tunnel.example.com"
    resolver = CIMDResolver(redirect_uri_validator=is_valid_redirect_uri, transport=_GrantSwitchingTransport())
    prov = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        state_path=state_file,
        cimd_resolver=resolver,
    )
    app = mcp.streamable_http_app()
    app.add_middleware(TunnelAuthMiddleware, auth_provider=prov, permission_mode="read_only")

    verifier = "v_" + "m" * 48
    challenge = urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")

    with TestClient(app) as client, caplog.at_level(logging.INFO, logger="mcp_win_stdio.tunnel.oauth"):
        # 1) Rejected at /oauth/authorize when CIMD metadata lacks refresh_token
        rej_auth = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": cid,
                "redirect_uri": cb,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "mcp:read offline_access",
                "resource": f"{public_url}/mcp",
                "state": "cimd-inelig",
            },
            follow_redirects=False,
        )
        assert rej_auth.status_code == 302
        qs_err = urllib.parse.parse_qs(urllib.parse.urlsplit(rej_auth.headers["location"]).query)
        assert qs_err["error"] == ["invalid_scope"]
        assert qs_err["state"] == ["cimd-inelig"]

        # 2) Allowed at /oauth/authorize when refresh_token is present, then dropped before /oauth/token
        active_grants[0] = ["authorization_code", "refresh_token"]
        auth_ok = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": cid,
                "redirect_uri": cb,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "mcp:read offline_access",
                "resource": f"{public_url}/mcp",
                "state": "cimd-drop",
            },
        )
        assert auth_ok.status_code == 200
        assert len(prov._pending_authorizations) == 1
        tx = next(iter(prov._pending_authorizations.values()))

        approve = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx["tx_id"],
                "csrf_token": tx["csrf_token"],
                "operator_pin": tx["pin"],
                "action": "approve",
            },
            follow_redirects=False,
        )
        assert approve.status_code == 302
        code = urllib.parse.parse_qs(urllib.parse.urlsplit(approve.headers["location"]).query)["code"][0]

        # Metadata drops refresh_token before token exchange
        active_grants[0] = ["authorization_code"]
        tok_rej = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": cb,
                "client_id": cid,
                "code_verifier": verifier,
            },
        )
        assert tok_rej.status_code == 400
        assert tok_rej.json()["error"] == "invalid_scope"

    diag_lines = [r.message for r in caplog.records if "OAuth offline_access diagnostic:" in r.message]
    assert any(
        "stage=authorize" in m
        and "outcome=rejected_ineligible_offline_access" in m
        and "client_type=cimd" in m
        and "offline_access_requested=true" in m
        and "client_allows_refresh=false" in m
        and "refresh_token_issued=false" in m
        for m in diag_lines
    )
    assert any(
        "stage=token" in m
        and "outcome=rejected_ineligible_offline_access" in m
        and "client_type=cimd" in m
        and "offline_access_requested=true" in m
        and "client_allows_refresh=false" in m
        and "refresh_token_issued=false" in m
        for m in diag_lines
    )
    joined = "\n".join(diag_lines)
    assert code not in joined
    assert tx["pin"] not in joined


def test_cimd_positive_refresh_lifecycle_rotating_and_sliding(tmp_path, caplog):
    """
    Positive CIMD lifecycle test for both default rotating and explicit server-side sliding policies:
    - CIMD metadata permits authorization_code and refresh_token.
    - Authorize with mcp:read offline_access succeeds.
    - Token exchange issues refresh_token.
    - Refresh-token exchange succeeds under rotating (new token) and sliding (same token).
    - Emits structured non-sensitive refresh lifecycle diagnostics with client_type=cimd.
    """
    import hashlib
    import logging
    import urllib.parse
    from base64 import urlsafe_b64encode

    from starlette.testclient import TestClient

    from mcp_win_stdio.core.tunnel import TunnelAuthMiddleware
    from mcp_win_stdio.core.tunnel_auth.oauth import OAuthProvider
    from mcp_win_stdio.server.server import mcp
    from tests.helpers.oauth import StaticCIMDTransport

    cid_rot = "https://cimd-rot.example.com/oauth/client.json"
    cb_rot = "https://cimd-rot.example.com/callback"
    cid_slide = "https://cimd-slide.example.com/oauth/client.json"
    cb_slide = "https://cimd-slide.example.com/callback"

    docs = {
        cid_rot: {
            "client_id": cid_rot,
            "client_name": "CIMD Rotating Client",
            "redirect_uris": [cb_rot],
            "grant_types": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_method": "none",
        },
        cid_slide: {
            "client_id": cid_slide,
            "client_name": "CIMD Sliding Client",
            "redirect_uris": [cb_slide],
            "grant_types": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_method": "none",
        },
    }

    state_file = tmp_path / "oauth_cimd_pos.json"
    public_url = "https://tunnel.example.com"
    resolver = CIMDResolver(
        redirect_uri_validator=is_valid_redirect_uri,
        transport=StaticCIMDTransport(docs),
    )
    prov = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        state_path=state_file,
        cimd_resolver=resolver,
        client_refresh_policies={cid_slide: "sliding"},
    )
    app = mcp.streamable_http_app()
    app.add_middleware(TunnelAuthMiddleware, auth_provider=prov, permission_mode="read_only")

    secrets_seen: list[str] = []

    def _run_auth_and_exchange(client: TestClient, cid: str, cb: str, state_val: str) -> dict:
        verifier = "v_" + state_val + "_" + "k" * 44
        challenge = urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        auth = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": cid,
                "redirect_uri": cb,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "mcp:read offline_access",
                "resource": f"{public_url}/mcp",
                "state": state_val,
            },
        )
        assert auth.status_code == 200
        tx = next(t for t in prov._pending_authorizations.values() if t["client_id"] == cid)
        secrets_seen.append(str(tx["pin"]))
        approve = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx["tx_id"],
                "csrf_token": tx["csrf_token"],
                "operator_pin": tx["pin"],
                "action": "approve",
            },
            follow_redirects=False,
        )
        assert approve.status_code == 302
        code = urllib.parse.parse_qs(urllib.parse.urlsplit(approve.headers["location"]).query)["code"][0]
        secrets_seen.append(code)
        tok = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": cb,
                "client_id": cid,
                "code_verifier": verifier,
            },
        )
        assert tok.status_code == 200
        data = tok.json()
        assert "refresh_token" in data
        secrets_seen.extend([data["access_token"], data["refresh_token"]])
        return data

    with TestClient(app) as client, caplog.at_level(logging.INFO, logger="mcp_win_stdio.tunnel.oauth"):
        # 1) Default rotating CIMD client
        rot_tok = _run_auth_and_exchange(client, cid_rot, cb_rot, "rot1")
        rot_ref = client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": rot_tok["refresh_token"],
                "client_id": cid_rot,
            },
        )
        assert rot_ref.status_code == 200
        rot_ref_data = rot_ref.json()
        assert rot_ref_data["refresh_token"] != rot_tok["refresh_token"]
        secrets_seen.extend([rot_ref_data["access_token"], rot_ref_data["refresh_token"]])

        # 2) Server-configured sliding CIMD client
        slide_tok = _run_auth_and_exchange(client, cid_slide, cb_slide, "slide1")
        slide_ref = client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": slide_tok["refresh_token"],
                "client_id": cid_slide,
            },
        )
        assert slide_ref.status_code == 200
        slide_ref_data = slide_ref.json()
        assert slide_ref_data["refresh_token"] == slide_tok["refresh_token"]
        secrets_seen.extend([slide_ref_data["access_token"], slide_ref_data["refresh_token"]])

    diag_lines = [r.message for r in caplog.records if "OAuth refresh diagnostic:" in r.message]
    for event, outcome in (
        ("refresh_request_received", "received"),
        ("refresh_client_eligible", "eligible"),
        ("refresh_token_accepted", "accepted"),
        ("refresh_succeeded", "succeeded"),
    ):
        assert any(f"event={event}" in m and f"outcome={outcome}" in m and "client_type=cimd" in m for m in diag_lines)

    assert any(
        "event=refresh_succeeded" in m and "client_type=cimd" in m and "refresh_policy=rotating" in m
        for m in diag_lines
    )
    assert any(
        "event=refresh_succeeded" in m and "client_type=cimd" in m and "refresh_policy=sliding" in m
        for m in diag_lines
    )

    joined = "\n".join(diag_lines)
    for secret in secrets_seen:
        assert secret not in joined
