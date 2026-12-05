"""The full new-drive check (burn-in): everything a new drive should go through before it holds data.

In order: what the drive says about itself (its SMART counters), its own long self-test, a read of
its whole surface from this side (drive_check.read_surface), on Kiboto OS and only when chosen a
write pass that erases it (drive_write_pass), a second long self-test, and the counters again.
Then one result: "Ready to use", or "Return it" when any of these grew (5 moved sectors,
187 errors the drive could not correct, 197 sectors waiting to be moved, 198 sectors it could not
read; on an NVMe drive its media errors), a self-test failed, or a part could not be read or
written. A growing count of damaged transfers (199) points at the cable or the bay and is said
beside the result. The result is kept as a certificate in the drive's history.

Started by hand only, and only on a drive that is not in use (drive_check.in_use): never on a
drive in a pool, mounted, built on, or the system's own. Only this drive is read or woken. It runs
in the background and outlives the page; stopping pauses it where it is, and a paused check (also
one that a restart of Kiboto interrupted) is resumed by hand from the same step and place. One
drive is checked at a time per drive, and at most drive_check.MAX_AT_ONCE checks of any kind run."""

import json
import os
import threading
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.services import drive_check, drive_write_pass
from backend.state import Z_STATE

RUNS_FILE = os.path.join(DATA_DIR, "drive_burn_in.json")  # checks going or paused, by serial number
CERTS_FILE = os.path.join(DATA_DIR, "drive_certificates.json")  # finished checks, by serial number
CERTS_KEPT = 10
CERTS_SHOWN = 3
STEPS_READ = ["smart_before", "test_1", "read", "test_2", "smart_after"]
STEPS_ERASE = ["smart_before", "test_1", "read", "write", "verify", "test_2", "smart_after"]
GROWTH_RETURNS = ("5", "187", "197", "198", "media_errors")
CABLE = "199"
POLL_SECS = 60.0  # how often a running self-test is looked at
SAVE_SECS = 30.0  # how often progress is written down (a restart resumes from there)
TEST_TRIES = 3  # a self-test the drive broke off itself is started again, this many times in all
TEST_UNHEARD_SECS = 3 * 3600  # a test that ended without a recorded result: given up after this
GUESS_BPS = 150e6  # speed assumed for the time estimate before the first measurement
GUESS_TEST_MINS = 24 * 60

_LOCK = threading.Lock()
_ACTIVE: dict[str, dict[str, Any]] = {}  # serial -> the run going now (with its stop event)


# --- the record -----------------------------------------------------------------------------------
def _public(run: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in run.items() if k not in ("stop", "thread")}


def stored() -> dict[str, dict[str, Any]]:
    """The checks written down: going or paused. One that says it is going but runs nowhere was
    interrupted (a restart of Kiboto): it is paused."""
    data = read_json(RUNS_FILE, {})
    runs = {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}
    with _LOCK:
        going = {k: _public(r) for k, r in _ACTIVE.items()}
    for key, run in runs.items():
        if key in going:
            runs[key] = going[key]
        elif run.get("state") == "running":
            runs[key] = {**run, "state": "paused", "why": "restart"}
    return {**going, **runs}


@json_locked(lambda *a, **k: RUNS_FILE)
def _save(run: dict[str, Any]) -> None:
    data = read_json(RUNS_FILE, {})
    data = data if isinstance(data, dict) else {}
    data[run["key"]] = _public(run)
    atomic_write_json(RUNS_FILE, data)


@json_locked(lambda *a, **k: RUNS_FILE)
def _drop(key: str) -> None:
    data = read_json(RUNS_FILE, {})
    if isinstance(data, dict) and key in data:
        del data[key]
        atomic_write_json(RUNS_FILE, data)


def certificates() -> dict[str, list[dict[str, Any]]]:
    data = read_json(CERTS_FILE, {})
    if not isinstance(data, dict):
        return {}
    return {k: [c for c in v if isinstance(c, dict)] for k, v in data.items() if isinstance(v, list)}


@json_locked(lambda *a, **k: CERTS_FILE)
def _keep_certificate(key: str, cert: dict[str, Any]) -> None:
    data = certificates()
    data[key] = [cert, *data.get(key, [])][:CERTS_KEPT]
    atomic_write_json(CERTS_FILE, data)


def is_running(dev: str) -> bool:
    with _LOCK:
        return any(r["dev"] == dev for r in _ACTIVE.values())


