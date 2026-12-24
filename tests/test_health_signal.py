"""The anonymous health report: on by default with sticky opt-out, weekly, nothing personal."""

import dataclasses
import json

import pytest

from backend import config as _config
from backend.services import health_signal as hs


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(hs, "_next_check", 0.0)
    # the project's CI runs with HEALTH_SIGNAL=off (its machines never send): these tests start from
    # the setting as an install has it, whoever runs them
    monkeypatch.setattr(
        _config, "SETTINGS", dataclasses.replace(_config.SETTINGS, health_signal_url="", health_signal="on")
    )
    monkeypatch.setattr(hs, "DEFAULT_ENDPOINT", "")  # these tests start from a build with no receiver


def test_the_project_receiver_is_kibotos_own_and_the_report_is_on_by_default_with_sticky_opt_out(monkeypatch):
    monkeypatch.undo()
    assert hs.DEFAULT_ENDPOINT == "https://kiboto.net/v1/report"
    monkeypatch.setattr(hs, "_next_check", 0.0)
    monkeypatch.setattr(
        _config, "SETTINGS", dataclasses.replace(_config.SETTINGS, health_signal_url="", health_signal="on")
    )
    st = hs.status()
    assert st["available"] is True and st["enabled"] is True
    # Opting out persists enabled=False and prevents sending
    hs.set_enabled(False)
    assert hs.status()["enabled"] is False
    assert hs.maybe_send() is False


def test_it_is_off_and_unavailable_without_a_receiver():
    st = hs.status()
    assert st["enabled"] is False and st["available"] is False
    assert hs.maybe_send() is False


PRIVATE_STATS = {
    "name": "my-secret-nas",
    "ip": "192.0.2.10",
    "disks": [{"dev": f"sd{c}", "serial": "WD-123"} for c in "abcde"],
    "hardware": {"has_lcd": True, "has_mcu": False},
    "docker": [
        {"name": "plex", "state": "running", "kiboto_app": False},
        {"name": "jellyfin", "stack": "jellyfin", "state": "running", "kiboto_app": True},
        {"name": "my-own-thing", "stack": "my-own-thing", "state": "running", "kiboto_app": True},
        {"name": "kiboto", "state": "running", "kiboto_app": True, "kiboto_own": True},
    ],
    "ups": {"available": True},
    "mem": {"total_gb": 15.6},
    "gpu": {"present": True, "vendor": "Intel Corporation"},
    "npu": {"present": False},
}


def test_the_basic_report_holds_only_the_listed_fields(monkeypatch):
    from backend.state import Z_STATE

    monkeypatch.setattr(Z_STATE, "cached_stats", PRIVATE_STATS)
    r = hs.report("a" * 32, {"details": False, "first_seen": 1000.0}, now=1000.0 + 10 * 86400)
    assert set(r) == {"schema", "id", "version", "channel", "platform", "arch", "variant", "edition", "age", "drives"}
    assert r["schema"] == 2 and r["edition"] == "companion"  # the tests run as the container does
    assert r["drives"] == "5-8" and r["age"] == "1-4w" and r["channel"] in hs.CHANNELS
    text = json.dumps(r)
    for private in ("my-secret-nas", "192.0.2.10", "WD-123", "plex", "sda", "jellyfin"):
        assert private not in text


def test_the_usage_details_come_only_when_turned_on_and_say_nothing_personal(monkeypatch):
    from backend.state import Z_STATE

    monkeypatch.setattr(Z_STATE, "cached_stats", PRIVATE_STATS)
    r = hs.report("a" * 32, {"details": True, "first_seen": 1000.0}, now=2000.0)
    assert r["features"] == ["containers", "lcd", "ups"] or set(r["features"]) >= {"containers", "lcd", "ups"}
    assert r["ram"] == "8-16" and r["gpu"] == "intel" and r["npu"] in (True, False)
    assert r["apps"] == "1-5" and r["catalog"] == ["jellyfin"]  # a custom app is counted, never named
    assert r["language"] in hs.LANGUAGES and r["ai"] in hs.AI_BACKENDS and r["users"] in ("1", "2-5", "6-20", "21+")
    assert set(r["shares"]) <= set(hs.SHARE_PROTOCOLS) and set(r["pool_fs"]) <= set(hs.POOL_FS)
    assert "secure_boot" not in r  # Kiboto OS only
    text = json.dumps(r)
    for private in ("my-secret-nas", "192.0.2.10", "WD-123", "plex", "my-own-thing", "sda"):
        assert private not in text


