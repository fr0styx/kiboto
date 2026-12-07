"""Kiboto's Samba folder is the web user's, which saves smb.conf and shares.json there through a
temporary file beside each one; a folder root made is given back at the door's start. Samba's
private folder in it stays root's."""

from __future__ import annotations

import os

from backend.services import web_user

WEB = 999


def _owners(monkeypatch, uid_of):
    """Files look owned as `uid_of(path or fd)` says, and owner changes are recorded, not made."""
    real_stat, real_fstat = os.stat, os.fstat
    fds: dict[int, str] = {}
    real_open = os.open

    def opened(path, flags, *a, **k):
        fd = real_open(path, flags, *a, **k)
        fds[fd] = os.path.basename(str(path))
        return fd

    def owned(st, name):
        return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, uid_of(name), 0, st.st_size, 0, 0, 0))

    monkeypatch.setattr(os, "open", opened)
    monkeypatch.setattr(os, "stat", lambda p, *a, **k: owned(real_stat(p, *a, **k), os.path.basename(str(p))))
    monkeypatch.setattr(os, "fstat", lambda fd: owned(real_fstat(fd), fds.get(fd, "")))
    done = []
    monkeypatch.setattr(os, "fchown", lambda fd, u, g: done.append(("fchown", fds.get(fd), u, g)))
    monkeypatch.setattr(os, "fchmod", lambda fd, m: done.append(("fchmod", fds.get(fd), m)))
    monkeypatch.setattr(os, "chown", lambda p, u, g, **k: done.append(("chown", p, u, g)))
    monkeypatch.setattr(web_user, "_web_gid", lambda: WEB)
    monkeypatch.setattr(web_user, "_web_uid", lambda: WEB)
    return done


def _data(tmp_path):
    data = tmp_path / "data"
    (data / "samba" / "private").mkdir(parents=True)
    (data / "samba" / "smb.conf").write_text("[global]\n")
    (data / "samba" / "shares.json").write_text("[]")
    os.symlink("/etc/shadow", data / "samba" / "linked")  # a link is never opened
    os.link(data / "samba" / "shares.json", data / "samba" / "second-name")
    return data


def test_a_samba_folder_root_made_goes_to_the_web_user(tmp_path, monkeypatch):
    data = _data(tmp_path)
    (data / "samba").chmod(0o555)  # root's folder, not writable by its owner either
    done = _owners(monkeypatch, lambda name: 0 if name in ("samba", "smb.conf", "private") else WEB)
    said = web_user.keep_roots_own(str(data))
    (data / "samba").chmod(0o755)
    assert said[:2] == ["samba", "samba/smb.conf"]
    assert ("fchown", "samba", WEB, WEB) in done and ("fchmod", "samba", 0o755) in done
    assert ("fchown", "smb.conf", WEB, WEB) in done
    assert not [d for d in done if d[1] in ("linked", "second-name", "shares.json") and d[2] == WEB]
    assert not [d for d in done if d[1] == "private" and d[2] == WEB]  # the private folder stays root's


def test_the_web_users_own_samba_folder_is_left_alone(tmp_path, monkeypatch):
    data = _data(tmp_path)
    done = _owners(monkeypatch, lambda name: 0 if name == "private" else WEB)
    said = web_user.keep_roots_own(str(data))
    assert not [s for s in said if not s.startswith("samba/private")]
    assert not [d for d in done if d[2] == WEB]


def test_without_a_web_user_nothing_is_handed_over(tmp_path, monkeypatch):
    data = _data(tmp_path)
    done = _owners(monkeypatch, lambda name: 0)
    monkeypatch.setattr(web_user, "_web_uid", lambda: None)
    web_user.keep_roots_own(str(data))
    assert not [d for d in done if d[2] == WEB]


def test_a_link_in_place_of_the_samba_folder_is_not_followed(tmp_path, monkeypatch):
    data, elsewhere = tmp_path / "data", tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "smb.conf").write_text("x")
    data.mkdir()
    os.symlink(elsewhere, data / "samba")
    done = _owners(monkeypatch, lambda name: 0)
    assert web_user.keep_roots_own(str(data)) == [] and done == []


def test_a_refused_change_is_said_and_the_rest_goes_on(tmp_path, monkeypatch):
    data = _data(tmp_path)
    _owners(monkeypatch, lambda name: 0)

    def refused(fd, u, g):
        raise PermissionError("not root")

    monkeypatch.setattr(os, "fchown", refused)
    assert web_user.keep_roots_own(str(data)) == []


def test_the_web_users_number_comes_from_the_machines_list(monkeypatch):
    import pwd

    monkeypatch.setattr(pwd, "getpwnam", lambda name: type("U", (), {"pw_uid": 4242})())
    assert web_user._web_uid() == 4242

    def missing(name):
        raise KeyError(name)

    monkeypatch.setattr(pwd, "getpwnam", missing)
    assert web_user._web_uid() is None
