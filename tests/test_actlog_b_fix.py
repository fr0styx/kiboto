"""Activity, part B, as the trial on a Kiboto OS test machine found it: the web process (the user
kiboto) reads smbd's files in Kiboto's own log folder; a new folder (Samba makes it under a
temporary name) is one entry; smbd processes that write to the .old file after a rotation lose
nothing; saves through temporary names are one write of the file saved; only a Samba that knows
every operation name gets full_audit; a delete the Recycle Bin does not keep never says it does.

The audit lines in tests/fixtures/samba_full_audit are the trial's own, with the address, the
computer's name and the accounts made up."""

import os
import pathlib

import httpx
import pytest

from backend import legacy_names
from backend.services import (
    host_door,
    samba_engine,
    samba_host,
    samba_trusted,
    share_activity,
    share_activity_loop,
    smb_audit,
    smb_signins,
)
from backend.services.samba_engine import SambaShareConfig

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "samba_full_audit"
ROOT = "/srv/kbabtest"
SHARES = {"kbabtest": (ROOT, True)}
ASK_SMBD, ASK_CONTAINER = smb_audit._host_version, smb_audit._container_version  # stubbed for every other test


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(share_activity, "_file", lambda: str(tmp_path / "share_activity.json"))
    monkeypatch.setattr(smb_audit, "_pos_file", lambda: str(tmp_path / "pos.json"))
    monkeypatch.setattr(samba_host, "active", lambda: False)
    monkeypatch.setattr(smb_audit, "_host_version", lambda: "Version 4.22.11-Debian")
    monkeypatch.setattr(smb_audit, "_container_version", lambda: "4.23.8")
    share_activity._reset_for_tests()
    share_activity_loop._reset_for_tests()
    smb_signins._reset_for_tests()
    yield
    share_activity._reset_for_tests()
    share_activity_loop._reset_for_tests()
    smb_signins._reset_for_tests()


def trial(name):
    return (FIXTURES / name).read_text(encoding="utf-8").splitlines()


def recorded(lines):
    share_activity.put("kbabtest", ROOT, True, False, [])
    smb_audit.record(smb_audit.parse(lines), SHARES.get)
    return [
        (r["username"], r["action"], r["path"].replace(ROOT, "~"), r["target"].replace(ROOT, "~"), r["detail"])
        for r in share_activity._queue
    ]


def line(op, args, user="sam"):
    return f"  kbaudit|{user}|192.0.2.10|DEN-PC|kbabtest|{op}|ok|{args}"


# --- A: the files are in a folder the web process can read --------------------------------------


def test_smbd_writes_its_files_for_kiboto_into_kibotos_own_log_folder():
    assert samba_host.LOG_DIR == "/var/log/kiboto"
    assert tuple(os.path.join(samba_host.LOG_DIR, n) for n in ("samba-auth.json", "samba-files.log")) == (
        samba_host.AUTH_LOG,
        samba_host.FILES_LOG,
    )
    assert smb_audit.FILES_LOG == samba_host.FILES_LOG and smb_signins.AUTH_LOG == samba_host.AUTH_LOG
    level = next(x for x in samba_host.global_lines("/var/lib/kiboto/samba") if "log level" in x)
    assert level == f"   log level = 0 auth_json_audit:2@{samba_host.AUTH_LOG} full_audit:1@{samba_host.FILES_LOG}"
    assert "/var/log/samba" not in level