def test_kibotos_own_containers_are_not_apps_of_the_household(monkeypatch):
    from backend.state import Z_STATE

    monkeypatch.setattr(
        Z_STATE,
        "cached_stats",
        {"disks": [], "docker": [{"name": "kiboto-ovms", "kiboto_app": True, "kiboto_own": True}]},
    )
    assert "containers" not in hs._features()


@pytest.mark.parametrize(
    "secs, bucket", [(0, "0-1w"), (6 * 86400, "0-1w"), (8 * 86400, "1-4w"), (60 * 86400, "1-6m"), (400 * 86400, "6m+")]
)
def test_age_ranges(secs, bucket):
    assert hs.age_bucket(secs) == bucket


@pytest.mark.parametrize(
    "fn, value, bucket",
    [
        (hs.ram_bucket, 3.8, "0-4"),
        (hs.ram_bucket, 7.7, "4-8"),
        (hs.ram_bucket, 31.2, "16-32"),
        (hs.ram_bucket, 128, "32+"),
        (hs.cores_bucket, 4, "3-4"),
        (hs.cores_bucket, 24, "17+"),
        (hs.capacity_bucket, 0.5, "0-1"),
        (hs.capacity_bucket, 30, "16-64"),
        (hs.apps_bucket, 0, "0"),
        (hs.apps_bucket, 12, "6-15"),
        (hs.users_bucket, 1, "1"),
        (hs.users_bucket, 7, "6-20"),
        (hs.pools_bucket, 3, "2-3"),
    ],
)
def test_the_other_ranges(fn, value, bucket):
    assert fn(value) == bucket


def test_the_build_channel(monkeypatch):
    for said, want in (("release", "release"), ("main", "main"), ("dev", "dev")):
        monkeypatch.setattr(_config, "SETTINGS", dataclasses.replace(_config.SETTINGS, channel=said))
        assert hs.channel() == want
    base = dataclasses.replace(_config.SETTINGS, channel="")
    monkeypatch.setattr(_config, "SETTINGS", dataclasses.replace(base, build_commit=""))
    assert hs.channel() == "dev"  # a checkout
    monkeypatch.setattr(_config, "SETTINGS", dataclasses.replace(base, build_commit="abc", update_channel="stable"))
    assert hs.channel() == "release"  # an image from before KIBOTO_CHANNEL, following releases
    monkeypatch.setattr(_config, "SETTINGS", dataclasses.replace(base, build_commit="abc", update_channel="edge"))
    assert hs.channel() == "main"


def test_health_signal_off_switches_it_off_whatever_the_card_says(monkeypatch):
    url = dataclasses.replace(_config.SETTINGS, health_signal_url="https://receiver.example/v1/report")
    monkeypatch.setattr(_config, "SETTINGS", dataclasses.replace(url, health_signal="off"))
    hs.set_enabled(True)
    assert hs.endpoint() == "" and hs.maybe_send() is False
    st = hs.status()
    assert st["available"] is False and st["switched_off"] is True
    monkeypatch.setattr(_config, "SETTINGS", dataclasses.replace(url, health_signal_url="off"))
    assert hs.switched_off() and hs.endpoint() == ""


@pytest.mark.parametrize("n, bucket", [(0, "0"), (1, "1-2"), (3, "3-4"), (8, "5-8"), (16, "9-16"), (40, "17+")])
def test_drive_ranges(n, bucket):
    assert hs.drive_bucket(n) == bucket


def test_turning_it_on_makes_an_id_and_off_forgets_it():
    on = hs.set_enabled(True)
    assert on["enabled"] and len(on["install_id"]) == 32
    again = hs.set_enabled(True)
    assert again["install_id"] == on["install_id"]
    hs.set_details(True)
    assert hs.load_state()["details"] is True
    off = hs.set_enabled(False)
    assert off["enabled"] is False and off["install_id"] == "" and off["last_sent"] == 0.0
    assert off["details"] is False  # the details go with the report
    assert hs.set_details(True)["details"] is False  # and can't be on without it
    assert hs.set_enabled(True)["install_id"] != on["install_id"]  # a new opt-in is not linkable


