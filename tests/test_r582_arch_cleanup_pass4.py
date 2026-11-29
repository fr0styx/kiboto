"""Regression tests for r582 architectural cleanup (5 decomposed long functions)."""

from unittest.mock import MagicMock, patch

import pytest


def test_diagnostics_summary_alerts_and_markdown():
    from backend.api.diagnostics import _compile_summary_alerts, _format_summary_markdown

    alerts, status = _compile_summary_alerts(
        degraded_disks=[],
        has_cpu_throttle=False,
        troubled_names=[],
        port_conflicts=[],
        ups_permission_blocked=False,
    )
    assert status == "HEALTHY"
    assert alerts == []

    alerts, status = _compile_summary_alerts(
        degraded_disks=["sda"],
        has_cpu_throttle=True,
        troubled_names=["plex"],
        port_conflicts=[8080],
        ups_permission_blocked=True,
    )
    assert status == "CRITICAL"
    assert len(alerts) == 5

    md = _format_summary_markdown(
        executive_status=status,
        chassis="Generic x86",
        uptime_sec=7200.0,
        has_cpu_throttle=True,
        pct=42,
        used_gb=8.0,
        total_gb=16.0,
        pools_count=2,
        disks_count=4,
        standby_count=2,
        degraded_disks=["sda"],
        c_sum={"total": 3, "running": 2, "restarting": 1, "dead": 0},
        troubled_names=["plex"],
        vm_tel={"total_vm_count": 1, "active_vm_count": 1},
        ups_mode="usb",
        ups_connected=False,
        ups_permission_blocked=True,
        port_conflicts=[8080],
    )
    joined = "\n".join(md)
    assert "CRITICAL" in joined
    assert "hidraw" in joined
    assert "Port Conflicts" in joined


def test_unraid_member_and_aux_pool_helpers():
    from backend.hardware.pal.unraid import _build_unraid_aux_pools, _parse_unraid_disk_member

    assert _parse_unraid_disk_member("disk1", {"device": "", "size": "bad"}) is None

    parsed = _parse_unraid_disk_member(
        "cache",
        {
            "device": "nvme0n1",
            "size": "1000",
            "type": "Cache",
            "temp": "36",
            "spundown": "0",
            "status": "DISK_OK",
            "rotational": "0",
            "id": "NVME-1",
            "numReads": "10",
            "numWrites": "20",
            "numErrors": "0",
        },
    )
    assert parsed is not None
    member, dtype = parsed
    assert dtype == "Cache"
    assert member.temp_c == 36
    assert member.status == "OK"

    pools = _build_unraid_aux_pools(
        {"cache": [member]},
        {"cache": {"fs_type": "btrfs", "fs_profile": "raid1", "fs_size": 1000, "fs_used": 250, "fs_free": 750}},
        [member],
        {"fs_type": "vfat", "fs_size": 500, "fs_used": 100, "fs_free": 400},
    )
    assert [p.id for p in pools] == ["cache_cache", "boot_pool"]
    assert pools[0].parity_protected is True


def test_container_mutator_create_body_and_rollback():
    from backend.services import container_mutator as cm

    body = cm._build_recreate_create_body(
        inspect_data={"NetworkSettings": {"Networks": {"kiboto_default": {"Aliases": ["app"]}}}},
        config={"Image": "nginx:1.25", "Env": ["A=1"]},
        host_config={"NetworkMode": "kiboto_default"},
        env=["A=2"],
        binds=["/a:/b"],
        port_bindings=None,
        network_mode="kiboto_default",
        restart_policy="unless-stopped",
        target_image="nginx:1.27",
    )
    assert body["HostConfig"]["RestartPolicy"] == {"Name": "unless-stopped"}
    assert "NetworkingConfig" in body

    calls: list[tuple[str, str]] = []

    def fake_req(method: str, path: str, **kwargs):
        calls.append((method, path))
        if "start" in path:
            raise RuntimeError("boom")
        return 204, {}

    with patch.object(cm, "_docker_request", side_effect=fake_req):
        cm._rollback_recreate_container(
            new_id="new1234567890",
            backup_id="old1234567890",
            backup_name="app.backup.1",
            orig_name="app",
            exc=RuntimeError("failed"),
        )
    assert len(calls) == 3


def test_backup_engine_source_resolution_and_remote_sync(tmp_path):
    from backend.services import backup_engine as be

    src = tmp_path / "share"
    src.mkdir()
    (src / "file.txt").write_text("hello")
    pal = MagicMock()
    pal.get_pool_path.return_value = str(tmp_path)

    assert be._resolve_backup_source_dir(pal, "tank", "share", {"snapshot": str(src)}) == str(src)

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(ValueError, match="empty or not mounted"):
        be._resolve_backup_source_dir(pal, "tank", "empty", None)

    rclone = MagicMock()
    rclone.start_sync_job.return_value = {"id": "job-1"}
    hist: dict = {}
    with (
        patch.object(be, "get_rclone_engine", return_value=rclone),
        patch.object(be, "_wait_for_sync", return_value={"status": "success"}),
        patch.object(be, "_prune_versions", return_value=["v1"]),
    ):
        dest = be._sync_backup_to_remote(
            job={"encrypted": True, "encryption_password": "secret"},
            job_id="12345678-abcd",
            pal=pal,
            pool_id="tank",
            subvol="share",
            snap_result={"snapshot": str(src)},
            remote_name="b2",
            remote_path="backups",
            retention=5,
            history_record=hist,
        )
    assert dest == "crypt_12345678:"
    assert hist["rclone_job_id"] == "job-1"
    assert hist["pruned_versions"] == ["v1"]


def test_rag_ask_citations_helper():
    from backend.services.rag_engine_search import _build_ask_citations

    hits = [
        {
            "file_id": 1,
            "path": "/data/doc.md",
            "name": "doc.md",
            "parent_chunk_id": 42,
            "score": 0.9,
            "excerpt": "child",
        },
        {
            "file_id": 2,
            "path": "/data/plain.txt",
            "name": "plain.txt",
            "score": 0.7,
            "excerpt": "fallback   text",
        },
    ]
    p_map = {42: {"raw_chunk_text": "parent   context", "chunk_text": "", "line_start": 3, "line_end": 10}}
    cits = _build_ask_citations(hits, p_map)  # type: ignore[arg-type]
    assert len(cits) == 2
    assert cits[0]["full_parent_context"] == "parent context"
    assert cits[0]["line_start"] == 3
    assert cits[1]["full_parent_context"] == "fallback text"
