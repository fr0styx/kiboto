"""UPS alerts follow the UPS switch in Notifications (alert_rules sends them as type ups)."""

from backend.services import alert_rules


def test_ups_alerts_are_sent_as_ups(monkeypatch):
    sent = []
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda n: sent.append(n))
    monkeypatch.setattr(alert_rules, "add_event", lambda *a, **k: None)
    monkeypatch.setattr(alert_rules, "_active_alerts", {})
    alert_rules._trigger_alert("ups_onbatt", "UPS On Battery", "m", "warning", 10_000.0)
    alert_rules._trigger_alert("cpu_temp", "Hot", "m", "warning", 10_000.0)
    assert [n["type"] for n in sent] == ["ups", "system"]


def test_power_back_follows_the_same_switch(monkeypatch):
    sent = []
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda n: sent.append(n))
    monkeypatch.setattr(alert_rules, "add_event", lambda *a, **k: None)
    monkeypatch.setattr(alert_rules, "_active_alerts", {"ups_onbatt": 1.0})
    alert_rules._resolve_alert("ups_onbatt", "UPS power restored.")
    assert sent and sent[0]["type"] == "ups"