def test_the_first_report_waits_a_day_and_a_stats_round_then_goes_weekly(monkeypatch):
    from backend.state import Z_STATE

    monkeypatch.setattr(
        _config,
        "SETTINGS",
        dataclasses.replace(_config.SETTINGS, health_signal_url="https://receiver.example/v1/report"),
    )
    T = 1_790_000_000.0
    H = hs.CHECK_EVERY_SECS
    sent = []
    monkeypatch.setattr(hs, "send", lambda state: sent.append(state["install_id"]) or True)
    monkeypatch.setattr(Z_STATE, "cached_stats", {})
    assert hs.maybe_send(now=T, mono=0.0) is False  # just started: first seen noted, nothing sent
    assert hs.load_state()["first_seen"] == T and hs.load_state()["install_id"] == ""
    assert hs.maybe_send(now=T + 23 * 3600, mono=H) is False  # not a day yet
    assert hs.maybe_send(now=T + 25 * 3600, mono=2 * H) is False  # a day, but no stats round yet
    monkeypatch.setattr(Z_STATE, "cached_stats", {"disks": []})
    assert hs.maybe_send(now=T + 26 * 3600, mono=3 * H) is True
    assert len(hs.load_state()["install_id"]) == 32
    assert hs.maybe_send(now=T + 27 * 3600, mono=3 * H + 20) is False  # within the hour: the file isn't read
    assert hs.maybe_send(now=T + 27 * 3600, mono=4 * H) is False  # within the week
    assert hs.maybe_send(now=T + 26 * 3600 + hs.SEND_EVERY_SECS, mono=5 * H) is True
    # a restart keeps the first-seen time: no new day of waiting
    monkeypatch.setattr(hs, "_next_check", 0.0)
    assert hs.load_state()["first_seen"] == T
    # turning it off stops sending and forgets the id
    hs.set_enabled(False)
    assert hs.maybe_send(now=T + 3 * hs.SEND_EVERY_SECS, mono=6 * H) is False
    assert len(sent) == 2

    def offline(state):
        raise OSError("no route")

    hs.set_enabled(True)
    monkeypatch.setattr(hs, "send", offline)
    mono = 7 * H
    assert hs.maybe_send(now=T + 4 * hs.SEND_EVERY_SECS, mono=mono) is False
    assert hs._next_check == mono + hs.RETRY_AFTER_FAILURE_SECS


def test_send_posts_the_report(monkeypatch):
    monkeypatch.setattr(
        _config,
        "SETTINGS",
        dataclasses.replace(_config.SETTINGS, health_signal_url="https://receiver.example/v1/report"),
    )
    seen = {}

    class Resp:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout):
        seen.update(url=req.full_url, body=json.loads(req.data), method=req.get_method(), timeout=timeout)
        return Resp()

    monkeypatch.setattr(hs.urllib.request, "urlopen", fake_urlopen)
    assert hs.send({"install_id": "b" * 32}) is True
    assert seen["url"] == "https://receiver.example/v1/report" and seen["method"] == "POST"
    assert seen["body"]["id"] == "b" * 32 and seen["timeout"] == hs.TIMEOUT_SECS


def test_the_api(client, auth_headers, monkeypatch):
    r = client.put("/api/system/health-signal", headers=auth_headers, json={"enabled": True})
    assert r.status_code == 409  # no receiver configured in this build
    monkeypatch.setattr(
        _config,
        "SETTINGS",
        dataclasses.replace(_config.SETTINGS, health_signal_url="https://receiver.example/v1/report"),
    )
    r = client.put("/api/system/health-signal", headers=auth_headers, json={"enabled": True})
    assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["available"] is True
    got = client.get("/api/system/health-signal", headers=auth_headers).json()
    assert got["preview"]["schema"] == 2 and len(got["preview"]["id"]) == 32
    assert got["details"] is False and "ram" in got["preview_details"]
    r = client.put("/api/system/health-signal", headers=auth_headers, json={"details": True})
    assert r.status_code == 200 and r.json()["details"] is True
    assert (
        client.put("/api/system/health-signal", headers=auth_headers, json={"enabled": False}).json()["enabled"]
        is False
    )


