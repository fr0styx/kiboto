"""A11-QA-15: the host door's contract is tested, not only faked.

- Every call site in backend/ that names a door operation by its literal name sends exactly that
  operation's arguments (a renamed argument passed every faked test and failed only on Kiboto OS).
- tests/door_helper.DoorFake, the stand-in that keeps the door's checks, refuses what the door would.
- storage.share_limit, storage.destroy_pool and storage.export_pool run through host_door.handle()
  with the door's own checks in front of a stand-in storage adapter (nothing real is touched).
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from backend.services import host_door
from tests.door_helper import DoorFake

ROOT = pathlib.Path(__file__).resolve().parents[1]
# the functions that send an operation to the door with its arguments as keywords: door.call and
# door.via themselves, and each module's small wrapper around them (they take (op, [here,] **args))
SENDERS = {"door.call", "door.via", "call", "_door", "_through_door", "_via", "_through", "repl"}
# vm_backup_plans.repl(op, job, **args) puts the job in first, and for a copy brought back from
# another machine the root service's record of that machine (remote_id_for)
EXTRA = {"repl": {"job"}, ("repl", "replication.bring_back"): {"job", "remote_id"}}
CONTROL = {"timeout", "sock"}  # door.call's own keywords, never sent


def _sites(root: pathlib.Path = ROOT):
    for path in sorted((root / "backend").rglob("*.py")):
        if path.name == "host_door.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            first, fn = node.args[0], ast.unparse(node.func)
            if fn in SENDERS and isinstance(first, ast.Constant) and first.value in host_door.OPERATIONS:
                yield path.relative_to(root), node, fn, first.value


def test_every_literal_door_call_sends_exactly_the_operations_arguments():
    wrong, checked, ops = [], 0, set()
    for where, node, fn, op in _sites():
        ops.add(op)
        if any(k.arg is None for k in node.keywords):
            continue  # **args passed on: checked where they are written
        checked += 1
        sent = {str(k.arg) for k in node.keywords} - CONTROL | EXTRA.get((fn, op), EXTRA.get(fn, set()))
        if sent != set(host_door.OPERATIONS[op].args):
            wrong.append(
                f"{where}:{node.lineno} {op} sends {sorted(sent)}, takes {sorted(host_door.OPERATIONS[op].args)}"
            )
    assert not wrong, "\n".join(wrong)
    # the scan really reads the call sites (a change in how they are written must not empty it)
    assert checked >= 200 and len(ops) >= 200


def test_the_scan_finds_a_renamed_argument(tmp_path):
    bad = tmp_path / "backend" / "bad.py"
    bad.parent.mkdir()
    bad.write_text('from backend import door\ndoor.call("storage.destroy_pool", pool="tank")\n', encoding="utf-8")
    found = [(op, sorted(str(k.arg) for k in n.keywords)) for _w, n, _f, op in _sites(tmp_path)]
    assert found == [("storage.destroy_pool", ["pool"])]
    assert {"pool"} != set(host_door.OPERATIONS["storage.destroy_pool"].args)


def test_the_fake_door_refuses_what_the_door_refuses():
    fake = DoorFake(lambda op, **a: "fine")
    assert fake("storage.destroy_pool", pool_id="tank") == "fine"
    for op, args in (
        ("storage.destroy_pool", {"pool": "tank"}),  # a renamed argument
        ("storage.destroy_pool", {"pool_id": "tank", "force": True}),  # one too many
        ("storage.share_limit", {"path": "/srv/a", "quota_bytes": "10"}),  # a number sent as text
        ("storage.no_such_thing", {}),
    ):
        from backend import door

        with pytest.raises(door.DoorError):
            fake(op, **args)
    assert len(fake.refused) == 4 and fake.calls == [("storage.destroy_pool", {"pool_id": "tank"})]


def test_the_fake_door_fails_the_test_even_when_the_code_swallows_the_refusal(door_fake):
    from backend.services import samba_host

    fake = door_fake(True)
    assert samba_host.remove("ana") is True
    assert fake.calls == [("samba.remove", {"name": "ana"})]


class _Adapter:
    def __init__(self):
        self.done = []

    def set_share_limit(self, path, quota_bytes=0, **_kw):
        self.done.append(("set_share_limit", path, quota_bytes))
        return {"quota": quota_bytes or None}

    def destroy_pool(self, pool_id, **_kw):
        self.done.append(("destroy_pool", pool_id))
        return {"status": "destroyed"}

    def export_pool(self, pool_id, force=False, pids=None, **_kw):
        self.done.append(("export_pool", pool_id, force, pids))
        return {"status": "exported"}


@pytest.fixture
def through(tmp_path, monkeypatch):
    from backend import config
    from backend.hardware import pal_storage

    store = tmp_path / "storage"
    (store / "photos").mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(store))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [])
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))
    adapter = _Adapter()
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda force_refresh=False, **_kw: adapter)

    def handle(op, **args):
        return host_door.handle({"op": op, "args": args}, 0)

    return handle, adapter, store


def test_share_limit_through_the_door(through, tmp_path):
    handle, adapter, store = through
    ok = handle("storage.share_limit", path=str(store / "photos"), quota_bytes=10 << 30)
    assert ok == {"ok": True, "result": {"quota": 10 << 30}}
    (tmp_path / "outside").mkdir()
    for args in (
        {"path": str(tmp_path / "outside"), "quota_bytes": 1},  # not a shared folder's place
        {"path": "relative/photos", "quota_bytes": 1},
        {"path": str(store / "photos"), "quota_bytes": -1},  # not a size
        {"path": str(store / "photos"), "quota_bytes": 1 << 61},
        {"path": str(store / "photos"), "quota_bytes": True},  # bool is not a number here
        {"path": str(store / "photos")},  # an argument missing
    ):
        assert handle("storage.share_limit", **args)["ok"] is False, args
    assert adapter.done == [("set_share_limit", str(store / "photos"), 10 << 30)]


def test_a_share_limit_on_the_system_disk_is_refused_in_the_door(through, monkeypatch):
    from backend.errors import SaidError

    handle, adapter, store = through

    def on_system(path):
        raise SaidError("Not on the system disk", "share_system_disk")

    monkeypatch.setattr(_Adapter, "_not_on_the_system_disk", staticmethod(on_system), raising=False)
    reply = handle("storage.share_limit", path=str(store / "photos"), quota_bytes=1)
    assert reply["ok"] is False and adapter.done == []


def test_destroy_and_export_pool_through_the_door(through):
    handle, adapter, _store = through
    assert handle("storage.destroy_pool", pool_id="tank") == {"ok": True, "result": {"status": "destroyed"}}
    assert handle("storage.export_pool", pool_id="tank", force=True, pids=[41, 42])["ok"] is True
    for op, args in (
        ("storage.destroy_pool", {"pool_id": "/mnt/tank"}),  # a path, not a pool's name
        ("storage.destroy_pool", {"pool_id": "../etc"}),
        ("storage.destroy_pool", {"pool": "tank"}),  # a renamed argument
        ("storage.export_pool", {"pool_id": "tank", "force": "yes", "pids": []}),
        ("storage.export_pool", {"pool_id": "tank", "force": False}),  # pids missing
    ):
        assert handle(op, **args)["ok"] is False, (op, args)
    assert adapter.done == [("destroy_pool", "tank"), ("export_pool", "tank", True, [41, 42])]
