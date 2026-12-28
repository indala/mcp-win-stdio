"""Shared OAuth / PKCE / CIMD helpers for tunnel authentication tests."""

from __future__ import annotations

import base64
import hashlib
import secrets
import urllib.parse
from typing import Any, Mapping, Optional

import httpx
from starlette.testclient import TestClient


def generate_pkce_pair(length: int = 64) -> tuple[str, str]:
    """Generate an RFC 7636 S256 (code_verifier, code_challenge) pair."""
    verifier = secrets.token_urlsafe(length)[:length]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def complete_auth_code_flow(
    client: TestClient,
    provider: Any,
    client_id: str,
    redirect_uri: str,
    *,
    scope: str = "mcp:read offline_access",
    resource: str = "https://tunnel.example.com/mcp",
    state: str = "p4_state",
    verifier: Optional[str] = None,
) -> Any:
    """Run a PKCE authorize -> approve -> token exchange flow and return the token response."""
    if verifier is None:
        code_verifier, challenge = generate_pkce_pair(48)
    else:
        code_verifier = verifier
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")

    res_auth = client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "scope": scope,
            "state": state,
            "resource": resource,
        },
        follow_redirects=False,
    )
    assert res_auth.status_code == 200
    tx_id, tx = next(reversed(provider._pending_authorizations.items()))
    res_approve = client.post(
        "/oauth/approve",
        data={
            "tx_id": tx_id,
            "csrf_token": tx["csrf_token"],
            "operator_pin": tx["pin"],
            "action": "approve",
        },
        follow_redirects=False,
    )
    assert res_approve.status_code == 302
    loc = urllib.parse.urlsplit(res_approve.headers["location"])
    code = urllib.parse.parse_qs(loc.query)["code"][0]
    return client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": code_verifier,
            "resource": resource,
        },
    )


class StaticCIMDTransport(httpx.AsyncBaseTransport):
    """Async httpx transport serving fixed CIMD metadata JSON documents by exact URL."""

    def __init__(
        self,
        documents: Mapping[str, Mapping[str, Any]],
        *,
        cache_control: str = "no-store",
    ) -> None:
        self._documents = documents
        self._cache_control = cache_control

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        doc = self._documents.get(str(request.url))
        if doc is not None:
            return httpx.Response(
                200,
                headers={
                    "Content-Type": "application/json",
                    "Cache-Control": self._cache_control,
                },
                json=dict(doc),
            )
        return httpx.Response(
            404,
            headers={"Content-Type": "application/json"},
            json={"error": "not_found"},
        )
