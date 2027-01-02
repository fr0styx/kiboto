"""The Preview update channel (replaces Beta, 22 Dec 2026): once a day, main's newest commit that passed every
check, the Kiboto OS install tests included. Its branch, moved by .github/workflows/os-nightly.yml, is what the
update check reads; only that commit's build is installed; a stored "beta" is read and kept as Preview; a
machine that installs only releases (Kiboto OS) is not offered it."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.api import system
from backend.api import update_watch as api_watch
from backend.services import health_signal, update_watch

PREVIEW = "9b3d0f2c1e4a5b6c7d8e9f00112233445566778"
RUNNING = "4e1c2b7"
D_PREVIEW = "sha256:" + "5" * 64
D_RUNNING = "sha256:" + "0" * 64


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(update_watch, "STATE_FILE", str(tmp_path / "update_watch.json"))
    monkeypatch.setattr(update_watch, "main_builds_refused", lambda: False)
    for v in system._last_update_check.values():
        v["data"], v["ts"] = None, 0.0
    monkeypatch.setattr(system, "_get_current_build_info", lambda: {"commit": RUNNING, "build_date": ""})


def _resp(status, payload=None):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = payload
    return r


def _commit(sha=PREVIEW):
    return {
        "sha": sha,
        "commit": {
            "message": "Photos: albums shared with friends' boxes\n\nbody",
            "author": {"name": "sam", "date": "2026-12-21T20:01:00Z"},
            "committer": {"name": "GitHub", "date": "2026-12-22T02:14:09Z"},
        },
    }


TAG_OBJECT = "a" * 40  # an annotated tag's own object


def _github(commit=None, compare="behind", fail=None, annotated=False):
    """A stand-in for GitHub: the tag preview (404 without one; lightweight, or annotated), the commit it
    names, main's newest commit, and the comparison."""
    asked = []
    api = "https://api.github.com/repos/fr0styx/kiboto"

    async def get(self, url, headers=None):
        asked.append(url)
        if fail:
            raise fail
        if url == f"{api}/git/ref/tags/preview":
            if not commit:
                return _resp(404, {"message": "Not Found"})
            if annotated:
                return _resp(200, {"object": {"type": "tag", "sha": TAG_OBJECT, "url": f"{api}/git/tags/{TAG_OBJECT}"}})
            return _resp(200, {"object": {"type": "commit", "sha": commit["sha"]}})
        if url == f"{api}/git/tags/{TAG_OBJECT}":
            return _resp(200, {"object": {"type": "commit", "sha": commit["sha"]}})
        if url in (f"{api}/commits/main", f"{api}/commits/{(commit or {}).get('sha')}"):
            return _resp(200, commit) if commit else _resp(404, {"message": "Not Found"})
        if "/compare/" in url:
            return _resp(200, {"status": compare})
        return _resp(500, {})

    return get, asked


def _digests(preview=D_PREVIEW, built=D_PREVIEW):
    async def digest(tag, repo=None):
        return preview if tag == "preview" else built if tag.startswith("sha-") else None

    return digest


def _check(monkeypatch, commit=None, compare="behind", fail=None, preview=D_PREVIEW, built=D_PREVIEW, annotated=False):
    get, asked = _github(commit, compare, fail, annotated)
    monkeypatch.setattr("httpx.AsyncClient.get", get)
    monkeypatch.setattr(system, "_registry_digest", _digests(preview, built))
    monkeypatch.setattr(system, "_running_repo_digests", lambda: [D_RUNNING])
    return asyncio.run(system.check_system_updates(force=True, channel="preview")), asked


# --- a stored or asked-for Beta is Preview ------------------------------------------------------------


def test_a_stored_beta_is_read_and_kept_as_preview():
    with open(update_watch.STATE_FILE, "w") as f:
        json.dump({"channel": "beta", "daily": True, "announced": "2.1.5"}, f)
    assert update_watch.channel() == "preview"
    with open(update_watch.STATE_FILE) as f:
        kept = json.load(f)
    assert kept["channel"] == "preview" and kept["announced"] == "2.1.5"  # nothing else touched
    assert api_watch.get_update_watch()["channel"] == "preview"


def test_beta_asked_for_by_an_older_page_or_the_setting_is_preview(monkeypatch):
    out = api_watch.put_update_watch(api_watch.UpdateWatchIn(channel="beta"))
    assert out["channel"] == "preview" and update_watch.state()["channel"] == "preview"
    assert system._channel("beta") == "preview" and system._channel("BETA") == "preview"
    assert system._channel("nightly") == "stable" and system._channel(None) == "stable"
    import dataclasses

    from backend import config

    monkeypatch.setattr(config, "SETTINGS", dataclasses.replace(config.SETTINGS, update_channel="beta"))
    update_watch.set_daily(True)  # a state without a chosen channel: the setting decides
    assert update_watch.channel() == "preview"