def test_the_log_folder_is_roots_entered_by_the_web_group_and_never_a_link(tmp_path, monkeypatch):
    owners = []
    monkeypatch.setattr(samba_host.os, "lchown", lambda p, u, g: owners.append((p, u, g)))
    monkeypatch.setattr(samba_host.grp, "getgrnam", lambda name: type("G", (), {"gr_gid": 4242})())
    folder = tmp_path / "log"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    folder.symlink_to(elsewhere)  # a link put in its place is taken away, never followed
    assert samba_host.ensure_log_dir(str(folder)) is True
    assert folder.is_dir() and not folder.is_symlink() and elsewhere.is_dir()
    assert oct(folder.stat().st_mode & 0o777) == "0o750" and owners == [(str(folder), 0, 4242)]

    def no_group(name):
        raise KeyError(name)

    monkeypatch.setattr(samba_host.grp, "getgrnam", no_group)
    assert samba_host.ensure_log_dir(str(folder)) is True and owners[-1] == (str(folder), 0, 0)

    def refused(*a):
        raise PermissionError("not root")

    monkeypatch.setattr(samba_host.os, "lchown", refused)
    assert samba_host.ensure_log_dir(str(folder)) is False
    assert samba_host.ensure_log_dir() is False  # the machine's own folder: never from the test suite


def test_the_door_moves_the_old_setting_once_and_tells_smbd_without_disconnecting(tmp_path, monkeypatch):
    etc = tmp_path / "etc" / "samba"
    etc.mkdir(parents=True)
    trusted = etc / "kiboto.conf"
    made, pointed, ran = [], [], []
    monkeypatch.setattr(samba_host, "ensure_log_dir", lambda path=samba_host.LOG_DIR: made.append(path) or True)

    def point(conf, etc_conf=samba_host.ETC_CONF, door_ok=True):
        pointed.append((conf, etc_conf, door_ok))
        trusted.write_text(f"[global]\n   log level = 0 auth_json_audit:2@{samba_host.AUTH_LOG}\n")
        return False

    monkeypatch.setattr(samba_host, "point_samba_here", point)

    def run(cmd, feed=None, timeout=20):
        ran.append(cmd)
        return 0, "", ""

    conf, etc_conf = str(tmp_path / "data" / "smb.conf"), str(etc / "smb.conf")
    log = str(tmp_path / "log")
    assert samba_host.move_logs_once(conf, etc_conf, run, log) is False  # nothing written yet
    trusted.write_text("[global]\n   log level = 0 auth_json_audit:2@/var/log/samba/kiboto-auth.json\n")
    assert samba_host.move_logs_once(conf, etc_conf, run, log) is True
    assert pointed == [(conf, etc_conf, False)]
    assert [c for c in ran if c[0] == "smbcontrol"] == [["smbcontrol", "all", "reload-config"]]
    assert samba_host.move_logs_once(conf, etc_conf, run, log) is False  # once only
    assert len(pointed) == 1 and made == [log, log, log]


def test_the_door_makes_the_folder_at_its_start_on_kiboto_os_only(monkeypatch):
    calls = []
    monkeypatch.setattr(samba_host, "move_logs_once", lambda conf: calls.append(conf) or True)
    assert host_door.samba_logs_at_start() is False and calls == []
    monkeypatch.setattr(samba_host, "active", lambda: True)
    assert host_door.samba_logs_at_start() is True and calls == [samba_engine.SAMBA_CONF_FILE]

    def broken(conf):
        raise OSError("read-only file system")

    monkeypatch.setattr(samba_host, "move_logs_once", broken)
    assert host_door.samba_logs_at_start() is False


def test_the_settings_written_for_smbd_make_the_folder_first(tmp_path, monkeypatch):
    made = []
    monkeypatch.setattr(samba_host, "ensure_log_dir", lambda path=samba_host.LOG_DIR: made.append(path) or True)
    monkeypatch.setattr(samba_trusted, "write", lambda *a, **k: True)
    monkeypatch.setattr(samba_host, "ETC_CONF", str(tmp_path / "smb.conf"))
    samba_host.point_samba_here(str(tmp_path / "kb.conf"), samba_host.ETC_CONF, door_ok=False)
    assert made == [samba_host.LOG_DIR]
    made.clear()
    samba_host.point_samba_here(str(tmp_path / "kb.conf"), str(tmp_path / "other.conf"), door_ok=False)
    assert made == []  # a copy elsewhere (tests, tools) leaves the machine's folder alone

    def run(cmd, feed=None, timeout=20):
        return 0, "", ""

    monkeypatch.setattr(samba_host.door, "available", lambda: False)
    monkeypatch.setattr(samba_host, "run", run)
    monkeypatch.setattr(samba_host, "_REAL_RUN", run)
    monkeypatch.setattr(samba_host, "ensure_accounts", lambda numbers, do=None: None)
    assert samba_host.reload({"shares": [], "ips": [], "homes": False}, {}, run)
    assert made == [samba_host.LOG_DIR]


