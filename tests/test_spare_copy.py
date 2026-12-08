"""Copy to the spare (ADR 0018), the web side: when it is offered (records only), starting it, the
setting that lets Kiboto start it by itself (off by default, checked spares only), the weekly
offer, the end, the drives' histories and the routes (services/spare_copy.py, api/spare_copy.py)."""

import types

import pytest

from backend.hardware.pal.base import PlatformType, PoolMember, StoragePool
from backend.services import spare_copy as sc
from backend.state import Z_STATE

G8 = 8 * 1024**3
DAY = 86400


def _spare(dev, serial, size):
    return {"kind": "free", "id": f"/dev/{dev}", "dev": dev, "path": f"/dev/{dev}", "serial": serial,
            "size_bytes": size, "rotational": True}  # fmt: skip


def _plan(**kw):
    plan = {
        "pool": "tank",
        "fs": "zfs",
        "can": True,
        "why": "",
        "members": [
            {"id": "/dev/sda1", "label": "/dev/sda1", "state": "ONLINE", "serial": "OLD1", "size_bytes": G8},
            {"id": "/dev/sdb1", "label": "/dev/sdb1", "state": "ONLINE", "serial": "GOOD2", "size_bytes": G8},
        ],
        "spares": [_spare("sdc", "NEW3", G8), _spare("sdd", "CHK4", 2 * G8), _spare("sde", "TINY5", G8 // 2)],
        "progress": {"running": False, "percent": None},
        "busy": "",
        "complete": True,
    }
    return {**plan, **kw}


@pytest.fixture
def box(monkeypatch):
    """A machine Kiboto runs: a ZFS mirror (tank) on sda and sdb, sda failing, three empty drives."""
    state = types.SimpleNamespace(
        managed=True,
        plan=_plan(),
        started=[],
        finish={"ended": False, "joined": False, "old_out": False},
        finished=[],
        temps={},
        certs={"CHK4": [{"result": "ready", "ended": 1_764_633_600}]},
        sent=[],
        pool=StoragePool(
            id="tank",
            name="tank",
            pool_type="zfs_mirror",
            fs_type="zfs",
            fs_profile="mirror",
            used_bytes=3 * G8,
            members=[PoolMember(name="a", device="sda1"), PoolMember(name="b", device="sdb1")],
        ),
    )

    class Adapter:
        def get_capabilities(self):
            return types.SimpleNamespace(
                platform=PlatformType.GENERIC_LINUX if state.managed else PlatformType.UNRAID,
                can_destroy_pools=state.managed,
                is_observer_mode=not state.managed,
            )

        def list_pools(self):
            return [state.pool]

        def spare_plan(self, pool_id):
            return state.plan

        def copy_to_spare(self, pool_id, failing, spare):
            state.started.append((pool_id, failing, spare))
            return {"started": True, "pool": pool_id, "old": "/dev/sda1", "new": "/dev/sdd", "kind": "free"}

        def finish_spare_copy(self, pool_id, failing, spare, old="", new=""):
            state.finished.append((pool_id, failing, spare, old, new))
            return state.finish

    idents = {d: {"serial": s, "model": "M", "fstype": "", "pttype": ""} for d, s in
              (("sda", "OLD1"), ("sdb", "GOOD2"), ("sdc", "NEW3"), ("sdd", "CHK4"), ("sde", "TINY5"))}  # fmt: skip
    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", Adapter)
    monkeypatch.setattr(
        "backend.services.drive_check.kernel_name", lambda dev, *_a, **_kw: dev if dev in idents else None
    )
    monkeypatch.setattr("backend.services.drive_check.size_bytes", lambda dev: G8)
    monkeypatch.setattr("backend.services.drive_check.parts", lambda dev: [dev, f"{dev}1"])
    monkeypatch.setattr("backend.services.drive_check.temperature", lambda dev: state.temps.get(dev))
    monkeypatch.setattr("backend.services.drive_check.active", lambda: {})
    monkeypatch.setattr("backend.services.drive_check.results", lambda: {})
    monkeypatch.setattr("backend.services.drive_burn_in.running_devs", lambda: [])
    monkeypatch.setattr("backend.services.drive_burn_in.certificates", lambda: state.certs)
    monkeypatch.setattr("backend.services.drive_write_pass.identities", lambda: idents)
    monkeypatch.setattr("backend.services.edition_features.state", lambda feature, where="": "check")
    monkeypatch.setattr(
        "backend.services.drive_replace_guide.bay_of",
        lambda dev: {"kind": "bay", "slot": {"sda": 3, "sdd": 6}.get(dev, 1), "label": "", "mapped": True},
    )
    monkeypatch.setattr(Z_STATE.smart, "verdicts", {"sda": {"verdict": "soon", "score": 45, "summary": "Sectors grew"}})
    return state


def _send(box):
    return lambda **kw: box.sent.append(kw)


@pytest.mark.parametrize(
    ("record", "expect"),
    [
        ({"verdict": "now"}, True),
        ({"verdict": "soon"}, True),
        ({"verdict": "watch", "score": 30}, True),
        ({"verdict": "watch", "score": 31}, False),
        ({"verdict": "ok", "risk_band": "very_high"}, True),
        ({"verdict": "ok", "risk_band": "high", "score": 90}, False),
        ({"verdict": "ok", "score": True}, False),
        (None, False),
    ],
)
def test_which_drives_count_as_failing(record, expect):
    assert sc.failing(record) is expect


def test_a_failing_drive_is_offered_its_spares_checked_first(box):
    view = sc.offer("sda")
    assert view["offered"] is True and view["why_not"] == "", view["why_not"]
    assert [s["serial"] for s in view["spares"]] == ["CHK4", "NEW3"]  # the small one does not fit
    assert view["spares"][0]["checked"] is True and view["spares"][0]["checked_at"] == 1_764_633_600
    assert view["spares"][1]["checked"] is False and view["spares"][0]["bay"]["slot"] == 6
    assert view["pool"]["id"] == "tank" and view["redundancy"]["key"] == "one_left" and view["bay"]["slot"] == 3
    assert view["reason"]["summary"] == "Sectors grew" and view["auto"] is False and view["edition"] == "check"
    # a two-way mirror: the drive holds all 24 GiB, no more than its own 8 GiB, at a spinning drive's speed
    assert view["estimate_secs"] == int(G8 / sc.GUESS_BPS[True])


def test_a_later_return_certificate_makes_a_spare_unchecked(box):
    box.certs["CHK4"] = [{"result": "return", "ended": 2}, {"result": "ready", "ended": 1}]
    assert all(not s["checked"] for s in sc.offer("sda")["spares"])


def test_the_estimate_uses_the_speed_measured_on_the_drives(box, monkeypatch):
    runs = {"OLD1": [{"state": "finished", "started": 0, "ended": 100, "read_bytes": 100 * 50e6}]}
    monkeypatch.setattr("backend.services.drive_check.results", lambda: runs)
    assert sc.offer("sda")["estimate_secs"] == int(G8 / 50e6)
    pool = types.SimpleNamespace(fs_profile="raidz1", used_bytes=30 * G8)
    assert sc.share_bytes(pool, "zfs", 4, 100 * G8) == 10 * G8
    assert sc.share_bytes(types.SimpleNamespace(fs_profile="", used_bytes=8), "btrfs", 2, 0) == 4
    assert sc.share_bytes(pool, "md", 4, 7) == 7  # an array copies the whole drive


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda b: setattr(b, "managed", False), "unmanaged"),
        (lambda b: setattr(b.pool, "members", []), "no_pool"),
        (lambda b: setattr(b.pool, "read_only", True), "read_only"),
        (lambda b: setattr(b.pool, "locked", True), "locked"),
        (lambda b: setattr(b.pool, "fs_type", "ext4"), "no_copy"),
        (lambda b: b.temps.update(sda=60), "hot"),
        (lambda b: setattr(b, "plan", _plan(can=False, why="encrypted")), "encrypted"),
        (lambda b: setattr(b, "plan", _plan(can=False, why="no_copy")), "no_copy"),
        (lambda b: setattr(b, "plan", _plan(busy="busy_scrub")), "busy_scrub"),
        (lambda b: setattr(b, "plan", _plan(busy="busy_balance")), "busy_balance"),
        (lambda b: setattr(b, "plan", _plan(progress={"running": True, "percent": 3.0})), "busy_rebuild"),
        (lambda b: setattr(b, "plan", _plan(fs="md", complete=False)), "incomplete"),
        (lambda b: setattr(b, "plan", _plan(spares=[])), "no_spare"),
        (lambda b: b.plan["members"][0].update(state="FAULTED"), "gone"),
        (lambda b: b.plan["members"][0].update(serial="ELSE"), "no_member"),
    ],
)
def test_why_it_is_not_offered(box, change, why):
    change(box)
    view = sc.offer("sda")
    assert view["offered"] is False and view["why_not"] == why


