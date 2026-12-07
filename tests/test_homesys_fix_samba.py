"""A new place for smbd's accounts takes effect at once.

smbd opens its list of accounts (passdb) when it starts and a reload does not reopen it: after the
host door rewrote Kiboto's settings with a new private folder, every sign-in failed as an unknown user
(NT_STATUS_NO_SUCH_USER) until smbd was restarted by hand. Now the server starts again when, and only
when, the private folder its settings name changed."""

from __future__ import annotations

import os

import pytest

from backend import door
from backend.services import samba_host, samba_trusted


@pytest.fixture
def smbd(tmp_path, monkeypatch):
    """Kiboto's settings and root's copy in tmp_path; the copy written as samba_trusted writes it."""

    def write(src, dest=samba_trusted.TRUSTED_CONF, global_lines=None, **_kw):
        text = "[global]\n" + "".join(f"{line}\n" for line in global_lines or [])
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            f.write(text)
        return True

    ran: list[list[str]] = []
    state = {"running": True}

    def run(cmd, feed=None, timeout=20, **_kw):
        ran.append(list(cmd))
        if cmd[:3] == ["systemctl", "is-active", "--quiet"]:
            return (0 if state["running"] else 3), "", ""
        return 0, "", ""

    monkeypatch.setattr(samba_trusted, "write", write)
    monkeypatch.setattr(samba_host, "ensure_log_dir", lambda *a, **_kw: False)
    monkeypatch.setattr(samba_host, "ensure_accounts", lambda numbers, do, **_kw: None)
    etc = tmp_path / "etc" / "smb.conf"
    trusted = tmp_path / "etc" / "kiboto.conf"
    conf = tmp_path / "data" / "samba" / "smb.conf"
    return type(
        "Smbd", (), {"run": staticmethod(run), "ran": ran, "state": state, "etc": etc, "trusted": trusted, "conf": conf}
    )


def _restarts(ran: list[list[str]]) -> int:
    return sum(1 for c in ran if c == ["systemctl", "restart", "smbd"])


def test_a_new_private_folder_starts_the_running_server_again(smbd, caplog):
    smbd.trusted.parent.mkdir(parents=True)
    smbd.trusted.write_text("[global]\n   private dir = /var/lib/kiboto-samba/private\n", encoding="utf-8")
    samba_host.point_samba_here(str(smbd.conf), str(smbd.etc), door_ok=False, do=smbd.run)
    assert f"private dir = {smbd.conf.parent / 'private'}" in smbd.trusted.read_text(encoding="utf-8")
    assert _restarts(smbd.ran) == 1
    assert "keeps its accounts in" in caplog.text
    # written again with the same folder: nobody is disconnected
    samba_host.point_samba_here(str(smbd.conf), str(smbd.etc), door_ok=False, do=smbd.run)
    assert _restarts(smbd.ran) == 1


def test_a_stopped_server_and_a_first_copy_need_no_restart(smbd):
    smbd.state["running"] = False
    smbd.trusted.parent.mkdir(parents=True)
    smbd.trusted.write_text("[global]\n   private dir = /old/private\n", encoding="utf-8")
    samba_host.point_samba_here(str(smbd.conf), str(smbd.etc), door_ok=False, do=smbd.run)
    assert _restarts(smbd.ran) == 0  # it reads the new folder when it starts
    smbd.state["running"] = True
    smbd.trusted.unlink()  # the first copy: the caller's reload starts the server (samba_engine)
    samba_host.point_samba_here(str(smbd.conf), str(smbd.etc), door_ok=False, do=smbd.run)
    assert _restarts(smbd.ran) == 0


def test_a_reload_in_the_door_restarts_when_the_private_folder_changed(smbd, monkeypatch, tmp_path):
    from backend import config

    monkeypatch.setattr(samba_trusted, "TRUSTED_CONF", str(smbd.trusted))
    monkeypatch.setattr(samba_host, "_runner", lambda do: smbd.run)
    monkeypatch.setattr(door, "inside", lambda: True)
    monkeypatch.setattr(samba_host, "PRIVATE_DIR", str(tmp_path / "root-private"))
    (tmp_path / "root-private").mkdir()
    smbd.trusted.parent.mkdir(parents=True)
    old = os.path.join(config.DATA_DIR, "samba", "private")
    smbd.trusted.write_text(f"[global]\n   private dir = {old}\n", encoding="utf-8")
    assert samba_host.reload({"shares": ["media"]}, {}) is True
    assert _restarts(smbd.ran) == 1 and ["smbcontrol", "all", "reload-config"] not in smbd.ran
    # the same folder again: a reload, as before
    smbd.ran.clear()
    assert samba_host.reload({"shares": ["media"]}, {}) is True
    assert _restarts(smbd.ran) == 0 and ["smbcontrol", "all", "reload-config"] in smbd.ran


def test_the_private_folder_is_read_from_the_settings():
    assert samba_host._private_of("/nonexistent/kiboto.conf") == ""
