"""Activity, part B: changes over SMB from Samba's full_audit module, per shared folder; the
settings Samba is given, root's checked copy of them, the reading of its lines, the API."""

import os
import struct
import time

import httpx
import pytest

from backend import places
from backend.services import (
    samba_engine,
    samba_host,
    samba_trusted,
    share_activity,
    share_activity_loop,
    smb_audit,
)
from backend.services.samba_engine import SambaShareConfig, what_changed

SHARE = "/mnt/tank/Docs"


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(share_activity, "_file", lambda: str(tmp_path / "share_activity.json"))
    monkeypatch.setattr(smb_audit, "_pos_file", lambda: str(tmp_path / "pos.json"))
    monkeypatch.setattr(samba_host, "active", lambda: False)
    monkeypatch.setattr(smb_audit, "_host_version", lambda: "Version 4.22.11-Debian")  # no smbd asked
    monkeypatch.setattr(smb_audit, "_container_version", lambda: "4.23.8")
    share_activity._reset_for_tests()
    share_activity_loop._reset_for_tests()
    yield
    share_activity._reset_for_tests()


def line(op, args, user="ann", ip="192.0.2.7", machine="LAPTOP-7", share="Docs", result="ok"):
    return f"  kbaudit|{user}|{ip}|{machine}|{share}|{op}|{result}|{args}"


# --- the lines Samba writes ------------------------------------------------------------------


def test_the_audit_lines_among_samba_log_lines():
    lines = [
        "[2026/12/04 10:15:00.250000,  1] ../../source3/modules/vfs_full_audit.c:1227(do_log)",
        line("mkdirat", f"{SHARE}/New folder"),
        "[2026/12/04 10:15:01.000000,  0] ../../source3/smbd/server.c:1700(main)",
        "  smbd version 4.22.3 started.",
        line("unlinkat", f"{SHARE}/x.txt", result="fail (No such file or directory)"),
        line("renameat", f"{SHARE}/a|b.txt|{SHARE}/c.txt", ip="::ffff:192.0.2.9", machine="192.0.2.9"),
        "2026-12-04T09:15:02.500000000Z [2026/12/04 09:15:02.500000,  1, pid=88, class=full_audit] x(do_log)",
        "2026-12-04T09:15:02.500000000Z   " + line("pwrite_send", f"{SHARE}/big.iso").strip(),
    ]
    events = smb_audit.parse(lines, now=1.0)
    assert [(e["op"], e["user"], e["ip"], e["share"]) for e in events] == [
        ("mkdirat", "ann", "192.0.2.7", "Docs"),
        ("renameat", "ann", "192.0.2.9", "Docs"),
        ("pwrite_send", "ann", "192.0.2.7", "Docs"),
    ]
    assert events[0]["ts"] == time.mktime((2026, 12, 4, 10, 15, 0, 0, 0, -1)) + 0.25
    assert events[2]["ts"] == 1796375702.5  # Docker's own time, UTC
    assert events[1]["args"] == f"{SHARE}/a|b.txt|{SHARE}/c.txt"
    assert smb_audit.parse(["kbaudit|too|few"]) == []


