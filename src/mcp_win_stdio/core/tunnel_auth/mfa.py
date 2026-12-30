"""
TOTP-based Multi-Factor Authentication (MFA) engine for MWS remote tunnel operator authorization.

Implements RFC 6238 TOTP (HMAC-SHA1, 6 digits, 30s period), atomic replay protection,
salted PBKDF2-HMAC-SHA256 single-use recovery codes, bounded progressive cooldowns,
and platform-aware secret protection (Windows DPAPI by default).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import secrets
import struct
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Protocol, Tuple

from typing_extensions import TypedDict

from mcp_win_stdio.core.audit import log_audit_event
from mcp_win_stdio.core.config import USER_DIR
from mcp_win_stdio.core.hub.security import (
    WindowsSecurityError,
    _is_symlink_or_junction,
    interprocess_file_lock,
    read_secure_text_file,
    write_secure_json_file,
)


class RecoveryCodeRecord(TypedDict):
    """Persisted record for a single-use salted PBKDF2 recovery code."""

    salt_b64: str
    hash_b64: str
    used: bool
    used_at: Optional[float]

TUNNEL_MFA_STATE_FILE = USER_DIR / "tunnel_mfa_state.json"
MFA_STATE_SCHEMA_VERSION = 1

# MFA policy constants
MFA_POLICY_PIN_ONLY = "pin_only"
MFA_POLICY_PIN_OR_TOTP = "pin_or_totp"  # Alternative approval policy (not strong MFA)
MFA_POLICY_TOTP_REQUIRED = "totp_required"
MFA_POLICY_PIN_AND_TOTP = "pin_and_totp"  # Dual-control policy
SUPPORTED_MFA_POLICIES = {
    MFA_POLICY_PIN_ONLY,
    MFA_POLICY_PIN_OR_TOTP,
    MFA_POLICY_TOTP_REQUIRED,
    MFA_POLICY_PIN_AND_TOTP,
}
ENFORCING_MFA_POLICIES = {
    MFA_POLICY_PIN_OR_TOTP,
    MFA_POLICY_TOTP_REQUIRED,
    MFA_POLICY_PIN_AND_TOTP,
}

# RFC 6238 TOTP parameters
TOTP_DIGITS = 6
TOTP_PERIOD_SECONDS = 30
TOTP_DEFAULT_SKEW_STEPS = 1
TOTP_SECRET_BYTES = 20

# Recovery code parameters (8 chars from 32-char alphabet = 40 bits entropy per code)
RECOVERY_CODE_COUNT = 10
RECOVERY_CODE_LENGTH = 8
RECOVERY_CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
RECOVERY_CODE_ALPHABET_SET = frozenset(RECOVERY_CODE_ALPHABET)
MAX_RECOVERY_CODE_INPUT_LENGTH = 64
PBKDF2_ITERATIONS = 200_000

# Allowed audit reasons for explicit local MFA reset
ALLOWED_RESET_REASONS = frozenset({"operator_reset", "corrupt_state", "dpapi_unreadable"})

# Bounded progressive cooldown thresholds: (failed_attempts_threshold, cooldown_seconds)
COOLDOWN_SCHEDULE: Tuple[Tuple[int, int], ...] = (
    (15, 300),
    (10, 60),
    (5, 30),
)


class MFAError(RuntimeError):
    """Base error for tunnel MFA operations."""


class MFAInvalidEnrollmentCodeError(MFAError):
    """Raised when an enrollment verification code is invalid."""


class MFAStateError(MFAError):
    """Raised when MFA state is corrupted, tampered, insecure, or un-decryptable."""


class MFAPlatformUnsupportedError(MFAError):
    """Raised when no secure OS-backed secret protector is available on this platform."""


class MFACooldownError(MFAError):
    """Raised when MFA verification is temporarily rate-limited due to failed attempts."""

    def __init__(self, retry_after_seconds: float, message: Optional[str] = None) -> None:
        self.retry_after_seconds = max(0.0, float(retry_after_seconds))
        super().__init__(
            message
            or f"Too many failed TOTP attempts. Retry in {round(self.retry_after_seconds)}s or use a recovery code."
        )


class MFAPolicyError(MFAError):
    """Raised when MFA policy requirements are not satisfied (fail-closed)."""


class SecretProtector(Protocol):
    """Platform-specific secret encryption/decryption interface."""

    @property
    def protector_type(self) -> str:
        """Identifier stored in state metadata (e.g. 'dpapi')."""
        ...

    def protect(self, plaintext: bytes) -> str:
        """Encrypt plaintext secret bytes and return a Base64-encoded string."""
        ...

    def unprotect(self, encoded: str) -> bytes:
        """Decrypt a Base64-encoded ciphertext string back to plaintext bytes."""
        ...


class DPAPISecretProtector:
    """Windows DPAPI secret protector bound to the current Windows user account."""

    protector_type = "dpapi"
    _CRYPTPROTECT_UI_FORBIDDEN = 0x01
    _ENTROPY = b"mcp-win-stdio:tunnel-mfa:v1"

    def __init__(self) -> None:
        if os.name != "nt":
            raise MFAPlatformUnsupportedError(
                "Windows DPAPI secret protection is only supported on Windows."
            )
        try:
            import win32crypt  # type: ignore[import-not-found]
        except ImportError as exc:
            raise MFAPlatformUnsupportedError(
                "pywin32 (win32crypt) is required for Windows DPAPI secret protection."
            ) from exc
        self._win32crypt = win32crypt

    def protect(self, plaintext: bytes) -> str:
        if not isinstance(plaintext, (bytes, bytearray)) or not plaintext:
            raise ValueError("Plaintext secret must be non-empty bytes.")
        try:
            blob = self._win32crypt.CryptProtectData(
                plaintext,
                "MWS Tunnel TOTP Secret",
                self._ENTROPY,
                None,
                None,
                self._CRYPTPROTECT_UI_FORBIDDEN,
            )
        except Exception as exc:
            raise MFAStateError(f"Failed to seal TOTP secret with Windows DPAPI: {exc}") from exc
        return base64.b64encode(blob).decode("ascii")

    def unprotect(self, encoded: str) -> bytes:
        if not isinstance(encoded, str) or not encoded:
            raise MFAStateError("Encrypted TOTP secret payload is missing or empty.")
        try:
            blob = base64.b64decode(encoded.encode("ascii"), validate=True)
        except Exception as exc:
            raise MFAStateError(f"Encrypted TOTP secret payload is malformed Base64: {exc}") from exc
        try:
            _, plaintext = self._win32crypt.CryptUnprotectData(
                blob,
                self._ENTROPY,
                None,
                None,
                self._CRYPTPROTECT_UI_FORBIDDEN,
            )
        except Exception as exc:
            raise MFAStateError(f"Failed to unseal TOTP secret with Windows DPAPI: {exc}") from exc
        if not plaintext:
            raise MFAStateError("Unsealed TOTP secret is empty.")
        return plaintext


def get_default_secret_protector() -> SecretProtector:
    """Return the default OS-backed secret protector, or fail closed on unsupported platforms."""
    if os.name == "nt":
        return DPAPISecretProtector()
    raise MFAPlatformUnsupportedError(
        f"No built-in OS secret protector is configured for platform '{os.name}'. "
        "Provide an explicit SecretProtector implementation."
    )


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


def normalize_mfa_policy(policy: Optional[str]) -> str:
    """Validate and normalize an MFA policy string (defaults to pin_only when None/empty)."""
    if policy is None or not policy.strip():
        return MFA_POLICY_PIN_ONLY
    normalized = policy.strip().lower()
    if normalized not in SUPPORTED_MFA_POLICIES:
        raise ValueError(
            f"Unsupported MFA policy '{policy}'. Expected one of: {', '.join(sorted(SUPPORTED_MFA_POLICIES))}."
        )
    return normalized


def generate_totp_secret() -> bytes:
    """Generate a 160-bit cryptographically random TOTP shared secret."""
    return secrets.token_bytes(TOTP_SECRET_BYTES)


def encode_base32_secret(secret: bytes) -> str:
    """Encode raw secret bytes as unpadded uppercase Base32."""
    return base64.b32encode(secret).decode("ascii").rstrip("=")


def decode_base32_secret(secret_b32: str) -> bytes:
    """Decode an unpadded or padded Base32 secret string."""
    cleaned = "".join((secret_b32 or "").split()).upper()
    pad_len = (-len(cleaned)) % 8
    return base64.b32decode(cleaned + ("=" * pad_len), casefold=False)


def compute_totp(secret: bytes, step: int, digits: int = TOTP_DIGITS) -> str:
    """Compute an RFC 6238 / RFC 4226 HMAC-SHA1 TOTP code for a given 30s time step."""
    if step < 0:
        raise ValueError("TOTP time step must be non-negative.")
    msg = struct.pack(">Q", step)
    digest = hmac.new(secret, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    otp = binary % (10**digits)
    return f"{otp:0{digits}d}"


def build_provisioning_uri(
    secret: bytes,
    account_name: str = "operator",
    issuer: str = "MWS Tunnel",
) -> str:
    """Build an otpauth://totp/... URI for authenticator app QR provisioning."""
    safe_issuer = (issuer or "MWS Tunnel").strip() or "MWS Tunnel"
    safe_account = (account_name or "operator").strip() or "operator"
    label = urllib.parse.quote(f"{safe_issuer}:{safe_account}", safe=":@")
    params = urllib.parse.urlencode(
        {
            "secret": encode_base32_secret(secret),
            "issuer": safe_issuer,
            "algorithm": "SHA1",
            "digits": str(TOTP_DIGITS),
            "period": str(TOTP_PERIOD_SECONDS),
        }
    )
    return f"otpauth://totp/{label}?{params}"


