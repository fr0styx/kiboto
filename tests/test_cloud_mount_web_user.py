"""On Kiboto OS a cloud drive's rclone runs as Kiboto's web user, never root: its settings file is
the web user's own, so a local remote of / or an ssh command gets that user's rights only."""

import os

from backend.services import rclone_engine as re_


def test_the_mount_unit_runs_as_the_web_user(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(re_, "web_user_ids", lambda: (os.getuid(), os.getgid()))
    monkeypatch.setattr(re_, "allow_other_users", lambda: calls.append("fuse.conf"))

    class Done:
        returncode = 0
        stderr = ""

    monkeypatch.setattr(re_, "run_bounded", lambda cmd, **k: calls.append(cmd) or Done())
    mount = tmp_path / "remotes" / "photos"
    mount.mkdir(parents=True)
    eng = re_.RcloneEngine.__new__(re_.RcloneEngine)
    eng.cache_dir = str(tmp_path / "cache")
    eng._active_mounts = {}
    eng._check_is_mounted = lambda *a: True
    cmd = [
        "rclone",
        "mount",
        "photos:",
        str(mount),
        "--cache-dir",
        eng.cache_dir,
        "--log-file",
        os.path.join(eng.cache_dir, "rclone_mount_photos.log"),
    ]
    eng._mount_as_unit("photos", cmd, str(mount), cmd[-1])
    run = [c for c in calls if isinstance(c, list) and c[0] == "systemd-run"][0]
    assert f"User={os.getuid()}" in run and f"Group={os.getgid()}" in run and "fuse.conf" in calls
    assert run[run.index("--cache-dir") + 1] == os.path.join(eng.cache_dir, "web")
    assert run[run.index("--log-file") + 1] == os.path.join(eng.cache_dir, "web", "rclone_mount_photos.log")


def test_a_link_is_never_handed_over(tmp_path):
    target = tmp_path / "etc"
    target.mkdir()
    link = tmp_path / "photos"
    link.symlink_to(target)
    try:
        re_.as_web_user(["rclone"], str(link), str(tmp_path), (12345, 12345))
    except RuntimeError:
        pass
    else:
        raise AssertionError("a link was handed to the web user")


def test_fuse_conf_gets_user_allow_other_once(tmp_path):
    conf = tmp_path / "fuse.conf"
    conf.write_text("#mount_max = 1000")
    re_.allow_other_users(str(conf))
    re_.allow_other_users(str(conf))
    assert conf.read_text() == "#mount_max = 1000\nuser_allow_other\n"
    re_.allow_other_users(str(tmp_path / "new.conf"))
    assert (tmp_path / "new.conf").read_text() == "user_allow_other\n"


def test_only_on_a_machine_set_up_for_kiboto(monkeypatch):
    from backend import runtime

    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert re_.web_user_ids() is None
