"""Guest service for signed_update_drill.py. Install only in the isolated synthetic VM."""

import hashlib
import json
import os
import signal
import subprocess
import time
import urllib.request
from pathlib import Path

PORT = Path("/dev/virtio-ports/org.kiboto.drill")
PREFIX = Path("/opt/kiboto")
CURRENT = PREFIX / "current"
DATA = Path("/var/lib/kiboto")
PROBE = DATA / "drill-sentinel.txt"
SWITCH = PREFIX / "switching.json"
GUARD = PREFIX / "restoring.json"


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def bundle(role, meta):
    """Copy only the signed byte count. The virtual drive is padded to a sector boundary."""
    path = Path("/root") / f"drill-{role}.tar.zst"
    left = meta["size"]
    digest = hashlib.sha256()
    with open(f"/dev/disk/by-id/virtio-LAB{role}", "rb") as src, path.open("wb") as dst:
        while left > 0:
            block = src.read(min(left, 1 << 20))
            require(block, "short bundle")
            digest.update(block)
            dst.write(block)
            left -= len(block)
    require(digest.hexdigest() == meta["sha256"], "bundle digest mismatch")
    return path


def require_startup_blocked():
    """Read the manager's loaded conditions, including overrides, without trying to start the app."""
    unit = "/org/freedesktop/systemd1/unit/kiboto_2eservice"
    command = [
        "busctl",
        "--json=short",
        "get-property",
        "org.freedesktop.systemd1",
        unit,
        "org.freedesktop.systemd1.Unit",
        "Conditions",
    ]
    conditions = json.loads(subprocess.check_output(command, text=True, timeout=10))["data"]
    # Trigger conditions are ORed. An additional trigger could let the service start.
    triggers = {(kind, negate, path) for kind, trigger, negate, path, _ in conditions if trigger}
    expected = {("ConditionPathExists", True, str(path)) for path in (SWITCH, GUARD)}
    require(triggers == expected and SWITCH.exists() and GUARD.exists(), "missing startup protection")
    state = subprocess.check_output(
        ["systemctl", "show", "--property=ActiveState", "--value", "kiboto.service"], text=True, timeout=10
    )
    require(state.strip() == "inactive", "web service not stopped")


def settled(nu, meta, result, sentinel):
    from backend import door

    deadline = time.monotonic() + 1200
    while SWITCH.exists() or GUARD.exists() or nu._health_status(8082) != "ok":
        require(time.monotonic() < deadline, "recovery timeout")
        time.sleep(2)
    with urllib.request.urlopen("http://127.0.0.1:8082/api/health", timeout=5) as response:  # noqa: S310
        web = json.load(response)
    require(web.get("status") == "ok" and web.get("version") == meta["tag"][1:], "wrong web release")
    # This guest service runs from the selected release at each boot. Require its actual
    # door.version reply even if the normal updater considers the root service optional.
    require(door.wait_open(timeout=60) and door.current(), "missing or mismatched root service")
    require(nu.version_of(str(CURRENT)) == tuple(map(int, meta["tag"][1:].split("."))), "wrong release")
    if result:
        require(json.loads((DATA / "update_result.json").read_text())["result"] == result, "wrong result")
        require(PROBE.read_text() == sentinel, "wrong data")
    # Verify the installed updater against the corresponding signed archive, even on the first boot.
    role = "source" if result in ("", "reverted") else "target"
    path = bundle(role, meta)
    for name in ("backend/__init__.py", "backend/services/native_update.py", "backend/services/data_snapshot.py"):
        expected = subprocess.check_output(["tar", "--zstd", "-xOf", str(path), name], timeout=300)
        require(expected == (CURRENT / name).read_bytes(), "installed code mismatch")
    path.unlink()


def mark(value):
    PROBE.write_text(value)
    os.chown(PROBE, DATA.stat().st_uid, DATA.stat().st_gid)


def run(port, request):
    from backend.services import native_bundle
    from backend.services import native_update as nu

    source, target, phase = request["source"], request["target"], request["phase"]
    old, new = source["tag"], target["tag"]
    point_at = nu.point_at

    def stop(message):
        os.sync()
        port.write((message + "\n").encode())
        while True:
            signal.pause()  # only the parent QEMU process is killed

    def switch(rel, prefix):
        note = json.loads(SWITCH.read_text())
        require(note["kind"] == phase and note["to"] == rel and note["restore"], "wrong checkpoint")
        require(str(CURRENT.resolve()) == note["from"], "unexpected release before switch")
        if phase == "update":
            point_at(rel, prefix)
            require(str(CURRENT.resolve()) == rel, "switch did not happen")
            stop("cut after update switch")
        require(note["data_changed"] and GUARD.exists() and PROBE.read_text() == old, "restore incomplete")
        require_startup_blocked()
        stop("cut during revert before switch")

    if phase == "update":
        settled(nu, source, "", "")
        require(not PROBE.exists(), "expected a fresh fixture")
        mark(old)
        asset = native_bundle.Fetched(str(bundle("target", target)), target["sha256"], new)
        with nu._update_lock(str(PREFIX)) as lock:
            nu._one_at_a_time(nu._run)
            if hasattr(nu, "data_key_first"):  # introduced after the 2.1.6 source release
                nu.data_key_first(str(DATA))
            nu._room_for_an_update(str(PREFIX))
            rel = nu.prepare("", new[1:], bundle=asset, older_ok=False)
            nu._hand_over(lock)
        nu.point_at = switch
        nu.apply(rel, str(DATA), 8082)
        raise RuntimeError("update missed checkpoint")
    if phase == "verify":
        settled(nu, source, "reverted", old)
        stop("original release healthy")
    require(phase in ("back", "recover"), "unknown step")
    if phase == "back":
        settled(nu, target, "updated", old)
        mark(new)
        nu.point_at = switch
    else:
        settled(nu, target, "not_reverted", new)
    snap = nu._newest_way_back(str(DATA), str(PREFIX))
    require(snap and snap["from_release"] == Path((PREFIX / "previous").read_text().strip()).name, "wrong copy")
    os.environ[nu.CHECKED_RELEASE] = snap["from_release"]
    result = nu.back(snap["path"], str(DATA), 8082)
    require(phase == "recover" and result == "reverted" and PROBE.read_text() == old, "revert failed")
    stop("recovered candidate and completed revert")


def main():
    require(PORT.exists() and os.geteuid() == 0, "guest service only")
    require(Path("/sys/class/dmi/id/product_serial").read_text().strip() == "KIBOTO-DISPOSABLE", "wrong VM")
    require(subprocess.check_output(["systemd-detect-virt", "--vm"], text=True).strip() == "qemu", "expected TCG")
    with PORT.open("r+b", buffering=0) as port:
        port.write(b"ready\n")
        try:
            run(port, json.loads(port.readline(4096)))
        except Exception:
            port.write(b"failed\n")
            raise


if __name__ == "__main__":
    main()