def running_count() -> int:
    with _LOCK:
        return len(_ACTIVE)


def running_devs() -> list[str]:
    """The drives full checks read now (drive_check.start counts them towards its limit)."""
    with _LOCK:
        return [r["dev"] for r in _ACTIVE.values()]


def busy_among(paths: list[str]) -> list[str]:
    """Those of `paths` (device paths or names) that a new-drive check or a full check works now:
    never made a pool, added or rebuilt onto meanwhile (OS9-STORAGE-9). Mid-pass such a drive holds
    only the pattern, so it looks blank."""
    busy = set(drive_check.active()) | set(running_devs())
    return [p for p in paths if os.path.basename(os.path.realpath(p)) in busy]


# --- the drive's own counters ---------------------------------------------------------------------
def snapshot_from(doc: dict[str, Any]) -> dict[str, Any]:
    """What is compared before and after, from smartctl's JSON: the counters that decide, the
    drive's own verdict, and how long it says its long self-test takes."""
    from backend import drive_health

    r = drive_health.read_smartctl(doc)
    attrs = r.get("attributes") or {}
    counts: dict[str, int] = {str(aid): int(attrs[aid]["raw"]) for aid in (5, 187, 197, 198, 199) if aid in attrs}
    nv = r.get("nvme") or {}
    if nv:
        counts["media_errors"] = int(nv.get("media_errors") or 0)
        counts["critical_warning"] = int(nv.get("critical_warning") or 0)
    minutes = (((doc.get("ata_smart_data") or {}).get("self_test") or {}).get("polling_minutes") or {}).get("extended")
    return {
        "serial": str(r.get("serial") or ""),
        "model": str(r.get("model") or ""),
        "power_on_hours": r.get("power_on_hours"),
        "temp_c": r.get("temp_c"),
        "smart_passed": r.get("smart_passed"),
        "counts": counts,
        "test_minutes": int(minutes) if isinstance(minutes, int) and minutes > 0 else None,
        "taken": time.time(),
    }


def snapshot(dev: str) -> dict[str, Any]:
    """The drive's counters now (it is awake: it is being checked). Read-only smartctl flags, through
    the door where it runs."""
    from backend.hardware import disks, smart_read

    nvme = dev.startswith("nvme")
    args = ["-x", "-j", "-d", disks._get_smart_device_type(dev, nvme), disks._resolve_dev_path(dev)]
    r = smart_read.run(args, timeout=30)
    try:
        doc = json.loads(r.stdout) if (r.stdout or "").lstrip().startswith("{") else {}
    except ValueError:
        doc = {}
    return snapshot_from(doc if isinstance(doc, dict) else {})


# --- the result -----------------------------------------------------------------------------------
def _reason(key: str, **params: Any) -> dict[str, Any]:
    return {"key": key, "params": params}


def result(run: dict[str, Any]) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    """("ready" or "return", why it should go back, notes beside the result)."""
    before = (run.get("before") or {}).get("counts") or {}
    after = (run.get("after") or {}).get("counts") or {}
    reasons = [
        _reason(f"grew_{k}", before=before[k], after=after[k])
        for k in GROWTH_RETURNS
        if k in before and k in after and after[k] > before[k]
    ]
    if after.get("critical_warning"):
        reasons.append(_reason("nvme_warning", value=after["critical_warning"]))
    if (run.get("after") or {}).get("smart_passed") is False:
        reasons.append(_reason("smart_failed"))
    reasons += [
        _reason("test_failed", lba=t.get("lba", "-")) for t in run.get("tests") or [] if t["result"] == "failed"
    ]
    if (run.get("read") or {}).get("unreadable"):
        reasons.append(_reason("unreadable", count=run["read"]["unreadable"]))
    if (run.get("write") or {}).get("errors"):
        reasons.append(_reason("write_errors", count=run["write"]["errors"]))
    verify = run.get("verify") or {}
    if verify.get("errors") or verify.get("mismatched"):
        reasons.append(_reason("verify_errors", count=verify.get("errors", 0) + verify.get("mismatched", 0)))
    notes = []
    if CABLE in before and CABLE in after and after[CABLE] > before[CABLE]:
        notes.append(_reason("cable", count=after[CABLE] - before[CABLE]))
    return ("return" if reasons else "ready"), reasons, notes


