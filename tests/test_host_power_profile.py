"""Tests for CPU power profile & frequency scaling governor control."""

import pytest

from backend.services import host_door, host_power_profile


def _make_fake_sys(
    tmp_path,
    *,
    driver="intel_pstate",
    gov="powersave",
    avail_gov="performance powersave",
    epp="balance_performance",
    avail_epp="default performance balance_performance balance_power power",
):
    sys_dir = tmp_path / "sys"
    for cpu in ("cpu0", "cpu1"):
        cf = sys_dir / "devices" / "system" / "cpu" / cpu / "cpufreq"
        cf.mkdir(parents=True)
        (cf / "scaling_driver").write_text(driver + "\n")
        (cf / "scaling_governor").write_text(gov + "\n")
        (cf / "scaling_available_governors").write_text(avail_gov + "\n")
        (cf / "scaling_cur_freq").write_text("1800000\n")
        (cf / "cpuinfo_min_freq").write_text("400000\n")
        (cf / "cpuinfo_max_freq").write_text("4500000\n")
        if epp:
            (cf / "energy_performance_preference").write_text(epp + "\n")
            (cf / "energy_performance_available_preferences").write_text(avail_epp + "\n")
    return sys_dir


def test_classify_and_target_mapping():
    assert host_power_profile.classify_profile("performance", "default") == "performance"
    assert host_power_profile.classify_profile("schedutil", "") == "balanced"
    assert host_power_profile.classify_profile("powersave", "power") == "powersave"
    assert host_power_profile.classify_profile("powersave", "balance_performance") == "balanced"
    assert host_power_profile.classify_profile("powersave", "performance") == "performance"
    assert host_power_profile.classify_profile("powersave", "") == "powersave"

    assert host_power_profile.target_for_profile(
        "powersave", ["performance", "powersave"], ["power", "balance_performance"]
    ) == ("powersave", "power")
    assert host_power_profile.target_for_profile(
        "balanced", ["performance", "powersave"], ["power", "balance_performance"]
    ) == ("powersave", "balance_performance")
    assert host_power_profile.target_for_profile("balanced", ["performance", "schedutil", "powersave"], []) == (
        "schedutil",
        "",
    )
    assert host_power_profile.target_for_profile("performance", ["performance", "powersave"], ["performance"]) == (
        "performance",
        "performance",
    )

    with pytest.raises(ValueError):
        host_power_profile.target_for_profile("turbo", ["powersave"], [])
    with pytest.raises(RuntimeError):
        host_power_profile.target_for_profile("powersave", [], [])


def test_status_and_set_profile_here(tmp_path, monkeypatch):
    sys_dir = _make_fake_sys(tmp_path)
    tmpfiles_dir = tmp_path / "tmpfiles.d"
    monkeypatch.setattr(host_power_profile.runtime, "managed_host", lambda: True)

    st = host_power_profile.status_here(sys_roots=(str(sys_dir),))
    assert st["supported"] is True
    assert st["profile"] == "balanced"
    assert st["cur_mhz"] == 1800 and st["core_count"] == 2

    res = host_power_profile.set_profile_here("powersave", sys_roots=(str(sys_dir),), tmpfiles_dir=str(tmpfiles_dir))
    assert res["profile"] == "powersave"
    assert res["epp"] == "power"
    conf = (tmpfiles_dir / "kiboto-power-profile.conf").read_text(encoding="utf-8")
    assert "scaling_governor - - - - powersave" in conf
    assert "energy_performance_preference - - - - power" in conf

    res2 = host_power_profile.set_profile_here("performance", sys_roots=(str(sys_dir),), tmpfiles_dir=str(tmpfiles_dir))
    assert res2["profile"] == "performance" and res2["governor"] == "performance"

    empty = host_power_profile.status_here(sys_roots=(str(tmp_path / "missing"),))
    assert empty["supported"] is False
    with pytest.raises(RuntimeError):
        host_power_profile.set_profile_here(
            "powersave", sys_roots=(str(tmp_path / "missing"),), tmpfiles_dir=str(tmpfiles_dir)
        )


def test_wrappers_and_host_door_registration(monkeypatch):
    assert "host.set_power_profile" in host_door.OPERATIONS
    monkeypatch.setattr(host_power_profile.door, "via", lambda op, fn, **kw: {"op": op, **kw})
    assert host_power_profile.set_profile("balanced") == {"op": "host.set_power_profile", "profile": "balanced"}
    with pytest.raises(ValueError):
        host_power_profile.set_profile("ludicrous")

    monkeypatch.setattr(host_power_profile, "set_profile_here", lambda p: {"supported": True, "profile": p})
    assert host_door.OPERATIONS["host.set_power_profile"].run(profile="powersave")["profile"] == "powersave"


def test_machine_power_profile_api(client, auth_headers, monkeypatch):
    sample = {
        "supported": True,
        "editable": True,
        "driver": "intel_pstate",
        "profile": "balanced",
        "governor": "powersave",
        "available_governors": ["performance", "powersave"],
        "epp": "balance_performance",
        "available_epps": ["performance", "balance_performance", "power"],
        "cur_mhz": 1600,
        "min_mhz": 400,
        "max_mhz": 4500,
        "core_count": 8,
    }
    monkeypatch.setattr(host_power_profile, "status", lambda: dict(sample))
    r = client.get("/api/system/machine/power-profile", headers=auth_headers)
    assert r.status_code == 200 and r.json()["profile"] == "balanced"

    monkeypatch.setattr(host_power_profile.runtime, "managed_host", lambda: False)
    assert (
        client.put("/api/system/machine/power-profile", json={"profile": "powersave"}, headers=auth_headers).status_code
        == 409
    )

    monkeypatch.setattr(host_power_profile.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(host_power_profile, "set_profile", lambda p: {**sample, "profile": p})
    r_put = client.put("/api/system/machine/power-profile", json={"profile": "powersave"}, headers=auth_headers)
    assert r_put.status_code == 200 and r_put.json()["profile"] == "powersave"

    monkeypatch.setattr(host_power_profile, "set_profile", lambda p: (_ for _ in ()).throw(ValueError("bad")))
    assert (
        client.put("/api/system/machine/power-profile", json={"profile": "bad"}, headers=auth_headers).status_code
        == 400
    )

    monkeypatch.setattr(host_power_profile, "set_profile", lambda p: (_ for _ in ()).throw(RuntimeError("secret")))
    r502 = client.put("/api/system/machine/power-profile", json={"profile": "powersave"}, headers=auth_headers)
    assert r502.status_code == 502 and "secret" not in r502.text