@pytest.mark.parametrize(
    "op,args,recycle,want",
    [
        ("mkdirat", f"{SHARE}/New", False, {"action": "mkdir", "path": f"{SHARE}/New"}),
        (
            "unlinkat",
            f"{SHARE}/a.txt",
            True,
            {"action": "delete", "path": f"{SHARE}/a.txt", "detail": "to the Recycle Bin"},
        ),
        ("unlinkat", "a.txt", False, {"action": "delete_permanent", "path": f"{SHARE}/a.txt"}),
        (
            "renameat",
            f"{SHARE}/a|b.txt|{SHARE}/c.txt",
            False,
            {"action": "rename", "path": f"{SHARE}/a|b.txt", "target": f"{SHARE}/c.txt"},
        ),
        (
            "renameat",
            f"{SHARE}/a.txt|{SHARE}/Sub/a.txt",
            False,
            {"action": "move", "path": f"{SHARE}/a.txt", "target": f"{SHARE}/Sub", "detail": ""},
        ),
        (
            "renameat",
            "a.txt|Sub/b.txt",
            False,
            {"action": "move", "path": f"{SHARE}/a.txt", "target": f"{SHARE}/Sub", "detail": "new name: b.txt"},
        ),
        ("pwrite", f"{SHARE}/a.txt", False, {"action": "write", "path": f"{SHARE}/a.txt"}),
        ("fchmod", f"{SHARE}/a.txt|644", False, {"action": "permissions", "path": f"{SHARE}/a.txt"}),
        ("fchown", f"{SHARE}/a.txt|1000|100", False, {"action": "permissions", "path": f"{SHARE}/a.txt"}),
        ("fset_nt_acl", f"{SHARE}/a.txt", False, {"action": "permissions", "path": f"{SHARE}/a.txt"}),
        ("create_file", f"0x120196|file|create|{SHARE}/n.txt", False, {"action": "create", "path": f"{SHARE}/n.txt"}),
        (
            "create_file",
            f"0x12019f|file|overwrite_if|{SHARE}/n.txt",
            False,
            {"action": "write", "path": f"{SHARE}/n.txt"},
        ),
        ("create_file", f"0x120089|file|open|{SHARE}/film.mkv", False, {"action": "read", "path": f"{SHARE}/film.mkv"}),
        (
            "create_file",
            f"0x80000000|file|open_if|{SHARE}/film.mkv",
            False,
            {"action": "read", "path": f"{SHARE}/film.mkv"},
        ),
        ("create_file", f"0x12019f|file|open|{SHARE}/doc.docx", False, None),  # opened to change: the write says it
        ("create_file", f"0x80|file|open|{SHARE}/a.txt", False, None),  # attributes only
        ("create_file", f"0x100081|dir|open|{SHARE}/Sub", False, None),
        ("create_file", "zz|file|open|x", False, None),
        ("create_file", "0x1|file", False, None),
        ("close", f"{SHARE}/a.txt", False, None),
    ],
)
def test_each_operation_as_a_change(op, args, recycle, want):
    ev = smb_audit.parse([line(op, args)])[0]
    assert smb_audit.change_of(ev, SHARE, recycle) == want


def test_changes_go_to_their_shared_folder(monkeypatch):
    share_activity.put("Docs", SHARE, True, False, ["robot"])
    events = smb_audit.parse(
        [
            line("mkdirat", f"{SHARE}/New"),
            line("unlinkat", f"{SHARE}/old.txt", machine="192.0.2.7"),
            line("mkdirat", f"{SHARE}/Bot", user="robot"),
            line("mkdirat", "/mnt/tank/Music/x", share="Music"),
            line("create_file", f"0x100081|dir|open|{SHARE}"),
        ]
    )
    shares = {"Docs": (SHARE, True)}
    assert smb_audit.record(events, shares.get) == 2
    got = [(r["action"], r["path"], r["device"], r["detail"], r["protocol"]) for r in share_activity._queue]
    assert got == [
        ("mkdir", f"{SHARE}/New", "LAPTOP-7", "", "smb"),
        ("delete", f"{SHARE}/old.txt", "", "to the Recycle Bin", "smb"),
    ]


# --- where the lines are read --------------------------------------------------------------------


