"""OS10-UI-8 (a): a message to one person is written in the language they chose for Kiboto, else the
household's; alerts routed to a person follow their language too; the test alert, a channel test and
the test push are translated."""

import json
import os

import pytest

import backend.users_db as users_db
from backend import i18n
from backend.services import notifications

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NEW_KEYS = [
    f"alert.{k}"
    for k in (
        "link_locked.title",
        "link_locked.msg",
        "link_locked.unnamed",
        "data_downloaded.title",
        "data_downloaded.msg",
        "files_home.title",
        "files_home.msg",
        "lost_device.title",
        "lost_device.msg",
        "lost_device.signed_out",
        "lost_device.two_step",
        "lost_device.passkeys",
        "lost_device.alerts",
        "test.title",
        "test.msg",
        "test_channel.title",
        "test_channel.msg",
        "test_push.title",
        "test_push.msg",
    )
]


def _chose(monkeypatch, langs):
    """Accounts and the language each chose for Kiboto (None: none chosen)."""

    def get(name, *_a, **_kw):
        if name not in langs:
            return None
        desktop = {} if langs[name] is None else {"kiboto_language": langs[name]}
        return {"id": f"id-{name}", "username": name, "preferences": {"desktop": desktop}}

    monkeypatch.setattr(users_db, "get_user_by_username", get)


@pytest.fixture
def household(monkeypatch):
    """The household writes alerts in French; nothing really leaves the machine."""
    sent = []
    monkeypatch.setattr(notifications, "load_notification_config", lambda: {"language": "fr"})
    monkeypatch.setattr(
        notifications,
        "_dispatch_ntfy",
        lambda cfg, title, msg, level: sent.append((cfg.get("ntfy_topic"), title, msg)) or True,
    )
    monkeypatch.setattr(notifications, "_dispatch_apprise", lambda *a, **_kw: True)
    return sent


def test_every_new_text_is_in_all_five_languages():
    for lang in i18n.LANGS:
        with open(os.path.join(ROOT, "backend", "locales", f"{lang}.json"), encoding="utf-8") as f:
            have = json.load(f)
        missing = [k for k in NEW_KEYS if not have.get(k)]
        assert missing == [], lang
    with open(os.path.join(ROOT, "backend", "locales", "de.json"), encoding="utf-8") as f:
        de = json.load(f)
    assert all(not de[k].startswith("Du ") and " du " not in de[k] for k in NEW_KEYS)


def test_person_language_is_theirs_else_the_households(monkeypatch, household):
    _chose(monkeypatch, {"sam": "de", "den": None})
    assert notifications.person_language("sam") == "de"
    assert notifications.person_language("den") == "fr"
    assert notifications.person_language("nobody") == "fr"


def test_a_message_to_a_person_is_in_their_language(monkeypatch, household):
    _chose(monkeypatch, {"sam": "de", "den": None})
    monkeypatch.setattr(
        notifications, "get_routes", lambda: {"sam": {"ntfy_topic": "t-sam"}, "den": {"ntfy_topic": "t-den"}}
    )
    text = notifications.alert_text("data_downloaded", admin="ann", when="2026-12-07 10:00")
    english = (
        "Your data was downloaded",
        "ann downloaded a copy of your chats, Kib log and search data on 2026-12-07 10:00.",
    )
    assert notifications.notify_person("sam", *english, text=text) is True
    assert notifications.notify_person("den", *english, text=text) is True
    assert household[0] == (
        "t-sam",
        "Ihre Daten wurden heruntergeladen",
        i18n.t("alert.data_downloaded.msg", "", text["params"], "de"),
    )
    assert household[1][1] == "Vos données ont été téléchargées"  # no choice: the household's language
    assert "ann" in household[0][2] and "2026-12-07 10:00" in household[0][2]


def test_without_text_keys_the_english_goes_as_it_is(monkeypatch, household):
    _chose(monkeypatch, {"sam": "de"})
    monkeypatch.setattr(notifications, "get_routes", lambda: {"sam": {"ntfy_topic": "t-sam"}})
    notifications.notify_person("sam", "Hello", "Plain words")
    assert household == [("t-sam", "Hello", "Plain words")]