def test_a_healthy_drive_or_one_beside_another_nas_is_not_offered(box, monkeypatch):
    assert sc.offer("sdb")["why_not"] == "healthy"
    monkeypatch.setattr("backend.services.edition_features.state", lambda feature, where="": "host")
    assert sc.offer("sda")["why_not"] == "unmanaged"
    with pytest.raises(LookupError):
        sc.offer("sdz")


def test_an_adapter_that_cannot_say_leaves_it_unoffered(box, monkeypatch):
    from backend.hardware import pal_storage

    def broken(self, pool_id):
        raise RuntimeError("the door is down")

    monkeypatch.setattr(type(pal_storage.get_storage_platform()), "spare_plan", broken)
    assert sc.offer("sda")["why_not"] == "no_status"


def test_a_spare_under_a_new_drive_check_is_not_offered(box, monkeypatch):
    monkeypatch.setattr("backend.services.drive_burn_in.running_devs", lambda: ["sdd"])
    assert [s["serial"] for s in sc.offer("sda")["spares"]] == ["NEW3"]


def test_an_unchecked_spare_needs_the_warning_confirmed(box):
    with pytest.raises(sc.Refused) as e:
        sc.start("tank", "OLD1", "NEW3", "admin")
    assert e.value.key == "unchecked" and box.started == []
    done = sc.start("tank", "OLD1", "NEW3", "admin", unchecked=True)
    assert box.started == [("tank", "OLD1", "NEW3")] and done["copy"]["checked"] is False
    assert sc.running_for("tank")["spare"] == "NEW3" and sc.copy_of("new3")["failing"] == "OLD1"
    # one copy per pool: a second is refused before the machine is asked
    with pytest.raises(sc.Refused) as e:
        sc.start("tank", "OLD1", "CHK4", "admin")
    assert e.value.key == "busy_rebuild" and len(box.started) == 1
    assert sc.copy_of("") is None


