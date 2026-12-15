"""A11-QA-13: an item deleted over the network (no note of where it was) goes back into its shared
folder for anyone who may change that folder, not only for administrators; someone who may only
look gets the plain refusal."""

import os
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.api.files import trash
from backend.services import recycle_bin


@pytest.fixture
def smb_deleted(tmp_path, monkeypatch):
    share = tmp_path / "Homework"
    b = share / recycle_bin.BIN
    (b / "files").mkdir(parents=True)
    (b / "files" / "essay.odt").write_text("x")  # Samba's recycle: no .trashinfo note
    monkeypatch.setattr(recycle_bin, "locate", lambda ident: (str(b), "essay.odt"))
    monkeypatch.setattr(trash, "_contained", lambda p, must_exist=False, **_kw: p)
    monkeypatch.setattr(trash, "_is_files_admin", lambda p: False)
    monkeypatch.setattr(trash.photo_sidecars, "from_bin", lambda *a, **_kw: None)
    return share


def _person(writes, seen):
    def check(path, principal, write=False, **_kw):
        seen.append((path, write))
        if write and not writes:
            raise HTTPException(status_code=403, detail="no")

    return check


def test_a_child_puts_back_what_they_deleted_over_the_network(smb_deleted, monkeypatch):
    seen = []
    monkeypatch.setattr(trash, "check_user_path_access", _person(True, seen))
    res = trash._restore(trash.TrashRestoreRequest(item_id="Homework::essay.odt"), SimpleNamespace(username="kid"))
    assert res["path"] == os.path.join(str(smb_deleted), "essay.odt")
    assert os.path.exists(res["path"])
    assert (res["path"], True) in seen  # write where it goes back was asked


def test_someone_who_may_only_look_is_refused(smb_deleted, monkeypatch):
    monkeypatch.setattr(trash, "check_user_path_access", _person(False, []))
    with pytest.raises(HTTPException) as e:
        trash._restore(trash.TrashRestoreRequest(item_id="Homework::essay.odt"), SimpleNamespace(username="kid"))
    assert e.value.status_code == 403
    assert os.path.exists(smb_deleted / recycle_bin.BIN / "files" / "essay.odt")
