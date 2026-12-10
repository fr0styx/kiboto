"""A removed person's folder on Kiboto OS: root renames, gives or deletes it (files.retire_home),
from the door's own reading of the name, and only once the person is gone."""

import pytest

from backend.services import host_door
from backend.services import user_spaces as us


def test_the_web_process_asks_the_door_for_the_usual_folder(monkeypatch, tmp_path):
    from backend import door

    asked = []
    monkeypatch.setattr(us, "_through_door", lambda: True)
    monkeypatch.setattr(us, "homes_root", lambda: str(tmp_path))
    monkeypatch.setattr(door, "call", lambda op, **kw: asked.append((op, kw)) or {"files": "deleted"})
    assert us.retire_home("Anna", "delete", home=str(tmp_path / "anna")) == {"files": "deleted"}
    assert asked == [("files.retire_home", {"username": "Anna", "files": "delete", "give_to": "", "aside": False})]
    # a folder somewhere else is not the door's to touch: handled here, and missing here
    assert us.retire_home("anna", "delete", home=str(tmp_path / "elsewhere")) == {"files": "none"}
    assert len(asked) == 1
    with pytest.raises(ValueError):
        us.retire_home("anna", "burn")


def test_the_door_checks_the_name_the_person_the_choice_and_who_gets_it(monkeypatch, tmp_path):
    done = []
    people = {"ben"}
    from backend.services import door_homes

    monkeypatch.setattr(
        door_homes, "retire", lambda u, f, g="", aside=False: done.append((u, f, g)) or ({"files": f}, "")
    )
    monkeypatch.setattr(us, "_with_snapshots", lambda d, person, files, new="": d)
    monkeypatch.setattr("backend.users_db.get_user_by_username", lambda u: {"username": u} if u in people else None)
    for bad in ("../etc", "-rf", "", "a/b"):
        with pytest.raises(ValueError):
            us.retire_in_door(bad, "delete")
    with pytest.raises(ValueError):
        us.retire_in_door("ben", "delete")  # still has an account
    with pytest.raises(ValueError):
        us.retire_in_door("anna", "burn")
    with pytest.raises(ValueError):
        us.retire_in_door("anna", "give", "nobody")
    assert us.retire_in_door("Anna", "give", "ben") == {"files": "give"}
    assert done == [("Anna", "give", "ben")]  # by name in the door's own homes folder (door_homes)


def test_the_operation_is_registered():
    op = host_door.OPERATIONS["files.retire_home"]
    assert op.args == {
        "username": host_door.TEXT,
        "files": host_door.TEXT,
        "give_to": host_door.TEXT,
        "aside": host_door.ON,
    }
