"""ADR 0006 step 9: Kiboto's web process as the user kiboto, turned on by root only."""

import os

from backend.services import host_door, web_user


def _runner(answers=None):
    ran = []

    def do(cmd, timeout=600):
        ran.append(cmd)
        return (answers or {}).get(cmd[0], (0, ""))

    return ran, do


def test_turning_it_on_makes_the_user_and_the_drop_in(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "door-audit.log").write_text("")
    homes = tmp_path / "homes"
    homes.mkdir()
    monkeypatch.setattr(web_user, "_homes", lambda: str(homes))
    pool = tmp_path / "tank"
    (pool / ".RecycleBin").mkdir(parents=True)
    (pool / "photos" / ".RecycleBin").mkdir(parents=True)
    (pool / ".kiboto").mkdir()
    monkeypatch.setattr(web_user, "_pool_roots", lambda: [str(pool), str(tmp_path / "away")])
    apps = pool / "appdata"
    (apps / "it-tools" / "data").mkdir(parents=True)
    (apps / "it-tools" / "docker-compose.yml").write_text("services: {}\n")
    monkeypatch.setattr(web_user, "_apps_root", lambda: str(apps))
    vms = pool / "vms"
    vms.mkdir()
    monkeypatch.setattr(web_user, "_vm_folders", lambda data_dir: [str(vms), str(tmp_path / "no-isos")])
    drop_in = tmp_path / "kiboto.service.d" / "web-user.conf"
    ran, do = _runner({"id": (1, "no such user")})
    monkeypatch.setattr(web_user, "keep_roots_own", lambda d: ran.append(["keep roots own", d]) or [])
    assert web_user.turn_on(do, str(drop_in), str(data)) == []
    text = drop_in.read_text()
    assert "User=kiboto" in text and "NoNewPrivileges=yes" in text
    for hardening in ("ProtectKernelModules=yes", "ProtectKernelTunables=yes", "RestrictSUIDSGID=yes"):
        assert hardening in text
    assert "CapabilityBoundingSet=CAP_NET_BIND_SERVICE" in text
    names = [c[0] for c in ran]
    assert names.index("useradd") < names.index("chown") < names.index("setfacl")
    assert ["usermod", "--home", str(data), "kiboto"] in ran  # also when the user was made before
    # what root wrote (its logs, Samba's private folder) goes back to root right after the hand-over
    assert ran.index(["keep roots own", str(data)]) == ran.index(["chown", "-R", "kiboto:kiboto", str(data)]) + 1
    assert ["setfacl", "-R", "-P", "-m", "u:kiboto:rwX", str(homes)] in ran
    assert ["setfacl", "-R", "-P", "-d", "-m", "u:kiboto:rwX", str(homes)] in ran
    assert ["setfacl", "-d", "-m", "u:kiboto:rwX", str(pool)] in ran  # the pool's own folder, not all of it
    assert ["setfacl", "-R", "-P", "-m", "u:kiboto:rwX", str(pool / ".RecycleBin")] in ran
    assert ["setfacl", "-R", "-P", "-m", "u:kiboto:rwX", str(pool / "photos" / ".RecycleBin")] in ran
    assert [
        "setfacl",
        "-R",
        "-P",
        "-m",
        "u:kiboto:rwX",
        str(pool / ".kiboto"),
    ] in ran  # the settings copy root made before
    assert not [c for c in ran if c[0] == "setfacl" and c[-1] == str(tmp_path / "away")]
    assert ["setfacl", "-d", "-m", "u:kiboto:rwX", str(apps / "it-tools")] in ran
    assert ["setfacl", "-m", "u:kiboto:rwX", str(apps / "it-tools" / "docker-compose.yml")] in ran
    assert not [c for c in ran if c[-1] == str(apps / "it-tools" / "data")]  # the app's own data: left alone
    assert ["setfacl", "-R", "-P", "-d", "-m", "u:kiboto:rwX", str(vms)] in ran
    assert "SupplementaryGroups=users dialout kvm render" in text
    assert ran[-1] == ["systemctl", "daemon-reload"]
    off = tmp_path / "web-user.off"
    assert web_user.is_on(str(drop_in))
    assert web_user.status(str(drop_in), str(off)) == {"on": True, "user": "kiboto", "kept_off": False}

    ran, do = _runner()
    assert web_user.turn_off(do, str(drop_in), str(off)) == [] and not drop_in.exists()
    assert ran == [["systemctl", "daemon-reload"]]
    assert off.exists() and web_user.status(str(drop_in), str(off))["kept_off"]  # root's choice is kept
    assert web_user.turn_off(do, str(drop_in), str(off)) == []


