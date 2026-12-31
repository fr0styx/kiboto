"""PR 5 CI coverage: expanded OS_PATHS triggers, nightly ISO Btrfs/LUKS, hot-swap & Q135-Q137 KVM drills."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
CI_YML = ROOT / ".github" / "workflows" / "ci.yml"
NIGHTLY_YML = ROOT / ".github" / "workflows" / "os-nightly.yml"
DRILLS_SH = ROOT / "scripts" / "os_kvm_drills.sh"
ISO_CHECK_SH = ROOT / "scripts" / "iso_install_check.sh"
SAMPLE_IMAGE = "ghcr.io/fr0styx/kiboto@sha256:" + "a" * 64


def _load_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def _run_plan_os_match(tmp_path: Path, changed_files: list[str]) -> dict[str, str]:
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("needs bash")
    ci = _load_yaml(CI_YML)
    step = ci["jobs"]["plan"]["steps"][0]
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    compare = tmp_path / "compare.txt"
    compare.write_text("\n".join(["ahead", str(len(changed_files)), *changed_files]) + "\n", encoding="utf-8")
    (fake / "gh").write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        '  *actions/workflows/ci.yml/runs*) echo "0" ;;\n'
        '  *commits/*/pulls*) echo "" ;;\n'
        f'  *compare/before...abc*) cat "{compare}" ;;\n'
        "  *) exit 1 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    (fake / "gh").chmod(0o755)
    out = tmp_path / "out"
    out.write_text("", encoding="utf-8")
    env = {
        "PATH": f"{fake}:/usr/bin:/bin",
        "GITHUB_OUTPUT": str(out),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "OS_PATHS": step["env"]["OS_PATHS"],
        "REPO": "fr0styx/kiboto",
        "EVENT": "push",
        "REF": "refs/heads/main",
        "SHA": "abc",
        "BEFORE": "before",
    }
    done = subprocess.run([bash, "-e", "-c", step["run"]], env=env, capture_output=True, text=True, check=False)  # noqa: S603
    assert done.returncode == 0, done.stderr
    return dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").split())


@pytest.mark.parametrize(
    "changed",
    [
        "backend/os_installer/flow.py",
        "backend/os_installer/disks.py",
        "backend/services/system_disk_pair.py",
        "backend/services/system_disk_home.py",
        "backend/services/system_disk_move.py",
        "backend/services/system_disk_start.py",
        "backend/services/system_reset.py",
        "backend/services/system_resets.py",
        "backend/services/boot_environments.py",
        "backend/services/update_runs.py",
        "backend/services/nvidia_driver.py",
        "backend/hardware/pal/drive_hotswap.py",
        "backend/hardware/pal/drive_out.py",
        "backend/hardware/pal/drive_replace.py",
        "scripts/os_kvm_drills.sh",
        "scripts/iso_install_check.sh",
    ],
)
def test_ci_os_paths_trigger_on_os_critical_files(tmp_path: Path, changed: str) -> None:
    result = _run_plan_os_match(tmp_path, [changed])
    assert result["os"] == "true", f"{changed} did not trigger OS checks"


@pytest.mark.parametrize("changed", ["docs/README.md", "frontend/src/App.svelte", "tests/test_ui_ratchets.py"])
def test_ci_os_paths_skip_unrelated_files(tmp_path: Path, changed: str) -> None:
    result = _run_plan_os_match(tmp_path, [changed])
    assert result["os"] == "false", f"{changed} unexpectedly triggered OS checks"


def test_nightly_workflow_has_iso_btrfs_luks_and_kvm_drills_jobs() -> None:
    wf = _load_yaml(NIGHTLY_YML)
    on = wf.get("on") or wf.get(True)
    assert on["schedule"] == [{"cron": "40 2 * * *"}]
    assert "workflow_dispatch" in on

    jobs = wf["jobs"]
    iso = jobs["os-iso-btrfs-luks"]
    assert iso["needs"] == ["pick"]
    assert iso["if"] == "needs.pick.outputs.image != ''"
    assert iso["runs-on"] == "ubuntu-latest"
    assert iso["timeout-minutes"] == 75
    assert iso["strategy"]["fail-fast"] is False
    assert iso["strategy"]["matrix"]["profile"] == ["btrfs-boot-env", "luks-uefi"]
    assert iso["permissions"] == {"contents": "read", "packages": "read", "actions": "read"}
    iso_run = "\n".join(str(s.get("run", "")) for s in iso["steps"])
    assert "/dev/kvm" in iso_run
    assert "KB_ISO_COPIES=1" in iso_run and "KB_ISO_UEFI=1" in iso_run
    assert "KB_ISO_DISK=luks" in iso_run
    assert "scripts/iso_install_check.sh" in iso_run

    drills = jobs["os-system-disk-drills"]
    assert drills["needs"] == ["pick"]
    assert drills["if"] == "needs.pick.outputs.image != ''"
    assert drills["runs-on"] == "ubuntu-latest"
    assert drills["timeout-minutes"] == 45
    assert drills["permissions"] == {"contents": "read", "packages": "read"}
    drills_run = "\n".join(str(s.get("run", "")) for s in drills["steps"])
    assert "/dev/kvm" in drills_run
    assert "scripts/os_kvm_drills.sh --mode all" in drills_run

    # Every external GitHub Action in os-nightly.yml is pinned to a 40-char commit SHA
    sha_re = re.compile(r"^[^@]+@[0-9a-f]{40}$")
    for job_name, job in jobs.items():
        for step in job.get("steps") or []:
            uses = step.get("uses")
            if uses and not str(uses).startswith("./"):
                assert sha_re.match(str(uses)), f"{job_name}: unpinned action {uses}"


def test_nightly_preview_gate_requires_new_kvm_jobs(tmp_path: Path) -> None:
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("needs bash")
    wf = _load_yaml(NIGHTLY_YML)
    preview = wf["jobs"]["preview"]
    assert {"os-iso-btrfs-luks", "os-system-disk-drills"} <= set(preview["needs"])
    decide = next(s for s in preview["steps"] if s.get("id") == "decide")
    results_tpl = decide["env"]["RESULTS"]
    assert "os-iso-btrfs-luks=${{ needs.os-iso-btrfs-luks.result }}" in results_tpl
    assert "os-system-disk-drills=${{ needs.os-system-disk-drills.result }}" in results_tpl

    base_results = (
        "pick=success os-install=success os-upgrade=success os-secure-boot=success "
        "os-prepare-disk=success os-iso-btrfs-luks=success os-system-disk-drills=success"
    )
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "gh").write_text("#!/bin/sh\necho 'completed success'\n", encoding="utf-8")
    (fake / "gh").chmod(0o755)
    (fake / "sleep").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (fake / "sleep").chmod(0o755)

    for results, want_go in (
        (base_results, "go=true"),
        (base_results.replace("os-iso-btrfs-luks=success", "os-iso-btrfs-luks=failure"), "go=false"),
        (base_results.replace("os-system-disk-drills=success", "os-system-disk-drills=failure"), "go=false"),
    ):
        out = tmp_path / "out"
        out.write_text("", encoding="utf-8")
        summary = tmp_path / "summary"
        summary.write_text("", encoding="utf-8")
        env = {
            "PATH": f"{fake}:/usr/bin:/bin",
            "GITHUB_OUTPUT": str(out),
            "GITHUB_STEP_SUMMARY": str(summary),
            "GH_TOKEN": "x",
            "REPO": "fr0styx/kiboto",
            "SHA": "abc1234567",
            "REF": "refs/heads/main",
            "CHECKED": SAMPLE_IMAGE,
            "RESULTS": results,
        }
        done = subprocess.run([bash, "-e", "-c", decide["run"]], env=env, capture_output=True, text=True, check=False)  # noqa: S603
        assert done.returncode == 0, done.stderr
        assert out.read_text(encoding="utf-8").strip() == want_go


def test_scripts_valid_shell_and_btrfs_subvolume_checks() -> None:
    for script in (DRILLS_SH, ISO_CHECK_SH):
        res = subprocess.run(["sh", "-n", str(script)], capture_output=True, text=True, check=False)  # noqa: S603, S607
        assert res.returncode == 0, f"{script.name}: {res.stderr}"

    iso_text = ISO_CHECK_SH.read_text(encoding="utf-8")
    assert "findmnt -no FSROOT /" in iso_text and "/@rootfs" in iso_text
    assert "findmnt -no FSROOT /var/lib/docker" in iso_text and "/@docker" in iso_text


@pytest.mark.parametrize(
    "bad_args",
    [
        [],
        ["not-a-digest"],
        ["--mode", "invalid", SAMPLE_IMAGE],
        ["--fs", "ext4", SAMPLE_IMAGE],
        ["--unknown", SAMPLE_IMAGE],
    ],
)
def test_drills_script_rejects_invalid_arguments(bad_args: list[str]) -> None:
    res = subprocess.run(["sh", str(DRILLS_SH), *bad_args], capture_output=True, text=True, check=False)  # noqa: S603, S607
    assert res.returncode == 2


def test_drills_script_dry_run_modes() -> None:
    hs = subprocess.run(
        ["sh", str(DRILLS_SH), "--mode", "hotswap", "--dry-run", SAMPLE_IMAGE],
        capture_output=True,
        text=True,
        check=False,
    )  # noqa: S603, S607
    assert hs.returncode == 0, hs.stderr
    for token in (
        "mode=hotswap",
        "virtio-scsi-pci,id=scsi0",
        "serial=KBHS0",
        "serial=KBHS1",
        "OVMF_CODE_4M.fd",
        "monitor.sock",
        "device_del",
        "device_add",
        "/sys/block/<dev>/device/delete",
        "/sys/class/scsi_host/host*/scan",
    ):
        assert token in hs.stdout, token
    assert "KBSYSM0" not in hs.stdout
    assert "stage: Q135" not in hs.stdout

    sd = subprocess.run(
        ["sh", str(DRILLS_SH), "--mode", "sysdisk", "--dry-run", SAMPLE_IMAGE],
        capture_output=True,
        text=True,
        check=False,
    )  # noqa: S603, S607
    assert sd.returncode == 0, sd.stderr
    for token in (
        "mode=sysdisk",
        "serial=KBSYSM0",
        "serial=KBSYSM1",
        "stage: Q135",
        "kiboto-one-disk",
        "stage: Q136",
        "BootNext",
        "stage: Q137",
        "kiboto-reset.service",
    ):
        assert token in sd.stdout, token
    assert "KBHS0" not in sd.stdout
    assert "stage: hotswap" not in sd.stdout

    both = subprocess.run(
        ["sh", str(DRILLS_SH), "--mode", "all", "--fs", "zfs", "--dry-run", SAMPLE_IMAGE],
        capture_output=True,
        text=True,
        check=False,
    )  # noqa: S603, S607
    assert both.returncode == 0, both.stderr
    assert "mode=all fs=zfs" in both.stdout
    for token in (
        "KBHS0",
        "KBHS1",
        "KBSYSM0",
        "KBSYSM1",
        "stage: hotswap",
        "stage: Q135",
        "stage: Q136",
        "stage: Q137",
    ):
        assert token in both.stdout, token


def test_drills_script_covers_real_hotswap_and_q135_q137_primitives() -> None:
    text = DRILLS_SH.read_text(encoding="utf-8")
    for required in (
        "zpool offline",
        "/sys/block/$k1/device/delete",
        "device_del hs1",
        "device_add scsi-hd,drive=drive_hs2",
        "/sys/class/scsi_host/host*/scan",
        "system_disk_start",
        "put_in_place",
        "take_out",
        "kiboto-one-disk",
        "system_disk_measure",
        "system_disk_home",
        "efibootmgr",
        "--bootnext",
        "system_reset",
        "kiboto-reset.service",
    ):
        assert required in text, f"missing drill primitive: {required}"


def test_nightly_workflow_and_drills_script_isolation_and_mode() -> None:
    nightly_text = NIGHTLY_YML.read_text(encoding="utf-8")
    for forbidden in ("os_image", "KB_ISO_ROOT", "os-image", "KIBOTO_OS_ROOT"):
        assert forbidden not in nightly_text, f"os-nightly.yml must not reference {forbidden}"
    assert os.access(DRILLS_SH, os.X_OK), "scripts/os_kvm_drills.sh should be executable"


def _extract_between(text: str, start_marker: str, end_marker: str) -> str:
    start = text.index(start_marker) + len(start_marker)
    end = text.index(end_marker, start)
    return text[start:end]


def test_q135_and_q136_subvolume_exclusions_and_prefix_against_real_backend() -> None:
    from backend.services import boot_environments, system_disk_home, system_disk_measure, system_disk_start

    text = DRILLS_SH.read_text(encoding="utf-8")
    assert boot_environments.BOOT_ENV_PREFIX == "kiboto-pre-"
    assert "btrfs subvolume snapshot -r /mnt/kb-q135/@rootfs /mnt/kb-q135/@kiboto-pre-20260101" in text
    assert "btrfs subvolume create /mnt/kb-q135/.kiboto-move" in text
    assert 's.startswith(\\"@kiboto-pre-\\")' in text
    assert 's.put_in_place(set(), \\"/opt/kiboto\\", \\"/var/lib/kiboto\\")' in text
    assert 's.put_in_place(set(), \\"/opt/kiboto/current\\"' not in text

    hook = system_disk_start.hook_text("/opt/kiboto", "/var/lib/kiboto")
    assert "/opt/kiboto/current/venv/bin/python" in hook
    assert "/current/current" not in hook

    listing = "\n".join(
        [
            "ID 256 gen 10 top level 5 path @rootfs",
            "ID 257 gen 10 top level 5 path @docker",
            "ID 258 gen 11 top level 5 path @kiboto-pre-20260101",
            "ID 259 gen 12 top level 5 path .kiboto-move",
        ]
    )
    assert system_disk_measure._roots(listing) == ["@docker", "@rootfs"]
    assert sorted(system_disk_home.subvolumes(listing)) == ["@docker", "@rootfs"]


def test_embedded_q137_script_executes_real_system_reset_rollback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from backend.services import boot_environments

    text = DRILLS_SH.read_text(encoding="utf-8")
    assert "PYTHONPATH=/opt/kiboto/current DATA_DIR=/var/lib/kiboto ./venv/bin/python /tmp/kb-drill-q137.py" in text
    assert 'mounts="/proc/self/mountinfo"' in text

    # Avoid probing the unprivileged test container rootfs (btrfs loop mount fails without CAP_SYS_ADMIN)
    monkeypatch.setattr(
        boot_environments,
        "detect_root_layout",
        lambda: {"root_fs": "ext4", "started_from_copy": False},
    )
    q137_src = _extract_between(text, "$SSH \"cat > /tmp/kb-drill-q137.py\" <<'Q137_PY'\n", "\nQ137_PY")
    exec(compile(q137_src, "kb-drill-q137.py", "exec"), {"__name__": "__main__"})  # noqa: S102
    assert "Q137 rollback verified" in capsys.readouterr().out


def test_embedded_hmp_helper_drains_large_echo_and_detects_errors(tmp_path: Path) -> None:
    import socket
    import threading

    text = DRILLS_SH.read_text(encoding="utf-8")
    assert 'hmp_check "monitor: drive_add drive_hs2 + device_add scsi-hd hs2 (serial=KBHS2)"' in text
    assert 'hmp_check "monitor: device_del hs1"' in text
    assert 'hmp_check "monitor: device_del sysm1"' in text

    hmp_src = _extract_between(text, 'docker exec "$NAME" python3 -c \'\n', '\n\' "$@"')

    def _run_hmp(reply_chunks: list[bytes], cmd: str) -> subprocess.CompletedProcess[str]:
        sock_path = tmp_path / f"mon-{abs(hash(cmd)) % 100000}.sock"
        if sock_path.exists():
            sock_path.unlink()
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(str(sock_path))
        srv.listen(1)

        def serve() -> None:
            conn, _ = srv.accept()
            with conn:
                conn.sendall(b"QEMU 9.2.0 monitor - type 'help' for more information\r\n(qemu) ")
                conn.recv(4096)
                for chunk in reply_chunks:
                    conn.sendall(chunk)
            srv.close()

        t = threading.Thread(target=serve, daemon=True)
        t.start()
        env = {**os.environ, "KB_HMP_SOCK": str(sock_path)}
        res = subprocess.run(
            [shutil.which("python3") or "python3", "-c", hmp_src, cmd],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )  # noqa: S603
        t.join(timeout=5)
        return res

    # Multi-chunk >8 KiB echo drained until "(qemu) " prompt -> succeeds
    ok = _run_hmp([b"x" * 5000, b"y" * 5000 + b"\r\nOK\r\n(qemu) "], "device_add scsi-hd")
    assert ok.returncode == 0, ok.stderr
    assert "OK" in ok.stdout

    # HMP "Error:" response -> fails non-zero and prints diagnostic
    bad = _run_hmp([b"Error: Device 'hs2' could not be added\r\n(qemu) "], "device_add bad")
    assert bad.returncode != 0
    assert "Error: Device 'hs2' could not be added" in bad.stdout


def test_nightly_workflow_clean_steps_without_unused_buildx() -> None:
    wf = _load_yaml(NIGHTLY_YML)
    iso_uses = [str(s.get("uses", "")) for s in wf["jobs"]["os-iso-btrfs-luks"]["steps"]]
    assert not any("setup-buildx-action" in u for u in iso_uses)