def test_the_samba_container_is_never_told_about_kibotos_log_folder(tmp_path, monkeypatch):
    engine = _engine(tmp_path, monkeypatch)
    share_activity.put("Docs", str(tmp_path / "Docs"), True, False, [])
    monkeypatch.setattr(smb_audit, "support", lambda: (True, ""))
    conf = engine.generate_and_save_conf()
    assert "/var/log/kiboto" not in conf and "/var/log/samba" not in conf
    assert "   log level = 0 full_audit:1" in conf  # the Companion: lines to the container's output


def _stat_refused(monkeypatch, path):
    real = os.stat

    def stat(p, *a, **k):
        if str(p) == str(path):
            raise PermissionError(13, "Permission denied", str(p))
        return real(p, *a, **k)

    monkeypatch.setattr(os, "stat", stat)


def test_a_file_that_cannot_be_read_is_said_once_and_shown_in_the_dialog(tmp_path, monkeypatch, caplog):
    log = tmp_path / "samba-files.log"
    log.write_text(line("mkdirat", f"{ROOT}/before") + "\n")
    monkeypatch.setattr(smb_audit, "support", lambda: (True, ""))
    with monkeypatch.context() as m:
        _stat_refused(m, log)
        assert smb_audit.new_file_lines(str(log)) == []
        assert smb_audit.new_file_lines(str(log)) == []
    said = [r for r in caplog.records if "can't be read" in r.getMessage()]
    assert len(said) == 1 and smb_audit.problem() == "unreadable"
    cov = share_activity_loop.coverage()["smb"]
    assert cov == {"ok": False, "code": "unreadable", "reason": smb_audit.REASONS["unreadable"]}
    assert smb_audit.new_file_lines(str(log)) == [] and smb_audit.problem() == ""  # readable: from its end
    assert share_activity_loop.coverage()["smb"]["ok"] is True

    def unreadable(path, off):
        raise PermissionError(13, "Permission denied", path)

    with monkeypatch.context() as m:
        m.setattr(smb_audit, "_read_from", unreadable)
        assert smb_audit.new_file_lines(str(log)) == [] and smb_audit.problem() == "unreadable"
    assert smb_audit.new_file_lines(str(log)) == [] and smb_audit.problem() == ""


def test_a_missing_folder_is_said_and_a_file_smbd_has_not_made_yet_is_not(tmp_path):
    assert smb_audit.new_file_lines(str(tmp_path / "gone" / "samba-files.log")) == []
    assert smb_audit.problem() == "no_log_folder" and "missing" in smb_audit.REASONS["no_log_folder"]
    assert smb_audit.new_file_lines(str(tmp_path / "samba-files.log")) == []
    assert smb_audit.problem() == ""


def test_failed_sign_ins_that_cannot_be_read_are_said_once_and_old_ones_never_counted(tmp_path, monkeypatch, caplog):
    log = tmp_path / "samba-auth.json"
    old = '{"Authentication": {"status": "NT_STATUS_WRONG_PASSWORD", "remoteAddress": "ipv4:192.0.2.66:5000"}}\n'
    log.write_text(old * 3)
    with monkeypatch.context() as m:
        _stat_refused(m, log)
        assert smb_signins.new_failures(str(log)) == [] and smb_signins.new_failures(str(log)) == []
    assert len([r for r in caplog.records if "Failed sign-ins can't be read" in r.getMessage()]) == 1
    assert smb_signins.new_failures(str(log)) == []  # readable now: from its end, the old ones are not news
    with open(log, "a") as f:
        f.write(old.replace("192.0.2.66", "192.0.2.67"))
    assert [f["ip"] for f in smb_signins.new_failures(str(log))] == ["192.0.2.67"]
    gone = tmp_path / "none.json"
    assert smb_signins.new_failures(str(gone)) == []
    gone.write_text(old)  # made after: only new failures in it
    assert [f["ip"] for f in smb_signins.new_failures(str(gone))] == ["192.0.2.66"]


