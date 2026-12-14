"""SET-28 Files 4: the File Explorer's view is one of the person's own preferences."""

import pytest
from pydantic import ValidationError

from backend.api.auth import FilesView, MyPreferences


def test_the_files_view_is_a_preference():
    p = MyPreferences(files={"view": "icon", "sort": "mtime", "sort_dir": "desc", "hidden": True})
    # filesui-b: one click opens, ask before the bin and the icon size are off/at their start until chosen
    choices = {"one_click": False, "ask_bin": False, "icon_size": 110}
    # filesui-c: Files' Settings › For me, at their starting values
    choices |= {"start": "home", "reopen_tabs": True, "thumbs": "awake", "conflict": "ask"}
    # filescv-c: the board's remaining For me choices; photo folders as a grid and the ending warning start on
    choices |= {"photo_grid": True, "endings": True, "dates": "relative", "thumb_max_mb": 0}
    choices |= {"folder_sizes": "size", "warn_ending": True, "drag_other": "copy"}
    assert p.model_dump()["files"] == {"view": "icon", "sort": "mtime", "sort_dir": "desc", "hidden": True, **choices}
    assert FilesView().model_dump() == {"view": "list", "sort": "name", "sort_dir": "asc", "hidden": False, **choices}
    assert MyPreferences().files is None  # not sent: not changed


def test_only_known_values():
    with pytest.raises(ValidationError):
        FilesView(view="giant")
    with pytest.raises(ValidationError):
        FilesView(sort="colour")


def test_the_persons_files_choices_are_kept():
    v = FilesView(one_click=True, ask_bin=True, icon_size=180)
    assert (v.one_click, v.ask_bin, v.icon_size) == (True, True, 180)
    for size in (40, 201):
        with pytest.raises(ValidationError):
            FilesView(icon_size=size)