def test_household_alerts_on_a_persons_own_route_follow_their_language(monkeypatch, household):
    _chose(monkeypatch, {"sam": "de", "den": "es"})
    routes = {
        "sam": {"ntfy_topic": "t-sam", "events": ["storage"], "min_level": "warning"},
        "den": {"ntfy_topic": "t-den", "events": ["storage"], "min_level": "warning"},
    }
    monkeypatch.setattr(notifications, "get_routes", lambda: routes)
    monkeypatch.setattr(notifications, "may_receive", lambda *_a, **_kw: True)
    text = notifications.alert_text("quota_mine", pct=95, used="95 GB", quota="100 GB")
    sent = notifications._route_to_people({}, "Your space is 95% full", "x", "warning", "storage", text=text)
    assert sorted(sent) == ["den", "sam"]
    by_topic = {topic: title for topic, title, _m in household}
    assert by_topic["t-sam"] == i18n.t("alert.quota_mine.title", "", {"pct": 95}, "de")
    assert by_topic["t-den"] == i18n.t("alert.quota_mine.title", "", {"pct": 95}, "es")
    assert by_topic["t-sam"] != by_topic["t-den"]


def test_send_notification_routes_people_from_the_english(monkeypatch):
    seen = []
    monkeypatch.setattr(
        notifications, "load_notification_config", lambda: {"language": "fr", "enabled": False, "push_enabled": False}
    )
    monkeypatch.setattr(notifications, "_record_in_log", lambda *a, **_kw: None)
    monkeypatch.setattr(
        notifications,
        "_route_to_people",
        lambda cfg, title, msg, level, kind, text=None: seen.append((title, text)) or [],
    )
    text = notifications.alert_text("test")
    notifications.send_notification("Kiboto test alert", "m", "warning", "general", text=text, record=False)
    assert seen == [("Kiboto test alert", text)]  # each person's language is chosen per person


def test_the_lost_device_message_in_the_persons_language(monkeypatch):
    from backend.services import lost_device

    done = {"sessions_ended": 2, "two_step_off": False, "passkeys_removed": 1, "alert_devices_removed": 0}
    message, text = lost_device._notice("ann", done)
    assert message.startswith("ann changed how you sign in on ")
    assert "- You were signed out on every device." in message and "- Your passkeys were removed" in message
    assert "two-step" not in message and message.endswith("tell ann.")
    de = i18n.text(text["msg_key"], message, text["params"], "de")
    assert "- Sie wurden auf jedem Gerät abgemeldet." in de and "- Ihre Passkeys wurden entfernt" in de
    assert i18n.text(text["msg_key"], message, text["params"], "en") == message
    assert lost_device._notice("ann", {"sessions_ended": 0, "two_step_off": False}) == ("", {})


def test_the_callers_send_their_text_keys(monkeypatch, tmp_path):
    told = []
    monkeypatch.setattr(
        notifications,
        "notify_person",
        lambda who, title, msg, level="warning", **kw: told.append((who, title, msg, kw)) or True,
    )
    from backend.api import user_data
    from backend.api.files import share_links, upload_links

    share_links._tell_link_maker({"created_by": "sam", "path": ""})
    who, _title, msg, kw = told[-1]
    assert who == "sam" and "a file or folder" in msg and kw["text"]["msg_key"] == "alert.link_locked.msg"
    de = i18n.text(kw["text"]["msg_key"], msg, kw["text"]["params"], "de")
    assert "eine Datei oder einen Ordner" in de

    class P:
        username = "ann"

    user_data._tell_the_person({"username": "sam"}, P())
    assert told[-1][3]["text"]["title_key"] == "alert.data_downloaded.title"

    monkeypatch.setattr(upload_links, "in_a_home", lambda _p: True)
    upload_links.note({"created_by": "sam", "label": "Inbox", "path": str(tmp_path)}, "a.jpg", 12345, "192.0.2.4")
    assert told[-1][3]["text"] == notifications.alert_text("files_home", size="12,345", folder="Inbox")