def test_the_audit_file_is_read_from_where_it_stopped_through_samba_starting_a_new_one(tmp_path):
    log = tmp_path / "kiboto-files.log"
    log.write_text(line("mkdirat", "/before/start") + "\n")
    assert smb_audit.new_file_lines(str(log)) == []  # the first look: from the end
    with open(log, "a") as f:
        f.write(line("mkdirat", "/a") + "\n" + line("mkdirat", "/half"))
    assert [ln.split("|")[-1] for ln in smb_audit.new_file_lines(str(log))] == ["/a"]
    with open(log, "a") as f:
        f.write("\n" + line("mkdirat", "/b") + "\n")
    os.replace(log, str(log) + ".old")  # Samba's max log size: the old file aside, a new one
    log.write_text(line("mkdirat", "/c") + "\n")
    assert [ln.split("|")[-1] for ln in smb_audit.new_file_lines(str(log))] == ["/half", "/b", "/c"]
    assert smb_audit.new_file_lines(str(log)) == []
    log.write_text("")  # shorter than before: a new file
    assert smb_audit.new_file_lines(str(log)) == []
    assert smb_audit.new_file_lines(str(tmp_path / "none.log")) == []


def _frame(text: str) -> bytes:
    data = text.encode()
    return struct.pack(">BxxxI", 1, len(data)) + data


class FakeDocker:
    def __init__(self, body: bytes, status=200):
        self.body, self.status, self.urls = body, status, []

    def __call__(self, **kw):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get(self, url):
        self.urls.append(url)
        return httpx.Response(self.status, content=self.body)


def test_the_samba_container_log_is_read_through_docker(monkeypatch):
    monkeypatch.setattr(httpx, "HTTPTransport", lambda uds: None)
    assert smb_audit.new_container_lines("abc", "/sock") == []  # the first look: from now on
    t1 = "2030-01-01T00:00:01.000000000Z "
    body = _frame(t1 + line("mkdirat", "/a") + "\n") + _frame(t1 + line("mkdirat", "/b") + "\n")
    docker = FakeDocker(body)
    monkeypatch.setattr(httpx, "Client", docker)
    assert [ln.split("|")[-1] for ln in smb_audit.new_container_lines("abc", "/sock")] == ["/a", "/b"]
    assert "/containers/abc/logs?stdout=1&stderr=1&timestamps=1&since=" in docker.urls[0]
    # Docker gives the second it starts from again: those lines are not counted twice
    t2 = "2030-01-01T00:00:02.000000000Z "
    docker.body = body + _frame(t2 + line("mkdirat", "/c") + "\n")
    assert [ln.split("|")[-1] for ln in smb_audit.new_container_lines("abc", "/sock")] == ["/c"]
    assert docker.urls[-1].endswith("since=1893456001.000000")
    docker.status = 500
    with pytest.raises(RuntimeError):
        smb_audit.new_container_lines("abc", "/sock")


def test_where_smb_can_be_recorded(monkeypatch):
    from backend.hardware.pal.base import PlatformType
    from backend.hardware.pal.detect import StoragePlatformDetector

    monkeypatch.setattr(samba_host, "active", lambda: True)
    assert smb_audit.support() == (True, "")
    monkeypatch.setattr(samba_host, "active", lambda: False)
    monkeypatch.setattr(StoragePlatformDetector, "detect", staticmethod(lambda: PlatformType.UNRAID))
    assert smb_audit.support() == (False, "unraid") and "Unraid" in smb_audit.REASONS["unraid"]
    monkeypatch.setattr(StoragePlatformDetector, "detect", staticmethod(lambda: PlatformType.GENERIC_LINUX))
    caps = type("C", (), {"can_manage_shares": True})()
    monkeypatch.setattr(
        "backend.hardware.pal_storage.get_storage_platform",
        lambda: type("A", (), {"get_capabilities": lambda self: caps})(),
    )
    monkeypatch.setattr("backend.runtime.in_container", lambda: True)
    assert smb_audit.support() == (True, "")  # the Samba container Kiboto drives
    monkeypatch.setattr("backend.runtime.in_container", lambda: False)
    assert smb_audit.support() == (False, "host")
    cov = share_activity_loop.coverage()
    assert cov["smb"]["code"] == "host" and cov["webdav"]["ok"] and not cov["sftp"]["ok"] and not cov["nfs"]["ok"]


