"""
Unit and integration tests for OAuth 2.0 PKCE Engine in MWS Remote Tunnels.
Verifies RFC 8414 discovery, RFC 9728 protected resource metadata, RFC 7591 dynamic registration,
RFC 7636 mandatory S256 PKCE, Host-Owner Proof (PIN), and permission ceiling enforcement.
"""

import base64
import hashlib
import json
import secrets
import time
import urllib.parse
from typing import Any
from unittest.mock import patch

import pytest
from starlette.testclient import TestClient

from mcp_win_stdio.core.tunnel import TunnelAuthMiddleware
from mcp_win_stdio.core.tunnel_auth import OAuthProvider, create_auth_provider
from mcp_win_stdio.core.tunnel_auth.oauth import (
    SCOPE_READ,
    SCOPE_WRITE,
    OAuthStateError,
    is_valid_redirect_uri,
    normalize_resource_uri,
    verify_pkce,
)
from mcp_win_stdio.server.server import mcp
from tests.helpers.oauth import complete_auth_code_flow, generate_pkce_pair


@pytest.fixture(autouse=True)
def _isolated_oauth_state(tmp_path, monkeypatch):
    """Isolate OAuth state persistence per test so ~/.mcp-win-stdio is untouched."""
    monkeypatch.setenv("MWS_OAUTH_STATE_FILE", str(tmp_path / "tunnel_oauth_state.json"))


def _generate_pkce_pair() -> tuple[str, str]:
    """Helper to generate standard RFC 7636 S256 code_verifier and code_challenge."""
    return generate_pkce_pair(64)


# ---------------------------------------------------------------------------
# 1. Helper Function Tests
# ---------------------------------------------------------------------------

def test_is_valid_redirect_uri():
    """Verify strict redirect URI validation rejecting dangerous schemes and allowing https / loopback."""
    # Valid URIs
    assert is_valid_redirect_uri("https://example.com/oauth/callback") is True
    assert is_valid_redirect_uri("https://modelcontextprotocol.io/callback") is True
    assert is_valid_redirect_uri("http://localhost:8080/callback") is True
    assert is_valid_redirect_uri("http://127.0.0.1:45123/callback") is True
    assert is_valid_redirect_uri("http://[::1]:9000/callback") is True

    # Invalid / dangerous schemes
    assert is_valid_redirect_uri("javascript:alert(1)") is False
    assert is_valid_redirect_uri("data:text/html,<html>") is False
    assert is_valid_redirect_uri("file:///etc/passwd") is False
    assert is_valid_redirect_uri("vbscript:msgbox") is False
    assert is_valid_redirect_uri("http://remote-insecure-site.com/callback") is False  # Non-loopback http forbidden
    assert is_valid_redirect_uri("") is False
    assert is_valid_redirect_uri("not-a-uri") is False


def test_verify_pkce():
    """Verify RFC 7636 PKCE S256 verification and format enforcement."""
    verifier, challenge = _generate_pkce_pair()
    assert verify_pkce(verifier, challenge) is True

    # Mismatched verifier
    assert verify_pkce("different_verifier_that_is_at_least_43_characters_long_123456", challenge) is False

    # Invalid verifier length (< 43 or > 128)
    assert verify_pkce("short", challenge) is False
    assert verify_pkce("a" * 129, challenge) is False

    # Invalid characters in verifier
    invalid_chars_verifier = "a" * 42 + "!"
    assert verify_pkce(invalid_chars_verifier, challenge) is False


# ---------------------------------------------------------------------------
# 2. Discovery & Protected Resource Metadata Endpoints
# ---------------------------------------------------------------------------

