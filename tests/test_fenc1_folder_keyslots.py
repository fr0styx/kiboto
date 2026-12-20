"""An encrypted shared folder's key and its slots (services/folder_keyslots.py)."""

import base64
import json
import logging

import pytest

from backend.services import folder_keyslots as ks

PASSWORD = "correct horse battery staple"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """The smallest Argon2id settings it allows: the same code, fast enough for tests."""
    monkeypatch.setattr(ks, "ARGON2", {"t": 1, "m": 8, "p": 1})


@pytest.fixture
def made():
    key, rk = ks.new_folder_key(), ks.new_recovery_key()
    return key, rk, ks.create("fam-1", key, PASSWORD, rk)


def test_the_password_and_the_recovery_key_each_open_it(made):
    key, rk, box = made
    assert len(key) == 32
    assert ks.unwrap(box, "fam-1", PASSWORD) == key
    assert ks.unwrap_slot(box, "fam-1", rk) == (key, "recovery")
    # as written down by hand: small letters, spaces instead of dashes
    assert ks.unwrap(box, "fam-1", rk.lower().replace("-", " ")) == key
    assert [s["kind"] for s in ks.slots(box)] == ["password", "recovery"]
    assert all(s["kdf"] == "argon2id" for s in ks.slots(box))


def test_a_wrong_password_or_key_opens_nothing(made):
    _key, rk, box = made
    for wrong in ("correct horse battery stapler", "", ks.new_recovery_key(), rk[:-1]):
        with pytest.raises(ks.WrongSecret):
            ks.unwrap(box, "fam-1", wrong)


def test_a_box_or_slot_moved_to_another_folder_opens_nothing(made):
    _key, _rk, box = made
    with pytest.raises(ks.WrongSecret):
        ks.unwrap(box, "fam-2", PASSWORD)
    other = ks.create("fam-2", ks.new_folder_key(), "another long password", ks.new_recovery_key())
    data, theirs = json.loads(box), json.loads(other)
    theirs["slots"][0] = data["slots"][0]  # our password slot put into their box
    with pytest.raises(ks.WrongSecret):
        ks.unwrap(json.dumps(theirs), "fam-2", PASSWORD)


@pytest.mark.parametrize("part", ["ct", "nonce", "id", "kind", "salt"])
def test_a_changed_box_gives_the_same_answer_as_a_wrong_password(made, part):
    _key, _rk, box = made
    data = json.loads(box)
    slot = data["slots"][0]
    if part in ("ct", "nonce"):
        raw = bytearray(base64.b64decode(slot[part]))
        raw[0] ^= 1
        slot[part] = base64.b64encode(bytes(raw)).decode()
    elif part == "salt":
        slot["kdf"]["salt"] = base64.b64encode(b"x" * 16).decode()
    elif part == "kind":
        slot["kind"] = "person"
    else:
        slot["id"] = "other"
    with pytest.raises(ks.WrongSecret) as e:
        ks.unwrap(json.dumps(data), "fam-1", PASSWORD)
    assert str(e.value) == str(ks.WrongSecret())


def test_versions_and_damage_are_told_apart_from_a_wrong_password(made):
    _key, _rk, box = made
    data = json.loads(box)
    with pytest.raises(ks.BadBox, match="newer Kiboto"):
        ks.unwrap(json.dumps({**data, "v": 2}), "fam-1", PASSWORD)
    for bad in ("", "{", "[]", json.dumps({**data, "token": "x"}), json.dumps({**data, "slots": []})):
        with pytest.raises(ks.BadBox):
            ks.unwrap(bad, "fam-1", PASSWORD)
    data["slots"][0]["kdf"]["name"] = "md5"
    with pytest.raises(ks.BadBox, match="doesn't know"):
        ks.unwrap(json.dumps(data), "fam-1", PASSWORD)


def test_a_box_asking_for_huge_settings_is_refused_before_any_work(made, monkeypatch):
    _key, _rk, box = made
    stretched = []
    monkeypatch.setattr(ks, "_stretch", lambda *a: stretched.append(a) or b"x" * 32)
    for k, v in (("m", 1 << 30), ("t", 1000), ("p", 0), ("t", "3")):
        data = json.loads(box)
        data["slots"][0]["kdf"][k] = v
        with pytest.raises(ks.BadBox):
            ks.unwrap(json.dumps(data), "fam-1", PASSWORD)
    assert stretched == []


