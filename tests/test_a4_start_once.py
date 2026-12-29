"""A4: "Start from this copy once": the choice is kept on the FAT EFI partition, where GRUB can write
(grub-reboot sticks forever on btrfs); GRUB clears it before it starts the copy."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from backend.errors import SaidError
from backend.services import boot_environments as be

NAME = "@kiboto-pre-2.1.1-20261130-1200"
LAYOUT = {
    "root_fs": "btrfs",
    "root_source": "/dev/vda2",
    "root_subvol": "@rootfs",
    "menu_entries": True,
    "supports_boot_envs": True,
    "started_from_copy": False,
}


@pytest.fixture
def machine(tmp_path):
    esp, data, top = tmp_path / "efi", tmp_path / "data", tmp_path / "top"
    esp.mkdir()
    data.mkdir()
    (top / "@rootfs" / "boot").mkdir(parents=True)
    copy = top / NAME
    (copy / "boot").mkdir(parents=True)
    (copy / "etc" / "kiboto").mkdir(parents=True)
    (copy / "boot" / "vmlinuz-6.12.57+deb13-amd64").write_text("k")
    (copy / "boot" / "initrd.img-6.12.57+deb13-amd64").write_text("i")
    mark = {"name": NAME, "made_at": 1796040000.0, "kind": "kiboto", "before": "2.1.1"}
    (copy / be.MARK).write_text(json.dumps(mark))
    (data / be.STATUS_NAME).write_text(json.dumps({"copies": [mark]}))
    env: dict[str, str] = {}
    calls: list[list[str]] = []

    def run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        out = ""
        if cmd[0] == "findmnt":
            out = "ABCD-1234\n"
        elif cmd[0] == "blkid":
            out = "abcd\n"
        elif cmd[0].endswith("grub-editenv"):
            path, action = cmd[1], cmd[2]
            if action == "create":
                Path(path).write_bytes(b"# GRUB Environment Block\n".ljust(1024, b"#"))
            elif action == "set":
                k, _, v = cmd[3].partition("=")
                env[k] = v
            elif action == "unset":
                env.pop(cmd[3], None)
            elif action == "list":
                out = "".join(f"{k}={v}\n" for k, v in env.items())
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    return {
        "esp": esp,
        "data": data,
        "top": top,
        "env": env,
        "calls": calls,
        "run": run,
        "grub": tmp_path / "42_kiboto",
    }


def _start(m, name=NAME, layout=LAYOUT):
    return be.start_once(
        name,
        layout=layout,
        run_fn=m["run"],
        esp=str(m["esp"]),
        top=str(m["top"]),
        grub_script_path=str(m["grub"]),
        data_dir=str(m["data"]),
    )


def test_the_choice_is_written_where_grub_can_clear_it(machine):
    assert _start(machine) == {"ok": True, "once": NAME}
    assert machine["env"] == {be.ONCE_VAR: f"kiboto-be-{NAME}"}
    script = machine["grub"].read_text()
    assert be.ONCE_MARK in script and "search --no-floppy --fs-uuid --set=kbesp ABCD-1234" in script
    assert 'set default="${kiboto_more}kiboto-boot-envs>${kiboto_once}"' in script and "save_env -f" in script
    assert ["update-grub"] in machine["calls"]  # a menu written before this existed is written again
    assert be.once_choice(machine["run"], esp=str(machine["esp"])) == NAME
    # the web side reads root's note, and a note from before this start was used then
    assert be.noted_once(str(machine["data"]), booted_at=0) == NAME
    assert be.noted_once(str(machine["data"]), booted_at=4e9) == ""


def test_the_menu_is_not_rewritten_when_it_already_knows(machine):
    machine["grub"].write_text(f"#!/bin/sh\n{be.ONCE_MARK}\n")
    _start(machine)
    assert ["update-grub"] not in machine["calls"]


def test_cancel_takes_the_choice_back(machine):
    _start(machine)
    assert be.cancel_once(machine["run"], esp=str(machine["esp"]), data_dir=str(machine["data"])) == {
        "ok": True,
        "once": "",
    }
    assert machine["env"] == {} and be.noted_once(str(machine["data"]), booted_at=0) == ""


@pytest.mark.parametrize(
    "layout,name,key",
    [
        ({**LAYOUT, "root_fs": "ext4"}, NAME, "srv.boot_once_no_menu"),
        ({**LAYOUT, "menu_entries": False}, NAME, "srv.boot_once_no_menu"),
        ({**LAYOUT, "started_from_copy": True}, NAME, "srv.boot_once_in_copy"),
        (LAYOUT, "@kiboto-pre-gone-1", "srv.boot_once_unknown"),
    ],
)
def test_refusals_say_why(machine, layout, name, key):
    with pytest.raises(SaidError) as e:
        _start(machine, name=name, layout=layout)
    assert e.value.text["msg_key"] == key and machine["env"] == {}


def test_no_efi_partition_no_choice(machine):
    real = machine["run"]
    machine["run"] = lambda cmd: subprocess.CompletedProcess(cmd, 0, "", "") if cmd[0] == "findmnt" else real(cmd)
    with pytest.raises(SaidError) as e:
        _start(machine)
    assert e.value.text["msg_key"] == "srv.boot_once_no_esp"


def test_the_grub_block_needs_a_real_partition_id():
    copies = []
    assert be.ONCE_MARK not in be.grub_script("/nowhere", "abcd", copies, "ABCD-1234")  # no copies: no menu at all
    assert be.once_block("ABCD-1234").count("kiboto_once") >= 4


def test_the_door_has_both_operations():
    from backend.services import host_door

    assert {"boot.start_once", "boot.cancel_once"} <= set(host_door.OPERATIONS)
    # a copy older than the release floor: the password goes to the root service, which checks it
    assert set(host_door.OPERATIONS["boot.start_once"].args) == {"name", "user_id", "password"}


def test_the_routes_choose_cancel_and_refuse(client, auth_headers, monkeypatch):
    from backend import door, machine_key

    monkeypatch.setattr(machine_key, "active", lambda: True)
    asked = []

    def via(op, here, **args):
        asked.append((op, args))
        if args.get("name") == "@kiboto-pre-gone-1":
            raise SaidError("There is no such copy.", "boot_once_unknown")
        return {"ok": True}

    monkeypatch.setattr(door, "via", via)
    monkeypatch.setattr(be, "boot_environment_status", lambda **k: {"root_fs": "btrfs", "start_once": NAME})
    h = auth_headers
    r = client.post("/api/system/machine/boot-environments/start-once", json={"name": NAME}, headers=h)
    assert r.status_code == 200 and r.json()["start_once"] == NAME
    assert asked[-1][0] == "boot.start_once" and asked[-1][1]["name"] == NAME and asked[-1][1]["password"] == ""
    r = client.post("/api/system/machine/boot-environments/start-once", json={"name": "@kiboto-pre-gone-1"}, headers=h)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.boot_once_unknown"
    bad = client.post("/api/system/machine/boot-environments/start-once", json={"name": "../etc"}, headers=h)
    assert bad.status_code == 422  # only a copy's name gets as far as the root service
    r = client.delete("/api/system/machine/boot-environments/start-once", headers=h)
    assert r.status_code == 200 and asked[-1] == ("boot.cancel_once", {})
    monkeypatch.setattr(machine_key, "active", lambda: False)  # not Kiboto OS
    assert (
        client.post("/api/system/machine/boot-environments/start-once", json={"name": NAME}, headers=h).status_code
        == 404
    )
    assert client.delete("/api/system/machine/boot-environments/start-once", headers=h).status_code == 404


def test_the_start_time_is_read_where_proc_is(tmp_path):
    stat = tmp_path / "stat"
    stat.write_text("cpu 1 2 3\nbtime 1796135201\n")
    assert be._booted_at(str(stat)) == 1796135201.0
    assert be._booted_at(str(tmp_path / "none")) == 0.0


def test_a_name_only_in_the_web_users_list_is_not_started(machine):
    """The list in the data folder is the web user's file: the copy must be on the disk itself."""
    rows = json.loads((machine["data"] / be.STATUS_NAME).read_text())
    rows["copies"].append({"name": "@kiboto-pre-planted", "made_at": 1.0, "kind": "kiboto", "before": ""})
    (machine["data"] / be.STATUS_NAME).write_text(json.dumps(rows))
    with pytest.raises(SaidError) as e:
        _start(machine, name="@kiboto-pre-planted")
    assert e.value.text["msg_key"] == "srv.boot_once_unknown"
    assert ["umount", str(machine["top"])] in machine["calls"]  # the disk is let go again
    with pytest.raises(SaidError):
        _start(machine, name="@kiboto-pre-$(reboot)")
    assert machine["env"] == {}