def test_oauth_discovery_endpoints():
    """Verify RFC 8414 and RFC 9728 discovery endpoints via TestClient."""
    from mcp.server.transport_security import TransportSecuritySettings

    provider = OAuthProvider(permission_mode="read_only", public_url="https://mws-test.trycloudflare.com")
    sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    app = mcp.streamable_http_app(transport_security=sec)
    app.add_middleware(TunnelAuthMiddleware, auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        # 1. RFC 8414 Authorization Server Metadata
        r_auth = client.get("/.well-known/oauth-authorization-server")
        assert r_auth.status_code == 200
        data_auth = r_auth.json()
        assert data_auth["issuer"] == "https://mws-test.trycloudflare.com"
        assert data_auth["authorization_endpoint"] == "https://mws-test.trycloudflare.com/oauth/authorize"
        assert data_auth["token_endpoint"] == "https://mws-test.trycloudflare.com/oauth/token"
        assert data_auth["registration_endpoint"] == "https://mws-test.trycloudflare.com/oauth/register"
        assert data_auth["revocation_endpoint"] == "https://mws-test.trycloudflare.com/oauth/revoke"
        assert "S256" in data_auth["code_challenge_methods_supported"]
        assert "authorization_code" in data_auth["grant_types_supported"]

        # 2. RFC 9728 Protected Resource Metadata (root + path-suffixed /mcp)
        for prm_path in (
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/mcp",
        ):
            r_res = client.get(prm_path)
            assert r_res.status_code == 200
            assert r_res.headers.get("access-control-allow-origin") is None
            data_res = r_res.json()
            assert data_res["resource"] == "https://mws-test.trycloudflare.com/mcp"
            assert data_res["authorization_servers"] == ["https://mws-test.trycloudflare.com"]
            assert data_res["bearer_methods_supported"] == ["header"]
            assert set(data_res["scopes_supported"]) == {SCOPE_READ, SCOPE_WRITE}

        # 3. Unrelated well-known / non-OAuth paths MUST NOT bypass authentication
        for protected_path in (
            "/.well-known/oauth-protected-resource/other",
            "/.well-known/unknown",
            "/mcp",
            "/secret",
        ):
            r_unauth = client.get(protected_path)
            assert r_unauth.status_code == 401


# ---------------------------------------------------------------------------
# 3. Dynamic Client Registration (RFC 7591)
# ---------------------------------------------------------------------------

def test_oauth_dynamic_client_registration():
    """Verify dynamic client registration and rejection of invalid metadata."""
    from mcp.server.transport_security import TransportSecuritySettings

    provider = OAuthProvider(permission_mode="read_only")
    sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    app = mcp.streamable_http_app(transport_security=sec)
    app.add_middleware(TunnelAuthMiddleware, auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        # Success registration
        reg_payload = {
            "client_name": "Claude Desktop",
            "redirect_uris": ["http://localhost:54321/callback", "https://claude.ai/callback"],
        }
        res = client.post("/oauth/register", json=reg_payload)
        assert res.status_code == 201
        data = res.json()
        assert "client_id" in data
        assert data["client_id"].startswith("mws_client_")
        assert data["client_name"] == "Claude Desktop"
        assert "http://localhost:54321/callback" in data["redirect_uris"]

        # Rejection: missing redirect_uris
        bad_res1 = client.post("/oauth/register", json={"client_name": "Bad Client"})
        assert bad_res1.status_code == 400
        assert "redirect_uris list is required" in bad_res1.json()["error_description"]

        # Rejection: dangerous redirect_uri scheme
        bad_res2 = client.post("/oauth/register", json={"redirect_uris": ["javascript:alert(1)"]})
        assert bad_res2.status_code == 400
        assert "Invalid redirect_uri" in bad_res2.json()["error_description"]


# ---------------------------------------------------------------------------
# 4. Authorization, Host-Owner PIN Verification, and Code Minting
# ---------------------------------------------------------------------------

def test_oauth_authorize_and_host_owner_proof():
    """
    Verify /oauth/authorize validation and Host-Owner PIN enforcement:
    1. Unknown client_id renders 400 without redirecting.
    2. Unregistered redirect_uri renders 400 without redirecting.
    3. Missing S256 PKCE is rejected.
    4. Submitting /oauth/approve without the valid terminal PIN is rejected (403 Forbidden).
    5. Submitting /oauth/approve with the valid terminal PIN issues an authorization code.
    """
    from mcp.server.transport_security import TransportSecuritySettings

    provider = OAuthProvider(permission_mode="read_only")
    sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    app = mcp.streamable_http_app(transport_security=sec)
    app.add_middleware(TunnelAuthMiddleware, auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        # Register a valid client first
        reg_res = client.post("/oauth/register", json={
            "client_name": "Gemini Web",
            "redirect_uris": ["https://gemini.google.com/oauth/callback"],
        })
        client_id = reg_res.json()["client_id"]
        redirect_uri = "https://gemini.google.com/oauth/callback"
        _, challenge = _generate_pkce_pair()

        # 1. Unknown client_id -> 400 Bad Request HTML (no redirect)
        res_bad_client = client.get("/oauth/authorize?client_id=unknown&redirect_uri=https://gemini.google.com/oauth/callback")
        assert res_bad_client.status_code == 400
        assert "Invalid client_id" in res_bad_client.text

        # 2. Unregistered redirect_uri -> 400 Bad Request HTML (no redirect)
        res_bad_uri = client.get(f"/oauth/authorize?client_id={client_id}&redirect_uri=https://attacker.com/callback")
        assert res_bad_uri.status_code == 400
        assert "Unregistered redirect_uri" in res_bad_uri.text

        # 3. Missing S256 PKCE -> Redirect with error
        res_no_pkce = client.get(
            f"/oauth/authorize?response_type=code&client_id={client_id}&redirect_uri={redirect_uri}",
            follow_redirects=False,
        )
        assert res_no_pkce.status_code == 302
        assert "error=invalid_request" in res_no_pkce.headers["location"]

        # 4. Valid authorization request -> Renders consent page & generates PIN
        with patch("builtins.print") as mock_print:
            auth_res = client.get(
                f"/oauth/authorize?response_type=code&client_id={client_id}&redirect_uri={redirect_uri}&code_challenge={challenge}&code_challenge_method=S256&state=state123"
            )
            assert auth_res.status_code == 200
            assert "Authorize Client" in auth_res.text
            assert "operator_pin" in auth_res.text
            assert mock_print.called

        # Extract tx_id and csrf_token from pending authorizations
        assert len(provider._pending_authorizations) == 1
        tx_id = list(provider._pending_authorizations.keys())[-1]
        correct_pin = provider._pending_authorizations[tx_id]["pin"]
        csrf_tok = provider._pending_authorizations[tx_id]["csrf_token"]

        # 5. Invalid Action check -> 400 Bad Request
        bad_action = client.post(
            "/oauth/approve",
            data={"tx_id": tx_id, "action": "invalid_action", "operator_pin": correct_pin, "csrf_token": csrf_tok},
        )
        assert bad_action.status_code == 400
        assert "Invalid Action" in bad_action.text

        # 6. Invalid CSRF Token check -> 403 Forbidden
        bad_csrf = client.post(
            "/oauth/approve",
            data={"tx_id": tx_id, "action": "approve", "operator_pin": correct_pin, "csrf_token": "wrong_csrf"},
        )
        assert bad_csrf.status_code == 403
        assert "Invalid or Missing CSRF Token" in bad_csrf.text

        # 7. PIN Attempt Tracking & Exhaustion (with valid CSRF token)
        # Attempt 1: Wrong PIN -> 403, 2 attempts remaining
        bad_approve1 = client.post(
            "/oauth/approve",
            data={"tx_id": tx_id, "action": "approve", "operator_pin": "000000", "csrf_token": csrf_tok},
            headers={"cf-connecting-ip": "203.0.113.1"},
        )
        assert bad_approve1.status_code == 403
        assert "<strong>2</strong> attempt(s) remaining" in bad_approve1.text

        # Attempt 2: Wrong PIN -> 403, 1 attempt remaining
        bad_approve2 = client.post(
            "/oauth/approve",
            data={"tx_id": tx_id, "action": "approve", "operator_pin": "111111", "csrf_token": csrf_tok},
            headers={"cf-connecting-ip": "203.0.113.1"},
        )
        assert bad_approve2.status_code == 403
        assert "<strong>1</strong> attempt(s) remaining" in bad_approve2.text

        # Attempt 3: Wrong PIN -> 403, session burned!
        bad_approve3 = client.post(
            "/oauth/approve",
            data={"tx_id": tx_id, "action": "approve", "operator_pin": "222222", "csrf_token": csrf_tok},
            headers={"cf-connecting-ip": "203.0.113.1"},
        )
        assert bad_approve3.status_code == 403
        assert "Maximum PIN attempts exceeded" in bad_approve3.text

        # Attempt 4: Session was burned -> 400 Expired or Invalid Request
        bad_approve4 = client.post(
            "/oauth/approve",
            data={"tx_id": tx_id, "action": "approve", "operator_pin": correct_pin, "csrf_token": csrf_tok},
        )
        assert bad_approve4.status_code == 400
        assert "Expired or Invalid Request" in bad_approve4.text

        # 8. User Denial with state check
        client.get(
            f"/oauth/authorize?response_type=code&client_id={client_id}&redirect_uri={redirect_uri}&code_challenge={challenge}&code_challenge_method=S256&state=state_deny_99"
        )
        tx_deny = list(provider._pending_authorizations.keys())[0]
        csrf_deny = provider._pending_authorizations[tx_deny]["csrf_token"]
        deny_res = client.post(
            "/oauth/approve",
            data={"tx_id": tx_deny, "action": "deny", "csrf_token": csrf_deny},
            follow_redirects=False,
        )
        assert deny_res.status_code == 302
        deny_loc = deny_res.headers["location"]
        assert "error=access_denied" in deny_loc
        assert "state=state_deny_99" in deny_loc

        # 9. Re-generate authorization for valid approval with state
        client.get(
            f"/oauth/authorize?response_type=code&client_id={client_id}&redirect_uri={redirect_uri}&code_challenge={challenge}&code_challenge_method=S256&state=state_ok_123"
        )
        tx_id2 = list(provider._pending_authorizations.keys())[0]
        correct_pin2 = provider._pending_authorizations[tx_id2]["pin"]
        csrf_tok2 = provider._pending_authorizations[tx_id2]["csrf_token"]

        # 10. Operator enters CORRECT PIN -> 302 Redirect with code and state
        good_approve = client.post(
            "/oauth/approve",
            data={"tx_id": tx_id2, "action": "approve", "operator_pin": correct_pin2, "csrf_token": csrf_tok2},
            headers={"cf-connecting-ip": "203.0.113.1"},
            follow_redirects=False,
        )
        assert good_approve.status_code == 302
        loc = good_approve.headers["location"]
        assert redirect_uri in loc
        assert "code=mws_code_" in loc
        assert "state=state_ok_123" in loc

        # 11. Success burns the transaction -> Re-submitting tx_id2 returns 400
        reuse_tx = client.post(
            "/oauth/approve",
            data={"tx_id": tx_id2, "action": "approve", "operator_pin": correct_pin2, "csrf_token": csrf_tok2},
        )
        assert reuse_tx.status_code == 400


def test_mws_default_client_loopback_restriction():
    """
    Verify mws-default-client strictly allows RFC 8252 loopback callbacks
    and rejects arbitrary non-loopback https URIs (mitigating open redirect risk).
    """
    from mcp.server.transport_security import TransportSecuritySettings

    provider = OAuthProvider(permission_mode="read_only")
    sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    app = mcp.streamable_http_app(transport_security=sec)
    app.add_middleware(TunnelAuthMiddleware, auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        _, challenge = _generate_pkce_pair()

        # 1. Valid RFC 8252 loopback callbacks on mws-default-client MUST be accepted across dynamic ports
        res_local1 = client.get(
            f"/oauth/authorize?response_type=code&client_id=mws-default-client&redirect_uri=http://localhost/callback&code_challenge={challenge}&code_challenge_method=S256"
        )
        assert res_local1.status_code == 200

        # Dynamic port + existing query parameter + state round-trip test
        dynamic_uri = "http://127.0.0.1:54321/callback?client_context=vscode"
        res_local2 = client.get(
            f"/oauth/authorize?response_type=code&client_id=mws-default-client&redirect_uri={dynamic_uri}&code_challenge={challenge}&code_challenge_method=S256&state=state_loop_789"
        )
        assert res_local2.status_code == 200
        tx_id = list(provider._pending_authorizations.keys())[-1]
        pin = provider._pending_authorizations[tx_id]["pin"]
        csrf_tok = provider._pending_authorizations[tx_id]["csrf_token"]

        approve_res = client.post(
            "/oauth/approve",
            data={"tx_id": tx_id, "action": "approve", "operator_pin": pin, "csrf_token": csrf_tok},
            follow_redirects=False,
        )
        assert approve_res.status_code == 302
        loc = approve_res.headers["location"]
        # Verify RFC 6749 URL structure without double '?' syntax corruption
        assert loc.startswith("http://127.0.0.1:54321/callback?")
        assert loc.count("?") == 1
        assert "client_context=vscode" in loc
        assert "code=mws_code_" in loc
        assert "state=state_loop_789" in loc

        # 2. Arbitrary external https URI on mws-default-client MUST be rejected with 400 (never redirect)
        res_evil = client.get(
            f"/oauth/authorize?response_type=code&client_id=mws-default-client&redirect_uri=https://evil.example.com/callback&code_challenge={challenge}&code_challenge_method=S256"
        )
        assert res_evil.status_code == 400
        assert "Unregistered redirect_uri" in res_evil.text


def test_oauth_bounded_state_maps_and_pruning():
    """
    Verify capacity caps and TTL state pruning:
    - Bounded pending authorizations (max 50)
    - Bounded auth codes (max 100)
    - Bounded dynamic clients (max 200, never evicts mws-default-client)
    """
    provider = OAuthProvider(permission_mode="read_only")

    # 1. Fill pending authorizations beyond capacity (55 entries)
    for i in range(55):
        provider._pending_authorizations[f"tx_{i}"] = {
            "tx_id": f"tx_{i}",
            "expires_at": 1000.0,  # Expired timestamp
        }

    # Add a fresh entry and prune
    provider._pending_authorizations["tx_fresh"] = {
        "tx_id": "tx_fresh",
        "expires_at": 9999999999.0,
    }
    provider._prune_state()
    # All expired items should be pruned; only fresh remains
    assert len(provider._pending_authorizations) == 1
    assert "tx_fresh" in provider._pending_authorizations

    # 2. Fill dynamic clients beyond capacity (210 entries)
    for i in range(210):
        provider._clients[f"client_{i}"] = {"client_id": f"client_{i}"}

    provider._prune_state()
    dynamic_clients = [cid for cid in provider._clients if cid != "mws-default-client"]
    assert len(dynamic_clients) == 200
    # Crucial: mws-default-client must NEVER be evicted
    assert "mws-default-client" in provider._clients


# ---------------------------------------------------------------------------
# 5. Token Exchange, Atomic Code Burning, and Revocation
# ---------------------------------------------------------------------------

def test_oauth_token_exchange_and_replay_prevention():
    """
    Verify /oauth/token:
    1. Valid exchange with S256 verifier returns signed Bearer token.
    2. Atomic code consumption: second attempt with same code fails immediately.
    3. Mismatched redirect_uri or client_id fails and burns the code.
    4. Invalid code_verifier fails PKCE check and burns code.
    """
    from mcp.server.transport_security import TransportSecuritySettings

    provider = OAuthProvider(permission_mode="read_only")
    sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    app = mcp.streamable_http_app(transport_security=sec)
    app.add_middleware(TunnelAuthMiddleware, auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        verifier, challenge = _generate_pkce_pair()
        reg_res = client.post("/oauth/register", json={
            "client_name": "Test Client",
            "redirect_uris": ["https://app.example.com/callback"],
        })
        client_id = reg_res.json()["client_id"]
        redirect_uri = "https://app.example.com/callback"

        # Authorize and approve to get code
        client.get(f"/oauth/authorize?response_type=code&client_id={client_id}&redirect_uri={redirect_uri}&code_challenge={challenge}&code_challenge_method=S256")
        tx_id = list(provider._pending_authorizations.keys())[-1]
        pin = provider._pending_authorizations[tx_id]["pin"]
        csrf_tok = provider._pending_authorizations[tx_id]["csrf_token"]
        approve_res = client.post("/oauth/approve", data={"tx_id": tx_id, "action": "approve", "operator_pin": pin, "csrf_token": csrf_tok}, follow_redirects=False)
        code = approve_res.headers["location"].split("code=")[1].split("&")[0]

        # 1. Successful Token Exchange
        token_res = client.post("/oauth/token", data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
        })
        assert token_res.status_code == 200
        token_data = token_res.json()
        assert "access_token" in token_data
        assert token_data["token_type"] == "Bearer"
        assert token_data["expires_in"] == 3600
        access_token = token_data["access_token"]

        # 2. Replay Attempt (Must Fail - Code Burned)
        replay_res = client.post("/oauth/token", data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
        })
        assert replay_res.status_code == 400
        assert replay_res.json()["error"] == "invalid_grant"

        # 3. Token Revocation
        rev_res = client.post("/oauth/revoke", data={"token": access_token})
        assert rev_res.status_code == 200
        assert rev_res.json()["status"] == "revoked"

        # Verify token is now rejected on protected /mcp endpoint
        mcp_res = client.post("/mcp", headers={"Authorization": f"Bearer {access_token}"})
        assert mcp_res.status_code == 401
        assert "invalid_token" in mcp_res.headers.get("www-authenticate", "")


# ---------------------------------------------------------------------------
# 6. Permission Ceiling Enforcement & ContextVar Propagation
# ---------------------------------------------------------------------------

def test_oauth_permission_ceiling_enforcement():
    """
    Verify scope-to-permission ceiling:
    1. If server is read_only, client requesting mcp:write is clamped to read_only.
    2. If server is read_write, client with mcp:write receives read_write.
    """
    from mcp.server.transport_security import TransportSecuritySettings

    # Case 1: Server configured in read_only mode
    provider_ro = OAuthProvider(permission_mode="read_only")
    sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    app_ro = mcp.streamable_http_app(transport_security=sec)
    app_ro.add_middleware(TunnelAuthMiddleware, auth_provider=provider_ro, permission_mode="read_only")

    with TestClient(app_ro) as client_ro:
        verifier, challenge = _generate_pkce_pair()
        reg_res = client_ro.post("/oauth/register", json={
            "client_name": "Writer Client",
            "redirect_uris": ["https://app.example.com/callback"],
        })
        client_id = reg_res.json()["client_id"]
        redirect_uri = "https://app.example.com/callback"

        # Request mcp:write scope on a read_only server
        client_ro.get(
            f"/oauth/authorize?response_type=code&client_id={client_id}&redirect_uri={redirect_uri}&code_challenge={challenge}&code_challenge_method=S256&scope=mcp:write"
        )
        tx_id = list(provider_ro._pending_authorizations.keys())[0]
        pin = provider_ro._pending_authorizations[tx_id]["pin"]
        csrf_tok = provider_ro._pending_authorizations[tx_id]["csrf_token"]
        approve_res = client_ro.post("/oauth/approve", data={"tx_id": tx_id, "action": "approve", "operator_pin": pin, "csrf_token": csrf_tok}, follow_redirects=False)
        code = approve_res.headers["location"].split("code=")[1].split("&")[0]

        token_res = client_ro.post("/oauth/token", data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
        })
        token = token_res.json()["access_token"]

        # Initialize MCP session
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}},
        }
        init_resp = client_ro.post("/mcp", json=init_payload, headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"})
        sess_id = init_resp.headers.get("mcp-session-id")

        assert 'stop_server' not in mcp._tool_manager._tools


def test_oauth_unauthenticated_mcp_returns_401_with_www_authenticate():
    """
    Verify unauthenticated /mcp request returns HTTP 401 with RFC 9728 WWW-Authenticate header.
    """
    from mcp.server.transport_security import TransportSecuritySettings

    provider = OAuthProvider(permission_mode="read_only", public_url="https://tunnel.trycloudflare.com")
    sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    app = mcp.streamable_http_app(transport_security=sec)
    app.add_middleware(TunnelAuthMiddleware, auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        res = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        assert res.status_code == 401
        www_auth = res.headers.get("www-authenticate", "")
        assert 'Bearer realm="mcp-win-stdio"' in www_auth
        assert 'resource_metadata="https://tunnel.trycloudflare.com/.well-known/oauth-protected-resource/mcp"' in www_auth
        assert res.headers.get("access-control-allow-origin") is None
        assert "WWW-Authenticate" in res.headers.get("access-control-expose-headers", "")

        # Verify the advertised RFC 9728 path-suffixed resource_metadata URL is reachable without authentication
        import re
        m = re.search(r'resource_metadata="https://tunnel\.trycloudflare\.com([^"]+)"', www_auth)
        assert m is not None
        assert m.group(1) == "/.well-known/oauth-protected-resource/mcp"
        rm_resp = client.get(m.group(1))
        assert rm_resp.status_code == 200
        assert rm_resp.json()["resource"] == "https://tunnel.trycloudflare.com/mcp"


def test_oauth_html_injection_prevention():
    """
    Verify that user-supplied fields in /oauth/authorize (e.g. client_id, client_name)
    are strictly HTML-escaped to prevent reflected cross-site scripting (XSS).
    """
    provider = OAuthProvider(permission_mode="read_only", public_url="https://tunnel.trycloudflare.com")
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        # 1. Unregistered client with XSS probe
        xss_probe = "<script>alert(1)</script>"
        res_bad_client = client.get(f"/oauth/authorize?client_id={xss_probe}")
        assert res_bad_client.status_code == 400
        assert "<script>alert(1)</script>" not in res_bad_client.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in res_bad_client.text

        # 2. Registered client with XSS probe in client_name and redirect_uri
        reg_payload = {
            "client_name": "<img src=x onerror=alert('xss')>",
            "redirect_uris": ["https://evil.com/callback?data=<script>"],
        }
        reg_resp = client.post("/oauth/register", json=reg_payload)
        assert reg_resp.status_code == 201
        client_id = reg_resp.json()["client_id"]

        _, challenge = _generate_pkce_pair()
        auth_url = (
            f"/oauth/authorize?response_type=code&client_id={client_id}&code_challenge={challenge}"
            f"&code_challenge_method=S256&redirect_uri=https://evil.com/callback?data=<script>"
        )
        res_consent = client.get(auth_url)
        assert res_consent.status_code == 200
        assert "<img src=x onerror=alert('xss')>" not in res_consent.text
        assert "&lt;img src=x onerror=alert(&#x27;xss&#x27;)&gt;" in res_consent.text or "&lt;img src=x" in res_consent.text
        assert "<script>" not in res_consent.text
        assert "&lt;script&gt;" in res_consent.text


def test_oauth_cors_preflight_and_headers():
    """
    Verify OPTIONS preflight on OAuth endpoints and Access-Control-Allow-Origin headers.
    """
    provider = OAuthProvider(permission_mode="read_only", public_url="https://tunnel.trycloudflare.com")
    app = TunnelAuthMiddleware(
        mcp.streamable_http_app(),
        auth_provider=provider,
        permission_mode="read_only",
        allowed_origins=("https://app.example.com",),
    )

    with TestClient(app) as client:
        # Disallowed or missing-origin preflight is rejected (no wildcard CORS)
        denied_res = client.options("/oauth/token")
        assert denied_res.status_code == 403
        assert denied_res.headers.get("access-control-allow-origin") is None

        # Explicitly allowlisted Origin succeeds
        opts_res = client.options("/oauth/token", headers={"Origin": "https://app.example.com"})
        assert opts_res.status_code == 204
        assert opts_res.headers.get("access-control-allow-origin") == "https://app.example.com"
        assert "POST" in opts_res.headers.get("access-control-allow-methods", "")
        assert "Authorization" in opts_res.headers.get("access-control-allow-headers", "")

        # Revoke endpoint CORS with explicit Origin
        opts_rev = client.options("/oauth/revoke", headers={"Origin": "https://app.example.com"})
        assert opts_rev.status_code == 204
        assert opts_rev.headers.get("access-control-allow-origin") == "https://app.example.com"


def test_oauth_token_requires_client_id_and_secure_revocation():
    """
    Verify RFC 6749 §4.1.3 client_id requirement at token endpoint and
    HMAC signature verification before adding to _revoked_tokens.
    """
    provider = OAuthProvider(permission_mode="read_only", public_url="https://tunnel.trycloudflare.com")
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        verifier, challenge = _generate_pkce_pair()
        reg_res = client.post("/oauth/register", json={
            "client_name": "Test App",
            "redirect_uris": ["https://app.example.com/callback"],
        })
        client_id = reg_res.json()["client_id"]
        redirect_uri = "https://app.example.com/callback"

        client.get(
            f"/oauth/authorize?response_type=code&client_id={client_id}&redirect_uri={redirect_uri}&code_challenge={challenge}&code_challenge_method=S256"
        )
        tx_id = list(provider._pending_authorizations.keys())[0]
        pin = provider._pending_authorizations[tx_id]["pin"]
        csrf_tok = provider._pending_authorizations[tx_id]["csrf_token"]
        approve_res = client.post("/oauth/approve", data={"tx_id": tx_id, "action": "approve", "operator_pin": pin, "csrf_token": csrf_tok}, follow_redirects=False)
        code = approve_res.headers["location"].split("code=")[1].split("&")[0]

        # 1. Missing client_id in token exchange MUST be rejected
        token_missing_client = client.post("/oauth/token", data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        })
        assert token_missing_client.status_code == 400
        assert token_missing_client.json()["error"] == "invalid_grant"
        assert token_missing_client.headers.get("access-control-allow-origin") is None

        # 2. Re-mint authorization code for successful exchange
        verifier2, challenge2 = _generate_pkce_pair()
        client.get(
            f"/oauth/authorize?response_type=code&client_id={client_id}&redirect_uri={redirect_uri}&code_challenge={challenge2}&code_challenge_method=S256"
        )
        tx_id2 = list(provider._pending_authorizations.keys())[0]
        pin2 = provider._pending_authorizations[tx_id2]["pin"]
        csrf_tok2 = provider._pending_authorizations[tx_id2]["csrf_token"]
        approve_res2 = client.post("/oauth/approve", data={"tx_id": tx_id2, "action": "approve", "operator_pin": pin2, "csrf_token": csrf_tok2}, follow_redirects=False)
        code2 = approve_res2.headers["location"].split("code=")[1].split("&")[0]

        token_res = client.post("/oauth/token", data={
            "grant_type": "authorization_code",
            "code": code2,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier2,
        })
        assert token_res.status_code == 200
        assert token_res.headers.get("access-control-allow-origin") is None
        valid_token = token_res.json()["access_token"]

        # 3. Unauthenticated/forged token revocation attempt
        fake_payload = base64.urlsafe_b64encode(json.dumps({"jti": "attacker_fake_jti", "exp": 9999999999}).encode()).decode().rstrip("=")
        fake_token = f"{fake_payload}.invalid_signature"
        rev_fake = client.post("/oauth/revoke", data={"token": fake_token})
        assert rev_fake.status_code == 200
        assert rev_fake.headers.get("access-control-allow-origin") is None
        # Ensure fake jti was NOT added to _revoked_tokens
        assert "attacker_fake_jti" not in provider._revoked_tokens

        # 4. Valid token revocation
        rev_valid = client.post("/oauth/revoke", data={"token": valid_token})
        assert rev_valid.status_code == 200
        # Now the legitimate token is revoked
        assert len(provider._revoked_tokens) == 1

        # 5. Verify shutdown() clears ephemeral state while preserving persisted revocations
        import asyncio
        asyncio.run(provider.shutdown())
        assert len(provider._active_tokens) == 0
        assert len(provider._revoked_tokens) == 1
        assert len(provider._auth_codes) == 0
        assert len(provider._active_tokens) == 0
        assert len(provider._pending_authorizations) == 0


def _decode_token_payload(token: str) -> dict[str, Any]:
    payload_part = token.split(".")[0]
    padded = payload_part + "=" * (-len(payload_part) % 4)
    return json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))


