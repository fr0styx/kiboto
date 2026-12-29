"""Making a copy the main system: staged by root, swapped in by the copy itself at the next start.

The running system can't be swapped while it runs (renaming @rootfs under it and running update-grub
there rebuilt the menu from the renamed subvolume, and a power cut between two renames left no
@rootfs). Root snapshots the copy to @kiboto-staged and chooses it for the next start; that start
runs kiboto-promote-finish, which exchanges @rootfs and the staged copy in one step and names the
old system a rollback copy."""

import json
import os
import stat
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.auth import AuthenticatedPrincipal
from backend.errors import SaidError
from backend.services import boot_carry
from backend.services import boot_environments as be

# OS10-OS-5: the route asks a person's own sign-in and a confirmation; the tests call it as the
# page does once asked (conftest treats the confirmation as given)
_ASKED = {
    "request": SimpleNamespace(headers={}, url=SimpleNamespace(path="/x"), client=None),
    "principal": AuthenticatedPrincipal(user_id="u1", username="admin", role_id="admin"),
}

COPY = "@kiboto-pre-2.1.1-20261201-010203"
OLD = "@kiboto-pre-packages-20261130-010203"
BLOCK = b"# GRUB Environment Block\n".ljust(1024, b"#")  # what grub-editenv makes
LAYOUT = {"root_fs": "btrfs", "root_source": "/dev/vda2", "root_subvol": "@rootfs", "menu_entries": True}


def _system(root: Path, kernel: str, fstab_subvol: str, mark: dict | None = None) -> None:
    (root / "boot" / "grub" / "x86_64-efi").mkdir(parents=True)
    (root / "boot" / f"vmlinuz-{kernel}").write_bytes(b"k")
    (root / "boot" / f"initrd.img-{kernel}").write_bytes(b"i")
    (root / "etc" / "kiboto").mkdir(parents=True)
    (root / "etc" / "fstab").write_text(
        f"UUID=abc / btrfs defaults,subvol={fstab_subvol} 0 0\nUUID=abc /var/lib/docker btrfs subvol=@docker 0 0\n",
        encoding="utf-8",
    )
    if mark is not None:
        (root / be.MARK).write_text(json.dumps(mark), encoding="utf-8")