# --- B: a new folder is one entry ------------------------------------------------------------------


def test_a_new_folder_made_under_a_temporary_name_is_one_mkdir():
    # the folder's own name at the end, or a random one (the Samba container from 4.23.15 on)
    for last in ("t2d", "1ddda4a1-c828-4910-8166-169039d3abf6"):
        tmp = f"{ROOT}/.::TMPNAME:D:25469%6591823122370224732:{last}"
        assert smb_audit.change_of(smb_audit.parse([line("mkdirat", tmp)])[0], ROOT) is None
        ev = smb_audit.parse([line("renameat", f"{tmp}|{ROOT}/t2d")])[0]
        assert smb_audit.change_of(ev, ROOT) == {"action": "mkdir", "path": f"{ROOT}/t2d"}
    assert recorded(trial("t2_new_folder.txt")) == [
        ("sam", "write", "~/t2.txt", "", ""),
        ("sam", "mkdir", "~/t2d", "", ""),
        ("sam", "move", "~/t2.txt", "~/t2d", ""),
        ("sam", "delete", "~/t2d/t2.txt", "", "to the Recycle Bin"),
        ("sam", "delete_permanent", "~/t2d", "", ""),
    ]


def test_the_trials_changes_each_one_entry():
    assert recorded(trial("t5_changes.txt")) == [
        ("sam", "write", "~/new.txt", "", ""),
        ("sam", "write", "~/big.bin", "", ""),
        ("sam", "mkdir", "~/Docs", "", ""),
        ("sam", "rename", "~/new.txt", "~/renamed.txt", ""),
        ("sam", "move", "~/renamed.txt", "~/Docs", ""),
        ("sam", "move", "~/Docs/renamed.txt", "~", "new name: moved-and-renamed.txt"),
        ("sam", "delete", "~/moved-and-renamed.txt", "", "to the Recycle Bin"),
        ("robin", "write", "~/big.bin", "", ""),
    ]


# --- C: smbd processes that write to .old after a rotation -----------------------------------------


def test_lines_written_to_the_old_file_after_samba_started_a_new_one_are_all_read(tmp_path):
    """The trial's T7b: robin's puts crossed a rotation at max log size; sam's smbd process went
    on writing a_1 to a_8 into .old until its own check, then a_9 on into the new file."""
    log = tmp_path / "samba-files.log"
    old = pathlib.Path(str(log) + ".old")

    def put(f, name, user="sam"):
        f.write(line("create_file", f"0x12019f|file|overwrite_if|{ROOT}/{name}", user) + "\n")
        f.flush()

    def names(lines):
        return [ln.rsplit("/", 1)[-1] for ln in lines]

    got = []
    log.write_text("")
    assert smb_audit.new_file_lines(str(log)) == []  # the first look: from the end
    with open(log, "a") as sams:  # sam's smbd process keeps its file open across the rotation
        with open(log, "a") as robins:
            put(sams, "a_0")
            for i in range(3):
                put(robins, f"r_{i}", "robin")
            got += names(smb_audit.new_file_lines(str(log)))
            put(robins, "r_3", "robin")
        os.replace(log, old)  # robin's process rotates and opens a new file; sam's does not notice
        with open(log, "a") as robins:
            put(robins, "r_4", "robin")
        got += names(smb_audit.new_file_lines(str(log)))
        for i in range(1, 9):
            put(sams, f"a_{i}")  # still into .old
            got += names(smb_audit.new_file_lines(str(log)))
    with open(log, "a") as sams:  # sam's process noticed and reopened
        for i in (9, 10):
            put(sams, f"a_{i}")
    got += names(smb_audit.new_file_lines(str(log)))
    assert sorted(got) == sorted([f"a_{i}" for i in range(11)] + [f"r_{i}" for i in range(5)])
    assert len(got) == len(set(got))  # nothing twice
    assert old.stat().st_size > 0 and smb_audit._pos()["old_ino"] == old.stat().st_ino

    os.replace(log, old)  # set aside again: the earlier .old is gone, and so is what was left in it
    log.write_text(line("mkdirat", f"{ROOT}/b") + "\n")
    assert names(smb_audit.new_file_lines(str(log))) == ["b"]
    os.unlink(old)
    assert smb_audit.new_file_lines(str(log)) == [] and smb_audit._pos()["old_ino"] is None