def normalize_recovery_code(code: str) -> str:
    """Normalize user-entered recovery code by stripping whitespace/hyphens and uppercasing."""
    if not isinstance(code, str) or len(code) > MAX_RECOVERY_CODE_INPUT_LENGTH:
        return ""
    return "".join(ch for ch in code.strip().upper() if ch not in {" ", "\t", "\r", "\n", "-"})


def is_valid_recovery_code_format(normalized_code: str) -> bool:
    """Return True iff normalized_code matches exact recovery code length and alphabet."""
    return (
        len(normalized_code) == RECOVERY_CODE_LENGTH
        and all(ch in RECOVERY_CODE_ALPHABET_SET for ch in normalized_code)
    )


def _hash_recovery_code(normalized_code: str, salt: bytes) -> str:
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        normalized_code.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    return base64.b64encode(digest).decode("ascii")


def generate_recovery_codes(count: int = RECOVERY_CODE_COUNT) -> Tuple[List[str], List[RecoveryCodeRecord]]:
    """Generate single-use recovery codes and their salted PBKDF2-HMAC-SHA256 storage records."""
    plaintext_codes: List[str] = []
    records: List[RecoveryCodeRecord] = []
    for _ in range(count):
        raw = "".join(secrets.choice(RECOVERY_CODE_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH))
        formatted = f"{raw[:4]}-{raw[4:]}"
        salt = secrets.token_bytes(16)
        plaintext_codes.append(formatted)
        records.append(
            {
                "salt_b64": base64.b64encode(salt).decode("ascii"),
                "hash_b64": _hash_recovery_code(raw, salt),
                "used": False,
                "used_at": None,
            }
        )
    return plaintext_codes, records