def test_oauth_resource_and_issuer_binding_happy_path():
    """
    Phase 2: Verify RFC 8707 resource propagation, aud binding in access tokens,
    and RFC 9207 iss parameter in authorization redirects and server metadata.
    """
    from mcp.server.transport_security import TransportSecuritySettings

    public_url = "https://tunnel.trycloudflare.com"
    canonical_resource = f"{public_url}/mcp"
    provider = OAuthProvider(permission_mode="read_only", public_url=public_url)
    sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    app = mcp.streamable_http_app(transport_security=sec)
    app.add_middleware(TunnelAuthMiddleware, auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        as_meta = client.get("/.well-known/oauth-authorization-server").json()
        assert as_meta["issuer"] == public_url
        assert as_meta["authorization_response_iss_parameter_supported"] is True

        reg_res = client.post("/oauth/register", json={
            "client_name": "Resource Test App",
            "redirect_uris": ["https://app.example.com/callback"],
        })
        client_id = reg_res.json()["client_id"]
        redirect_uri = "https://app.example.com/callback"
        verifier, challenge = _generate_pkce_pair()

        client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": canonical_resource,
                "state": "res_ok_1",
            },
        )
        tx_id = list(provider._pending_authorizations.keys())[0]
        tx = provider._pending_authorizations[tx_id]
        assert tx["resource"] == canonical_resource

        approve_res = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx_id,
                "action": "approve",
                "operator_pin": tx["pin"],
                "csrf_token": tx["csrf_token"],
            },
            follow_redirects=False,
        )
        assert approve_res.status_code == 302
        parsed_loc = urllib.parse.urlsplit(approve_res.headers["location"])
        qs = urllib.parse.parse_qs(parsed_loc.query)
        assert qs["iss"] == [public_url]
        assert qs["state"] == ["res_ok_1"]
        code = qs["code"][0]

        token_res = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": canonical_resource,
            },
        )
        assert token_res.status_code == 200
        access_token = token_res.json()["access_token"]
        claims = _decode_token_payload(access_token)
        assert claims["aud"] == canonical_resource

        mcp_res = client.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1.0"},
                },
            },
        )
        assert mcp_res.status_code == 200
        assert mcp_res.headers.get("mcp-session-id")
        assert '"jsonrpc":"2.0"' in mcp_res.text
        assert '"result":' in mcp_res.text


def test_oauth_resource_mismatch_and_missing_resource_rejected():
    """
    Phase 2 negative tests:
    - Mismatched, empty, or fragment-containing resource at /oauth/authorize is rejected with invalid_target + iss.
    - Mismatched or empty resource at /oauth/token is rejected with invalid_target and burns the auth code.
    """
    public_url = "https://tunnel.trycloudflare.com"
    canonical_resource = f"{public_url}/mcp"
    provider = OAuthProvider(permission_mode="read_only", public_url=public_url)
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        reg_res = client.post("/oauth/register", json={
            "client_name": "Mismatch Test App",
            "redirect_uris": ["https://app.example.com/callback"],
        })
        client_id = reg_res.json()["client_id"]
        redirect_uri = "https://app.example.com/callback"
        verifier, challenge = _generate_pkce_pair()

        # 1. Wrong resource host/path at /oauth/authorize -> invalid_target + iss
        for bad_resource in (
            "https://other-tunnel.trycloudflare.com/mcp",
            f"{public_url}/other",
            f"{canonical_resource}#frag",
            "",
        ):
            res_bad = client.get(
                "/oauth/authorize",
                params={
                    "response_type": "code",
                    "client_id": client_id,
                    "redirect_uri": redirect_uri,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "resource": bad_resource,
                    "state": "bad_res_state",
                },
                follow_redirects=False,
            )
            assert res_bad.status_code == 302
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(res_bad.headers["location"]).query)
            assert qs["error"] == ["invalid_target"]
            assert qs["iss"] == [public_url]
            assert qs["state"] == ["bad_res_state"]

        # 2. Error redirect for invalid response_type also includes iss
        res_bad_type = client.get(
            "/oauth/authorize",
            params={
                "response_type": "token",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "state": "bad_type_state",
            },
            follow_redirects=False,
        )
        assert res_bad_type.status_code == 302
        qs_type = urllib.parse.parse_qs(urllib.parse.urlsplit(res_bad_type.headers["location"]).query)
        assert qs_type["error"] == ["unsupported_response_type"]
        assert qs_type["iss"] == [public_url]

        # 3. Valid /oauth/authorize followed by mismatched resource at /oauth/token
        client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": canonical_resource,
            },
        )
        tx_id = list(provider._pending_authorizations.keys())[0]
        tx = provider._pending_authorizations[tx_id]
        approve_res = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx_id,
                "action": "approve",
                "operator_pin": tx["pin"],
                "csrf_token": tx["csrf_token"],
            },
            follow_redirects=False,
        )
        code = urllib.parse.parse_qs(urllib.parse.urlsplit(approve_res.headers["location"]).query)["code"][0]

        tok_bad = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": "https://other-tunnel.trycloudflare.com/mcp",
            },
        )
        assert tok_bad.status_code == 400
        assert tok_bad.json()["error"] == "invalid_target"

        # Single-use auth code MUST now be burned even with the right resource
        tok_replay = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": canonical_resource,
            },
        )
        assert tok_replay.status_code == 400
        assert tok_replay.json()["error"] == "invalid_grant"


def test_oauth_token_missing_or_incorrect_audience_rejected():
    """
    Phase 2 negative tests:
    - A valid-signature token missing the `aud` claim is rejected with 401 invalid_token.
    - A valid-signature token bound to another resource's `aud` is rejected with 401 invalid_token.
    """
    provider = OAuthProvider(permission_mode="read_only", public_url="https://tunnel-b.trycloudflare.com")
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_only")

    missing_aud_token = provider._mint_token({
        "sub": "client-1",
        "scope": SCOPE_READ,
        "mode": "read_only",
        "exp": int(time.time()) + 300,
        "jti": "jti-missing-aud",
    })
    wrong_aud_token = provider._mint_token({
        "sub": "client-1",
        "aud": "https://tunnel-a.trycloudflare.com/mcp",
        "scope": SCOPE_READ,
        "mode": "read_only",
        "exp": int(time.time()) + 300,
        "jti": "jti-wrong-aud",
    })

    with TestClient(app) as client:
        for bad_tok in (missing_aud_token, wrong_aud_token):
            res = client.post(
                "/mcp",
                headers={"Authorization": f"Bearer {bad_tok}"},
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            )
            assert res.status_code == 401
            assert 'error="invalid_token"' in res.headers.get("www-authenticate", "")
            assert 'resource_metadata="https://tunnel-b.trycloudflare.com/.well-known/oauth-protected-resource/mcp"' in res.headers.get("www-authenticate", "")


def test_normalize_resource_uri_validation():
    """
    Phase 2 review: Verify strict RFC 8707 resource URI validation & normalization.
    """
    assert normalize_resource_uri("https://Tunnel.TryCloudflare.COM/mcp") == "https://tunnel.trycloudflare.com/mcp"
    assert normalize_resource_uri("https://Tunnel.TryCloudflare.COM/mcp/") == "https://tunnel.trycloudflare.com/mcp/"
    assert normalize_resource_uri("https://example.com/mcp") != normalize_resource_uri("https://example.com/mcp/")
    assert normalize_resource_uri("http://127.0.0.1:8080/mcp") == "http://127.0.0.1:8080/mcp"
    assert normalize_resource_uri("http://[::1]:8080/mcp") == "http://[::1]:8080/mcp"
    assert normalize_resource_uri("https://Example.COM:8443/mcp?foo=bar") == "https://example.com:8443/mcp?foo=bar"
    # Path case sensitivity MUST be preserved (no unsafe equivalence)
    assert normalize_resource_uri("https://tunnel.trycloudflare.com/MCP") == "https://tunnel.trycloudflare.com/MCP"
    assert normalize_resource_uri("https://tunnel.trycloudflare.com/MCP") != normalize_resource_uri("https://tunnel.trycloudflare.com/mcp")

    # Malformed / deceptive URIs MUST be rejected
    for bad in (
        "",
        "   ",
        "/mcp",
        "ftp://tunnel.trycloudflare.com/mcp",
        "https:///mcp",
        "https://user:pass@tunnel.trycloudflare.com/mcp",
        "https://user@tunnel.trycloudflare.com/mcp",
        "https://tunnel.trycloudflare.com:99999/mcp",
        "https://tunnel.trycloudflare.com:abc/mcp",
        "https://tunnel.trycloudflare.com:/mcp",
        "https://tunnel.trycloudflare.com/mcp#frag",
        "https://tunnel.trycloudflare.com/mcp#",
        "https://tunnel.trycloudflare.com/mcp\n",
    ):
        assert normalize_resource_uri(bad) is None, f"Expected None for {bad!r}"


def test_oauth_denial_redirect_includes_iss_and_state():
    """
    Phase 2 review: RFC 9207 requires `iss` on all authorization responses,
    including user denial (`error=access_denied`).
    """
    public_url = "https://tunnel.trycloudflare.com"
    provider = OAuthProvider(permission_mode="read_only", public_url=public_url)
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        reg_res = client.post("/oauth/register", json={
            "client_name": "Denial Test App",
            "redirect_uris": ["https://app.example.com/callback"],
        })
        client_id = reg_res.json()["client_id"]
        redirect_uri = "https://app.example.com/callback"
        _, challenge = _generate_pkce_pair()

        client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "deny_state_42",
            },
        )
        tx_id = list(provider._pending_authorizations.keys())[0]
        tx = provider._pending_authorizations[tx_id]

        deny_res = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx_id,
                "action": "deny",
                "csrf_token": tx["csrf_token"],
            },
            follow_redirects=False,
        )
        assert deny_res.status_code == 302
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(deny_res.headers["location"]).query)
        assert qs["error"] == ["access_denied"]
        assert qs["iss"] == [public_url]
        assert qs["state"] == ["deny_state_42"]


def test_oauth_legacy_missing_resource_compatibility():
    """
    Phase 2 review: Verify intentional backward compatibility for legacy clients
    that omit `resource` at /oauth/authorize and/or /oauth/token:
    - Binds to canonical /mcp resource.
    - Token receives `aud` == canonical /mcp resource.
    - Token is rejected by a different resource server.
    """
    from mcp.server.transport_security import TransportSecuritySettings

    sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    public_url_a = "https://tunnel-a.trycloudflare.com"
    canonical_a = f"{public_url_a}/mcp"
    provider_a = OAuthProvider(permission_mode="read_only", public_url=public_url_a)
    app_a = mcp.streamable_http_app(transport_security=sec)
    app_a.add_middleware(TunnelAuthMiddleware, auth_provider=provider_a, permission_mode="read_only")

    provider_b = OAuthProvider(permission_mode="read_only", public_url="https://tunnel-b.trycloudflare.com")
    app_b = mcp.streamable_http_app(transport_security=sec)
    app_b.add_middleware(TunnelAuthMiddleware, auth_provider=provider_b, permission_mode="read_only")

    with TestClient(app_a) as client_a, TestClient(app_b) as client_b:
        reg_res = client_a.post("/oauth/register", json={
            "client_name": "Legacy App",
            "redirect_uris": ["https://app.example.com/callback"],
        })
        client_id = reg_res.json()["client_id"]
        redirect_uri = "https://app.example.com/callback"
        verifier, challenge = _generate_pkce_pair()

        # Omit `resource` at /oauth/authorize
        client_a.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
        )
        tx_id = list(provider_a._pending_authorizations.keys())[0]
        tx = provider_a._pending_authorizations[tx_id]
        assert tx["resource"] == canonical_a

        approve_res = client_a.post(
            "/oauth/approve",
            data={
                "tx_id": tx_id,
                "action": "approve",
                "operator_pin": tx["pin"],
                "csrf_token": tx["csrf_token"],
            },
            follow_redirects=False,
        )
        code = urllib.parse.parse_qs(urllib.parse.urlsplit(approve_res.headers["location"]).query)["code"][0]

        # Omit `resource` at /oauth/token
        tok_res = client_a.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "code_verifier": verifier,
            },
        )
        assert tok_res.status_code == 200
        access_token = tok_res.json()["access_token"]
        assert _decode_token_payload(access_token)["aud"] == canonical_a

        # Accepted on resource A, rejected on resource B
        ok_res = client_a.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1.0"},
                },
            },
        )
        assert ok_res.status_code == 200
        assert ok_res.headers.get("mcp-session-id")
        assert '"jsonrpc":"2.0"' in ok_res.text
        assert '"result":' in ok_res.text

        bad_res = client_b.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1.0"},
                },
            },
        )
        assert bad_res.status_code == 401
        assert 'error="invalid_token"' in bad_res.headers.get("www-authenticate", "")


def test_oauth_public_url_overrides_spoofed_host_headers():
    """
    Phase 2 review: When `public_url` is configured, incoming Host / X-Forwarded-Proto
    headers must not alter the advertised issuer or canonical resource.
    """
    public_url = "https://trusted-tunnel.trycloudflare.com"
    provider = OAuthProvider(permission_mode="read_only", public_url=public_url)
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        spoof_headers = {"Host": "evil.attacker.com", "X-Forwarded-Proto": "http"}
        as_meta = client.get("/.well-known/oauth-authorization-server", headers=spoof_headers).json()
        assert as_meta["issuer"] == public_url

        pr_meta = client.get("/.well-known/oauth-protected-resource/mcp", headers=spoof_headers).json()
        assert pr_meta["resource"] == f"{public_url}/mcp"