# --- D: saves through temporary names ----------------------------------------------------------------


def test_saves_through_temporary_names_are_one_write_of_the_file_saved():
    """The trial's T8: Word, Mac TextEdit, a Mac app's safe save, LibreOffice and Excel."""
    assert recorded(trial("t8_saves.txt")) == [
        ("robin", "write", "~/Report.docx", "", ""),
        ("robin", "write", "~/Notes.txt", "", ""),
        ("robin", "write", "~/Draft.txt", "", ""),
        ("robin", "write", "~/Sheet.odt", "", ""),
        ("robin", "write", "~/Book.xlsx", "", ""),
    ]


@pytest.mark.parametrize(
    "name,hidden",
    [
        ("3A1F5C20", True),  # Excel's new copy
        ("9B8C7D6E.tmp", True),  # Excel's old copy
        ("lu1234abcd.tmp", True),  # LibreOffice
        ("Draft.txt.sb-1f2e3d4c-Ab12Cd", True),  # a Mac app's safe save
        ("~WRD0001.tmp", True),
        ("20261204", False),  # a person's own file named for a day
        ("12345678", False),
        ("deadbeef", False),
        ("ABCDEF12.txt", False),
        ("ABCDEF123", False),
        ("Report 2026.docx", False),
        ("lunch.tmp.txt", False),
    ],
)
def test_which_names_are_an_apps_temporary_ones(name, hidden):
    assert share_activity.noise(f"{ROOT}/{name}") is hidden


def test_a_move_through_a_temporary_name_is_a_write_of_the_target_folder_and_own_name_webdav_too():
    share_activity.put("kbabtest", ROOT, True, False, [])
    tmp = f"{ROOT}/.TemporaryItems/folders.501/TemporaryItems/(A Document Being Saved By TextEdit)/Notes.txt"
    assert share_activity.note("webdav", "move", tmp, "den", target=ROOT)
    assert share_activity.note(
        "webdav", "move", f"{ROOT}/lu12ab.tmp", "den", target=f"{ROOT}/Docs", detail="new name: Sheet.odt"
    )
    assert share_activity.note("webdav", "move", f"{ROOT}/Plan.txt", "den", target=f"{ROOT}/Docs")
    rows = [(r["action"], r["path"], r["target"], r["detail"]) for r in share_activity._queue]
    assert rows == [
        ("write", f"{ROOT}/Notes.txt", "", ""),
        ("write", f"{ROOT}/Docs/Sheet.odt", "", ""),
        ("move", f"{ROOT}/Plan.txt", f"{ROOT}/Docs", ""),
    ]


# --- E: only names the installed Samba knows -------------------------------------------------------


