import sys
from unittest.mock import patch

from mcp_win_stdio.tsc import server as tsc_server


def _dummy_tsc_cmd(emit_ready: bool = True) -> list[str]:
    if emit_ready:
        code = (
            "import sys, time; "
            "print('Starting compilation in watch mode...', flush=True); "
            "print('Found 0 errors. Watching for file changes.', flush=True); "
            "time.sleep(60)"
        )
    else:
        code = (
            "import sys, time; "
            "print('Starting compilation in watch mode...', flush=True); "
            "time.sleep(60)"
        )
    return [sys.executable, "-c", code]


def _make_fake_popen_wrapper(real_popen, cmd_override):
    def _wrapper(cmd, *args, **kwargs):
        # Replace tsc --noEmit --watch ... -p <cfg> with our fast dummy python script
        return real_popen(cmd_override, *args, **kwargs)

    return _wrapper


def test_stop_watching_project_joins_idle_watcher_thread(tmp_path):
    tsconfig = tmp_path / "tsconfig.json"
    tsconfig.write_text("{}", encoding="utf-8")

    import subprocess

    real_popen = subprocess.Popen
    dummy_cmd = _dummy_tsc_cmd(emit_ready=True)

    with (
        patch.object(tsc_server, "WATCHED_PROJECTS", {}),
        patch.object(tsc_server, "is_home_or_root_dir", return_value=False),
        patch.object(tsc_server.subprocess, "Popen", side_effect=_make_fake_popen_wrapper(real_popen, dummy_cmd)),
    ):
        configs = tsc_server.start_watching_project(str(tmp_path), cmd_base=["tsc"])
        assert len(configs) == 1
        assert tsc_server.wait_for_projects_compilation(configs, timeout=5.0) is True

        norm_cfg = tsc_server.normalize_path(str(tsconfig))
        entry = tsc_server.WATCHED_PROJECTS[norm_cfg]
        thread = entry["thread"]
        proc = entry["process"]
        assert thread.is_alive()

        stopped = tsc_server.stop_watching_project(str(tmp_path))
        assert stopped == [norm_cfg]
        assert norm_cfg not in tsc_server.WATCHED_PROJECTS
        assert not thread.is_alive()
        assert proc.poll() is not None


def test_stop_watching_project_during_compilation_joins_thread(tmp_path):
    tsconfig = tmp_path / "tsconfig.json"
    tsconfig.write_text("{}", encoding="utf-8")

    import subprocess

    real_popen = subprocess.Popen
    dummy_cmd = _dummy_tsc_cmd(emit_ready=False)

    with (
        patch.object(tsc_server, "WATCHED_PROJECTS", {}),
        patch.object(tsc_server, "is_home_or_root_dir", return_value=False),
        patch.object(tsc_server.subprocess, "Popen", side_effect=_make_fake_popen_wrapper(real_popen, dummy_cmd)),
    ):
        configs = tsc_server.start_watching_project(str(tmp_path), cmd_base=["tsc"])
        assert len(configs) == 1
        norm_cfg = tsc_server.normalize_path(str(tsconfig))

        # Wait briefly for Popen to attach
        entry = tsc_server.WATCHED_PROJECTS[norm_cfg]
        thread = entry["thread"]
        assert thread.is_alive()

        stopped = tsc_server.stop_watching_project(str(tmp_path))
        assert stopped == [norm_cfg]
        assert not thread.is_alive()
        if entry.get("process") is not None:
            assert entry["process"].poll() is not None


def test_repeated_start_stop_and_cleanup_watchers(tmp_path):
    tsconfig = tmp_path / "tsconfig.json"
    tsconfig.write_text("{}", encoding="utf-8")

    import subprocess

    real_popen = subprocess.Popen
    dummy_cmd = _dummy_tsc_cmd(emit_ready=True)

    with (
        patch.object(tsc_server, "WATCHED_PROJECTS", {}),
        patch.object(tsc_server, "is_home_or_root_dir", return_value=False),
        patch.object(tsc_server.subprocess, "Popen", side_effect=_make_fake_popen_wrapper(real_popen, dummy_cmd)),
    ):
        threads = []
        for _ in range(3):
            configs = tsc_server.start_watching_project(str(tmp_path), cmd_base=["tsc"])
            assert len(configs) == 1
            assert tsc_server.wait_for_projects_compilation(configs, timeout=5.0) is True
            norm_cfg = tsc_server.normalize_path(str(tsconfig))
            threads.append(tsc_server.WATCHED_PROJECTS[norm_cfg]["thread"])
            tsc_server.stop_watching_project(str(tmp_path))

        assert all(not t.is_alive() for t in threads)

        # Start once more and verify _cleanup_watchers() tears down both process and thread
        configs = tsc_server.start_watching_project(str(tmp_path), cmd_base=["tsc"])
        assert tsc_server.wait_for_projects_compilation(configs, timeout=5.0) is True
        norm_cfg = tsc_server.normalize_path(str(tsconfig))
        entry = tsc_server.WATCHED_PROJECTS[norm_cfg]
        thread = entry["thread"]
        proc = entry["process"]

        tsc_server._cleanup_watchers()
        assert len(tsc_server.WATCHED_PROJECTS) == 0
        assert not thread.is_alive()
        assert proc.poll() is not None