# --- what Samba is given -------------------------------------------------------------------------


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr(samba_engine, "SAMBA_CONF_FILE", str(tmp_path / "smb.conf"))
    monkeypatch.setattr(samba_engine, "validate_share", lambda s: None)
    monkeypatch.setattr(samba_engine, "access_lines", lambda share: [])
    monkeypatch.setattr(samba_engine, "_serves_files", lambda: False)
    monkeypatch.setattr(smb_audit, "support", lambda: (True, ""))
    made = samba_engine.SambaEngine.__new__(samba_engine.SambaEngine)
    made._shares = {
        "Docs": SambaShareConfig(name="Docs", path=str(tmp_path / "Docs")),
        "Music": SambaShareConfig(name="Music", path=str(tmp_path / "Music"), recycle_bin=False),
    }
    return made


def test_a_recorded_share_gets_full_audit_above_the_recycle_bin(engine, tmp_path):
    before = engine.generate_and_save_conf()
    assert "full_audit" not in before
    share_activity.put("Docs", str(tmp_path / "Docs"), True, True, [])
    conf = samba_engine.conf_sections(engine.generate_and_save_conf())
    docs = conf["Docs"].splitlines()
    assert "vfs objects = catia fruit streams_xattr full_audit recycle" in docs
    assert "full_audit:prefix = kbaudit|%U|%I|%m|%S" in docs  # %U: who signed in, not the forced user
    assert "full_audit:success = " + " ".join(samba_trusted.AUDIT_OPS) in docs
    assert "full_audit:failure = none" in docs and "full_audit:syslog = false" in docs
    assert "full_audit" not in conf["Music"] and "full_audit" not in conf.get("homes", "")
    assert "log level = 0 full_audit:1" in conf["global"]  # the container: lines to its output
    # turning it on takes nothing from anyone: nobody is disconnected
    assert what_changed(before, engine.generate_and_save_conf())["shares"] == []


def test_only_shares_recorded_where_samba_can_record_and_never_private_ones(engine, monkeypatch):
    share_activity.put("Docs", os.path.join(places.homes_root(), "ann"), True, False, [])
    assert "full_audit" not in engine.generate_and_save_conf()
    share_activity.put("Docs", "/mnt/tank/Docs", True, False, [])
    monkeypatch.setattr(smb_audit, "support", lambda: (False, "unraid"))
    assert "full_audit" not in engine.generate_and_save_conf()


def test_on_kiboto_os_the_door_sends_the_lines_to_their_own_file(engine, monkeypatch, tmp_path):
    monkeypatch.setattr(samba_host, "active", lambda: True)
    share_activity.put("Docs", str(tmp_path / "Docs"), True, False, [])
    conf = samba_engine.conf_sections(engine.generate_and_save_conf())
    assert "log level = 0 full_audit:1\n" not in conf["global"] + "\n"
    level = next(x for x in samba_host.global_lines("/var/lib/kiboto/samba") if "log level" in x)
    assert level.endswith(f"full_audit:1@{samba_host.FILES_LOG}") and smb_audit.FILES_LOG == samba_host.FILES_LOG


def test_what_changed_ignores_full_audit_alone():
    a = "[Docs]\n   path = /x\n"
    b = "[Docs]\n   path = /x\n   full_audit:prefix = kbaudit|%U|%I|%m|%S\n   vfs objects = catia fruit streams_xattr full_audit\n"
    c = b.replace("path = /x", "path = /y")
    assert what_changed(a, b)["shares"] == [] and what_changed(b, a)["shares"] == []
    assert what_changed(b, c)["shares"] == ["Docs"]


def _inside(path):
    if not path.startswith("/mnt/tank/"):
        raise ValueError(path)
    return path