def test_recording_needs_a_samba_that_knows_every_operation_name(monkeypatch):
    monkeypatch.setattr(samba_host, "active", lambda: True)
    assert smb_audit.support() == (True, "")
    smb_audit._reset_for_tests()
    monkeypatch.setattr(smb_audit, "_host_version", lambda: "Version 4.13.17-Debian")
    assert smb_audit.support() == (False, "samba_old") and "4.14" in smb_audit.REASONS["samba_old"]
    smb_audit._reset_for_tests()
    monkeypatch.setattr(smb_audit, "_host_version", lambda: "")
    assert smb_audit.support() == (False, "samba_unknown")
    cov = share_activity_loop.coverage()["smb"]
    assert cov["ok"] is False and cov["code"] == "samba_unknown"


def test_the_version_is_asked_once_and_an_unknown_one_again_later(monkeypatch):
    asked, clock = [], [100.0]
    answer = [""]
    monkeypatch.setattr(smb_audit, "_host_version", lambda: asked.append(1) or answer[0])
    monkeypatch.setattr(smb_audit.time, "monotonic", lambda: clock[0])
    assert smb_audit.samba_version("host") is None and smb_audit.samba_version("host") is None
    assert len(asked) == 1
    clock[0] += smb_audit._VERSION_AGAIN + 1
    answer[0] = "Version 4.22.11-Debian"
    assert smb_audit.samba_version("host") == (4, 22, 11) and len(asked) == 2
    clock[0] += 10 * smb_audit._VERSION_AGAIN
    assert smb_audit.samba_version("host") == (4, 22, 11) and len(asked) == 2

    def broken():
        raise OSError("no smbd")

    monkeypatch.setattr(smb_audit, "_container_version", broken)
    assert smb_audit.samba_version("container") is None


def test_the_machines_smbd_is_asked_for_its_version(monkeypatch):
    ran = []
    monkeypatch.setattr(samba_host, "run", lambda cmd, timeout=20: ran.append(cmd) or (0, "Version 4.22.11-Debian", ""))
    assert ASK_SMBD() == "Version 4.22.11-Debian" and ran == [["smbd", "-V"]]
    monkeypatch.setattr(samba_host, "run", lambda cmd, timeout=20: (127, "", "smbd is not installed"))
    assert ASK_SMBD() == ""
    assert smb_audit._parse_version("Version 4.22.11-Debian") == (4, 22, 11)
    assert smb_audit._parse_version("4.23") == (4, 23) and smb_audit._parse_version("latest") is None


class FakeDocker:
    def __init__(self, replies):
        self.replies, self.urls = replies, []

    def __call__(self, **kw):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get(self, url):
        self.urls.append(url)
        name = url.split("/containers/", 1)[1].split("/", 1)[0]
        if isinstance(self.replies, Exception):
            raise self.replies
        status, body = self.replies.get(name, (404, {}))
        return httpx.Response(status, json=body)


@pytest.mark.parametrize(
    "replies,want",
    [
        ({"kiboto-samba": (200, {"Config": {"Image": "crazymax/samba:4.23.8"}})}, "4.23.8"),
        (
            {
                "kiboto-samba": (
                    200,
                    {"Config": {"Image": "x/samba:latest", "Labels": {"org.opencontainers.image.version": "4.21.4"}}},
                )
            },
            "4.21.4",
        ),
        (
            {"kiboto-samba": (200, {"Config": {"Image": "samba", "Env": ["PATH=/bin", "SAMBA_VERSION=4.19.0"]}})},
            "4.19.0",
        ),
        ({"kiboto-samba": (200, {"Config": {"Image": "registry:5000/samba"}})}, ""),
        (
            {legacy_names.OLD_SAMBA: (200, {"Config": {"Image": "crazymax/samba:4.18.2"}})},
            "4.18.2",
        ),  # a sidecar from before the rename
        ({}, ""),
        (httpx.ConnectError("no socket"), ""),
    ],
)
def test_the_samba_containers_version_comes_from_its_image(monkeypatch, replies, want):
    monkeypatch.setattr(httpx, "HTTPTransport", lambda uds: None)
    monkeypatch.setattr(httpx, "Client", FakeDocker(replies))
    assert ASK_CONTAINER() == want