def decided(run: dict[str, Any]) -> bool:
    """Whether what was found already means "Return it", so the hours left are not spent."""
    probe = {**run, "before": {}, "after": {}}
    return result(probe)[0] == "return"


# --- time ------------------------------------------------------------------------------------------
def _step_secs(run: dict[str, Any], step: str, done: float) -> float:
    """About how long `step` still takes, `done` (0..1) of it being behind it."""
    if step.startswith("smart"):
        return 30.0
    if step.startswith("test"):
        mins = (run.get("before") or {}).get("test_minutes") or GUESS_TEST_MINS
        return mins * 60 * (1 - done)
    speed = (run.get("speeds") or {}).get(step) or (run.get("speeds") or {}).get("read") or GUESS_BPS
    return run["size_bytes"] * (1 - done) / speed


def estimate(run: dict[str, Any]) -> float:
    """Seconds until the whole check ends, from the drive's own test time and the speeds measured."""
    steps, at = run["steps"], run["step"]
    if at >= len(steps):
        return 0.0
    left = _step_secs(run, steps[at], min(1.0, max(0.0, (run.get("step_pct") or 0) / 100)))
    return left + sum(_step_secs(run, s, 0.0) for s in steps[at + 1 :])


def _progress(run: dict[str, Any], pct: float, speed: float | None = None) -> None:
    run["step_pct"] = round(pct, 1)
    if speed:
        run.setdefault("speeds", {})[run["steps"][run["step"]]] = speed
    run["eta_secs"] = round(estimate(run))
    if time.time() - run.get("saved", 0) >= SAVE_SECS:
        run["saved"] = time.time()
        _save(run)


def _too_hot(run: dict[str, Any]) -> bool:
    temp = drive_check.temperature(run["dev"])
    if temp is not None and temp >= drive_check.heat_limit(run["dev"]):
        _pause(run, "too_hot", temp=round(temp))
        return True
    return False


def _pause(run: dict[str, Any], why: str, **params: Any) -> None:
    run["state"], run["why"], run["why_params"] = "paused", why, params


# --- the steps ------------------------------------------------------------------------------------
def _step_smart(run: dict[str, Any]) -> None:
    snap = snapshot(run["dev"])
    if run.get("serial") and snap.get("serial") and snap["serial"] != run["serial"]:
        _pause(run, "other_drive")  # its /dev name belongs to another drive now
        return
    run["before" if run["steps"][run["step"]] == "smart_before" else "after"] = snap


def _step_read(run: dict[str, Any]) -> None:
    """The whole surface read from this side, from where it stopped (drive_check.read_surface)."""
    kept = run.get("read") or {}
    live = {
        "dev": run["dev"],
        "size_bytes": run["size_bytes"],
        "stop": run["stop"],
        "read_bytes": run.get("offset", 0),
        "unreadable": kept.get("unreadable", 0),
        "bad_places": list(kept.get("bad_places") or []),
        "slowest_bps": kept.get("slowest_bps"),
        "speed_bps": 0.0,
        "eta_secs": None,
        "state": "running",
        "why": "",
    }

    def sync() -> None:
        run["offset"] = live["read_bytes"]
        run["read"] = {k: live[k] for k in ("unreadable", "bad_places", "slowest_bps")}
        _progress(run, 100 * live["read_bytes"] / max(1, run["size_bytes"]), live["speed_bps"])

    drive_check.read_surface(live, os.path.join(drive_check.DEV_DIR, run["dev"]), sync)
    sync()
    if live["state"] == "stopped":
        _pause(run, "stopped")
    elif live["state"] == "too_hot":
        _pause(run, "too_hot", temp=live["why"])


def _step_pass(run: dict[str, Any]) -> None:
    """The pattern written over the drive, or read back and compared, span by span: each span
    through the host door where it runs, which checks the drive again every time."""
    from backend import door

    phase, size = run["steps"][run["step"]], run["size_bytes"]
    tally = run.setdefault(phase, {"errors": 0, "mismatched": 0, "bad": []})
    while run.get("offset", 0) < size:
        if run["stop"].is_set():
            return _pause(run, "stopped")
        if _too_hot(run):
            return None
        began, start = time.time(), run.get("offset", 0)
        try:
            got = door.via(
                "drive_check.write_span",
                drive_write_pass.span,
                dev=run["dev"],
                start=start,
                length=min(drive_write_pass.SPAN, size - start),
                phase=phase,
                confirm=run.get("confirm", ""),
            )
        except ValueError as e:  # refused: the drive is no longer one that may be erased
            return _pause(run, drive_write_pass.refusal_key(e) or "refused")
        if int(got["done"]) <= 0:  # ended before it wrote anything: another span holds the drive
            return _pause(run, "still_writing")
        tally["errors"] += int(got["errors"])
        tally["mismatched"] += int(got["mismatched"])
        tally["bad"] = (tally["bad"] + list(got["bad"]))[:50]
        run["offset"] = start + int(got["done"])
        _progress(run, 100 * run["offset"] / size, int(got["done"]) / max(time.time() - began, 1e-3))
        if decided(run):
            return None
    return None