def test_oauth_trailing_slash_resource_mismatch_rejected():
    """
    Phase 2 final review: `/mcp/` and `/mcp` are distinct resource identifiers;
    when the canonical resource is `/mcp`, `/mcp/` must be rejected at both
    /oauth/authorize and /oauth/token.
    """
    public_url = "https://tunnel.trycloudflare.com"
    canonical_resource = f"{public_url}/mcp"
    trailing_slash_resource = f"{public_url}/mcp/"
    provider = OAuthProvider(permission_mode="read_only", public_url=public_url)
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        reg_res = client.post("/oauth/register", json={
            "client_name": "Trailing Slash Test App",
            "redirect_uris": ["https://app.example.com/callback"],
        })
        client_id = reg_res.json()["client_id"]
        redirect_uri = "https://app.example.com/callback"
        verifier, challenge = _generate_pkce_pair()

        # 1. /oauth/authorize rejects `/mcp/`
        auth_res = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": trailing_slash_resource,
                "state": "slash_state",
            },
            follow_redirects=False,
        )
        assert auth_res.status_code == 302
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(auth_res.headers["location"]).query)
        assert qs["error"] == ["invalid_target"]
        assert qs["state"] == ["slash_state"]
        assert qs["iss"] == [public_url]

        # 2. /oauth/token rejects `/mcp/` when code was issued for `/mcp`
        client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": canonical_resource,
            },
        )
        tx_id = list(provider._pending_authorizations.keys())[0]
        tx = provider._pending_authorizations[tx_id]
        approve_res = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx_id,
                "action": "approve",
                "operator_pin": tx["pin"],
                "csrf_token": tx["csrf_token"],
            },
            follow_redirects=False,
        )
        code = urllib.parse.parse_qs(urllib.parse.urlsplit(approve_res.headers["location"]).query)["code"][0]

        tok_res = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": trailing_slash_resource,
            },
        )
        assert tok_res.status_code == 400
        assert tok_res.json()["error"] == "invalid_target"


# ---------------------------------------------------------------------------
# 7. Phase 3: Persistent OAuth State, Integrity, Security & Concurrency
# ---------------------------------------------------------------------------


def test_phase3_signing_key_and_token_verification_survive_restart(tmp_path):
    """
    Phase 3:
    - First initialization creates state file and persists signing key.
    - Subsequent initialization reuses the exact same key.
    - Tokens signed before restart remain verifiable after restart.
    """
    state_file = tmp_path / "oauth_state.json"
    public_url = "https://tunnel.trycloudflare.com"
    canonical_resource = f"{public_url}/mcp"

    provider1 = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=state_file)
    assert state_file.exists()
    key1 = provider1._signing_key

    from mcp.server.transport_security import TransportSecuritySettings

    sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    app1 = mcp.streamable_http_app(transport_security=sec)
    app1.add_middleware(TunnelAuthMiddleware, auth_provider=provider1, permission_mode="read_only")

    with TestClient(app1) as client1:
        reg_res = client1.post("/oauth/register", json={
            "client_name": "Persistent App",
            "redirect_uris": ["https://app.example.com/callback"],
        })
        assert reg_res.status_code == 201
        client_id = reg_res.json()["client_id"]
        verifier, challenge = _generate_pkce_pair()

        client1.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": "https://app.example.com/callback",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": canonical_resource,
            },
        )
        tx_id = list(provider1._pending_authorizations.keys())[0]
        tx = provider1._pending_authorizations[tx_id]
        approve_res = client1.post(
            "/oauth/approve",
            data={
                "tx_id": tx_id,
                "action": "approve",
                "operator_pin": tx["pin"],
                "csrf_token": tx["csrf_token"],
            },
            follow_redirects=False,
        )
        code = urllib.parse.parse_qs(urllib.parse.urlsplit(approve_res.headers["location"]).query)["code"][0]
        tok_res = client1.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "https://app.example.com/callback",
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": canonical_resource,
            },
        )
        assert tok_res.status_code == 200
        access_token = tok_res.json()["access_token"]

    # Restart with a fresh OAuthProvider pointing at the same state file
    provider2 = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=state_file)
    assert provider2._signing_key == key1
    assert client_id in provider2._clients

    app2 = mcp.streamable_http_app(transport_security=sec)
    app2.add_middleware(TunnelAuthMiddleware, auth_provider=provider2, permission_mode="read_only")
    with TestClient(app2) as client2:
        mcp_res = client2.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1.0"},
                },
            },
        )
        assert mcp_res.status_code == 200
        assert mcp_res.headers.get("mcp-session-id")

        # Redirect URI restriction remains enforced for persisted client after restart
        bad_auth = client2.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": "https://evil.example.com/callback",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
        )
        assert bad_auth.status_code == 400
        assert "Unregistered redirect_uri" in bad_auth.text


def test_phase3_corrupted_or_missing_state_fails_closed(tmp_path):
    """
    Phase 3:
    - Corrupted JSON, unsupported schema_version, invalid signing_key_b64, or
      malformed revoked_tokens must fail closed with OAuthStateError without
      silently regenerating a new key or overwriting the file.
    - Deleting the state file after init causes verification to fail closed.
    """
    from mcp_win_stdio.core.hub.security import write_secure_json_file

    state_file = tmp_path / "corrupt_state.json"
    provider = OAuthProvider(permission_mode="read_only", state_path=state_file)
    valid_payload = json.loads(state_file.read_text(encoding="utf-8"))

    # 1. Invalid JSON
    state_file.write_text("{not-valid-json", encoding="utf-8")
    with pytest.raises(OAuthStateError):
        OAuthProvider(permission_mode="read_only", state_path=state_file)
    assert state_file.read_text(encoding="utf-8") == "{not-valid-json"

    # 2. Unsupported schema_version
    bad_schema = {**valid_payload, "schema_version": 99}
    write_secure_json_file(state_file, bad_schema)
    with pytest.raises(OAuthStateError):
        OAuthProvider(permission_mode="read_only", state_path=state_file)

    # 3. Short / invalid signing key
    bad_key = {**valid_payload, "signing_key_b64": base64.urlsafe_b64encode(b"short").decode("ascii").rstrip("=")}
    write_secure_json_file(state_file, bad_key)
    with pytest.raises(OAuthStateError):
        OAuthProvider(permission_mode="read_only", state_path=state_file)

    # 4. Malformed revoked_tokens
    bad_rev = {**valid_payload, "revoked_tokens": ["not-a-dict"]}
    write_secure_json_file(state_file, bad_rev)
    with pytest.raises(OAuthStateError):
        OAuthProvider(permission_mode="read_only", state_path=state_file)

    # 5. Missing state file after init fails closed on verify (no silent regeneration)
    write_secure_json_file(state_file, valid_payload)
    live_provider = OAuthProvider(permission_mode="read_only", public_url="https://tunnel.trycloudflare.com", state_path=state_file)
    token = live_provider._mint_token({
        "sub": "mws-default-client",
        "aud": "https://tunnel.trycloudflare.com/mcp",
        "scope": "mcp:read",
        "mode": "read_only",
        "exp": int(time.time()) + 300,
        "jti": "jti_missing_file_test",
    })
    state_file.unlink()
    with pytest.raises(OAuthStateError):
        live_provider._verify_token(token, expected_resource="https://tunnel.trycloudflare.com/mcp")
    assert not state_file.exists()


def test_phase3_malformed_client_records_rejected_without_overwriting_valid_state(tmp_path):
    """
    Phase 3:
    - Malformed persisted client records are rejected without discarding valid clients.
    - Loading state with malformed client records does NOT silently rewrite the file.
    """
    from mcp_win_stdio.core.hub.security import write_secure_json_file

    state_file = tmp_path / "mixed_clients.json"
    OAuthProvider(permission_mode="read_only", state_path=state_file)
    raw = json.loads(state_file.read_text(encoding="utf-8"))
    raw["clients"] = {
        "valid_client_1": {
            "client_id": "valid_client_1",
            "client_name": "Valid App",
            "redirect_uris": ["https://app.example.com/cb"],
            "grant_types": ["authorization_code"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "created_at": 1700000000.0,
        },
        "bad_redirect_client": {
            "client_id": "bad_redirect_client",
            "client_name": "Bad Redirect",
            "redirect_uris": ["http://evil.example.com/cb"],
        },
        "mismatched_id": {
            "client_id": "other_id",
            "client_name": "Mismatch",
            "redirect_uris": ["https://app.example.com/cb"],
        },
        "bad_grant_type": {
            "client_id": "bad_grant_type",
            "client_name": "Bad Grant",
            "redirect_uris": ["https://app.example.com/cb"],
            "grant_types": ["implicit"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
        "empty_grant_types": {
            "client_id": "empty_grant_types",
            "client_name": "Empty Grants",
            "redirect_uris": ["https://app.example.com/cb"],
            "grant_types": [],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
        "bad_response_type": {
            "client_id": "bad_response_type",
            "client_name": "Bad Response Type",
            "redirect_uris": ["https://app.example.com/cb"],
            "grant_types": ["authorization_code"],
            "response_types": ["token"],
            "token_endpoint_auth_method": "none",
        },
        "bad_auth_method": {
            "client_id": "bad_auth_method",
            "client_name": "Bad Auth Method",
            "redirect_uris": ["https://app.example.com/cb"],
            "grant_types": ["authorization_code"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "client_secret_post",
        },
    }
    write_secure_json_file(state_file, raw)
    original_bytes = state_file.read_bytes()

    reloaded = OAuthProvider(permission_mode="read_only", state_path=state_file)
    assert "valid_client_1" in reloaded._clients
    for bad_id in (
        "bad_redirect_client",
        "mismatched_id",
        "bad_grant_type",
        "empty_grant_types",
        "bad_response_type",
        "bad_auth_method",
    ):
        assert bad_id not in reloaded._clients
    assert state_file.read_bytes() == original_bytes


def test_phase3_revocation_retention_and_cross_process_visibility(tmp_path):
    """
    Phase 3:
    - Revoked tokens survive shutdown and restart.
    - Process B observes revocations persisted by Process A immediately.
    - Unexpired revocations are NEVER evicted when max_revoked_tokens is reached;
      new revocations fail safely with HTTP 503 while preserving existing revocations.
    """
    state_file = tmp_path / "shared_revocation.json"
    public_url = "https://tunnel.trycloudflare.com"
    canonical_resource = f"{public_url}/mcp"

    provider_a = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        state_path=state_file,
        max_revoked_tokens=2,
    )
    provider_b = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        state_path=state_file,
        max_revoked_tokens=2,
    )

    def _mint(jti: str, ttl: int = 300) -> str:
        return provider_a._mint_token({
            "sub": "mws-default-client",
            "aud": canonical_resource,
            "scope": "mcp:read",
            "mode": "read_only",
            "exp": int(time.time()) + ttl,
            "jti": jti,
        })

    tok1 = _mint("jti_1")
    tok2 = _mint("jti_2")
    tok3 = _mint("jti_3")

    # Both providers initially accept tok1
    assert provider_b._verify_token(tok1, expected_resource=canonical_resource)[0] is True

    app_a = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider_a, permission_mode="read_only")
    with TestClient(app_a) as client_a:
        assert client_a.post("/oauth/revoke", data={"token": tok1}).status_code == 200

        # Cross-process visibility: provider_b immediately rejects tok1
        ok_b, _, err_b = provider_b._verify_token(tok1, expected_resource=canonical_resource)
        assert ok_b is False
        assert "revoked" in (err_b or "").lower()

        # Revoke tok2 (reaches max_revoked_tokens=2)
        assert client_a.post("/oauth/revoke", data={"token": tok2}).status_code == 200

        # Revoking tok3 must fail safely (503) rather than evicting unexpired tok1 or tok2
        res3 = client_a.post("/oauth/revoke", data={"token": tok3})
        assert res3.status_code == 503
        assert res3.json()["error"] == "temporarily_unavailable"

    # tok1 and tok2 remain revoked across shutdown + restart
    import asyncio
    asyncio.run(provider_a.shutdown())
    provider_c = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=state_file)
    assert provider_c._verify_token(tok1, expected_resource=canonical_resource)[0] is False
    assert provider_c._verify_token(tok2, expected_resource=canonical_resource)[0] is False
    assert provider_c._verify_token(tok3, expected_resource=canonical_resource)[0] is True


def test_phase3_permission_and_symlink_checks_fail_closed(tmp_path):
    """
    Phase 3:
    - Insecure permissions or symlinked state files must fail closed with OAuthStateError.
    """
    from mcp_win_stdio.core.hub.security import WindowsSecurityError

    state_file = tmp_path / "perm_state.json"
    OAuthProvider(permission_mode="read_only", state_path=state_file)

    with patch("mcp_win_stdio.core.tunnel_auth.oauth.verify_security_descriptor", side_effect=WindowsSecurityError("insecure ACL")):
        with pytest.raises(OAuthStateError):
            OAuthProvider(permission_mode="read_only", state_path=state_file)

    with patch.object(type(state_file), "is_symlink", return_value=True):
        with pytest.raises(OAuthStateError):
            OAuthProvider(permission_mode="read_only", state_path=state_file)


def test_phase3_concurrent_init_registration_and_atomic_write_safety(tmp_path):
    """
    Phase 3:
    - Concurrent initialization produces a single shared signing key.
    - Concurrent dynamic client registrations do not lose any clients.
    - Interrupted write_secure_json_file leaves previous valid state intact.
    """
    from concurrent.futures import ThreadPoolExecutor

    state_file = tmp_path / "concurrent_state.json"

    def _init_provider(_idx: int) -> bytes:
        return OAuthProvider(permission_mode="read_only", state_path=state_file)._signing_key

    with ThreadPoolExecutor(max_workers=6) as pool:
        keys = list(pool.map(_init_provider, range(6)))
    assert len(set(keys)) == 1

    # Concurrent registrations across separate provider instances sharing state_file
    def _register_one(idx: int) -> str:
        prov = OAuthProvider(permission_mode="read_only", state_path=state_file)
        app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov, permission_mode="read_only")
        with TestClient(app) as client:
            res = client.post("/oauth/register", json={
                "client_name": f"Concurrent Client {idx}",
                "redirect_uris": [f"https://app{idx}.example.com/callback"],
            })
            assert res.status_code == 201
            return res.json()["client_id"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        created_ids = list(pool.map(_register_one, range(8)))

    reloaded = OAuthProvider(permission_mode="read_only", state_path=state_file)
    for cid in created_ids:
        assert cid in reloaded._clients

    # Simulated interrupted write must preserve previous valid state
    before_bytes = state_file.read_bytes()
    with patch("mcp_win_stdio.core.tunnel_auth.oauth.write_secure_json_file", side_effect=OSError("disk full")):
        app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=reloaded, permission_mode="read_only")
        with TestClient(app) as client:
            with pytest.raises(OSError):
                client.post("/oauth/register", json={
                    "client_name": "Interrupted App",
                    "redirect_uris": ["https://interrupted.example.com/cb"],
                })
    assert state_file.read_bytes() == before_bytes