def _cooldown_seconds_for_failures(failed_attempts: int) -> int:
    for threshold, duration in COOLDOWN_SCHEDULE:
        if failed_attempts >= threshold:
            return duration
    return 0


class TOTPManager:
    """
    Thread-safe and interprocess-safe TOTP MFA manager backed by an ACL-hardened state file.

    All TOTP step replay checks, recovery-code consumptions, and failure cooldown updates
    are performed atomically inside an exclusive interprocess file lock and persisted to disk
    before returning success.
    """

    def __init__(
        self,
        state_path: Path = TUNNEL_MFA_STATE_FILE,
        protector: Optional[SecretProtector] = None,
        skew_steps: int = TOTP_DEFAULT_SKEW_STEPS,
        now_fn: Optional[Callable[[], float]] = None,
    ) -> None:
        self._state_path = Path(os.path.abspath(state_path))
        self._lock_path = Path(f"{self._state_path}.lock")
        self._protector = protector if protector is not None else get_default_secret_protector()
        if skew_steps < 0 or skew_steps > 5:
            raise ValueError("skew_steps must be between 0 and 5.")
        self._skew_steps = skew_steps
        self._now_fn = now_fn or time.time
        self._thread_lock = threading.RLock()

    @property
    def state_path(self) -> Path:
        return self._state_path

    def _lock_context(self):
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        return interprocess_file_lock(self._lock_path, timeout=10.0)

    def _validate_state_path_unlocked(self) -> None:
        if _has_symlink_or_junction_ancestor(self._state_path):
            raise MFAStateError("MFA state file or ancestor directory must not be a symlink or junction.")

    def _state_file_exists_unlocked(self) -> bool:
        """
        Check whether the MFA state file exists using os.lstat().
        Only FileNotFoundError is treated as genuine absence; permission errors
        and other filesystem failures raise MFAStateError (fail closed).
        """
        self._validate_state_path_unlocked()
        try:
            os.lstat(self._state_path)
            return True
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise MFAStateError(f"Unable to access MFA state file: {exc}") from exc

    @staticmethod
    def _validate_optional_finite_timestamp(value: object, field_name: str) -> None:
        if value is None:
            return
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise MFAStateError(f"MFA state field '{field_name}' must be a finite timestamp or null.")
        try:
            numeric = float(value)
        except OverflowError as exc:
            raise MFAStateError(f"MFA state field '{field_name}' must be a finite timestamp or null.") from exc
        if not math.isfinite(numeric):
            raise MFAStateError(f"MFA state field '{field_name}' must be a finite timestamp or null.")

    def _read_and_validate_state_unlocked(self) -> Optional[Dict[str, Any]]:
        if not self._state_file_exists_unlocked():
            return None
        try:
            raw_text = read_secure_text_file(self._state_path)
        except WindowsSecurityError as exc:
            raise MFAStateError(f"MFA state file failed security validation: {exc}") from exc
        except UnicodeDecodeError as exc:
            raise MFAStateError("MFA state file contains invalid UTF-8.") from exc
        except OSError as exc:
            raise MFAStateError(f"Unable to read MFA state file: {exc}") from exc

        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise MFAStateError(f"MFA state file contains invalid JSON: {exc}") from exc

        if not isinstance(data, dict):
            raise MFAStateError("MFA state payload must be a JSON object.")
        if data.get("schema_version") != MFA_STATE_SCHEMA_VERSION:
            raise MFAStateError(
                f"Unsupported MFA state schema_version: {data.get('schema_version')!r}."
            )
        protector_type = data.get("protector_type")
        if protector_type != self._protector.protector_type:
            raise MFAStateError(
                f"MFA state protector_type '{protector_type}' does not match active protector "
                f"'{self._protector.protector_type}'."
            )

        for key in ("active_secret_enc", "pending_secret_enc"):
            val = data.get(key)
            if val is not None and not isinstance(val, str):
                raise MFAStateError(f"MFA state field '{key}' must be a string or null.")

        last_step = data.get("last_accepted_step")
        if last_step is not None and (isinstance(last_step, bool) or not isinstance(last_step, int) or last_step < -1):
            raise MFAStateError("MFA state field 'last_accepted_step' is invalid.")

        failed_attempts = data.get("failed_attempts", 0)
        if isinstance(failed_attempts, bool) or not isinstance(failed_attempts, int) or failed_attempts < 0:
            raise MFAStateError("MFA state field 'failed_attempts' is invalid.")

        cooldown_until = data.get("cooldown_until")
        self._validate_optional_finite_timestamp(cooldown_until, "cooldown_until")

        recovery_failed_attempts = data.get("recovery_failed_attempts", 0)
        if (
            isinstance(recovery_failed_attempts, bool)
            or not isinstance(recovery_failed_attempts, int)
            or recovery_failed_attempts < 0
        ):
            raise MFAStateError("MFA state field 'recovery_failed_attempts' is invalid.")

        recovery_cooldown_until = data.get("recovery_cooldown_until")
        self._validate_optional_finite_timestamp(recovery_cooldown_until, "recovery_cooldown_until")

        recovery_codes = data.get("recovery_codes", [])
        if not isinstance(recovery_codes, list):
            raise MFAStateError("MFA state field 'recovery_codes' must be a list.")
        for rec in recovery_codes:
            if not isinstance(rec, dict):
                raise MFAStateError("MFA state recovery code entry must be an object.")
            if not isinstance(rec.get("salt_b64"), str) or not isinstance(rec.get("hash_b64"), str):
                raise MFAStateError("MFA state recovery code entry is missing salt/hash.")
            if not isinstance(rec.get("used"), bool):
                raise MFAStateError("MFA state recovery code entry has invalid 'used' flag.")

        # Verify sealed active/pending secrets are decryptable (fail closed on DPAPI/key loss)
        if data.get("active_secret_enc") is not None:
            self._protector.unprotect(data["active_secret_enc"])
        if data.get("pending_secret_enc") is not None:
            self._protector.unprotect(data["pending_secret_enc"])

        return data

    def _persist_state_unlocked(self, payload: Dict[str, Any]) -> None:
        self._validate_state_path_unlocked()
        try:
            write_secure_json_file(self._state_path, payload)
        except WindowsSecurityError as exc:
            raise MFAStateError(f"Failed to persist MFA state securely: {exc}") from exc
        except OSError as exc:
            raise MFAStateError(f"Failed to write MFA state file: {exc}") from exc

    def _empty_state(self) -> Dict[str, Any]:
        return {
            "schema_version": MFA_STATE_SCHEMA_VERSION,
            "protector_type": self._protector.protector_type,
            "account_name": "operator",
            "issuer": "MWS Tunnel",
            "active_secret_enc": None,
            "pending_secret_enc": None,
            "last_accepted_step": -1,
            "failed_attempts": 0,
            "cooldown_until": None,
            "recovery_failed_attempts": 0,
            "recovery_cooldown_until": None,
            "recovery_codes": [],
        }

    @staticmethod
    def _audit(event: str, status: str = "success", error: Optional[str] = None, extra: Optional[Dict[str, Any]] = None) -> None:
        try:
            log_audit_event(
                event_type="tunnel_mfa",
                server="tunnel",
                tool=event,
                duration_ms=0.0,
                status=status,
                error=error,
                extra=extra,
            )
        except Exception:
            # Never fail an atomic state operation solely due to audit file rotation issues,
            # though audit logging is best-effort.
            pass

    def get_status(self) -> Dict[str, Any]:
        """
        Return current MFA enrollment and cooldown status.
        Raises MFAStateError if the state file exists and is corrupted or un-decryptable.
        """
        with self._thread_lock, self._lock_context():
            state = self._read_and_validate_state_unlocked()
            now = float(self._now_fn())
            if state is None:
                return {
                    "enrolled": False,
                    "pending_enrollment": False,
                    "protector_type": self._protector.protector_type,
                    "recovery_codes_remaining": 0,
                    "failed_attempts": 0,
                    "cooldown_remaining_seconds": 0.0,
                    "recovery_failed_attempts": 0,
                    "recovery_cooldown_remaining_seconds": 0.0,
                }
            cooldown_until = state.get("cooldown_until")
            cooldown_rem = max(0.0, float(cooldown_until) - now) if cooldown_until is not None else 0.0
            rec_cooldown_until = state.get("recovery_cooldown_until")
            rec_cooldown_rem = (
                max(0.0, float(rec_cooldown_until) - now) if rec_cooldown_until is not None else 0.0
            )
            remaining_codes = sum(1 for r in state.get("recovery_codes", []) if not r.get("used"))
            return {
                "enrolled": state.get("active_secret_enc") is not None,
                "pending_enrollment": state.get("pending_secret_enc") is not None,
                "protector_type": state.get("protector_type"),
                "account_name": state.get("account_name", "operator"),
                "issuer": state.get("issuer", "MWS Tunnel"),
                "recovery_codes_remaining": remaining_codes,
                "failed_attempts": int(state.get("failed_attempts", 0)),
                "cooldown_remaining_seconds": round(cooldown_rem, 2),
                "recovery_failed_attempts": int(state.get("recovery_failed_attempts", 0)),
                "recovery_cooldown_remaining_seconds": round(rec_cooldown_rem, 2),
            }

    def validate_policy_readiness(self, policy: Optional[str]) -> None:
        """
        Fail-closed readiness check for tunnel startup and OAuth authorization.
        - Corrupt/unusable state file ALWAYS raises MFAStateError (even under pin_or_totp).
        - Every non-pin_only policy requires an active enrolled credential.
        """
        norm_policy = normalize_mfa_policy(policy)
        status = self.get_status()
        if norm_policy in ENFORCING_MFA_POLICIES and not status["enrolled"]:
            raise MFAPolicyError(
                f"MFA policy '{norm_policy}' requires an enrolled TOTP credential, but none is active. "
                "Complete the guided TOTP enrollment before starting the tunnel."
            )

    def start_enrollment(
        self,
        account_name: str = "operator",
        issuer: str = "MWS Tunnel",
        allow_active_replacement: bool = False,
    ) -> Dict[str, Any]:
        """
        Begin TOTP enrollment by generating a pending secret (sealed with the platform protector).
        Works independently of current mfa_policy, but refuses to overwrite corrupted/unusable state.
        Does not disturb any active credential until confirm_enrollment() succeeds.
        """
        with self._thread_lock, self._lock_context():
            state = self._read_and_validate_state_unlocked()
            if state is None:
                state = self._empty_state()
            elif state.get("active_secret_enc") and not allow_active_replacement:
                raise MFAError(
                    "An active TOTP credential already exists; automatic enrollment will not replace it."
                )

            secret = generate_totp_secret()
            state["pending_secret_enc"] = self._protector.protect(secret)
            state["account_name"] = (account_name or "operator").strip() or "operator"
            state["issuer"] = (issuer or "MWS Tunnel").strip() or "MWS Tunnel"
            self._persist_state_unlocked(state)

            self._audit("mfa_enroll_started", status="success")
            return {
                "secret_b32": encode_base32_secret(secret),
                "provisioning_uri": build_provisioning_uri(
                    secret,
                    account_name=state["account_name"],
                    issuer=state["issuer"],
                ),
                "account_name": state["account_name"],
                "issuer": state["issuer"],
            }

    def confirm_enrollment(self, code: str, allow_active_replacement: bool = False) -> List[str]:
        """
        Verify a live TOTP code against the pending secret to activate MFA and mint recovery codes.
        Records the matched step atomically to prevent immediate replay.
        """
        cleaned = "".join((code or "").split())
        if len(cleaned) != TOTP_DIGITS or not cleaned.isdigit():
            raise MFAInvalidEnrollmentCodeError(f"TOTP code must be {TOTP_DIGITS} digits.")

        with self._thread_lock, self._lock_context():
            state = self._read_and_validate_state_unlocked()
            if state is None or not state.get("pending_secret_enc"):
                raise MFAError("No pending MFA enrollment found. Run start_enrollment() first.")
            if state.get("active_secret_enc") and not allow_active_replacement:
                raise MFAError(
                    "An active TOTP credential exists; this enrollment is not permitted to replace it."
                )

            pending_secret = self._protector.unprotect(state["pending_secret_enc"])
            current_step = int(self._now_fn()) // TOTP_PERIOD_SECONDS
            matched_step: Optional[int] = None
            for offset in range(-self._skew_steps, self._skew_steps + 1):
                candidate_step = current_step + offset
                if candidate_step < 0:
                    continue
                if secrets.compare_digest(cleaned, compute_totp(pending_secret, candidate_step)):
                    matched_step = candidate_step
                    break

            if matched_step is None:
                self._audit("mfa_enroll_failed", status="error", error="invalid_totp_code")
                raise MFAInvalidEnrollmentCodeError(
                    "Verification code is invalid. Enrollment was not activated."
                )

            plaintext_codes, code_records = generate_recovery_codes()
            state["active_secret_enc"] = state["pending_secret_enc"]
            state["pending_secret_enc"] = None
            state["last_accepted_step"] = matched_step
            state["failed_attempts"] = 0
            state["cooldown_until"] = None
            state["recovery_failed_attempts"] = 0
            state["recovery_cooldown_until"] = None
            state["recovery_codes"] = code_records
            self._persist_state_unlocked(state)

            self._audit("mfa_enrolled", status="success")
            return plaintext_codes

    def cancel_enrollment(self) -> None:
        """Discard a pending enrollment without changing an active credential."""
        with self._thread_lock, self._lock_context():
            state = self._read_and_validate_state_unlocked()
            if state is None or state.get("pending_secret_enc") is None:
                return
            state["pending_secret_enc"] = None
            self._persist_state_unlocked(state)
            self._audit("mfa_enroll_cancelled", status="success")

    def verify_totp(self, code: str) -> bool:
        """
        Verify a 6-digit TOTP code against the active enrolled secret with atomic replay protection
        and bounded progressive cooldown.
        """
        cleaned = "".join((code or "").split())
        with self._thread_lock, self._lock_context():
            state = self._read_and_validate_state_unlocked()
            if state is None or not state.get("active_secret_enc"):
                raise MFAPolicyError("No active TOTP credential is enrolled.")

            now = float(self._now_fn())
            cooldown_until = state.get("cooldown_until")
            if cooldown_until is not None and now < float(cooldown_until):
                retry_after = float(cooldown_until) - now
                self._audit("mfa_verify_blocked_cooldown", status="error")
                raise MFACooldownError(retry_after)

            if len(cleaned) != TOTP_DIGITS or not cleaned.isdigit():
                self._record_failed_attempt_unlocked(state, now, reason="malformed_code")
                return False

            secret = self._protector.unprotect(state["active_secret_enc"])
            last_step = int(state.get("last_accepted_step", -1))
            current_step = int(now) // TOTP_PERIOD_SECONDS

            matched_step: Optional[int] = None
            for offset in range(-self._skew_steps, self._skew_steps + 1):
                candidate_step = current_step + offset
                if candidate_step < 0:
                    continue
                if secrets.compare_digest(cleaned, compute_totp(secret, candidate_step)):
                    matched_step = candidate_step
                    break

            if matched_step is None:
                self._record_failed_attempt_unlocked(state, now, reason="invalid_code")
                return False

            # Atomic replay protection: reject any step <= last_accepted_step
            if matched_step <= last_step:
                self._audit("mfa_verify_replay_rejected", status="error")
                return False

            # Persist updated last_accepted_step BEFORE returning success
            state["last_accepted_step"] = matched_step
            state["failed_attempts"] = 0
            state["cooldown_until"] = None
            self._persist_state_unlocked(state)
            self._audit("mfa_verify_success", status="success")
            return True

    def _record_failed_attempt_unlocked(self, state: Dict[str, Any], now: float, reason: str) -> None:
        failures = int(state.get("failed_attempts", 0)) + 1
        state["failed_attempts"] = failures
        cooldown_sec = _cooldown_seconds_for_failures(failures)
        if cooldown_sec > 0:
            state["cooldown_until"] = now + cooldown_sec
        self._persist_state_unlocked(state)
        self._audit(
            "mfa_verify_failed",
            status="error",
            error=reason,
            extra={"failed_attempts": failures, "cooldown_seconds": cooldown_sec},
        )

    def _record_recovery_failed_attempt_unlocked(self, state: Dict[str, Any], now: float, reason: str) -> None:
        failures = int(state.get("recovery_failed_attempts", 0)) + 1
        state["recovery_failed_attempts"] = failures
        cooldown_sec = _cooldown_seconds_for_failures(failures)
        if cooldown_sec > 0:
            state["recovery_cooldown_until"] = now + cooldown_sec
        self._persist_state_unlocked(state)
        self._audit(
            "mfa_recovery_failed",
            status="error",
            error=reason,
            extra={"recovery_failed_attempts": failures, "cooldown_seconds": cooldown_sec},
        )

    def verify_recovery_code(self, code: str) -> bool:
        """
        Atomically verify and consume a single-use recovery code under the interprocess lock.
        Validates input length and alphabet before PBKDF2, enforces a separate bounded
        recovery cooldown (independent of TOTP cooldown), and clears both cooldowns on success.
        """
        with self._thread_lock, self._lock_context():
            state = self._read_and_validate_state_unlocked()
            if state is None or not state.get("active_secret_enc"):
                raise MFAPolicyError("No active TOTP credential is enrolled.")

            now = float(self._now_fn())
            rec_cooldown_until = state.get("recovery_cooldown_until")
            if rec_cooldown_until is not None and now < float(rec_cooldown_until):
                retry_after = float(rec_cooldown_until) - now
                self._audit("mfa_recovery_blocked_cooldown", status="error")
                raise MFACooldownError(
                    retry_after,
                    message=f"Too many failed recovery code attempts. Retry in {round(retry_after)}s.",
                )

            if not isinstance(code, str) or len(code) > MAX_RECOVERY_CODE_INPUT_LENGTH:
                self._record_recovery_failed_attempt_unlocked(state, now, reason="oversized_or_invalid_type")
                return False

            normalized = normalize_recovery_code(code)
            if not is_valid_recovery_code_format(normalized):
                self._record_recovery_failed_attempt_unlocked(state, now, reason="malformed_recovery_code")
                return False

            matched_record: Optional[RecoveryCodeRecord] = None
            for rec in state.get("recovery_codes", []):
                if rec.get("used"):
                    continue
                try:
                    salt = base64.b64decode(rec["salt_b64"].encode("ascii"), validate=True)
                except Exception as exc:
                    raise MFAStateError("MFA recovery code salt is malformed.") from exc
                candidate_hash = _hash_recovery_code(normalized, salt)
                if secrets.compare_digest(candidate_hash, rec["hash_b64"]):
                    matched_record = rec
                    break

            if matched_record is None:
                self._record_recovery_failed_attempt_unlocked(state, now, reason="invalid_recovery_code")
                return False

            matched_record["used"] = True
            matched_record["used_at"] = round(now, 3)
            state["failed_attempts"] = 0
            state["cooldown_until"] = None
            state["recovery_failed_attempts"] = 0
            state["recovery_cooldown_until"] = None
            self._persist_state_unlocked(state)

            remaining = sum(1 for r in state.get("recovery_codes", []) if not r.get("used"))
            self._audit("mfa_recovery_used", status="success", extra={"remaining": remaining})
            return True

    def regenerate_recovery_codes(self, totp_code: str) -> List[str]:
        """
        Verify an active TOTP code (with atomic replay protection) and atomically replace
        all prior recovery codes with a fresh set.
        """
        cleaned = "".join((totp_code or "").split())
        with self._thread_lock, self._lock_context():
            state = self._read_and_validate_state_unlocked()
            if state is None or not state.get("active_secret_enc"):
                raise MFAPolicyError("No active TOTP credential is enrolled.")

            now = float(self._now_fn())
            cooldown_until = state.get("cooldown_until")
            if cooldown_until is not None and now < float(cooldown_until):
                raise MFACooldownError(float(cooldown_until) - now)

            if len(cleaned) != TOTP_DIGITS or not cleaned.isdigit():
                self._record_failed_attempt_unlocked(state, now, reason="malformed_code")
                raise MFAError("Invalid TOTP code.")

            secret = self._protector.unprotect(state["active_secret_enc"])
            last_step = int(state.get("last_accepted_step", -1))
            current_step = int(now) // TOTP_PERIOD_SECONDS
            matched_step: Optional[int] = None
            for offset in range(-self._skew_steps, self._skew_steps + 1):
                candidate_step = current_step + offset
                if candidate_step >= 0 and secrets.compare_digest(cleaned, compute_totp(secret, candidate_step)):
                    matched_step = candidate_step
                    break

            if matched_step is None or matched_step <= last_step:
                self._record_failed_attempt_unlocked(state, now, reason="invalid_or_replayed_code")
                raise MFAError("Invalid or already-used TOTP code.")

            plaintext_codes, code_records = generate_recovery_codes()
            state["last_accepted_step"] = matched_step
            state["failed_attempts"] = 0
            state["cooldown_until"] = None
            state["recovery_failed_attempts"] = 0
            state["recovery_cooldown_until"] = None
            state["recovery_codes"] = code_records
            self._persist_state_unlocked(state)
            self._audit("mfa_codes_regenerated", status="success")
            return plaintext_codes

    def reset(self, reason: str = "operator_reset") -> bool:
        """
        Explicitly remove/invalidate MFA state (including corrupted or DPAPI-unusable state).
        Returns True if a state file existed and was removed, False if none existed.
        Does NOT modify tunnel.mfa_policy in config.json.
        """
        normalized_reason = (reason or "").strip().lower()
        if normalized_reason not in ALLOWED_RESET_REASONS:
            raise ValueError(
                f"Unsupported MFA reset reason '{reason}'. "
                f"Expected one of: {', '.join(sorted(ALLOWED_RESET_REASONS))}."
            )
        with self._thread_lock, self._lock_context():
            existed = self._state_file_exists_unlocked()
            if existed:
                try:
                    self._state_path.unlink()
                except OSError as exc:
                    raise MFAStateError(f"Failed to remove MFA state file during reset: {exc}") from exc
            self._audit("mfa_reset", status="success", extra={"reason": normalized_reason})
            return existed
