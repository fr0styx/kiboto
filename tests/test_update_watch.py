"""Settings decision 5: the daily update check announces each new version once, can be turned off,
and records failed checks without announcing."""

import asyncio

import pytest
from pydantic import ValidationError

from backend.api import update_watch as api_watch
from backend.services import update_watch


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(update_watch, "STATE_FILE", str(tmp_path / "update_watch.json"))


def test_due_once_a_day_and_not_when_off():
    assert update_watch.due(100_000.0)
    update_watch.record({"update_available": False}, 100_000.0)
    assert not update_watch.due(100_000.0 + 3600)
    assert update_watch.due(100_000.0 + 86_400)
    update_watch.set_daily(False)
    assert not update_watch.due(1e9)


def test_each_version_is_announced_once():
    assert update_watch.record({"update_available": True, "latest_version": "2.0.4"}, 1.0) == "2.0.4"
    assert update_watch.record({"update_available": True, "latest_version": "2.0.4"}, 2.0) == ""
    assert update_watch.state()["available"] is True
    assert update_watch.record({"update_available": True, "latest_version": "2.0.5"}, 3.0) == "2.0.5"
    assert update_watch.record({"update_available": False}, 4.0) == ""
    assert update_watch.state()["available"] is False
    assert update_watch.record({"error": "GitHub API HTTP 503"}, 5.0) == ""
    assert update_watch.state()["last_check"] == 5.0


def test_check_once_announces_and_survives_a_failed_check(monkeypatch):
    sent = []
    monkeypatch.setattr(api_watch, "_announce", lambda v: sent.append(v))

    import backend.api.system as system

    async def ready(force=False, channel="stable"):
        return {"update_available": True, "latest_version": "2.0.9"}

    monkeypatch.setattr(system, "check_system_updates", ready)
    assert asyncio.run(api_watch.check_once(10.0)) == "2.0.9"
    assert sent == ["2.0.9"]

    async def broken(force=False, channel="stable"):
        raise OSError("no network")

    monkeypatch.setattr(system, "check_system_updates", broken)
    assert asyncio.run(api_watch.check_once(20.0)) == ""
    assert sent == ["2.0.9"]


def test_check_once_preserves_state_and_marks_screens_on_empty_error(monkeypatch, tmp_path):
    import time

    from backend import config
    from backend.api import system
    from backend.services import console_screen, machine_screen

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(api_watch, "_announce", lambda v: None)
    update_watch.record({"update_available": True, "latest_version": "2.0.9"}, 10.0)
    console_screen.note_update_check({"update_available": False, "error": None}, data_dir=str(tmp_path))

    async def timed_out(force=False, channel="stable"):
        raise TimeoutError()

    monkeypatch.setattr(system, "check_system_updates", timed_out)
    assert asyncio.run(api_watch.check_once(20.0)) == ""
    assert update_watch.state()["available"] is True and update_watch.state()["latest"] == "2.0.9"
    assert "check failed" in console_screen.updates_line(str(tmp_path))
    assert machine_screen.update_words(time.time()) == ""


def test_the_routes_read_and_switch():
    assert api_watch.get_update_watch()["daily"] is True
    assert api_watch.put_update_watch(api_watch.UpdateWatchIn(daily=False))["daily"] is False
    assert api_watch.get_update_watch()["daily"] is False


def test_the_alert_is_sent_in_the_households_words(monkeypatch):
    import backend.services.notifications as notifications

    calls = []
    monkeypatch.setattr(notifications, "send_notification", lambda **kw: calls.append(kw))
    api_watch._announce("2.0.4")
    assert "Settings → System → Updates" in calls[0]["message"]
    assert calls[0]["text"]["msg_key"] == "alert.update_ready.msg" and calls[0]["dedup_key"] == "kiboto-update-2.0.4"


def test_the_channel_lives_on_the_server(monkeypatch):
    """The channel chosen in Settings is kept here, not in one browser: the daily check asks for it,
    a change makes the next look check again, and nonsense is refused."""
    assert update_watch.channel() == "stable"
    update_watch.record({"update_available": True, "latest_version": "2.0.9"}, 1_000_000.0)
    out = api_watch.put_update_watch(api_watch.UpdateWatchIn(channel="preview"))
    assert out["channel"] == "preview" and out["available"] is False and out["last_check"] == 0.0
    assert api_watch.get_update_watch()["channel"] == "preview"
    assert update_watch.due(1_000_060.0)
    asked = []

    import backend.api.system as system

    async def check(force=False, channel="stable"):
        asked.append(channel)
        return {"update_available": False}

    monkeypatch.setattr(system, "check_system_updates", check)
    asyncio.run(api_watch.check_once(1_000_070.0))
    assert asked == ["preview"]
    # switching the daily check leaves the channel alone, and the same channel keeps the record
    api_watch.put_update_watch(api_watch.UpdateWatchIn(daily=False))
    assert update_watch.channel() == "preview" and update_watch.state()["last_check"] == 1_000_070.0
    update_watch.set_channel("preview")
    assert update_watch.state()["last_check"] == 1_000_070.0
    with pytest.raises(ValueError):
        update_watch.set_channel("nightly")
    with pytest.raises(ValidationError):
        api_watch.UpdateWatchIn(channel="nightly")


