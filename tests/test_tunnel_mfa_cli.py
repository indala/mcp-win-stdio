"""Stage 3 tests for tunnel MFA configuration, startup readiness, and CLI commands."""

from __future__ import annotations

import base64
import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict
from unittest.mock import MagicMock, patch

import pytest

from mcp_win_stdio import cli
from mcp_win_stdio.core.config import DEFAULT_SYSTEM_CONFIG
from mcp_win_stdio.core.tunnel_auth.mfa import (
    MFA_POLICY_PIN_AND_TOTP,
    MFA_POLICY_PIN_ONLY,
    MFA_POLICY_PIN_OR_TOTP,
    MFA_POLICY_TOTP_REQUIRED,
    TOTP_PERIOD_SECONDS,
    MFAPolicyError,
    TOTPManager,
    compute_totp,
    decode_base32_secret,
)


class _TestProtector:
    """Deterministic in-test protector so CLI tests can run on any host OS."""

    protector_type = "test_protector"

    def protect(self, plaintext: bytes) -> str:
        return base64.b64encode(plaintext).decode("ascii")

    def unprotect(self, encoded: str) -> bytes:
        return base64.b64decode(encoded.encode("ascii"))


def _make_manager(tmp_path: Path, now_val: float = 1_700_000_000.0) -> TOTPManager:
    return TOTPManager(
        state_path=tmp_path / "tunnel_mfa_state.json",
        protector=_TestProtector(),
        now_fn=lambda: now_val,
    )


def _extract_secret_b32(stdout_text: str) -> str:
    for line in stdout_text.splitlines():
        if "Secret (Base32):" in line:
            return line.split("Secret (Base32):", 1)[1].strip()
    raise AssertionError(f"Secret (Base32) not found in output:\n{stdout_text}")


# ---------------------------------------------------------------------------
# Config defaults & strict precedence
# ---------------------------------------------------------------------------


def test_default_system_config_includes_pin_only_mfa_policy() -> None:
    assert DEFAULT_SYSTEM_CONFIG["tunnel"]["mfa_policy"] == MFA_POLICY_PIN_ONLY


def test_mfa_policy_precedence_cli_over_config_over_default() -> None:
    assert cli._resolve_tunnel_mfa_policy(None, {}) == MFA_POLICY_PIN_ONLY
    assert cli._resolve_tunnel_mfa_policy(None, {"mfa_policy": None}) == MFA_POLICY_PIN_ONLY
    assert (
        cli._resolve_tunnel_mfa_policy(None, {"mfa_policy": MFA_POLICY_PIN_OR_TOTP})
        == MFA_POLICY_PIN_OR_TOTP
    )
    assert (
        cli._resolve_tunnel_mfa_policy(
            MFA_POLICY_TOTP_REQUIRED,
            {"mfa_policy": MFA_POLICY_PIN_OR_TOTP},
        )
        == MFA_POLICY_TOTP_REQUIRED
    )
    # Explicit CLI overrides even an invalid config value
    assert (
        cli._resolve_tunnel_mfa_policy(MFA_POLICY_PIN_ONLY, {"mfa_policy": "invalid_cfg"})
        == MFA_POLICY_PIN_ONLY
    )


@pytest.mark.parametrize("bad_policy", ["bogus", "", "   ", 123, ["totp_required"]])
def test_invalid_configured_mfa_policy_fails_explicitly(bad_policy: Any) -> None:
    with pytest.raises(ValueError):
        cli._resolve_tunnel_mfa_policy(None, {"mfa_policy": bad_policy})


@pytest.mark.parametrize(
    "policy",
    [MFA_POLICY_PIN_OR_TOTP, MFA_POLICY_TOTP_REQUIRED, MFA_POLICY_PIN_AND_TOTP],
)
@pytest.mark.parametrize("auth_mode", ["none", "bearer"])
def test_non_pin_only_policy_rejected_for_non_oauth_auth_modes(policy: str, auth_mode: str) -> None:
    with pytest.raises(ValueError, match="--auth oauth"):
        cli._validate_mfa_policy_with_auth_mode(policy, auth_mode)


# ---------------------------------------------------------------------------
# Existing `mws tunnel` CLI compatibility & startup readiness
# ---------------------------------------------------------------------------


def test_existing_tunnel_help_and_flags_parse(capsys: pytest.CaptureFixture[str]) -> None:
    with patch.object(sys, "argv", ["mws", "tunnel", "--help"]):
        with pytest.raises(SystemExit) as exc:
            cli.main()
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "--auth" in out
    assert "--mfa-policy" in out
    assert "mfa" in out


def test_invalid_cli_mfa_policy_rejected_by_argparse(capsys: pytest.CaptureFixture[str]) -> None:
    with patch.object(sys, "argv", ["mws", "tunnel", "--auth", "oauth", "--mfa-policy", "invalid"]):
        with pytest.raises(SystemExit) as exc:
            cli.main()
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "invalid choice" in err.lower()


