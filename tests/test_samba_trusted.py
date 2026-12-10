"""The file server (smbd, root) reads root's checked copy of Kiboto's Samba settings, never the file
the web process writes (services/samba_trusted.py): a line there must not hand the web process root."""

import os

import pytest

from backend.services import samba_host, samba_trusted


def _inside(path):
    if not path.startswith("/mnt/tank/"):
        raise ValueError(path)
    return path


def _build(text):
    return samba_trusted.build(text, _inside, "/mnt/tank/homes", ["   passdb backend = tdbsam"])


EVIL = """[global]
   workgroup = WORKGROUP
   root preexec = /bin/sh -c id
   include = /var/lib/kiboto/more.conf
   private dir = /tmp/x
[Evil]
   path = /
   force user = root
   comment = gone
[Sneaky]
   path = /mnt/tank/media
   force user = root
   force group = root
   valid users = @root
   vfs objects = catia acl_xattr
   recycle:repository = ../../etc
   magic script = x.sh
   comment = a \\
   preexec = touch /x
[printers]
   printable = yes
"""


def test_root_running_lines_never_reach_smbd():
    out, dropped = _build(EVIL)
    for bad in (
        "preexec",
        "include",
        "/tmp/x",
        "force user = root",
        "force group = root",
        "@root",
        "acl_xattr",
        "../../etc",
        "magic script",
        "printers",
        "[Evil]",
    ):
        assert bad not in out, bad
    assert "   invalid users = kibadmin kiboto root @sudo" in out and "   passdb backend = tdbsam" in out
    assert "[Sneaky]\n   path = /mnt/tank/media" in out
    assert any("[Evil]" in line for line in dropped) and "root preexec = /bin/sh -c id" in dropped


def test_what_kiboto_writes_is_kept():
    text = """[global]
   workgroup = WORKGROUP
   map to guest = Never
   vfs objects = catia fruit streams_xattr
   hosts deny = 192.0.2.7 2001:db8::1
[homes]
   path = /mnt/tank/homes/%S
   valid users = %S
   create mask = 0660
[Media]
   path = /mnt/tank/media
   browseable = yes
   force user = nobody
   valid users = anna ben
   read list = ben
   vfs objects = catia fruit streams_xattr shadow_copy2 recycle
   shadow:snapdir = .zfs/snapshot
   shadow:basedir = /mnt/tank/media
   recycle:repository = .RecycleBin/files
   recycle:directory_mode = 0770
   fruit:time machine max size = 500G
"""
    out, dropped = _build(text)
    assert dropped == []
    for line in text.splitlines()[1:]:
        if not line.startswith("["):
            assert line in out, line


def test_samba_substitutions_only_where_kiboto_writes_them():
    out, dropped = _build("[homes]\n   path = /etc/%S\n[A]\n   path = /mnt/tank/a\n   comment = %S\n")
    assert "[homes]" not in out and "comment" not in out


def test_written_for_root_never_through_a_link(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.fsutil.in_storage", lambda p: p if p.startswith("/mnt/tank/") else None)
    src = tmp_path / "smb.conf"
    src.write_text("[A]\n   path = /mnt/tank/a\n   root preexec = id\n")
    dest = tmp_path / "etc" / "kiboto.conf"
    assert samba_trusted.write(str(src), str(dest), ["   passdb backend = tdbsam"]) is True
    assert "preexec" not in dest.read_text() and os.stat(dest).st_mode & 0o777 == 0o644
    assert samba_trusted.write(str(src), str(dest), ["   passdb backend = tdbsam"]) is False  # the same
    link = tmp_path / "link.conf"
    link.symlink_to(src)
    with pytest.raises(ValueError):
        samba_trusted.write(str(link), str(dest))
    os.mkfifo(tmp_path / "pipe.conf")  # a pipe would hold root's thread for good
    with pytest.raises(ValueError):
        samba_trusted.write(str(tmp_path / "pipe.conf"), str(dest))
    assert samba_trusted._read(str(tmp_path / "none")) == ""


def test_too_large_a_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(samba_trusted, "MAX_BYTES", 10)
    (tmp_path / "big").write_text("x" * 11)
    with pytest.raises(ValueError):
        samba_trusted._read(str(tmp_path / "big"))


def test_smb_conf_includes_roots_copy_not_the_web_file(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(samba_trusted, "write", lambda src, dest, lines=None: seen.append((src, dest)))
    etc = tmp_path / "samba" / "smb.conf"
    assert samba_host.point_samba_here("/var/lib/kiboto/samba/smb.conf", str(etc), door_ok=False) is True
    assert f"include = {tmp_path / 'samba' / 'kiboto.conf'}" in etc.read_text()
    assert "/var/lib/kiboto" not in etc.read_text()
    assert seen == [("/var/lib/kiboto/samba/smb.conf", str(tmp_path / "samba" / "kiboto.conf"))]


def test_people_and_groups_smbd_may_act_as(monkeypatch):
    uids = {"nobody": 65534, "anna": 20001, "root": 0, "daemon": 1, "kibadmin": 1000, "ben": 1001, "kiboto": 20002}
    monkeypatch.setattr(samba_trusted, "_uid", uids.get)
    monkeypatch.setattr(samba_trusted, "_gid", {"users": 100, "root": 0, "docker": 1001, "anna": 1001}.get)
    assert samba_trusted._person_or_file_server("nobody") and samba_trusted._person_or_file_server("anna")
    assert not samba_trusted._person_or_file_server("root") and not samba_trusted._person_or_file_server("daemon")
    for system in ("kibadmin", "ben", "kiboto"):  # the sudo account, a number below Kiboto's, the web user
        assert not samba_trusted._person_or_file_server(system), system
    assert samba_trusted._people_group("users") and samba_trusted._people_group("anna")
    assert not samba_trusted._people_group("root") and not samba_trusted._people_group("docker")


def test_inside_storage_refuses_what_fsutil_refuses(monkeypatch):
    monkeypatch.setattr("backend.fsutil.in_storage", lambda p: None)
    with pytest.raises(ValueError):
        samba_trusted._inside_storage("/etc")


def test_folders_are_written_as_the_real_path_the_check_found():
    def inside(path):
        if not path.startswith("/mnt/tank/"):
            raise ValueError(path)
        return path.replace("/mnt/tank/via/", "/mnt/tank/real/")

    text = "[A]\n   path = /mnt/tank/via/a\n   shadow:basedir = /mnt/tank/via/a\n   shadow:snapdir = .zfs/snapshot\n"
    out, dropped = samba_trusted.build(text, inside, "/mnt/tank/homes", [])
    assert dropped == [] and "via" not in out
    assert "   path = /mnt/tank/real/a" in out and "   shadow:snapdir = .zfs/snapshot" in out