def test_what_could_not_be_done_is_said(tmp_path, monkeypatch):
    monkeypatch.setattr(web_user, "_homes", lambda: "")
    ran, do = _runner({"id": (1, ""), "useradd": (9, "useradd: cannot lock /etc/passwd")})
    problems = web_user.turn_on(do, str(tmp_path / "d.conf"), str(tmp_path))
    assert problems and "could not be made" in problems[0] and not (tmp_path / "d.conf").exists()
    ran, do = _runner({"chown": (1, "")})
    problems = web_user.turn_on(do, str(tmp_path / "d.conf"), str(tmp_path))
    assert any("was not given" in p for p in problems)


def test_there_must_be_a_data_folder(tmp_path):
    ran, do = _runner({"id": (1, "")})
    assert web_user.turn_on(do, str(tmp_path / "d.conf"), str(tmp_path / "none")) == [
        f"there is no data folder at {tmp_path / 'none'}"
    ]
    assert ran == []


def test_importing_it_takes_nothing_of_kibotos(tmp_path):
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if k != "DATA_DIR"}
    code = "import sys, backend.services.web_user; print('backend.config' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "False"


def test_the_command_line(monkeypatch, capsys):
    ran = []
    monkeypatch.setattr(web_user, "run", lambda cmd, timeout=600: ran.append(cmd[1]) or (0, ""))
    monkeypatch.setattr(web_user, "turn_on", lambda: ran.append("on") or [])
    monkeypatch.setattr(web_user, "turn_off", lambda: ["x"])
    monkeypatch.setattr(web_user, "ensure_screen_user", lambda: ran.append("screen") or "")
    monkeypatch.setattr(web_user, "status", lambda: {"on": False})
    assert web_user.main(["", "on"]) == 0 and web_user.main(["", "off"]) == 1
    assert web_user.main(["", "status"]) == 0 and web_user.main(["", "what"]) == 2
    assert "started again as" in capsys.readouterr().out
    assert ran[:4] == ["stop", "on", "screen", "start"]  # handed over while Kiboto is stopped


def test_no_door_operation_can_give_root_back():
    assert not [op for op in host_door.OPERATIONS if "web_user" in op or "run_as" in op]


def test_the_door_lets_in_a_web_user_made_after_it_started(monkeypatch, tmp_path):
    import socket

    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))

    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    me = os.getuid()
    monkeypatch.setattr(host_door, "peer_uid", lambda conn: me)
    monkeypatch.setattr(host_door, "allowed_uids", lambda: {0, me})
    b.sendall(b'{"op": "door.ping", "args": {}}\n')
    host_door._serve_one(a, {0})
    assert b'"pong"' in b.recv(4096)
    b.close()


def test_where_the_folders_come_from(monkeypatch):
    from backend import door_places
    from backend.hardware.pal import pool_registry
    from backend.services import apps_place, pool_places

    monkeypatch.setattr(pool_places, "vms_root", lambda data_dir: "/mnt/storage/tank/vms")
    monkeypatch.setattr(pool_places, "iso_dir", lambda data_dir: "")
    assert web_user._vm_folders("/var/lib/kiboto") == ["/mnt/storage/tank/vms"]
    monkeypatch.setattr(apps_place, "root", lambda: ("/mnt/storage/tank/appdata", True))
    assert web_user._apps_root() == "/mnt/storage/tank/appdata"
    monkeypatch.setattr(pool_registry, "load", lambda: [{"mountpoint": "/etc"}])  # the web user's list: not read
    monkeypatch.setattr(door_places, "live_pools", lambda: ["/mnt/storage/tank"])
    assert web_user._pool_roots() == ["/mnt/storage/tank"]

    def broken(*a):
        raise OSError("gone")

    monkeypatch.setattr(pool_places, "vms_root", broken)
    monkeypatch.setattr(apps_place, "root", broken)
    monkeypatch.setattr(door_places, "live_pools", broken)
    assert web_user._vm_folders("/x") == [] and web_user._apps_root() == "" and web_user._pool_roots() == []