def _test_going(dev: str) -> bool:
    """Whether the drive runs a self-test now. One Kiboto did not start (or started before a
    restart) is handed to the self-test watcher, which records how it ends."""
    from backend.hardware import disks

    if dev in Z_STATE.smart.snapshot("active_tests"):
        return True
    detail = disks.read_smart_detail(dev, True)
    if not ((detail.get("self_test_progress") or {}) if isinstance(detail, dict) else {}).get("in_progress"):
        return False
    Z_STATE.smart.start_test(
        dev,
        {
            "dev": dev,
            "test_type": "long",
            "start_time": time.time(),
            "start_temp": drive_check.temperature(dev),
            "model": detail.get("model") or "Disk",
            "serial": detail.get("serial") or "Unknown",
            "is_nvme": dev.startswith("nvme"),
            "expected_minutes": 20,
            "last_pct": 0,
        },
    )
    return True


def _test_result(dev: str, since: float | None) -> dict[str, Any] | None:
    """How the long self-test started at `since` ended, from the self-test history, or None."""
    from backend.db import get_latest_smart_test_result

    if not since:
        return None
    row = get_latest_smart_test_result(dev) or {}
    if not row or row.get("test_type") != "long" or float(row.get("ts") or 0) < since - 5:
        return None
    status = str(row.get("status") or "").upper()
    word = {"PASSED": "passed", "FAILED": "failed"}.get(status, "aborted")
    return {"result": word, "lba": str(row.get("lba_first_error") or "-")}


def _begin_test(run: dict[str, Any]) -> bool:
    from backend.hardware import disks

    res = disks.run_disk_smart_test(run["dev"], "long")
    if not res.get("success"):
        return False
    run["test_begun"], run["unheard_since"] = time.time(), None
    return True


def _abort_test(dev: str) -> None:
    from backend.hardware import disks

    disks.run_disk_smart_test(dev, "abort")


def _step_test(run: dict[str, Any]) -> None:
    """The drive's own long self-test: started (or found running after a restart), waited for
    without reading anything else, and its result taken from the self-test history."""
    dev, step = run["dev"], run["steps"][run["step"]]
    if _test_going(dev):
        run["test_begun"] = run.get("test_begun") or time.time()
    elif _test_result(dev, run.get("test_begun")) is None and not _begin_test(run):
        run.setdefault("tests", []).append({"step": step, "result": "not_run", "lba": "-"})
        return  # the drive would not start one: the check goes on, and the certificate says so
    while True:
        if run["stop"].is_set():
            _abort_test(dev)
            return _pause(run, "stopped")
        if _too_hot(run):
            return _abort_test(dev)
        going = Z_STATE.smart.snapshot("active_tests").get(dev)
        found = None if going else _test_result(dev, run.get("test_begun"))
        if going:
            _progress(run, float(going.get("last_pct") or 0))
        elif found is None:
            run["unheard_since"] = run.get("unheard_since") or time.time()
            if time.time() - run["unheard_since"] >= TEST_UNHEARD_SECS:
                return _pause(run, "test_unknown")
        elif found["result"] == "aborted":
            run["test_tries"] = run.get("test_tries", 0) + 1
            if run["test_tries"] >= TEST_TRIES:
                return _pause(run, "test_aborted")
            if not _begin_test(run):
                return _pause(run, "test_aborted")
        else:
            run.setdefault("tests", []).append({"step": step, **found})
            return None
        run["stop"].wait(POLL_SECS)


STEP_FUNCS = {
    "smart_before": _step_smart,
    "test_1": _step_test,
    "read": _step_read,
    "write": _step_pass,
    "verify": _step_pass,
    "test_2": _step_test,
    "smart_after": _step_smart,
}