def test_scrypt_slots_are_read_too(made):
    key, _rk, _box = made
    kdf = {"name": "scrypt", "salt": base64.b64encode(b"s" * 16).decode(), "log_n": 10, "r": 8, "p": 1}
    slot = {"id": "password", "kind": "password", "person": "", "kdf": kdf}
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    sealed = AESGCM(ks._stretch(PASSWORD, kdf)).encrypt(b"n" * 12, key, ks._aad("fam-1", slot))
    slot.update(nonce=base64.b64encode(b"n" * 12).decode(), ct=base64.b64encode(sealed).decode())
    assert ks.unwrap(ks._dump([slot]), "fam-1", PASSWORD) == key


def test_changing_the_password_keeps_the_key_and_the_recovery_slot(made):
    key, rk, box = made
    by_password = ks.change_password(box, "fam-1", PASSWORD, "a brand new password")
    by_key = ks.change_password(box, "fam-1", rk, "a brand new password")
    for new in (by_password, by_key):
        assert ks.unwrap(new, "fam-1", "a brand new password") == key
        assert ks.unwrap(new, "fam-1", rk) == key
        with pytest.raises(ks.WrongSecret):
            ks.unwrap(new, "fam-1", PASSWORD)
        assert sorted(s["id"] for s in ks.slots(new)) == ["password", "recovery"]
    with pytest.raises(ks.WrongSecret):
        ks.change_password(box, "fam-1", "not it at all", "a brand new password")


def test_people_get_slots_of_their_own_later(made):
    key, rk, box = made
    box = ks.add_slot(box, "fam-1", PASSWORD, "person", "sam's own password", person="Sam")
    assert ks.unwrap_slot(box, "fam-1", "sam's own password") == (key, "person:sam")
    again = ks.add_slot(box, "fam-1", rk, "person", "sam's newer password", person="sam")
    assert [s["id"] for s in ks.slots(again)].count("person:sam") == 1
    gone = ks.remove_slot(again, "fam-1", PASSWORD, "person:sam")
    with pytest.raises(ks.WrongSecret):
        ks.unwrap(gone, "fam-1", "sam's newer password")
    for kept in ("password", "recovery"):
        with pytest.raises(ValueError):
            ks.remove_slot(again, "fam-1", PASSWORD, kept)
    with pytest.raises(ValueError):
        ks.add_slot(box, "fam-1", PASSWORD, "person", "x long enough")


def test_a_new_recovery_key_shuts_out_the_old_one(made):
    key, rk, box = made
    new_box, new_rk = ks.new_recovery(box, "fam-1", PASSWORD)
    assert new_rk != rk and ks.unwrap(new_box, "fam-1", new_rk) == key
    with pytest.raises(ks.WrongSecret):
        ks.unwrap(new_box, "fam-1", rk)


def test_what_it_is_given_is_checked():
    with pytest.raises(ValueError):
        ks.create("f", b"short", PASSWORD, ks.new_recovery_key())
    with pytest.raises(ValueError):
        ks.create("f", ks.new_folder_key(), PASSWORD, "not a key")
    with pytest.raises(ValueError):
        ks.create("f", ks.new_folder_key(), "", ks.new_recovery_key())
    assert ks.tidy_recovery_key("nope") == ""
    assert (
        ks.as_gocryptfs(bytes(range(32))) == "00010203-04050607-08090a0b-0c0d0e0f-10111213-14151617-18191a1b-1c1d1e1f"
    )


def test_nothing_secret_reaches_the_box_text_or_the_log(made, caplog, tmp_path):
    key, rk, box = made
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ks.WrongSecret):
        ks.unwrap(box, "fam-1", "a wrong guess here")
    text = box + caplog.text
    for secret in (PASSWORD, rk, key.hex(), base64.b64encode(key).decode()):
        assert secret not in text
    path = tmp_path / "box.json"
    ks.write_box(str(path), box)
    assert ks.read_box(str(path)) == box and (path.stat().st_mode & 0o777) == 0o600
    with pytest.raises(ks.BadBox):
        ks.write_box(str(path), "{}")
