"""Guard files start on for a new install only, and reach shares made later on drives known to be awake."""

import json

import pytest

from backend import config
from backend.services import ransomware_guard as rg


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "USERS_DB_PATH", str(tmp_path / "users.db"))
    monkeypatch.setattr(rg.owned, "like_folder", lambda path: False)
    return tmp_path


def test_a_new_install_starts_with_guard_files_on_and_writes_it_down(data):
    (data / "initial-admin-password").write_text("code\n")
    g = rg.RansomwareGuard(state_file=str(data / "guard.json"))
    assert g.status()["canaries"] is True
    assert json.loads((data / "guard.json").read_text())["canaries"] is True


def test_an_install_in_use_keeps_them_off(data):
    (data / "users.db").write_bytes(b"")
    g = rg.RansomwareGuard(state_file=str(data / "guard.json"))
    assert g.status()["canaries"] is False
    assert json.loads((data / "guard.json").read_text())["canaries"] is False


def test_a_saved_choice_is_kept(data):
    (data / "initial-admin-password").write_text("code\n")
    (data / "guard.json").write_text(json.dumps({"canaries": False}))
    assert rg.RansomwareGuard(state_file=str(data / "guard.json")).status()["canaries"] is False


def _guard(data, monkeypatch, shares, awake):
    from backend import places

    # the hourly pass reads the homes folder too: an empty one of the test's, never the machine's
    (data / "no-homes").mkdir(exist_ok=True)
    monkeypatch.setattr(places, "homes_root", lambda: str(data / "no-homes"))
    (data / "initial-admin-password").write_text("code\n")
    g = rg.RansomwareGuard(state_file=str(data / "guard.json"))
    monkeypatch.setattr(rg.RansomwareGuard, "_share_roots", staticmethod(lambda: [str(s) for s in shares]))
    monkeypatch.setattr(rg.RansomwareGuard, "_known_awake", staticmethod(lambda p: p in {str(a) for a in awake}))
    monkeypatch.setattr(g, "_canary_bytes", lambda: b"guard")
    return g


def test_shares_on_awake_drives_get_a_guard_file_and_sleeping_ones_are_left_alone(data, monkeypatch):
    photos, media = data / "Photos", data / "Media"
    photos.mkdir()
    media.mkdir()
    g = _guard(data, monkeypatch, [photos, media], awake=[photos])
    assert g.place_missing() == 1
    assert (photos / rg.CANARY_NAME).read_bytes() == b"guard"
    assert not (media / rg.CANARY_NAME).exists()
    # Media's drive wakes up later: its file joins, Photos' stays as it was
    monkeypatch.setattr(rg.RansomwareGuard, "_known_awake", staticmethod(lambda p: True))
    assert g.place_missing() == 1
    assert set(g.state["canary_files"]) == {str(photos / rg.CANARY_NAME), str(media / rg.CANARY_NAME)}
    assert g.place_missing() == 0


def test_nothing_is_placed_while_off_or_frozen(data, monkeypatch):
    share = data / "Docs"
    share.mkdir()
    g = _guard(data, monkeypatch, [share], awake=[share])
    g.state["canaries"] = False
    assert g.place_missing() == 0
    g.state.update(canaries=True, frozen=True)
    assert g.place_missing() == 0
    assert not (share / rg.CANARY_NAME).exists()


def test_an_unknown_drive_counts_as_not_known_awake(monkeypatch):
    from backend.services import rag_standby

    monkeypatch.setattr(rag_standby, "resolve_path_backing_dev", lambda p: rag_standby.UNKNOWN_BACKING_DEV)
    assert rg.RansomwareGuard._known_awake("/mnt/x") is False
    monkeypatch.setattr(rag_standby, "resolve_path_backing_dev", lambda p: "sdb")
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda dev: True)
    assert rg.RansomwareGuard._known_awake("/mnt/x") is False
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda dev: False)
    assert rg.RansomwareGuard._known_awake("/mnt/x") is True


def test_the_watch_loop_places_missing_files_when_it_starts(data, monkeypatch):
    g = _guard(data, monkeypatch, [], awake=[])
    calls = []
    monkeypatch.setattr(g, "place_missing", lambda: calls.append(1) or 0)
    monkeypatch.setattr(g, "check_canaries", lambda: False)

    def stop(_s):
        raise SystemExit

    with pytest.raises(SystemExit):
        g.run_forever(sleep=stop)
    assert calls == [1]


