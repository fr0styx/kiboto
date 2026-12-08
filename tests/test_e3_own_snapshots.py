"""E3: each person browses and restores their own private folder's snapshots without the backup
scope; anyone else's snapshot, or a share's, is refused, and the File Explorer is told when a
folder is the person's own."""

from types import SimpleNamespace

import pytest

from backend import places
from backend.services import homes_versions as hv
from backend.services import snapshot_service as snaps


@pytest.fixture
def homes(tmp_path, monkeypatch):
    root = tmp_path / "homes"
    (root / "alice").mkdir(parents=True)
    (root / "bob").mkdir()
    monkeypatch.setattr(places, "recorded", lambda kind: str(root) if kind == "homes" else "")
    monkeypatch.setattr("backend.services.user_spaces.home_of", lambda name: str(root / name.lower()))
    return root


ALICE = SimpleNamespace(username="Alice")
BOB = SimpleNamespace(username="bob")


class Pal:
    def list_snapshots(self, pool_id):
        return [
            {"name": "homes.alice@auto-20261130-0100", "created_at": 1764464400},
            {"name": "homes.alice@auto-20261201-0100", "created_at": 1764550800},
            {"name": "homes.bob@auto-20261201-0100", "created_at": 1764550800},
            {"name": "Media@auto-20261201-0100", "created_at": 1764550800},
        ]


def test_each_person_lists_only_their_own(homes, monkeypatch):
    monkeypatch.setattr(snaps, "_pool_of", lambda name, pal: "tank")
    out = snaps.own_snapshots(ALICE, Pal())
    assert out["folder"] == "alice" and out["path"] == str(homes / "alice")  # Start opens Files there (D4)
    assert [s["name"] for s in out["snapshots"]] == ["homes.alice@auto-20261201-0100", "homes.alice@auto-20261130-0100"]
    assert [s["name"] for s in snaps.own_snapshots(BOB, Pal())["snapshots"]] == ["homes.bob@auto-20261201-0100"]


@pytest.mark.parametrize(
    "name", ["homes.bob@auto-20261201-0100", "Media@auto-20261201-0100", "homes.alice", "homes.alicex@auto-1"]
)
def test_anything_else_is_refused(homes, name):
    with pytest.raises(PermissionError):
        snaps.is_own(name, ALICE)


def test_their_own_is_allowed(homes):
    snaps.is_own("homes.alice@auto-20261201-0100", ALICE)


def test_no_private_folder_lists_nothing(homes, monkeypatch):
    monkeypatch.setattr("backend.services.user_spaces.home_of", lambda name: "/elsewhere/" + name)
    assert snaps.own_share(ALICE) == "" and snaps.own_snapshots(ALICE, Pal()) == {
        "folder": "",
        "path": "",
        "snapshots": [],
    }
    with pytest.raises(PermissionError):
        snaps.is_own("homes.alice@auto-20261201-0100", ALICE)


def test_the_file_explorer_is_told_at_the_top_of_their_own_folder(homes):
    from backend.api.files.browse import own_folder

    assert own_folder(ALICE, str(homes / "alice")) is True
    assert own_folder(ALICE, str(homes / "alice" / "Photos")) is False
    assert own_folder(ALICE, str(homes / "bob")) is False


def test_the_routes_refuse_someone_elses(homes, monkeypatch, client, auth_headers):
    monkeypatch.setattr("backend.services.user_spaces.home_of", lambda name: str(homes / "alice"))
    monkeypatch.setattr(snaps, "browse", lambda *a, **k: {"entries": []})
    monkeypatch.setattr(snaps, "restore", lambda *a, **k: {"restored": "x"})
    monkeypatch.setattr(snaps, "may_restore_into", lambda *a, **k: None)
    url = "/api/snapshots/mine/{}/browse"
    assert client.get(url.format("homes.bob@auto-20261201-0100"), headers=auth_headers).status_code == 403
    assert client.get(url.format("homes.alice@auto-20261201-0100"), headers=auth_headers).status_code == 200
    r = client.post(
        "/api/snapshots/mine/homes.bob@auto-20261201-0100/restore", json={"path": "a.txt"}, headers=auth_headers
    )
    assert r.status_code == 403
    r = client.post(
        "/api/snapshots/mine/homes.alice@auto-20261201-0100/restore", json={"path": "a.txt"}, headers=auth_headers
    )
    assert r.status_code == 200


# --- Windows' Previous Versions of each person's own folder ------------------------------------
class PoolPal:
    def snapshot_pool_of(self, share):
        return "tank"

    def get_pool_path(self, pool_id):
        return "/mnt/tank" if pool_id == "tank" else ""


def test_btrfs_names_the_person_in_the_format(homes, monkeypatch):
    monkeypatch.setattr(hv, "own_unit", lambda path: True)
    monkeypatch.setattr("backend.hardware.pal.generic_linux.zfs_dataset_at", lambda path: "")
    home, snapdir, fmt = hv.homes_shadow("alice", PoolPal())
    assert home == str(homes / "alice") and snapdir == "/mnt/tank/@snapshots"
    assert fmt == "homes.alice@auto-%Y%m%d-%H%M"


