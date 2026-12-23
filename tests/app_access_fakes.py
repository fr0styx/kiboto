"""Per-app access around a fake Tailscale: the gate recorded instead of started, the app's port
taken to speak HTTP, Kiboto on the host's network. For the tests of the "Apps from anywhere" card."""

from __future__ import annotations

from typing import Any

from backend.services import app_access as aa
from backend.services import app_access_store as store
from backend.services import app_gate, firewall


class Gates:
    def __init__(self, calls: list) -> None:
        self.calls = calls
        self.on: dict[int, str] = {}

    def ensure(self, gate: Any) -> None:
        self.calls.append(("gate", gate.app, gate.funnel_port))
        self.on[gate.funnel_port] = gate.app

    def stop(self, port: int) -> None:
        self.calls.append(("gate_stop", port))
        self.on.pop(port, None)

    def running(self, port: int) -> str:
        return self.on.get(port, "")


def row(name: str, port: int, image: str = "x/y", state: str = "running") -> dict[str, Any]:
    """A container as docker_stats reads it."""
    return {
        "name": name,
        "image": image,
        "state": state,
        "stack": None,
        "ports": [{"public_port": port, "private_port": port, "type": "tcp", "ip": "0.0.0.0"}],
        "primary_port": port,
        "webui_url": f"http://[HOST]:{port}/",
    }


def gated(monkeypatch: Any, tmp_path: Any, rows: list[dict[str, Any]], calls: list, remote: str = "Running") -> Gates:
    box = {"state": remote}
    monkeypatch.setattr(store, "STATE_FILE", str(tmp_path / "app_access.json"))
    monkeypatch.setattr(firewall, "APPS_HOME_FILE", str(tmp_path / "firewall_apps_home.json"))
    monkeypatch.setattr(aa, "_containers", lambda: rows)
    monkeypatch.setattr(aa, "_remote", lambda: {"state": box["state"], "https": True, "addresses": {}})
    monkeypatch.setattr(aa, "_netbird", lambda: {"state": "NotInstalled"})
    monkeypatch.setattr(aa, "probe", lambda port: "http")
    monkeypatch.setattr(aa, "on_host_network", lambda: True)
    monkeypatch.setattr(aa, "sync_tailnet", lambda: "")
    monkeypatch.setattr(aa, "_audit", lambda *a: calls.append(["audit", *a]))
    monkeypatch.setattr(aa, "_addresses_now", lambda: {})  # never this machine's own Docker
    gates = Gates(calls)
    gates.box = box  # type: ignore[attr-defined]
    monkeypatch.setattr(app_gate, "GATES", gates)
    aa._TARGETS.clear()
    aa._WHO.clear()
    store.migrate([])
    return gates


def funnel_targets(calls: list) -> list[str]:
    return [c[-1] for c in calls if isinstance(c, list) and c[:1] == ["funnel"] and str(c[-1]).startswith("http")]