def test_the_start_is_refused_for_the_wrong_pool_spare_or_drive(box):
    for args, key in (
        (("other", "OLD1", "CHK4"), "no_member"),
        (("tank", "OLD1", "TINY5"), "no_spare"),
        (("tank", "NOBODY", "CHK4"), "no_member"),
        (("tank", "GOOD2", "CHK4"), "healthy"),
    ):
        with pytest.raises(sc.Refused) as e:
            sc.start(*args, who="admin")
        assert e.value.key == key, args
    assert box.started == []


def test_a_refusal_on_the_machine_is_passed_on(box, monkeypatch):
    from backend.hardware import pal_storage

    adapter = pal_storage.get_storage_platform()
    monkeypatch.setattr(
        type(adapter),
        "copy_to_spare",
        lambda self, *a: {"started": False, "why": "not_empty", "message": "Written on."},
    )
    with pytest.raises(sc.Refused) as e:
        sc.start("tank", "OLD1", "CHK4", "admin")
    assert e.value.key == "not_empty" and str(e.value) == "Written on." and sc.running_for("tank") is None


def test_kiboto_copies_by_itself_only_when_turned_on_for_now_and_a_checked_spare(box):
    assert sc.auto_on() is False  # off by default
    assert sc.tell_offers(now=1000.0, send=_send(box)) == ["OLD1"]
    assert box.started == [] and box.sent[0]["text"]["title_key"] == "alert.spare_offer.title"
    sc.set_auto(True, "admin")
    Z_STATE.smart.verdicts["sda"]["verdict"] = "soon"  # "soon" is not "now": still only offered
    sc.tell_offers(now=1000.0 + 8 * DAY, send=_send(box))
    assert box.started == [] and box.sent[-1]["text"]["title_key"] == "alert.spare_offer.title"
    Z_STATE.smart.verdicts["sda"]["verdict"] = "now"
    box.certs = {}  # no checked spare: Kiboto does not use an unchecked one by itself
    sc.tell_offers(now=1000.0 + 16 * DAY, send=_send(box))
    assert box.started == []
    box.certs = {"CHK4": [{"result": "ready", "ended": 5}]}
    sc.tell_offers(now=1000.0 + 17 * DAY, send=_send(box))
    assert box.started == [("tank", "OLD1", "CHK4")]
    assert box.sent[-1]["text"]["title_key"] == "alert.spare_started.title"
    assert sc.running_for("tank")["auto"] is True and sc.running_for("tank")["by"] == sc.AUTO_WHO