def test_zfs_reads_the_folders_own_snapshots(homes, monkeypatch):
    monkeypatch.setattr(hv, "own_unit", lambda path: True)
    monkeypatch.setattr("backend.hardware.pal.generic_linux.zfs_dataset_at", lambda path: "tank/homes/alice")
    home, snapdir, fmt = hv.homes_shadow("alice", PoolPal())
    assert snapdir == str(homes / "alice" / ".zfs" / "snapshot") and fmt == "homes.alice-auto-%Y%m%d-%H%M"


def test_no_section_for_a_plain_folder_or_an_odd_name(homes, monkeypatch):
    monkeypatch.setattr(hv, "own_unit", lambda path: False)
    assert hv.homes_shadow("alice", PoolPal()) is None
    monkeypatch.setattr(hv, "own_unit", lambda path: True)
    assert hv.homes_shadow("al ice", PoolPal()) is None


def test_each_person_gets_a_section_naming_only_their_snapshots(monkeypatch):
    from backend.services import samba_engine

    monkeypatch.setattr(hv, "homes_with_own_unit", lambda: ["alice", "bob", "media", "stranger"])
    monkeypatch.setattr(
        hv,
        "homes_shadow",
        lambda p: (f"/h/{p}", "/mnt/tank/@snapshots", f"homes.{p}@auto-%Y%m%d-%H%M"),
    )
    text = "\n".join(samba_engine._own_versions_sections({"alice", "bob", "media"}, {"Media"}, frozen=False))
    assert "[alice]" in text and "[bob]" in text
    assert "[media]" not in text  # a share of that name keeps it
    assert "[stranger]" not in text  # not one of the people
    alice = text.split("[bob]")[0]
    assert "valid users = alice" in alice and "shadow:format = homes.alice@auto-%Y%m%d-%H%M" in alice
    assert "homes.bob" not in alice and "shadow_copy2" in alice and "read only = no" in alice
    frozen = "\n".join(samba_engine._own_versions_sections({"alice"}, set(), frozen=True))
    assert "read only = yes" in frozen


def test_the_listing_carries_the_flag(homes, monkeypatch):
    from backend.api.files import browse

    monkeypatch.setattr(browse, "whole_folder", lambda real: None)
    monkeypatch.setattr("backend.api.files.labels.gone_from", lambda *a: 0)
    assert browse._listing(ALICE, str(homes / "alice"), [], set())["own_folder"] is True
    assert "own_folder" not in browse._listing(ALICE, str(homes / "bob"), [], set())


def test_the_routes_say_when_the_snapshot_is_gone(homes, monkeypatch, client, auth_headers):
    monkeypatch.setattr("backend.services.user_spaces.home_of", lambda name: str(homes / "alice"))

    def gone(*a, **k):
        raise FileNotFoundError("No such snapshot.")

    monkeypatch.setattr(snaps, "browse", gone)
    monkeypatch.setattr(snaps, "may_restore_into", lambda *a, **k: None)
    monkeypatch.setattr(snaps, "restore", gone)
    name = "homes.alice@auto-20261201-0100"
    assert client.get(f"/api/snapshots/mine/{name}/browse", headers=auth_headers).status_code == 404
    r = client.post(f"/api/snapshots/mine/{name}/restore", json={"path": "a.txt"}, headers=auth_headers)
    assert r.status_code == 404
    monkeypatch.setattr(snaps, "own_snapshots", lambda p: {"folder": "alice", "snapshots": []})
    assert client.get("/api/snapshots/mine", headers=auth_headers).json() == {"folder": "alice", "snapshots": []}


def test_a_folder_that_cant_be_read_gets_no_section(monkeypatch):
    from backend.services import samba_engine

    def broken():
        raise OSError("homes not there")

    monkeypatch.setattr(hv, "homes_with_own_unit", broken)
    assert samba_engine._own_versions_sections({"alice"}, set(), False) == []
    monkeypatch.setattr(hv, "homes_with_own_unit", lambda: ["alice", "bob", "bad[name]"])

    def shadow(person):
        if person == "alice":
            raise RuntimeError("pool gone")
        return None

    monkeypatch.setattr(hv, "homes_shadow", shadow)
    assert samba_engine._own_versions_sections({"alice", "bob", "bad[name]"}, set(), False) == []


def test_the_btrfs_section_needs_its_pool(homes, monkeypatch):
    class NoPool:
        def snapshot_pool_of(self, share):
            return ""

        def list_pools(self):
            return []

        def get_pool_path(self, pool_id):
            return ""

    monkeypatch.setattr(hv, "own_unit", lambda path: True)

    def no_zfs(path):
        raise OSError("no zfs here")

    monkeypatch.setattr("backend.hardware.pal.generic_linux.zfs_dataset_at", no_zfs)
    assert hv.homes_shadow("alice", NoPool()) is None