def test_a_home_that_cannot_be_set_is_said(tmp_path, monkeypatch):
    monkeypatch.setattr(web_user, "_homes", lambda: "")
    monkeypatch.setattr(web_user, "_pool_roots", lambda: [])
    monkeypatch.setattr(web_user, "_apps_root", lambda: "")
    monkeypatch.setattr(web_user, "_vm_folders", lambda d: [])
    ran, do = _runner({"usermod": (6, "usermod: user kiboto is currently used by process 1")})
    problems = web_user.turn_on(do, str(tmp_path / "d.conf"), str(tmp_path))
    assert any("home of kiboto" in p for p in problems)


def test_on_by_default_where_kiboto_runs_the_machine_unless_root_chose_root(tmp_path, monkeypatch):
    monkeypatch.setattr(web_user, "_homes", lambda: "")
    monkeypatch.setattr(web_user, "_pool_roots", lambda: [])
    monkeypatch.setattr(web_user, "_apps_root", lambda: "")
    monkeypatch.setattr(web_user, "_vm_folders", lambda data_dir: [])
    data, drop_in, off, managed = tmp_path / "data", tmp_path / "web-user.conf", tmp_path / "off", tmp_path / "managed"
    data.mkdir()
    ran, do = _runner()
    args = (do, str(drop_in), str(off), str(managed), str(data))
    assert web_user.default(*args) == "not a machine Kiboto runs" and not drop_in.exists()  # a container, a guest
    managed.write_text("2026-11-24\n")
    _, running = _runner({"systemctl": (0, "active\n")})
    assert web_user.default(running, *args[1:]) == "Kiboto is running: at the next start"
    assert web_user.default(*args) == "turned on" and drop_in.exists()
    assert web_user.default(*args) == "already on"
    web_user.turn_off(do, str(drop_in), str(off))
    assert web_user.default(*args) == "kept off by root" and not drop_in.exists()
    assert web_user.turn_on(do, str(drop_in), str(data), str(off)) == [] and not off.exists()  # root asked again
    _, fails = _runner({"chown": (1, "")})
    drop_in.unlink()
    assert web_user.default(fails, *args[1:]) == "turned on (1 problems)"


def test_the_door_turns_it_on_before_it_starts(monkeypatch, capsys):
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    unit = (root / "packaging" / "kiboto-door.service").read_text()
    assert "ExecStartPre=-/opt/kiboto/current/venv/bin/python -m backend.services.web_user default" in unit
    assert "TimeoutStartSec=1800" in unit and "Before=kiboto.service" in unit
    install = (root / "packaging" / "install.sh").read_text()
    stop, door, start = (
        install.index(x)
        for x in (
            "systemctl stop kiboto.service",
            "systemctl restart kiboto-door.service",
            "systemctl start kiboto.service",
        )
    )
    assert stop < door < start  # Kiboto stopped while the door hands the folder over
    monkeypatch.setattr(web_user, "default", lambda: "turned on")
    monkeypatch.setattr(web_user, "run", lambda cmd, timeout=600: (_ for _ in ()).throw(AssertionError(cmd)))
    assert web_user.main(["", "default"]) == 0 and "turned on" in capsys.readouterr().out  # nothing stopped or started


def test_a_pool_made_later_is_let_into_too(tmp_path, monkeypatch):
    """turn_on lets Kiboto's user into the pools there when it runs; a pool made or imported later
    had no access list, and Kiboto could not make its Recycle Bin (the update check in CI)."""
    drop_in = tmp_path / "web-user.conf"
    pool = tmp_path / "fresh"
    (pool / ".RecycleBin" / "info").mkdir(parents=True)
    (pool / ".kiboto").mkdir()
    ran, do = _runner()
    assert web_user.let_into_pools([str(pool)], do, str(drop_in)) == 0 and ran == []  # the web user is off
    drop_in.write_text("[Service]\\nUser=kiboto\\n")
    assert web_user.let_into_pools([str(pool), str(tmp_path / "away"), ""], do, str(drop_in)) == 1
    let_in = [c[-1] for c in ran if c[0] == "setfacl"]
    assert str(pool) in let_in and str(pool / ".RecycleBin") in let_in and str(pool / ".RecycleBin" / "info") in let_in
    assert str(pool / ".kiboto") in let_in and not any("-R" in c for c in ran)  # the folders, not all in them


