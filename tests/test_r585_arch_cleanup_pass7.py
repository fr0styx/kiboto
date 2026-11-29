"""Regression tests for r585 architectural cleanup (7 decomposed functions -> <15 total)."""

from unittest.mock import MagicMock, patch


def test_db_smart_velocity_classification_and_probability():
    from backend import db

    empty = db._empty_smart_velocity("sda", "insufficient_data", "wait", include_predictive=True)
    assert empty["status"] == "insufficient_data"
    assert "predictive_velocity" in empty

    err_empty = db._empty_smart_velocity("sda", "unknown", "fail", include_predictive=False)
    assert err_empty["sparkline_points"] == []

    assert (
        db._classify_smart_velocity_status(
            shedding=True,
            delta_7d=3,
            delta_30d=3,
            curr_realloc=3,
            curr_nvme_err=None,
            curr_nvme_wear=None,
            is_accelerating=False,
            realloc_slope_per_1000h=0.0,
            realloc_r2=0.0,
            stuck_pending=False,
        )[0]
        == "critical"
    )
    assert (
        db._classify_smart_velocity_status(
            shedding=False,
            delta_7d=0,
            delta_30d=0,
            curr_realloc=0,
            curr_nvme_err=2,
            curr_nvme_wear=None,
            is_accelerating=False,
            realloc_slope_per_1000h=0.0,
            realloc_r2=0.0,
            stuck_pending=False,
        )[0]
        == "critical"
    )
    assert (
        db._classify_smart_velocity_status(
            shedding=False,
            delta_7d=0,
            delta_30d=0,
            curr_realloc=0,
            curr_nvme_err=None,
            curr_nvme_wear=None,
            is_accelerating=True,
            realloc_slope_per_1000h=6.0,
            realloc_r2=0.8,
            stuck_pending=False,
        )[0]
        == "warning"
    )
    assert (
        db._classify_smart_velocity_status(
            shedding=False,
            delta_7d=0,
            delta_30d=0,
            curr_realloc=0,
            curr_nvme_err=None,
            curr_nvme_wear=None,
            is_accelerating=False,
            realloc_slope_per_1000h=0.0,
            realloc_r2=0.0,
            stuck_pending=True,
        )[0]
        == "warning"
    )
    assert (
        db._classify_smart_velocity_status(
            shedding=False,
            delta_7d=0,
            delta_30d=0,
            curr_realloc=0,
            curr_nvme_err=None,
            curr_nvme_wear=95,
            is_accelerating=False,
            realloc_slope_per_1000h=0.0,
            realloc_r2=0.0,
            stuck_pending=False,
        )[0]
        == "warning"
    )
    assert (
        db._classify_smart_velocity_status(
            shedding=False,
            delta_7d=0,
            delta_30d=1,
            curr_realloc=1,
            curr_nvme_err=None,
            curr_nvme_wear=None,
            is_accelerating=False,
            realloc_slope_per_1000h=0.0,
            realloc_r2=0.0,
            stuck_pending=False,
        )[0]
        == "monitor"
    )
    assert (
        db._classify_smart_velocity_status(
            shedding=False,
            delta_7d=0,
            delta_30d=0,
            curr_realloc=2,
            curr_nvme_err=None,
            curr_nvme_wear=None,
            is_accelerating=False,
            realloc_slope_per_1000h=0.0,
            realloc_r2=0.0,
            stuck_pending=False,
        )[0]
        == "monitor"
    )
    assert (
        db._classify_smart_velocity_status(
            shedding=False,
            delta_7d=0,
            delta_30d=0,
            curr_realloc=0,
            curr_nvme_err=None,
            curr_nvme_wear=None,
            is_accelerating=False,
            realloc_slope_per_1000h=0.0,
            realloc_r2=0.0,
            stuck_pending=False,
        )[0]
        == "healthy"
    )

    assert (
        db._compute_smart_failure_probability(
            status="critical",
            shedding=True,
            delta_7d=2,
            delta_30d=2,
            curr_realloc=2,
            curr_nvme_wear=None,
            is_accelerating=False,
            stuck_pending=False,
        )[1]
        == "critical"
    )
    assert db._compute_smart_failure_probability(
        status="warning",
        shedding=False,
        delta_7d=0,
        delta_30d=0,
        curr_realloc=0,
        curr_nvme_wear=None,
        is_accelerating=True,
        stuck_pending=False,
    ) == (0.72, "high")
    assert db._compute_smart_failure_probability(
        status="warning",
        shedding=False,
        delta_7d=0,
        delta_30d=0,
        curr_realloc=0,
        curr_nvme_wear=None,
        is_accelerating=False,
        stuck_pending=True,
    ) == (0.65, "high")
    assert (
        db._compute_smart_failure_probability(
            status="warning",
            shedding=False,
            delta_7d=0,
            delta_30d=0,
            curr_realloc=0,
            curr_nvme_wear=96,
            is_accelerating=False,
            stuck_pending=False,
        )[1]
        == "high"
    )
    assert (
        db._compute_smart_failure_probability(
            status="monitor",
            shedding=False,
            delta_7d=0,
            delta_30d=1,
            curr_realloc=1,
            curr_nvme_wear=None,
            is_accelerating=False,
            stuck_pending=False,
        )[1]
        == "moderate"
    )
    assert db._compute_smart_failure_probability(
        status="monitor",
        shedding=False,
        delta_7d=0,
        delta_30d=0,
        curr_realloc=1,
        curr_nvme_wear=None,
        is_accelerating=False,
        stuck_pending=False,
    ) == (0.15, "moderate")
    assert db._compute_smart_failure_probability(
        status="healthy",
        shedding=False,
        delta_7d=0,
        delta_30d=0,
        curr_realloc=0,
        curr_nvme_wear=None,
        is_accelerating=False,
        stuck_pending=False,
    ) == (0.01, "low")


