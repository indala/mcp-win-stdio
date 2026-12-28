"""Artifact TTL, size-cap, read-refresh, and reaper lifecycle tests."""




class TestArtifactLifecycleAndIsolation:
    def test_production_spill_and_reap_enforce_ttl_and_size_cap_even_without_new_writes(self, tmp_path, monkeypatch):
        import os
        import time as pytime

        import mcp_win_stdio.core.artifacts as artifacts
        from mcp_win_stdio.server.process_pool import ProcessPool

        art_dir = tmp_path / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(artifacts, "ARTIFACTS_DIR", art_dir)
        monkeypatch.setattr(artifacts, "PRUNE_INTERVAL_SECONDS", 0.0)
        monkeypatch.setattr(artifacts, "MAX_DIR_BYTES", 200)
        artifacts._LAST_PRUNE_AT_BY_DIR.clear()

        now = pytime.time()
        expired_file = art_dir / "art_20250101_deadbeef.json"
        expired_file.write_text('{"rows": ["expired"]}', encoding="utf-8")
        os.utime(expired_file, (now - 25 * 3600, now - 25 * 3600))

        older_overcap = art_dir / "art_20250102_11112222.json"
        older_overcap.write_text("{" + '"x":"' + ("a" * 160) + '"}', encoding="utf-8")
        os.utime(older_overcap, (now - 3600, now - 3600))

        newer_file = art_dir / "art_20250103_33334444.json"
        newer_file.write_text("{" + '"x":"' + ("b" * 100) + '"}', encoding="utf-8")
        os.utime(newer_file, (now - 60, now - 60))

        # Small non-spilling payload still invokes periodic pruning -> expired & over-cap oldest files removed
        spilled, payload = artifacts.maybe_spill_to_artifact({"ok": True}, threshold_bytes=4096)
        assert spilled is False
        assert payload == {"ok": True}
        assert not expired_file.exists()
        assert not older_overcap.exists()
        assert newer_file.exists()

        # Re-add an expired artifact and verify ProcessPool.reap_idle() also triggers pruning
        expired2 = art_dir / "art_20250104_cafebabe.json"
        expired2.write_text('{"rows": ["stale"]}', encoding="utf-8")
        os.utime(expired2, (now - 26 * 3600, now - 26 * 3600))

        pool = ProcessPool()
        pool.reap_idle()
        assert not expired2.exists()

    def test_active_read_refreshes_ttl_while_expired_artifact_is_pruned(self, tmp_path, monkeypatch):
        import os
        import time as pytime

        import mcp_win_stdio.core.artifacts as artifacts

        art_dir = tmp_path / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(artifacts, "ARTIFACTS_DIR", art_dir)
        monkeypatch.setattr(artifacts, "PRUNE_INTERVAL_SECONDS", 0.0)
        artifacts._LAST_PRUNE_AT_BY_DIR.clear()

        now = pytime.time()
        _, active_file, _ = artifacts.write_artifact_atomically(
            {"rows": [{"id": 1}, {"id": 2}]},
            handle="art_20250105_aaaa1111",
            owner_principal_id="artifact-lifecycle-principal",
            owner_session_id="artifact-lifecycle-session",
            authenticated=True,
        )
        # 23 hours old: not yet expired; reading refreshes mtime
        os.utime(active_file, (now - 23 * 3600, now - 23 * 3600))

        _, stale_file, _ = artifacts.write_artifact_atomically(
            {"rows": [{"id": 99}]},
            handle="art_20250105_bbbb2222",
            owner_principal_id="artifact-lifecycle-principal",
            owner_session_id="artifact-lifecycle-session",
            authenticated=True,
        )
        os.utime(stale_file, (now - 25 * 3600, now - 25 * 3600))

        # Reading active artifact refreshes its mtime AND prunes already-expired stale artifact
        active_res = artifacts.read_artifact_payload(
            "art_20250105_aaaa1111",
            owner_principal_id="artifact-lifecycle-principal",
            owner_session_id="artifact-lifecycle-session",
            authenticated=True,
        )
        assert active_res["total_items"] == 2
        assert active_file.stat().st_mtime >= now - 5
        assert not stale_file.exists()

        # Attempting to read an expired handle prunes it and reports expired/not found
        expired_res = artifacts.read_artifact_payload(
            "art_20250105_bbbb2222",
            owner_principal_id="artifact-lifecycle-principal",
            owner_session_id="artifact-lifecycle-session",
            authenticated=True,
        )
        assert expired_res["isError"] is True
        assert "expired" in expired_res["error"].lower()

    def test_background_reaper_thread_lifecycle_and_periodic_reap(self, tmp_path, monkeypatch):
        import time as pytime

        import mcp_win_stdio.core.artifacts as artifacts
        from mcp_win_stdio.server.process_pool import ProcessPool

        art_dir = tmp_path / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(artifacts, "ARTIFACTS_DIR", art_dir)
        monkeypatch.setattr(artifacts, "PRUNE_INTERVAL_SECONDS", 0.0)
        artifacts._LAST_PRUNE_AT_BY_DIR.clear()

        now = pytime.time()
        expired_file = art_dir / "art_20250106_99998888.json"
        expired_file.write_text('{"rows": ["stale"]}', encoding="utf-8")
        import os
        os.utime(expired_file, (now - 25 * 3600, now - 25 * 3600))

        pool = ProcessPool()
        try:
            assert pool._reaper_thread is None
            pool.start_background_reaper(check_interval_seconds=0.1)
            assert pool._reaper_thread is not None
            assert pool._reaper_thread.is_alive()

            # Wait briefly for background loop iteration
            deadline = pytime.time() + 2.0
            while pytime.time() < deadline:
                if not expired_file.exists():
                    break
                pytime.sleep(0.05)

            assert not expired_file.exists(), "Background reaper failed to prune expired artifact"
        finally:
            pool.shutdown_all()
            assert pool._reaper_thread is None