@pytest.fixture
def disk(tmp_path, monkeypatch):
    top = tmp_path / "top"
    _system(top / "@rootfs", "6.12.60", "@rootfs")
    (top / "@rootfs" / "boot" / "grub" / "x86_64-efi" / "normal.mod").write_text("new grub", encoding="utf-8")
    _system(top / COPY, "6.12.48", COPY, {"name": COPY, "made_at": 1764550923, "kind": "kiboto", "before": "2.1.1"})
    (top / COPY / "boot" / "grub" / "x86_64-efi" / "normal.mod").write_text("old grub", encoding="utf-8")
    _system(top / OLD, "6.12.41", OLD, {"name": OLD, "made_at": 1764464523, "kind": "apt", "before": "packages"})
    esp = tmp_path / "esp"
    esp.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    calls: list[list[str]] = []
    env: dict[str, str] = {}

    def run(cmd):
        calls.append(list(cmd))
        if cmd[1:3] == ["subvolume", "snapshot"]:
            subprocess.run(["cp", "-R", cmd[-2], cmd[-1]], check=True)
        elif cmd[1:3] == ["subvolume", "delete"]:
            subprocess.run(["rm", "-rf", cmd[-1]], check=True)
        elif cmd[0] == "blkid":
            return SimpleNamespace(returncode=0, stdout="1111-2222\n", stderr="")
        elif cmd[0] == "findmnt":
            return SimpleNamespace(returncode=0, stdout="AAAA-BBBB\n", stderr="")
        elif cmd[0].endswith("grub-editenv"):
            if cmd[2] == "set":
                k, v = cmd[3].split("=", 1)
                env[k] = v
            elif cmd[2] == "unset":
                env.pop(cmd[3], None)
            elif cmd[2] == "create":
                Path(cmd[1]).write_bytes(BLOCK)
                env.clear()
            return SimpleNamespace(returncode=0, stdout="".join(f"{k}={v}\n" for k, v in env.items()), stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(boot_carry, "KEYS_DIR", str(tmp_path / "keys"))  # never the machine's own
    monkeypatch.setattr(be, "TOP_LOCK", str(tmp_path / "be.lock"))
    monkeypatch.setattr(be, "TOP", str(top))
    monkeypatch.setattr(be, "GRUB_SCRIPT", str(tmp_path / "42_kiboto"))
    monkeypatch.setattr(be, "detect_root_layout", lambda **kw: dict(LAYOUT))
    monkeypatch.setattr(be, "_kernel_cmdline", lambda default_grub=None: "quiet")
    return SimpleNamespace(top=top, esp=esp, data=data, run=run, calls=calls, env=env, grub=tmp_path / "42_kiboto")


def _promote(d, name=COPY, **kw):
    return be.promote_copy(
        name,
        layout=dict(LAYOUT, **kw.pop("layout", {})),
        run_fn=d.run,
        top=str(d.top),
        esp=str(d.esp),
        grub_script_path=str(d.grub),
        data_dir=str(d.data),
        now=1796169600,
        **kw,
    )


def test_the_copy_is_staged_and_chosen_for_the_next_start(disk):
    res = _promote(disk)
    backup = res["previous_saved_as"]
    assert res["ok"] and res["promote"] == COPY and backup == "@kiboto-pre-rollback-20261202-000000"
    staged = disk.top / be.STAGED
    # nothing renamed under the running system: @rootfs and the copy are as they were
    assert (disk.top / "@rootfs" / "boot" / "vmlinuz-6.12.60").exists() and (disk.top / COPY).is_dir()
    assert not (staged / be.MARK).exists()  # the staged copy is not "a copy" once started
    assert "subvol=@kiboto-staged" in (staged / "etc" / "fstab").read_text(encoding="utf-8")
    assert "subvol=@docker" in (staged / "etc" / "fstab").read_text(encoding="utf-8")
    # GRUB's modules match the core installed from the current system
    assert (staged / "boot" / "grub" / "x86_64-efi" / "normal.mod").read_text(encoding="utf-8") == "new grub"
    pending = json.loads((staged / be.PENDING).read_text(encoding="utf-8"))
    assert pending["from"] == COPY and pending["backup"] == backup
    script = staged / be.FINISH_SCRIPT
    assert script.stat().st_mode & stat.S_IXUSR and backup in script.read_text(encoding="utf-8")
    assert "Before=docker.service kiboto.service" in (staged / be.FINISH_UNIT).read_text(encoding="utf-8")
    assert os.readlink(staged / be.FINISH_WANTS) == "/" + be.FINISH_UNIT
    # the menu the new main system will have: the old system as a copy (its own kernel), and the copies
    # (the one made main among them: it is still on the disk, as it was)
    after = (staged / be.GRUB_SCRIPT_IN_COPY).read_text(encoding="utf-8")
    assert f"linux /{backup}/boot/vmlinuz-6.12.60" in after and f"rootflags=subvol={backup}" in after
    assert "Before a copy was made the main system" in after
    assert f"/{OLD}/boot/vmlinuz-6.12.41" in after and f"/{COPY}/boot/vmlinuz-6.12.48" in after
    # this system's menu: an entry that starts the staged copy, chosen for the next start only
    menu = disk.grub.read_text(encoding="utf-8")
    assert "--id 'kiboto-promote'" in menu and "linux /@kiboto-staged/boot/vmlinuz-6.12.48" in menu
    assert "rootflags=subvol=@kiboto-staged" in menu and be.ONCE_MARK in menu
    assert ["update-grub"] in disk.calls
    assert disk.env == {be.ONCE_VAR: be.PROMOTE_ID}
    assert be.noted_promote(str(disk.data), booted_at=0) == COPY
    status = be.boot_environment_status(layout=dict(LAYOUT), data_dir=str(disk.data))
    assert status["promote_pending"] == COPY


def test_it_is_refused_from_a_copy_for_a_name_not_on_the_disk_and_without_an_efi_partition(disk, monkeypatch):
    with pytest.raises(SaidError) as e:
        _promote(disk, layout={"root_subvol": COPY, "started_from_copy": True})
    assert e.value.text["msg_key"] == "srv.boot_promote_in_copy"
    with pytest.raises(SaidError):
        _promote(disk, name="@kiboto-pre-not-there-20261201-000000")
    with pytest.raises(SaidError):
        _promote(disk, name="../@rootfs")
    monkeypatch.setattr(be, "esp_uuid", lambda runner, esp=be.ESP: "")
    with pytest.raises(SaidError) as e:
        _promote(disk)
    assert e.value.text["msg_key"] == "srv.boot_once_no_esp"
    assert not (disk.top / be.STAGED).exists() and ["update-grub"] not in disk.calls


def test_a_copy_without_a_kernel_leaves_nothing_staged(disk):
    for f in (disk.top / COPY / "boot").glob("vmlinuz-*"):
        f.unlink()
    with pytest.raises(SaidError) as e:
        _promote(disk)
    assert e.value.text["msg_key"] == "srv.boot_promote_no_kernel"
    assert not (disk.top / be.STAGED).exists() and not disk.grub.exists()


def test_a_failed_menu_update_takes_it_all_back(disk):
    real = disk.run

    def run(cmd):
        if cmd == ["update-grub"] and not any(c == ["update-grub"] for c in disk.calls):
            disk.calls.append(cmd)
            raise subprocess.CalledProcessError(1, cmd, stderr="grub-mkconfig failed")
        return real(cmd)

    disk.run = run
    with pytest.raises(subprocess.CalledProcessError):
        _promote(disk)
    assert not (disk.top / be.STAGED).exists()
    assert "kiboto-promote" not in disk.grub.read_text(encoding="utf-8")
    assert disk.env == {} and be.noted_promote(str(disk.data), booted_at=0) == ""


def test_a_failed_menu_update_never_waits_on_its_own_lock(disk):
    """The undo takes the top level's lock; flock is not re-entrant, so with the lock still held a
    failed update-grub waited on itself for ever (it hung CI, which runs as root and can lock /run).
    The lock here is a real one, in the test's folder, and the call must end within seconds."""
    import threading

    assert be._acquire_top_lock().__enter__ is not None  # the patched path is the one used
    real = disk.run

    def run(cmd):
        if cmd == ["update-grub"] and not any(c == ["update-grub"] for c in disk.calls):
            disk.calls.append(cmd)
            raise subprocess.CalledProcessError(1, cmd)
        return real(cmd)

    disk.run = run
    done = []

    def go():
        with pytest.raises(subprocess.CalledProcessError):
            _promote(disk)
        done.append(True)

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(15)
    assert done == [True], "promote_copy waited on its own lock"
    assert os.path.exists(be.TOP_LOCK)  # the real lock file was taken, not skipped


def test_cancelling_the_next_start_drops_the_staged_copy(disk, monkeypatch):
    _promote(disk)
    monkeypatch.setattr(be, "_default_run", disk.run)
    (disk.esp / be.ONCE_ENV).parent.mkdir(parents=True, exist_ok=True)
    (disk.esp / be.ONCE_ENV).write_bytes(BLOCK)
    be.cancel_once(run_fn=disk.run, esp=str(disk.esp), data_dir=str(disk.data))
    assert not (disk.top / be.STAGED).exists()
    assert "kiboto-promote" not in disk.grub.read_text(encoding="utf-8")
    assert disk.env == {} and be.noted_promote(str(disk.data), booted_at=0) == ""


def test_start_once_waits_while_a_copy_is_becoming_the_main_system(disk):
    _promote(disk)
    with pytest.raises(SaidError) as e:
        be.start_once(
            OLD, layout=dict(LAYOUT), run_fn=disk.run, esp=str(disk.esp), top=str(disk.top), data_dir=str(disk.data)
        )
    assert e.value.text["msg_key"] == "srv.boot_once_promoting"


def test_the_list_of_copies_keeps_the_note(disk):
    _promote(disk)
    be.save_list(str(disk.data), be._copies(str(disk.top)))
    assert json.loads((disk.data / be.STATUS_NAME).read_text(encoding="utf-8"))["promote"]["name"] == COPY


# --- what "Make permanent" keeps from today and what goes back (OSIMAGE-2) ------------------------


def _users(db: Path, people: dict[str, tuple[str, str, str]], sessions: int = 0) -> None:
    """A users database: id -> (name, password hash, role)."""
    import sqlite3

    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE users (id TEXT PRIMARY KEY, username TEXT, password_hash TEXT, role_id TEXT, "
        "status TEXT DEFAULT 'active', must_change_password INTEGER DEFAULT 0)"
    )
    conn.execute("CREATE TABLE sessions (session_id_hash TEXT PRIMARY KEY, user_id TEXT)")
    for uid, (name, pw, role) in people.items():
        conn.execute(
            "INSERT INTO users (id, username, password_hash, role_id) VALUES (?, ?, ?, ?)", (uid, name, pw, role)
        )
    for n in range(sessions):
        conn.execute("INSERT INTO sessions VALUES (?, 'u1')", (f"s{n}",))
    conn.commit()
    conn.close()


def _today_and_then(disk) -> None:
    keys = Path(boot_carry.KEYS_DIR)
    (keys / "pools").mkdir(parents=True)
    (keys / "data-key.cred").write_bytes(b"today's data key")
    (keys / "pools" / "tank.cred").write_bytes(b"tank, encrypted since")
    (keys / "pools" / "half.cred.next").write_bytes(b"being written")
    copy_keys = Path(boot_carry.inside(str(disk.top / COPY), boot_carry.KEYS_DIR))
    copy_keys.mkdir(parents=True)
    (copy_keys / "data-key.cred").write_bytes(b"that day's data key")
    _users(
        disk.data / "users.db",
        {"u1": ("sam", "hash-new", "admin"), "u2": ("pat", "hash-p", "family"), "u4": ("den", "hash-d", "family")},
    )
    _users(
        Path(boot_carry.inside(str(disk.top / COPY), str(disk.data / "users.db"))),
        {"u1": ("sam", "hash-leaked", "admin"), "u2": ("pat", "hash-p", "admin"), "u3": ("old-kid", "hash-k", "kid")},
        sessions=3,
    )


def test_making_a_copy_permanent_keeps_todays_keys_and_passwords(disk):
    import sqlite3

    _today_and_then(disk)
    res = _promote(disk)
    assert res["carried"] == {"keys": ["pools/tank.cred"], "passwords": ["sam"]}
    staged = disk.top / be.STAGED
    staged_keys = Path(boot_carry.inside(str(staged), boot_carry.KEYS_DIR))
    assert (staged_keys / "pools" / "tank.cred").read_bytes() == b"tank, encrypted since"
    assert (staged_keys / "data-key.cred").read_bytes() == b"that day's data key"  # add only: nothing replaced
    assert not (staged_keys / "pools" / "half.cred.next").exists()
    conn = sqlite3.connect(boot_carry.inside(str(staged), str(disk.data / "users.db")))
    rows = dict(conn.execute("SELECT username, password_hash FROM users").fetchall())
    assert rows == {"sam": "hash-new", "pat": "hash-p", "old-kid": "hash-k"}  # the leaked password is gone
    assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0  # everyone signs in again
    conn.close()
    # the copy itself is as it was: only the staged one changed
    then = boot_carry.accounts(boot_carry.inside(str(disk.top / COPY), str(disk.data / "users.db")))
    assert then["u1"]["password_hash"] == "hash-leaked"


def test_the_confirmation_lists_what_goes_back(disk):
    _today_and_then(disk)
    seen = be.promote_preview(COPY, layout=dict(LAYOUT), run_fn=disk.run, top=str(disk.top), data_dir=str(disk.data))
    assert seen["accounts"] == {
        "added": ["den"],
        "removed": ["old-kid"],
        "remade": [],
        "password": ["sam"],
        "role": ["pat"],
    }
    assert seen["keys"] == ["pools/tank.cred"] and seen["name"] == COPY and seen["made_at"] == 1764550923
    assert disk.calls[0][:3] == ["mount", "-o", "subvolid=5"] and disk.calls[-1][0] == "umount"
    assert not (disk.top / be.STAGED).exists()  # it only reads
    with pytest.raises(SaidError):
        be.promote_preview("@kiboto-pre-gone-1", layout=dict(LAYOUT), run_fn=disk.run, top=str(disk.top))
    with pytest.raises(SaidError):
        be.promote_preview("../etc", layout=dict(LAYOUT), run_fn=disk.run, top=str(disk.top))
    with pytest.raises(SaidError):
        be.promote_preview(COPY, layout=dict(LAYOUT, root_fs="ext4"), run_fn=disk.run, top=str(disk.top))
    # a copy without Kiboto's accounts: nothing to compare, said as such
    assert (
        be.promote_preview(OLD, layout=dict(LAYOUT), run_fn=disk.run, top=str(disk.top), data_dir=str(disk.data))[
            "accounts"
        ]
        is None
    )


def test_a_copy_without_accounts_or_keys_is_made_permanent_as_before(disk):
    res = _promote(disk)
    assert res["carried"] == {"keys": [], "passwords": []}
    assert boot_carry.carry_forward(str(disk.top / OLD), "") == {"keys": [], "passwords": []}
    assert boot_carry.accounts(str(disk.data / "nothing.db")) == {}
    (disk.data / "broken.db").write_bytes(b"not a database at all, just bytes")
    assert boot_carry.accounts(str(disk.data / "broken.db")) == {}


def test_the_system_that_was_main_stays_until_the_owner_deletes_it():
    def c(name, kind, made):
        return {"name": name, "kind": kind, "made_at": made}

    copies = [
        c("apt9", "apt", 9),
        c("apt8", "apt", 8),
        c("apt7", "apt", 7),
        c("rollback6", "rollback", 6),
        c("apt5", "apt", 5),
        c("apt4", "apt", 4),
        c("apt3", "apt", 3),
        c("rollback2", "rollback", 2),
    ]
    gone = [x["name"] for x in be.to_prune(copies, keep=5)]
    assert gone == ["apt3"]  # five others kept; the two rollback copies never count and never go


def test_the_list_after_the_restart_is_the_disk_as_it_will_be(disk):
    _today_and_then(disk)  # the data folder is inside the copy, as on the machine
    res = _promote(disk)
    staged = disk.top / be.STAGED
    listed = json.loads(Path(boot_carry.inside(str(staged), str(disk.data / be.STATUS_NAME))).read_text("utf-8"))
    names = [c["name"] for c in listed["copies"]]
    assert names == [res["previous_saved_as"], COPY, OLD]  # the rollback copy, and the copy made main stays one
    assert listed["copies"][0]["kind"] == "rollback" and "promote" not in listed and "once" not in listed


def test_a_data_folder_outside_the_copy_is_left_to_the_start(disk):
    res = _promote(disk)  # no data folder inside the copy: nothing written there, nothing fails
    assert res["ok"] and not Path(boot_carry.inside(str(disk.top / be.STAGED), str(disk.data))).exists()


def test_the_list_follows_the_disk_at_the_start(disk):
    listed = disk.data / be.STATUS_NAME
    note = {"name": COPY, "at": 1.0, "backup": "@kiboto-pre-rollback-1"}
    listed.write_text(json.dumps({"copies": [{"name": COPY, "made_at": 1, "before": "", "kind": ""}], "promote": note}))
    (disk.top / "@kiboto-pre-rollback-20261202-000000" / "etc" / "kiboto").mkdir(parents=True)
    mark = {"name": "@kiboto-pre-rollback-20261202-000000", "made_at": 1796169600, "kind": "rollback", "before": ""}
    (disk.top / "@kiboto-pre-rollback-20261202-000000" / be.MARK).write_text(json.dumps(mark))
    lay = dict(LAYOUT)
    assert be.refresh_list(str(disk.data), layout=lay, run_fn=disk.run, top=str(disk.top)) is True
    now = json.loads(listed.read_text("utf-8"))
    assert [c["name"] for c in now["copies"]] == ["@kiboto-pre-rollback-20261202-000000", COPY, OLD]
    assert now["promote"] == note  # the notes stay
    assert disk.calls[-1][0] == "umount"
    assert be.refresh_list(str(disk.data), layout=lay, run_fn=disk.run, top=str(disk.top)) is False
    assert be.refresh_list(str(disk.data), layout=dict(LAYOUT, root_fs="ext4"), run_fn=disk.run) is False

    def fails(cmd, **_kw):
        raise subprocess.CalledProcessError(32, cmd, stderr="mount: wrong fs type")

    assert be.refresh_list(str(disk.data), layout=lay, run_fn=fails, top=str(disk.top)) is False


@pytest.fixture
def older_menu(disk, tmp_path, monkeypatch):
    """A machine whose list of copies in the boot menu is of a release from before "More"."""
    from backend.services import boot_look

    todo = tmp_path / "todo"
    monkeypatch.setattr(boot_look, "TODO", str(todo))
    monkeypatch.setattr(boot_look, "FROM_IMAGE", str(tmp_path / "from-install-image"))
    disk.grub.write_text("submenu 'Kiboto: start from before an update' {\n  menuentry 'x' {\n  }\n}\n")
    disk.trouble = set()

    def run(cmd):
        if cmd[0] in disk.trouble:
            disk.calls.append(list(cmd))
            raise subprocess.CalledProcessError(1, cmd, stderr="no space left")
        return disk.run(cmd)

    def refresh():
        disk.calls.clear()
        be.refresh_list(
            str(disk.data), layout=dict(LAYOUT), run_fn=run, top=str(disk.top), grub_script_path=str(disk.grub)
        )
        return [c[0] for c in disk.calls].count("update-grub")

    disk.refresh, disk.note, disk.from_image = refresh, todo / "grub", tmp_path / "from-install-image"
    return disk


def test_an_older_menu_is_written_again_in_todays_form(older_menu):
    assert older_menu.refresh() == 1
    text = older_menu.grub.read_text()
    assert "KIBOTO_MENU" in text and COPY in text and not older_menu.note.exists()
    assert older_menu.refresh() == 0 and older_menu.grub.read_text() == text


def test_an_older_menu_waits_while_a_copy_is_to_become_the_main_system(older_menu):
    """The entry that starts the staged copy is only in that script."""
    waiting = older_menu.grub.read_text() + f"menuentry 'y' --id {be.PROMOTE_ID} {{\n}}\n"
    older_menu.grub.write_text(waiting)
    assert older_menu.refresh() == 0 and older_menu.grub.read_text() == waiting


def test_a_menu_that_could_not_be_written_is_tried_again_at_the_next_start(older_menu):
    older_menu.trouble = {"update-grub"}
    assert older_menu.refresh() == 1 and older_menu.note.exists()
    assert older_menu.refresh() == 1 and older_menu.note.exists()  # the script is today's; the menu is not
    older_menu.trouble = set()
    assert older_menu.refresh() == 1 and not older_menu.note.exists()
    assert older_menu.refresh() == 0


def test_on_the_install_image_the_start_up_look_writes_the_menu_that_waits(older_menu, tmp_path):
    """boot_look runs first at each start and takes the note up, though the look is the one applied last."""
    from backend.services import boot_look

    older_menu.from_image.write_text("")
    older_menu.trouble = {"update-grub"}
    assert older_menu.refresh() == 1 and older_menu.note.exists()
    assert older_menu.refresh() == 0  # left to apply.sh
    brand = tmp_path / "release" / "packaging" / "brand"
    brand.mkdir(parents=True)
    (brand / "apply.sh").write_text("")
    mark = tmp_path / "applied"
    mark.write_text(boot_look.fingerprint(str(brand)) + "\n")
    ran = []

    def apply(cmd, timeout):
        ran.append(cmd)
        older_menu.note.unlink()
        return 0, "", ""

    look = {"from_image": str(older_menu.from_image), "mark": str(mark), "run": apply}
    assert boot_look.keep_current(str(tmp_path / "release"), **look) is True and len(ran) == 1
    assert boot_look.keep_current(str(tmp_path / "release"), **look) is False and len(ran) == 1


def test_the_copy_made_main_knows_since_when_it_is(disk):
    _promote(disk)
    assert float((disk.top / be.STAGED / be.MAIN_SINCE.lstrip("/")).read_text()) == 1796169600


def test_the_promote_route_says_what_was_carried(monkeypatch):
    import asyncio

    from backend import door, machine_key
    from backend.api.machine import StartOnceRequest, promote_boot_environment

    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(be, "running_from_copy", lambda: False)
    monkeypatch.setattr(be, "boot_environment_status", lambda **_kw: {"root_fs": "btrfs", "snapshots": []})
    carried = {"keys": ["pools/tank.cred"], "passwords": ["sam"]}
    monkeypatch.setattr(door, "via", lambda op, fn, **kw: {"ok": True, "previous_saved_as": "@r", "carried": carried})
    res = asyncio.run(promote_boot_environment(StartOnceRequest(name=COPY), **_ASKED))
    assert res["carried"] == carried and res["previous_saved_as"] == "@r"
    # an older root service says nothing of it: nothing carried is said, not a failure
    monkeypatch.setattr(door, "via", lambda op, fn, **kw: {"ok": True, "previous_saved_as": "@r"})
    assert asyncio.run(promote_boot_environment(StartOnceRequest(name=COPY), **_ASKED))["carried"] == {
        "keys": [],
        "passwords": [],
    }


def test_the_preview_route(client, auth_headers, monkeypatch):
    from backend import door, machine_key

    monkeypatch.setattr(machine_key, "active", lambda: True)
    asked = []

    def via(op, here, **args):
        asked.append((op, args))
        if args.get("name") == "@kiboto-pre-gone-1":
            raise SaidError("There is no such copy.", "boot_once_unknown")
        return {"name": args["name"], "accounts": None, "keys": []}

    monkeypatch.setattr(door, "via", via)
    url = "/api/system/machine/boot-environments/promote-preview"
    r = client.get(url, params={"name": COPY}, headers=auth_headers)
    assert r.status_code == 200 and asked[-1] == ("boot.promote_preview", {"name": COPY})
    r = client.get(url, params={"name": "@kiboto-pre-gone-1"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.boot_once_unknown"
    assert client.get(url, params={"name": "../etc"}, headers=auth_headers).status_code == 422
    monkeypatch.setattr(machine_key, "active", lambda: False)
    assert client.get(url, params={"name": COPY}, headers=auth_headers).status_code == 404
    from backend.services import host_door

    assert set(host_door.OPERATIONS["boot.promote_preview"].args) == {"name"}
    monkeypatch.setattr(be, "promote_preview", lambda name, data_dir="", **_kw: {"name": name, "data_dir": data_dir})
    assert host_door._boot_promote_preview(COPY)["name"] == COPY


# --- the finishing step, run as the copy runs it (with stand-ins for findmnt, mount and mv) -------


def _bin(tmp_path: Path, fsroot: str) -> Path:
    b = tmp_path / "bin"
    b.mkdir()
    tools = {
        "findmnt": f'case "$*" in *FSROOT*) echo "{fsroot}" ;; *) echo "/dev/vda2[/x]" ;; esac\n',
        "mount": "exit 0\n",
        "umount": "exit 0\n",
        "update-grub": 'echo ran >> "$KIBOTO_PROMOTE_ROOT/update-grub.log"\n',
        # the finishing step's writes are put on the disk (sync stands in; it says when it ran)
        "sync": 'echo "sync $*" >> "$KIBOTO_PROMOTE_ROOT/events.log"\n',
        "btrfs": "exit 1\n",  # no subvolumes inside (the private folders: test_homesys_bootenv)
        # GNU mv as it behaves: without -T a folder target is a folder to move INTO (the VM trial
        # found the finishing step exchanging @rootfs with a path inside the copy)
        "mv": (
            'x=; t=; while [ $# -gt 2 ]; do case "$1" in --exchange) x=1 ;; -T) t=1 ;; esac; shift; done\n'
            '[ -z "$t" ] && [ -d "$2" ] && { echo "mv: target is a folder (no -T)"; exit 1; }\n'
            'if [ -n "$x" ]; then\n'
            '  [ -n "${KB_NO_EXCHANGE:-}" ] && exit 1\n'
            '  /bin/mv "$1" "$1.x" && /bin/mv "$2" "$1" && /bin/mv "$1.x" "$2"\n'
            'else /bin/mv "$1" "$2"; fi\n'
        ),
    }
    for name, body in tools.items():
        (b / name).write_text("#!/bin/sh\n" + body, encoding="utf-8")
        (b / name).chmod(0o755)
    return b


def _finishing_root(tmp_path: Path, backup: str) -> Path:
    """The running copy (/) and the disk's top level as the finishing start sees them."""
    root = tmp_path / "root"
    top = root / "run" / "kiboto-promote-top"
    _system(top / "@rootfs", "6.12.60", "@rootfs")
    _system(top / be.STAGED, "6.12.48", be.STAGED)
    (root / "etc" / "kiboto").mkdir(parents=True)
    (root / "etc" / "fstab").write_text("UUID=abc / btrfs defaults,subvol=@kiboto-staged 0 0\n", encoding="utf-8")
    (root / be.PENDING).write_text(json.dumps({"from": COPY, "backup": backup}), encoding="utf-8")
    wants = root / be.FINISH_WANTS
    wants.parent.mkdir(parents=True)
    wants.write_text("", encoding="utf-8")
    return root


def _finish(tmp_path: Path, fsroot: str, root: Path, backup: str, **env: str):
    mark = json.dumps({"name": backup, "made_at": 1764633600, "kind": "rollback", "before": ""})
    script = tmp_path / "finish.sh"
    script.write_text(be.finish_script(backup, mark), encoding="utf-8")
    path = f"{_bin(tmp_path, fsroot)}:{os.environ['PATH']}"
    return subprocess.run(
        ["sh", str(script)],
        env={**os.environ, "PATH": path, "KIBOTO_PROMOTE_ROOT": str(root), **env},
        capture_output=True,
        text=True,
        check=False,
    )


BACKUP = "@kiboto-pre-rollback-20261202-000000"


def test_the_finishing_start_swaps_the_copy_in_and_keeps_the_old_system_as_a_copy(tmp_path):
    root = _finishing_root(tmp_path, BACKUP)
    top = root / "run" / "kiboto-promote-top"
    out = _finish(tmp_path, "/@kiboto-staged", root, BACKUP)
    assert out.returncode == 0, out.stdout + out.stderr
    assert (top / "@rootfs" / "boot" / "vmlinuz-6.12.48").exists()  # the copy is @rootfs now
    assert (top / BACKUP / "boot" / "vmlinuz-6.12.60").exists()  # the old system is the rollback copy
    assert not (top / be.STAGED).exists()
    assert "subvol=@rootfs" in (root / "etc" / "fstab").read_text(encoding="utf-8")
    old_fstab = (top / BACKUP / "etc" / "fstab").read_text(encoding="utf-8")
    assert f"defaults\tsubvol={BACKUP}" in old_fstab or f"defaults,subvol={BACKUP}" in old_fstab
    assert "subvol=@docker" in old_fstab
    assert json.loads((top / BACKUP / be.MARK).read_text(encoding="utf-8"))["kind"] == "rollback"
    assert not (root / be.PENDING).exists() and not (root / be.FINISH_WANTS).exists()
    assert (root / "update-grub.log").read_text(encoding="utf-8") == "ran\n"


def test_a_failed_exchange_leaves_the_old_system_to_start_next(tmp_path):
    root = _finishing_root(tmp_path, BACKUP)
    top = root / "run" / "kiboto-promote-top"
    out = _finish(tmp_path, "/@kiboto-staged", root, BACKUP, KB_NO_EXCHANGE="1")
    assert out.returncode == 1 and "could not be swapped in" in out.stdout
    assert (top / "@rootfs" / "boot" / "vmlinuz-6.12.60").exists() and (top / be.STAGED).is_dir()
    assert "subvol=@kiboto-staged" in (root / "etc" / "fstab").read_text(encoding="utf-8")


def test_a_power_cut_after_the_exchange_is_finished_at_the_next_start(tmp_path):
    root = _finishing_root(tmp_path, BACKUP)
    top = root / "run" / "kiboto-promote-top"
    # the exchange happened, then the power went: @rootfs is the copy, the staged name the old system
    (top / "@rootfs").rename(top / "old")
    (top / be.STAGED).rename(top / "@rootfs")
    (top / "old").rename(top / be.STAGED)
    (root / "etc" / "fstab").write_text("UUID=abc / btrfs defaults,subvol=@rootfs 0 0\n", encoding="utf-8")
    out = _finish(tmp_path, "/@rootfs", root, BACKUP)
    assert out.returncode == 0, out.stdout + out.stderr
    assert (top / BACKUP / "boot" / "vmlinuz-6.12.60").exists() and not (top / be.STAGED).exists()
    assert not (root / be.PENDING).exists()


def test_the_finishing_step_does_nothing_on_another_system(tmp_path):
    root = _finishing_root(tmp_path, BACKUP)
    out = _finish(tmp_path, f"/{OLD}", root, BACKUP)
    assert out.returncode == 0 and (root / be.PENDING).exists()
    (root / be.PENDING).unlink()
    assert (
        _finish(
            tmp_path / "again" if (tmp_path / "again").mkdir() is None else tmp_path, "/@kiboto-staged", root, BACKUP
        ).returncode
        == 0
    )


def test_the_finishing_script_refuses_a_name_it_could_not_quote():
    with pytest.raises(ValueError):
        be.finish_script("@kiboto-pre-x'; rm -rf /'", "{}")
    with pytest.raises(ValueError):
        be.finish_script("@rootfs", "{}")


# --- OS10-OS-2: the sign-in details carried again as the machine shuts down -----------------------
def _accounts(path: Path, password: str, passkeys: list[str]) -> None:
    import sqlite3

    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, username TEXT, password_hash TEXT, role_id TEXT, "
        "status TEXT DEFAULT 'active', must_change_password INTEGER DEFAULT 0)"
    )
    conn.execute("CREATE TABLE IF NOT EXISTS passkeys (id TEXT PRIMARY KEY, user_id TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS api_tokens (token_id TEXT PRIMARY KEY, user_id TEXT)")
    conn.execute("DELETE FROM users")
    conn.execute("DELETE FROM passkeys")
    conn.execute(
        "INSERT INTO users (id, username, password_hash, role_id) VALUES ('u1', 'sam', ?, 'admin')", (password,)
    )
    conn.executemany("INSERT INTO passkeys VALUES (?, 'u1')", [(p,) for p in passkeys])
    conn.commit()
    conn.close()


def _read(path: Path) -> tuple[str, list[str]]:
    import sqlite3

    conn = sqlite3.connect(path)
    try:
        pw = conn.execute("SELECT password_hash FROM users WHERE id = 'u1'").fetchone()[0]
        keys = sorted(r[0] for r in conn.execute("SELECT id FROM passkeys"))
    finally:
        conn.close()
    return pw, keys


@pytest.fixture
def chosen(disk, monkeypatch):
    """A copy chosen with "Make permanent" at the click, and today's accounts changed after it."""
    from backend.services import admin_second_steps, admin_verifiers, samba_host

    tmp = disk.top.parent
    monkeypatch.setattr(admin_verifiers, "PATH", str(tmp / "etc-kiboto" / "admin-verifiers.json"))
    monkeypatch.setattr(admin_verifiers, "SEEDED", str(tmp / "etc-kiboto" / "admin-verifiers.seeded"))
    monkeypatch.setattr(admin_second_steps, "PATH", str(tmp / "etc-kiboto" / "second-steps.json"))
    monkeypatch.setattr(admin_second_steps, "SEEDED", str(tmp / "etc-kiboto" / "second-steps.seeded"))
    monkeypatch.setattr(samba_host, "PRIVATE_DIR", str(tmp / "samba-private"))
    monkeypatch.setattr(be, "_booted_at", lambda *a, **k: 0.0)
    _accounts(disk.data / "users.db", "hash-at-click", ["pk-phone", "pk-laptop"])
    _accounts(Path(boot_carry.inside(str(disk.top / COPY), str(disk.data / "users.db"))), "hash-then", ["pk-phone"])
    _promote(disk)
    staged_db = Path(boot_carry.inside(str(disk.top / be.STAGED), str(disk.data / "users.db")))
    assert _read(staged_db)[0] == "hash-at-click"  # the click carried what there was then
    _accounts(disk.data / "users.db", "hash-changed-later", [])  # a new password, the phone's passkey removed
    return staged_db


def _at_shutdown(d, **kw):
    return be.carry_at_shutdown(str(d.data), layout=dict(LAYOUT, **kw), run_fn=d.run, top=str(d.top))


def test_a_password_changed_after_the_click_is_carried_at_shutdown(disk, chosen):
    res = _at_shutdown(disk)
    assert res["carried"] and res["promote"] == COPY and res["passwords"] == ["sam"]
    assert _read(chosen) == ("hash-changed-later", [])  # and the removed passkey never comes back
    assert ["mount", "-o", "subvolid=5", "/dev/vda2", str(disk.top)] in disk.calls
    assert disk.calls[-1] == ["umount", str(disk.top)]


def test_nothing_is_carried_without_a_choice_or_into_anything_but_the_staged_copy(disk, chosen, monkeypatch):
    pending = disk.top / be.STAGED / be.PENDING
    pending.write_text(json.dumps({"from": OLD}), encoding="utf-8")  # another copy's note
    assert _at_shutdown(disk) == {"carried": False, "why": "nothing_chosen"}  # it says no time
    assert _read(chosen)[0] == "hash-at-click"
    good = json.dumps({"from": COPY, "at": time.time()})
    pending.unlink()
    (disk.top / "elsewhere.json").write_text(good, encoding="utf-8")
    pending.symlink_to(disk.top / "elsewhere.json")
    assert _at_shutdown(disk)["why"] == "nothing_chosen"
    pending.unlink()
    for odd in ("[]", "{", '{"from": "@rootfs", "at": 9e9}', json.dumps({"from": COPY, "at": []}), "[" * 60000):
        pending.write_text(odd, encoding="utf-8")
        assert _at_shutdown(disk)["why"] == "nothing_chosen"
    pending.write_text(good, encoding="utf-8")
    assert _at_shutdown(disk, started_from_copy=True)["why"] == "no_copies_here"
    monkeypatch.setattr(be, "_booted_at", lambda *a, **k: time.time() + 5)  # that start came and did not take it
    assert _at_shutdown(disk) == {"carried": False, "why": "nothing_chosen"}
    assert _read(chosen)[0] == "hash-at-click"


def test_the_pages_note_decides_nothing_about_a_copy_to_become_the_main_system(disk, chosen):
    """Root goes by its own note in the staged copy, with or without the one in the data folder."""
    be._note(str(disk.data), "promote", None)
    ask = {"layout": dict(LAYOUT), "run_fn": disk.run, "top": str(disk.top)}
    for refused in (be.start_once, be.delete_copy):
        with pytest.raises(SaidError) as e:
            refused(OLD, **ask, esp=str(disk.esp), grub_script_path=str(disk.grub), data_dir=str(disk.data))
        assert e.value.text["msg_key"] == "srv.boot_once_promoting"
    assert be.chosen_main_on(dict(LAYOUT), disk.run) == COPY
    assert _at_shutdown(disk)["passwords"] == ["sam"] and _read(chosen)[0] == "hash-changed-later"
    be.cancel_once(run_fn=disk.run, esp=str(disk.esp), data_dir=str(disk.data))  # taken back all the same
    assert disk.env == {} and not (disk.top / be.STAGED).exists()
    # and a note of a choice nobody made stops nothing
    be._note(str(disk.data), "promote", {"name": COPY, "at": 9e9})
    be._note(str(disk.data), "once", {"name": OLD, "at": 9e9})
    assert be.chosen_main_on(dict(LAYOUT), disk.run) == ""
    be.delete_copy(OLD, **ask, esp=str(disk.esp), grub_script_path=str(disk.grub), data_dir=str(disk.data))
    assert not (disk.top / OLD).exists()


def test_a_system_disk_that_can_not_be_read_does_not_say_that_none_is_chosen(disk):
    def broken(cmd):
        raise subprocess.CalledProcessError(32, cmd)

    with pytest.raises(subprocess.CalledProcessError):
        be.chosen_main_on(dict(LAYOUT), broken)
    assert be.chosen_main_on({**LAYOUT, "root_fs": "ext4"}, broken) == ""


def test_a_clock_set_after_the_click_changes_nothing(disk, chosen, tmp_path, monkeypatch):
    """The note names the start it was written in; the clock counts only for notes that don't."""
    start = tmp_path / "boot_id"
    start.write_text("this-start\n")
    monkeypatch.setattr(be, "BOOT_ID", str(start))
    _promote(disk)
    assert json.loads((disk.top / be.STAGED / be.PENDING).read_text())["boot"] == "this-start"
    monkeypatch.setattr(be, "_booted_at", lambda *a, **k: time.time() + 3000)  # the clock was put forward
    assert _at_shutdown(disk)["promote"] == COPY and _read(chosen)[0] == "hash-changed-later"
    start.write_text("the-next-start\n")  # that start did not take it
    monkeypatch.setattr(be, "_booted_at", lambda *a, **k: 0.0)
    assert be.chosen_main(str(disk.top)) == ""


# --- the file of the choice for the next start -----------------------------------------------------------
def _choice(disk, raw):
    env = disk.esp / be.ONCE_ENV
    env.parent.mkdir(parents=True, exist_ok=True)
    env.write_bytes(raw)
    real = disk.run

    def run(cmd):  # as grub-editenv 2.12 does with a file that is no whole block
        if cmd[0].endswith("grub-editenv") and cmd[2] != "create" and len(env.read_bytes()) < 1024:
            raise subprocess.CalledProcessError(1, cmd, stderr="grub-editenv: error: invalid environment block.")
        return real(cmd)

    return env, {"layout": dict(LAYOUT), "run_fn": run, "top": str(disk.top), "esp": str(disk.esp)}, run


@pytest.mark.parametrize("raw", [b"", BLOCK[:600], b"\0" * 1024])
def test_a_damaged_choice_is_no_choice_and_the_file_is_made_anew(disk, raw):
    env, ask, run = _choice(disk, raw)
    more = {"grub_script_path": str(disk.grub), "data_dir": str(disk.data)}
    assert be.once_choice(run, esp=str(disk.esp)) == "" and env.read_bytes() == BLOCK
    for act in (
        lambda: be.start_once(OLD, **ask, **more),
        lambda: be.cancel_once(run_fn=run, esp=str(disk.esp), data_dir=str(disk.data)),
        lambda: be.promote_copy(OLD, **ask, **more),
        lambda: be.cancel_once(run_fn=run, esp=str(disk.esp), data_dir=str(disk.data)),
        lambda: be.delete_copy(OLD, **ask, **more),
    ):
        env.write_bytes(raw)
        assert act()["ok"] and env.read_bytes() == BLOCK
    assert disk.env == {} and not (disk.top / OLD).exists()


def test_a_choice_that_can_not_be_read_is_not_taken_for_none(disk, monkeypatch):
    env, _ask, run = _choice(disk, BLOCK)

    def unreadable(path):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(be, "_damaged", unreadable)
    with pytest.raises(OSError):
        be.once_choice(run, esp=str(disk.esp))
    assert env.read_bytes() == BLOCK


def test_the_choice_is_taken_back_first_whatever_the_system_disk_says(disk):
    _env, _ask, run = _choice(disk, BLOCK)
    disk.env[be.ONCE_VAR] = "kiboto-be-" + OLD
    be._note(str(disk.data), "once", {"name": OLD, "at": 9e9})

    def no_mount(cmd):
        if cmd[0] == "mount":
            raise subprocess.CalledProcessError(32, cmd)
        return run(cmd)

    with pytest.raises(subprocess.CalledProcessError):
        be.cancel_once(run_fn=no_mount, esp=str(disk.esp), data_dir=str(disk.data))
    assert disk.env == {} and be.noted_once(str(disk.data), booted_at=0) == ""


def test_only_a_machine_going_down_carries_not_a_restart_of_the_service(monkeypatch, disk):
    def says(word):
        return lambda cmd: SimpleNamespace(returncode=0 if word == "running" else 1, stdout=word + "\n", stderr="")

    assert be._shutting_down(says("stopping")) is True
    assert be._shutting_down(says("running")) is False
    assert be._shutting_down(lambda cmd: (_ for _ in ()).throw(OSError("no systemctl"))) is False
    # the real runner: systemctl exits 1 while the machine is stopping, and the runner raises on that
    from backend import machine_key

    monkeypatch.setattr(machine_key, "run", lambda cmd, timeout=None: (1, "stopping\n", ""))
    assert be._shutting_down() is True
    monkeypatch.setattr(machine_key, "run", lambda cmd, timeout=None: (1, "degraded\n", ""))
    assert be._shutting_down() is False
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(disk.data))
    carried = []
    monkeypatch.setattr(be, "carry_at_shutdown", lambda data_dir, **_kw: carried.append(data_dir) or {})
    monkeypatch.setattr(be, "_default_run", says("running"))
    assert be.main(["x", "carry-at-stop"]) == 0 and carried == []
    monkeypatch.setattr(be, "_default_run", says("stopping"))
    assert be.main(["x", "carry-at-stop"]) == 0 and carried == [str(disk.data)]

    def broken(data_dir, **_kw):
        raise OSError("the disk could not be opened")

    monkeypatch.setattr(be, "carry_at_shutdown", broken)
    assert be.main(["x", "carry-at-stop"]) == 0  # never fails the stop


def test_the_door_unit_carries_after_it_stopped():
    text = (Path(__file__).resolve().parent.parent / "packaging" / "kiboto-door.service").read_text(encoding="utf-8")
    assert (
        "ExecStopPost=-/usr/bin/timeout -k 10 60 "  # a disk that hangs never holds up the shutdown
        "/opt/kiboto/current/venv/bin/python -m backend.services.boot_environments carry-at-stop\n" in text
    )
