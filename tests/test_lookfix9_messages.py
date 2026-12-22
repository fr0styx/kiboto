"""The refusals and alerts the "this Kiboto" wording pass reworded, each reached by its own test."""

import pytest

from backend.auth import AuthenticatedPrincipal
from backend.services import iscsi_target as it
from backend.services import photo_albums, photo_smart_albums
from backend.services import ups_watchdog as uw
from backend.services.photo_albums import Refused


def _person(name):
    return AuthenticatedPrincipal({"username": name, "role_id": "share_user", "scopes": ["shares:read"]})


@pytest.mark.parametrize("mod, cap", [(photo_albums, "MAX_ALBUMS"), (photo_smart_albums, "MAX_SMART")])
def test_a_full_album_list_says_this_kiboto_keeps_no_more(tmp_path, monkeypatch, mod, cap):
    monkeypatch.setattr(mod, "_file", lambda: str(tmp_path / f"{mod.__name__}.json"))
    monkeypatch.setattr(mod, cap, 0)
    with pytest.raises(Refused) as err:
        if mod is photo_albums:
            mod.create(_person("ann"), "Trip", [], [])
        else:
            mod.create(_person("ann"), "Trip", "all", [{"kind": "favourite"}], [], [])
    assert "This Kiboto has as many albums as it keeps. Delete one first." in err.value.args


def test_a_disk_folder_inside_kibotos_own_data_is_refused(tmp_path, monkeypatch):
    pool = tmp_path / "pool"
    (pool / "data" / "inner").mkdir(parents=True)
    monkeypatch.setattr(it, "ALLOWED_BROWSE_ROOTS", [str(pool)])
    monkeypatch.setattr(it, "DATA_DIR", str(pool / "data"))
    with pytest.raises(it.DiskError) as err:
        it._clean_folder(str(pool / "data" / "inner"))
    assert "this Kiboto's shared folders" in str(err.value.args)


def test_with_no_way_to_shut_the_host_down_the_alert_says_shut_this_kiboto_down_by_hand(monkeypatch):
    events = []
    monkeypatch.setattr(uw, "load_ups_config", lambda: {"poweroff_ups": True})
    monkeypatch.setattr(uw, "graceful_docker_teardown", lambda timeout_sec=30: {"stopped": []})
    monkeypatch.setattr(uw, "log_ups_event", lambda **kw: None)
    monkeypatch.setattr(uw, "add_event", lambda *a, **k: events.append(a[1]))
    monkeypatch.setattr(uw, "signal_host_powerdown", lambda: False)
    cut = []
    monkeypatch.setattr(uw, "send_ups_cut_power", lambda: cut.append(1))
    monkeypatch.setattr(uw.os, "sync", lambda: None)
    monkeypatch.setattr(uw, "_failsafe_engaged", False)
    monkeypatch.setattr(uw, "shutdown_owner", lambda: "kiboto")
    uw.execute_atomic_failsafe_shutdown(5, 2, "battery low")
    assert "UPS: shut this Kiboto down by hand" in events
    assert cut == []  # the outlets are never cut while the server still runs