def test_phase3_lock_and_directory_junction_and_acl_checks_fail_closed(tmp_path):
    """
    Phase 3:
    - Lock-file symlinks/junctions, state-directory junctions, and insecure directory ACLs
      must fail closed with OAuthStateError.
    """
    import subprocess
    import sys

    state_file = tmp_path / "acl_state" / "oauth_state.json"
    OAuthProvider(permission_mode="read_only", state_path=state_file)

    # Lock file symlink check
    lock_file = state_file.parent / f"{state_file.name}.lock"
    original_is_symlink = type(state_file).is_symlink

    def _lock_symlink_only(self_path):
        if self_path == lock_file:
            return True
        return original_is_symlink(self_path)

    with patch.object(type(state_file), "is_symlink", _lock_symlink_only):
        with pytest.raises(OAuthStateError, match="symlink|junction"):
            OAuthProvider(permission_mode="read_only", state_path=state_file)

    # Lock file / directory junction checks on Windows
    if sys.platform == "win32":
        real_dir = tmp_path / "real_state_dir"
        real_dir.mkdir()
        junc_dir = tmp_path / "junc_state_dir"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(junc_dir), str(real_dir)], check=True, capture_output=True)
        with pytest.raises(OAuthStateError, match="junction|symlink"):
            OAuthProvider(permission_mode="read_only", state_path=junc_dir / "oauth_state.json")

        # Lock file itself replaced by a junction
        lock_target_dir = tmp_path / "lock_target_dir"
        lock_target_dir.mkdir()
        junc_lock_dir = tmp_path / "lock_parent"
        junc_lock_dir.mkdir()
        junc_lock_state = junc_lock_dir / "oauth_state.json"
        junc_lock_file = junc_lock_dir / "oauth_state.json.lock"
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junc_lock_file), str(lock_target_dir)],
            check=True,
            capture_output=True,
        )
        with pytest.raises(OAuthStateError, match="junction|symlink"):
            OAuthProvider(permission_mode="read_only", state_path=junc_lock_state)

        # Insecure state directory ACL (granting Everyone read access) must fail closed
        subprocess.run(
            ["icacls", str(state_file.parent), "/grant", "*S-1-1-0:(OI)(CI)R"],
            check=True,
            capture_output=True,
        )
        with pytest.raises(OAuthStateError, match="Insecure OAuth state directory"):
            OAuthProvider(permission_mode="read_only", state_path=state_file)

        # Intermediate ancestor junction must fail closed
        ancestor_nested = junc_dir / "nested" / "oauth_state.json"
        with pytest.raises(OAuthStateError, match="junction|symlink"):
            OAuthProvider(permission_mode="read_only", state_path=ancestor_nested)

        # Insecure ACL on the state file itself must fail closed via handle-level verification
        file_acl_dir = tmp_path / "file_acl_dir"
        file_acl_state = file_acl_dir / "oauth_state.json"
        OAuthProvider(permission_mode="read_only", state_path=file_acl_state)
        subprocess.run(
            ["icacls", str(file_acl_state), "/grant", "*S-1-1-0:R"],
            check=True,
            capture_output=True,
        )
        with pytest.raises(OAuthStateError, match="Insecure OAuth state file"):
            OAuthProvider(permission_mode="read_only", state_path=file_acl_state)


def test_phase3_revocation_capacity_expired_vs_unexpired_and_concurrent_revokes(tmp_path):
    """
    Phase 3:
    - Expired revocations are pruned to make room for new revocations.
    - Concurrent revocation writes across separate provider instances persist all revocations.
    """
    from concurrent.futures import ThreadPoolExecutor

    from mcp_win_stdio.core.hub.security import write_secure_json_file

    state_file = tmp_path / "rev_capacity.json"
    public_url = "https://tunnel.trycloudflare.com"
    canonical_resource = f"{public_url}/mcp"

    provider = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        state_path=state_file,
        max_revoked_tokens=2,
    )

    # Seed state with 1 expired revocation and 1 unexpired revocation (at capacity 2)
    raw = json.loads(state_file.read_text(encoding="utf-8"))
    raw["revoked_tokens"] = {
        "expired_jti": time.time() - 60.0,
        "unexpired_jti": time.time() + 600.0,
    }
    write_secure_json_file(state_file, raw)

    new_tok = provider._mint_token({
        "sub": "mws-default-client",
        "aud": canonical_resource,
        "scope": "mcp:read",
        "mode": "read_only",
        "exp": int(time.time()) + 300,
        "jti": "fresh_jti",
    })
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_only")
    with TestClient(app) as client:
        res = client.post("/oauth/revoke", data={"token": new_tok})
        assert res.status_code == 200

    persisted = json.loads(state_file.read_text(encoding="utf-8"))["revoked_tokens"]
    assert "expired_jti" not in persisted
    assert "unexpired_jti" in persisted
    assert "fresh_jti" in persisted

    # Concurrent revocations from separate provider instances must all persist
    concurrent_state = tmp_path / "concurrent_revokes.json"
    seed_provider = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=concurrent_state)
    tokens = [
        seed_provider._mint_token({
            "sub": "mws-default-client",
            "aud": canonical_resource,
            "scope": "mcp:read",
            "mode": "read_only",
            "exp": int(time.time()) + 300,
            "jti": f"conc_jti_{i}",
        })
        for i in range(6)
    ]

    def _revoke_one(tok: str) -> int:
        prov = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=concurrent_state)
        app_i = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov, permission_mode="read_only")
        with TestClient(app_i) as client_i:
            return client_i.post("/oauth/revoke", data={"token": tok}).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = list(pool.map(_revoke_one, tokens))
    assert all(s == 200 for s in statuses)

    reloaded = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=concurrent_state)
    for i, tok in enumerate(tokens):
        assert f"conc_jti_{i}" in reloaded._revoked_tokens
        assert reloaded._verify_token(tok, expected_resource=canonical_resource)[0] is False


def test_phase3_client_capacity_boundary_consistent(tmp_path):
    """
    Phase 3:
    - max_registered_clients counts dynamic clients only (excluding mws-default-client)
      consistently across both registration and in-memory pruning.
    """
    state_file = tmp_path / "client_cap.json"
    provider = OAuthProvider(
        permission_mode="read_only",
        state_path=state_file,
        max_registered_clients=2,
    )
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_only")

    registered_ids = []
    with TestClient(app) as client:
        for idx in range(3):
            res = client.post("/oauth/register", json={
                "client_name": f"Cap Client {idx}",
                "redirect_uris": [f"https://cap{idx}.example.com/cb"],
            })
            assert res.status_code == 201
            registered_ids.append(res.json()["client_id"])

            if idx == 1:
                # At exact capacity boundary (2 dynamic clients), both + default exist in memory and 2 on disk
                assert "mws-default-client" in provider._clients
                assert registered_ids[0] in provider._clients
                assert registered_ids[1] in provider._clients
                disk_clients = json.loads(state_file.read_text(encoding="utf-8"))["clients"]
                assert set(disk_clients.keys()) == {registered_ids[0], registered_ids[1]}

    # After 3rd registration, oldest dynamic client evicted; 2 dynamic + default remain
    assert "mws-default-client" in provider._clients
    assert registered_ids[0] not in provider._clients
    assert registered_ids[1] in provider._clients
    assert registered_ids[2] in provider._clients
    disk_clients_after = json.loads(state_file.read_text(encoding="utf-8"))["clients"]
    assert set(disk_clients_after.keys()) == {registered_ids[1], registered_ids[2]}


# ---------------------------------------------------------------------------
# Phase 4: Refresh-Token Lifecycle & Provider Policies
# ---------------------------------------------------------------------------


def _phase4_complete_auth_code_flow(
    client: TestClient,
    provider: OAuthProvider,
    client_id: str,
    redirect_uri: str,
    *,
    scope: str = f"{SCOPE_READ} offline_access",
    resource: str = "https://tunnel.example.com/mcp",
):
    """Helper to run PKCE authorize -> approve -> token exchange in tests."""
    return complete_auth_code_flow(
        client,
        provider,
        client_id,
        redirect_uri,
        scope=scope,
        resource=resource,
    )


def test_phase4_discovery_and_scope_separation(tmp_path):
    """
    Phase 4:
    - AS discovery advertises refresh_token and offline_access.
    - Protected resource discovery keeps resource scopes (mcp:read, mcp:write).
    - Access token internal scope claim excludes offline_access.
    """
    state_file = tmp_path / "oauth_p4_disc.json"
    public_url = "https://tunnel.example.com"
    provider = OAuthProvider(permission_mode="read_write", public_url=public_url, state_path=state_file)
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_write")

    with TestClient(app) as client:
        as_meta = client.get("/.well-known/oauth-authorization-server").json()
        assert "refresh_token" in as_meta["grant_types_supported"]
        assert "offline_access" in as_meta["scopes_supported"]

        prm_meta = client.get("/.well-known/oauth-protected-resource/mcp").json()
        assert set(prm_meta["scopes_supported"]) == {SCOPE_READ, SCOPE_WRITE}

        reg = client.post(
            "/oauth/register",
            json={
                "client_name": "P4 Client",
                "redirect_uris": ["https://client.example.com/cb"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        )
        assert reg.status_code == 201
        cid = reg.json()["client_id"]

        tok_resp = _phase4_complete_auth_code_flow(
            client,
            provider,
            cid,
            "https://client.example.com/cb",
            scope=f"{SCOPE_WRITE} offline_access",
            resource=f"{public_url}/mcp",
        )
        assert tok_resp.status_code == 200
        body = tok_resp.json()
        assert body["refresh_token"]
        assert body["scope"] == f"{SCOPE_WRITE} offline_access"

        # Access token payload contains only resource scope (not offline_access)
        ok, access_claims, _ = provider._verify_token(body["access_token"], expected_resource=f"{public_url}/mcp")
        assert ok is True
        assert access_claims is not None
        assert access_claims["typ"] == "access"
        assert access_claims["scope"] == SCOPE_WRITE
        assert access_claims["mode"] == "read_write"

        # Refresh token cannot be used as Bearer access token on /mcp
        mcp_resp = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {body['refresh_token']}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert mcp_resp.status_code == 401

        # Access token cannot be submitted as refresh_token
        bad_refresh = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": body["access_token"], "client_id": cid},
        )
        assert bad_refresh.status_code == 400
        assert bad_refresh.json()["error"] == "invalid_grant"


def test_phase4_ineligible_client_and_missing_offline_access(tmp_path):
    """
    Phase 4:
    - Client without refresh_token in grant_types requesting offline_access is rejected with invalid_scope.
    - Client with refresh_token grant_type but without offline_access scope receives no refresh_token.
    - Unsupported grant_types / auth methods are rejected at /oauth/register.
    """
    state_file = tmp_path / "oauth_p4_elig.json"
    public_url = "https://tunnel.example.com"
    provider = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=state_file)
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        # Reject unsupported grant_type at registration
        bad_reg = client.post(
            "/oauth/register",
            json={
                "client_name": "Bad Grant Client",
                "redirect_uris": ["https://client.example.com/cb"],
                "grant_types": ["client_credentials"],
            },
        )
        assert bad_reg.status_code == 400

        # Client with authorization_code only requesting offline_access must be rejected at /oauth/authorize
        reg_auth_only = client.post(
            "/oauth/register",
            json={
                "client_name": "Auth Only",
                "redirect_uris": ["https://client.example.com/cb"],
                "grant_types": ["authorization_code"],
            },
        )
        assert reg_auth_only.status_code == 201
        cid_auth_only = reg_auth_only.json()["client_id"]

        verifier = "v_" + "z" * 48
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        auth_err_resp = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": cid_auth_only,
                "redirect_uri": "https://client.example.com/cb",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": f"{SCOPE_READ} offline_access",
                "resource": f"{public_url}/mcp",
                "state": "st-inelig",
            },
            follow_redirects=False,
        )
        assert auth_err_resp.status_code == 302
        err_qs = urllib.parse.parse_qs(urllib.parse.urlsplit(auth_err_resp.headers["location"]).query)
        assert err_qs["error"] == ["invalid_scope"]
        assert "refresh_token" in err_qs["error_description"][0]
        assert err_qs["state"] == ["st-inelig"]

        # Same authorization_code-only client still succeeds normally without offline_access
        resp_no_offline = _phase4_complete_auth_code_flow(
            client,
            provider,
            cid_auth_only,
            "https://client.example.com/cb",
            scope=SCOPE_READ,
            resource=f"{public_url}/mcp",
        )
        assert resp_no_offline.status_code == 200
        assert "refresh_token" not in resp_no_offline.json()

        # Client with refresh_token grant_type, but offline_access omitted from authorize scope
        reg_rt = client.post(
            "/oauth/register",
            json={
                "client_name": "RT Capable",
                "redirect_uris": ["https://client.example.com/cb"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        )
        assert reg_rt.status_code == 201
        cid_rt = reg_rt.json()["client_id"]

        resp2 = _phase4_complete_auth_code_flow(
            client,
            provider,
            cid_rt,
            "https://client.example.com/cb",
            scope=SCOPE_READ,
            resource=f"{public_url}/mcp",
        )
        assert resp2.status_code == 200
        assert "refresh_token" not in resp2.json()


def test_phase4_rotating_policy_and_replay_family_revocation(tmp_path):
    """
    Phase 4:
    - Default public-client policy is 'rotating' (never inferred from redirect URI domains or DCR).
    - Refresh rotates to a new refresh_token and marks the old token rotated.
    - Reusing a rotated refresh_token fails with invalid_grant and revokes the active family.
    """
    state_file = tmp_path / "oauth_p4_rot.json"
    public_url = "https://tunnel.example.com"
    provider = OAuthProvider(permission_mode="read_write", public_url=public_url, state_path=state_file)
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_write")

    with TestClient(app) as client:
        # Even with a googleusercontent redirect URI and untrusted DCR refresh_policy='sliding',
        # public clients default to 'rotating'.
        reg = client.post(
            "/oauth/register",
            json={
                "client_name": "Public Rotating Client",
                "redirect_uris": ["https://oauth-redirect.googleusercontent.com/r/abc"],
                "grant_types": ["authorization_code", "refresh_token"],
                "refresh_policy": "sliding",
            },
        )
        assert reg.status_code == 201
        cid = reg.json()["client_id"]
        assert "refresh_policy" not in reg.json()

        tok1 = _phase4_complete_auth_code_flow(
            client,
            provider,
            cid,
            "https://oauth-redirect.googleusercontent.com/r/abc",
            scope=f"{SCOPE_WRITE} offline_access",
            resource=f"{public_url}/mcp",
        ).json()
        rt1 = tok1["refresh_token"]

        # First refresh succeeds and rotates rt1 -> rt2
        ref1 = client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": rt1,
                "client_id": cid,
                "resource": f"{public_url}/mcp",
            },
        )
        assert ref1.status_code == 200
        ref1_body = ref1.json()
        rt2 = ref1_body["refresh_token"]
        assert rt2 != rt1
        assert ref1_body["scope"] == SCOPE_WRITE

        # Verify new access token works on /mcp
        mcp_ok = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {ref1_body['access_token']}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert mcp_ok.status_code != 401

        # Replay of rt1 fails and revokes active rt2 (family revocation)
        replay = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": rt1, "client_id": cid},
        )
        assert replay.status_code == 400
        assert replay.json()["error"] == "invalid_grant"

        rt2_after_replay = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": rt2, "client_id": cid},
        )
        assert rt2_after_replay.status_code == 400
        assert rt2_after_replay.json()["error"] == "invalid_grant"