def test_the_test_alert_and_a_channel_test_are_translated(monkeypatch, household):
    monkeypatch.setattr(notifications, "unmask_notification_config", lambda cfg, _existing: cfg)
    notifications.test_notification({"ntfy_enabled": True, "ntfy_topic": "t", "unraid_notify": False}, lang="de")
    assert household[-1][1] == "Kiboto-Testbenachrichtigung"
    notifications.test_notification({"ntfy_enabled": True, "ntfy_topic": "t", "unraid_notify": False})
    assert household[-1][1] == "Alerte de test Kiboto"  # the household's language
    said = []
    monkeypatch.setattr(notifications, "_find_unraid_notify", lambda: "/x/notify")
    monkeypatch.setattr(notifications, "_dispatch_unraid", lambda _s, title, msg, _l: said.append((title, msg)) or True)
    notifications.test_single_channel("unraid", {}, lang="es")
    assert said[-1] == ("Prueba de Kiboto: Unraid", "Kiboto llegó a Unraid.")


def test_the_test_routes_use_the_senders_language(client, auth_headers, monkeypatch, household):
    from backend.services import outside_page, web_push

    monkeypatch.setattr(outside_page, "person_language", lambda _u: "zh")
    monkeypatch.setattr(notifications, "unmask_notification_config", lambda cfg, _existing: cfg)
    r = client.post(
        "/api/notifications/test",
        json={"ntfy_enabled": True, "ntfy_topic": "t", "unraid_notify": False},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    assert household[-1][1] == "Kiboto 测试提醒"
    said = []
    monkeypatch.setattr(notifications, "_find_unraid_notify", lambda: "/x/notify")
    monkeypatch.setattr(notifications, "_dispatch_unraid", lambda _s, title, msg, _l: said.append(title) or True)
    r = client.post("/api/notifications/test-channel", json={"channel": "unraid", "config": {}}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert said == ["Kiboto 测试：Unraid"]
    pushed = []
    monkeypatch.setattr(web_push, "notify", lambda title, body, **kw: pushed.append((title, body, kw)) or {"e": 201})
    r = client.post("/api/push/test", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert pushed[-1][0] == "Kiboto 测试" and pushed[-1][1] == "通知可以送达此设备。"


def test_new_device_and_full_space_pushes_use_the_persons_language(monkeypatch):
    import threading

    from backend.services import known_devices, user_spaces, web_push

    _chose(monkeypatch, {"mara": "es", "kid": "de"})
    monkeypatch.setattr(notifications, "load_notification_config", lambda: {"language": "fr"})
    pushed = []
    done = threading.Event()

    def notify(title, _body, **kw):
        pushed.append((title, kw["users"]))
        done.set()
        return {}

    monkeypatch.setattr(web_push, "notify", notify)
    known_devices.tell_person("mara", "Safari on iPhone", "192.0.2.8")
    assert done.wait(10)
    assert pushed[-1] == (i18n.t("alert.new_device.title", "", None, "es"), ["mara"])
    monkeypatch.setattr(notifications, "send_notification", lambda **_kw: {})
    user_spaces._tell_near_full("kid", 95, 100, "user")
    assert pushed[-1] == (i18n.t("alert.quota_mine.title", "", {"pct": 95}, "de"), ["kid"])


def test_every_notice_to_one_person_has_its_words_in_every_language():
    """A11-UX-15: each notify_person() call passes text= (its alert.* keys), so a person reads it in
    their own language. Calendar reminders are written in the person's language before the call."""
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parent.parent / "backend"
    missing = []
    for path in root.rglob("*.py"):
        if path.name in ("notifications.py", "calendar_reminders.py"):
            continue
        src = path.read_text(encoding="utf-8")
        for m in re.finditer(r"(?<!def )\bnotify_person\(", src):
            depth, i = 1, m.end()
            while depth and i < len(src):
                depth += {"(": 1, ")": -1}.get(src[i], 0)
                i += 1
            if "text=" not in src[m.end() : i]:
                missing.append(f"{path.relative_to(root)}:{src.count(chr(10), 0, m.start()) + 1}")
    assert missing == []
