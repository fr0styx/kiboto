"""VMs rebuild: the disk tool runner (progress, errors, cancel) and the start with the NAS in order,
each machine after its wait."""

import sys
import time

import pytest

from backend.services import vm_qemu, vm_tools


def test_run_reports_qemu_img_progress():
    seen = []
    script = "import sys,time\nfor p in (10.0, 55.5, 100.0):\n    sys.stdout.write('    (%.2f/100%%)\\r' % p); sys.stdout.flush()\n"
    out = vm_tools.run([sys.executable, "-c", script], timeout=30, on_progress=seen.append)
    assert seen and seen[-1] == 100.0 and "(55.50/100%)" in out


def test_run_says_why_a_tool_failed():
    with pytest.raises(vm_tools.ToolError, match="no such image"):
        vm_tools.run(
            [sys.executable, "-c", "import sys; sys.stderr.write('no such image\\n'); sys.exit(1)"], timeout=30
        )


def test_run_can_be_cancelled():
    started = time.monotonic()
    with pytest.raises(vm_tools.ToolError, match="cancelled"):
        vm_tools.run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=60, cancelled=lambda: True)
    assert time.monotonic() - started < 10


def test_convert_builds_the_qemu_img_command():
    got = []
    vm_tools.convert(
        "/a.qcow2",
        "/b.qcow2",
        "qcow2",
        src_fmt="qcow2",
        snapshot="kb-1",
        share=True,
        runner=lambda argv, **kw: got.append(argv),
    )
    assert got[0][1:] == [
        "convert",
        "-p",
        "-U",
        "-f",
        "qcow2",
        "-l",
        "snapshot.name=kb-1",
        "-O",
        "qcow2",
        "/a.qcow2",
        "/b.qcow2",
    ]


def test_machines_start_with_the_nas_in_order_after_their_wait(monkeypatch):
    import backend.api.vms as vms_api
    import backend.main as main
    from backend.services import vm_host

    vm_qemu._save_vms(
        [
            {
                "id": "vm-2",
                "name": "second",
                "state": "stopped",
                "autostart": True,
                "autostart_order": 2,
                "autostart_delay_s": 45,
            },
            {"id": "vm-1", "name": "first", "state": "stopped", "autostart": True, "autostart_order": 1},
            {"id": "vm-0", "name": "never", "state": "stopped", "autostart": False},
        ]
    )
    slept, started = [], []
    monkeypatch.setattr(time, "sleep", lambda s: slept.append(s))
    monkeypatch.setattr(vm_qemu, "adopt_running", lambda: [])
    monkeypatch.setattr(vms_api, "_start_qemu", lambda vm, port: started.append(vm["id"]) or (True, None))
    monkeypatch.setattr(vm_host, "start_refusal", lambda *a, **k: "")
    main.autostart_vms()
    assert started == ["vm-1", "vm-2"] and 45 in slept