def test_the_list_is_written_whole_and_never_through_a_link(machine, tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("keep")
    status = machine["data"] / be.STATUS_NAME
    (machine["data"] / (be.STATUS_NAME + ".part")).symlink_to(victim)  # the old fixed name
    status.unlink()
    status.symlink_to(victim)
    be.save_list(str(machine["data"]), [{"name": NAME, "made_at": 1.0, "before": "", "kind": "kiboto"}])
    assert victim.read_text() == "keep"
    assert not status.is_symlink() and json.loads(status.read_text())["copies"][0]["name"] == NAME
    assert [p.name for p in machine["data"].iterdir() if p.name.endswith(".part") and not p.is_symlink()] == []


# --- OS10-DOOR-7: a copy holding a Kiboto older than the release floor -----------------------------
def _kiboto_in(copy: Path, version: str, release: str = "2.1.2-abc1234-20261120") -> None:
    rel = copy / "opt" / "kiboto" / "releases" / release / "backend"
    rel.mkdir(parents=True)
    (rel / "__init__.py").write_text(f'__version__ = "{version}"\n')
    (copy / "opt" / "kiboto" / "current").symlink_to(f"/opt/kiboto/releases/{release}")


@pytest.fixture
def at_216(monkeypatch):
    import backend
    from backend.services import release_floor

    monkeypatch.setattr(release_floor, "LOWEST_VERSION", "2.1.4")
    monkeypatch.setattr(backend, "__version__", "2.1.6")


def test_a_copy_older_than_the_floor_starts_only_with_the_password(machine, at_216, monkeypatch):
    from backend.services import release_floor

    _kiboto_in(machine["top"] / NAME, "2.1.2")
    with pytest.raises(SaidError) as e:
        _start(machine)
    assert e.value.text["msg_key"] == "srv.older_needs_password"  # gitleaks:allow (a text key)
    assert machine["env"] == {}  # nothing chosen
    checked = []
    monkeypatch.setattr(release_floor, "admin_said_yes", lambda user_id, password: checked.append(user_id) or True)
    assert be.start_once(
        NAME,
        layout=LAYOUT,
        run_fn=machine["run"],
        esp=str(machine["esp"]),
        top=str(machine["top"]),
        grub_script_path=str(machine["grub"]),
        data_dir=str(machine["data"]),
        user_id="u1",
        password="pw",
    ) == {"ok": True, "once": NAME}
    assert checked == ["u1"]


def test_a_copy_at_the_floor_or_without_kiboto_needs_no_password(machine, at_216, monkeypatch):
    from backend.services import release_floor

    monkeypatch.setattr(release_floor, "admin_said_yes", lambda *a: (_ for _ in ()).throw(AssertionError("asked")))
    assert _start(machine)["ok"]  # no Kiboto in it: none of Kiboto's holes to bring back
    _kiboto_in(machine["top"] / NAME, "2.1.4")
    assert _start(machine)["ok"]


def test_a_copys_version_is_read_inside_it_never_through_a_link(machine, tmp_path):
    from backend.services import release_floor

    copy = machine["top"] / NAME
    assert release_floor.kiboto_in_copy(str(copy)) == (False, None)
    outside = tmp_path / "outside"
    _kiboto_in(outside, "9.9.9")
    (copy / "opt").symlink_to(outside / "opt")  # the copy's /opt leads elsewhere: not read
    assert release_floor.kiboto_in_copy(str(copy)) == (True, None)
    (copy / "opt").unlink()
    _kiboto_in(copy, "2.1.5")
    assert release_floor.kiboto_in_copy(str(copy)) == (True, (2, 1, 5))
    (copy / "opt" / "kiboto" / "current").unlink()
    (copy / "opt" / "kiboto" / "current").symlink_to("/opt/kiboto/releases/..")
    assert release_floor.kiboto_in_copy(str(copy)) == (True, None)


def test_the_route_asks_for_the_password_for_an_older_copy_and_passes_it_on(client, auth_headers, monkeypatch):
    from backend import door, machine_key
    from backend.services import release_floor

    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(be, "boot_environment_status", lambda **k: {"root_fs": "btrfs", "start_once": NAME})
    asked = []

    def via(op, here, **args):
        asked.append(args)
        if not args["password"]:
            raise SaidError(release_floor.SAID, "older_needs_password")
        if args["password"] != "right":
            raise PermissionError("The password is not right.")
        return {"ok": True}

    monkeypatch.setattr(door, "via", via)
    url = "/api/system/machine/boot-environments/start-once"
    r = client.post(url, json={"name": NAME}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "admin_password_needed"
    assert r.json()["text"]["msg_key"] == "srv.older_needs_password"  # gitleaks:allow (a text key)
    r = client.post(url, json={"name": NAME, "current_password": "wrong"}, headers=auth_headers)
    assert r.status_code == 403 and r.json()["error"] == "reauth_failed"
    r = client.post(url, json={"name": NAME, "current_password": "right"}, headers=auth_headers)
    assert r.status_code == 200 and asked[-1]["user_id"]
    monkeypatch.setattr(door, "via", lambda op, here, **a: (_ for _ in ()).throw(door.RootServiceDown()))
    r = client.post(url, json={"name": NAME, "current_password": "right"}, headers=auth_headers)
    assert r.status_code != 403  # the root service down is never said as a wrong password