def test_stable_and_edge_are_kept_as_they_were():
    for name in ("stable", "edge"):
        update_watch.set_channel(name)
        assert update_watch.channel() == name and update_watch.state()["channel"] == name


def test_the_setting_still_takes_beta():
    from backend.settings import Settings

    meta = {f.name: f.metadata for f in Settings.__dataclass_fields__.values()}["update_channel"]
    assert {"stable", "preview", "edge", "beta"} == set(meta["choices"])


def test_a_machine_that_installs_only_releases_follows_stable_where_preview_was_chosen(monkeypatch):
    with open(update_watch.STATE_FILE, "w") as f:
        json.dump({"channel": "beta"}, f)
    monkeypatch.setattr(update_watch, "main_builds_refused", lambda: True)
    assert update_watch.channel() == "stable"
    with pytest.raises(ValueError):
        update_watch.set_channel("preview")
    with pytest.raises(Exception) as refused:
        api_watch.put_update_watch(api_watch.UpdateWatchIn(channel="preview"))
    assert getattr(refused.value, "status_code", 0) == 409
    update_watch.set_channel("stable")
    assert update_watch.channel() == "stable"


def test_main_builds_are_refused_where_only_releases_install(monkeypatch):
    monkeypatch.undo()
    from backend import config, runtime

    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(config, "ACCEPT_MAIN_BUILDS", False)
    assert update_watch.main_builds_refused() is True
    monkeypatch.setattr(config, "ACCEPT_MAIN_BUILDS", True)
    assert update_watch.main_builds_refused() is False


def test_the_health_signal_counts_preview_as_a_main_build(monkeypatch):
    import dataclasses

    from backend import config

    said = dataclasses.replace(config.SETTINGS, channel="", build_commit=RUNNING, accept_main_builds=False)
    monkeypatch.setattr(config, "SETTINGS", said)
    update_watch.set_channel("preview")
    assert health_signal.channel() == "main"
    update_watch.set_channel("stable")
    assert health_signal.channel() == "release"


# --- the update check ---------------------------------------------------------------------------------


def test_a_newer_preview_commit_is_offered_with_its_date_and_the_changes_since(monkeypatch):
    result, asked = _check(monkeypatch, commit=_commit())
    # the tag preview, then the commit it names (no branch: the branch list stays main only)
    assert asked[:2] == [
        "https://api.github.com/repos/fr0styx/kiboto/git/ref/tags/preview",
        f"https://api.github.com/repos/fr0styx/kiboto/commits/{PREVIEW}",
    ]
    assert result["channel"] == "preview" and result["update_available"] is True and not result["error"]
    assert result["latest_version"] == "9b3d0f2" and result["latest_tag"] == "preview@9b3d0f2"
    assert result["release_name"] == "Preview @ 9b3d0f2: Photos: albums shared with friends' boxes"
    assert result["release_url"] == f"https://github.com/fr0styx/kiboto/compare/{RUNNING}...{PREVIEW}"
    assert result["published_at"] == "2026-12-22T02:14:09Z"  # when it landed on main
    # one time, shown by the page in local time; none written in the notes in another form
    assert result["release_notes"] == "Commit: 9b3d0f2\nMessage: Photos: albums shared with friends' boxes"
    assert result["registry_digest"] == D_PREVIEW and result["update_basis"] == "digest"


def test_the_same_commit_is_up_to_date(monkeypatch):
    result, asked = _check(monkeypatch, commit=_commit(RUNNING + "0" * 33), preview=D_RUNNING, built=D_RUNNING)
    assert result["update_available"] is False and not result["error"]
    assert not any("/compare/" in u for u in asked)


def test_a_build_newer_than_preview_is_not_offered_the_older_one(monkeypatch):
    result, _ = _check(monkeypatch, commit=_commit(), compare="ahead")
    assert result["update_available"] is False and result["running_newer"] is True and not result["error"]


def test_a_comparison_github_cannot_make_still_offers_preview(monkeypatch):
    result, _ = _check(monkeypatch, commit=_commit(), compare="diverged")
    assert result["update_available"] is True


def test_no_preview_tag_yet_offers_nothing(monkeypatch):
    result, asked = _check(monkeypatch, commit=None)
    assert result["error"] == "release_unavailable" and result["update_available"] is False
    assert result["release_url"] == "https://github.com/fr0styx/kiboto/tree/preview"
    assert update_watch.record(result, 1.0) == ""
    assert len(asked) == 1


def test_an_annotated_preview_tag_is_followed_to_its_commit(monkeypatch):
    result, asked = _check(monkeypatch, commit=_commit(), annotated=True)
    assert result["update_available"] is True and result["latest_version"] == "9b3d0f2" and not result["error"]
    assert asked[1] == f"https://api.github.com/repos/fr0styx/kiboto/git/tags/{TAG_OBJECT}"