def _engine(tmp_path, monkeypatch):
    monkeypatch.setattr(samba_engine, "SAMBA_CONF_FILE", str(tmp_path / "smb.conf"))
    monkeypatch.setattr(samba_engine, "validate_share", lambda s: None)
    monkeypatch.setattr(samba_engine, "access_lines", lambda share: [])
    monkeypatch.setattr(samba_engine, "_serves_files", lambda: False)
    made = samba_engine.SambaEngine.__new__(samba_engine.SambaEngine)
    made._shares = {"Docs": SambaShareConfig(name="Docs", path=str(tmp_path / "Docs"))}
    return made


def test_an_older_samba_never_gets_full_audit_so_the_share_still_opens(tmp_path, monkeypatch):
    engine = _engine(tmp_path, monkeypatch)
    monkeypatch.setattr(samba_host, "active", lambda: True)
    monkeypatch.setattr(samba_host, "global_lines", lambda d: [])
    share_activity.put("Docs", str(tmp_path / "Docs"), True, False, [])
    assert "full_audit:success = " in engine.generate_and_save_conf()
    smb_audit._reset_for_tests()
    monkeypatch.setattr(smb_audit, "_host_version", lambda: "Version 4.13.17-Debian")
    conf = samba_engine.conf_sections(engine.generate_and_save_conf())
    assert "full_audit" not in conf["Docs"] and "vfs objects = catia fruit streams_xattr recycle" in conf["Docs"]


# --- F: what the Recycle Bin keeps ---------------------------------------------------------------------


def test_a_folder_and_names_the_bin_leaves_out_are_deleted_for_good():
    """The trial's T4: keep.txt and sub/inner.txt went to the bin; the folder sub and scratch.tmp
    (recycle:exclude) were gone for good."""
    assert recorded(trial("t4_recycle_bin.txt")) == [
        ("robin", "delete", "~/keep.txt", "", "to the Recycle Bin"),
        ("robin", "delete", "~/sub/inner.txt", "", "to the Recycle Bin"),
        ("robin", "delete_permanent", "~/sub", "", ""),
        ("robin", "delete_permanent", "~/scratch.tmp", "", ""),
    ]


def test_which_deletes_the_bin_does_not_keep(monkeypatch):
    assert samba_engine.RECYCLE_LINES[5] == "   recycle:exclude = *.tmp,~$*,.~lock.*"
    assert samba_engine.RECYCLE_LINES[6] == "   recycle:exclude_dir = .RecycleBin"
    for path in (f"{ROOT}/A.TMP", f"{ROOT}/~$Book.xlsx", f"{ROOT}/.~lock.Sheet.odt#", f"{ROOT}/.RecycleBin/files/x"):
        assert smb_audit.bin_skips(path), path
    assert not smb_audit.bin_skips(f"{ROOT}/x.txt") and not smb_audit.bin_skips("/")
    # a folder seen in an earlier round is still known; the list of folders is kept short
    monkeypatch.setattr(smb_audit, "_FOLDERS_KEPT", 2)
    share_activity.put("kbabtest", ROOT, True, False, [])
    smb_audit.record(smb_audit.parse([line("create_file", f"0x81|dir|open|{ROOT}/{n}") for n in "abc"]), SHARES.get)
    assert list(smb_audit._folders) == [f"{ROOT}/b", f"{ROOT}/c"]
    smb_audit.record(smb_audit.parse([line("unlinkat", f"{ROOT}/c"), line("unlinkat", f"{ROOT}/a")]), SHARES.get)
    assert [(r["action"], r["path"]) for r in share_activity._queue] == [
        ("delete_permanent", f"{ROOT}/c"),
        ("delete", f"{ROOT}/a"),
    ]
    assert list(smb_audit._folders) == [f"{ROOT}/b"]
    ev = smb_audit.parse([line("create_file", "0x81|dir|open|sub")])[0]
    assert smb_audit.folder_in(ev, ROOT) == f"{ROOT}/sub" and smb_audit.folder_in(ev) == "sub"