def _next(run: dict[str, Any]) -> None:
    """On to the next step; straight to the last reading once the drive is known to go back."""
    steps, at = run["steps"], run["step"]
    if decided(run) and "smart_after" in steps[at + 1 :]:
        run["skipped"] = steps[at + 1 : steps.index("smart_after")]
        run["step"] = steps.index("smart_after")
    else:
        run["step"] = at + 1
    run.update(offset=0, step_pct=0, test_begun=None, test_tries=0, unheard_since=None, saved=time.time())
    run["eta_secs"] = round(estimate(run))
    _save(run)


def _run(run: dict[str, Any]) -> None:
    try:
        while run["state"] == "running" and run["step"] < len(run["steps"]):
            STEP_FUNCS[run["steps"][run["step"]]](run)
            if run["state"] == "running":
                _next(run)
        if run["state"] == "running":
            _finish(run)
    except (OSError, RuntimeError) as e:  # the drive is gone or stopped answering: paused, to resume or discard
        # through the host door both come back as a RuntimeError (door.DoorError): a drive that
        # dropped out or failed there, or a span whose answer did not come in time. A span the door
        # may still be writing is asked to end by the next one before it writes (drive_write_pass).
        logger.warning("[DriveCheck] the new-drive check of %s stopped: %s", run["dev"], e)
        _pause(run, "stopped_answering", error=(getattr(e, "strerror", None) or str(e))[:200])
    finally:
        # written down before it leaves the running list: in between, stored() would take a run the
        # file still calls "running" for one a restart interrupted
        if run["state"] == "paused":
            _save(run)
        with _LOCK:
            _ACTIVE.pop(run["key"], None)
        if run["state"] == "paused" and run["why"] != "stopped":
            _tell(run, "burn_in_paused", "warning")


# --- the end: result, certificate, activity log ---------------------------------------------------
STEP_EN = {
    "smart_before": "SMART counters",
    "test_1": "long self-test",
    "read": "full read",
    "write": "pattern written (drive erased)",
    "verify": "pattern read back",
    "test_2": "second long self-test",
    "smart_after": "SMART counters again",
}
REASON_EN = {
    "grew_5": "moved (reallocated) sectors grew from {before} to {after}",
    "grew_187": "errors the drive could not correct grew from {before} to {after}",
    "grew_197": "sectors waiting to be moved grew from {before} to {after}",
    "grew_198": "sectors it could not read grew from {before} to {after}",
    "grew_media_errors": "media errors grew from {before} to {after}",
    "nvme_warning": "the drive raised a critical warning ({value})",
    "smart_failed": "the drive reports itself as failing",
    "test_failed": "a long self-test failed (first bad block {lba})",
    "unreadable": "{count} places could not be read",
    "write_errors": "{count} places could not be written",
    "verify_errors": "{count} places did not read back what was written",
    "cable": "{count} transfers were damaged on the way: reseat the cable or try another bay",
}


def certificate_text(cert: dict[str, Any]) -> str:
    """The certificate as plain English lines (the page words it in the reader's language)."""
    fmt = "%Y-%m-%d %H:%M"
    lines = [
        "Kiboto new-drive check",
        f"Drive: {cert.get('model') or '?'}, serial {cert.get('serial') or '?'}, {cert['size_bytes'] / 1e12:.2f} TB",
        f"Checked: {time.strftime(fmt, time.localtime(cert['started']))} to "
        f"{time.strftime(fmt, time.localtime(cert['ended']))}",
        "Steps: " + ", ".join(STEP_EN[s] for s in cert["steps"] if s not in cert.get("skipped", [])),
        "Result: " + ("READY TO USE" if cert["result"] == "ready" else "RETURN IT"),
    ]
    lines += [f"- {REASON_EN[r['key']].format(**r['params'])}" for r in cert["reasons"] + cert["notes"]]
    before, after = (cert.get("before") or {}).get("counts", {}), (cert.get("after") or {}).get("counts", {})
    lines += [
        f"Counter {k}: {before.get(k, '-')} before, {after.get(k, '-')} after" for k in sorted(set(before) | set(after))
    ]
    lines += [f"Self-test ({STEP_EN.get(t['step'], t['step'])}): {t['result']}" for t in cert.get("tests") or []]
    return "\n".join(lines)


