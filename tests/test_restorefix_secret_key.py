"""A settings restore applied at start replaces secret.key after config had read the key of the install
before: every two-step secret sealed with the restored key was unreadable until another restart. The
restored key is read again at once, in Kiboto and in the host door, and nothing keeps the old one."""

import hashlib
import hmac
import json
import os
import pathlib
import re

import pytest

from backend import config, page_key, secret_box
from backend.services import backup_engine, host_door

OLD, NEW = "a" * 64, "b" * 64


@pytest.fixture
def data(tmp_path, monkeypatch):
    """A data folder whose secret.key is the fresh install's, and a staged restore holding another."""
    for name in ("SECRET_KEY", "SECRET_KEY_FILE", "CREDENTIALS_DIRECTORY"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "secret.key").write_text(OLD)
    monkeypatch.setattr(config, "SECRET_KEY_FILE", str(tmp_path / "secret.key"))
    monkeypatch.setattr(config, "SECRET_KEY", OLD)
    monkeypatch.setattr(backup_engine, "_settle_rclone", lambda moved, data_dir: None)
    monkeypatch.setattr("backend.services.moved_in.mark", lambda data_dir: None)
    return tmp_path


def _stage(folder: pathlib.Path, files: dict[str, str]) -> None:
    staged = folder / backup_engine.STAGED_RESTORE_DIR
    staged.mkdir()
    for name, text in files.items():
        (staged / name).write_text(text)
    (staged / backup_engine.STAGED_MANIFEST).write_text(json.dumps(sorted(files)))


def _sealed_with(key: str, monkeypatch) -> str:
    with monkeypatch.context() as m:
        m.setattr(config, "SECRET_KEY", key)
        return secret_box.seal("JBSWY3DPEHPK3PXP")


def test_a_two_step_secret_sealed_with_the_restored_key_reads_right_after_the_restore(data, monkeypatch, caplog):
    from backend.api import auth

    restored_secret = _sealed_with(NEW, monkeypatch)
    with pytest.raises(secret_box.SecretBoxError):
        secret_box.unseal(restored_secret)  # what people met until another restart
    _stage(data, {"secret.key": NEW, "settings.json": "{}"})
    assert sorted(backup_engine.apply_staged_restore(str(data))) == ["secret.key", "settings.json"]
    assert config.SECRET_KEY == NEW and "restored secret key is in use now" in caplog.text
    assert secret_box.unseal(restored_secret) == "JBSWY3DPEHPK3PXP"
    # what is signed from now on is signed with the restored key, and verifies
    token = auth.create_mfa_token("u1", "pat", remember_me=False)
    assert auth.verify_mfa_token(token)["uid"] == "u1"
    body, sig = token[len("mfa_") :].rsplit(".", 1)
    assert sig == hmac.new(NEW.encode(), body.encode("ascii"), hashlib.sha256).hexdigest()
    session = page_key.PREFIX + "t"
    want = hmac.new(NEW.encode(), page_key._LABEL + session.encode(), hashlib.sha256).hexdigest()
    assert page_key.for_session(session) == want


def test_a_restore_without_a_key_or_into_another_folder_leaves_the_key(data, tmp_path_factory):
    _stage(data, {"settings.json": "{}"})
    assert backup_engine.apply_staged_restore(str(data)) == ["settings.json"]
    assert config.SECRET_KEY == OLD
    other = tmp_path_factory.mktemp("takeover")
    _stage(other, {"secret.key": NEW})
    assert backup_engine.apply_staged_restore(str(other)) == ["secret.key"]  # another install's copy
    assert config.SECRET_KEY == OLD


def test_a_restored_key_that_cannot_be_read_keeps_the_old_one(data, monkeypatch, caplog):
    def unreadable():
        raise RuntimeError("Cannot read secret.key")

    monkeypatch.setattr(config, "_get_or_create_secret_key", unreadable)
    _stage(data, {"secret.key": NEW})
    assert backup_engine.apply_staged_restore(str(data)) == ["secret.key"]
    assert config.SECRET_KEY == OLD and "could not be read" in caplog.text


def test_the_door_reads_the_restored_key_when_kiboto_tells_it(data, monkeypatch):
    from backend import runtime

    monkeypatch.setattr(runtime, "native", lambda: False)
    (data / "secret.key").write_text(NEW)
    assert host_door.OPERATIONS["restore.applied"].run() == {"places": [], "key": True, "admins": 0}
    assert config.SECRET_KEY == NEW
    assert host_door.OPERATIONS["restore.applied"].run()["key"] is False  # read once, nothing changed

    def unreadable():
        raise RuntimeError("Cannot read secret.key")

    monkeypatch.setattr(config, "_get_or_create_secret_key", unreadable)
    assert host_door.OPERATIONS["restore.applied"].run()["key"] is False and config.SECRET_KEY == NEW


def test_nothing_keeps_its_own_copy_of_the_key():
    """Every reader takes config.SECRET_KEY when it needs it: none imports the name or keeps it in a
    module-level value, which a reload would leave holding the old key."""
    root = pathlib.Path(__file__).resolve().parent.parent / "backend"
    imported = re.compile(r"from backend(\.config)? import .*\bSECRET_KEY\b(?!_)")
    kept = re.compile(r"^[A-Za-z_][\w.]*\s*(:[^=]+)?=.*\bSECRET_KEY\b(?!_)")
    found = []
    for path in root.rglob("*.py"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if imported.search(line) or (path.name != "config.py" and kept.search(line)):
                found.append(f"{path.relative_to(root)}:{n}")
    assert found == []
    assert "SECRET_KEY = _get_or_create_secret_key()" in (root / "config.py").read_text(encoding="utf-8")
    assert os.path.basename(config.SECRET_KEY_FILE) == "secret.key"