def test_a_refused_copy_by_itself_falls_back_to_the_offer(box, monkeypatch):
    from backend.hardware import pal_storage

    sc.set_auto(True, "admin")
    Z_STATE.smart.verdicts["sda"]["verdict"] = "now"
    monkeypatch.setattr(
        type(pal_storage.get_storage_platform()),
        "copy_to_spare",
        lambda self, *a: {"started": False, "why": "busy_scrub"},
    )
    assert sc.tell_offers(now=1000.0, send=_send(box)) == ["OLD1"]
    assert box.sent[-1]["text"]["title_key"] == "alert.spare_offer.title"


def test_the_offer_is_told_once_a_week_per_drive_and_spare(box):
    send = _send(box)
    assert sc.tell_offers(now=1000.0, send=send) == ["OLD1"]
    assert sc.tell_offers(now=1000.0 + 6 * DAY, send=send) == []
    assert sc.tell_offers(now=1000.0 + 7 * DAY + 1, send=send) == ["OLD1"]
    box.certs = {"NEW3": [{"result": "ready", "ended": 1}]}  # another spare comes first now: told at once
    assert sc.tell_offers(now=1000.0 + 7 * DAY + 2, send=send) == ["OLD1"]
    assert len(box.sent) == 3 and box.sent[0]["text"]["params"]["spare"] == "CHK4"
    assert box.sent[2]["text"]["params"]["spare"] == "NEW3" and box.sent[0]["level"] == "warning"


def test_the_tick_waits_its_turn(box, monkeypatch):
    seen = []
    monkeypatch.setattr(sc, "follow", lambda now: seen.append(("follow", now)))
    monkeypatch.setattr(sc, "tell_offers", lambda now: seen.append(("offers", now)))
    monkeypatch.setitem(sc._tick, "at", 0.0)
    sc.tick(10_000.0)
    sc.tick(10_000.0 + sc.TICK_SECS - 1)
    assert seen == [("follow", 10_000.0), ("offers", 10_000.0)]


def test_the_end_is_told_once_with_the_bay_and_noted_in_both_histories(box):
    sc.start("tank", "OLD1", "CHK4", "admin")
    send = _send(box)
    assert sc.follow(now=2000.0, send=send) == []  # still running
    box.temps["sda"] = 60
    sc.follow(now=2100.0, send=send)
    sc.follow(now=2200.0, send=send)
    assert [m["text"]["title_key"] for m in box.sent] == ["alert.spare_hot.title"]  # once
    box.finish = {"ended": True, "joined": True, "old_out": True}
    done = sc.follow(now=3000.0, send=send)
    assert done[0]["state"] == "done" and sc.running_for("tank") is None
    end = box.sent[-1]["text"]
    assert end["msg_key"] == "alert.spare_done.msg" and end["params"]["bay"] == 3 and end["params"]["spare"] == "CHK4"
    assert sc.follow(now=3100.0, send=send) == [] and len(box.sent) == 2
    assert sc.offer("sda")["copy"]["state"] == "done"
    assert [e["text_key"] for e in sc.timeline_events("OLD1")] == ["spc.tl_started", "spc.tl_done"]
    assert [e["text_key"] for e in sc.timeline_events("CHK4")] == ["spc.tl_joined"]
    sc.follow(now=3000.0 + sc.DONE_KEPT + 1, send=send)
    assert sc.copies() == {}  # a finished copy leaves the pages after two weeks; the history stays
    assert sc.timeline_events("CHK4")


