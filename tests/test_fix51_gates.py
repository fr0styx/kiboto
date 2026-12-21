"""fix5-1: three findings of the 21 Dec trials.

1. Two light machines made at once on a ZFS pool with no <pool>/lxc yet: one used to be refused
   ("a folder of its own") because it saw the other's mountpoint before its mount.
2. An encrypted shared folder whose making stopped for a known reason answered 500, so the screen
   showed "Something went wrong" instead of the reason.
3. Friends' Kiboto: a friend's box was linked, asked and answered with only Manage several boxes on
   (peer_link checked either switch). Every friend operation now needs Friends' Kiboto's own switch;
   a household box's link still works on either."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import fsutil, runtime
from backend.errors import ApiError
from backend.services import fed_pairing, lxc_host, peer_link
from backend.services.lxc_rules import Refused
from backend.services.peer_link import LinkError
from tests.test_fed2_pairing import ADDR, A, B, Boxes, C


# --- 1. light machines: <pool>/lxc made once, whoever asks first ------------------------------------
class Zfs:
    """zfs as a stand-in: `zfs create` makes the mountpoint folder at once and mounts it a moment
    later (as the kernel does); a second create of the same dataset says "already exists"."""

    def __init__(self, pool: Path, mounts: Path, delay: float = 0.15):
        self.pool, self.mounts, self.delay = pool, mounts, delay
        self.made: set[str] = set()
        self.calls: list[list[str]] = []
        self.lock = threading.Lock()

    def mount(self, ds: str) -> None:
        with self.lock, self.mounts.open("a") as f:
            f.write(f"50 40 0:60 / {self.pool}/{ds.split('/', 1)[1]} rw - zfs {ds} rw\n")

    def __call__(self, cmd, timeout=120):
        self.calls.append(list(cmd))
        if cmd[:2] == ["zfs", "create"]:
            ds = cmd[2]
            with self.lock:
                if ds in self.made:
                    return SimpleNamespace(
                        returncode=1, stdout=f"cannot create '{ds}': dataset already exists", stderr=""
                    )
                self.made.add(ds)
            os.makedirs(f"{self.pool}/{ds.split('/', 1)[1]}", exist_ok=True)
            time.sleep(self.delay)  # the folder is there before the mount
            self.mount(ds)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if cmd[:2] == ["zfs", "get"]:
            return SimpleNamespace(returncode=0, stdout=f"{self.pool}/{cmd[-1].split('/', 1)[1]}\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


@pytest.fixture
def zfs(tmp_path, monkeypatch):
    pool = tmp_path / "tank"
    pool.mkdir()
    mounts = tmp_path / "mountinfo"
    mounts.write_text(f"40 1 0:50 / {pool} rw - zfs tank rw\n")
    monkeypatch.setattr(lxc_host, "MOUNTINFO", str(mounts))
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    root = str(tmp_path)
    monkeypatch.setattr(
        fsutil, "in_storage", lambda p: os.path.realpath(p) if os.path.realpath(p).startswith(root) else None
    )
    run = Zfs(pool, mounts)
    monkeypatch.setattr(lxc_host, "_run", run)
    return run


def test_two_light_machines_made_at_once_on_a_new_zfs_pool_both_get_their_disk(zfs):
    got: dict[str, object] = {}

    def make(name):
        try:
            got[name] = lxc_host.make_disk(name, str(zfs.pool))
        except (Refused, RuntimeError) as e:
            got[name] = e

    threads = [threading.Thread(target=make, args=(n,)) for n in ("web-1", "web-2")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    for name in ("web-1", "web-2"):
        assert got[name] == {"rootfs": f"{zfs.pool}/lxc/{name}", "backing": "zfs", "dataset": f"tank/lxc/{name}"}
    assert zfs.calls.count(["zfs", "create", "tank/lxc"]) == 1  # made once


def test_already_exists_is_success_and_its_mount_is_awaited(zfs, monkeypatch):
    """Another program made <pool>/lxc a moment ago: zfs says "already exists" and the mount follows."""
    zfs.made.add("tank/lxc")
    threading.Timer(0.3, zfs.mount, args=("tank/lxc",)).start()
    disk = lxc_host.make_disk("web-1", str(zfs.pool))
    assert disk["dataset"] == "tank/lxc/web-1" and ["zfs", "create", "tank/lxc"] in zfs.calls


def test_a_create_that_fails_otherwise_is_said_and_a_mount_that_never_comes_is_refused(zfs, monkeypatch):
    monkeypatch.setattr(lxc_host, "TOP_WAIT", 0.3)
    zfs.made.add("tank/lxc")  # "already exists", but nothing ever mounts it
    with pytest.raises(Refused, match="folder of its own"):
        lxc_host.make_disk("web-1", str(zfs.pool))

    def broken(cmd, timeout=120):
        return SimpleNamespace(returncode=1, stdout="cannot create 'tank/lxc': out of space", stderr="")

    monkeypatch.setattr(lxc_host, "_run", broken)
    with pytest.raises(RuntimeError, match="out of space"):
        lxc_host.make_disk("web-2", str(zfs.pool))


# --- 2. encrypted shared folders: the reason, never a bare 500 -------------------------------------
@pytest.mark.parametrize(
    ("raised", "status", "key", "said"),
    [
        (("no_tool", "This server has no gocryptfs, so it can't encrypt shared folders."), 409, "no_tool", "gocryptfs"),
        (("failed", "The encrypted folder couldn't be made: forced"), 409, "failed", "forced"),
        (ValueError("Use at least 12 characters."), 400, "invalid", "12 characters"),
        (KeyError("Vault"), 409, "failed", "no longer waiting"),
        (OSError(13, "Permission denied", "/mnt/storage/tank/.kiboto-crypt/Vault"), 409, "failed", "Permission denied"),
        (RuntimeError("the folder could not be handed over"), 409, "failed", "handed over"),
    ],
)
def test_a_making_that_stops_says_its_reason(monkeypatch, raised, status, key, said):
    from backend.api import encrypted_shares as api
    from backend.services import encrypted_shares as es

    error = es.EncryptedShareError(raised[1], raised[0]) if isinstance(raised, tuple) else raised

    def create(name, password, quota):
        raise error

    gone: list[str] = []
    monkeypatch.setattr(es, "create", create)
    monkeypatch.setattr(es, "abandon", gone.append)
    adapter = SimpleNamespace(delete_share=lambda name: gone.append("share:" + name))
    with pytest.raises(ApiError) as e:
        api.finish(adapter, {"name": "Vault", "password": "correct horse battery", "quota_bytes": 0})
    assert e.value.status_code == status and e.value.error == f"encshare_{key}"
    assert said in e.value.detail and e.value.detail.startswith("The encrypted shared folder was not made")
    assert "correct horse" not in e.value.detail and "/mnt/storage" not in e.value.detail  # no secret, no path
    assert gone == ["Vault", "share:Vault"]  # taken off as before


def test_a_4xx_reason_is_shown_as_written():
    """A 500 is told as "Something went wrong" (errors._hide_internal); the 4xx keeps its sentence."""
    from backend import errors

    said = "The encrypted shared folder was not made: forced"
    assert errors._hide_internal(409, said, {}) == said
    assert errors._hide_internal(500, said, {}) == errors.GENERIC_500  # what the trial saw before


# --- 3. Friends' Kiboto: friend operations need their own switch ------------------------------------
class Households(Boxes):
    """fed-2's three boxes, each with its own Manage several boxes switch too."""

    def __init__(self, tmp_path, monkeypatch):
        monkeypatch.setattr(peer_link, "BOXES_FILE", peer_link.BOXES_FILE)
        self.dirs = {b: tmp_path / b for b in (A, B, C)}
        super().__init__(tmp_path, monkeypatch)

    def be(self, who):
        super().be(who)
        peer_link.BOXES_FILE = str(self.dirs[who] / "boxes.json")

    def switches(self, who, friends, several):
        here = self.me
        self.be(who)
        os.makedirs(self.dirs[who], exist_ok=True)
        peer_link.set_switch(friends)
        Path(peer_link.BOXES_FILE).write_text('{"enabled": %s}' % ("true" if several else "false"))
        self.be(here)


