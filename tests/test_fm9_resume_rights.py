"""OS9-FILESMEDIA-22: a transfer stopped by a restart is resumed or undone only with the rights the
person has now."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.api.files import tasks
from backend.auth import AuthenticatedPrincipal
from backend.services.fs_transfer import transfer_manager

ANN = AuthenticatedPrincipal({"username": "ann", "role_id": "share_user", "scopes": ["shares:user_write"]})


@pytest.fixture
def stopped(monkeypatch):
    task = SimpleNamespace(id="t1", action="move", sources=["/s/old/a.txt"], destination="/s/new")
    monkeypatch.setattr(transfer_manager, "interrupted_task", lambda tid: task if tid == "t1" else None)
    monkeypatch.setattr(tasks, "_assert_task_owner", lambda *a: None)
    ran = []
    monkeypatch.setattr(transfer_manager, "resume_task", lambda tid: False)
    monkeypatch.setattr(transfer_manager, "resume_interrupted", lambda tid: ran.append("resume") or None)
    monkeypatch.setattr(transfer_manager, "undo_interrupted", lambda tid: ran.append("undo") or {"ok": 1})
    return task, ran


def _rights(monkeypatch, writable):
    asked = []

    def check(path, principal, write=False, **_k):
        asked.append((path, write))
        if write and path not in writable:
            raise HTTPException(status_code=403, detail="Access denied.")

    monkeypatch.setattr(tasks, "check_user_path_access", check)
    return asked


def test_a_folder_lost_while_down_stops_the_resume_and_the_undo(stopped, monkeypatch):
    _task, ran = stopped
    _rights(monkeypatch, {"/s/new"})  # the old folder was taken away from ann
    with pytest.raises(HTTPException) as e:
        tasks.fs_resume_transfer("t1", ANN)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException):
        tasks.fs_undo_transfer("t1", ANN)
    assert ran == []


def test_with_the_rights_still_there_it_runs(stopped, monkeypatch):
    task, ran = stopped
    asked = _rights(monkeypatch, {"/s/new", "/s/old"})
    assert tasks.fs_undo_transfer("t1", ANN) == {"ok": 1}
    assert asked == [("/s/new", True), ("/s/old", True)]
    task.action = "copy"
    asked.clear()
    with pytest.raises(HTTPException):  # resume_interrupted found nothing: 404, after the check
        tasks.fs_resume_transfer("t1", ANN)
    assert asked == [("/s/new", True), ("/s/old/a.txt", False)] and ran == ["undo", "resume"]


def test_a_task_not_stopped_by_a_restart_is_not_checked(monkeypatch):
    monkeypatch.setattr(transfer_manager, "interrupted_task", lambda tid: None)
    monkeypatch.setattr(tasks, "check_user_path_access", lambda *a, **k: pytest.fail("checked"))
    tasks._check_again("other", ANN)