def test_the_pools_record_follows_only_once_the_spare_joined(box):
    sc.start("tank", "OLD1", "CHK4", "admin")
    row = sc.running_for("tank")
    assert (row["old_member"], row["new_member"], row["copy_uuid"]) == ("/dev/sda1", "/dev/sdd", "")
    sc.follow(now=2000.0, send=_send(box))
    assert box.finished[-1] == ("tank", "OLD1", "CHK4", "/dev/sda1", "/dev/sdd")  # the adapter swaps them once joined


def test_a_copy_that_stopped_is_told(box):
    sc.start("tank", "OLD1", "CHK4", "admin")
    box.finish = {"ended": True, "joined": False, "old_out": False}
    sc.follow(now=5000.0, send=_send(box))
    assert box.sent[-1]["text"]["title_key"] == "alert.spare_stopped.title"
    assert [e["text_key"] for e in sc.timeline_events("OLD1")][-1] == "spc.tl_stopped"


def test_a_copy_that_cannot_be_looked_at_is_looked_at_again_later(box, monkeypatch):
    from backend.hardware import pal_storage

    sc.start("tank", "OLD1", "CHK4", "admin")

    def down(self, *a, **k):
        raise RuntimeError("the door is down")

    monkeypatch.setattr(type(pal_storage.get_storage_platform()), "finish_spare_copy", down)
    assert sc.follow(now=5000.0, send=_send(box)) == [] and sc.running_for("tank") is not None


def test_a_drive_in_an_m2_slot_is_named_by_its_serial_at_the_end(box, monkeypatch):
    monkeypatch.setattr(
        "backend.services.drive_replace_guide.bay_of",
        lambda dev: {"kind": "m2", "slot": 1, "label": "", "mapped": True},
    )
    sc.start("tank", "OLD1", "CHK4", "admin")
    box.finish = {"ended": True, "joined": True, "old_out": True}
    sc.follow(now=7000.0, send=_send(box))
    assert box.sent[-1]["text"]["msg_key"] == "alert.spare_done.msg_nobay"


def test_a_hot_spare_end_says_to_replace_the_drive(box, monkeypatch):
    from backend.hardware import pal_storage

    monkeypatch.setattr(
        type(pal_storage.get_storage_platform()),
        "copy_to_spare",
        lambda self, *a: {"started": True, "old": "/dev/sda1", "new": "/dev/sde1", "kind": "hot_spare"},
    )
    sc.start("tank", "OLD1", "CHK4", "admin")
    box.finish = {"ended": True, "joined": True, "old_out": False}
    sc.follow(now=7000.0, send=_send(box))
    assert box.sent[-1]["text"]["msg_key"] == "alert.spare_done.msg_hot"


# --- the routes ------------------------------------------------------------------------------------
def _other(monkeypatch, scopes):
    monkeypatch.setattr(
        "backend.auth.get_current_session",
        lambda tok: {"user_id": "u_sam", "username": "sam", "role_id": "storage_admin", "scopes": scopes},
    )
    return {"Authorization": "Bearer x"}


def test_the_offer_route_reads_records_only(client, auth_headers, box):
    res = client.get("/api/drives/sda/copy-to-spare", headers=auth_headers)
    assert res.status_code == 200 and res.json()["offered"] is True
    assert client.get("/api/drives/sdz/copy-to-spare", headers=auth_headers).status_code == 404
    assert client.get("/api/drives/..%2Fx/copy-to-spare", headers=auth_headers).status_code in (404, 422)