@pytest.fixture
def homes(tmp_path, monkeypatch):
    return Households(tmp_path, monkeypatch)


def _off(fn, *args, **kw):
    with pytest.raises(LinkError) as e:
        fn(*args, **kw)
    assert e.value.key == "off", (fn, e.value.key)


def _household_link(homes, a, c):
    """A household link (a pair made with a code), as fleet.link_up makes it."""
    homes.be(a)
    private, offered = peer_link.offer(c)
    rec = {"path": peer_link.CALL_PATH, "grants": ["household"], "origin": "fleet"}
    homes.be(c)
    said = peer_link.answer(a, offered, b"b" * 32, b"p" * 32, name="attic", url=f"http://{ADDR[a]}:8095", **rec)
    homes.be(a)
    peer_link.finish(
        c, private, offered, said, b"b" * 32, b"p" * 32, name="garage", url=f"http://{ADDR[c]}:8095", **rec
    )


def test_with_only_several_boxes_on_every_friend_operation_is_refused(homes):
    homes.pair(A, B)  # friends, both switches of Friends' Kiboto on
    homes.on(C)
    homes.be(C)
    invite_from_c = fed_pairing.make_invite("sam")["invite"]
    private_c, offer_c = peer_link.offer(A)  # C asks A for a link (a renew-like offer)
    homes.be(A)
    homes.switches(A, friends=False, several=True)  # A: Manage several boxes only
    assert peer_link.enabled() and not peer_link.friends_enabled()
    friend = peer_link.link(B)
    assert friend["origin"] == "friend"

    # pairing as a friend
    _off(fed_pairing.make_invite, "sam")
    _off(fed_pairing.join, invite_from_c, "sam")
    _off(fed_pairing.confirm, B, True, "sam")
    _off(fed_pairing.answer_pair, {"v": 1}, "100.64.0.2")
    _off(
        peer_link.answer,
        C,
        offer_c,
        b"b" * 32,
        b"p" * 32,
        name="garage",
        url="http://x",
        path="/p",
        grants=[],
        origin="friend",
    )
    _off(peer_link.keep_link, C, offer_c["box_pub"], b"k" * 32, name="g", url="u", path="p", grants=[], origin="friend")
    _off(
        peer_link.finish,
        C,
        private_c,
        offer_c,
        {"v": 1, "box_id": C},
        b"b" * 32,
        b"p" * 32,
        name="g",
        url="u",
        path="p",
        grants=[],
        origin="friend",
    )
    # renewing, more trust (sharing, backups), unpairing
    _off(fed_pairing.renew, B, "sam")
    _off(peer_link.offer, B)
    _off(fed_pairing.set_trust, B, ["sharing", "backups"], "sam")
    _off(fed_pairing.unpair, B, "sam")
    # what the friend's box may ask for, by each op that exists (fleet.summary, fleet.buddy = backup
    # space, fleet.unpair, fed.*, hello, rekey, box_key): this box neither asks nor answers it
    for op in sorted(peer_link.OPS):
        _off(peer_link.call, B, op)
    for op in ("fed.paired", "fed.unpair", "fed.renew"):
        _off(peer_link.OPS[op][0], B, {}, friend)
    homes.be(B)  # B (Friends' Kiboto on) asks A: refused there, as "off"
    for op in sorted(peer_link.OPS):
        with pytest.raises(LinkError) as e:
            peer_link.call(A, op)
        assert e.value.key == "off", op
    homes.be(A)
    # the hourly looks leave a friend's box alone
    called: list[str] = []
    assert peer_link.rekey_due(time.time() + 10 * peer_link.REKEY_SECS, send=lambda u, b: called.append(u) or {}) == 0
    peer_link.update(B, key_told=False)
    assert peer_link.tell_new_key_due(send=lambda u, b: called.append(u) or {}) == 0 and called == []
    # nothing changed: the friend's box is still linked as it was
    assert peer_link.link(B)["grants"] == [] and peer_link.linked(B)