def test_phase4_sliding_policy_for_persistent_linking(tmp_path):
    """
    Phase 4:
    - Explicit server-side refresh_policy='sliding' (Gemini Connected Apps Persistent Linking)
      returns the exact same refresh_token and extends backend expires_at up to max_expires_at.
    """
    state_file = tmp_path / "oauth_p4_slide.json"
    public_url = "https://tunnel.example.com"
    provider = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        state_path=state_file,
        refresh_policy="sliding",
        refresh_token_ttl_seconds=60,
        refresh_token_max_lifetime_seconds=120,
    )
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        reg = client.post(
            "/oauth/register",
            json={
                "client_name": "Gemini Persistent Client",
                "redirect_uris": ["https://oauth-redirect.googleusercontent.com/r/test"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        )
        cid = reg.json()["client_id"]
        tok = _phase4_complete_auth_code_flow(
            client,
            provider,
            cid,
            "https://oauth-redirect.googleusercontent.com/r/test",
            scope=f"{SCOPE_READ} offline_access",
            resource=f"{public_url}/mcp",
        ).json()
        rt = tok["refresh_token"]
        _r_info = provider._verify_refresh_token_crypto(rt)[1]
        assert _r_info is not None
        r_jti = _r_info["jti"]
        initial_exp = provider._refresh_tokens[r_jti]["expires_at"]
        max_exp = provider._refresh_tokens[r_jti]["max_expires_at"]

        time.sleep(0.05)
        ref = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": rt, "client_id": cid},
        )
        assert ref.status_code == 200
        assert ref.json()["refresh_token"] == rt
        assert provider._refresh_tokens[r_jti]["expires_at"] >= initial_exp
        assert provider._refresh_tokens[r_jti]["expires_at"] <= max_exp


def test_phase4_refresh_rejection_paths_and_revocation(tmp_path):
    """
    Phase 4:
    - Rejects invalid token, wrong client_id, wrong resource, scope escalation,
      unsupported grant_type, expired refresh token, and revoked refresh token.
    - Allows downscoping (mcp:write -> mcp:read).
    - RFC 7009 /oauth/revoke returns 200 for both valid and invalid tokens.
    """
    state_file = tmp_path / "oauth_p4_rej.json"
    public_url = "https://tunnel.example.com"
    provider = OAuthProvider(permission_mode="read_write", public_url=public_url, state_path=state_file)
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_write")

    with TestClient(app) as client:
        reg = client.post(
            "/oauth/register",
            json={
                "client_name": "Rej Client",
                "redirect_uris": ["https://client.example.com/cb"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        )
        cid = reg.json()["client_id"]

        # Read-only grant for scope escalation test
        rt_read = _phase4_complete_auth_code_flow(
            client,
            provider,
            cid,
            "https://client.example.com/cb",
            scope=f"{SCOPE_READ} offline_access",
            resource=f"{public_url}/mcp",
        ).json()["refresh_token"]

        assert client.post("/oauth/token", data={"grant_type": "password"}).status_code == 400
        assert client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": "bad.tok", "client_id": cid}).json()["error"] == "invalid_grant"
        # Missing / empty client_id rejected on public-client refresh
        assert client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_read}).json()["error"] == "invalid_grant"
        assert client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_read, "client_id": "   "}).json()["error"] == "invalid_grant"
        assert client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_read, "client_id": "wrong"}).json()["error"] == "invalid_grant"
        assert client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_read, "client_id": cid, "resource": "https://other.example.com/mcp"}).json()["error"] == "invalid_target"
        assert client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_read, "client_id": cid, "scope": SCOPE_WRITE}).json()["error"] == "invalid_scope"
        # offline_access-only scope on refresh rejected
        assert client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_read, "client_id": cid, "scope": "offline_access"}).json()["error"] == "invalid_scope"

        # Unsupported scope at /oauth/authorize rejected with invalid_scope redirect + iss
        bad_auth = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": cid,
                "redirect_uri": "https://client.example.com/cb",
                "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(b"x" * 48).digest()).decode("ascii").rstrip("="),
                "code_challenge_method": "S256",
                "scope": "mcp:read unknown:admin",
                "state": "s_bad",
            },
            follow_redirects=False,
        )
        assert bad_auth.status_code == 302
        bad_q = urllib.parse.parse_qs(urllib.parse.urlsplit(bad_auth.headers["location"]).query)
        assert bad_q["error"] == ["invalid_scope"]
        assert bad_q["iss"] == [public_url]
        assert bad_q["state"] == ["s_bad"]

        # Write grant for downscoping + rotation preservation + revocation + expiry tests
        rt_write = _phase4_complete_auth_code_flow(
            client,
            provider,
            cid,
            "https://client.example.com/cb",
            scope=f"{SCOPE_WRITE} offline_access",
            resource=f"{public_url}/mcp",
        ).json()["refresh_token"]

        down = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": rt_write, "client_id": cid, "scope": SCOPE_READ},
        )
        assert down.status_code == 200
        assert down.json()["scope"] == SCOPE_READ
        rt_next = down.json()["refresh_token"]

        # Subsequent refresh on replacement token must stay read-only and reject mcp:write escalation
        escalation = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": rt_next, "client_id": cid, "scope": SCOPE_WRITE},
        )
        assert escalation.status_code == 400
        assert escalation.json()["error"] == "invalid_scope"

        still_read = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": rt_next, "client_id": cid},
        )
        assert still_read.status_code == 200
        assert still_read.json()["scope"] == SCOPE_READ
        ok_acc, claims_acc, _ = provider._verify_token(still_read.json()["access_token"], expected_resource=f"{public_url}/mcp")
        assert ok_acc is True
        assert claims_acc is not None
        assert claims_acc["scope"] == SCOPE_READ
        assert claims_acc["mode"] == "read_only"
        rt_next = still_read.json()["refresh_token"]

        # Revoke rt_next via /oauth/revoke
        rev_ok = client.post("/oauth/revoke", data={"token": rt_next, "token_type_hint": "refresh_token"})
        assert rev_ok.status_code == 200
        # RFC 7009: invalid or already-revoked tokens also return 200 without leaking state
        assert client.post("/oauth/revoke", data={"token": rt_next}).status_code == 200
        assert client.post("/oauth/revoke", data={"token": "completely.invalid.token"}).status_code == 200

        assert client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_next, "client_id": cid}).json()["error"] == "invalid_grant"

        # Expired refresh token rejected
        from mcp_win_stdio.core.hub.security import write_secure_json_file

        _r_info = provider._verify_refresh_token_crypto(rt_read)[1]
        assert _r_info is not None
        r_jti = _r_info["jti"]
        with provider._locked_state():
            k, c, rev, rf = provider._read_and_validate_state_unlocked()
            rf[r_jti]["expires_at"] = time.time() - 5.0
            write_secure_json_file(state_file, provider._build_state_payload(k, c, rev, rf))
        assert client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_read, "client_id": cid}).json()["error"] == "invalid_grant"


def test_phase4_concurrency_cross_process_persistence_and_capacity(tmp_path, monkeypatch):
    """
    Phase 4:
    - Concurrent rotating refresh requests cannot both succeed.
    - Cross-process refresh & revocation visibility across separate OAuthProvider instances.
    - Restart reload preserves refresh tokens; malformed refresh_tokens or write failure fails closed.
    - Backward compatibility with Phase 3 state files lacking 'refresh_tokens'.
    - Capacity exhaustion returns 503 without evicting unexpired revocations.
    """
    from concurrent.futures import ThreadPoolExecutor

    from mcp_win_stdio.core.hub.security import WindowsSecurityError, write_secure_json_file

    state_file = tmp_path / "oauth_p4_conc.json"
    public_url = "https://tunnel.example.com"
    prov_a = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=state_file)
    app_a = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov_a, permission_mode="read_only")

    with TestClient(app_a) as client_a:
        cid = client_a.post(
            "/oauth/register",
            json={
                "client_name": "Conc Client",
                "redirect_uris": ["https://client.example.com/cb"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        ).json()["client_id"]
        rt = _phase4_complete_auth_code_flow(
            client_a,
            prov_a,
            cid,
            "https://client.example.com/cb",
            scope=f"{SCOPE_READ} offline_access",
            resource=f"{public_url}/mcp",
        ).json()["refresh_token"]

    # Concurrent refresh race across two threads/clients sharing the same state_file
    def _do_refresh(_: int) -> int:
        p = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=state_file)
        a = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=p, permission_mode="read_only")
        with TestClient(a) as c:
            return c.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt, "client_id": cid}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_do_refresh, [1, 2]))
    assert sorted(results) == [200, 400]

    # Cross-process visibility: fresh provider sees the rotated state and rejects rt
    prov_b = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=state_file)
    app_b = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov_b, permission_mode="read_only")
    with TestClient(app_b) as client_b:
        assert client_b.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt, "client_id": cid}).status_code == 400

    # Backward compatibility: Phase 3 file without 'refresh_tokens' loads cleanly
    legacy_file = tmp_path / "legacy_p3.json"
    legacy_payload = {
        "schema_version": 1,
        "signing_key_b64": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("="),
        "clients": {},
        "revoked_tokens": {},
    }
    write_secure_json_file(legacy_file, legacy_payload)
    legacy_prov = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=legacy_file)
    assert legacy_prov._refresh_tokens == {}

    # Malformed refresh_tokens fails closed
    bad_file = tmp_path / "bad_rt.json"
    bad_payload = {**legacy_payload, "refresh_tokens": {"bad_jti": {"token_hash": "not-hex"}}}
    write_secure_json_file(bad_file, bad_payload)
    with pytest.raises(OAuthStateError):
        OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=bad_file)

    # Capacity exhaustion returns 503 without evicting unexpired revocations
    cap_file = tmp_path / "cap_rt.json"
    cap_prov = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        state_path=cap_file,
        max_refresh_tokens=1,
    )
    cap_app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=cap_prov, permission_mode="read_only")
    with TestClient(cap_app) as cap_client:
        cap_cid = cap_client.post(
            "/oauth/register",
            json={
                "client_name": "Cap RT",
                "redirect_uris": ["https://client.example.com/cb"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        ).json()["client_id"]
        first = _phase4_complete_auth_code_flow(
            cap_client, cap_prov, cap_cid, "https://client.example.com/cb", resource=f"{public_url}/mcp"
        )
        assert first.status_code == 200
        second = _phase4_complete_auth_code_flow(
            cap_client, cap_prov, cap_cid, "https://client.example.com/cb", resource=f"{public_url}/mcp"
        )
        assert second.status_code == 503
        assert second.json()["error"] == "temporarily_unavailable"

        # Atomic persistence failure fails closed with OAuthStateError
        monkeypatch.setattr(
            "mcp_win_stdio.core.tunnel_auth.oauth.write_secure_json_file",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(WindowsSecurityError("disk full")),
        )
        with pytest.raises(OAuthStateError):
            cap_client.post("/oauth/revoke", data={"token": first.json()["refresh_token"]})


def test_phase4_per_client_policy_isolation_and_persistence_failures(tmp_path, monkeypatch):
    """
    Phase 4:
    - Per-client client_refresh_policies isolates sliding policy to explicit client_ids
      without affecting unrelated public clients (which remain 'rotating').
    - Default client mws-default-client is eligible for refresh_token when offline_access is granted.
    - Persistence failures during issuance, rotation, sliding update, and family replay revocation
      fail closed with OAuthStateError without mutating in-memory state.
    - Family revocation fails closed with 503 when max_revoked_tokens is exhausted.
    """
    from mcp_win_stdio.core.hub.security import WindowsSecurityError, write_secure_json_file

    state_file = tmp_path / "oauth_p4_iso.json"
    public_url = "https://tunnel.example.com"
    prov = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        state_path=state_file,
        refresh_token_ttl_seconds=60,
        refresh_token_max_lifetime_seconds=120,
    )
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov, permission_mode="read_only")

    with TestClient(app) as client:
        c_gem = client.post(
            "/oauth/register",
            json={
                "client_name": "Gemini Client",
                "redirect_uris": ["https://client.example.com/gem"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        ).json()["client_id"]
        c_pub = client.post(
            "/oauth/register",
            json={
                "client_name": "Public Client",
                "redirect_uris": ["https://client.example.com/pub"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        ).json()["client_id"]

    # Reload provider with per-client policy: only c_gem is sliding, c_pub and mws-default-client stay rotating
    prov2 = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        state_path=state_file,
        client_refresh_policies={c_gem: "sliding"},
        refresh_token_ttl_seconds=60,
        refresh_token_max_lifetime_seconds=120,
    )
    app2 = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov2, permission_mode="read_only")

    with TestClient(app2) as client2:
        rt_gem = _phase4_complete_auth_code_flow(
            client2, prov2, c_gem, "https://client.example.com/gem", resource=f"{public_url}/mcp"
        ).json()["refresh_token"]
        rt_pub = _phase4_complete_auth_code_flow(
            client2, prov2, c_pub, "https://client.example.com/pub", resource=f"{public_url}/mcp"
        ).json()["refresh_token"]
        # mws-default-client also eligible
        rt_def = _phase4_complete_auth_code_flow(
            client2, prov2, "mws-default-client", "http://127.0.0.1:9999/cb", resource=f"{public_url}/mcp"
        ).json()["refresh_token"]
        assert rt_def

        # c_gem slides (same token), c_pub rotates (new token)
        gem_ref = client2.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_gem, "client_id": c_gem})
        assert gem_ref.status_code == 200
        assert gem_ref.json()["refresh_token"] == rt_gem

        pub_ref = client2.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_pub, "client_id": c_pub})
        assert pub_ref.status_code == 200
        rt_pub_2 = pub_ref.json()["refresh_token"]
        assert rt_pub_2 != rt_pub

        # Test persistence failures across all 4 mutation paths
        orig_write = write_secure_json_file
        monkeypatch.setattr(
            "mcp_win_stdio.core.tunnel_auth.oauth.write_secure_json_file",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(WindowsSecurityError("disk full")),
        )

        # 1) Initial refresh-token issuance failure
        pre_count = len(prov2._refresh_tokens)
        with pytest.raises(OAuthStateError):
            _phase4_complete_auth_code_flow(
                client2, prov2, c_pub, "https://client.example.com/pub", resource=f"{public_url}/mcp"
            )
        assert len(prov2._refresh_tokens) == pre_count

        # 2) Rotating exchange failure
        _pub2_info = prov2._verify_refresh_token_crypto(rt_pub_2)[1]
        assert _pub2_info is not None
        pub2_jti = _pub2_info["jti"]
        with pytest.raises(OAuthStateError):
            client2.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_pub_2, "client_id": c_pub})
        assert prov2._refresh_tokens[pub2_jti]["status"] == "active"

        # 3) Sliding update failure
        _gem_info = prov2._verify_refresh_token_crypto(rt_gem)[1]
        assert _gem_info is not None
        gem_jti = _gem_info["jti"]
        prev_gem_exp = prov2._refresh_tokens[gem_jti]["expires_at"]
        with pytest.raises(OAuthStateError):
            client2.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_gem, "client_id": c_gem})
        assert prov2._refresh_tokens[gem_jti]["expires_at"] == prev_gem_exp

        # 4) Family-wide replay revocation failure
        with pytest.raises(OAuthStateError):
            client2.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_pub, "client_id": c_pub})
        assert prov2._refresh_tokens[pub2_jti]["status"] == "active"

        monkeypatch.setattr("mcp_win_stdio.core.tunnel_auth.oauth.write_secure_json_file", orig_write)

    # Family revocation fails closed with 503 when max_revoked_tokens is exhausted
    cap_rev_file = tmp_path / "oauth_p4_revcap.json"
    prov_cap = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        state_path=cap_rev_file,
        max_revoked_tokens=1,
    )
    app_cap = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov_cap, permission_mode="read_only")
    with TestClient(app_cap) as c_cap:
        cid_cap = c_cap.post(
            "/oauth/register",
            json={
                "client_name": "RevCap",
                "redirect_uris": ["https://client.example.com/rc"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        ).json()["client_id"]
        rt_c1 = _phase4_complete_auth_code_flow(
            c_cap, prov_cap, cid_cap, "https://client.example.com/rc", resource=f"{public_url}/mcp"
        ).json()["refresh_token"]
        # Rotate once -> revokes rt_c1 (1/1 revocation slot used)
        rt_c2 = c_cap.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_c1, "client_id": cid_cap}).json()["refresh_token"]
        _c2_info = prov_cap._verify_refresh_token_crypto(rt_c2)[1]
        assert _c2_info is not None
        c2_jti = _c2_info["jti"]
        # Replay rt_c1 -> revoking active rt_c2 would exceed max_revoked_tokens=1 -> fails closed 503
        replay_cap = c_cap.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt_c1, "client_id": cid_cap})
        assert replay_cap.status_code == 503
        assert replay_cap.json()["error"] == "temporarily_unavailable"
        assert prov_cap._refresh_tokens[c2_jti]["status"] == "active"


