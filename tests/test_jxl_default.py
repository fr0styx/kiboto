"""JPEG XL photos are read on new installs only (photo_settings, install_defaults): a missing household
value is a new install's, on; an install set up before keeps them off, written down once at its
first start with this version; an administrator's choice is never changed."""

import json

import pytest

from backend.services import install_defaults, photo_formats, photo_settings

STEP = {"photos_jxl": install_defaults.STEPS["photos_jxl"]}


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(photo_settings, "_house_file", lambda: str(tmp_path / "photo_household.json"))
    monkeypatch.setattr(install_defaults, "STEPS", STEP)  # the other steps write outside DATA_DIR
    monkeypatch.setattr(photo_formats, "jxl_decoder", lambda: True)
    return tmp_path


def _stored(tmp_path, data):
    (tmp_path / "photo_household.json").write_text(json.dumps(data))


def _house(tmp_path):
    return json.loads((tmp_path / "photo_household.json").read_text())


def test_a_new_install_reads_jpeg_xl():
    install_defaults.apply_once(existing_install=False)
    assert install_defaults.apply_steps(existing_install=False) == ["photos_jxl"]
    assert photo_settings.household()["jxl"] is True
    assert ".jxl" in photo_settings.extra_image_exts()


def test_an_upgraded_install_with_nothing_stored_keeps_it_off(data_dir):
    install_defaults.apply_once(existing_install=True)
    assert install_defaults.apply_steps(existing_install=True) == ["photos_jxl"]
    assert _house(data_dir) == {"jxl": False}
    assert photo_settings.household()["jxl"] is False
    assert ".jxl" not in photo_settings.extra_image_exts()
    assert install_defaults.apply_steps(existing_install=True) == []  # once


def test_an_install_set_up_after_b11_keeps_it_off_on_the_upgrade(data_dir):
    """FM-4: the marker says new, but users.db was there before this start and the step is missing."""
    with open(install_defaults._marker(), "w", encoding="utf-8") as f:
        json.dump({"existing": False, "at": 1.0, "steps": ["ai_search"]}, f)
    assert install_defaults.apply_steps(existing_install=True) == ["photos_jxl"]
    assert photo_settings.household()["jxl"] is False


@pytest.mark.parametrize("existing", [True, False])
@pytest.mark.parametrize("chosen", [True, False])
def test_a_stored_choice_is_kept_either_way(data_dir, existing, chosen):
    _stored(data_dir, {"jxl": chosen, "raw": True})
    install_defaults.apply_once(existing_install=existing)
    install_defaults.apply_steps(existing_install=existing)
    assert _house(data_dir) == {"jxl": chosen, "raw": True}
    assert photo_settings.household()["jxl"] is chosen
    assert (".jxl" in photo_settings.extra_image_exts()) is chosen


def test_an_administrator_can_still_turn_it_either_way(data_dir):
    install_defaults.apply_once(existing_install=True)
    install_defaults.apply_steps(existing_install=True)
    assert photo_settings.save_household({"jxl": True})["jxl"] is True
    photo_settings.keep_jxl_off()  # written down once: the choice stays
    assert photo_settings.household()["jxl"] is True
    assert photo_settings.save_household({"jxl": False})["jxl"] is False
    assert photo_settings.save_household({"jxl": "yes"})["jxl"] is False  # only true or false


def test_without_a_decoder_nothing_is_read_even_when_on(monkeypatch):
    monkeypatch.setattr(photo_formats, "jxl_decoder", lambda: False)
    assert photo_settings.household()["jxl"] is True
    assert ".jxl" not in photo_settings.extra_image_exts()