def test_what_keeps_a_friend_out_works_while_friends_kiboto_is_off(homes):
    homes.pair(A, B)
    fed_pairing.set_trust(B, ["sharing"], "sam")
    made = fed_pairing.make_invite("sam")
    homes.switches(A, friends=False, several=True)
    assert fed_pairing.set_trust(B, [], "sam") == []  # giving less
    assert fed_pairing.withdraw(made["id"], "sam") is True
    assert fed_pairing.block(B, "sam") and not peer_link.linked(B)
    homes.switches(A, friends=False, several=False)
    assert fed_pairing.status()["blocked"]


def test_a_household_box_still_talks_with_only_several_boxes_on(homes):
    homes.switches(A, friends=False, several=True)
    homes.switches(C, friends=False, several=True)
    _household_link(homes, A, C)
    homes.be(A)
    assert peer_link.call(C, "hello")["name"] == "garage"
    homes.be(C)
    assert peer_link.call(A, "hello")["name"] == "attic"
    # and with both switches off, nothing at all, as before
    homes.switches(A, friends=False, several=False)
    _off(peer_link.call, A, "hello")


def test_the_routes_say_off_for_friend_operations(client, auth_headers, homes):
    homes.pair(A, B)
    homes.switches(A, friends=False, several=True)
    h = auth_headers
    for method, url, body in (
        ("post", "/api/federation/invites", {"current_password": "admin"}),
        ("post", "/api/federation/join", {"invite": "kbinv1:" + "A" * 20}),
        ("post", f"/api/federation/waiting/{B}", {"match": True}),
        ("post", f"/api/federation/friends/{B}/renew", None),
        ("delete", f"/api/federation/friends/{B}", None),
        ("put", f"/api/federation/friends/{B}/trust", {"grants": ["backups"], "current_password": "admin"}),
    ):
        r = getattr(client, method)(url, headers=h, **({"json": body} if body is not None else {}))
        assert r.status_code == 409 and r.json()["error"] == "fed_off", (url, r.text)