def test_the_door_lets_kiboto_into_a_pool_it_made(monkeypatch):
    called = []
    monkeypatch.setattr(web_user, "let_into_pools", lambda *a, **k: called.append(a) or 1)
    from backend import door_places

    mounted = [[], ["/mnt/storage/fresh"]]  # before and after: as the kernel lists them, never this machine's
    monkeypatch.setattr(door_places, "live_pools", lambda: mounted.pop(0))
    monkeypatch.setattr(door_places, "fill_from_pool", lambda top: {})
    op = host_door._let_in_after(lambda **kw: {"status": "provisioned", **kw})
    assert op(name="fresh") == {"status": "provisioned", "name": "fresh"} and called == [(["/mnt/storage/fresh"],)]


def test_links_left_in_a_pool_are_never_let_into(tmp_path, monkeypatch):
    """Kiboto's user may write a pool's top folder and the shares' people their folders: a link left
    as .kiboto or .RecycleBin would have had root give the web user rights wherever it led."""
    etc = tmp_path / "etc"
    (etc / "files").mkdir(parents=True)
    pool = tmp_path / "tank"
    (pool / "photos").mkdir(parents=True)
    os.symlink(etc, pool / ".kiboto")
    os.symlink(etc, pool / "photos" / ".RecycleBin")
    (pool / ".RecycleBin").mkdir()
    os.symlink(etc / "files", pool / ".RecycleBin" / "files")
    drop_in = tmp_path / "web-user.conf"
    drop_in.write_text("[Service]\nUser=kiboto\n")
    ran, do = _runner()
    assert web_user.let_into_pools([str(pool)], do, str(drop_in)) == 1
    touched = [c[-1] for c in ran if c[0] == "setfacl"]
    assert str(pool / ".RecycleBin") in touched
    assert not [p for p in touched if ".kiboto" in p or p.endswith("files") or "photos" in p]
    assert web_user._bins(str(pool)) == [str(pool / ".RecycleBin")]


def test_a_link_given_to_setfacl_is_refused_and_walks_follow_none(tmp_path):
    os.symlink(tmp_path, tmp_path / "away")
    ran, do = _runner()
    assert web_user._let_in(do, str(tmp_path / "away"), recursive=True) is False and ran == []
    assert web_user._let_in(do, str(tmp_path), recursive=True)
    assert ran[0][:3] == ["setfacl", "-R", "-P"]


def test_the_web_user_joins_exactly_these_groups_and_nothing_more():
    """render for the graphics chip (Videos' test clip); never video, display or any other group."""
    assert web_user.GROUPS == ("users", "dialout", "kvm", "render")
    lines = [
        line
        for line in web_user.unit_text("/var/lib/kiboto").splitlines()
        if line.startswith(("SupplementaryGroups", "Group"))
    ]
    assert lines == ["Group=kiboto", "SupplementaryGroups=users dialout kvm render"]


def test_an_install_from_before_joins_render_at_the_doors_next_start(tmp_path):
    data, drop_in, off, managed = tmp_path / "data", tmp_path / "web-user.conf", tmp_path / "off", tmp_path / "managed"
    data.mkdir()
    managed.write_text("x\n")
    older = web_user.unit_text(str(data)).replace(" kvm render\n", " kvm\n")  # what the Kiboto before wrote
    assert older != web_user.unit_text(str(data))
    drop_in.write_text(older)
    ran, do = _runner()
    assert web_user.default(do, str(drop_in), str(off), str(managed), str(data)) == (
        "already on (protections brought up to date)"
    )
    assert "SupplementaryGroups=users dialout kvm render\n" in drop_in.read_text()
    assert ["usermod", "-aG", "render", "kiboto"] in ran and ran[-1] == ["systemctl", "daemon-reload"]
    drop_in.write_text(older)
    ran, do = _runner({"getent": (2, "")})  # a machine without the group: the unit still names it, no usermod
    web_user.default(do, str(drop_in), str(off), str(managed), str(data))
    assert [c for c in ran if c[0] == "getent"] == [["getent", "group", g] for g in web_user.GROUPS]
    assert not [c for c in ran if c[0] == "usermod"]
