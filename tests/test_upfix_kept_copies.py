"""13 Dec: Update all took a kept copy ("scrutiny.backup.<seconds>", the way back after an update) for an
app with an update, recreated it with its app's ports and failed on "port is already allocated", and the
rollback started the stopped copy. Kept copies are never update candidates, a failed rollback leaves a
stopped container stopped, a taken port is said in words, and kept copies no way back remembers go
once they are older than the way back's days."""

import json

import pytest

from backend.services import app_way_back, container_mutator, docker_updates, update_runs, way_back_names

DAY = 86400
NOW = 1_797_206_752


@pytest.mark.parametrize(
    "name,kept",
    [
        ("scrutiny.backup.1796534829", True),
        ("/scrutiny.backup.1796534829", True),
        ("my.app.backup.1797206626", True),
        ("scrutiny", False),
        ("scrutiny.backup", False),
        ("scrutiny.backup.12", False),
        ("backup.1796534829", False),
        ("", False),
    ],
)
def test_a_kept_copy_is_known_by_its_name(name, kept):
    assert way_back_names.is_kept_copy(name) is kept


def test_the_update_check_never_looks_at_a_kept_copy(monkeypatch):
    listed = [
        {"Id": "a" * 64, "Names": ["/scrutiny"], "Image": "x/scrutiny:latest"},
        {"Id": "b" * 64, "Names": ["/scrutiny.backup.1796534829"], "Image": "x/scrutiny:latest"},
    ]
    looked: list[str] = []

    def check(c):
        looked.append(c["Names"][0])
        return {"name": c["Names"][0].lstrip("/"), "id": c["Id"][:12], "has_update": True, "status": "update_available"}

    monkeypatch.setattr(docker_updates, "_docker_request", lambda *_a, **_k: (200, listed))
    monkeypatch.setattr(docker_updates, "_check_container_image_update", check)
    out = docker_updates.check_all_container_updates(force=True)
    assert looked == ["/scrutiny"]
    assert out["updates_available_count"] == 1
    assert {e["name"] for e in out["containers"].values()} == {"scrutiny"}


def test_update_all_leaves_out_a_kept_copy_even_from_an_old_answer(monkeypatch):
    cached = {
        "checked_at": 1,
        "containers": {
            "scrutiny": {"name": "scrutiny", "has_update": True},
            "scrutiny.backup.1796534829": {"name": "scrutiny.backup.1796534829", "has_update": True},
        },
    }
    monkeypatch.setattr(docker_updates, "get_cached_update_status", lambda: cached)
    monkeypatch.setattr(container_mutator, "docker_request", lambda *_a, **_k: (200, []))
    assert [a for a, _ in update_runs.candidates()] == ["scrutiny"]


def test_a_taken_port_is_said_in_words():
    err = RuntimeError(
        "Container mutation aborted. Automatic rollback restored original state. Reason: Failed to start newly "
        "created container: {'message': 'failed to set up container networking: driver failed programming "
        "external connectivity on endpoint x (503b): Bind for 0.0.0.0:8081 failed: port is already allocated'}"
    )
    line = update_runs._failed_line("scrutiny", err)
    assert line["status"] == "failed"
    assert line["text_key"] == "apc.upd.failed_port"
    assert line["params"]["port"] == 8081
    assert line["reason"] == "port 8081 is used by another app"
    assert "already allocated" in line["log_tail"]


def test_any_other_failure_keeps_its_reason():
    line = update_runs._failed_line("scrutiny", RuntimeError("the registry did not answer."))
    assert line["text_key"] == "apc.upd.failed"
    assert line["reason"] == "the registry did not answer"


def _rollback(monkeypatch, was_running):
    asked: list[tuple[str, str]] = []
    monkeypatch.setattr(container_mutator, "_docker_request", lambda m, p, **_k: asked.append((m, p)) or (204, None))
    container_mutator._rollback_recreate_container(
        "n" * 64, "o" * 64, "x.backup.1", "x", RuntimeError("no"), was_running
    )
    return asked


def test_a_failed_recreate_leaves_a_stopped_container_stopped(monkeypatch):
    asked = _rollback(monkeypatch, was_running=False)
    assert ("POST", f"/containers/{'o' * 64}/start") not in asked
    assert ("POST", f"/containers/{'o' * 64}/rename?name=x") in asked


def test_a_failed_recreate_starts_a_running_container_again(monkeypatch):
    assert ("POST", f"/containers/{'o' * 64}/start") in _rollback(monkeypatch, was_running=True)


@pytest.fixture
def no_records(tmp_path, monkeypatch):
    path = tmp_path / "way_back.json"
    monkeypatch.setattr(app_way_back, "WAY_BACK_FILE", str(path))
    return path


def _docker(monkeypatch, rows):
    deleted: list[str] = []

    def fake(method, path, **_kw):
        if method == "DELETE":
            deleted.append(path.split("/containers/")[1].split("?")[0])
            return 204, None
        return 200, rows

    monkeypatch.setattr(container_mutator, "docker_request", fake)
    return deleted


def test_a_stray_kept_copy_older_than_the_way_back_goes(no_records, monkeypatch):
    old = NOW - 8 * DAY
    rows = [
        {"Id": "a" * 64, "Names": ["/scrutiny"], "State": "running"},
        {"Id": "b" * 64, "Names": [f"/scrutiny.backup.{old}"], "State": "created"},
        {"Id": "c" * 64, "Names": [f"/scrutiny.backup.{NOW - DAY}"], "State": "exited"},  # still its way back
        {"Id": "d" * 64, "Names": [f"/gone.backup.{old}"], "State": "exited"},  # its app is not there
        {"Id": "e" * 64, "Names": [f"/web.backup.{old}"], "State": "running"},  # someone started it
        {"Id": "f" * 64, "Names": ["/web"], "State": "running"},
    ]
    deleted = _docker(monkeypatch, rows)
    app_way_back.expire(now=NOW)
    assert deleted == ["b" * 64]


def test_a_remembered_kept_copy_waits_for_its_record(no_records, monkeypatch):
    old = NOW - 8 * DAY
    no_records.write_text(
        json.dumps(
            {
                "scrutiny": {
                    "at": NOW - DAY,
                    "until": NOW + 6 * DAY,
                    "parts": [{"target_name": "scrutiny", "old_id": "b" * 12, "new_id": "a" * 12}],
                }
            }
        )
    )
    rows = [
        {"Id": "a" * 64, "Names": ["/scrutiny"], "State": "running"},
        {"Id": "b" * 64, "Names": [f"/scrutiny.backup.{old}"], "State": "exited"},
    ]
    deleted = _docker(monkeypatch, rows)
    app_way_back.expire(now=NOW)
    assert deleted == []


def test_docker_not_answering_removes_nothing(no_records, monkeypatch):
    monkeypatch.setattr(container_mutator, "docker_request", lambda *_a, **_k: (500, {}))
    assert app_way_back._drop_stray_copies({}, NOW) == []
