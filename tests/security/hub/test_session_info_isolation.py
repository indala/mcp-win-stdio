"""Hub caller-scoped session information and trusted identity tests."""

from unittest.mock import MagicMock

import pytest


class TestSessionInfoIsolation:
    def _make_ctx(self, session_id: str):
        ctx = MagicMock()
        conn = MagicMock()
        conn.session_id = session_id
        sess = MagicMock()
        sess._connection = conn
        ctx.request_context.session = sess
        return ctx

    def test_session_info_and_list_sessions_are_caller_scoped(self):
        from mcp_win_stdio.core.context import GLOBAL_CONTEXT
        from mcp_win_stdio.server.server import manage_context

        GLOBAL_CONTEXT.clear()
        try:
            GLOBAL_CONTEXT.set("workspace", "/repo/alpha", session_id="alpha_sid")
            GLOBAL_CONTEXT.set("workspace", "/repo/beta", session_id="beta_sid")

            ctx_a = self._make_ctx("alpha_sid")
            for act in ("list_sessions", "session_info"):
                res = manage_context(action=act, value="beta_sid", ctx=ctx_a)
                assert res["status"] == "success"
                assert res["scope"] == "caller_only"
                assert len(res["sessions"]) == 1
                assert res["sessions"][0]["session_id"] == "alpha_sid"
                assert all(s["session_id"] != "beta_sid" for s in res["sessions"])
        finally:
            GLOBAL_CONTEXT.clear()

    def test_session_info_rejects_untrusted_spoofed_context(self):
        from mcp_win_stdio.server.server import manage_context

        class SpoofedCtx:
            session_id = "beta_sid"
            client_id = "beta_sid"

        with pytest.raises(RuntimeError, match="Unable to resolve trusted transport identity"):
            manage_context(action="session_info", ctx=SpoofedCtx())
