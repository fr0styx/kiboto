"""C14: Kib knows which Kiboto it runs on."""

from backend import runtime
from backend.services.ai_chat_agent import edition_line


def test_kib_knows_its_edition(monkeypatch):
    monkeypatch.setattr(runtime, "edition", lambda: "os")
    assert "Kiboto OS" in edition_line() and "not with shell commands" in edition_line()
    monkeypatch.setattr(runtime, "edition", lambda: "companion")
    assert "container" in edition_line()
    monkeypatch.setattr(runtime, "edition", lambda: "other")
    assert edition_line() == ""


def test_the_machine_takes_the_name_with_find_by_name_off_too(monkeypatch):
    """A16: only an answering name service renamed the machine itself."""
    from backend.services import host_basics, nas_name

    named = []
    monkeypatch.setattr(host_basics, "set_host_name", lambda name: named.append(name) or True)
    monkeypatch.setattr(nas_name, "_own_port", lambda: 8082)
    monkeypatch.setattr(nas_name, "_unit_running", lambda: False)
    monkeypatch.setattr(nas_name, "status", lambda cfg, **k: {"running": k.get("running")})
    nas_name._ensure_service({"name": "attic", "enabled": False, "held": False, "previous": []})
    assert named == ["attic"]
    nas_name._ensure_service({"name": "attic", "enabled": False, "held": True, "previous": []})
    assert named == ["attic"]  # a NAS whose second one took over keeps quiet
