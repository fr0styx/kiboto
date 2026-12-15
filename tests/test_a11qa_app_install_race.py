"""A11-QA-21: the once-a-minute look adopts a new container mid-install, before an adult's own
install from My apps reaches "success". The installer must still be let in, as when the install
adopts it first; an app someone already chose for stays as they chose."""

from types import SimpleNamespace

import pytest

from backend.services import app_access_new as new
from backend.services import app_access_store as store
from backend.services import app_center_prefs as prefs
from tests.test_appcv_c_access import T0, _install, box  # noqa: F401  (the NAS fixture)

JO = {"id": "u-jo", "username": "jo", "since": T0 + 90}  # the install started at T0 + 90


@pytest.fixture(autouse=True)
def _saved_at_the_watchers_tick(monkeypatch):
    """The store stamps a record with the clock: the watcher's tick saves at T0 + 120."""
    monkeypatch.setattr(store, "time", SimpleNamespace(time=lambda: T0 + 120))


def test_the_watcher_adopting_first_does_not_lock_the_installer_out(box):  # noqa: F811
    _install(box, "vaultwarden", 8097, at=T0 + 100)
    assert new.apply(box["rows"], T0 + 120) == ["vaultwarden"]  # the watcher's tick, mid-install
    assert store.record("vaultwarden")["who"]["mode"] == "admins"
    assert not store.let_installer_in("vaultwarden", "", T0 + 90)  # an install with no account adds nobody
    assert new.adopt("vaultwarden", installer=JO, now=T0 + 160)  # then the install's own success
    assert store.record("vaultwarden")["who"] == {"mode": "some", "people": ["u-jo"], "groups": []}


def test_a_choice_made_since_is_kept(box):  # noqa: F811
    _install(box, "vaultwarden", 8097, at=T0 + 100)
    new.apply(box["rows"], T0 + 120)
    store.share("vaultwarden", {"mode": "admins"}, None, False, None, actor="admin")  # an admin chose
    assert not new.adopt("vaultwarden", installer=JO, now=T0 + 160)
    assert store.record("vaultwarden")["who"]["mode"] == "admins"


def test_an_app_open_to_everyone_stays_so(box):  # noqa: F811
    prefs.save({"new_open": "everyone"})
    _install(box, "mealie", 9000, at=T0 + 100)
    new.apply(box["rows"], T0 + 120)
    assert not new.adopt("mealie", installer=JO, now=T0 + 160)
    assert store.record("mealie")["who"]["mode"] == "everyone"


def test_apps_from_before_are_never_given_to_an_installer(box):  # noqa: F811
    assert not new.adopt("jellyfin", installer=JO, now=T0 + 160)
    assert store.record("jellyfin")["who"]["mode"] == "admins"


def test_an_app_adopted_before_the_install_started_is_not_the_installers(box):  # noqa: F811
    """An administrator's own install of the same app, adopted before Jo's install began: never Jo's."""
    _install(box, "vaultwarden", 8097, at=T0 + 100)
    new.apply(box["rows"], T0 + 120)
    late = {**JO, "since": T0 + 130}
    assert not new.adopt("vaultwarden", installer=late, now=T0 + 160)
    assert not new.adopt("vaultwarden", installer={"id": "u-jo", "username": "jo"}, now=T0 + 160)  # no start time
    assert store.record("vaultwarden")["who"]["mode"] == "admins"
