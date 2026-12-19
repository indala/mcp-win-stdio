"""
Base AuthProvider interface for MWS remote tunnel authentication.
"""

import hashlib
from abc import ABC, abstractmethod
from typing import Any, Dict, Optional


class AuthProvider(ABC):
    """
    Abstract base class for MWS tunnel authentication providers.
    Decouples authentication mechanics from tunnel lifecycle and tool execution.
    """

    def __init__(self, auth_mode: str):
        self.auth_mode = auth_mode

    @property
    def requires_read_only(self) -> bool:
        """Indicates whether this auth mode strictly mandates read_only permissions."""
        return False

    @abstractmethod
    async def authenticate(self, request: Any) -> Optional[Any]:
        """
        Authenticate an incoming HTTP request.
        Returns None if request is accepted, or an HTTP response (e.g. JSONResponse 401) if rejected.
        """
        raise NotImplementedError

    @abstractmethod
    def get_client_config(self, public_url: str) -> Dict[str, Any]:
        """
        Return the client configuration dictionary appropriate for this authentication mode.
        """
        raise NotImplementedError

    async def shutdown(self) -> None:
        """Clean up provider credentials, timers, or session state on tunnel stop."""
        pass

    def get_request_principal(self, request: Any) -> Optional[str]:
        """Return a stable opaque identifier for an authenticated request, when available."""
        claims = getattr(getattr(request, "state", None), "oauth_claims", None)
        if isinstance(claims, dict):
            subject = claims.get("sub") or claims.get("client_id")
            if isinstance(subject, str) and subject:
                issuer = claims.get("iss")
                principal_material = f"{issuer or ''}\0{subject}".encode("utf-8")
                return "oauth:" + hashlib.sha256(principal_material).hexdigest()

        if self.auth_mode == "none":
            return None

        provider_name = f"{type(self).__module__}.{type(self).__qualname__}"
        principal_material = f"{self.auth_mode}\0{provider_name}".encode("utf-8")
        return "provider:" + hashlib.sha256(principal_material).hexdigest()