def test_cmd_tunnel_auth_none_with_non_pin_only_fails_before_launch(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with (
        patch.object(
            sys,
            "argv",
            ["mws", "tunnel", "--auth", "none", "--mfa-policy", "totp_required", "--yes"],
        ),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={"auth_mode": "oauth"}),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager") as mock_mgr_cls,
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()
    assert exc.value.code == 1
    assert "--auth oauth" in capsys.readouterr().err
    mock_mgr_cls.assert_not_called()


def test_cmd_tunnel_invalid_config_mfa_policy_fails_before_launch(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with (
        patch.object(sys, "argv", ["mws", "tunnel", "--auth", "oauth", "--yes"]),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch(
            "mcp_win_stdio.core.config.get_tunnel_config",
            return_value={"auth_mode": "oauth", "mfa_policy": "invalid_policy"},
        ),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager") as mock_mgr_cls,
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()
    assert exc.value.code == 1
    assert "Unsupported MFA policy" in capsys.readouterr().err
    mock_mgr_cls.assert_not_called()


def test_cmd_tunnel_auth_none_default_pin_only_still_works(
    capsys: pytest.CaptureFixture[str],
) -> None:
    mock_mgr = MagicMock()
    mock_mgr.auth_mode = "none"
    mock_mgr.token = None
    mock_mgr.mode = "read_only"
    mock_mgr.start_tunnel.return_value = "https://example.trycloudflare.com"
    mock_mgr.get_client_config.return_value = {"url": "https://example.trycloudflare.com/mcp"}

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "--auth", "none", "--yes"]),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={}),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", return_value=mock_mgr) as mock_mgr_cls,
        patch("time.sleep", side_effect=KeyboardInterrupt),
    ):
        cli.main()

    assert mock_mgr_cls.call_args.kwargs["mfa_policy"] == MFA_POLICY_PIN_ONLY
    mock_mgr.start_local_bridge.assert_called_once()
    mock_mgr.wait.assert_called_once()
    assert "UNAUTHENTICATED PUBLIC TUNNEL" in capsys.readouterr().out


def test_mfa_readiness_failure_at_provider_start_stops_started_local_bridge(
    capsys: pytest.CaptureFixture[str],
) -> None:
    mock_mgr = MagicMock()
    mock_mgr.auth_mode = "bearer"
    mock_mgr.mode = "read_only"
    mock_mgr.token = "test-token"
    mock_mgr.start_tunnel.side_effect = MFAPolicyError("MFA state changed before provider startup")

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "--auth", "bearer", "--yes"]),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={}),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", return_value=mock_mgr),
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()

    assert exc.value.code == 1
    mock_mgr.start_local_bridge.assert_called_once()
    mock_mgr.start_tunnel.assert_called_once()
    mock_mgr.stop.assert_called_once()
    assert "Failed to establish cloudflare tunnel" in capsys.readouterr().err


def test_cmd_tunnel_totp_required_fails_before_bridge_when_not_enrolled(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    unenrolled_mfa = _make_manager(tmp_path)
    mock_mgr = MagicMock()
    mock_mgr.auth_provider = MagicMock(mfa_manager=unenrolled_mfa)

    with (
        patch.object(
            sys,
            "argv",
            ["mws", "tunnel", "--auth", "oauth", "--mfa-policy", "totp_required", "--yes"],
        ),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={}),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", return_value=mock_mgr),
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()

    assert exc.value.code == 1
    assert "requires an enrolled TOTP credential" in capsys.readouterr().err
    mock_mgr.start_local_bridge.assert_not_called()


def test_cmd_tunnel_pin_or_totp_fails_before_bridge_on_corrupt_mfa_state(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state_path = tmp_path / "tunnel_mfa_state.json"
    state_path.write_text("{corrupt json", encoding="utf-8")
    corrupt_mfa = _make_manager(tmp_path)
    mock_mgr = MagicMock()
    mock_mgr.auth_provider = MagicMock(mfa_manager=corrupt_mfa)

    with (
        patch.object(
            sys,
            "argv",
            ["mws", "tunnel", "--auth", "oauth", "--mfa-policy", "pin_or_totp", "--yes"],
        ),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={}),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", return_value=mock_mgr),
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()

    assert exc.value.code == 1
    assert "readiness error" in capsys.readouterr().err.lower()
    mock_mgr.start_local_bridge.assert_not_called()


def test_cmd_tunnel_totp_required_starts_when_enrolled(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)
    started = mfa_mgr.start_enrollment()
    code = compute_totp(decode_base32_secret(started["secret_b32"]), int(now_val) // TOTP_PERIOD_SECONDS)
    mfa_mgr.confirm_enrollment(code)

    mock_mgr = MagicMock()
    mock_mgr.auth_mode = "oauth"
    mock_mgr.mode = "read_only"
    mock_mgr.auth_provider = MagicMock(mfa_manager=mfa_mgr)
    mock_mgr.start_tunnel.return_value = "https://example.trycloudflare.com"
    mock_mgr.get_client_config.return_value = {"url": "https://example.trycloudflare.com/mcp"}

    with (
        patch.object(
            sys,
            "argv",
            ["mws", "tunnel", "--auth", "oauth", "--mfa-policy", "totp_required", "--yes"],
        ),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={}),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", return_value=mock_mgr) as mock_mgr_cls,
        patch("time.sleep", side_effect=KeyboardInterrupt),
    ):
        cli.main()

    assert mock_mgr_cls.call_args.kwargs["mfa_policy"] == MFA_POLICY_TOTP_REQUIRED
    mock_mgr.start_local_bridge.assert_called_once()
    out = capsys.readouterr().out
    assert "TOTP MFA Protection Active" in out
    assert "totp_required" in out


def test_tunnel_manager_guards_bridge_and_provider_startup_without_ready_mfa(
    tmp_path: Path,
) -> None:
    from mcp_win_stdio.core.tunnel import MwsTunnelManager

    mfa_mgr = _make_manager(tmp_path)
    manager = MwsTunnelManager(
        auth_mode="oauth",
        mfa_policy=MFA_POLICY_PIN_OR_TOTP,
        mfa_manager=mfa_mgr,
    )

    with pytest.raises(MFAPolicyError):
        manager.start_local_bridge()
    with pytest.raises(MFAPolicyError):
        manager.start_direct_tunnel()

    assert manager._uvicorn_server is None


# ---------------------------------------------------------------------------
# `mws tunnel mfa` subcommands
# ---------------------------------------------------------------------------


def test_cli_mfa_enroll_and_status_json_never_exposes_secrets(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)
    captured_secret: Dict[str, str] = {}

    def _fake_input(prompt: str) -> str:
        # Read stdout emitted before prompt to derive live TOTP from displayed Base32 secret
        out_so_far = capsys.readouterr().out
        secret_b32 = _extract_secret_b32(out_so_far)
        captured_secret["secret_b32"] = secret_b32
        return compute_totp(decode_base32_secret(secret_b32), int(now_val) // TOTP_PERIOD_SECONDS)

    with (
        caplog.at_level(logging.DEBUG),
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "enroll", "--account", "alice", "--issuer", "MyMWS"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
        patch("builtins.input", side_effect=_fake_input),
    ):
        cli.main()

    enroll_out = capsys.readouterr().out
    assert "TOTP MFA enrollment is now ACTIVE" in enroll_out
    assert "ONE-TIME RECOVERY CODES" in enroll_out
    secret_b32 = captured_secret["secret_b32"]
    assert secret_b32 not in caplog.text

    # Now check `mws tunnel mfa status --json`
    with (
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "status", "--json"]),
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={"mfa_policy": "pin_and_totp"}),
    ):
        cli.main()

    status_out = capsys.readouterr().out
    parsed = json.loads(status_out)
    assert parsed["enrolled"] is True
    assert parsed["account_name"] == "alice"
    assert parsed["issuer"] == "MyMWS"
    assert parsed["configured_policy"] == "pin_and_totp"
    assert parsed["recovery_codes_remaining"] > 0
    assert secret_b32 not in status_out
    for forbidden_key in ("secret_b32", "active_secret_enc", "pending_secret_enc", "recovery_codes"):
        assert forbidden_key not in parsed