def test_share_folders_come_from_kibotos_share_list(monkeypatch):
    from types import SimpleNamespace

    from backend.services import samba_engine

    shares = [SimpleNamespace(path="/mnt/storage/tank/Photos/"), SimpleNamespace(path="")]
    monkeypatch.setattr(samba_engine, "get_samba_engine", lambda: SimpleNamespace(list_shares=lambda: shares))
    assert rg.RansomwareGuard._share_roots() == ["/mnt/storage/tank/Photos"]

    def broken():
        raise OSError("no config")

    monkeypatch.setattr(samba_engine, "get_samba_engine", broken)
    assert rg.RansomwareGuard._share_roots() == []


def test_a_drive_that_cannot_be_looked_up_is_not_written_to(monkeypatch):
    from backend.services import rag_standby

    def broken(_p):
        raise OSError("lsblk failed")

    monkeypatch.setattr(rag_standby, "resolve_path_backing_dev", broken)
    assert rg.RansomwareGuard._known_awake("/mnt/x") is False


def test_a_share_folder_that_is_gone_gets_no_guard_file(data, monkeypatch):
    g = _guard(data, monkeypatch, [data / "gone"], awake=[data / "gone"])
    assert g.place_missing() == 0
    assert g.state["canary_files"] == {}


def test_an_unreadable_data_folder_counts_as_in_use(monkeypatch):
    def broken():
        raise OSError("unreadable")

    monkeypatch.setattr(config, "initial_password_file", broken)
    assert rg._fresh_install() is False


def test_a_failure_while_placing_does_not_stop_the_watch_loop(data, monkeypatch):
    g = _guard(data, monkeypatch, [], awake=[])

    def broken():
        raise OSError("share list unreadable")

    monkeypatch.setattr(g, "place_missing", broken)
    checked = []
    monkeypatch.setattr(g, "check_canaries", lambda: checked.append(1) or False)

    def stop(_s):
        raise SystemExit

    with pytest.raises(SystemExit):
        g.run_forever(sleep=stop)
    assert checked == [1]


def test_a_guard_file_whose_folder_went_away_is_forgotten_not_an_attack(data, monkeypatch):
    """B3-6: an ejected or locked pool, or a person's folder put away, froze every share."""
    import shutil

    photos, media = data / "Photos", data / "Media"
    photos.mkdir()
    media.mkdir()
    g = _guard(data, monkeypatch, [photos, media], awake=[photos, media])
    monkeypatch.setattr(rg.RansomwareGuard, "_on_sleeping_disk", staticmethod(lambda p: False))
    reacted = []
    monkeypatch.setattr(g, "_react", lambda reason, source: reacted.append(reason))
    assert g.place_missing() == 2
    shutil.rmtree(media)  # its pool went away
    assert g.check_canaries() is False and reacted == []
    assert set(g.state["canary_files"]) == {str(photos / rg.CANARY_NAME)}
    assert set(json.loads((data / "guard.json").read_text())["canary_files"]) == {str(photos / rg.CANARY_NAME)}
    (photos / rg.CANARY_NAME).unlink()  # the folder is there and its file is not: that is one
    assert g.check_canaries() is True and reacted == ["a guard file was changed or deleted"]


def test_private_folders_get_a_guard_file_in_the_hourly_pass_where_homes_is_awake(data, monkeypatch):
    """B3-11: they got one only when the Security settings were saved."""
    from backend import places

    homes = data / "homes"
    (homes / "ana").mkdir(parents=True)
    (homes / ".hidden").mkdir()
    g = _guard(data, monkeypatch, [], awake=[])
    monkeypatch.setattr(places, "homes_root", lambda: str(homes))
    assert g.place_missing() == 0  # the homes folder's drive is not known to be awake: not read
    monkeypatch.setattr(rg.RansomwareGuard, "_known_awake", staticmethod(lambda p: True))
    assert g.place_missing() == 1
    assert (homes / "ana" / rg.CANARY_NAME).exists() and not (homes / ".hidden" / rg.CANARY_NAME).exists()