@pytest.mark.real_confirmations
def test_starting_is_confirmed_naming_the_pool_and_both_serials(client, auth_headers, box):
    body = {"pool_id": "tank", "failing": "OLD1", "spare": "CHK4"}
    first = client.post("/api/drives/copy-to-spare", json=body, headers=auth_headers)
    asked = first.json()
    assert first.status_code == 428 and asked["action"] == "storage.drive.copy_to_spare" and box.started == []
    assert asked["target"] == "OLD1 (tank) → CHK4"

    def token():
        return client.post(
            "/api/confirmations", headers=auth_headers, json={"action": asked["action"], "target": asked["target"]}
        ).json()["token"]

    other = {**body, "spare": "NEW3", "unchecked": True}  # a token for one spare does not start another
    res = client.post("/api/drives/copy-to-spare", json=other, headers={**auth_headers, "X-Confirm-Token": token()})
    assert res.status_code == 428
    done = client.post("/api/drives/copy-to-spare", json=body, headers={**auth_headers, "X-Confirm-Token": token()})
    assert done.status_code == 200 and box.started == [("tank", "OLD1", "CHK4")]


def test_a_refused_start_says_why_in_the_readers_language(client, auth_headers, box):
    body = {"pool_id": "tank", "failing": "OLD1", "spare": "NEW3"}
    res = client.post("/api/drives/copy-to-spare", json=body, headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "spare_unchecked"


def test_starting_needs_storage_admin(client, monkeypatch, box):
    h = _other(monkeypatch, ["storage:read", "system:view"])
    body = {"pool_id": "tank", "failing": "OLD1", "spare": "CHK4"}
    assert client.post("/api/drives/copy-to-spare", json=body, headers=h).status_code == 403 and box.started == []


@pytest.mark.real_confirmations
def test_the_setting_is_off_by_default_an_administrators_and_confirmed_to_turn_on(client, auth_headers, monkeypatch):
    url = "/api/drives/spare-copy/settings"
    assert client.get(url, headers=auth_headers).json() == {"auto": False, "may_change": True}
    on = client.put(url, json={"auto": True}, headers=auth_headers)
    assert on.status_code == 428 and on.json()["action"] == "storage.drive.copy_to_spare_auto" and sc.auto_on() is False
    token = client.post(
        "/api/confirmations", headers=auth_headers, json={"action": "storage.drive.copy_to_spare_auto", "target": ""}
    ).json()["token"]
    on = client.put(url, json={"auto": True}, headers={**auth_headers, "X-Confirm-Token": token})
    assert on.json()["auto"] is True and sc.auto_on() is True
    assert client.put(url, json={"auto": False}, headers=auth_headers).json()["auto"] is False
    h = _other(monkeypatch, ["storage:admin", "storage:read", "system:view"])
    assert client.get(url, headers=h).json()["may_change"] is False
    assert client.put(url, json={"auto": False}, headers=h).status_code == 403


def test_the_guide_and_the_storage_dialog_show_the_same_copy(client, auth_headers, box, monkeypatch):
    sc.start("tank", "OLD1", "CHK4", "admin")
    monkeypatch.setattr("backend.services.drive_replace_guide.build", lambda dev: {"dev": dev, "pool": {"id": "tank"}})
    guide = client.get("/api/drives/sda/replace-guide", headers=auth_headers).json()
    assert guide["copy_offer"]["copy"]["spare"] == "CHK4" and guide["copy_offer"]["why_not"] == "busy_rebuild"
    monkeypatch.setattr(
        "backend.api.storage.get_storage_platform",
        lambda: types.SimpleNamespace(replace_plan=lambda pool_id: {"pool": pool_id, "progress": {"running": True}}),
    )
    plan = client.get("/api/storage/pools/tank/replace", headers=auth_headers).json()
    assert plan["spare_copy"]["failing"] == "OLD1" and plan["progress"]["running"] is True
    timeline = client.get("/api/drives/OLD1/timeline", headers=auth_headers).json()
    assert "spc.tl_started" in [e.get("text_key") for e in timeline["events"]]


def test_every_sentence_is_there_in_every_language():
    import json
    import re
    from pathlib import Path

    from backend.hardware.pal import spare_copy as pal

    root = Path(__file__).resolve().parent.parent
    refusals = set(pal.WHY) | {"unchecked", "healthy", "unmanaged", "no_pool", "no_serial", "hot", "failed"}
    actions = ("storage_drive_copy_to_spare", "storage_drive_copy_to_spare_auto")
    for lang in ("en", "de", "es", "fr", "zh"):
        text = (root / "frontend" / "src" / "locales" / f"{lang}.js").read_text(encoding="utf-8")
        keys = set(re.findall(r'^  "([^"]+)":', text, flags=re.M))
        missing = {f"srv.spare_{k}" for k in refusals} - keys
        missing |= {k for k in sc.ENGLISH if k not in keys}
        missing |= {f"confirm.{a}.{p}" for a in actions for p in ("title", "msg")} - keys
        assert not missing, (lang, sorted(missing))
        sent = json.loads((root / "backend" / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
        assert all(k in sent for k in sc.ENGLISH), lang  # the server's own copy, for the alerts


# --- an encrypted pool's copy whose start's answer was lost ---------------------------------------
U_OLD, U_KEEP, U_NEW = (f"{c * 8}-1111-2222-3333-444444444444" for c in "abc")


def _vault(note):
    from backend.hardware.pal import pool_registry

    pool_registry.record("vault", "btrfs", "raid1", "fs-uuid", ["/dev/mapper/kb-vault-0"], "/mnt/vault",
                         luks=[U_OLD, U_KEEP])  # fmt: skip
    pool_registry.set_luks_copy("vault", note)


def test_a_copy_the_pools_record_names_and_this_file_does_not_is_taken_up(box, monkeypatch, tmp_path):
    from backend.hardware.pal import pool_luks

    by_uuid = tmp_path / "by-uuid"
    by_uuid.mkdir()
    (tmp_path / "sda").write_text("")
    (by_uuid / U_OLD).symlink_to(tmp_path / "sda")
    monkeypatch.setattr(pool_luks, "BY_UUID", str(by_uuid))
    _vault({"slot": 0, "uuid": U_NEW, "old": U_OLD, "spare": "CHK4", "at": 1000})
    assert sc.orphans(1000 + sc.ORPHAN_SECS - 1) == []  # the door may still be starting it
    rows = sc.orphans(1000 + sc.ORPHAN_SECS)
    assert len(rows) == 1 and rows[0]["pool"] == "vault" and rows[0]["state"] == "running"
    assert (rows[0]["failing"], rows[0]["failing_dev"], rows[0]["spare"], rows[0]["copy_uuid"]) == (
        "OLD1",
        "sda",
        "CHK4",
        U_NEW,
    )
    send = _send(box)
    changed = sc.follow(now=5000.0, send=send)  # still copying: followed from now on
    assert [r["pool"] for r in changed] == ["vault"] and sc.running_for("vault")["taken_up"] is True
    assert box.finished[-1][:3] == ("vault", "OLD1", "CHK4") and not box.sent
    box.finish = {"ended": True, "joined": False, "old_out": False, "rolled_back": True}
    sc.follow(now=6000.0, send=send)
    assert box.sent[-1]["text"]["title_key"] == "alert.spare_stopped.title"
    assert sc.copies()["vault"]["state"] == "stopped"
    assert sc.orphans(7000.0) == []  # told once: this copy is known now


def test_a_note_without_its_drive_or_time_is_still_settled_and_a_known_copy_is_not(box, monkeypatch, tmp_path):
    from backend.hardware.pal import pool_luks

    monkeypatch.setattr(pool_luks, "BY_UUID", str(tmp_path / "none"))
    _vault({"slot": 0, "uuid": U_NEW, "old": U_OLD, "spare": "CHK4"})  # written before notes had a time
    row = sc.orphans(10.0)[0]
    assert (row["failing"], row["failing_dev"], row["started"]) == ("", "vault", 10.0)  # the old drive is gone
    _vault({"slot": 0, "uuid": U_NEW, "old": "not-one-of-its-drives", "spare": "CHK4"})
    assert sc.orphans(10.0)[0]["failing"] == ""
    sc._change(lambda s: s.setdefault("history", []).append({"pool": "vault", "copy_uuid": U_NEW}))
    assert sc.orphans(10.0) == []
    sc._change(lambda s: s.update(history=[], copies={"vault": {"pool": "vault", "state": "running"}}))
    assert sc.orphans(10.0) == []  # followed already