def test_vm_qemu_build_cmd_helpers(tmp_path):
    from backend.services import vm_qemu

    disk = tmp_path / "disk.qcow2"
    disk.write_bytes(b"q")
    vm = {
        "name": "ubuntu-test",
        "vcpus": 4,
        "sockets": 1,
        "cores": 2,
        "threads": 2,
        "firmware": "seabios",
        "video_adapter": "qxl",
        "usb_passthrough": [{"vendor_id": "0x1234", "product_id": "5678"}],
    }
    cmd = vm_qemu._build_qemu_cmd(
        qemu_bin="/usr/bin/qemu-system-x86_64",
        vm_id="vm1",
        vm_dir=str(tmp_path),
        target_vm=vm,
        ram_mb=2048,
        has_kvm=False,
        disk_path=str(disk),
        vnc_display=1,
        sock_path="/tmp/vm1-serial.sock",
        qmp_path="/tmp/vm1-qmp.sock",
        qga_path="/tmp/vm1-qga.sock",
        use_bridge=False,
        bridge_name="br0",
        bridge_helper="/usr/lib/qemu/qemu-bridge-helper",
        tap="",
        mac="52:54:00:12:34:56",
    )
    assert "-accel" in cmd and "tcg" in cmd
    assert "sockets=1,cores=2,threads=2" in " ".join(cmd)
    assert "qxl" in cmd
    assert any("vendorid=0x1234" in arg for arg in cmd)
    assert vm["network_mode"] == "slirp"


def test_ai_chat_agent_affirmation_followup_helper():
    from backend.services import ai_chat_agent as agent

    results: list = []
    called: list = []
    with (
        patch.object(agent.ContextualQueryRewriter, "resolve_followup", return_value=("", None, None)),
        patch.object(agent, "execute_nas_tool", return_value={"status": "ok"}),
    ):
        agent._run_affirmation_followup_tool(
            clean_msg="yes",
            clean_norm="yes",
            combined_prev="shall I restart container jellyfin?",
            history=[],
            principal=None,
            tool_results=results,
            tools_called=called,
        )
    assert called == ["control_docker_container"]

    results2: list = []
    called2: list = []
    with (
        patch.object(agent.ContextualQueryRewriter, "resolve_followup", return_value=("", None, None)),
        patch.object(agent, "_routed", return_value={"status": "ok"}),
    ):
        agent._run_affirmation_followup_tool(
            clean_msg="yes",
            clean_norm="yes",
            combined_prev="check sleeping drives and standby status",
            history=[],
            principal=None,
            tool_results=results2,
            tools_called=called2,
        )
    assert called2 == ["get_disks_and_standby_status"]


def test_prepare_qemu_primary_disk_error_paths(tmp_path):
    from backend.services import vm_qemu, vm_store

    err_log = tmp_path / "err.log"
    vm: dict = {"name": "t"}
    with patch.object(vm_store, "_primary_disk_problem", return_value="outside root"):
        _, err = vm_qemu._prepare_qemu_primary_disk("vm1", str(tmp_path), vm, str(err_log))
        assert err == "outside root"

    with (
        patch.object(vm_store, "_primary_disk_problem", return_value=None),
        patch.object(vm_store, "make_primary_disk", side_effect=OSError("disk full")),
    ):
        _, err = vm_qemu._prepare_qemu_primary_disk("vm1", str(tmp_path), vm, str(err_log))
        assert err and "disk full" in err
        assert err_log.exists()