def _finish(run: dict[str, Any]) -> None:
    verdict, reasons, notes = result(run)
    cert = {
        "id": f"{run['key']}-{int(run['started'])}",
        **{k: run.get(k) for k in ("serial", "model", "dev", "size_bytes", "who", "started", "steps", "erase")},
        "skipped": run.get("skipped") or [],
        "ended": time.time(),
        "result": verdict,
        "reasons": reasons,
        "notes": notes,
        **{k: run.get(k) or {} for k in ("before", "after", "read", "write", "verify")},
        "tests": run.get("tests") or [],
    }
    cert["text"] = certificate_text(cert)
    _keep_certificate(run["key"], cert)
    _drop(run["key"])
    run.update(state="finished", result=verdict, ended=cert["ended"], eta_secs=0)
    _tell(run, f"burn_in_{verdict}", "info" if verdict == "ready" else "warning")


def _tell(run: dict[str, Any], name: str, level: str) -> None:
    from backend.state import add_event, event_text

    english = {
        "burn_in_ready": "The new-drive check of {dev} ended: ready to use.",
        "burn_in_return": "The new-drive check of {dev} ended: return it.",
        "burn_in_paused": "The new-drive check of {dev} paused itself.",
    }[name]
    add_event(
        level,
        "Drive check",
        english.format(dev=run["dev"]),
        event_text(name, dev=run["dev"], model=run.get("model") or "", serial=run.get("serial") or ""),
    )


def timeline_events(serial: str) -> list[dict[str, Any]]:
    """The drive's finished new-drive checks as Drive Health timeline events, newest first."""
    return [
        {
            "ts": int(c.get("ended") or 0),
            "kind": "test",
            "text": "New-drive check: " + ("ready to use" if c.get("result") == "ready" else "return it"),
            "text_key": f"bi.timeline_{'ready' if c.get('result') == 'ready' else 'return'}",
            "params": {},
        }
        for c in certificates().get(serial, [])
    ]


# --- starting, stopping, resuming -----------------------------------------------------------------
def _drive(dev: str) -> str:
    name = drive_check.kernel_name(dev)
    if name is None or drive_check.size_bytes(name) <= 0 or not os.path.exists(os.path.join(drive_check.DEV_DIR, name)):
        raise drive_write_pass.refuse("no_drive", "That drive is not there.")
    return name


def _claim(name: str) -> None:
    why = drive_check.in_use(name)
    if why:
        raise drive_write_pass.refuse(f"in_use_{why}", "This drive is in use, so it is not checked this way.")
    if name in drive_check.active() or is_running(name):
        raise drive_write_pass.refuse("running", "This drive is already being checked.")
    if len(drive_check.active()) + running_count() >= drive_check.MAX_AT_ONCE:
        raise drive_write_pass.refuse("busy", "Two drives are being checked already.")


def _may_erase(name: str, confirm: str) -> None:
    """drive_write_pass.check, in the host door where it runs: probing a drive is root's."""
    from backend import door

    door.via("drive_check.may_erase", drive_write_pass.check, dev=name, confirm=confirm)


def _key(ident: dict[str, str], name: str) -> str:
    return ident.get("serial") or f"dev-{name}"


def _launch(run: dict[str, Any]) -> dict[str, Any]:
    run["stop"] = threading.Event()
    run["saved"] = time.time()
    run["eta_secs"] = round(estimate(run))
    with _LOCK:
        _ACTIVE[run["key"]] = run
    _save(run)
    run["thread"] = threading.Thread(target=_run, args=(run,), daemon=True, name=f"drive-burn-in-{run['dev']}")
    run["thread"].start()
    return _public(run)


def start(dev: str, who: str = "", erase: bool = False, confirm: str = "") -> dict[str, Any]:
    """Starts the full check of a drive that is not in use. `erase`: with the write pass, which
    needs Kiboto OS, an empty drive and its serial number typed (drive_write_pass.check)."""
    name = _drive(dev)
    _claim(name)
    if erase:
        _may_erase(name, confirm)
    ident = drive_write_pass.identity(name)
    key = _key(ident, name)
    if key in stored():
        raise drive_write_pass.refuse("paused", "This drive has a paused check. Resume it or discard it first.")
    now = time.time()
    run: dict[str, Any] = {
        "key": key,
        "dev": name,
        "serial": ident.get("serial", ""),
        "model": ident.get("model", ""),
        "size_bytes": drive_check.size_bytes(name),
        "who": who,
        "erase": bool(erase),
        "confirm": confirm.strip() if erase else "",
        "steps": list(STEPS_ERASE if erase else STEPS_READ),
        "step": 0,
        "offset": 0,
        "step_pct": 0,
        "state": "running",
        "why": "",
        "started": now,
        "tests": [],
    }
    return _launch(run)


