"""
Unit and concurrency tests for Phase 7 Stage 1 isolated TOTP MFA engine (mfa.py).
"""

import json
import multiprocessing
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from mcp_win_stdio.core.tunnel_auth import mfa as mfa_mod
from mcp_win_stdio.core.tunnel_auth.mfa import (
    MFA_POLICY_PIN_AND_TOTP,
    MFA_POLICY_PIN_ONLY,
    MFA_POLICY_PIN_OR_TOTP,
    MFA_POLICY_TOTP_REQUIRED,
    TOTP_PERIOD_SECONDS,
    DPAPISecretProtector,
    MFACooldownError,
    MFAError,
    MFAPlatformUnsupportedError,
    MFAPolicyError,
    MFAStateError,
    TOTPManager,
    build_provisioning_uri,
    compute_totp,
    decode_base32_secret,
    encode_base32_secret,
    get_default_secret_protector,
)


class _TestSecretProtector:
    """Deterministic test protector for isolated cross-platform unit tests."""

    protector_type = "test-xor"

    def protect(self, plaintext: bytes) -> str:
        masked = bytes(b ^ 0x5A for b in plaintext)
        return masked.hex()

    def unprotect(self, encoded: str) -> bytes:
        try:
            raw = bytes.fromhex(encoded)
        except ValueError as exc:
            raise MFAStateError("corrupt test secret") from exc
        return bytes(b ^ 0x5A for b in raw)


class _BrokenUnprotectProtector(_TestSecretProtector):
    def unprotect(self, encoded: str) -> bytes:
        raise MFAStateError("Simulated DPAPI / key decryption failure")


