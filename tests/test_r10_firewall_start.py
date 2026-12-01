"""A7: the root service loads the firewall at its own start. A8: SFTP's configured port is opened."""

import json

from backend.services import firewall, host_door


def test_the_door_loads_a_firewall_that_is_on_and_again_after_a_minute(monkeypatch):
    calls = []
    monkeypatch.setattr(firewall, "state", lambda: {"enabled": True, "outside": {"web": False, "evil": True}})
    monkeypatch.setattr(firewall, "capability", lambda: (True, ""))
    monkeypatch.setattr(firewall, "apply", lambda st, run=None: calls.append(("apply", st)))
    monkeypatch.setattr(firewall, "keep_current", lambda run=None: calls.append(("again", None)) or True)
    slept = []
    assert host_door.firewall_at_start(sleep=slept.append, settle=60) is True
    assert calls[0][0] == "apply" and "evil" not in calls[0][1]["outside"]  # only the page's settings
    assert calls[1] == ("again", None) and slept == [60]


def test_nothing_when_off_or_not_possible_and_errors_never_stop_the_door(monkeypatch):
    monkeypatch.setattr(firewall, "state", lambda: {"enabled": False, "outside": {}})
    monkeypatch.setattr(firewall, "apply", lambda st, run=None: (_ for _ in ()).throw(AssertionError("loaded")))
    assert host_door.firewall_at_start(sleep=lambda s: None) is False
    monkeypatch.setattr(firewall, "state", lambda: {"enabled": True, "outside": {}})
    monkeypatch.setattr(firewall, "capability", lambda: (False, "no_nft"))
    assert host_door.firewall_at_start(sleep=lambda s: None) is False
    monkeypatch.setattr(firewall, "capability", lambda: (True, ""))
    monkeypatch.setattr(firewall, "apply", lambda st, run=None: (_ for _ in ()).throw(RuntimeError("nft failed")))
    assert host_door.firewall_at_start(sleep=lambda s: None) is False


def test_sftp_s_own_port_is_the_one_opened(monkeypatch, tmp_path):
    monkeypatch.setattr("backend.config.DATA_DIR", str(tmp_path))
    assert firewall.services()["sftp"] == ((2222,), ())
    (tmp_path / "sftp").mkdir()
    (tmp_path / "sftp" / "config.json").write_text(json.dumps({"port": 2022}))
    assert firewall.services()["sftp"] == ((2022,), ())
    (tmp_path / "sftp" / "config.json").write_text(json.dumps({"port": 22}))
    assert firewall.sftp_port() == 2222  # not a port SFTP can be set to
    (tmp_path / "sftp" / "config.json").write_text(json.dumps({"port": "x"}))
    assert firewall.sftp_port() == 2222