def test_the_edition_is_kiboto_os_the_container_or_neither(monkeypatch, tmp_path):
    from backend import runtime

    assert hs._edition() == "companion"
    monkeypatch.setattr(runtime, "CONTAINER_MARKS", (str(tmp_path / "none"),))
    monkeypatch.setattr(runtime, "SETTINGS", type("S", (), {"containerized": False})())
    assert hs._edition() == "other"  # started by hand on some Linux
    mark = tmp_path / "managed"
    mark.write_text("x")
    monkeypatch.setattr(runtime, "MANAGED_MARK", str(mark))
    assert hs._edition() == "os"
    assert hs.report("a" * 32, {"details": False})["edition"] == "os"


@pytest.mark.parametrize(
    "vendor, want",
    [
        ("Intel Corporation", "intel"),
        ("Advanced Micro Devices, Inc. [AMD/ATI]", "amd"),
        ("NVIDIA Corporation", "nvidia"),
        ("Moore Threads", "other"),
    ],
)
def test_the_gpu_maker_by_whole_word(monkeypatch, vendor, want):
    from backend.state import Z_STATE

    monkeypatch.setattr(Z_STATE, "cached_stats", {"gpu": {"present": True, "vendor": vendor}})
    assert hs._gpu() == want
    monkeypatch.setattr(Z_STATE, "cached_stats", {"gpu": {"present": False, "vendor": vendor}})
    assert hs._gpu() == "none"


def test_kiboto_os_adds_secure_boot_tpm_and_boot_copies(monkeypatch):
    from backend.state import Z_STATE

    monkeypatch.setattr(Z_STATE, "cached_stats", {"disks": []})
    monkeypatch.setattr(hs, "_edition", lambda: "os")
    monkeypatch.setattr(hs, "_os_bits", lambda: {"secure_boot": "on", "tpm": True, "boot_copies": False})
    r = hs.report("a" * 32, {"details": True})
    assert (r["secure_boot"], r["tpm"], r["boot_copies"]) == ("on", True, False)


def test_a_field_that_cannot_be_read_leaves_the_others(monkeypatch):
    from backend.state import Z_STATE

    monkeypatch.setattr(Z_STATE, "cached_stats", {"disks": []})

    def broken():
        raise RuntimeError("no")

    monkeypatch.setattr(hs, "_users", broken)
    monkeypatch.setattr(hs, "_share_protocols", broken)
    r = hs.details_report()
    assert r["users"] == "1" and r["shares"] == []


def test_upgrade_sends_updated_report_without_waiting_a_week(monkeypatch):
    from backend.state import Z_STATE

    monkeypatch.setattr(
        _config,
        "SETTINGS",
        dataclasses.replace(_config.SETTINGS, health_signal_url="https://receiver.example/v1/report"),
    )
    T = 1_790_000_000.0
    H = hs.CHECK_EVERY_SECS
    sent = []
    monkeypatch.setattr(hs, "send", lambda state: sent.append(hs.__version__) or True)
    monkeypatch.setattr(Z_STATE, "cached_stats", {"disks": []})

    # Initial report after 24h wait
    monkeypatch.setattr(hs, "__version__", "2.1.6")
    assert hs.maybe_send(now=T, mono=0.0) is False
    assert hs.maybe_send(now=T + 25 * 3600, mono=H) is True
    assert hs.load_state()["last_sent_version"] == "2.1.6"

    # Same version within the week: stays quiet
    assert hs.maybe_send(now=T + 27 * 3600, mono=2 * H) is False

    # After upgrading to 2.1.7, sends once on the next check without waiting 7 days
    monkeypatch.setattr(hs, "__version__", "2.1.7")
    assert hs.maybe_send(now=T + 28 * 3600, mono=3 * H) is True
    assert hs.load_state()["last_sent_version"] == "2.1.7"
    assert sent == ["2.1.6", "2.1.7"]

    # Stays quiet again on 2.1.7 until next week
    assert hs.maybe_send(now=T + 29 * 3600, mono=4 * H) is False

    # Opting out clears last_sent_version
    assert hs.set_enabled(False)["last_sent_version"] == ""