def test_roots_copy_keeps_full_audit_only_as_kiboto_writes_it():
    good = (
        "[Docs]\n   path = /mnt/tank/Docs\n   vfs objects = catia fruit streams_xattr full_audit recycle\n"
        + "\n".join(smb_audit.share_lines())
    )
    out, dropped = samba_trusted.build(good, _inside, "/mnt/tank/homes", [])
    assert not dropped and "full_audit:prefix = kbaudit|%U|%I|%m|%S" in out
    evil = (
        "[Docs]\n   path = /mnt/tank/Docs\n   full_audit:prefix = %u|%{/etc/shadow}\n"
        "   full_audit:success = all\n   full_audit:syslog = true\n   full_audit:failure = connect\n"
        "   full_audit:facility = LOCAL7\n"
        "[homes]\n   path = /mnt/tank/homes/%S\n   vfs objects = catia full_audit\n"
        "   full_audit:success = mkdirat\n"
    )
    out, dropped = samba_trusted.build(evil, _inside, "/mnt/tank/homes", [])
    assert "full_audit" not in out and len(dropped) == 7


# --- the loop and the API --------------------------------------------------------------------------


def test_the_loop_reads_samba_only_while_something_is_on_and_writes_in_batches(monkeypatch):
    reads, flushed = [], []
    monkeypatch.setattr(share_activity_loop, "read_once", lambda: reads.append(1) or 0)
    monkeypatch.setattr(share_activity, "flush", lambda: flushed.append(1) or 0)
    share_activity_loop.keep_reading(rounds=1, sleep=lambda s: None)
    assert reads == [] and flushed == [1]
    share_activity.put("Docs", SHARE, True, False, [])
    monkeypatch.setattr(share_activity_loop, "read_once", lambda: (_ for _ in ()).throw(OSError("gone")))
    share_activity_loop.keep_reading(rounds=1, sleep=lambda s: None)  # an error is said, the loop goes on


def test_read_once_on_kiboto_os_and_in_the_container(monkeypatch, tmp_path):
    share_activity.put("Docs", SHARE, True, False, [])
    monkeypatch.setattr(share_activity_loop, "_share_of", lambda name: (SHARE, False))
    monkeypatch.setattr(samba_host, "active", lambda: True)
    monkeypatch.setattr(smb_audit, "new_file_lines", lambda: [line("mkdirat", f"{SHARE}/A")])
    assert share_activity_loop.read_once() == 1
    monkeypatch.setattr(samba_host, "active", lambda: False)
    monkeypatch.setattr(smb_audit, "support", lambda: (False, "unraid"))
    assert share_activity_loop.read_once() == 0
    monkeypatch.setattr(smb_audit, "support", lambda: (True, ""))
    found = {"detected": False}
    engine = type("E", (), {"check_sidecar": lambda self: found})()
    monkeypatch.setattr(samba_engine, "get_samba_engine", lambda: engine)
    assert share_activity_loop.read_once(now=1000.0) == 0  # no container
    found.update(detected=True, id="abc")
    assert share_activity_loop.read_once(now=1030.0) == 0  # looked up once a minute
    monkeypatch.setattr(smb_audit, "new_container_lines", lambda cid, sock: [line("mkdirat", f"{SHARE}/B")])
    assert share_activity_loop.read_once(now=1100.0) == 1


@pytest.fixture
def api(monkeypatch, tmp_path):
    from backend.api import share_activity as api_mod

    paths = {"Docs": str(tmp_path / "Docs"), "homes": places.homes_root()}

    def share_path(name):
        if name not in paths:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail="no")
        return paths[name]

    monkeypatch.setattr(api_mod, "_share_path", share_path)
    events, reloads = [], []
    monkeypatch.setattr("backend.users_db.log_security_event", lambda *a, **k: events.append((a, k)))
    monkeypatch.setattr(api_mod, "_reload_samba", lambda name: reloads.append(name) or True)
    monkeypatch.setattr(smb_audit, "support", lambda: (True, ""))
    return type("Api", (), {"events": events, "reloads": reloads})