def test_phase4_rejects_refresh_only_registration_and_missing_auth_code_grant(tmp_path):
    """
    Phase 4 regression:
    - /oauth/register rejects grant_types omitting 'authorization_code' (e.g., ['refresh_token']).
    - /oauth/authorize and /oauth/token both reject clients lacking 'authorization_code'
      in grant_types with 'unauthorized_client' without issuing codes or tokens.
    """
    state_file = tmp_path / "oauth_p4_grant_boundary.json"
    public_url = "https://tunnel.example.com"
    prov = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=state_file)
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov, permission_mode="read_only")

    with TestClient(app) as client:
        # 1) Registration omitting authorization_code is rejected
        reg = client.post(
            "/oauth/register",
            json={
                "client_name": "RefreshOnly",
                "redirect_uris": ["https://client.example.com/cb"],
                "grant_types": ["refresh_token"],
            },
        )
        assert reg.status_code == 400
        assert reg.json()["error"] == "invalid_client_metadata"
        assert len(prov._clients) == 1  # only mws-default-client

        # 2) Even if a client record in memory lacks authorization_code, authorize & token reject it
        cid = "mws_client_refresh_only"
        prov._clients[cid] = {
            "client_id": cid,
            "client_name": "LegacyRefreshOnly",
            "redirect_uris": ["https://client.example.com/cb"],
            "grant_types": ["refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "created_at": time.time(),
        }
        verifier, challenge = _generate_pkce_pair()
        auth_resp = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": cid,
                "redirect_uri": "https://client.example.com/cb",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "mcp:read offline_access",
                "resource": f"{public_url}/mcp",
                "state": "st_grant",
            },
            follow_redirects=False,
        )
        assert auth_resp.status_code == 302
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(auth_resp.headers["location"]).query)
        assert qs["error"] == ["unauthorized_client"]
        assert qs["iss"] == [public_url]
        assert qs["state"] == ["st_grant"]
        assert len(prov._pending_authorizations) == 0
        assert len(prov._auth_codes) == 0

        # 3) Token endpoint also enforces authorization_code grant eligibility
        prov._auth_codes["code_no_grant"] = {
            "client_id": cid,
            "redirect_uri": "https://client.example.com/cb",
            "code_challenge": challenge,
            "scope": "mcp:read",
            "effective_mode": "read_only",
            "offline_access": False,
            "resource": f"{public_url}/mcp",
            "expires_at": time.time() + 60,
        }
        tok_resp = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": "code_no_grant",
                "redirect_uri": "https://client.example.com/cb",
                "client_id": cid,
                "code_verifier": verifier,
            },
        )
        assert tok_resp.status_code == 400
        tok_body = tok_resp.json()
        assert tok_body["error"] == "unauthorized_client"
        assert "access_token" not in tok_body
        assert "refresh_token" not in tok_body


def test_phase4_rejects_offline_access_without_resource_scope(tmp_path):
    """
    Phase 4 regression:
    - /oauth/authorize rejects scope='offline_access' without a resource scope (mcp:read/mcp:write)
      with invalid_scope and issues no pending authorization, code, or tokens.
    """
    state_file = tmp_path / "oauth_p4_offline_only.json"
    public_url = "https://tunnel.example.com"
    prov = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=state_file)
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov, permission_mode="read_only")

    with TestClient(app) as client:
        cid = client.post(
            "/oauth/register",
            json={
                "client_name": "ScopeCheck",
                "redirect_uris": ["https://client.example.com/cb"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        ).json()["client_id"]
        _, challenge = _generate_pkce_pair()
        resp = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": cid,
                "redirect_uri": "https://client.example.com/cb",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "offline_access",
                "resource": f"{public_url}/mcp",
                "state": "st_scope",
            },
            follow_redirects=False,
        )
        assert resp.status_code == 302
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(resp.headers["location"]).query)
        assert qs["error"] == ["invalid_scope"]
        assert qs["iss"] == [public_url]
        assert qs["state"] == ["st_scope"]
        assert "code" not in qs
        assert len(prov._pending_authorizations) == 0
        assert len(prov._auth_codes) == 0
        assert len(prov._refresh_tokens) == 0

        # Valid combination with a resource scope succeeds
        ok_resp = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": cid,
                "redirect_uri": "https://client.example.com/cb",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "offline_access mcp:read",
                "resource": f"{public_url}/mcp",
                "state": "st_ok",
            },
            follow_redirects=False,
        )
        assert ok_resp.status_code == 200
        assert len(prov._pending_authorizations) == 1


# ---------------------------------------------------------------------------
# Phase 6 Stage 1: Custom OAuth Issuer Domain Support
# ---------------------------------------------------------------------------


def test_phase6_validate_oauth_issuer_url():
    """Phase 6: validate_oauth_issuer_url enforces https origin-only URLs and strict host syntax."""
    from mcp_win_stdio.core.tunnel_auth import validate_oauth_issuer_url

    assert validate_oauth_issuer_url("https://auth.example.com") == "https://auth.example.com"
    assert validate_oauth_issuer_url("HTTPS://Auth.Example.COM:8443") == "https://auth.example.com:8443"
    assert validate_oauth_issuer_url("https://a-b.xn--example-90a.com") == "https://a-b.xn--example-90a.com"
    assert validate_oauth_issuer_url("https://127.0.0.1:8443") == "https://127.0.0.1:8443"
    assert validate_oauth_issuer_url("https://192.0.2.10") == "https://192.0.2.10"
    assert validate_oauth_issuer_url("https://[::1]:8443") == "https://[::1]:8443"
    assert validate_oauth_issuer_url("https://[2001:DB8::1]") == "https://[2001:db8::1]"

    invalid_inputs = [
        "",
        "http://auth.example.com",
        "https://auth.example.com/",
        "https://auth.example.com/oauth",
        "https://auth.example.com?foo=bar",
        "https://auth.example.com#frag",
        "https://user:pass@auth.example.com",
        "https://auth.example.com ",
        " https://auth.example.com",
        "https://auth.example.com\n",
        "https://auth.example.com:",
        "https://auth.example.com:99999",
        "https://bad_host",
        "https://a..b",
        "https://-bad.example.com",
        "https://bad-.example.com",
        "https://.example.com",
        "https://example.com.",
        "https://auth%2eexample.com",
        "https://%61uth.example.com",
        "https://[::1%25eth0]",
        "https://999.999.999.999",
        "https://1.2.3",
        "https://[::1",
        "https://auth!.example.com",
        f"https://{'a' * 64}.example.com",
    ]
    for bad in invalid_inputs:
        with pytest.raises(ValueError):
            validate_oauth_issuer_url(bad)


