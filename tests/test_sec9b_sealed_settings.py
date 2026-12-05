"""OS9-SECURITY-11: the directory bind password, the sign-in provider's client secret and the alert
channels' secrets are sealed with the install's key in their settings files, opened when used; values
saved in plain text before still read and are sealed once at start; a settings backup carries them."""

import io
import json
import zipfile

import pytest

from backend import config, secret_box
from backend.services import ldap_auth, notifications, oidc

BIND = "Dummy-Bind-Pass-77"
CLIENT = "Dummy-Client-Value-88"
CHANNELS = {
    "smtp_pass": "Dummy-Mail-Pass-11",
    "telegram_bot_token": "123456:Dummy-Bot-Value",
    "ntfy_token": "tk_dummyvalue22",
    "discord_webhook_url": "https://discord.com/api/webhooks/1/dummy",
    "webhook_url": "https://hooks.example/dummy",
    "apprise_urls": ["mailto://u:dummy@example.org", ""],
}


@pytest.fixture
def files(tmp_path, monkeypatch):
    paths = {
        "ldap": str(tmp_path / "ldap.json"),
        "oidc": str(tmp_path / "oidc.json"),
        "notif": str(tmp_path / "notifications.json"),
    }
    monkeypatch.setattr(ldap_auth, "CONFIG_FILE", paths["ldap"])
    monkeypatch.setattr(oidc, "CONFIG_FILE", paths["oidc"])
    monkeypatch.setattr(notifications, "NOTIFICATIONS_FILE", paths["notif"])
    return paths


def _raw(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write(path: str, data: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


def test_the_bind_password_is_sealed_on_save_and_opened_on_load(files):
    ldap_auth.save_config({"server_url": "ldaps://dir.example", "bind_dn": "cn=svc", "bind_password": BIND})
    raw = _raw(files["ldap"])
    assert raw["bind_password"].startswith(secret_box.PREFIX) and BIND not in json.dumps(raw)
    assert ldap_auth.load_config()["bind_password"] == BIND
    assert ldap_auth.masked_config()["bind_password"] == "********"
    ldap_auth.save_config({"bind_password": "********", "base_dn": "dc=example"})  # the mask keeps it
    assert ldap_auth.load_config()["bind_password"] == BIND


def test_the_client_secret_is_sealed_on_save_and_opened_on_load(files):
    oidc.save_config({"issuer": "https://idp.example", "client_id": "kiboto", "client_secret": CLIENT})
    raw = _raw(files["oidc"])
    assert raw["client_secret"].startswith(secret_box.PREFIX) and CLIENT not in json.dumps(raw)
    assert oidc.load_config()["client_secret"] == CLIENT
    oidc.save_config({"client_secret": "********", "label": "Office"})
    assert oidc.load_config()["client_secret"] == CLIENT


def test_channel_secrets_are_sealed_on_save_and_opened_on_load(files):
    notifications.save_notification_config({"smtp_host": "mail.example", **CHANNELS})
    raw = _raw(files["notif"])
    text = json.dumps(raw)
    for field, value in CHANNELS.items():
        values = value if isinstance(value, list) else [value]
        assert all(v not in text for v in values if v), field
    assert raw["apprise_urls"][0].startswith(secret_box.PREFIX) and raw["apprise_urls"][1] == ""
    cfg = notifications.load_notification_config()
    assert {k: cfg[k] for k in CHANNELS} == CHANNELS
    assert cfg["smtp_host"] == "mail.example"
    masked = notifications.mask_notification_config(cfg)
    notifications.save_notification_config(masked)  # sent back masked: nothing changes
    assert {k: notifications.load_notification_config()[k] for k in CHANNELS} == CHANNELS


def test_plain_values_still_read_and_are_sealed_once(files):
    _write(files["ldap"], {"server_url": "ldaps://dir.example", "bind_password": BIND})
    _write(files["oidc"], {"issuer": "https://idp.example", "client_secret": CLIENT})
    _write(files["notif"], {"smtp_host": "mail.example", **CHANNELS})
    assert ldap_auth.load_config()["bind_password"] == BIND  # before the migration
    assert oidc.load_config()["client_secret"] == CLIENT
    from backend.main import _seal_plain_settings

    _seal_plain_settings()
    assert _raw(files["ldap"])["bind_password"].startswith(secret_box.PREFIX)
    assert _raw(files["oidc"])["client_secret"].startswith(secret_box.PREFIX)
    assert _raw(files["notif"])["smtp_pass"].startswith(secret_box.PREFIX)
    assert _raw(files["notif"])["smtp_host"] == "mail.example"
    assert ldap_auth.load_config()["bind_password"] == BIND
    assert oidc.load_config()["client_secret"] == CLIENT
    assert {k: notifications.load_notification_config()[k] for k in CHANNELS} == CHANNELS
    # once: nothing is left to seal
    assert ldap_auth.seal_stored() == 0 and oidc.seal_stored() == 0 and notifications.seal_stored() == 0


def test_the_migration_counts_and_skips_missing_files(files):
    assert ldap_auth.seal_stored() == 0  # no file yet
    _write(files["notif"], {"smtp_pass": "x1", "apprise_urls": ["a://1", "b://2"], "ntfy_token": ""})
    assert notifications.seal_stored() == 3


def test_a_start_goes_on_when_one_file_cannot_be_sealed(files, monkeypatch):
    def broken():
        raise OSError("read-only")

    monkeypatch.setattr(ldap_auth, "seal_stored", broken)
    _write(files["oidc"], {"client_secret": CLIENT})
    from backend.main import _seal_plain_settings

    _seal_plain_settings()
    assert _raw(files["oidc"])["client_secret"].startswith(secret_box.PREFIX)


def test_a_value_sealed_with_another_key_reads_as_empty(files):
    own = config.SECRET_KEY
    config.SECRET_KEY = "another-install-key"
    try:
        other = secret_box.seal(BIND)
    finally:
        config.SECRET_KEY = own
    _write(files["ldap"], {"bind_password": other})
    assert ldap_auth.load_config()["bind_password"] == ""


def test_a_settings_backup_carries_them_working(files, tmp_path, monkeypatch):
    from backend.services import backup_engine

    data = tmp_path / "data"
    data.mkdir()
    (data / "secret.key").write_text(str(config.SECRET_KEY), encoding="utf-8")
    monkeypatch.setattr(ldap_auth, "CONFIG_FILE", str(data / "ldap.json"))
    monkeypatch.setattr(notifications, "NOTIFICATIONS_FILE", str(data / "notifications.json"))
    monkeypatch.setattr(backup_engine, "DATA_DIR", str(data))
    ldap_auth.save_config({"server_url": "ldaps://dir.example", "bind_password": BIND})
    notifications.save_notification_config({"smtp_pass": CHANNELS["smtp_pass"]})
    blob = backup_engine.generate_backup_zip_stream(passphrase="Long-Enough-Phrase-1").read()
    with zipfile.ZipFile(io.BytesIO(backup_engine.decrypt_backup(blob, "Long-Enough-Phrase-1"))) as z:
        key = z.read("secret.key").decode().strip()
        saved_ldap = json.loads(z.read("ldap.json"))
        saved_notif = json.loads(z.read("notifications.json"))
    assert secret_box.unseal_with(saved_ldap["bind_password"], key) == BIND
    assert secret_box.unseal_with(saved_notif["smtp_pass"], key) == CHANNELS["smtp_pass"]