def test_a_preview_tag_on_something_else_than_a_commit_offers_nothing(monkeypatch):
    async def get(self, url, headers=None):
        return _resp(200, {"object": {"type": "tree", "sha": "b" * 40}})

    monkeypatch.setattr("httpx.AsyncClient.get", get)
    result = asyncio.run(system._check_system_updates_by_version(force=True, channel="preview"))
    assert result["error"] == "release_unavailable" and result["update_available"] is False


def test_github_down_offers_nothing(monkeypatch):
    result, _ = _check(monkeypatch, fail=OSError("no network"))
    assert result["error"] == "GitHub API unavailable" and result["update_available"] is False


def test_preview_whose_image_is_not_that_commits_build_offers_nothing(monkeypatch):
    # :preview moved on (or not yet) while the tag names another commit: never install one under the other's name
    result, _ = _check(monkeypatch, commit=_commit(), built="sha256:" + "6" * 64)
    assert result["error"] == "release_unavailable" and result["update_available"] is False


def test_the_route_answers_for_beta_as_preview(client, auth_headers, monkeypatch):
    get, _ = _github(_commit())
    monkeypatch.setattr("httpx.AsyncClient.get", get)
    monkeypatch.setattr(system, "_registry_digest", _digests())
    monkeypatch.setattr(system, "_running_repo_digests", lambda: [D_RUNNING])
    body = client.get("/api/system/updates?channel=beta&force=true", headers=auth_headers).json()
    assert body["channel"] == "preview" and body["update_available"] is True


def test_edge_still_follows_main(monkeypatch):
    get, asked = _github(_commit())
    monkeypatch.setattr("httpx.AsyncClient.get", get)
    result = asyncio.run(system._check_system_updates_by_version(force=True, channel="edge"))
    assert asked == ["https://api.github.com/repos/fr0styx/kiboto/commits/main"]
    assert result["latest_tag"] == "main@9b3d0f2" and result["release_name"].startswith("main @ 9b3d0f2: ")
    assert result["release_url"] == f"https://github.com/fr0styx/kiboto/commit/{PREVIEW}"


# --- installing: only the commit Preview's check offered ----------------------------------------------


def _offer(**over):
    return {
        "channel": "preview",
        "latest_version": "9b3d0f2",
        "registry_digest": D_PREVIEW,
        "update_available": True,
        **over,
    }


@pytest.mark.parametrize(
    "body",
    [
        {},  # an older page: whatever :preview serves by then
        {"target_image": "ghcr.io/fr0styx/kiboto:sha-1234567"},  # another build by name
        {"target_image": "ghcr.io/fr0styx/kiboto:preview"},
        {"confirmed_version": "c71e9aa", "confirmed_digest": D_PREVIEW},  # not the offered commit
        {"confirmed_version": "9b3d0f2", "confirmed_digest": "sha256:" + "6" * 64},  # not its build
    ],
)
def test_preview_installs_nothing_but_the_offered_commit(client, auth_headers, monkeypatch, body):
    monkeypatch.setattr(system, "check_system_updates", AsyncMock(return_value=_offer()))
    pull = MagicMock()
    monkeypatch.setattr("backend.services.container_mutator.pull_container_image", pull)
    r = client.post(
        "/api/system/updates/apply", json={"channel": "preview", "anyway": True, **body}, headers=auth_headers
    )
    assert r.status_code == 409, r.text
    pull.assert_not_called()


def test_preview_refuses_a_version_number_as_its_commit(client, auth_headers, monkeypatch):
    monkeypatch.setattr(system, "check_system_updates", AsyncMock(return_value=_offer(latest_version="99.0.0")))
    pull = MagicMock()
    monkeypatch.setattr("backend.services.container_mutator.pull_container_image", pull)
    body = {"channel": "preview", "confirmed_version": "99.0.0", "confirmed_digest": D_PREVIEW, "anyway": True}
    assert client.post("/api/system/updates/apply", json=body, headers=auth_headers).status_code == 409
    pull.assert_not_called()


def test_preview_is_never_taken_from_a_release_bundle(monkeypatch):
    from backend.services import native_bundle

    monkeypatch.setattr(system.config, "IMAGE_VARIANT", "full")
    monkeypatch.setattr(native_bundle, "fits_this_machine", lambda: True)
    published = MagicMock()
    monkeypatch.setattr(native_bundle, "published", published)
    req = system.ApplySystemUpdateRequest(channel="preview", confirmed_version="9b3d0f2", confirmed_digest=D_PREVIEW)
    image = f"{system._IMAGE_REPO}@{D_PREVIEW}"
    assert asyncio.run(system._from_native_bundle(req, image, "preview", MagicMock())) is None
    published.assert_not_called()
