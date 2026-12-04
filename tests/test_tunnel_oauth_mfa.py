"""
Tests for Phase 7 Stage 2 — OAuth Provider & MFA Manager Wiring (Step 1).
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import urllib.parse
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from mcp_win_stdio.core.tunnel import MwsTunnelManager, TunnelAuthMiddleware
from mcp_win_stdio.core.tunnel_auth import OAuthProvider, create_auth_provider
from mcp_win_stdio.core.tunnel_auth import mfa as mfa_mod
from mcp_win_stdio.core.tunnel_auth import oauth as oauth_mod
from mcp_win_stdio.core.tunnel_auth.mfa import (
    MFA_POLICY_PIN_AND_TOTP,
    MFA_POLICY_PIN_ONLY,
    MFA_POLICY_PIN_OR_TOTP,
    MFA_POLICY_TOTP_REQUIRED,
    MFAPlatformUnsupportedError,
    TOTPManager,
    compute_totp,
)
from mcp_win_stdio.server.server import mcp


class _DummyProtector:
    protector_type = "dummy"

    def protect(self, plaintext: bytes) -> str:
        return base64.b64encode(plaintext).decode("ascii")

    def unprotect(self, encoded: str) -> bytes:
        return base64.b64decode(encoded.encode("ascii"), validate=True)


def test_oauth_provider_defaults_to_pin_only_without_manager(tmp_path: Path):
    provider = OAuthProvider(state_path=tmp_path / "oauth_state.json")
    assert provider.mfa_policy == MFA_POLICY_PIN_ONLY
    assert provider.mfa_manager is None


def test_pin_only_does_not_instantiate_totp_manager(tmp_path: Path, monkeypatch):
    def _fail_init(*args, **kwargs):
        raise AssertionError("TOTPManager must not be instantiated for pin_only")

    monkeypatch.setattr(oauth_mod, "TOTPManager", _fail_init)
    provider = OAuthProvider(
        state_path=tmp_path / "oauth_state.json",
        mfa_policy=MFA_POLICY_PIN_ONLY,
    )
    assert provider.mfa_policy == MFA_POLICY_PIN_ONLY
    assert provider.mfa_manager is None


def test_pin_only_works_when_default_protector_unavailable(tmp_path: Path, monkeypatch):
    def _unavailable():
        raise MFAPlatformUnsupportedError("non-Windows platform")

    monkeypatch.setattr(mfa_mod, "get_default_secret_protector", _unavailable)
    provider = OAuthProvider(state_path=tmp_path / "oauth_state.json")
    assert provider.mfa_policy == MFA_POLICY_PIN_ONLY
    assert provider.mfa_manager is None


@pytest.mark.parametrize(
    "policy",
    [MFA_POLICY_PIN_OR_TOTP, MFA_POLICY_TOTP_REQUIRED, MFA_POLICY_PIN_AND_TOTP],
)
def test_injected_mfa_manager_retained_by_identity(tmp_path: Path, policy: str):
    injected = TOTPManager(
        state_path=tmp_path / "mfa_state.json",
        protector=_DummyProtector(),
    )
    provider = OAuthProvider(
        state_path=tmp_path / "oauth_state.json",
        mfa_policy=policy,
        mfa_manager=injected,
    )
    assert provider.mfa_policy == policy
    assert provider.mfa_manager is injected


def test_non_pin_only_constructs_manager_with_optional_state_path(tmp_path: Path):
    mfa_state = tmp_path / "custom_mfa_state.json"
    provider = OAuthProvider(
        state_path=tmp_path / "oauth_state.json",
        mfa_policy=MFA_POLICY_TOTP_REQUIRED,
        mfa_state_path=mfa_state,
    )
    assert provider.mfa_policy == MFA_POLICY_TOTP_REQUIRED
    assert isinstance(provider.mfa_manager, TOTPManager)
    assert provider.mfa_manager.state_path == mfa_state.resolve()


def test_non_pin_only_constructs_manager_without_explicit_state_path(tmp_path: Path, monkeypatch):
    created_paths = []

    class _RecordingManager:
        def __init__(self, state_path=mfa_mod.TUNNEL_MFA_STATE_FILE):
            created_paths.append(state_path)

    monkeypatch.setattr(oauth_mod, "TOTPManager", _RecordingManager)
    provider = OAuthProvider(
        state_path=tmp_path / "oauth_state.json",
        mfa_policy=MFA_POLICY_PIN_OR_TOTP,
    )
    assert provider.mfa_policy == MFA_POLICY_PIN_OR_TOTP
    assert isinstance(provider.mfa_manager, _RecordingManager)
    assert created_paths == [mfa_mod.TUNNEL_MFA_STATE_FILE]


def test_invalid_mfa_policy_raises_value_error(tmp_path: Path):
    with pytest.raises(ValueError, match="Unsupported MFA policy"):
        OAuthProvider(
            state_path=tmp_path / "oauth_state.json",
            mfa_policy="invalid_policy",
        )


def test_create_auth_provider_forwards_mfa_arguments(tmp_path: Path):
    injected = TOTPManager(
        state_path=tmp_path / "mfa_injected.json",
        protector=_DummyProtector(),
    )
    provider_injected = create_auth_provider(
        "oauth",
        state_path=tmp_path / "oauth1.json",
        mfa_policy="PIN_AND_TOTP",
        mfa_manager=injected,
    )
    assert isinstance(provider_injected, OAuthProvider)
    assert provider_injected.mfa_policy == MFA_POLICY_PIN_AND_TOTP
    assert provider_injected.mfa_manager is injected

    mfa_state = tmp_path / "mfa_forwarded.json"
    provider_path = create_auth_provider(
        "oauth",
        state_path=tmp_path / "oauth2.json",
        mfa_policy=MFA_POLICY_TOTP_REQUIRED,
        mfa_state_path=mfa_state,
    )
    assert isinstance(provider_path, OAuthProvider)
    assert provider_path.mfa_policy == MFA_POLICY_TOTP_REQUIRED
    assert provider_path.mfa_manager is not None
    assert provider_path.mfa_manager.state_path == mfa_state.resolve()


def test_tunnel_manager_forwards_mfa_parameters_and_preserves_defaults(tmp_path: Path):
    mgr_default = MwsTunnelManager(auth_mode="oauth")
    assert isinstance(mgr_default.auth_provider, OAuthProvider)
    assert mgr_default.auth_provider.mfa_policy == MFA_POLICY_PIN_ONLY
    assert mgr_default.auth_provider.mfa_manager is None

    injected = TOTPManager(
        state_path=tmp_path / "mfa_tunnel.json",
        protector=_DummyProtector(),
    )
    mgr_mfa = MwsTunnelManager(
        auth_mode="oauth",
        mfa_policy=MFA_POLICY_PIN_OR_TOTP,
        mfa_manager=injected,
    )
    assert isinstance(mgr_mfa.auth_provider, OAuthProvider)
    assert mgr_mfa.auth_provider.mfa_policy == MFA_POLICY_PIN_OR_TOTP
    assert mgr_mfa.auth_provider.mfa_manager is injected


# ---------------------------------------------------------------------------
# Step 2: MFA-Aware GET /oauth/authorize Tests
# ---------------------------------------------------------------------------


def _build_oauth_test_client(provider: OAuthProvider) -> TestClient:
    from mcp.server.transport_security import TransportSecuritySettings

    sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    app = mcp.streamable_http_app(transport_security=sec)
    app.add_middleware(TunnelAuthMiddleware, auth_provider=provider, permission_mode=provider.permission_mode)
    return TestClient(app)


def _pkce_challenge() -> str:
    verifier = secrets.token_urlsafe(48)[:48]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _enroll_manager(tmp_path: Path, now_ts: float = 1_700_000_000.0) -> TOTPManager:
    mgr = TOTPManager(
        state_path=tmp_path / "mfa_state.json",
        protector=_DummyProtector(),
        now_fn=lambda: now_ts,
    )
    info = mgr.start_enrollment()
    secret = mfa_mod.decode_base32_secret(info["secret_b32"])
    code = compute_totp(secret, int(now_ts) // mfa_mod.TOTP_PERIOD_SECONDS)
    mgr.confirm_enrollment(code)
    return mgr


def _authorize_query(client_id: str, redirect_uri: str, challenge: str, resource: str) -> dict[str, str]:
    return {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "mcp:read",
        "state": "st_step2_123",
        "resource": resource,
    }


def test_authorize_pin_only_preserves_existing_behavior(tmp_path: Path, capsys):
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
    )
    challenge = _pkce_challenge()
    with _build_oauth_test_client(provider) as client:
        res = client.get(
            "/oauth/authorize",
            params=_authorize_query(
                "mws-default-client",
                "http://127.0.0.1:41234/callback",
                challenge,
                "https://tunnel.example.com/mcp",
            ),
        )
    assert res.status_code == 200
    assert 'name="operator_pin"' in res.text
    assert 'required' in res.text
    assert 'name="mfa_code"' not in res.text
    assert len(provider._pending_authorizations) == 1
    tx = next(iter(provider._pending_authorizations.values()))
    assert tx["mfa_policy"] == MFA_POLICY_PIN_ONLY
    assert isinstance(tx["pin"], str) and len(tx["pin"]) == 6 and tx["pin"].isdigit()
    assert tx["csrf_token"]
    assert tx["issuer"] == "https://tunnel.example.com"
    assert tx["scope"] == "mcp:read"
    assert tx["resource"] == "https://tunnel.example.com/mcp"
    assert tx["code_challenge"] == challenge
    assert tx["state"] == "st_step2_123"
    out = capsys.readouterr().out
    assert f"Operator Approval PIN: [ {tx['pin']} ]" in out


def test_authorize_pin_or_totp_generates_pin_and_normalized_policy(tmp_path: Path, capsys):
    mgr = TOTPManager(state_path=tmp_path / "mfa_absent.json", protector=_DummyProtector())
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy="PIN_OR_TOTP",
        mfa_manager=mgr,
    )
    challenge = _pkce_challenge()
    with _build_oauth_test_client(provider) as client:
        res = client.get(
            "/oauth/authorize",
            params=_authorize_query(
                "mws-default-client",
                "http://127.0.0.1:41234/callback",
                challenge,
                "https://tunnel.example.com/mcp",
            ),
        )
    assert res.status_code == 200
    assert 'name="operator_pin"' in res.text
    assert "Alternative approval policy" in res.text
    assert 'name="mfa_code"' in res.text
    tx = next(iter(provider._pending_authorizations.values()))
    assert tx["mfa_policy"] == MFA_POLICY_PIN_OR_TOTP
    assert isinstance(tx["pin"], str) and len(tx["pin"]) == 6 and tx["pin"].isdigit()
    out = capsys.readouterr().out
    assert f"Operator Approval PIN: [ {tx['pin']} ]" in out


def test_authorize_pin_and_totp_generates_pin_and_dual_control_guidance(tmp_path: Path, capsys):
    mgr = _enroll_manager(tmp_path)
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_PIN_AND_TOTP,
        mfa_manager=mgr,
    )
    challenge = _pkce_challenge()
    with _build_oauth_test_client(provider) as client:
        res = client.get(
            "/oauth/authorize",
            params=_authorize_query(
                "mws-default-client",
                "http://127.0.0.1:41234/callback",
                challenge,
                "https://tunnel.example.com/mcp",
            ),
        )
    assert res.status_code == 200
    assert 'name="operator_pin"' in res.text
    assert "Dual-control policy" in res.text
    assert 'name="mfa_code"' in res.text
    tx = next(iter(provider._pending_authorizations.values()))
    assert tx["mfa_policy"] == MFA_POLICY_PIN_AND_TOTP
    assert isinstance(tx["pin"], str) and len(tx["pin"]) == 6 and tx["pin"].isdigit()
    out = capsys.readouterr().out
    assert f"Operator Approval PIN: [ {tx['pin']} ]" in out


def test_authorize_totp_required_omits_pin_generation_and_display(tmp_path: Path, capsys):
    mgr = _enroll_manager(tmp_path)
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_TOTP_REQUIRED,
        mfa_manager=mgr,
    )
    challenge = _pkce_challenge()
    with _build_oauth_test_client(provider) as client:
        res = client.get(
            "/oauth/authorize",
            params=_authorize_query(
                "mws-default-client",
                "http://127.0.0.1:41234/callback",
                challenge,
                "https://tunnel.example.com/mcp",
            ),
        )
    assert res.status_code == 200
    assert 'name="operator_pin"' not in res.text
    assert 'name="mfa_code"' in res.text
    assert "Authenticator Approval Required" in res.text
    tx = next(iter(provider._pending_authorizations.values()))
    assert tx["mfa_policy"] == MFA_POLICY_TOTP_REQUIRED
    assert tx["pin"] is None
    out = capsys.readouterr().out
    assert "Operator Approval PIN" not in out
    assert "no terminal PIN" in out


@pytest.mark.parametrize(
    "policy",
    [MFA_POLICY_PIN_OR_TOTP, MFA_POLICY_TOTP_REQUIRED, MFA_POLICY_PIN_AND_TOTP],
)
def test_authorize_checks_readiness_before_creating_transaction(tmp_path: Path, monkeypatch, policy: str):
    mgr = _enroll_manager(tmp_path)
    readiness_calls = []
    orig = mgr.validate_policy_readiness

    def _spy(p):
        readiness_calls.append(p)
        return orig(p)

    monkeypatch.setattr(mgr, "validate_policy_readiness", _spy)
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=policy,
        mfa_manager=mgr,
    )
    with _build_oauth_test_client(provider) as client:
        res = client.get(
            "/oauth/authorize",
            params=_authorize_query(
                "mws-default-client",
                "http://127.0.0.1:41234/callback",
                _pkce_challenge(),
                "https://tunnel.example.com/mcp",
            ),
        )
    assert res.status_code == 200
    assert readiness_calls == [policy]


@pytest.mark.parametrize("policy", [MFA_POLICY_TOTP_REQUIRED, MFA_POLICY_PIN_AND_TOTP])
def test_authorize_blocks_incomplete_enrollment_without_leaving_tx(tmp_path: Path, policy: str):
    mgr = TOTPManager(state_path=tmp_path / "mfa_unenrolled.json", protector=_DummyProtector())
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=policy,
        mfa_manager=mgr,
    )
    with _build_oauth_test_client(provider) as client:
        res = client.get(
            "/oauth/authorize",
            params=_authorize_query(
                "mws-default-client",
                "http://127.0.0.1:41234/callback",
                _pkce_challenge(),
                "https://tunnel.example.com/mcp",
            ),
            follow_redirects=False,
        )
    assert res.status_code == 503
    assert "MFA Not Ready" in res.text
    assert "mfa_unenrolled" not in res.text
    assert provider._pending_authorizations == {}


@pytest.mark.parametrize(
    "policy",
    [MFA_POLICY_PIN_OR_TOTP, MFA_POLICY_TOTP_REQUIRED, MFA_POLICY_PIN_AND_TOTP],
)
def test_authorize_blocks_corrupt_mfa_state_without_fallback_or_tx(tmp_path: Path, policy: str):
    corrupt_path = tmp_path / "mfa_corrupt.json"
    corrupt_path.write_text("{not-valid-json-secret-leak-marker", encoding="utf-8")
    mgr = TOTPManager(state_path=corrupt_path, protector=_DummyProtector())
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=policy,
        mfa_manager=mgr,
    )
    with _build_oauth_test_client(provider) as client:
        res = client.get(
            "/oauth/authorize",
            params=_authorize_query(
                "mws-default-client",
                "http://127.0.0.1:41234/callback",
                _pkce_challenge(),
                "https://tunnel.example.com/mcp",
            ),
            follow_redirects=False,
        )
    assert res.status_code == 503
    assert "MFA Not Ready" in res.text
    assert "not-valid-json-secret-leak-marker" not in res.text
    assert provider._pending_authorizations == {}


def test_authorize_preserves_pkce_and_resource_validation_under_mfa(tmp_path: Path):
    mgr = _enroll_manager(tmp_path)
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_TOTP_REQUIRED,
        mfa_manager=mgr,
    )
    with _build_oauth_test_client(provider) as client:
        res_bad_pkce = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": "mws-default-client",
                "redirect_uri": "http://127.0.0.1:41234/callback",
                "state": "st_pkce",
            },
            follow_redirects=False,
        )
    assert res_bad_pkce.status_code == 302
    assert "error=invalid_request" in res_bad_pkce.headers["location"]
    assert provider._pending_authorizations == {}


# ---------------------------------------------------------------------------
# Step 3: MFA-Aware POST /oauth/approve Tests
# ---------------------------------------------------------------------------


def _enroll_with_codes(tmp_path: Path, now_fn=None) -> tuple[TOTPManager, bytes, list[str]]:
    clock = now_fn or (lambda: 1_700_000_000.0)
    mgr = TOTPManager(
        state_path=tmp_path / "mfa_state.json",
        protector=_DummyProtector(),
        now_fn=clock,
    )
    info = mgr.start_enrollment()
    secret = mfa_mod.decode_base32_secret(info["secret_b32"])
    code = compute_totp(secret, int(clock()) // mfa_mod.TOTP_PERIOD_SECONDS)
    recovery_codes = mgr.confirm_enrollment(code)
    return mgr, secret, recovery_codes


def _start_tx(client: TestClient, provider: OAuthProvider) -> dict[str, object]:
    res = client.get(
        "/oauth/authorize",
        params=_authorize_query(
            "mws-default-client",
            "http://127.0.0.1:41234/callback",
            _pkce_challenge(),
            "https://tunnel.example.com/mcp",
        ),
    )
    assert res.status_code == 200
    tx_id = next(reversed(provider._pending_authorizations))
    return provider._pending_authorizations[tx_id]


def test_approve_pin_only_valid_and_invalid_pin(tmp_path: Path):
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
    )
    with _build_oauth_test_client(provider) as client:
        tx = _start_tx(client, provider)
        bad = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx["tx_id"],
                "action": "approve",
                "operator_pin": "000000" if tx["pin"] != "000000" else "999999",
                "csrf_token": tx["csrf_token"],
            },
            follow_redirects=False,
        )
        assert bad.status_code == 403
        assert len(provider._auth_codes) == 0

        ok = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx["tx_id"],
                "action": "approve",
                "operator_pin": tx["pin"],
                "csrf_token": tx["csrf_token"],
            },
            follow_redirects=False,
        )
        assert ok.status_code == 302
        assert "code=mws_code_" in ok.headers["location"]
        assert len(provider._auth_codes) == 1


def test_approve_pin_or_totp_matrix(tmp_path: Path):
    now = [1_700_000_000.0]
    mgr, secret, recovery_codes = _enroll_with_codes(tmp_path, now_fn=lambda: now[0])
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_PIN_OR_TOTP,
        mfa_manager=mgr,
    )
    with _build_oauth_test_client(provider) as client:
        # 1. Valid PIN alone succeeds
        tx1 = _start_tx(client, provider)
        r1 = client.post(
            "/oauth/approve",
            data={"tx_id": tx1["tx_id"], "action": "approve", "operator_pin": tx1["pin"], "csrf_token": tx1["csrf_token"]},
            follow_redirects=False,
        )
        assert r1.status_code == 302
        assert "code=mws_code_" in r1.headers["location"]

        # 2. Valid TOTP alone succeeds
        now[0] += 30.0
        totp2 = compute_totp(secret, int(now[0]) // mfa_mod.TOTP_PERIOD_SECONDS)
        tx2 = _start_tx(client, provider)
        r2 = client.post(
            "/oauth/approve",
            data={"tx_id": tx2["tx_id"], "action": "approve", "mfa_code": totp2, "csrf_token": tx2["csrf_token"]},
            follow_redirects=False,
        )
        assert r2.status_code == 302
        assert "code=mws_code_" in r2.headers["location"]

        # 3. Valid recovery code alone succeeds (and is single-use)
        tx3 = _start_tx(client, provider)
        r3 = client.post(
            "/oauth/approve",
            data={"tx_id": tx3["tx_id"], "action": "approve", "mfa_code": recovery_codes[0], "csrf_token": tx3["csrf_token"]},
            follow_redirects=False,
        )
        assert r3.status_code == 302
        assert "code=mws_code_" in r3.headers["location"]

        # 4. Invalid MFA with valid PIN also supplied MUST reject (no fallback to PIN)
        tx4 = _start_tx(client, provider)
        r4 = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx4["tx_id"],
                "action": "approve",
                "operator_pin": tx4["pin"],
                "mfa_code": "000000",
                "csrf_token": tx4["csrf_token"],
            },
            follow_redirects=False,
        )
        assert r4.status_code == 403
        assert tx4["tx_id"] in provider._pending_authorizations

        # 5. Missing both credentials rejected
        r5 = client.post(
            "/oauth/approve",
            data={"tx_id": tx4["tx_id"], "action": "approve", "csrf_token": tx4["csrf_token"]},
            follow_redirects=False,
        )
        assert r5.status_code == 403


def test_approve_totp_required_matrix(tmp_path: Path):
    now = [1_700_000_000.0]
    mgr, secret, recovery_codes = _enroll_with_codes(tmp_path, now_fn=lambda: now[0])
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_TOTP_REQUIRED,
        mfa_manager=mgr,
    )
    with _build_oauth_test_client(provider) as client:
        tx1 = _start_tx(client, provider)
        # PIN-only or missing MFA rejected
        r_pin = client.post(
            "/oauth/approve",
            data={"tx_id": tx1["tx_id"], "action": "approve", "operator_pin": "123456", "csrf_token": tx1["csrf_token"]},
            follow_redirects=False,
        )
        assert r_pin.status_code == 403
        assert tx1["attempts"] == 0

        # Malformed MFA rejected without consuming tx
        r_bad = client.post(
            "/oauth/approve",
            data={"tx_id": tx1["tx_id"], "action": "approve", "mfa_code": "not-valid", "csrf_token": tx1["csrf_token"]},
            follow_redirects=False,
        )
        assert r_bad.status_code == 403
        assert tx1["tx_id"] in provider._pending_authorizations

        # Valid TOTP succeeds and consumes tx once
        now[0] += 30.0
        totp1 = compute_totp(secret, int(now[0]) // mfa_mod.TOTP_PERIOD_SECONDS)
        r_ok = client.post(
            "/oauth/approve",
            data={"tx_id": tx1["tx_id"], "action": "approve", "mfa_code": totp1, "csrf_token": tx1["csrf_token"]},
            follow_redirects=False,
        )
        assert r_ok.status_code == 302
        assert "code=mws_code_" in r_ok.headers["location"]
        assert tx1["tx_id"] not in provider._pending_authorizations

        # Re-posting consumed tx fails 400
        r_reuse = client.post(
            "/oauth/approve",
            data={"tx_id": tx1["tx_id"], "action": "approve", "mfa_code": totp1, "csrf_token": tx1["csrf_token"]},
            follow_redirects=False,
        )
        assert r_reuse.status_code == 400

        # Valid recovery code succeeds
        tx2 = _start_tx(client, provider)
        r_rec = client.post(
            "/oauth/approve",
            data={"tx_id": tx2["tx_id"], "action": "approve", "mfa_code": recovery_codes[1], "csrf_token": tx2["csrf_token"]},
            follow_redirects=False,
        )
        assert r_rec.status_code == 302
        assert "code=mws_code_" in r_rec.headers["location"]


def test_approve_pin_and_totp_matrix_and_pin_first_ordering(tmp_path: Path, monkeypatch):
    now = [1_700_000_000.0]
    mgr, secret, recovery_codes = _enroll_with_codes(tmp_path, now_fn=lambda: now[0])
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_PIN_AND_TOTP,
        mfa_manager=mgr,
    )
    verify_calls = []
    orig_verify = mgr.verify_totp

    def _spy_verify(code: str) -> bool:
        verify_calls.append(code)
        return orig_verify(code)

    monkeypatch.setattr(mgr, "verify_totp", _spy_verify)

    with _build_oauth_test_client(provider) as client:
        tx1 = _start_tx(client, provider)
        now[0] += 30.0
        live_totp = compute_totp(secret, int(now[0]) // mfa_mod.TOTP_PERIOD_SECONDS)

        # Wrong PIN must NOT invoke verify_totp or increment TOTP failed_attempts
        wrong_pin = "000000" if tx1["pin"] != "000000" else "999999"
        r_bad_pin = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx1["tx_id"],
                "action": "approve",
                "operator_pin": wrong_pin,
                "mfa_code": live_totp,
                "csrf_token": tx1["csrf_token"],
            },
            follow_redirects=False,
        )
        assert r_bad_pin.status_code == 403
        assert verify_calls == []
        assert mgr.get_status()["failed_attempts"] == 0

        # Valid PIN alone rejected
        r_pin_only = client.post(
            "/oauth/approve",
            data={"tx_id": tx1["tx_id"], "action": "approve", "operator_pin": tx1["pin"], "csrf_token": tx1["csrf_token"]},
            follow_redirects=False,
        )
        assert r_pin_only.status_code == 403
        assert tx1["tx_id"] in provider._pending_authorizations

        # Valid PIN + wrong TOTP rejected
        r_bad_mfa = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx1["tx_id"],
                "action": "approve",
                "operator_pin": tx1["pin"],
                "mfa_code": "000000",
                "csrf_token": tx1["csrf_token"],
            },
            follow_redirects=False,
        )
        assert r_bad_mfa.status_code == 403
        assert len(provider._auth_codes) == 0

        # Valid PIN + valid TOTP succeeds
        r_ok = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx1["tx_id"],
                "action": "approve",
                "operator_pin": tx1["pin"],
                "mfa_code": live_totp,
                "csrf_token": tx1["csrf_token"],
            },
            follow_redirects=False,
        )
        assert r_ok.status_code == 302
        assert "code=mws_code_" in r_ok.headers["location"]

        # Valid PIN + recovery code succeeds
        tx2 = _start_tx(client, provider)
        r_rec = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx2["tx_id"],
                "action": "approve",
                "operator_pin": tx2["pin"],
                "mfa_code": recovery_codes[2],
                "csrf_token": tx2["csrf_token"],
            },
            follow_redirects=False,
        )
        assert r_rec.status_code == 302
        assert "code=mws_code_" in r_rec.headers["location"]


def test_approve_uses_immutable_tx_policy_and_rejects_invalid_tx_policy(tmp_path: Path):
    now = [1_700_000_000.0]
    mgr, _, _ = _enroll_with_codes(tmp_path, now_fn=lambda: now[0])
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_TOTP_REQUIRED,
        mfa_manager=mgr,
    )
    with _build_oauth_test_client(provider) as client:
        tx = _start_tx(client, provider)
        # Mutate provider policy to pin_only after tx creation: approval must still enforce totp_required
        provider.mfa_policy = MFA_POLICY_PIN_ONLY
        r_bypass = client.post(
            "/oauth/approve",
            data={"tx_id": tx["tx_id"], "action": "approve", "operator_pin": "123456", "csrf_token": tx["csrf_token"]},
            follow_redirects=False,
        )
        assert r_bypass.status_code == 403

        # Missing/malformed/unsupported tx["mfa_policy"] must fail closed (never default to pin_only)
        for bad_policy in (None, "", "unknown_policy", 123):
            tx_bad = _start_tx(client, provider)
            if bad_policy is None:
                tx_bad.pop("mfa_policy", None)
            else:
                tx_bad["mfa_policy"] = bad_policy
            r_bad = client.post(
                "/oauth/approve",
                data={"tx_id": tx_bad["tx_id"], "action": "approve", "operator_pin": tx_bad["pin"], "csrf_token": tx_bad["csrf_token"]},
                follow_redirects=False,
            )
            assert r_bad.status_code == 400
            assert tx_bad["tx_id"] not in provider._pending_authorizations


def test_approve_rechecks_readiness_and_fails_closed_503_on_corrupt_state(tmp_path: Path):
    now = [1_700_000_000.0]
    mgr, _, _ = _enroll_with_codes(tmp_path, now_fn=lambda: now[0])
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_PIN_OR_TOTP,
        mfa_manager=mgr,
    )
    with _build_oauth_test_client(provider) as client:
        tx = _start_tx(client, provider)
        # Corrupt state AFTER /oauth/authorize succeeded
        mgr.state_path.write_text("{corrupt-secret-marker", encoding="utf-8")
        res = client.post(
            "/oauth/approve",
            data={"tx_id": tx["tx_id"], "action": "approve", "operator_pin": tx["pin"], "csrf_token": tx["csrf_token"]},
            follow_redirects=False,
        )
        assert res.status_code == 503
        assert "MFA Unavailable" in res.text
        assert "corrupt-secret-marker" not in res.text
        assert len(provider._auth_codes) == 0


def test_approve_csrf_and_issuer_before_mfa_and_replay_recovery_cooldown(tmp_path: Path):
    now = [1_700_000_000.0]
    mgr, secret, recovery_codes = _enroll_with_codes(tmp_path, now_fn=lambda: now[0])
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_TOTP_REQUIRED,
        mfa_manager=mgr,
    )
    with _build_oauth_test_client(provider) as client:
        tx1 = _start_tx(client, provider)
        # Invalid CSRF must not touch MFA failure counter
        r_csrf = client.post(
            "/oauth/approve",
            data={"tx_id": tx1["tx_id"], "action": "approve", "mfa_code": "000000", "csrf_token": "wrong"},
            follow_redirects=False,
        )
        assert r_csrf.status_code == 403
        assert mgr.get_status()["failed_attempts"] == 0

        # TOTP replay protection across transactions
        now[0] += 30.0
        totp = compute_totp(secret, int(now[0]) // mfa_mod.TOTP_PERIOD_SECONDS)
        r_ok = client.post(
            "/oauth/approve",
            data={"tx_id": tx1["tx_id"], "action": "approve", "mfa_code": totp, "csrf_token": tx1["csrf_token"]},
            follow_redirects=False,
        )
        assert r_ok.status_code == 302

        tx2 = _start_tx(client, provider)
        r_replay = client.post(
            "/oauth/approve",
            data={"tx_id": tx2["tx_id"], "action": "approve", "mfa_code": totp, "csrf_token": tx2["csrf_token"]},
            follow_redirects=False,
        )
        assert r_replay.status_code == 403
        assert len(provider._auth_codes) == 1

        # Recovery code single-use across transactions
        r_rec1 = client.post(
            "/oauth/approve",
            data={"tx_id": tx2["tx_id"], "action": "approve", "mfa_code": recovery_codes[0], "csrf_token": tx2["csrf_token"]},
            follow_redirects=False,
        )
        assert r_rec1.status_code == 302
        tx3 = _start_tx(client, provider)
        r_rec_replay = client.post(
            "/oauth/approve",
            data={"tx_id": tx3["tx_id"], "action": "approve", "mfa_code": recovery_codes[0], "csrf_token": tx3["csrf_token"]},
            follow_redirects=False,
        )
        assert r_rec_replay.status_code == 403

        # 5 failed TOTP attempts -> 6th returns 429 with Retry-After
        for _ in range(5):
            r_fail = client.post(
                "/oauth/approve",
                data={"tx_id": tx3["tx_id"], "action": "approve", "mfa_code": "000000", "csrf_token": tx3["csrf_token"]},
                follow_redirects=False,
            )
            assert r_fail.status_code == 403
        r_cool = client.post(
            "/oauth/approve",
            data={"tx_id": tx3["tx_id"], "action": "approve", "mfa_code": "000000", "csrf_token": tx3["csrf_token"]},
            follow_redirects=False,
        )
        assert r_cool.status_code == 429
        assert int(r_cool.headers["Retry-After"]) == 30


def test_approve_pin_and_totp_zero_mfa_calls_on_wrong_or_missing_pin_and_readiness_order(
    tmp_path: Path, monkeypatch
):
    now = [1_700_000_000.0]
    mgr, secret, _ = _enroll_with_codes(tmp_path, now_fn=lambda: now[0])
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_PIN_AND_TOTP,
        mfa_manager=mgr,
    )

    mfa_calls: list[str] = []
    orig_readiness = mgr.validate_policy_readiness
    orig_totp = mgr.verify_totp
    orig_recovery = mgr.verify_recovery_code

    def _spy_readiness(policy):
        mfa_calls.append(f"readiness:{policy}")
        return orig_readiness(policy)

    def _spy_totp(code):
        mfa_calls.append("verify_totp")
        return orig_totp(code)

    def _spy_recovery(code):
        mfa_calls.append("verify_recovery_code")
        return orig_recovery(code)

    monkeypatch.setattr(mgr, "validate_policy_readiness", _spy_readiness)
    monkeypatch.setattr(mgr, "verify_totp", _spy_totp)
    monkeypatch.setattr(mgr, "verify_recovery_code", _spy_recovery)

    with _build_oauth_test_client(provider) as client:
        tx = _start_tx(client, provider)
        mfa_calls.clear()  # ignore the /oauth/authorize readiness call

        now[0] += 30.0
        live_totp = compute_totp(secret, int(now[0]) // mfa_mod.TOTP_PERIOD_SECONDS)
        wrong_pin = f"{(int(tx['pin']) + 1) % 1_000_000:06d}"

        # 1. Incorrect PIN -> 403, attempts=1, ZERO MFA manager calls, no auth code
        r_wrong = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx["tx_id"],
                "action": "approve",
                "operator_pin": wrong_pin,
                "mfa_code": live_totp,
                "csrf_token": tx["csrf_token"],
            },
            follow_redirects=False,
        )
        assert r_wrong.status_code == 403
        assert tx["attempts"] == 1
        assert mfa_calls == []
        assert len(provider._auth_codes) == 0

        # 2. Missing PIN -> 403, attempts=2, ZERO MFA manager calls, no auth code
        r_missing = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx["tx_id"],
                "action": "approve",
                "mfa_code": live_totp,
                "csrf_token": tx["csrf_token"],
            },
            follow_redirects=False,
        )
        assert r_missing.status_code == 403
        assert tx["attempts"] == 2
        assert mfa_calls == []
        assert len(provider._auth_codes) == 0

        # 3. Valid PIN + valid TOTP -> readiness checked BEFORE verify_totp, succeeds
        r_ok = client.post(
            "/oauth/approve",
            data={
                "tx_id": tx["tx_id"],
                "action": "approve",
                "operator_pin": tx["pin"],
                "mfa_code": live_totp,
                "csrf_token": tx["csrf_token"],
            },
            follow_redirects=False,
        )
        assert r_ok.status_code == 302
        assert "code=mws_code_" in r_ok.headers["location"]
        assert mfa_calls == [f"readiness:{MFA_POLICY_PIN_AND_TOTP}", "verify_totp"]
        assert len(provider._auth_codes) == 1

        # 4. 3rd missing PIN on a fresh tx burns the tx with zero MFA calls
        tx_burn = _start_tx(client, provider)
        mfa_calls.clear()
        for expected_attempts in (1, 2, 3):
            r_miss = client.post(
                "/oauth/approve",
                data={"tx_id": tx_burn["tx_id"], "action": "approve", "csrf_token": tx_burn["csrf_token"]},
                follow_redirects=False,
            )
            assert r_miss.status_code == 403
            assert tx_burn["attempts"] == expected_attempts
        assert tx_burn["tx_id"] not in provider._pending_authorizations
        assert mfa_calls == []


def test_approve_invalid_issuer_rejected_before_mfa_calls(tmp_path: Path, monkeypatch):
    now = [1_700_000_000.0]
    mgr, secret, _ = _enroll_with_codes(tmp_path, now_fn=lambda: now[0])
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_TOTP_REQUIRED,
        mfa_manager=mgr,
    )

    mfa_calls: list[str] = []
    monkeypatch.setattr(mgr, "validate_policy_readiness", lambda p: mfa_calls.append(f"readiness:{p}"))
    monkeypatch.setattr(mgr, "verify_totp", lambda c: (mfa_calls.append("verify_totp"), True)[1])
    monkeypatch.setattr(mgr, "verify_recovery_code", lambda c: (mfa_calls.append("verify_recovery_code"), True)[1])

    with _build_oauth_test_client(provider) as client:
        tx = _start_tx(client, provider)
        mfa_calls.clear()

        # Simulate issuer mismatch on approval
        tx["issuer"] = "https://other-issuer.example.com"
        now[0] += 30.0
        live_totp = compute_totp(secret, int(now[0]) // mfa_mod.TOTP_PERIOD_SECONDS)
        res = client.post(
            "/oauth/approve",
            data={"tx_id": tx["tx_id"], "action": "approve", "mfa_code": live_totp, "csrf_token": tx["csrf_token"]},
            follow_redirects=False,
        )
        assert res.status_code == 400
        assert "Issuer Mismatch" in res.text
        assert mfa_calls == []
        assert len(provider._auth_codes) == 0


# ---------------------------------------------------------------------------
# Step 4: End-to-End Integration, Persistence Ordering & Platform Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "policy",
    [
        MFA_POLICY_PIN_ONLY,
        MFA_POLICY_PIN_OR_TOTP,
        MFA_POLICY_TOTP_REQUIRED,
        MFA_POLICY_PIN_AND_TOTP,
    ],
)
def test_e2e_oauth_mfa_token_exchange_mcp_refresh_and_revoke(tmp_path: Path, policy: str):
    now = [1_700_000_000.0]
    mgr = None
    secret = b""
    if policy != MFA_POLICY_PIN_ONLY:
        mgr, secret, _ = _enroll_with_codes(tmp_path, now_fn=lambda: now[0])

    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=policy,
        mfa_manager=mgr,
    )
    verifier = secrets.token_urlsafe(48)[:48]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")

    with _build_oauth_test_client(provider) as client:
        # 1. Machine-to-machine DCR (no MFA)
        reg = client.post(
            "/oauth/register",
            json={
                "client_name": "E2E MFA Client",
                "redirect_uris": ["https://client.example.com/cb"],
                "grant_types": ["authorization_code", "refresh_token"],
                "token_endpoint_auth_method": "none",
            },
        )
        assert reg.status_code == 201
        client_id = reg.json()["client_id"]

        # 2. Authorize (human operator boundary)
        auth_res = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": "https://client.example.com/cb",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "mcp:read offline_access",
                "state": "e2e_state",
                "resource": "https://tunnel.example.com/mcp",
            },
        )
        assert auth_res.status_code == 200
        tx = next(reversed(provider._pending_authorizations.values()))

        # 3. Approve per policy
        approve_data = {
            "tx_id": tx["tx_id"],
            "action": "approve",
            "csrf_token": tx["csrf_token"],
        }
        if policy in (MFA_POLICY_PIN_ONLY, MFA_POLICY_PIN_AND_TOTP):
            approve_data["operator_pin"] = tx["pin"]
        if policy in (MFA_POLICY_PIN_OR_TOTP, MFA_POLICY_TOTP_REQUIRED, MFA_POLICY_PIN_AND_TOTP):
            now[0] += 30.0
            approve_data["mfa_code"] = compute_totp(secret, int(now[0]) // mfa_mod.TOTP_PERIOD_SECONDS)

        app_res = client.post("/oauth/approve", data=approve_data, follow_redirects=False)
        assert app_res.status_code == 302
        parsed = urllib.parse.urlsplit(app_res.headers["location"])
        code = urllib.parse.parse_qs(parsed.query)["code"][0]

        # 4. Token exchange (M2M PKCE, no MFA)
        tok_res = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "https://client.example.com/cb",
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": "https://tunnel.example.com/mcp",
            },
        )
        assert tok_res.status_code == 200
        tok_json = tok_res.json()
        access_token = tok_json["access_token"]
        refresh_token = tok_json["refresh_token"]

        # 5. /mcp Bearer auth (M2M, no MFA)
        mcp_res = client.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert mcp_res.status_code != 401

        # 6. Refresh token rotation (M2M, no MFA)
        ref_res = client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": client_id,
                "resource": "https://tunnel.example.com/mcp",
            },
        )
        assert ref_res.status_code == 200
        assert ref_res.json()["refresh_token"] != refresh_token

        # 7. Revoke (M2M, no MFA)
        rev_res = client.post(
            "/oauth/revoke",
            data={"token": access_token, "client_id": client_id},
        )
        assert rev_res.status_code == 200


def test_replay_state_persisted_before_auth_code_issuance_and_persist_failure_fails_closed(
    tmp_path: Path, monkeypatch
):
    now = [1_700_000_000.0]
    mgr, secret, _ = _enroll_with_codes(tmp_path, now_fn=lambda: now[0])
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_TOTP_REQUIRED,
        mfa_manager=mgr,
    )

    auth_codes_at_persist = []
    orig_write = mfa_mod.write_secure_json_file

    def _spy_write(path, payload):
        auth_codes_at_persist.append(len(provider._auth_codes))
        return orig_write(path, payload)

    monkeypatch.setattr(mfa_mod, "write_secure_json_file", _spy_write)

    with _build_oauth_test_client(provider) as client:
        tx1 = _start_tx(client, provider)
        now[0] += 30.0
        totp1 = compute_totp(secret, int(now[0]) // mfa_mod.TOTP_PERIOD_SECONDS)
        r_ok = client.post(
            "/oauth/approve",
            data={"tx_id": tx1["tx_id"], "action": "approve", "mfa_code": totp1, "csrf_token": tx1["csrf_token"]},
            follow_redirects=False,
        )
        assert r_ok.status_code == 302
        assert auth_codes_at_persist == [0]
        assert len(provider._auth_codes) == 1

        # Persistence failure during verify_totp must fail closed (503) and issue no second code
        def _fail_write(path, payload):
            raise OSError("disk write failed")

        monkeypatch.setattr(mfa_mod, "write_secure_json_file", _fail_write)
        tx2 = _start_tx(client, provider)
        now[0] += 30.0
        totp2 = compute_totp(secret, int(now[0]) // mfa_mod.TOTP_PERIOD_SECONDS)
        r_fail = client.post(
            "/oauth/approve",
            data={"tx_id": tx2["tx_id"], "action": "approve", "mfa_code": totp2, "csrf_token": tx2["csrf_token"]},
            follow_redirects=False,
        )
        assert r_fail.status_code == 503
        assert len(provider._auth_codes) == 1


def test_sequential_double_submit_approve_issues_single_auth_code(tmp_path: Path):
    now = [1_700_000_000.0]
    mgr, secret, _ = _enroll_with_codes(tmp_path, now_fn=lambda: now[0])
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_TOTP_REQUIRED,
        mfa_manager=mgr,
    )
    with _build_oauth_test_client(provider) as client:
        tx = _start_tx(client, provider)
        now[0] += 30.0
        totp = compute_totp(secret, int(now[0]) // mfa_mod.TOTP_PERIOD_SECONDS)
        payload = {"tx_id": tx["tx_id"], "action": "approve", "mfa_code": totp, "csrf_token": tx["csrf_token"]}
        first = client.post("/oauth/approve", data=payload, follow_redirects=False)
        second = client.post("/oauth/approve", data=payload, follow_redirects=False)
        assert first.status_code == 302
        assert second.status_code == 400
        assert len(provider._auth_codes) == 1


def test_recovery_code_allowed_during_totp_cooldown_and_independent_recovery_cooldown(tmp_path: Path):
    now = [1_700_000_000.0]
    mgr, secret, recovery_codes = _enroll_with_codes(tmp_path, now_fn=lambda: now[0])
    provider = OAuthProvider(
        state_path=tmp_path / "oauth.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_TOTP_REQUIRED,
        mfa_manager=mgr,
    )
    with _build_oauth_test_client(provider) as client:
        tx1 = _start_tx(client, provider)
        # Trip TOTP cooldown (5 failures -> 6th returns 429)
        for _ in range(5):
            assert (
                client.post(
                    "/oauth/approve",
                    data={"tx_id": tx1["tx_id"], "action": "approve", "mfa_code": "000000", "csrf_token": tx1["csrf_token"]},
                    follow_redirects=False,
                ).status_code
                == 403
            )
        r_totp_cool = client.post(
            "/oauth/approve",
            data={"tx_id": tx1["tx_id"], "action": "approve", "mfa_code": "000000", "csrf_token": tx1["csrf_token"]},
            follow_redirects=False,
        )
        assert r_totp_cool.status_code == 429
        assert int(r_totp_cool.headers["Retry-After"]) >= 1

        # Valid recovery code is NOT blocked by TOTP cooldown
        r_rec = client.post(
            "/oauth/approve",
            data={"tx_id": tx1["tx_id"], "action": "approve", "mfa_code": recovery_codes[0], "csrf_token": tx1["csrf_token"]},
            follow_redirects=False,
        )
        assert r_rec.status_code == 302
        assert mgr.get_status()["cooldown_remaining_seconds"] == 0.0

        # Trip independent recovery cooldown (5 bad recovery codes -> 6th returns 429),
        # while valid TOTP remains usable.
        tx2 = _start_tx(client, provider)
        bad_recovery = "2222-2222" if recovery_codes[1] != "2222-2222" else "3333-3333"
        for _ in range(5):
            assert (
                client.post(
                    "/oauth/approve",
                    data={"tx_id": tx2["tx_id"], "action": "approve", "mfa_code": bad_recovery, "csrf_token": tx2["csrf_token"]},
                    follow_redirects=False,
                ).status_code
                == 403
            )
        r_rec_cool = client.post(
            "/oauth/approve",
            data={"tx_id": tx2["tx_id"], "action": "approve", "mfa_code": bad_recovery, "csrf_token": tx2["csrf_token"]},
            follow_redirects=False,
        )
        assert r_rec_cool.status_code == 429
        assert int(r_rec_cool.headers["Retry-After"]) >= 1

        now[0] += 30.0
        live_totp = compute_totp(secret, int(now[0]) // mfa_mod.TOTP_PERIOD_SECONDS)
        r_totp_ok = client.post(
            "/oauth/approve",
            data={"tx_id": tx2["tx_id"], "action": "approve", "mfa_code": live_totp, "csrf_token": tx2["csrf_token"]},
            follow_redirects=False,
        )
        assert r_totp_ok.status_code == 302


def test_non_windows_fail_closed_for_non_pin_only_while_pin_only_succeeds(tmp_path: Path, monkeypatch):
    def _unavailable():
        raise MFAPlatformUnsupportedError("non-Windows platform")

    monkeypatch.setattr(mfa_mod, "get_default_secret_protector", _unavailable)

    # pin_only continues working without a platform protector
    pin_provider = OAuthProvider(
        state_path=tmp_path / "oauth_pin.json",
        public_url="https://tunnel.example.com",
        mfa_policy=MFA_POLICY_PIN_ONLY,
    )
    with _build_oauth_test_client(pin_provider) as client:
        tx = _start_tx(client, pin_provider)
        res = client.post(
            "/oauth/approve",
            data={"tx_id": tx["tx_id"], "action": "approve", "operator_pin": tx["pin"], "csrf_token": tx["csrf_token"]},
            follow_redirects=False,
        )
        assert res.status_code == 302
        assert len(pin_provider._auth_codes) == 1

    # Non-pin_only without an injected manager fails closed
    with pytest.raises(MFAPlatformUnsupportedError):
        OAuthProvider(
            state_path=tmp_path / "oauth_totp.json",
            public_url="https://tunnel.example.com",
            mfa_policy=MFA_POLICY_TOTP_REQUIRED,
        )