@pytest.mark.parametrize("bad", [{"draft": True}, {"prerelease": True}, {"tag_name": "nightly"}, {"tag_name": "v2.4"}])
def test_stable_requires_a_published_version(bad):
    assert update_watch.candidate({"tag_name": "v2.3.4", **bad}) is None
    assert update_watch.candidate([{"tag_name": "v2.3.4"}]) is None  # a list (the old Beta answer) is no release
    assert update_watch.candidate({"tag_name": "v2.3.4"}) == {"tag_name": "v2.3.4"}


def test_staging_rechecks_the_live_channel_and_never_announces_a_withdrawn_release(monkeypatch):
    result = {
        "channel": "stable",
        "latest_version": "3.0.0",
        "published_at": "2026-01-01T00:00:00Z",
        "update_available": True,
    }
    start = 1767225600
    monkeypatch.setenv("KIBOTO_STABLE_DELAY_HOURS", "6")
    pending = update_watch.offer(result, start)
    assert pending["update_basis"] == "staged" and not pending["update_available"]
    assert pending["rollout_at"] == start + 21600 and result["update_available"]
    assert update_watch.record(pending, start) == ""
    assert not update_watch.due(start + 21599) and update_watch.due(start + 21600)
    assert update_watch.record({"error": "release_unavailable"}, start + 21600) == ""
    assert not update_watch.state()["available"]
    assert update_watch.offer(result, start + 21600) == result


@pytest.mark.parametrize("channel", ["stable", "preview", "edge"])
def test_normal_delivery_and_urgent_security_updates_are_immediate(monkeypatch, channel):
    result = {"channel": channel, "update_available": True, "published_at": "2026-01-01T00:00:00Z"}
    monkeypatch.delenv("KIBOTO_STABLE_DELAY_HOURS", raising=False)
    assert update_watch.offer(result, 1767225600) == result
    monkeypatch.setenv("KIBOTO_STABLE_DELAY_HOURS", "72")
    if channel == "stable":
        result["release_notes"] = "### Urgent security update for Kiboto OS\n\nDetails"
    assert update_watch.offer(result, 1767225600) == result


def test_missing_or_ambiguous_publication_time_cannot_start_a_delayed_offer(monkeypatch):
    monkeypatch.setenv("KIBOTO_STABLE_DELAY_HOURS", "24")
    result = {"channel": "stable", "update_available": True, "published_at": "2026-01-01T00:00:00"}
    assert update_watch.offer(result, 1767225600)["error"] == "release_unavailable"
    result["published_at"] = "not a date"
    assert not update_watch.offer(result, 1767225600)["update_available"]


def test_a_moving_channel_cannot_offer_an_image_different_from_the_named_release(monkeypatch):
    from backend.api import system

    async def version(**kwargs):
        return {"channel": "stable", "latest_version": "99.0.0", "update_available": True}

    async def digest(tag):
        return "sha256:" + ("1" if tag.startswith("latest") else "2") * 64

    monkeypatch.setattr(system, "_check_system_updates_by_version", version)
    monkeypatch.setattr(system, "_registry_digest", digest)
    monkeypatch.setattr(system, "_running_repo_digests", lambda: ["sha256:" + "0" * 64])
    result = asyncio.run(system.check_system_updates())
    assert result["error"] == "release_unavailable" and not result["update_available"]