class _FakeClock:
    def __init__(self, initial: float = 1_700_000_010.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_rfc6238_sha1_test_vectors():
    """Verify RFC 6238 Appendix B SHA-1 vectors (truncated to 6 digits)."""
    secret = b"12345678901234567890"
    vectors = [
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
    ]
    for ts, expected_6 in vectors:
        step = ts // TOTP_PERIOD_SECONDS
        assert compute_totp(secret, step, digits=6) == expected_6


def test_base32_and_provisioning_uri():
    secret = b"\x01\x23\x45\x67\x89\xab\xcd\xef\x10\x32\x54\x76\x98\xba\xdc\xfe\x11\x22\x33\x44"
    b32 = encode_base32_secret(secret)
    assert decode_base32_secret(b32) == secret
    uri = build_provisioning_uri(secret, account_name="alice@example.com", issuer="MWS Auth")
    assert uri.startswith("otpauth://totp/MWS%20Auth:alice@example.com?")
    assert f"secret={b32}" in uri
    assert "issuer=MWS+Auth" in uri
    assert "digits=6" in uri
    assert "period=30" in uri


def test_dpapi_secret_protector_roundtrip_and_tamper():
    if os.name != "nt":
        pytest.skip("DPAPI test requires Windows")
    protector = DPAPISecretProtector()
    secret = b"super-secret-totp-key-bytes"
    sealed = protector.protect(secret)
    assert isinstance(sealed, str)
    assert "super-secret" not in sealed
    assert protector.unprotect(sealed) == secret

    # Tampered ciphertext must fail closed
    tampered = ("A" if sealed[0] != "A" else "B") + sealed[1:]
    with pytest.raises(MFAStateError):
        protector.unprotect(tampered)


def test_non_windows_default_protector_fails_closed(monkeypatch):
    monkeypatch.setattr("mcp_win_stdio.core.tunnel_auth.mfa.os.name", "posix")
    with pytest.raises(MFAPlatformUnsupportedError):
        get_default_secret_protector()


def test_enrollment_works_before_enforcement_and_preserves_policy(tmp_path):
    clock = _FakeClock()
    state_file = tmp_path / "tunnel_mfa_state.json"
    mgr = TOTPManager(state_path=state_file, protector=_TestSecretProtector(), now_fn=clock)

    # Only pin_only can start before enrollment.
    mgr.validate_policy_readiness(MFA_POLICY_PIN_ONLY)
    with pytest.raises(MFAPolicyError):
        mgr.validate_policy_readiness(MFA_POLICY_PIN_OR_TOTP)
    with pytest.raises(MFAPolicyError):
        mgr.validate_policy_readiness(MFA_POLICY_TOTP_REQUIRED)
    with pytest.raises(MFAPolicyError):
        mgr.validate_policy_readiness(MFA_POLICY_PIN_AND_TOTP)

    # Enrollment succeeds even when enforcement is not yet satisfied
    enroll_info = mgr.start_enrollment(account_name="owner", issuer="auth.example.com")
    assert mgr.get_status()["pending_enrollment"] is True
    assert mgr.get_status()["enrolled"] is False

    # Wrong code does not activate
    with pytest.raises(MFAError, match="Verification code is invalid"):
        mgr.confirm_enrollment("000000")
    assert mgr.get_status()["enrolled"] is False

    # Valid code activates and mints 10 recovery codes
    secret = decode_base32_secret(enroll_info["secret_b32"])
    step = int(clock()) // TOTP_PERIOD_SECONDS
    codes = mgr.confirm_enrollment(compute_totp(secret, step))
    assert len(codes) == 10
    assert all("-" in c and len(c) == 9 for c in codes)

    status = mgr.get_status()
    assert status["enrolled"] is True
    assert status["pending_enrollment"] is False
    assert status["recovery_codes_remaining"] == 10

    # Now enforcing policies pass readiness
    mgr.validate_policy_readiness(MFA_POLICY_PIN_OR_TOTP)
    mgr.validate_policy_readiness(MFA_POLICY_TOTP_REQUIRED)
    mgr.validate_policy_readiness(MFA_POLICY_PIN_AND_TOTP)

    # Verify secrets and recovery codes are never stored in plaintext
    raw_disk = state_file.read_text(encoding="utf-8")
    assert enroll_info["secret_b32"] not in raw_disk
    for c in codes:
        assert c not in raw_disk
        assert c.replace("-", "") not in raw_disk


def test_cancel_enrollment_discards_only_pending_credential(tmp_path):
    clock = _FakeClock()
    mgr = TOTPManager(
        state_path=tmp_path / "tunnel_mfa_state.json",
        protector=_TestSecretProtector(),
        now_fn=clock,
    )
    pending = mgr.start_enrollment()

    mgr.cancel_enrollment()

    status = mgr.get_status()
    assert status["pending_enrollment"] is False
    assert status["enrolled"] is False
    assert pending["secret_b32"]


def test_automatic_enrollment_cannot_replace_active_credential(tmp_path):
    clock = _FakeClock()
    mgr = TOTPManager(
        state_path=tmp_path / "tunnel_mfa_state.json",
        protector=_TestSecretProtector(),
        now_fn=clock,
    )
    original = mgr.start_enrollment(account_name="original")
    original_secret = decode_base32_secret(original["secret_b32"])
    original_code = compute_totp(original_secret, int(clock()) // TOTP_PERIOD_SECONDS)
    mgr.confirm_enrollment(original_code)

    with pytest.raises(MFAError, match="will not replace"):
        mgr.start_enrollment(account_name="replacement")

    replacement = mgr.start_enrollment(
        account_name="replacement",
        allow_active_replacement=True,
    )
    with pytest.raises(MFAError, match="not permitted to replace"):
        mgr.confirm_enrollment(
            compute_totp(
                decode_base32_secret(replacement["secret_b32"]),
                int(clock()) // TOTP_PERIOD_SECONDS,
            )
        )

    replacement_codes = mgr.confirm_enrollment(
        compute_totp(
            decode_base32_secret(replacement["secret_b32"]),
            int(clock()) // TOTP_PERIOD_SECONDS,
        ),
        allow_active_replacement=True,
    )
    assert mgr.get_status()["account_name"] == "replacement"
    assert mgr.get_status()["recovery_codes_remaining"] == len(replacement_codes)


def test_totp_skew_and_atomic_replay_protection(tmp_path):
    clock = _FakeClock(1_700_000_010.0)
    state_file = tmp_path / "tunnel_mfa_state.json"
    mgr = TOTPManager(state_path=state_file, protector=_TestSecretProtector(), skew_steps=1, now_fn=clock)

    info = mgr.start_enrollment()
    secret = decode_base32_secret(info["secret_b32"])
    enroll_step = int(clock()) // TOTP_PERIOD_SECONDS
    mgr.confirm_enrollment(compute_totp(secret, enroll_step))

    # Same step as enrollment must be rejected as replay
    assert mgr.verify_totp(compute_totp(secret, enroll_step)) is False

    # Advance 1 step: T-1 (enroll_step) still rejected, T accepted, then T replayed rejected
    clock.advance(TOTP_PERIOD_SECONDS)
    cur_step = int(clock()) // TOTP_PERIOD_SECONDS
    assert mgr.verify_totp(compute_totp(secret, cur_step - 1)) is False
    assert mgr.verify_totp(compute_totp(secret, cur_step)) is True
    assert mgr.verify_totp(compute_totp(secret, cur_step)) is False

    # Skew +1 accepted, then moving to that step rejects replay
    assert mgr.verify_totp(compute_totp(secret, cur_step + 1)) is True
    clock.advance(TOTP_PERIOD_SECONDS)
    assert mgr.verify_totp(compute_totp(secret, cur_step + 1)) is False

    # Outside skew (+2 steps) rejected
    assert mgr.verify_totp(compute_totp(secret, cur_step + 3)) is False


def test_recovery_code_single_use_and_regeneration(tmp_path):
    clock = _FakeClock()
    state_file = tmp_path / "tunnel_mfa_state.json"
    mgr = TOTPManager(state_path=state_file, protector=_TestSecretProtector(), now_fn=clock)

    info = mgr.start_enrollment()
    secret = decode_base32_secret(info["secret_b32"])
    codes = mgr.confirm_enrollment(compute_totp(secret, int(clock()) // TOTP_PERIOD_SECONDS))

    # First use (even lowercase without hyphen) succeeds
    assert mgr.verify_recovery_code(codes[0].replace("-", "").lower()) is True
    assert mgr.get_status()["recovery_codes_remaining"] == 9
    # Replay of same recovery code fails
    assert mgr.verify_recovery_code(codes[0]) is False

    # Regenerate requires fresh valid TOTP
    clock.advance(TOTP_PERIOD_SECONDS)
    new_codes = mgr.regenerate_recovery_codes(compute_totp(secret, int(clock()) // TOTP_PERIOD_SECONDS))
    assert len(new_codes) == 10
    assert mgr.get_status()["recovery_codes_remaining"] == 10
    # Old unused code is now invalid
    assert mgr.verify_recovery_code(codes[1]) is False
    # New code works
    assert mgr.verify_recovery_code(new_codes[0]) is True
    assert mgr.get_status()["recovery_codes_remaining"] == 9


def test_progressive_cooldown_and_recovery_bypass(tmp_path):
    clock = _FakeClock()
    state_file = tmp_path / "tunnel_mfa_state.json"
    mgr = TOTPManager(state_path=state_file, protector=_TestSecretProtector(), now_fn=clock)

    info = mgr.start_enrollment()
    secret = decode_base32_secret(info["secret_b32"])
    codes = mgr.confirm_enrollment(compute_totp(secret, int(clock()) // TOTP_PERIOD_SECONDS))

    clock.advance(TOTP_PERIOD_SECONDS)
    for _ in range(5):
        assert mgr.verify_totp("999999") is False

    # 6th attempt blocked by 30s cooldown
    with pytest.raises(MFACooldownError) as exc_info:
        mgr.verify_totp(compute_totp(secret, int(clock()) // TOTP_PERIOD_SECONDS))
    assert exc_info.value.retry_after_seconds > 0

    # Recovery code still works during cooldown and clears cooldown
    assert mgr.verify_recovery_code(codes[0]) is True
    assert mgr.get_status()["failed_attempts"] == 0
    assert mgr.get_status()["cooldown_remaining_seconds"] == 0.0

    # After advancing 1 step, valid TOTP works again
    clock.advance(TOTP_PERIOD_SECONDS)
    assert mgr.verify_totp(compute_totp(secret, int(clock()) // TOTP_PERIOD_SECONDS)) is True


def test_corrupt_and_unusable_state_fails_closed_and_explicit_reset(tmp_path):
    clock = _FakeClock()
    state_file = tmp_path / "tunnel_mfa_state.json"
    mgr = TOTPManager(state_path=state_file, protector=_TestSecretProtector(), now_fn=clock)

    info = mgr.start_enrollment()
    secret = decode_base32_secret(info["secret_b32"])
    mgr.confirm_enrollment(compute_totp(secret, int(clock()) // TOTP_PERIOD_SECONDS))

    # Case 1: DPAPI / key decryption failure fails closed
    broken_mgr = TOTPManager(state_path=state_file, protector=_BrokenUnprotectProtector(), now_fn=clock)
    with pytest.raises(MFAStateError):
        broken_mgr.get_status()
    with pytest.raises(MFAStateError):
        broken_mgr.validate_policy_readiness(MFA_POLICY_PIN_OR_TOTP)
    with pytest.raises(MFAStateError):
        broken_mgr.start_enrollment()

    # Case 2: Corrupt JSON fails closed and enroll refuses silent overwrite
    state_file.write_text("{not-valid-json", encoding="utf-8")
    with pytest.raises(MFAStateError):
        mgr.get_status()
    with pytest.raises(MFAStateError):
        mgr.validate_policy_readiness(MFA_POLICY_PIN_OR_TOTP)
    with pytest.raises(MFAStateError):
        mgr.start_enrollment()
    with pytest.raises(MFAStateError):
        mgr.verify_totp("123456")

    # Case 3: Schema mismatch fails closed
    state_file.write_text(json.dumps({"schema_version": 999}), encoding="utf-8")
    with pytest.raises(MFAStateError):
        mgr.get_status()

    # Explicit reset clears corrupt state, but enforcing policy stays fail-closed until re-enrolled
    assert mgr.reset(reason="corrupt_state") is True
    assert not state_file.exists()
    assert mgr.get_status()["enrolled"] is False
    with pytest.raises(MFAPolicyError):
        mgr.validate_policy_readiness(MFA_POLICY_TOTP_REQUIRED)


def test_concurrent_totp_and_recovery_code_replay_protection(tmp_path):
    clock = _FakeClock()
    state_file = tmp_path / "tunnel_mfa_state.json"
    mgr = TOTPManager(state_path=state_file, protector=_TestSecretProtector(), now_fn=clock)

    info = mgr.start_enrollment()
    secret = decode_base32_secret(info["secret_b32"])
    codes = mgr.confirm_enrollment(compute_totp(secret, int(clock()) // TOTP_PERIOD_SECONDS))

    clock.advance(TOTP_PERIOD_SECONDS)
    valid_totp = compute_totp(secret, int(clock()) // TOTP_PERIOD_SECONDS)

    # 8 concurrent threads race to use the same TOTP code -> strictly 1 succeeds
    with ThreadPoolExecutor(max_workers=8) as pool:
        totp_results = list(pool.map(lambda _: mgr.verify_totp(valid_totp), range(8)))
    assert totp_results.count(True) == 1
    assert totp_results.count(False) == 7

    # 5 concurrent threads race to consume the same recovery code -> strictly 1 succeeds
    with ThreadPoolExecutor(max_workers=5) as pool:
        rec_results = list(pool.map(lambda _: mgr.verify_recovery_code(codes[0]), range(5)))
    assert rec_results.count(True) == 1
    assert rec_results.count(False) == 4
    assert mgr.get_status()["recovery_codes_remaining"] == 9


def test_inaccessible_state_and_symlink_fail_closed(tmp_path, monkeypatch):
    clock = _FakeClock()
    state_file = tmp_path / "tunnel_mfa_state.json"
    mgr = TOTPManager(state_path=state_file, protector=_TestSecretProtector(), now_fn=clock)

    # Genuine missing file
    assert mgr.get_status()["enrolled"] is False
    with pytest.raises(MFAPolicyError):
        mgr.validate_policy_readiness(MFA_POLICY_PIN_OR_TOTP)
    assert mgr.reset(reason="operator_reset") is False

    # Enroll so a real state file exists
    info = mgr.start_enrollment()
    secret = decode_base32_secret(info["secret_b32"])
    mgr.confirm_enrollment(compute_totp(secret, int(clock()) // TOTP_PERIOD_SECONDS))

    # Simulate inaccessible state file (e.g. PermissionError hidden by Path.exists() in Python 3.14)
    real_lstat = os.lstat

    def _deny_state_lstat(path, *args, **kwargs):
        if Path(os.path.abspath(path)) == state_file:
            raise PermissionError(13, "Access is denied")
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr("mcp_win_stdio.core.tunnel_auth.mfa.os.lstat", _deny_state_lstat)

    # Every operation must fail closed with MFAStateError (never fall back to unenrolled)
    with pytest.raises(MFAStateError, match="Unable to access MFA state file"):
        mgr.get_status()
    with pytest.raises(MFAStateError):
        mgr.validate_policy_readiness(MFA_POLICY_PIN_OR_TOTP)
    with pytest.raises(MFAStateError):
        mgr.start_enrollment()
    with pytest.raises(MFAStateError):
        mgr.verify_totp("123456")
    with pytest.raises(MFAStateError):
        mgr.verify_recovery_code("2345-6789")
    with pytest.raises(MFAStateError):
        mgr.reset(reason="operator_reset")

    monkeypatch.undo()

    # Symlink / junction rejection on state path or ancestor
    monkeypatch.setattr(
        "mcp_win_stdio.core.tunnel_auth.mfa._is_symlink_or_junction",
        lambda p: Path(os.path.abspath(p)) == state_file,
    )
    with pytest.raises(MFAStateError, match="symlink or junction"):
        mgr.get_status()
    with pytest.raises(MFAStateError, match="symlink or junction"):
        mgr.validate_policy_readiness(MFA_POLICY_PIN_OR_TOTP)
    with pytest.raises(MFAStateError, match="symlink or junction"):
        mgr.reset(reason="operator_reset")


def test_recovery_code_input_validation_and_bounded_throttling(tmp_path, monkeypatch):
    clock = _FakeClock()
    state_file = tmp_path / "tunnel_mfa_state.json"
    mgr = TOTPManager(state_path=state_file, protector=_TestSecretProtector(), now_fn=clock)

    info = mgr.start_enrollment()
    secret = decode_base32_secret(info["secret_b32"])
    codes = mgr.confirm_enrollment(compute_totp(secret, int(clock()) // TOTP_PERIOD_SECONDS))

    # Count PBKDF2 invocations to verify malformed/oversized inputs never trigger hashing
    hash_calls = 0
    real_hash = mfa_mod._hash_recovery_code

    def _counting_hash(norm_code: str, salt: bytes) -> str:
        nonlocal hash_calls
        hash_calls += 1
        return real_hash(norm_code, salt)

    monkeypatch.setattr(mfa_mod, "_hash_recovery_code", _counting_hash)

    # 1. Oversized, wrong-length, and non-alphabet inputs must fail without PBKDF2
    assert mgr.verify_recovery_code("A" * 10_000) is False
    assert mgr.verify_recovery_code("2345") is False
    assert mgr.verify_recovery_code("01OI-2345") is False  # 0, 1, O, I excluded from alphabet
    assert mgr.verify_recovery_code("2345!@#$") is False
    assert hash_calls == 0

    # 2. One valid-format wrong code (5th total failure) triggers 30s recovery cooldown
    assert mgr.verify_recovery_code("2345-6789") is False
    assert hash_calls > 0
    assert mgr.get_status()["recovery_failed_attempts"] == 5

    calls_before_cooldown = hash_calls
    with pytest.raises(MFACooldownError) as exc_info:
        mgr.verify_recovery_code(codes[0])
    assert exc_info.value.retry_after_seconds > 0
    assert hash_calls == calls_before_cooldown  # Blocked before PBKDF2

    # 3. After cooldown expires, valid recovery code succeeds (no permanent lockout)
    clock.advance(31)
    assert mgr.verify_recovery_code(codes[0]) is True
    assert mgr.get_status()["recovery_failed_attempts"] == 0
    assert mgr.get_status()["recovery_cooldown_remaining_seconds"] == 0.0
    assert mgr.get_status()["recovery_codes_remaining"] == 9


def test_reset_audit_reason_validation_and_secret_redaction(tmp_path, monkeypatch):
    clock = _FakeClock()
    state_file = tmp_path / "tunnel_mfa_state.json"
    mgr = TOTPManager(state_path=state_file, protector=_TestSecretProtector(), now_fn=clock)

    info = mgr.start_enrollment()
    secret = decode_base32_secret(info["secret_b32"])
    codes = mgr.confirm_enrollment(compute_totp(secret, int(clock()) // TOTP_PERIOD_SECONDS))

    audit_events = []
    monkeypatch.setattr(
        mfa_mod,
        "log_audit_event",
        lambda **kwargs: audit_events.append(kwargs),
    )

    # Unknown reason must be rejected without deleting state
    with pytest.raises(ValueError, match="Unsupported MFA reset reason"):
        mgr.reset(reason="arbitrary_untrusted_reason")
    assert state_file.exists()
    assert audit_events == []

    # Allowed reasons succeed and emit clean audit metadata with no secret material
    for allowed_reason in ("operator_reset", "corrupt_state", "dpapi_unreadable"):
        state_file.write_text("{}", encoding="utf-8")
        assert mgr.reset(reason=allowed_reason) is True
        assert not state_file.exists()

    assert [e["tool"] for e in audit_events] == ["mfa_reset", "mfa_reset", "mfa_reset"]
    assert [e["extra"] for e in audit_events] == [
        {"reason": "operator_reset"},
        {"reason": "corrupt_state"},
        {"reason": "dpapi_unreadable"},
    ]
    serialized = json.dumps(audit_events)
    assert info["secret_b32"] not in serialized
    for c in codes:
        assert c not in serialized
        assert c.replace("-", "") not in serialized


def _mp_totp_worker(state_path_str: str, totp_code: str, fixed_now: float, barrier, queue) -> None:
    mgr = TOTPManager(
        state_path=Path(state_path_str),
        protector=_TestSecretProtector(),
        now_fn=lambda: fixed_now,
    )
    barrier.wait(timeout=10)
    queue.put(mgr.verify_totp(totp_code))


def _mp_recovery_worker(state_path_str: str, recovery_code: str, fixed_now: float, barrier, queue) -> None:
    mgr = TOTPManager(
        state_path=Path(state_path_str),
        protector=_TestSecretProtector(),
        now_fn=lambda: fixed_now,
    )
    barrier.wait(timeout=10)
    queue.put(mgr.verify_recovery_code(recovery_code))


def test_multiprocess_totp_and_recovery_code_replay_protection(tmp_path):
    clock = _FakeClock(1_700_000_010.0)
    state_file = tmp_path / "tunnel_mfa_state.json"
    mgr = TOTPManager(state_path=state_file, protector=_TestSecretProtector(), now_fn=clock)

    info = mgr.start_enrollment()
    secret = decode_base32_secret(info["secret_b32"])
    codes = mgr.confirm_enrollment(compute_totp(secret, int(clock()) // TOTP_PERIOD_SECONDS))

    clock.advance(TOTP_PERIOD_SECONDS)
    fixed_now = clock()
    valid_totp = compute_totp(secret, int(fixed_now) // TOTP_PERIOD_SECONDS)

    ctx = multiprocessing.get_context("spawn")
    ctx.set_executable(sys.executable)
    num_workers = 4

    # 4 separate OS processes race on the same TOTP step -> strictly 1 succeeds
    totp_barrier = ctx.Barrier(num_workers)
    totp_queue = ctx.Queue()
    totp_procs = [
        ctx.Process(
            target=_mp_totp_worker,
            args=(str(state_file), valid_totp, fixed_now, totp_barrier, totp_queue),
        )
        for _ in range(num_workers)
    ]
    for p in totp_procs:
        p.start()
    for p in totp_procs:
        p.join(timeout=15)
        assert p.exitcode == 0
    totp_results = [totp_queue.get(timeout=5) for _ in range(num_workers)]
    assert totp_results.count(True) == 1
    assert totp_results.count(False) == num_workers - 1

    # 4 separate OS processes race on the same recovery code -> strictly 1 succeeds
    rec_barrier = ctx.Barrier(num_workers)
    rec_queue = ctx.Queue()
    rec_procs = [
        ctx.Process(
            target=_mp_recovery_worker,
            args=(str(state_file), codes[0], fixed_now, rec_barrier, rec_queue),
        )
        for _ in range(num_workers)
    ]
    for p in rec_procs:
        p.start()
    for p in rec_procs:
        p.join(timeout=15)
        assert p.exitcode == 0
    rec_results = [rec_queue.get(timeout=5) for _ in range(num_workers)]
    assert rec_results.count(True) == 1
    assert rec_results.count(False) == num_workers - 1
    assert mgr.get_status()["recovery_codes_remaining"] == 9


def test_invalid_utf8_state_file_fails_closed(tmp_path):
    clock = _FakeClock()
    state_file = tmp_path / "tunnel_mfa_state.json"
    mgr = TOTPManager(state_path=state_file, protector=_TestSecretProtector(), now_fn=clock)

    # Create an ACL-hardened state file first, then overwrite its contents with invalid UTF-8 bytes
    mgr.start_enrollment()
    state_file.write_bytes(b"\xff\xfe\xfd\x80")

    with pytest.raises(MFAStateError, match="invalid UTF-8") as exc_info:
        mgr.get_status()
    assert isinstance(exc_info.value.__cause__, UnicodeDecodeError)

    with pytest.raises(MFAStateError, match="invalid UTF-8"):
        mgr.validate_policy_readiness(MFA_POLICY_PIN_OR_TOTP)
    with pytest.raises(MFAStateError):
        mgr.start_enrollment()
    with pytest.raises(MFAStateError):
        mgr.verify_totp("123456")


@pytest.mark.parametrize("field_name", ["cooldown_until", "recovery_cooldown_until"])
@pytest.mark.parametrize(
    "raw_value,should_succeed",
    [
        (float("nan"), False),
        (float("inf"), False),
        (float("-inf"), False),
        (True, False),
        (10**400, False),
        (1_700_000_050.0, True),
    ],
)
def test_cooldown_timestamp_finite_validation(tmp_path, field_name, raw_value, should_succeed):
    clock = _FakeClock(1_700_000_010.0)
    state_file = tmp_path / "tunnel_mfa_state.json"
    mgr = TOTPManager(state_path=state_file, protector=_TestSecretProtector(), now_fn=clock)

    info = mgr.start_enrollment()
    secret = decode_base32_secret(info["secret_b32"])
    mgr.confirm_enrollment(compute_totp(secret, int(clock()) // TOTP_PERIOD_SECONDS))

    payload = json.loads(state_file.read_text(encoding="utf-8"))
    payload[field_name] = raw_value
    # json.dumps allows NaN/Infinity by default, matching Python's json.loads() permissive default
    state_file.write_text(json.dumps(payload), encoding="utf-8")

    if should_succeed:
        status = mgr.get_status()
        assert status["enrolled"] is True
        if field_name == "cooldown_until":
            assert status["cooldown_remaining_seconds"] == 40.0
        else:
            assert status["recovery_cooldown_remaining_seconds"] == 40.0
    else:
        with pytest.raises(MFAStateError, match=field_name):
            mgr.get_status()
        with pytest.raises(MFAStateError, match=field_name):
            mgr.validate_policy_readiness(MFA_POLICY_PIN_OR_TOTP)
