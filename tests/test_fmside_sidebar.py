"""fmside-1: Files' sidebar in sections. Which sections a person folded and which folders of the folder tree
they opened are kept with their account: System starts folded, nothing starts opened, only the sections the
sidebar has are kept, and an opened folder is kept only as a full path."""

from backend.api.auth import FilesView


def test_system_starts_folded_and_no_folder_opened():
    view = FilesView()
    assert view.side_folded == ["system"]
    assert view.tree_open == []


def test_the_folded_sections_and_opened_folders_are_kept_with_the_account(client, auth_headers):
    files = {"side_folded": ["views", "cloud", "views"], "tree_open": ["/mnt/user/Media/", "/mnt/fast", "/mnt/fast"]}
    res = client.put("/api/auth/me/preferences", json={"files": files}, headers=auth_headers)
    assert res.status_code == 200, res.text
    kept = res.json()["preferences"]["files"]
    assert kept["side_folded"] == ["views", "cloud"]  # once each; System opened by leaving it out
    assert kept["tree_open"] == ["/mnt/user/Media", "/mnt/fast"]
    older = client.put("/api/auth/me/preferences", json={"files": {"view": "icon"}}, headers=auth_headers)
    assert older.json()["preferences"]["files"]["side_folded"] == ["system"]  # an older page: as it starts


def test_only_the_sidebars_sections_and_full_paths_are_kept(client, auth_headers):
    put = lambda files: client.put("/api/auth/me/preferences", json={"files": files}, headers=auth_headers)  # noqa: E731
    assert put({"side_folded": ["trash"]}).status_code == 422
    assert put({"side_folded": ["system"] * 7}).status_code == 422
    for bad in ("Media", "/mnt/user/../etc", "/mnt/" + "x" * 1030, "/mnt/a\x00b"):
        assert put({"tree_open": [bad]}).status_code == 422, bad
    assert put({"tree_open": [f"/f{i}" for i in range(61)]}).status_code == 422
    assert put({"tree_open": ["/"]}).json()["preferences"]["files"]["tree_open"] == ["/"]
