"""Child-process stderr draining, redaction, and deadlock regression tests."""

import sys
import time
from unittest.mock import patch


class TestChildStderrDraining:
    def test_mcp_process_drains_large_stderr_without_deadlock_and_redacts(self):
        from mcp_win_stdio.server.process_pool import MCPProcess

        # Child writes >128KB to stderr (exceeding typical 4KB-64KB OS pipe buffers),
        # includes a secret, and then serves JSON-RPC initialize + ping over stdio.
        child_script = (
            "import sys, json\n"
            "for i in range(1500):\n"
            "    sys.stderr.write(f'log line {i} ' + ('x' * 90) + '\\n')\n"
            "sys.stderr.write('secret leak password=supersecretvalue123\\n')\n"
            "sys.stderr.flush()\n"
            "while True:\n"
            "    line = sys.stdin.readline()\n"
            "    if not line:\n"
            "        break\n"
            "    req = json.loads(line)\n"
            "    mid = req.get('id')\n"
            "    if mid is not None:\n"
            "        res = {'protocolVersion': '2024-11-05'} if req.get('method') == 'initialize' else {'ok': True}\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': res}) + '\\n')\n"
            "        sys.stdout.flush()\n"
        )
        proc = MCPProcess("heavy_stderr_test", sys.executable, ["-u", "-c", child_script])
        try:
            proc.initialize()
            res = proc.send_request("ping", {}, timeout=10.0)
            assert res == {"ok": True}
            for _ in range(100):
                with proc._stderr_lock:
                    drained = "".join(proc._stderr_buffer)
                if "REDACTED" in drained:
                    break
                time.sleep(0.02)
            recent = proc.get_recent_stderr(500)
            assert "supersecretvalue123" not in recent
            assert "REDACTED" in recent
        finally:
            proc.kill_process_tree()

    def test_mcp_process_drain_continues_if_redaction_raises(self):
        from mcp_win_stdio.server.process_pool import MCPProcess

        child_script = (
            "import sys, json\n"
            "sys.stderr.write('line-before-error\\n')\n"
            "sys.stderr.write('line-after-error\\n')\n"
            "sys.stderr.flush()\n"
            "line = sys.stdin.readline()\n"
            "if line:\n"
            "    req = json.loads(line)\n"
            "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': {'protocolVersion': '2024-11-05'}}) + '\\n')\n"
            "    sys.stdout.flush()\n"
        )
        call_count = 0

        def flaky_redact(val):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise ValueError("simulated redaction failure")
            return val

        with patch("mcp_win_stdio.server.process_pool.redact_sensitive_data", side_effect=flaky_redact):
            proc = MCPProcess("flaky_redact_test", sys.executable, ["-u", "-c", child_script])
            try:
                proc.initialize()
                for _ in range(50):
                    with proc._stderr_lock:
                        drained = "".join(proc._stderr_buffer)
                    if "line-after-error" in drained:
                        break
                    time.sleep(0.02)
                recent = proc.get_recent_stderr(500)
                assert "[stderr redaction failed]" in recent
                assert "line-after-error" in recent
            finally:
                proc.kill_process_tree()

    def test_supervisor_drains_large_stderr_without_deadlock(self):
        from mcp_win_stdio.core.hub.models import ServerConfig, SupervisorConfig
        from mcp_win_stdio.core.hub.registry import HubRegistry
        from mcp_win_stdio.core.hub.supervisor import ProcessSupervisor

        child_script = (
            "import sys, json\n"
            "for i in range(1500):\n"
            "    sys.stderr.write(f'hub-log {i} ' + ('y' * 90) + '\\n')\n"
            "sys.stderr.write('token=hubsecret999\\n')\n"
            "sys.stderr.flush()\n"
            "while True:\n"
            "    line = sys.stdin.readline()\n"
            "    if not line:\n"
            "        break\n"
            "    req = json.loads(line)\n"
            "    mid = req.get('id')\n"
            "    if mid is not None:\n"
            "        method = req.get('method')\n"
            "        if method == 'initialize':\n"
            "            res = {'protocolVersion': '2024-11-05', 'capabilities': {}}\n"
            "        else:\n"
            "            res = {'pong': True}\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': res}) + '\\n')\n"
            "        sys.stdout.flush()\n"
        )
        registry = HubRegistry()
        registry.register_server(
            ServerConfig(
                name="hub_stderr_srv",
                command=sys.executable,
                args=["-u", "-c", child_script],
                supervisor=SupervisorConfig(startup_timeout_seconds=10.0, probe_timeout_seconds=5.0),
            )
        )
        sup = ProcessSupervisor(registry=registry, auto_start_monitor=False)
        try:
            snap = sup.start("hub_stderr_srv")
            assert snap.state.value == "healthy"
            inst = sup._instances["hub_stderr_srv"]
            recent = inst.get_recent_stderr(500)
            assert "hubsecret999" not in recent
            assert "REDACTED" in recent
        finally:
            sup.shutdown()