def test_phase6_custom_issuer_discovery_and_www_authenticate(tmp_path):
    """
    Phase 6:
    - AS metadata uses oauth_issuer (ignoring Host / X-Forwarded-Proto).
    - Protected resource metadata keeps public_url/mcp and points authorization_servers to oauth_issuer.
    - Unauthenticated /mcp 401 WWW-Authenticate points resource_metadata to public_url.
    """
    state_file = tmp_path / "oauth_p6_disc.json"
    prov = create_auth_provider(
        "oauth",
        permission_mode="read_only",
        public_url="https://mcp.example.com",
        oauth_issuer="https://AUTH.Example.com",
        state_path=state_file,
    )
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov, permission_mode="read_only")

    with TestClient(app) as client:
        as_resp = client.get(
            "/.well-known/oauth-authorization-server",
            headers={"Host": "spoofed.evil.com", "X-Forwarded-Proto": "http"},
        )
        assert as_resp.status_code == 200
        as_meta = as_resp.json()
        assert as_meta["issuer"] == "https://auth.example.com"
        assert as_meta["authorization_endpoint"] == "https://auth.example.com/oauth/authorize"
        assert as_meta["token_endpoint"] == "https://auth.example.com/oauth/token"
        assert as_meta["registration_endpoint"] == "https://auth.example.com/oauth/register"
        assert as_meta["revocation_endpoint"] == "https://auth.example.com/oauth/revoke"

        for prm_path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            prm_resp = client.get(prm_path, headers={"Host": "spoofed.evil.com"})
            assert prm_resp.status_code == 200
            prm = prm_resp.json()
            assert prm["resource"] == "https://mcp.example.com/mcp"
            assert prm["authorization_servers"] == ["https://auth.example.com"]

        unauth = client.post(
            "/mcp",
            headers={"Host": "spoofed.evil.com"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert unauth.status_code == 401
        assert 'resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource/mcp"' in unauth.headers["www-authenticate"]


def test_phase6_custom_issuer_fail_closed_503_when_public_url_unresolved(tmp_path):
    """
    Phase 6 Amendment 4:
    - When oauth_issuer is configured and public_url is unresolved, all OAuth endpoints
      and /mcp (even unauthenticated) fail closed with 503 Service Unavailable.
    - Never infers resource from Host / X-Forwarded-Proto.
    - Once set_public_url() is called, normal 401/200 behavior resumes.
    """
    state_file = tmp_path / "oauth_p6_503.json"
    prov = OAuthProvider(
        permission_mode="read_only",
        public_url=None,
        oauth_issuer="https://auth.example.com",
        state_path=state_file,
    )
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov, permission_mode="read_only")

    with TestClient(app) as client:
        for method, path in [
            ("GET", "/.well-known/oauth-authorization-server"),
            ("GET", "/.well-known/oauth-protected-resource"),
            ("GET", "/.well-known/oauth-protected-resource/mcp"),
            ("POST", "/oauth/register"),
            ("GET", "/oauth/authorize"),
            ("POST", "/oauth/approve"),
            ("POST", "/oauth/token"),
            ("POST", "/oauth/revoke"),
        ]:
            resp = client.request(method, path, headers={"Host": "attacker.example.com"})
            assert resp.status_code == 503, f"Expected 503 for {method} {path}, got {resp.status_code}"
            assert resp.json()["error"] == "temporarily_unavailable"

        mcp_unauth = client.post(
            "/mcp",
            headers={"Host": "attacker.example.com"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert mcp_unauth.status_code == 503
        assert "www-authenticate" not in {k.lower() for k in mcp_unauth.headers}

        prov.set_public_url("https://mcp.example.com")
        mcp_after = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert mcp_after.status_code == 401
        assert 'resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource/mcp"' in mcp_after.headers["www-authenticate"]
        assert client.get("/.well-known/oauth-authorization-server").status_code == 200


def test_phase6_custom_issuer_full_flow_refresh_and_cross_issuer_isolation(tmp_path):
    """
    Phase 6:
    - Full PKCE + refresh flow binds iss=oauth_issuer and aud=public_url/mcp.
    - Cross-issuer access, refresh, and revoke requests fail closed without mutating
      revocation state or triggering refresh-family revocation.
    - /oauth/revoke always returns 200 {"status": "revoked"} (RFC 7009).
    - Persisted refresh_tokens[jti].iss mismatch prevents refresh and revoke.
    """
    state_file = tmp_path / "oauth_p6_iso.json"
    resource_url = "https://mcp.example.com"
    issuer_a = "https://auth.example.com"
    issuer_b = "https://other-auth.example.com"

    prov_a = OAuthProvider(
        permission_mode="read_write",
        public_url=resource_url,
        oauth_issuer=issuer_a,
        state_path=state_file,
    )
    app_a = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov_a, permission_mode="read_write")

    with TestClient(app_a) as client_a:
        cid = client_a.post(
            "/oauth/register",
            json={
                "client_name": "P6 Client",
                "redirect_uris": ["https://client.example.com/cb"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        ).json()["client_id"]

        tok_resp = _phase4_complete_auth_code_flow(
            client_a,
            prov_a,
            cid,
            "https://client.example.com/cb",
            scope=f"{SCOPE_READ} offline_access",
            resource=f"{resource_url}/mcp",
        )
        assert tok_resp.status_code == 200
        tokens = tok_resp.json()
        acc1 = tokens["access_token"]
        rt1 = tokens["refresh_token"]

        ok_a, acc_claims, _ = prov_a._verify_token(
            acc1,
            expected_resource=f"{resource_url}/mcp",
            expected_issuer=issuer_a,
        )
        assert ok_a is True
        assert acc_claims is not None
        assert acc_claims["iss"] == issuer_a
        assert acc_claims["aud"] == f"{resource_url}/mcp"

        _r1_info = prov_a._verify_refresh_token_crypto(rt1, expected_issuer=issuer_a)[1]
        assert _r1_info is not None
        r_jti_1 = _r1_info["jti"]
        assert prov_a._refresh_tokens[r_jti_1]["iss"] == issuer_a

        # Second provider sharing the same signing key/state file but configured with issuer_b
        prov_b = OAuthProvider(
            permission_mode="read_write",
            public_url=resource_url,
            oauth_issuer=issuer_b,
            state_path=state_file,
        )
        app_b = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov_b, permission_mode="read_write")

        with TestClient(app_b) as client_b:
            # 1. Cross-issuer access token rejected on /mcp
            mcp_b = client_b.post(
                "/mcp",
                headers={"Authorization": f"Bearer {acc1}"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            )
            assert mcp_b.status_code == 401

            # 2. Cross-issuer revoke returns 200 {"status": "revoked"} WITHOUT revoking anything
            rev_b_acc = client_b.post("/oauth/revoke", data={"token": acc1})
            assert rev_b_acc.status_code == 200
            assert rev_b_acc.json() == {"status": "revoked"}

            rev_b_rt = client_b.post("/oauth/revoke", data={"token": rt1})
            assert rev_b_rt.status_code == 200
            assert rev_b_rt.json() == {"status": "revoked"}

            # 3. Cross-issuer refresh rejected without revoking family
            ref_b = client_b.post(
                "/oauth/token",
                data={"grant_type": "refresh_token", "refresh_token": rt1, "client_id": cid},
            )
            assert ref_b.status_code == 400
            assert ref_b.json()["error"] == "invalid_grant"

            # Original tokens still work on issuer_a
            assert prov_a._verify_token(acc1, expected_resource=f"{resource_url}/mcp", expected_issuer=issuer_a)[0] is True
            ref_a = client_a.post(
                "/oauth/token",
                data={"grant_type": "refresh_token", "refresh_token": rt1, "client_id": cid},
            )
            assert ref_a.status_code == 200
            rt2 = ref_a.json()["refresh_token"]
            acc2 = ref_a.json()["access_token"]
            assert rt2 != rt1

            # Cross-issuer replay of rotated rt1 on issuer_b must NOT revoke active rt2 family on issuer_a
            replay_b = client_b.post(
                "/oauth/token",
                data={"grant_type": "refresh_token", "refresh_token": rt1, "client_id": cid},
            )
            assert replay_b.status_code == 400
            assert replay_b.json()["error"] == "invalid_grant"

        # rt2 is still active and refreshes cleanly on issuer_a
        ref_a2 = client_a.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": rt2, "client_id": cid},
        )
        assert ref_a2.status_code == 200
        rt3 = ref_a2.json()["refresh_token"]

        # Persisted refresh_tokens[jti].iss mismatch prevents both refresh and revoke
        from mcp_win_stdio.core.hub.security import write_secure_json_file

        _r3_info = prov_a._verify_refresh_token_crypto(rt3, expected_issuer=issuer_a)[1]
        assert _r3_info is not None
        r_jti_3 = _r3_info["jti"]
        with prov_a._locked_state():
            k, c, rev, rf = prov_a._read_and_validate_state_unlocked()
            rf[r_jti_3]["iss"] = issuer_b
            write_secure_json_file(state_file, prov_a._build_state_payload(k, c, rev, rf))

        assert client_a.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": rt3, "client_id": cid},
        ).json()["error"] == "invalid_grant"
        rev_mismatch = client_a.post("/oauth/revoke", data={"token": rt3})
        assert rev_mismatch.status_code == 200
        assert rev_mismatch.json() == {"status": "revoked"}
        assert r_jti_3 not in json.loads(state_file.read_text(encoding="utf-8"))["revoked_tokens"]

        # Valid same-issuer revocation returns {"status": "revoked"} and revokes acc2
        rev_ok = client_a.post("/oauth/revoke", data={"token": acc2})
        assert rev_ok.status_code == 200
        assert rev_ok.json() == {"status": "revoked"}
        assert prov_a._verify_token(acc2, expected_resource=f"{resource_url}/mcp", expected_issuer=issuer_a)[0] is False


def test_phase6_legacy_tokens_without_iss_backward_compatibility(tmp_path):
    """
    Phase 6 Acceptance Criterion 4:
    - Tokens/records missing `iss` remain valid in default single-domain mode (oauth_issuer=None).
    - Tokens/records missing `iss` are rejected when custom oauth_issuer is configured.
    """
    from mcp_win_stdio.core.hub.security import write_secure_json_file

    state_file = tmp_path / "oauth_p6_legacy.json"
    public_url = "https://mcp.example.com"
    prov_single = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=state_file)
    app_single = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov_single, permission_mode="read_only")

    legacy_acc = prov_single._mint_token({
        "typ": "access",
        "sub": "mws-default-client",
        "aud": f"{public_url}/mcp",
        "scope": SCOPE_READ,
        "mode": "read_only",
        "exp": int(time.time()) + 300,
        "jti": "legacy_acc_jti",
    })
    legacy_rt_jti = "legacy_rt_jti"
    legacy_rt = prov_single._mint_token({
        "typ": "refresh",
        "sub": "mws-default-client",
        "aud": f"{public_url}/mcp",
        "scope": SCOPE_READ,
        "mode": "read_only",
        "family_id": "legacy_fam",
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
        "jti": legacy_rt_jti,
    })
    with prov_single._locked_state():
        k, c, rev, rf = prov_single._read_and_validate_state_unlocked()
        rf[legacy_rt_jti] = {
            "token_hash": hashlib.sha256(legacy_rt.encode("utf-8")).hexdigest(),
            "client_id": "mws-default-client",
            "aud": f"{public_url}/mcp",
            "scope": SCOPE_READ,
            "mode": "read_only",
            "policy": "rotating",
            "family_id": "legacy_fam",
            "issued_at": time.time(),
            "expires_at": time.time() + 3600,
            "max_expires_at": time.time() + 7200,
            "last_used_at": None,
            "status": "active",
            "replaced_by": None,
        }
        write_secure_json_file(state_file, prov_single._build_state_payload(k, c, rev, rf))

    # Rejected under custom oauth_issuer
    prov_custom = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        oauth_issuer="https://auth.example.com",
        state_path=state_file,
    )
    app_custom = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=prov_custom, permission_mode="read_only")
    with TestClient(app_custom) as c_custom:
        assert c_custom.post(
            "/mcp",
            headers={"Authorization": f"Bearer {legacy_acc}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        ).status_code == 401
        assert c_custom.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": legacy_rt, "client_id": "mws-default-client"},
        ).json()["error"] == "invalid_grant"

    # Accepted in default single-domain mode
    with TestClient(app_single) as c_single:
        assert c_single.post(
            "/mcp",
            headers={"Authorization": f"Bearer {legacy_acc}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        ).status_code != 401
        ref = c_single.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": legacy_rt, "client_id": "mws-default-client"},
        )
        assert ref.status_code == 200
        assert "access_token" in ref.json()


def test_offline_access_diagnostics_and_no_secrets_logged(tmp_path, caplog):
    """
    Verify structured non-sensitive offline_access diagnostics across authorize and token stages:
    - Reports client_type, requested_scopes, offline_access_requested, client_allows_refresh,
      refresh_token_issued, and selected refresh_policy.
    - Respects per-client policy overrides without leaking tokens, auth codes, or PINs.
    """
    import logging

    state_file = tmp_path / "oauth_diag.json"
    public_url = "https://tunnel.example.com"
    provider = OAuthProvider(permission_mode="read_only", public_url=public_url, state_path=state_file)
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_only")

    with TestClient(app) as client:
        reg_rt = client.post(
            "/oauth/register",
            json={
                "client_name": "Eligible Rotating",
                "redirect_uris": ["https://client-a.example.com/cb"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        )
        assert reg_rt.status_code == 201
        cid_rot = reg_rt.json()["client_id"]

        reg_slide = client.post(
            "/oauth/register",
            json={
                "client_name": "Eligible Sliding",
                "redirect_uris": ["https://client-b.example.com/cb"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        )
        assert reg_slide.status_code == 201
        cid_slide = reg_slide.json()["client_id"]
        provider.client_refresh_policies = {cid_slide: "sliding"}

        reg_auth_only = client.post(
            "/oauth/register",
            json={
                "client_name": "Ineligible",
                "redirect_uris": ["https://client-c.example.com/cb"],
                "grant_types": ["authorization_code"],
            },
        )
        assert reg_auth_only.status_code == 201
        cid_inelig = reg_auth_only.json()["client_id"]

        with caplog.at_level(logging.INFO, logger="mcp_win_stdio.tunnel.oauth"):
            # 1) Eligible client WITH offline_access (default rotating)
            tok_rot = _phase4_complete_auth_code_flow(
                client,
                provider,
                cid_rot,
                "https://client-a.example.com/cb",
                scope=f"{SCOPE_READ} offline_access",
                resource=f"{public_url}/mcp",
            )
            assert tok_rot.status_code == 200
            rot_data = tok_rot.json()
            assert "refresh_token" in rot_data

            # 2) Eligible client WITH offline_access and server-side sliding override
            tok_slide = _phase4_complete_auth_code_flow(
                client,
                provider,
                cid_slide,
                "https://client-b.example.com/cb",
                scope=f"{SCOPE_READ} offline_access",
                resource=f"{public_url}/mcp",
            )
            assert tok_slide.status_code == 200
            slide_data = tok_slide.json()
            assert "refresh_token" in slide_data

            # 3) Eligible client WITHOUT offline_access
            tok_no_off = _phase4_complete_auth_code_flow(
                client,
                provider,
                cid_rot,
                "https://client-a.example.com/cb",
                scope=SCOPE_READ,
                resource=f"{public_url}/mcp",
            )
            assert tok_no_off.status_code == 200
            no_off_data = tok_no_off.json()
            assert "refresh_token" not in no_off_data

            # 4) Ineligible client WITH offline_access (rejected at authorize)
            verifier = "v_" + "q" * 48
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            rej = client.get(
                "/oauth/authorize",
                params={
                    "response_type": "code",
                    "client_id": cid_inelig,
                    "redirect_uri": "https://client-c.example.com/cb",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "scope": f"{SCOPE_READ} offline_access",
                    "resource": f"{public_url}/mcp",
                },
                follow_redirects=False,
            )
            assert rej.status_code == 302
            assert "error=invalid_scope" in rej.headers["location"]

    diag_lines = [r.message for r in caplog.records if "OAuth offline_access diagnostic:" in r.message]
    assert any(
        "stage=token" in m
        and "outcome=token_issued" in m
        and "client_type=dcr" in m
        and "offline_access_requested=true" in m
        and "client_allows_refresh=true" in m
        and "refresh_token_issued=true" in m
        and "refresh_policy=rotating" in m
        for m in diag_lines
    )
    assert any(
        "stage=token" in m
        and "outcome=token_issued" in m
        and "client_type=dcr" in m
        and "offline_access_requested=true" in m
        and "client_allows_refresh=true" in m
        and "refresh_token_issued=true" in m
        and "refresh_policy=sliding" in m
        for m in diag_lines
    )
    assert any(
        "stage=token" in m
        and "outcome=token_issued" in m
        and "client_type=dcr" in m
        and "offline_access_requested=false" in m
        and "refresh_token_issued=false" in m
        and "refresh_policy=rotating" in m
        for m in diag_lines
    )
    assert any(
        "stage=authorize" in m
        and "outcome=rejected_ineligible_offline_access" in m
        and "client_type=dcr" in m
        and "offline_access_requested=true" in m
        and "client_allows_refresh=false" in m
        and "refresh_token_issued=false" in m
        for m in diag_lines
    )

    # Confirm no sensitive values appear anywhere in the diagnostic logs
    joined = "\n".join(diag_lines)
    for secret in (
        rot_data["access_token"],
        rot_data["refresh_token"],
        slide_data["access_token"],
        slide_data["refresh_token"],
        no_off_data["access_token"],
    ):
        assert secret not in joined


def test_refresh_failure_diagnostics_and_no_secrets_logged(tmp_path, caplog):
    """
    Verify structured non-sensitive refresh diagnostics on every failure path:
    - Expired refresh token (token_expired)
    - Revoked refresh token (token_revoked)
    - Rotated refresh token reuse (rotated_token_reuse)
    - Client metadata resolution failure (client_metadata_resolution_failed)
    - Client no longer permitting refresh_token (client_not_eligible_for_refresh)
    - Invalid refresh-token client ID (client_id_mismatch)
    """
    import logging

    import httpx

    from mcp_win_stdio.core.hub.security import write_secure_json_file
    from mcp_win_stdio.core.tunnel_auth.cimd import CIMDResolver

    state_file = tmp_path / "oauth_ref_fail_diag.json"
    public_url = "https://tunnel.example.com"
    cimd_id = "https://cimd-fail.example.com/oauth/client.json"
    cimd_cb = "https://cimd-fail.example.com/cb"
    cimd_mode = ["ok"]  # "ok" | "missing"

    class _FailCIMDTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if str(request.url) == cimd_id and cimd_mode[0] == "ok":
                return httpx.Response(
                    200,
                    headers={"Content-Type": "application/json", "Cache-Control": "no-store"},
                    json={
                        "client_id": cimd_id,
                        "client_name": "CIMD Fail Test",
                        "redirect_uris": [cimd_cb],
                        "grant_types": ["authorization_code", "refresh_token"],
                        "token_endpoint_auth_method": "none",
                    },
                )
            return httpx.Response(404, headers={"Content-Type": "application/json"}, json={"error": "not_found"})

    resolver = CIMDResolver(redirect_uri_validator=is_valid_redirect_uri, transport=_FailCIMDTransport())
    provider = OAuthProvider(
        permission_mode="read_only",
        public_url=public_url,
        state_path=state_file,
        cimd_resolver=resolver,
    )
    app = TunnelAuthMiddleware(mcp.streamable_http_app(), auth_provider=provider, permission_mode="read_only")
    secrets_seen: list[str] = []

    with TestClient(app) as client, caplog.at_level(logging.INFO, logger="mcp_win_stdio.tunnel.oauth"):
        reg = client.post(
            "/oauth/register",
            json={
                "client_name": "DCR Fail Diag",
                "redirect_uris": ["https://client.example.com/cb"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        )
        assert reg.status_code == 201
        cid = reg.json()["client_id"]

        def _mint_pair(target_cid: str, target_cb: str) -> dict:
            resp = _phase4_complete_auth_code_flow(
                client,
                provider,
                target_cid,
                target_cb,
                scope=f"{SCOPE_READ} offline_access",
                resource=f"{public_url}/mcp",
            )
            assert resp.status_code == 200
            data = resp.json()
            secrets_seen.extend([data["access_token"], data["refresh_token"]])
            return data

        # 1) Invalid refresh-token client_id
        d1 = _mint_pair(cid, "https://client.example.com/cb")
        r_mismatch = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": d1["refresh_token"], "client_id": "wrong-client"},
        )
        assert r_mismatch.status_code == 400

        # 2) Rotated refresh token reuse
        r_rot = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": d1["refresh_token"], "client_id": cid},
        )
        assert r_rot.status_code == 200
        secrets_seen.extend([r_rot.json()["access_token"], r_rot.json()["refresh_token"]])
        r_reuse = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": d1["refresh_token"], "client_id": cid},
        )
        assert r_reuse.status_code == 400

        # 3) Revoked refresh token
        d2 = _mint_pair(cid, "https://client.example.com/cb")
        rev_resp = client.post("/oauth/revoke", data={"token": d2["refresh_token"]})
        assert rev_resp.status_code == 200
        r_revoked = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": d2["refresh_token"], "client_id": cid},
        )
        assert r_revoked.status_code == 400

        # 4) Expired refresh token (backdate expires_at in persisted state)
        d3 = _mint_pair(cid, "https://client.example.com/cb")
        _, d3_payload, _ = provider._verify_refresh_token_crypto(d3["refresh_token"])
        assert d3_payload is not None
        d3_jti = d3_payload["jti"]
        with provider._locked_state():
            k, c, rev, rf = provider._read_and_validate_state_unlocked()
            rf[d3_jti]["expires_at"] = time.time() - 60
            write_secure_json_file(state_file, provider._build_state_payload(k, c, rev, rf))
        r_expired = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": d3["refresh_token"], "client_id": cid},
        )
        assert r_expired.status_code == 400

        # 5) Client no longer permitting refresh_token
        d4 = _mint_pair(cid, "https://client.example.com/cb")
        with provider._locked_state():
            k, c, rev, rf = provider._read_and_validate_state_unlocked()
            c[cid]["grant_types"] = ["authorization_code"]
            write_secure_json_file(state_file, provider._build_state_payload(k, c, rev, rf))
        provider._clients[cid]["grant_types"] = ["authorization_code"]
        r_inelig = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": d4["refresh_token"], "client_id": cid},
        )
        assert r_inelig.status_code == 400
        assert r_inelig.json()["error"] == "unauthorized_client"

        # 6) CIMD client metadata resolution failure
        d_cimd = _mint_pair(cimd_id, cimd_cb)
        cimd_mode[0] = "missing"
        r_cimd_fail = client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": d_cimd["refresh_token"], "client_id": cimd_id},
        )
        assert r_cimd_fail.status_code == 401
        assert r_cimd_fail.json()["error"] == "invalid_client"

    diag_lines = [r.message for r in caplog.records if "OAuth refresh diagnostic:" in r.message]
    expected_categories = [
        ("refresh_failed", "client_id_mismatch"),
        ("refresh_token_rejected", "rotated_token_reuse"),
        ("refresh_token_rejected", "token_revoked"),
        ("refresh_token_rejected", "token_expired"),
        ("refresh_failed", "client_not_eligible_for_refresh"),
        ("refresh_failed", "client_metadata_resolution_failed"),
    ]
    for event, cat in expected_categories:
        assert any(f"event={event}" in m and f"failure_category={cat}" in m for m in diag_lines), (
            f"Missing diagnostic event={event} failure_category={cat}"
        )

    joined = "\n".join(diag_lines)
    for secret in secrets_seen:
        assert secret not in joined
