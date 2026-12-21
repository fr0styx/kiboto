"""t3fix-1: fixes from the test-VM trial of 21 Dec. Files says a locked encrypted folder is locked
(not an empty folder with Upload); a PUT of share access without If-Match changes only the folders
it names; a machine whose extra adapter fell back to the private network says so when it starts.
The other fixes are tested beside their features (encrypted people, LXC, Subsonic, Headscale)."""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

from backend.api.files import browse
from backend.services import folder_zfs, folder_zfs_state, listing_cache, share_access


@pytest.fixture(autouse=True)
def _fresh_cache():
    listing_cache.clear()
    yield
    listing_cache.clear()


# --- Files: a locked encrypted shared folder ---------------------------------------------------------
@pytest.fixture
def locked_zfs(tmp_path, monkeypatch):
    """An encrypted ZFS shared folder whose dataset is not mounted (locked): its empty mount point."""
    top = tmp_path / "tank"
    place = top / "Vault"
    place.mkdir(parents=True)
    (top / "Plain").mkdir()
    monkeypatch.setattr(folder_zfs_state, "RECORD_FILE", str(tmp_path / "encrypted_shares_zfs.json"))
    folder_zfs_state.save({str(place): {"pool": "tank", "name": "Vault", "dataset": "tank/Vault", "people": None}})
    mounts = tmp_path / "mountinfo"
    mounts.write_text("")
    monkeypatch.setattr(folder_zfs, "MOUNTINFO", str(mounts))
    return {"top": top, "place": place, "mounts": mounts}


def _browse(client, headers, root, path):
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]):
        res = client.get(f"/api/browse?path={path}", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def test_a_locked_encrypted_folder_is_locked_and_not_writable(client, auth_headers, locked_zfs):
    listing = _browse(client, auth_headers, locked_zfs["top"], locked_zfs["place"])
    assert [e["name"] for e in listing["dirs"] if e["name"] != ".."] == []
    assert listing["locked"] is True and listing["can_write"] is False
    plain = _browse(client, auth_headers, locked_zfs["top"], locked_zfs["top"] / "Plain")
    assert plain["can_write"] is True and "locked" not in plain  # every other folder as before


def test_an_open_encrypted_folder_is_an_ordinary_folder(client, auth_headers, locked_zfs):
    place = os.path.normpath(str(locked_zfs["place"]))
    locked_zfs["mounts"].write_text(f"36 35 0:50 / {place} rw - zfs tank/Vault rw\n")
    listing = _browse(client, auth_headers, locked_zfs["top"], locked_zfs["place"])
    assert listing["can_write"] is True and "locked" not in listing


# --- share access: a body without If-Match ------------------------------------------------------------
def test_share_access_without_if_match_changes_only_the_named_folders(client, auth_headers):
    share_access.save_config({"shares": {"Media": {"users": {"sam": "write"}}, "Docs": {"users": {"den": "read"}}}})
    res = client.put(
        "/api/storage/share-access", json={"shares": {"Media": {"users": {"sam": "read"}}}}, headers=auth_headers
    )
    assert res.status_code == 200, res.text
    saved = share_access.load_config()["shares"]
    assert saved["Media"]["users"] == {"sam": "read"}
    assert saved["Docs"]["users"] == {"den": "read"}  # was wiped: the body replaced every folder's access
    # with If-Match: the same, and a stale revision is refused
    rev = client.get("/api/storage/share-access", headers=auth_headers).json()["revision"]
    body = {"shares": {"Docs": {"users": {"den": "write"}}}}
    stale = client.put("/api/storage/share-access", json=body, headers={**auth_headers, "If-Match": '"old"'})
    assert stale.status_code == 412
    res = client.put("/api/storage/share-access", json=body, headers={**auth_headers, "If-Match": rev})
    assert res.status_code == 200 and share_access.load_config()["shares"]["Media"]["users"] == {"sam": "read"}
    assert share_access.load_config()["shares"]["Docs"]["users"] == {"den": "write"}


# --- VMs: an extra adapter that fell back ---------------------------------------------------------------
def test_a_start_says_which_adapters_fell_back_to_the_private_network():
    from backend.api.vms import start_warnings

    assert start_warnings({"name": "lab", "more_nics_fell_back": []}) == []
    (said,) = start_warnings({"name": "lab", "more_nics_fell_back": [3, 1, True, "2"]})
    assert said["text_key"] == "vmx.start_nics_fell_back"
    assert said["params"] == {"name": "lab", "adapters": "2, 4"}  # numbered as the adapters' list shows them
    assert said["text"].endswith("bridge or VLAN is there: 2, 4.")


def test_the_warning_words_are_in_every_language():
    import re

    for lang in ("en", "de", "es", "fr", "zh"):
        with open(os.path.join("frontend", "src", "locales", f"{lang}.js"), encoding="utf-8") as f:
            text = f.read()
        for key in ("vmx.start_nics_fell_back", "fmstate.locked"):
            m = re.search(rf'"{re.escape(key)}": "([^"]+)"', text)
            assert m, (lang, key)
            if key.startswith("vmx."):
                assert "{name}" in m.group(1) and "{adapters}" in m.group(1)
