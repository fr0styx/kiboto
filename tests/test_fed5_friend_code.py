"""Friends' Kiboto F5 (ADR 0028, decision 3): the friend backup code and restoring from a friend's box.

Three boxes live in one test: A (attic) gives space, B (cellar) backs up there and is then lost, C (loft)
is the household's new box, which holds nothing but the printed code. restic is a fake that keeps each
backup's keys and versions by its place, so B and C reach the same backup. Proven here: the code is
shown once and kept only sealed; it opens the backup on a new box with the friend's help (a restore
invite, the check numbers, then the code proven over the pairing's transcript); the friend's box never
gets the code or reads the backup; the lost box is blocked and loses its sign-in; files come back into a
new folder by default and never over a file already there; a new code replaces the old one's key (in the
next tidy window, as the friend's server only adds); and the code is in no command, environment, log,
security log, notification, file in the clear or answer of the API but the one that makes it."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
from pathlib import Path

import pytest

from backend import secret_box
from backend.services import (
    fed_backup,
    fed_backup_guest,
    fed_code,
    fed_pairing,
    fed_restore,
    fed_restore_host,
    offsite_backup,
    peer_link,
)
from backend.services.peer_link import LinkError
from tests.test_fed4_friend_backup import ADDR, NAMES, A, B, Boxes

C = "cccccccccccccccc"
FAMILY = "/mnt/user/Family"


class Restic:
    """restic as far as F5 uses it: backups kept by place (the tidy window's place is the same backup),
    each with its keys (by password) and versions; the friend's server only adds outside the tidy window."""

    def __init__(self):
        self.repos: dict[str, dict] = {}
        self.argv: list[list[str]] = []
        self.restored: list[list[str]] = []
        self.n = 0

    @staticmethod
    def place(location: str) -> str:
        return location.replace("/fed/v1/tidy/", "/fed/v1/backup/")

    def _id(self) -> str:
        self.n += 1
        return f"{self.n:08x}" * 8

    def run(self, repo, args, timeout=0, track=False, ok=(0,), on_line=None):
        self.argv.append(list(args))
        with open(offsite_backup._key_file(repo["id"]), encoding="utf-8") as f:
            password = f.read()
        place = self.place(repo["location"])
        if args[0] == "init":
            self.repos[place] = {"keys": {self._id(): password}, "snaps": []}
            return 0, "", ""
        found = self.repos.get(place)
        if found is None:
            raise offsite_backup.ResticError("Fatal: repository does not exist")
        mine = [k for k, pw in found["keys"].items() if pw == password]
        if not mine:
            raise offsite_backup.ResticError("Fatal: wrong password or no key found")
        return 0, self._do(found, mine[0], repo, args, on_line), ""

    def _do(self, found, mine, repo, args, on_line):  # noqa: C901 (one fake command per branch)
        if args[:2] == ["cat", "config"]:
            return "{}"
        if args[:2] == ["key", "list"]:
            return json.dumps([{"id": k, "current": k == mine, "hostName": "x"} for k in found["keys"]])
        if args[:2] == ["key", "add"]:
            with open(args[args.index("--new-password-file") + 1], encoding="utf-8") as f:
                found["keys"][self._id()] = f.read()
            return ""
        if args[:2] == ["key", "remove"]:
            if "/fed/v1/tidy/" not in repo["location"]:
                raise offsite_backup.ResticError("Fatal: server response unexpected: 403 Forbidden (append-only)")
            found["keys"].pop(args[2], None)
            return ""
        if args[0] == "backup":
            folder = args[-1]
            files = {}
            for name in os.listdir(folder):
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    files[f"{folder}/{name}"] = f.read()
            tags = [args[i + 1] for i, a in enumerate(args) if a == "--tag"]
            found["snaps"].append(
                {"id": self._id(), "time": "2026-12-20T01:00:00Z", "paths": [folder], "tags": tags, "files": files}
            )
            return ""
        if args[0] == "snapshots":
            want = {args[i + 1] for i, a in enumerate(args) if a == "--tag"}
            rows = [s for s in found["snaps"] if not want or want & set(s["tags"])]
            return json.dumps([{k: v for k, v in s.items() if k != "files"} for s in rows])
        if args[0] == "dump":
            snap = next(s for s in found["snaps"] if s["id"] == args[1])
            return snap["files"][args[2]]
        if args[0] == "restore":
            self.restored.append(list(args))
            if on_line:
                on_line('{"message_type":"status","percent_done":1}')
            return ""
        raise AssertionError(f"restic {args} is not faked")


class Three(Boxes):
    """A, B and C; each box keeps its own backups, keys and code (`be` switches)."""

    def __init__(self, tmp_path, monkeypatch):
        monkeypatch.setitem(ADDR, C, "100.64.0.3")
        monkeypatch.setitem(NAMES, C, "loft")
        monkeypatch.setattr(fed_code, "CODE_FILE", fed_code.CODE_FILE)
        monkeypatch.setattr(offsite_backup, "SETTINGS_DIR", offsite_backup.SETTINGS_DIR)
        self.base = tmp_path
        super().__init__(tmp_path, monkeypatch)
        self.dirs[C] = tmp_path / C
        self.restic = Restic()
        monkeypatch.setattr(offsite_backup, "_run_full", self.restic.run)
        monkeypatch.setattr(offsite_backup, "host_id", lambda: f"kiboto-{self.me[:4]}")
        self.be(A)

    def be(self, who):
        super().be(who)
        d = self.dirs[who]
        fed_code.CODE_FILE = str(d / "federation" / "friend_code.json")
        offsite_backup.REPOS_FILE = str(d / "offsite_repos.json")
        offsite_backup.KEY_DIR = str(d / "offsite_keys")
        offsite_backup.SETTINGS_DIR = str(d / "offsite-settings")

    def backing_up(self):
        """A gives B space; B backs up there (one version of the Family folder)."""
        self.be(A)
        fed_backup.give(B, 10, "tank", None, 0, False, "sam")
        self.be(B)
        fed_backup_guest.start(A, [FAMILY], apps=False, window=None, mbit=0, actor="den")
        rid = fed_backup_guest.repo_id(A)
        offsite_backup.init(rid)
        place = Restic.place(offsite_backup.get_repo(rid)["location"])
        self.restic.repos[place]["snaps"].append(
            {"id": "ab" * 32, "time": "2026-12-21T02:00:00Z", "paths": [FAMILY], "tags": ["kiboto"], "files": {}}
        )
        return rid

    def restore_pairing(self):
        """A makes a restore invite for B's backup; C takes it; both owners confirm. Ends on C."""
        self.be(A)
        text = fed_restore_host.restore_invite(B, "sam")["invite"]
        self.be(C)
        peer_link.set_switch(True)
        shown = fed_restore.take(text, "den")
        self.be(A)
        fed_pairing.confirm(C, True, "sam")
        self.be(C)
        fed_pairing.confirm(A, True, "den")
        return shown

    def everything_written(self) -> str:
        """Every file of the three boxes, as text."""
        out = []
        for root, _dirs, files in os.walk(self.base):
            for name in files:
                with open(os.path.join(root, name), "rb") as f:
                    out.append(f.read().decode("utf-8", "replace"))
        return "\n".join(out)


@pytest.fixture
def three(tmp_path, monkeypatch):
    for mod in (fed_backup, fed_backup_guest, fed_code, fed_restore):  # the work runs at once, in the test
        monkeypatch.setattr(mod, "_spawn", lambda target, name, *args: target(*args))
    b = Three(tmp_path, monkeypatch)
    b.pair()
    return b


def _made(three) -> str:
    three.backing_up()
    return fed_code.make("den")["code"]


# --- the code as text ----------------------------------------------------------------------------------
def test_the_code_is_160_bits_in_groups_with_a_check():
    raw = bytes(range(20))
    text = fed_code.text_of(raw)
    assert re.fullmatch(r"([0-9A-HJKMNP-TV-Z]{4}-){8}[0-9A-HJKMNP-TV-Z]{4}", text)
    assert fed_code.parse(text) == raw
    assert fed_code.parse(" " + text.lower().replace("-", " ") + " ") == raw
    sloppy = text.replace("0", "O").replace("1", "I")
    assert fed_code.parse(sloppy) == raw
    groups = text.split("-")
    wrong = "-".join([groups[1], groups[0], *groups[2:]])
    for bad in ("", "ABCD", text[:-1], wrong, text.replace(groups[0], "UUUU")):
        with pytest.raises(LinkError) as e:
            fed_code.parse(bad)
        assert e.value.key == "bad_code"


def test_each_friend_gets_its_own_keys_from_one_code():
    raw = b"\x07" * 20
    assert fed_code.restic_password(raw, A) != fed_code.restic_password(raw, C)
    assert fed_code.find_id(raw, A) != fed_code.find_id(raw, C) and len(fed_code.find_id(raw, A)) == 32
    assert fed_code.proof_key(raw, A) not in (fed_code.proof_key(raw, C), raw)
    mac = fed_code.claim_mac(fed_code.proof_key(raw, A), "aa", C)
    assert mac != fed_code.claim_mac(fed_code.proof_key(raw, A), "ab", C)  # another pairing: another proof
    assert mac != fed_code.claim_mac(fed_code.proof_key(raw, A), "aa", B)  # another box: another proof


# --- making the code -------------------------------------------------------------------------------------
def test_no_code_while_off_or_without_a_backup_to_a_friend(three):
    three.be(C)
    with pytest.raises(LinkError) as e:
        fed_code.make()
    assert e.value.key == "off"
    three.be(B)
    with pytest.raises(LinkError) as e:
        fed_code.make()
    assert e.value.key == "no_backup"
    assert fed_code.status() == {"made": False, "made_at": None, "written": False, "can_make": False, "friends": []}
    assert fed_code.hourly() == 0 and not os.path.exists(fed_code.CODE_FILE)  # nothing on upgrade
    with pytest.raises(LinkError) as e:
        fed_code.written()
    assert e.value.key == "no_code"


def test_making_the_code_sets_it_up_at_the_friends_box(three, caplog):
    caplog.set_level(logging.DEBUG)
    rid = three.backing_up()
    made = fed_code.make("den")
    code = made["code"]
    assert made["box"] == "cellar" and made["fingerprint"].startswith("kb-")
    assert made["friends"] == [{"name": "attic", "fingerprint": made["friends"][0]["fingerprint"]}]
    raw = fed_code.parse(code)
    # B: the code's key in the backup beside its own; the backup's own key kept in it once
    place = Restic.place(offsite_backup.get_repo(rid)["location"])
    keys = three.restic.repos[place]["keys"]
    assert sorted(keys.values()) == sorted([offsite_backup.recovery_key(rid), fed_code.restic_password(raw, A)])
    kept = [s for s in three.restic.repos[place]["snaps"] if fed_code.KEY_TAG in s["tags"]]
    assert len(kept) == 1 and list(kept[0]["files"].values()) == [offsite_backup.recovery_key(rid)]
    assert not os.path.exists(os.path.join(offsite_backup.SETTINGS_DIR, f"{rid}-key"))  # gone again here
    assert [v["paths"] for v in offsite_backup.snapshots(rid)] == [[FAMILY]]  # the kept key is no version
    rec = fed_backup_guest.record(A)
    assert rec["code_gen"] == 1 and rec["key_copied"] and rec["code_key"] in keys
    st = fed_code.status()
    assert st["made"] and not st["written"] and st["friends"] == [{"peer": A, "name": "attic", "ready": True}]
    # A: the lookup id and the proof key (sealed); never the code
    three.be(A)
    given = fed_backup.given(B)
    assert given["code_find"] == fed_code.find_id(raw, A) and secret_box.is_sealed(given["code_proof"])
    assert base64.b64decode(secret_box.unseal(given["code_proof"])) == fed_code.proof_key(raw, A)
    assert fed_restore_host.status() == {B: {"name": "cellar", "code": True, "code_at": given["code_at"]}}
    # the code: nowhere in the clear, in no command, log or security log
    three.be(B)
    assert secret_box.is_sealed(json.loads(Path(fed_code.CODE_FILE).read_text())["code"])
    for text in (code, code.replace("-", ""), fed_code.restic_password(raw, A)):
        assert text not in three.everything_written()
        assert text not in json.dumps(three.restic.argv) and text not in caplog.text
        assert text not in json.dumps(three.audit) and text not in json.dumps(three.told, default=str)
    assert code not in json.dumps(fed_code.status())
    # the same code again: nothing more to do
    assert fed_code.set_up(A) and len(keys) == 2


def test_written_down_stops_the_weekly_reminder(three):
    _made(three)
    now = time.time()
    assert fed_code.hourly(now) == 1 and len(three.told) == 1
    assert "written down" in three.told[0][0][1] and three.told[0][1]["level"] == "warning"
    fed_code.hourly(now + 3600)
    assert len(three.told) == 1  # once a week
    fed_code.hourly(now + fed_code.NAG_SECS + 1)
    assert len(three.told) == 2
    fed_code.written("den")
    fed_code.hourly(now + 3 * fed_code.NAG_SECS)
    assert len(three.told) == 2 and fed_code.status()["written"]


def test_not_set_up_until_the_backup_is_there(three, monkeypatch):
    three.backing_up()
    fed_backup_guest.set_fields(A, seeding=True)
    fed_code.make("den")
    assert fed_code.status()["friends"][0]["ready"] is False
    assert fed_code.set_up("ffffffffffffffff") is False
    fed_backup_guest.set_fields(A, seeding=False)
    three.away.add(A)  # the friend's box is away: tried again at the next look
    assert fed_code.set_up_all() == 0
    three.away.clear()
    assert fed_code.hourly() == 1 and fed_code.status()["friends"][0]["ready"]


def test_a_friend_that_refuses_the_code_keeps_no_new_key(three, monkeypatch):
    rid = three.backing_up()

    def refuse(peer, op, args):
        raise LinkError("refused", "No.")

    monkeypatch.setattr(peer_link, "call", refuse)
    fed_code.make("den")
    place = Restic.place(offsite_backup.get_repo(rid)["location"])
    keys = three.restic.repos[place]["keys"]
    rec = fed_backup_guest.record(A)
    assert len(keys) == 2 and rec["code_drop"] == [list(keys)[-1]] and not rec.get("code_key")
    assert not fed_code.status()["friends"][0]["ready"]  # the code's key goes in the next tidy window


def test_the_friends_box_refuses_a_proof_that_is_not_one(three):
    three.be(A)
    link = peer_link.link(B)
    assert fed_restore_host._op_code(B, {}, link)["reason"] == "not_given"  # no space given yet
    with pytest.raises(LinkError) as e:
        fed_restore_host.restore_invite(B)
    assert e.value.key == "not_given"
    fed_backup.give(B, 10, "tank", None, 0, False, "sam")
    assert fed_restore_host._op_code(B, {"find": "x", "proof": "y"}, link)["reason"] == "bad_code"
    assert fed_restore_host._op_code(B, {"find": "a" * 32, "proof": "!!"}, link)["reason"] == "bad_code"
    with pytest.raises(LinkError) as e:
        fed_restore_host.restore_invite(B)
    assert e.value.key == "no_code"


# --- a new code ------------------------------------------------------------------------------------------
def test_a_new_code_replaces_the_old_key_in_the_tidy_window(three, monkeypatch):
    rid = three.backing_up()
    first = fed_code.parse(fed_code.make("den")["code"])
    second = fed_code.parse(fed_code.make("den")["code"])
    place = Restic.place(offsite_backup.get_repo(rid)["location"])
    keys = three.restic.repos[place]["keys"]
    assert fed_code.restic_password(second, A) in keys.values()
    assert fed_code.restic_password(first, A) in keys.values()  # the friend's server only adds
    rec = fed_backup_guest.record(A)
    assert rec["code_gen"] == 2 and len(rec["code_drop"]) == 1
    kept = [s for s in three.restic.repos[place]["snaps"] if fed_code.KEY_TAG in s["tags"]]
    assert len(kept) == 1  # the backup's own key is kept once
    three.be(A)
    assert fed_backup.given(B)["code_find"] == fed_code.find_id(second, A)
    three.be(B)
    monkeypatch.setattr(offsite_backup, "prune_at", lambda rid, loc: True)
    assert fed_backup_guest.tidy(A)
    assert fed_code.restic_password(first, A) not in keys.values() and len(keys) == 2
    assert fed_backup_guest.record(A)["code_drop"] == []
    fed_code.after_tidy(A, "rest:http://x/fed/v1/tidy/y/")  # nothing left to remove
    fed_code.after_tidy("ffffffffffffffff", "rest:http://x/")


# --- restoring on a new box --------------------------------------------------------------------------------
def test_a_new_box_brings_the_backup_back_with_the_code(three, caplog):
    caplog.set_level(logging.DEBUG)
    rid = three.backing_up()
    own_key = offsite_backup.recovery_key(rid)
    code = fed_code.make("den")["code"]
    shown = three.restore_pairing()
    assert shown["restore"] is True and shown["name"] == "attic"
    st = fed_restore.status()
    assert st["waiting"] == [{"peer": A, "name": "attic", "fingerprint": st["waiting"][0]["fingerprint"], "both": True}]
    got = fed_restore.claim(A, code, "den")
    # C: the backup is here, opened with the backup's own key (the settings copies open with it)
    assert got["repo"] == rid and got["versions"][0]["paths"] == [FAMILY] and got["name"] == "attic"
    assert offsite_backup.recovery_key(rid) == own_key
    repo = offsite_backup.get_repo(rid)
    assert repo["hour"] is None and repo["initialized"] and repo["restored_from_kit"]
    assert repo["location"].endswith(f"/fed/v1/backup/kbf{B[:8]}/")
    assert fed_backup_guest.record(A)["name"] == "attic" and fed_code.status()["written"]
    assert fed_code.status()["friends"] == [{"peer": A, "name": "attic", "ready": True}]
    assert fed_restore.status() == {"waiting": [], "found": [{"peer": A, "name": "attic", "repo": rid}]}
    assert not peer_link.link(A).get("restoring") and not peer_link.link(A).get("pair_said")
    # A: the space now belongs to C; B is blocked and its sign-in is gone; C may back up here
    three.be(A)
    assert fed_backup.given(B) is None and fed_backup.given(C)["short"] == B[:8]
    assert fed_backup.by_user(f"kbf{B[:8]}")[0] == C
    assert peer_link.link(B) is None and "backups" in peer_link.link(C)["grants"]
    assert not peer_link.link(C).get("restore_for")
    assert any(e[0] == "federation.restored" for e in three.audit)
    three.be(C)
    assert repo["rest_password"] != "" and offsite_backup.get_repo(rid)["rest_user"] == f"kbf{B[:8]}"
    # the lost box can never pair with A again
    three.be(B)
    with pytest.raises(LinkError):
        peer_link.call(A, "fbk.open", {})
    # the code: in no command, log or file in the clear (the friend's box never had it)
    for text in (code, code.replace("-", "")):
        assert text not in three.everything_written() and text not in json.dumps(three.restic.argv)
        assert text not in caplog.text and text not in json.dumps(three.audit)


def test_a_lost_box_still_paired_is_unpaired_and_blocked(three):
    three.backing_up()
    code = fed_code.make("den")["code"]
    three.restore_pairing()
    three.be(A)
    fp = peer_link.fingerprint(peer_link.link(B)["box_pub"])
    three.be(C)
    fed_restore.claim(A, code)
    three.be(A)
    assert fp in peer_link.blocked()


def test_a_box_already_unpaired_is_blocked_by_its_fingerprint(three):
    three.backing_up()
    code = fed_code.make("den")["code"]
    three.be(A)
    fp = peer_link.fingerprint(peer_link.link(B)["box_pub"])
    fed_backup.set_fields(B, fingerprint=fp)
    three.restore_pairing()
    three.be(A)
    links = json.loads(Path(peer_link.LINKS_FILE).read_text())
    links.pop(B, None)
    Path(peer_link.LINKS_FILE).write_text(json.dumps(links))  # unpaired already (the 30 days its backup is kept)
    three.be(C)
    fed_restore.claim(A, code)
    three.be(A)
    assert fp in peer_link.blocked() and fed_backup.given(C)["fingerprint"] != fp


def test_a_wrong_code_is_refused_and_five_end_the_restore(three):
    three.backing_up()
    fed_code.make("den")
    three.restore_pairing()
    with pytest.raises(LinkError) as e:
        fed_restore.claim(A, "not a code")
    assert e.value.key == "bad_code"
    other = fed_code.text_of(b"\x01" * 20)
    for _ in range(fed_restore_host.CLAIM_TRIES - 1):
        with pytest.raises(LinkError) as e:
            fed_restore.claim(A, other)
        assert e.value.key == "bad_code"
    three.be(A)
    assert peer_link.link(C)["claim_tries"] == 4 and peer_link.link(C)["restore_for"] == B
    three.be(C)
    with pytest.raises(LinkError):
        fed_restore.claim(A, other)
    three.be(A)
    assert not peer_link.link(C).get("restore_for") and fed_backup.given(B) is not None
    three.be(C)
    with pytest.raises(LinkError) as e:  # a plain friend now: no backup of its own there
        fed_restore.claim(A, other)
    assert e.value.key in ("not_allowed", "not_given")
    assert any(e[0] == "federation.restore_refused" for e in three.audit)


def test_a_restore_pairing_runs_out_after_a_day(three, monkeypatch):
    three.backing_up()
    code = fed_code.make("den")["code"]
    three.restore_pairing()
    three.be(A)
    peer_link.update(C, linked_at=time.time() - fed_restore_host.CLAIM_SECS - 5)
    three.be(C)
    with pytest.raises(LinkError) as e:
        fed_restore.claim(A, code)
    assert e.value.key == "expired"


def test_the_code_waits_for_both_owners_and_friends_kiboto(three):
    three.backing_up()
    code = fed_code.make("den")["code"]
    three.be(A)
    text = fed_restore_host.restore_invite(B, "sam")["invite"]
    three.be(C)
    with pytest.raises(LinkError) as e:
        fed_restore.claim(A, code)
    assert e.value.key == "off"
    peer_link.set_switch(True)
    with pytest.raises(LinkError) as e:
        fed_restore.claim(A, code)
    assert e.value.key == "not_found"
    fed_restore.take(text)
    with pytest.raises(LinkError) as e:
        fed_restore.claim(A, code)  # nobody pressed They match yet
    assert e.value.key in ("not_both", "not_found")


def test_a_plain_invite_never_claims_a_backup(three):
    three.backing_up()
    code = fed_code.make("den")["code"]
    three.be(A)
    text = fed_pairing.make_invite("sam")["invite"]
    three.be(C)
    peer_link.set_switch(True)
    fed_restore.take(text)
    three.be(A)
    fed_pairing.confirm(C, True, "sam")
    three.be(C)
    fed_pairing.confirm(A, True, "den")
    with pytest.raises(LinkError) as e:
        fed_restore.claim(A, code)
    assert e.value.key in ("not_allowed", "not_given")
    three.be(A)
    assert fed_backup.given(B) is not None and fed_backup.given(C) is None


def test_a_failed_connect_leaves_nothing_and_can_be_tried_again(three, monkeypatch):
    rid = three.backing_up()
    code = fed_code.make("den")["code"]
    three.restore_pairing()
    real = three.restic.run

    def away(repo, args, **k):
        raise offsite_backup.ResticError("Fatal: unable to open repository: connection refused")

    monkeypatch.setattr(offsite_backup, "_run_full", away)
    with pytest.raises(LinkError) as e:
        fed_restore.claim(A, code)
    assert e.value.key == "unreachable"
    with pytest.raises(KeyError):
        offsite_backup.get_repo(rid)
    assert fed_backup_guest.record(A) is None and not os.path.exists(offsite_backup._key_file(rid))
    monkeypatch.setattr(offsite_backup, "_run_full", real)
    assert fed_restore.claim(A, code)["repo"] == rid  # A already moved the space: fbk.open gives it


def test_without_the_kept_key_the_codes_key_stays(three, monkeypatch):
    rid = three.backing_up()
    raw = fed_code.parse(code := fed_code.make("den")["code"])
    place = Restic.place(offsite_backup.get_repo(rid)["location"])
    three.restic.repos[place]["snaps"] = [
        s for s in three.restic.repos[place]["snaps"] if fed_code.KEY_TAG not in s["tags"]
    ]
    three.restore_pairing()
    fed_restore.claim(A, code)
    assert offsite_backup.recovery_key(rid) == fed_code.restic_password(raw, A)


def test_a_box_with_its_own_code_keeps_it(three):
    three.backing_up()
    code = fed_code.make("den")["code"]
    three.restore_pairing()
    fed_code._keep(b"\x05" * 20, 7, time.time())  # C made a code of its own already
    fed_restore.claim(A, code)
    assert fed_code._raw() == b"\x05" * 20 and fed_backup_guest.record(A)["code_gen"] == 0


def test_the_sign_in_is_set_right_after_the_old_settings_came_back(three):
    from backend.services import federation

    rid = three.backing_up()
    old = offsite_backup.get_repo(rid)  # B's record of the backup, as its settings copy holds it
    code = fed_code.make("den")["code"]
    three.restore_pairing()
    fed_restore.claim(A, code)
    new = secret_box.unseal(offsite_backup.get_repo(rid)["rest_password"])
    assert new != secret_box.unseal(old["rest_password"])  # the lost box's sign-in no longer works
    assert fed_restore.hourly() == 0  # nothing to set right
    repos = offsite_backup._repos()
    repos[rid] = {**old, "hour": 4}
    offsite_backup._save(repos)  # the whole-box restore brought it back
    assert federation.backups_hourly(time.time()) >= 1
    repo = offsite_backup.get_repo(rid)
    assert secret_box.unseal(repo["rest_password"]) == new and repo["hour"] == 4 and repo["friend"] == A
    assert fed_restore.hourly(time.time() + fed_restore.RESYNC_SECS + 1) == 0  # only for 30 days
    three.away.add(A)
    repos[rid] = old
    offsite_backup._save(repos)
    assert fed_restore.hourly() == 0  # the friend's box is away: tried again at the next look


# --- bringing files back -----------------------------------------------------------------------------------
@pytest.fixture
def found(three, tmp_path, monkeypatch):
    """C found its backup on A; the version holds two folders, one of which is on C already."""
    rid = three.backing_up()
    live = tmp_path / "live"
    (live / "Family").mkdir(parents=True)
    place = Restic.place(offsite_backup.get_repo(rid)["location"])
    three.restic.repos[place]["snaps"][0]["paths"] = [str(live / "Family"), str(live / "Gone")]
    code = fed_code.make("den")["code"]
    three.restore_pairing()
    fed_restore.claim(A, code)
    share = tmp_path / "shares" / "Restores"
    share.mkdir(parents=True)
    from backend.services import app_catalog, shared_folders

    monkeypatch.setattr(app_catalog, "share_mounts", lambda: {"Restores": str(share), "Missing": "/nowhere"})
    roots = (str(share), str(live))
    monkeypatch.setattr(shared_folders, "in_a_shared_folder", lambda p: str(p).startswith(roots))
    monkeypatch.setattr(offsite_backup, "_target_fits", lambda target: None)
    monkeypatch.setattr(fed_restore.time, "strftime", lambda fmt, *a: "2026-12-22")  # one day for the whole test
    three.share, three.live = share, live
    return three


def test_files_come_back_into_a_new_folder_by_default(found):
    from backend.services.jobs import job_manager

    got = fed_restore.contents(A)
    assert got["shares"] == [{"name": "Restores", "path": str(found.share)}]
    sid = got["versions"][0]["full_id"]
    family = str(found.live / "Family")
    out = fed_restore.bring_back(A, sid[:8], [family, "/etc"], into=str(found.share))
    day = "2026-12-22"
    assert out["folders"] == [family] and out["target"] == str(found.share / f"Restored from attic {day}")
    args = found.restic.restored[-1]
    assert args[args.index("--target") + 1] == out["target"] and args[args.index("--include") + 1] == family
    assert job_manager.finished(out["job"])["status"] == "done"
    os.makedirs(out["target"], exist_ok=True)
    again = fed_restore.bring_back(A, sid, [family], "new", str(found.share))
    assert again["target"].endswith(f"{day} (2)")  # never into a folder that is there


def test_files_go_back_where_they_were_only_beside_what_is_there(found):
    from backend.services.jobs import job_manager

    sid = fed_restore.contents(A)["versions"][0]["full_id"]
    family, gone = str(found.live / "Family"), str(found.live / "Gone")
    out = fed_restore.bring_back(A, sid, [family, gone], "back")
    assert out["target"] == ""
    args = found.restic.restored[-1]
    assert args[:3] == ["restore", "--json", f"{sid}:{family}"] and args[-2:] == ["--overwrite", "never"]
    assert args[args.index("--target") + 1] == family
    done = job_manager.finished(out["job"])
    assert done["status"] == "done" and [r["path"] for r in done.get("skipped") or []] == [gone]
    from backend.api.jobs import JobOut

    JobOut.model_validate(done)  # the jobs list must still read the finished job (it once broke /api/jobs)


def test_bringing_back_refuses_what_it_cannot_do(found, monkeypatch):
    from backend.services.jobs import job_manager

    sid = fed_restore.contents(A)["versions"][0]["full_id"]
    family = str(found.live / "Family")
    for bad in (
        lambda: fed_restore.bring_back(A, sid, [family], "over"),
        lambda: fed_restore.bring_back(A, "zz", [family]),
        lambda: fed_restore.bring_back(A, "abcdef12", [family]),
        lambda: fed_restore.bring_back(A, sid, ["/etc"], into=str(found.share)),
        lambda: fed_restore.bring_back(A, sid, [family], into="/etc"),
        lambda: fed_restore.bring_back(A, sid, [family], into=str(found.share / ".." / "x")),
    ):
        with pytest.raises(ValueError):
            bad()
    with pytest.raises(LinkError):
        fed_restore.contents("ffffffffffffffff")
    with offsite_backup.held(fed_backup_guest.repo_id(A)):
        with pytest.raises(offsite_backup.BusyError):
            fed_restore.bring_back(A, sid, [family], into=str(found.share))

    def broken(*a, **k):
        raise offsite_backup.ResticError("Fatal: disk full")

    monkeypatch.setattr(offsite_backup, "restore", broken)
    out = fed_restore.bring_back(A, sid, [family], into=str(found.share))
    assert job_manager.finished(out["job"])["status"] == "error"


# --- after the install's key was replaced ------------------------------------------------------------------
def test_reseal_keeps_the_code_and_the_proofs(three):
    three.backing_up()
    code = fed_code.make("den")["code"]
    assert fed_code.reseal() == 1
    assert fed_code.text_of(fed_code._raw()) == code
    three.be(A)
    before = fed_backup.given(B)["code_proof"]
    assert fed_restore_host.reseal() == 2
    assert secret_box.unseal(fed_backup.given(B)["code_proof"]) == secret_box.unseal(before)
    three.be(C)
    assert fed_code.reseal() == 0 and fed_restore_host.reseal() == 0


# --- the routes ----------------------------------------------------------------------------------------------
def test_the_routes(client, auth_headers, monkeypatch):
    h = auth_headers
    monkeypatch.setattr(peer_link, "friends_enabled", lambda: False)
    assert client.get("/api/federation/restore", headers=h).json() == {"on": False}
    monkeypatch.setattr(peer_link, "friends_enabled", lambda: True)
    monkeypatch.setattr(fed_code, "status", lambda: {"made": True})
    monkeypatch.setattr(fed_restore_host, "status", lambda: {})
    monkeypatch.setattr(fed_restore, "status", lambda: {"waiting": [], "found": []})
    st = client.get("/api/federation/restore", headers=h).json()
    assert st == {"on": True, "code": {"made": True}, "given": {}, "waiting": [], "found": []}
    calls = []
    rec = lambda name, out=None: lambda *a: calls.append((name, a)) or (out or {"ok": name})  # noqa: E731
    monkeypatch.setattr(fed_code, "make", rec("make", {"code": "SECRET"}))
    monkeypatch.setattr(fed_code, "written", rec("written"))
    monkeypatch.setattr(fed_restore_host, "restore_invite", rec("invite"))
    monkeypatch.setattr(fed_restore, "take", rec("take"))
    monkeypatch.setattr(fed_restore, "claim", rec("claim"))
    monkeypatch.setattr(fed_restore, "contents", rec("contents"))
    monkeypatch.setattr(fed_restore, "bring_back", rec("bring_back"))
    base = "/api/federation"
    assert client.post(f"{base}/code", json={"current_password": "nope"}, headers=h).status_code == 403
    assert client.post(f"{base}/code", json={"current_password": "admin"}, headers=h).json() == {"code": "SECRET"}
    assert client.post(f"{base}/code/written", headers=h).json() == {"ok": True}
    assert client.post(f"{base}/restore/invites/{B}", json={"current_password": "nope"}, headers=h).status_code == 403
    assert client.post(f"{base}/restore/invites/{B}", json={"current_password": "admin"}, headers=h).status_code == 200
    assert client.post(f"{base}/restore/join", json={"invite": "kbinv1:abcdefgh"}, headers=h).status_code == 200
    code = fed_code.text_of(b"\x02" * 20)
    assert client.post(f"{base}/restore/{A}/claim", json={"code": code}, headers=h).status_code == 200
    assert client.post(f"{base}/restore/{A}/claim", json={"code": "short"}, headers=h).status_code == 422
    assert client.get(f"{base}/restore/{A}", headers=h).status_code == 200
    body = {"snapshot": "abcdef12", "folders": ["/mnt/user/x"], "place": "back"}
    assert client.post(f"{base}/restore/{A}/files", json=body, headers=h).status_code == 200
    assert client.post(f"{base}/restore/{A}/files", json={**body, "place": "over"}, headers=h).status_code == 422
    assert client.get(f"{base}/restore/nothex", headers=h).status_code == 422
    assert [c[0] for c in calls] == ["make", "written", "invite", "take", "claim", "contents", "bring_back"]
    assert calls[4][1][:2] == (A, code) and calls[6][1][:4] == (A, "abcdef12", ["/mnt/user/x"], "back")

    for exc, status in (
        (LinkError("bad_code", "No."), 400),
        (LinkError("no_code", "No."), 409),
        (offsite_backup.BusyError("busy"), 409),
        (offsite_backup.ResticError("away"), 502),
        (ValueError("Pick a version."), 400),
    ):

        def boom(*a, exc=exc):
            raise exc

        monkeypatch.setattr(fed_restore, "bring_back", boom)
        assert client.post(f"{base}/restore/{A}/files", json=body, headers=h).status_code == status