def test_cli_mfa_enroll_invalid_code_retries_and_cancellation_discards_pending_state(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mfa_mgr = _make_manager(tmp_path)
    with (
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "enroll"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
        patch("builtins.input", side_effect=["000000", KeyboardInterrupt]),
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()

    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert "Please try again" in captured.out
    assert "pending credential was discarded" in captured.out
    assert mfa_mgr.get_status()["enrolled"] is False
    assert mfa_mgr.get_status()["pending_enrollment"] is False


def test_render_totp_qr_ascii_outputs_scannable_blocks() -> None:
    synthetic_uri = (
        "otpauth://totp/MWS%20Tunnel:operator"
        "?secret=JBSWY3DPEHPK3PXP&issuer=MWS%20Tunnel&algorithm=SHA1&digits=6&period=30"
    )
    rendered = cli._render_totp_qr_ascii(synthetic_uri)
    lines = [line for line in rendered.splitlines() if line]
    assert len(lines) >= 15
    # Supports Unicode half-blocks (default) or ASCII '##' fallback on non-UTF-8 consoles
    assert set(rendered) <= set("\u2580\u2584\u2588\xa0# \r\n")


def test_cli_mfa_enroll_renders_qr_for_exact_provisioning_uri_and_never_logs_or_writes_qr(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)
    observed: Dict[str, str] = {}

    orig_start = mfa_mgr.start_enrollment

    def _wrapped_start(*args: Any, **kwargs: Any) -> Dict[str, Any]:
        result = orig_start(*args, **kwargs)
        observed["provisioning_uri"] = result["provisioning_uri"]
        observed["secret_b32"] = result["secret_b32"]
        return result

    def _fake_input(_prompt: str) -> str:
        out_so_far = capsys.readouterr().out
        observed["pre_prompt_out"] = out_so_far
        secret_b32 = _extract_secret_b32(out_so_far)
        return compute_totp(decode_base32_secret(secret_b32), int(now_val) // TOTP_PERIOD_SECONDS)

    with (
        caplog.at_level(logging.DEBUG),
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "enroll", "--account", "alice", "--issuer", "MyMWS"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
        patch.object(mfa_mgr, "start_enrollment", side_effect=_wrapped_start),
        patch("mcp_win_stdio.cli._render_totp_qr_ascii", wraps=cli._render_totp_qr_ascii) as mock_qr,
        patch("builtins.input", side_effect=_fake_input),
    ):
        cli.main()

    final_out = capsys.readouterr().out
    pre_prompt_out = observed["pre_prompt_out"]
    mock_qr.assert_called_once_with(observed["provisioning_uri"])
    assert "Scan this QR code using your authenticator app:" in pre_prompt_out
    assert any(marker in pre_prompt_out for marker in ("\u2588", "\u2580", "\u2584", "##"))
    assert "Secret (Base32):" in pre_prompt_out
    assert "Issuer:" in pre_prompt_out and "MyMWS" in pre_prompt_out
    assert "Account:" in pre_prompt_out and "alice" in pre_prompt_out
    assert "TOTP MFA enrollment is now ACTIVE" in final_out
    assert mfa_mgr.get_status()["enrolled"] is True

    # Never log secret or provisioning URI, and never write QR files to disk
    assert observed["secret_b32"] not in caplog.text
    assert observed["provisioning_uri"] not in caplog.text
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "tunnel_mfa_state.json",
        "tunnel_mfa_state.json.lock",
    ]


def test_cli_mfa_enroll_qr_render_error_offers_manual_setup(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)
    observed_output: list[str] = []

    def _manual_code(_prompt: str) -> str:
        output = capsys.readouterr().out
        observed_output.append(output)
        secret_b32 = _extract_secret_b32(output)
        return compute_totp(decode_base32_secret(secret_b32), int(now_val) // TOTP_PERIOD_SECONDS)

    with (
        caplog.at_level(logging.DEBUG),
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "enroll"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
        patch("mcp_win_stdio.cli._render_totp_qr_ascii", side_effect=RuntimeError("qr render boom")),
        patch("builtins.input", side_effect=_manual_code) as mock_input,
    ):
        cli.main()

    captured = capsys.readouterr()
    enrollment_output = "".join(observed_output) + captured.out
    assert "QR rendering is unavailable" in enrollment_output
    assert "Set up your authenticator manually" in enrollment_output
    assert "Provisioning URI:" in enrollment_output
    assert "otpauth://" not in captured.err
    assert "otpauth://" not in caplog.text
    mock_input.assert_called_once()
    assert mfa_mgr.get_status()["enrolled"] is True
    assert mfa_mgr.get_status()["pending_enrollment"] is False


def test_cli_mfa_enroll_rejects_non_tty_before_start_enrollment(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mfa_mgr = _make_manager(tmp_path)
    with (
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "enroll"]),
        patch.object(sys.stdin, "isatty", return_value=False),
        patch.object(sys.stdout, "isatty", return_value=False),
        patch.object(mfa_mgr, "start_enrollment", wraps=mfa_mgr.start_enrollment) as mock_start,
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()

    assert exc.value.code == 1
    assert "interactive terminal" in capsys.readouterr().err
    mock_start.assert_not_called()
    assert mfa_mgr.get_status()["pending_enrollment"] is False


def test_cli_mfa_reenroll_rejects_non_tty_without_replacing_active_credential(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)
    started = mfa_mgr.start_enrollment()
    orig_secret = decode_base32_secret(started["secret_b32"])
    orig_code = compute_totp(orig_secret, int(now_val) // TOTP_PERIOD_SECONDS)
    mfa_mgr.confirm_enrollment(orig_code)

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "enroll", "--account", "bob"]),
        patch.object(sys.stdin, "isatty", return_value=False),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch.object(mfa_mgr, "start_enrollment", wraps=mfa_mgr.start_enrollment) as mock_start,
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()

    assert exc.value.code == 1
    assert "interactive terminal" in capsys.readouterr().err
    mock_start.assert_not_called()
    status = mfa_mgr.get_status()
    assert status["enrolled"] is True
    assert status["account_name"] == "operator"
    assert status["pending_enrollment"] is False


def test_cli_mfa_reenroll_interactive_declined_keeps_existing_credential(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)
    started = mfa_mgr.start_enrollment(account_name="orig")
    mfa_mgr.confirm_enrollment(
        compute_totp(decode_base32_secret(started["secret_b32"]), int(now_val) // TOTP_PERIOD_SECONDS)
    )

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "enroll", "--account", "new_acc"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch.object(mfa_mgr, "start_enrollment", wraps=mfa_mgr.start_enrollment) as mock_start,
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
        patch("builtins.input", return_value="n"),
    ):
        cli.main()

    out = capsys.readouterr().out
    assert "Enrollment cancelled" in out
    mock_start.assert_not_called()
    assert mfa_mgr.get_status()["account_name"] == "orig"


def test_cli_mfa_reenroll_interactive_accepted_replaces_credential(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)
    started = mfa_mgr.start_enrollment(account_name="orig")
    old_codes = mfa_mgr.confirm_enrollment(
        compute_totp(decode_base32_secret(started["secret_b32"]), int(now_val) // TOTP_PERIOD_SECONDS)
    )

    def _fake_input(prompt: str) -> str:
        if "Continue with re-enrollment" in prompt:
            return "yes"
        out_so_far = capsys.readouterr().out
        secret_b32 = _extract_secret_b32(out_so_far)
        return compute_totp(decode_base32_secret(secret_b32), int(now_val) // TOTP_PERIOD_SECONDS)

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "enroll", "--account", "replacement"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
        patch("builtins.input", side_effect=_fake_input),
    ):
        cli.main()

    out = capsys.readouterr().out
    assert "TOTP MFA enrollment is now ACTIVE" in out
    assert mfa_mgr.get_status()["account_name"] == "replacement"
    assert mfa_mgr.verify_recovery_code(old_codes[0]) is False


def test_cli_mfa_regenerate_codes_requires_enrollment_and_valid_totp(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)

    # Not enrolled -> fail
    with (
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "regenerate-codes"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()
    assert exc.value.code == 1
    assert "No active TOTP credential" in capsys.readouterr().err

    # Enroll at step t, then advance 30s so step t+1 is unused for regeneration
    started = mfa_mgr.start_enrollment()
    secret = decode_base32_secret(started["secret_b32"])
    old_codes = mfa_mgr.confirm_enrollment(compute_totp(secret, int(now_val) // TOTP_PERIOD_SECONDS))

    next_now = now_val + TOTP_PERIOD_SECONDS
    mfa_mgr._now_fn = lambda: next_now
    fresh_code = compute_totp(secret, int(next_now) // TOTP_PERIOD_SECONDS)

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "regenerate-codes"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
        patch("builtins.input", return_value=fresh_code),
    ):
        cli.main()

    out = capsys.readouterr().out
    assert "Generated fresh recovery codes" in out
    # Old recovery code must no longer verify
    assert mfa_mgr.verify_recovery_code(old_codes[0]) is False


def test_cli_mfa_regenerate_codes_rejects_non_tty_before_prompt_or_change(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)
    started = mfa_mgr.start_enrollment()
    old_codes = mfa_mgr.confirm_enrollment(
        compute_totp(decode_base32_secret(started["secret_b32"]), int(now_val) // TOTP_PERIOD_SECONDS)
    )

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "regenerate-codes"]),
        patch.object(sys.stdin, "isatty", return_value=False),
        patch.object(sys.stdout, "isatty", return_value=False),
        patch.object(mfa_mgr, "regenerate_recovery_codes", wraps=mfa_mgr.regenerate_recovery_codes) as mock_regen,
        patch("builtins.input", side_effect=AssertionError("input() should not be called")),
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()

    assert exc.value.code == 1
    assert "interactive terminal" in capsys.readouterr().err
    mock_regen.assert_not_called()
    assert mfa_mgr.verify_recovery_code(old_codes[0]) is True


def test_cli_mfa_reset_requires_interactive_tty_and_exact_confirmation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)
    started = mfa_mgr.start_enrollment()
    mfa_mgr.confirm_enrollment(
        compute_totp(decode_base32_secret(started["secret_b32"]), int(now_val) // TOTP_PERIOD_SECONDS)
    )
    assert mfa_mgr.get_status()["enrolled"] is True

    # Non-TTY rejected
    with (
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "reset"]),
        patch.object(sys.stdin, "isatty", return_value=False),
        patch.object(sys.stdout, "isatty", return_value=False),
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()
    assert exc.value.code == 1
    assert "interactive terminal" in capsys.readouterr().err
    assert mfa_mgr.get_status()["enrolled"] is True

    # Wrong confirmation rejected
    with (
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "reset"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("builtins.input", return_value="reset mfa"),
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()
    assert exc.value.code == 1
    assert "did not match 'RESET MFA'" in capsys.readouterr().err
    assert mfa_mgr.get_status()["enrolled"] is True

    # Exact confirmation removes MFA state and preserves config.json policy
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(json.dumps({"tunnel": {"mfa_policy": "totp_required"}}), encoding="utf-8")

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "mfa", "reset", "--reason", "operator_reset"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("builtins.input", return_value="RESET MFA"),
        patch("mcp_win_stdio.core.tunnel_auth.mfa.TOTPManager", return_value=mfa_mgr),
    ):
        cli.main()

    out = capsys.readouterr().out
    assert "Local MFA state removed" in out
    assert "tunnel.mfa_policy in config.json was preserved" in out


@pytest.mark.parametrize(
    ("menu_choice", "expected_policy"),
    [
        ("1", "pin_only"),
        ("2", "pin_or_totp"),
        ("3", "totp_required"),
        ("4", "pin_and_totp"),
    ],
)
def test_interactive_tunnel_menu_selects_and_persists_all_four_mfa_policies(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    menu_choice: str,
    expected_policy: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(json.dumps({"tunnel": {"provider": "ngrok", "auth_mode": "oauth"}}), encoding="utf-8")

    # Select [9] Change MFA Policy -> menu_choice -> [8] Save -> [Q] Exit
    inputs = iter(["9", menu_choice, "8", "q"])
    with (
        patch.object(sys, "argv", ["mws", "tunnel"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch("mcp_win_stdio.core.config.CONFIG_FILE", cfg_file),
        patch("mcp_win_stdio.core.config.get_workspace_config_path", return_value=(None, False)),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("builtins.input", side_effect=lambda _prompt="": next(inputs)),
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()

    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "Change MFA Policy (currently: pin_only)" in out
    assert f"MFA Policy set to: {expected_policy}" in out
    saved = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert saved["tunnel"]["mfa_policy"] == expected_policy

    # Restarting CLI loads saved policy into menu & MwsTunnelManager
    captured_kwargs: list[dict] = []

    class FakeMgr:
        def __init__(self, **kwargs):
            captured_kwargs.append(kwargs)
            self.auth_provider = MagicMock()
            self.auth_provider.mfa_manager.validate_policy_readiness.return_value = {
                "ready": True,
                "enrolled": True,
                "warnings": [],
            }

        def start_local_bridge(self):
            raise SystemExit(0)

    inputs_restart = iter(["1"])
    with (
        patch.object(sys, "argv", ["mws", "tunnel"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch("mcp_win_stdio.core.config.CONFIG_FILE", cfg_file),
        patch("mcp_win_stdio.core.config.get_workspace_config_path", return_value=(None, False)),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", FakeMgr),
        patch("builtins.input", side_effect=lambda _prompt="": next(inputs_restart)),
    ):
        with pytest.raises(SystemExit):
            cli.main()

    out2 = capsys.readouterr().out
    assert f"Change MFA Policy (currently: {expected_policy})" in out2
    assert captured_kwargs[0]["mfa_policy"] == expected_policy


def test_interactive_tunnel_menu_rejects_mfa_change_in_non_oauth_and_invalid_choice(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(json.dumps({"tunnel": {"provider": "ngrok", "auth_mode": "bearer"}}), encoding="utf-8")

    # In bearer mode: [9] warns; switch [5] to none -> [9] warns; switch [5] to oauth -> [9] invalid '99' keeps pin_only -> [Q]
    inputs = iter(["9", "5", "9", "5", "9", "99", "q"])
    with (
        patch.object(sys, "argv", ["mws", "tunnel"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch("mcp_win_stdio.core.config.CONFIG_FILE", cfg_file),
        patch("mcp_win_stdio.core.config.get_workspace_config_path", return_value=(None, False)),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("builtins.input", side_effect=lambda _prompt="": next(inputs)),
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()

    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "cannot be changed when auth_mode is 'bearer'" in out
    assert "cannot be changed when auth_mode is 'none'" in out
    assert "Invalid MFA policy selection: '99'. Keeping 'pin_only'." in out


# ---------------------------------------------------------------------------
# Policy-aware first-time TOTP enrollment during `mws tunnel` startup
# ---------------------------------------------------------------------------


def _make_mock_tunnel_mgr(mfa_mgr: TOTPManager) -> MagicMock:
    mock_mgr = MagicMock()
    mock_mgr.auth_mode = "oauth"
    mock_mgr.mode = "read_only"
    mock_mgr.token = None
    mock_mgr.auth_provider = MagicMock(mfa_manager=mfa_mgr)
    mock_mgr.start_tunnel.return_value = "https://example.trycloudflare.com"
    mock_mgr.get_client_config.return_value = {"url": "https://example.trycloudflare.com/mcp"}
    return mock_mgr


def test_startup_pin_only_does_not_trigger_enrollment(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mfa_mgr = _make_manager(tmp_path)
    mock_mgr = _make_mock_tunnel_mgr(mfa_mgr)

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "--auth", "oauth", "--mfa-policy", "pin_only", "--yes"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={}),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", return_value=mock_mgr),
        patch("mcp_win_stdio.cli._run_totp_enrollment") as mock_enroll,
        patch("time.sleep", side_effect=KeyboardInterrupt),
    ):
        cli.main()

    mock_enroll.assert_not_called()
    mock_mgr.start_local_bridge.assert_called_once()
    mock_mgr.start_tunnel.assert_called_once()
    assert mfa_mgr.get_status()["enrolled"] is False
    assert "MWS TUNNEL MFA SETUP" not in capsys.readouterr().out


def test_startup_pin_or_totp_yes_enrolls_then_starts_tunnel(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)
    mock_mgr = _make_mock_tunnel_mgr(mfa_mgr)
    order: list[str] = []

    def _track_bridge() -> None:
        assert mfa_mgr.get_status()["enrolled"] is True
        order.append("bridge")

    def _track_tunnel(**_kwargs: Any) -> str:
        order.append("tunnel")
        return "https://example.trycloudflare.com"

    mock_mgr.start_local_bridge.side_effect = _track_bridge
    mock_mgr.start_tunnel.side_effect = _track_tunnel

    def _fake_input(prompt: str = "") -> str:
        if "Choice" in prompt:
            return ""  # default Yes
        out_so_far = capsys.readouterr().out
        order.append("enroll_prompt")
        secret_b32 = _extract_secret_b32(out_so_far)
        return compute_totp(decode_base32_secret(secret_b32), int(now_val) // TOTP_PERIOD_SECONDS)

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "--auth", "oauth", "--mfa-policy", "pin_or_totp", "--yes"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={}),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", return_value=mock_mgr),
        patch("builtins.input", side_effect=_fake_input),
        patch("time.sleep", side_effect=KeyboardInterrupt),
    ):
        cli.main()

    assert order == ["enroll_prompt", "bridge", "tunnel"]
    assert mfa_mgr.get_status()["enrolled"] is True
    out = capsys.readouterr().out
    assert "TOTP MFA enrollment is now ACTIVE" in out
    assert "ONE-TIME RECOVERY CODES" in out
    assert "MWS REMOTE MCP TUNNEL IS LIVE" in out


def test_interactive_preflight_enrolls_before_starting_with_saved_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)
    mock_mgr = _make_mock_tunnel_mgr(mfa_mgr)
    order: list[str] = []
    observed_output: list[str] = []
    config_file = tmp_path / "config.json"
    config_file.write_text(
        json.dumps({"tunnel": {"provider": "ngrok", "auth_mode": "oauth", "mfa_policy": "pin_or_totp"}}),
        encoding="utf-8",
    )

    def _track_bridge() -> None:
        assert mfa_mgr.get_status()["enrolled"] is True
        order.append("bridge")

    def _track_tunnel(**_kwargs: Any) -> str:
        order.append("tunnel")
        return "https://example.ngrok.app"

    mock_mgr.start_local_bridge.side_effect = _track_bridge
    mock_mgr.start_tunnel.side_effect = _track_tunnel

    def _interactive_input(prompt: str = "") -> str:
        if prompt.startswith("Select an option"):
            return "1"
        output = capsys.readouterr().out
        observed_output.append(output)
        order.append("enrollment")
        secret_b32 = _extract_secret_b32(output)
        return compute_totp(decode_base32_secret(secret_b32), int(now_val) // TOTP_PERIOD_SECONDS)

    monkeypatch.chdir(tmp_path)
    with (
        patch.object(sys, "argv", ["mws", "tunnel"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.config.CONFIG_FILE", config_file),
        patch("mcp_win_stdio.core.config.get_workspace_config_path", return_value=(None, False)),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", return_value=mock_mgr),
        patch("builtins.input", side_effect=_interactive_input),
        patch("time.sleep", side_effect=KeyboardInterrupt),
    ):
        cli.main()

    assert order == ["enrollment", "bridge", "tunnel"]
    assert mfa_mgr.get_status()["enrolled"] is True
    assert "MFA Policy:       pin_or_totp" in "".join(observed_output)


def test_startup_pin_or_totp_cannot_skip_required_enrollment(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mfa_mgr = _make_manager(tmp_path)
    mock_mgr = _make_mock_tunnel_mgr(mfa_mgr)

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "--auth", "oauth", "--mfa-policy", "pin_or_totp", "--yes"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={}),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", return_value=mock_mgr),
        patch("builtins.input", side_effect=KeyboardInterrupt),
        patch("time.sleep", side_effect=KeyboardInterrupt),
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()

    assert exc.value.code == 1
    assert mfa_mgr.get_status()["enrolled"] is False
    assert mfa_mgr.get_status()["pending_enrollment"] is False
    mock_mgr.start_local_bridge.assert_not_called()
    mock_mgr.start_tunnel.assert_not_called()
    out = capsys.readouterr().out
    assert "requires TOTP authentication" in out
    assert "Continuing with host-owner PIN authentication." not in out


@pytest.mark.parametrize("policy", [MFA_POLICY_PIN_OR_TOTP, MFA_POLICY_TOTP_REQUIRED, MFA_POLICY_PIN_AND_TOTP])
def test_startup_mandatory_policies_trigger_enrollment_before_bridge_and_continue(
    policy: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)
    mock_mgr = _make_mock_tunnel_mgr(mfa_mgr)
    order: list[str] = []

    def _track_bridge() -> None:
        assert mfa_mgr.get_status()["enrolled"] is True
        order.append("bridge")

    def _track_tunnel(**_kwargs: Any) -> str:
        order.append("tunnel")
        return "https://example.trycloudflare.com"

    mock_mgr.start_local_bridge.side_effect = _track_bridge
    mock_mgr.start_tunnel.side_effect = _track_tunnel

    def _fake_input(prompt: str = "") -> str:
        assert "Would you like to set up" not in capsys.peek() if hasattr(capsys, "peek") else True
        out_so_far = capsys.readouterr().out
        assert "Would you like to set up an authenticator now?" not in out_so_far
        assert "MWS TUNNEL MFA SETUP" in out_so_far
        order.append("enroll_prompt")
        secret_b32 = _extract_secret_b32(out_so_far)
        return compute_totp(decode_base32_secret(secret_b32), int(now_val) // TOTP_PERIOD_SECONDS)

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "--auth", "oauth", "--mfa-policy", policy, "--yes"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={}),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", return_value=mock_mgr),
        patch("builtins.input", side_effect=_fake_input),
        patch("time.sleep", side_effect=KeyboardInterrupt),
    ):
        cli.main()

    assert order == ["enroll_prompt", "bridge", "tunnel"]
    assert mfa_mgr.get_status()["enrolled"] is True
    out = capsys.readouterr().out
    assert "TOTP MFA enrollment is now ACTIVE" in out
    assert "ONE-TIME RECOVERY CODES" in out
    assert "MWS REMOTE MCP TUNNEL IS LIVE" in out


@pytest.mark.parametrize("policy", [MFA_POLICY_PIN_OR_TOTP, MFA_POLICY_TOTP_REQUIRED, MFA_POLICY_PIN_AND_TOTP])
def test_startup_mandatory_invalid_code_or_cancel_prevents_tunnel_startup(
    policy: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)
    mock_mgr = _make_mock_tunnel_mgr(mfa_mgr)

    # A bad code is reported and retried; only a verified code allows startup.
    secret_b32: list[str] = []
    entered_codes = 0

    def _invalid_then_valid(_prompt: str = "") -> str:
        nonlocal entered_codes
        entered_codes += 1
        if entered_codes == 1:
            secret_b32.append(_extract_secret_b32(capsys.readouterr().out))
            return "000000"
        return compute_totp(
            decode_base32_secret(secret_b32[0]),
            int(now_val) // TOTP_PERIOD_SECONDS,
        )

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "--auth", "oauth", "--mfa-policy", policy, "--yes"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={}),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", return_value=mock_mgr),
        patch("builtins.input", side_effect=_invalid_then_valid),
        patch("time.sleep", side_effect=KeyboardInterrupt),
    ):
        cli.main()

    assert entered_codes == 2
    assert mfa_mgr.get_status()["enrolled"] is True
    mock_mgr.start_local_bridge.assert_called_once()
    mock_mgr.start_tunnel.assert_called_once()
    assert "Please try again" in capsys.readouterr().out

    # Cancelled (KeyboardInterrupt)
    cancelled_mfa_mgr = _make_manager(tmp_path / "cancelled")
    cancelled_mgr = _make_mock_tunnel_mgr(cancelled_mfa_mgr)
    with (
        patch.object(sys, "argv", ["mws", "tunnel", "--auth", "oauth", "--mfa-policy", policy, "--yes"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={}),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", return_value=cancelled_mgr),
        patch("builtins.input", side_effect=KeyboardInterrupt),
    ):
        with pytest.raises(SystemExit) as exc2:
            cli.main()

    assert exc2.value.code == 1
    assert cancelled_mfa_mgr.get_status()["enrolled"] is False
    assert cancelled_mfa_mgr.get_status()["pending_enrollment"] is False
    cancelled_mgr.start_local_bridge.assert_not_called()
    cancelled_mgr.start_tunnel.assert_not_called()


@pytest.mark.parametrize("policy", [MFA_POLICY_PIN_OR_TOTP, MFA_POLICY_TOTP_REQUIRED, MFA_POLICY_PIN_AND_TOTP])
def test_startup_already_enrolled_does_not_prompt_or_overwrite_state(
    policy: str,
    tmp_path: Path,
) -> None:
    now_val = 1_700_000_000.0
    mfa_mgr = _make_manager(tmp_path, now_val=now_val)
    started = mfa_mgr.start_enrollment()
    code = compute_totp(decode_base32_secret(started["secret_b32"]), int(now_val) // TOTP_PERIOD_SECONDS)
    mfa_mgr.confirm_enrollment(code)
    state_before = (tmp_path / "tunnel_mfa_state.json").read_text(encoding="utf-8")

    mock_mgr = _make_mock_tunnel_mgr(mfa_mgr)

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "--auth", "oauth", "--mfa-policy", policy, "--yes"]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch.object(sys.stdout, "isatty", return_value=True),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={}),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", return_value=mock_mgr),
        patch("mcp_win_stdio.cli._run_totp_enrollment") as mock_enroll,
        patch("time.sleep", side_effect=KeyboardInterrupt),
    ):
        cli.main()

    mock_enroll.assert_not_called()
    mock_mgr.start_local_bridge.assert_called_once()
    mock_mgr.start_tunnel.assert_called_once()
    assert (tmp_path / "tunnel_mfa_state.json").read_text(encoding="utf-8") == state_before


@pytest.mark.parametrize("policy", [MFA_POLICY_PIN_OR_TOTP, MFA_POLICY_TOTP_REQUIRED, MFA_POLICY_PIN_AND_TOTP])
def test_startup_non_interactive_mandatory_exits_safely_before_bridge(
    policy: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mfa_mgr = _make_manager(tmp_path)
    mock_mgr = _make_mock_tunnel_mgr(mfa_mgr)

    with (
        patch.object(sys, "argv", ["mws", "tunnel", "--auth", "oauth", "--mfa-policy", policy, "--yes"]),
        patch.object(sys.stdin, "isatty", return_value=False),
        patch.object(sys.stdout, "isatty", return_value=False),
        patch("mcp_win_stdio.core.config.load_hierarchical_config", return_value={}),
        patch("mcp_win_stdio.core.config.get_tunnel_config", return_value={}),
        patch("mcp_win_stdio.cli._ensure_tunnel_provider_binary"),
        patch("mcp_win_stdio.core.tunnel.MwsTunnelManager", return_value=mock_mgr),
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main()

    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "requires an enrolled TOTP credential" in err
    assert "interactive terminal" in err
    mock_mgr.start_local_bridge.assert_not_called()
    mock_mgr.start_tunnel.assert_not_called()


def test_tunnel_refresh_policy_config_defaults_and_per_client_override():
    assert cli._resolve_tunnel_refresh_settings(None, None, {}) == ("rotating", {})
    assert cli._resolve_tunnel_refresh_settings(
        None,
        None,
        {
            "refresh_policy": "rotating",
            "client_refresh_policies": {"https://trusted.example/client.json": "sliding"},
        },
    ) == ("rotating", {"https://trusted.example/client.json": "sliding"})
    assert cli._resolve_tunnel_refresh_settings(
        "sliding", None, {"refresh_policy": "rotating"}
    ) == ("sliding", {})


@pytest.mark.parametrize(
    "config,match",
    [
        ({"refresh_policy": "unknown"}, "refresh_policy"),
        ({"client_refresh_policies": []}, "client_refresh_policies"),
        ({"client_refresh_policies": {"https://trusted.example/client.json": "unknown"}}, "refresh policy"),
        ({"client_refresh_policies": {"": "sliding"}}, "client IDs"),
    ],
)
def test_tunnel_refresh_policy_config_rejects_invalid_values(config, match):
    with pytest.raises(ValueError, match=match):
        cli._resolve_tunnel_refresh_settings(None, None, config)