def _erasing_still_ahead(run: dict[str, Any]) -> bool:
    return bool(run.get("erase")) and run["step"] <= run["steps"].index("verify")


def erasing_ahead(dev: str) -> bool:
    """Whether resuming this drive's paused check would still erase it, so the question asked
    first is the erasing one. From the records only: nothing is read from the drive."""
    name = drive_check.kernel_name(dev)
    if name is None:
        return False
    run = stored().get(_key(drive_write_pass.identity(name), name))
    return bool(run) and run.get("state") == "paused" and _erasing_still_ahead(run)


def resume(dev: str, who: str = "", confirm: str = "") -> dict[str, Any]:
    """Goes on with this drive's paused check from its step and place. When erasing is still ahead
    or under way, the serial number is typed again and the drive checked again."""
    name = _drive(dev)
    key = _key(drive_write_pass.identity(name), name)
    run = stored().get(key)
    if not run or run.get("state") != "paused":
        raise drive_write_pass.refuse("nothing_paused", "This drive has no paused check.")
    _claim(name)
    if _erasing_still_ahead(run):
        _may_erase(name, confirm)
        run["confirm"] = confirm.strip()
    run.update(dev=name, state="running", why="", why_params={}, resumed_by=who)
    return _launch(run)


def stop(dev: str) -> bool:
    """Pauses the check that runs on this drive; it can be resumed from where it stopped."""
    with _LOCK:
        run = next((r for r in _ACTIVE.values() if r["dev"] == dev), None)
    if run is None:
        return False
    run["stop"].set()
    return True


def discard(key: str) -> bool:
    """Forgets a paused check (also one of a drive that is no longer there)."""
    run = stored().get(key)
    if not run or run.get("state") != "paused":
        return False
    _drop(key)
    return True


# --- what the screen shows ------------------------------------------------------------------------
def _erase_offer(drive: dict[str, Any], ident: dict[str, str]) -> dict[str, Any]:
    """Whether erasing during the check would be offered, from records only (no drive is read)."""
    dev = drive["dev"]
    if not drive.get("free"):
        why = f"in_use_{drive.get('in_use')}"
    elif not drive_write_pass.edition_allows():
        why = "edition"
    elif drive_check.parts(dev) != [dev]:
        why = "partitions"
    elif ident.get("fstype") or ident.get("pttype"):
        why = "signatures"
    elif not drive_write_pass.confirm_word(ident):
        why = "no_identity"
    else:
        word = drive_write_pass.confirm_word(ident)
        return {"ok": True, "why": "", "confirm": word, "confirm_kind": "serial" if ident.get("serial") else "model"}
    return {"ok": False, "why": why}


def annotate(drives: list[dict[str, Any]]) -> None:
    """Adds to each drive of drive_check.view(): its full check (going or paused), its last
    certificates, and whether erasing would be offered."""
    idents = drive_write_pass.identities()
    runs, certs = stored(), certificates()
    for d in drives:
        ident = idents.get(d["dev"]) or {}
        key = _key(ident, d["dev"])
        run = runs.get(key)
        d.update(
            serial=ident.get("serial", ""),
            model=ident.get("model", ""),
            burn_in={k: v for k, v in run.items() if k != "confirm"} if run else None,
            certificates=certs.get(key, [])[:CERTS_SHOWN],
            erase=_erase_offer(d, ident),
        )


def view() -> dict[str, Any]:
    """drive_check.view() with the full check of each drive, and paused checks of drives not here."""
    out = drive_check.view()
    annotate(out["drives"])
    out["orphans"] = orphans(out["drives"])
    return out


def orphans(drives: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Paused checks of drives that are not connected now, so they can be discarded."""
    here = {(d.get("burn_in") or {}).get("key") for d in drives}
    return [{k: v for k, v in r.items() if k != "confirm"} for key, r in stored().items() if key not in here]


def reset_for_tests() -> None:
    """Stops every check and waits for it, so none writes into the next test's files."""
    with _LOCK:
        runs = list(_ACTIVE.values())
        _ACTIVE.clear()
    for run in runs:
        run["stop"].set()
        run["thread"].join(10)