def test_the_api_turns_recording_on_and_says_so_in_the_security_log(client, auth_headers, api):
    got = client.get("/api/storage/shares/Docs/activity", headers=auth_headers).json()
    assert got["on"] is False and got["private"] is False and got["coverage"]["smb"]["ok"] and "admin" in got["people"]
    r = client.put(
        "/api/storage/shares/Docs/activity", json={"on": True, "reads": True, "ignore": ["Robot"]}, headers=auth_headers
    )
    assert r.status_code == 200 and r.json()["on"] and r.json()["reads"] and r.json()["ignore"] == ["robot"]
    assert r.json()["samba_reloaded"] is True and api.reloads == ["Docs"]
    (kind, status), details = api.events[-1][0][:2], api.events[-1][1]["details"]
    assert (kind, status) == ("share.activity_recording", "success")
    assert details == {"share": "Docs", "on": True, "reads": True, "left_out": ["robot"]}
    # only the reads tick changed: Samba's settings are the same, no reload
    r = client.put("/api/storage/shares/Docs/activity", json={"on": True, "reads": False}, headers=auth_headers)
    assert r.json()["samba_reloaded"] is False and api.reloads == ["Docs"]


def test_the_api_refuses_private_folders_bad_names_and_unknown_shares(client, auth_headers, api):
    homes = client.get("/api/storage/shares/homes/activity", headers=auth_headers).json()
    assert homes["private"] is True
    r = client.put("/api/storage/shares/homes/activity", json={"on": True}, headers=auth_headers)
    assert r.status_code == 409 and "never recorded" in r.json()["detail"]
    r = client.put("/api/storage/shares/Docs/activity", json={"on": True, "ignore": ["a b; rm"]}, headers=auth_headers)
    assert r.status_code == 400
    assert client.get("/api/storage/shares/Nope/activity", headers=auth_headers).status_code == 404
    assert not api.events


def test_the_api_needs_the_right_to_manage_shares(client, auth_headers, api):
    from backend.auth import AuthenticatedPrincipal, get_current_principal
    from backend.main import app

    viewer = AuthenticatedPrincipal(username="aud", scopes=["audit:read", "storage:read"], role="Auditor")
    app.dependency_overrides[get_current_principal] = lambda: viewer
    try:
        assert client.get("/api/storage/shares/Docs/activity", headers=auth_headers).status_code == 403
        assert (
            client.put("/api/storage/shares/Docs/activity", json={"on": True}, headers=auth_headers).status_code == 403
        )
    finally:
        app.dependency_overrides.pop(get_current_principal, None)


def test_turning_it_on_reloads_kibotos_samba_without_closing_anyone(monkeypatch, engine, tmp_path):
    from backend.api import share_activity as api_mod

    monkeypatch.setattr(samba_engine, "get_samba_engine", lambda: engine)
    calls = []
    monkeypatch.setattr(engine, "reload_service", lambda **k: calls.append(engine._changed) or True)
    share_activity.put("Docs", str(tmp_path / "Docs"), True, False, [])
    engine.generate_and_save_conf()  # the settings before
    engine._pending = False
    share_activity.put("Docs", str(tmp_path / "Docs"), False, False, [])
    assert api_mod._reload_samba("Docs") is True
    assert calls == [{"shares": [], "ips": [], "homes": False}]
    assert api_mod._reload_samba("Nope") is False
    monkeypatch.setattr(smb_audit, "support", lambda: (False, "unraid"))
    assert api_mod._reload_samba("Docs") is False


def test_on_kiboto_os_a_reload_is_smbcontrol_and_no_restart(monkeypatch):
    ran = []
    monkeypatch.setattr(samba_host.door, "available", lambda: False)

    def run(cmd, feed=None, timeout=20):
        ran.append(cmd)
        return 0, "", ""

    monkeypatch.setattr(samba_host, "ensure_accounts", lambda numbers, do=None: None)
    assert samba_host.reload({"shares": [], "ips": [], "homes": False}, {}, run)
    assert ["smbcontrol", "all", "reload-config"] in ran
    assert not any("restart" in c for c in ran) and not any(
        c[:2] == ["smbcontrol", "all"] and "close-share" in c for c in ran
    )