def test_staged_release_reaches_settings_and_cache_without_an_install_offer(client, auth_headers, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from backend.api import system

    monkeypatch.setenv("KIBOTO_STABLE_DELAY_HOURS", "24")
    monkeypatch.setattr(system, "_last_update_check", {"stable": {"data": None, "ts": 0.0}})
    response = Mock(status_code=200)
    response.json.return_value = {"tag_name": "v99.0.0", "published_at": "2099-01-01T00:00:00Z"}
    monkeypatch.setattr("httpx.AsyncClient.get", AsyncMock(return_value=response))
    for force in ("true", "false"):
        body = client.get(f"/api/system/updates?force={force}", headers=auth_headers).json()
        assert body["update_basis"] == "staged" and body["rollout_at"] > 0 and not body["update_available"]
    assert system._last_update_check["stable"]["data"]["update_available"]


def test_stable_never_falls_back_to_bare_tags(client, auth_headers, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    response = Mock(status_code=200)
    response.json.return_value = {"tag_name": "v99.0.0", "prerelease": True}
    get = AsyncMock(return_value=response)
    monkeypatch.setattr("httpx.AsyncClient.get", get)
    result = client.get("/api/system/updates?channel=stable&force=true", headers=auth_headers).json()
    assert result["error"] == "release_unavailable" and not result["update_available"]
    assert get.await_count == 1


@pytest.mark.parametrize("change", ["version", "digest", "delayed", "missing", "error", "channel"])
def test_apply_rechecks_the_exact_offer_even_after_a_busy_warning(client, auth_headers, monkeypatch, change):
    from unittest.mock import AsyncMock, Mock

    from backend.api import system

    digest = "sha256:" + "1" * 64
    offer = dict(channel="stable", latest_version="99.0.0", registry_digest=digest, update_available=True)
    offer.update(
        {
            "version": {"latest_version": "99.0.1"},
            "digest": {"registry_digest": "sha256:" + "2" * 64},
            "delayed": {"update_available": False, "update_basis": "staged"},
            "missing": {"registry_digest": None},
            "error": {"error": "release_unavailable"},
            "channel": {"channel": "preview"},
        }[change]
    )
    fresh = AsyncMock(return_value=offer)
    monkeypatch.setattr(system, "check_system_updates", fresh)
    pull = Mock()
    monkeypatch.setattr("backend.services.container_mutator.pull_container_image", pull)
    body = dict(channel="stable", confirmed_version="99.0.0", confirmed_digest=digest, anyway=True)
    result = client.post("/api/system/updates/apply", json=body, headers=auth_headers)
    assert result.status_code == 409
    fresh.assert_awaited_once_with(force=True, channel="stable")
    pull.assert_not_called()


def test_confirmed_image_is_pinned_and_cannot_follow_a_moving_channel(client, auth_headers, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from backend.api import system

    digest = "sha256:" + "a" * 64
    offer = dict(channel="stable", latest_version="99.0.0", registry_digest=digest, update_available=True)
    monkeypatch.setattr(system, "check_system_updates", AsyncMock(return_value=offer))
    monkeypatch.setattr(system, "_image_with_tag", AsyncMock(return_value=system._IMAGE_REPO + ":latest"))
    log = Mock()
    monkeypatch.setattr(system, "logger", log)
    pinned = system._IMAGE_REPO + "@" + digest
    pull = Mock()
    signature = AsyncMock(return_value={"checked": True, "verified": True})
    monkeypatch.setattr("backend.runtime.managed_host", lambda: False)
    monkeypatch.setattr("backend.services.container_mutator.pull_container_image", pull)
    monkeypatch.setattr(system, "_local_repo_digests", lambda image: [digest] if image == pinned else [])
    monkeypatch.setattr(system, "_image_version_label", lambda image: "99.0.0")
    monkeypatch.setattr(system, "_check_update_signature", signature)
    body = dict(channel="stable", confirmed_version="99.0.0", confirmed_digest=digest, anyway=True)
    result = client.post("/api/system/updates/apply", json=body, headers=auth_headers)
    assert result.status_code == 200 and result.json()["target_image"] == pinned
    pull.assert_called_once_with(pinned, 300.0)
    signature.assert_awaited_once_with(pinned, digest, [digest])
    log.info.assert_any_call("[System Update] Starting image update.")
    assert digest not in repr(log.mock_calls)


def test_older_client_cannot_bypass_staging(client, auth_headers, monkeypatch):
    monkeypatch.setenv("KIBOTO_STABLE_DELAY_HOURS", "24")
    result = client.post("/api/system/updates/apply", json={"channel": "stable"}, headers=auth_headers)
    assert result.status_code == 409


def test_unresolved_named_digest_cannot_advertise_a_different_release(monkeypatch):
    from unittest.mock import AsyncMock

    from backend.api import system

    data = dict(channel="stable", latest_version="99.0.0", update_available=True)
    monkeypatch.setattr(system, "_check_system_updates_by_version", AsyncMock(return_value=data))
    monkeypatch.setattr(system, "_registry_digest", AsyncMock(side_effect=["sha256:" + "a" * 64, None]))
    monkeypatch.setattr(system, "_running_repo_digests", lambda: ["sha256:" + "b" * 64])
    assert not asyncio.run(system.check_system_updates())["update_available"]
