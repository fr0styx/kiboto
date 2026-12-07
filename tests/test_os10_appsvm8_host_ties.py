"""OS10-APPSVM-8: the copy before an update also keeps a part the updated one reaches by host name
only (DB_HOST=db, DATABASE_URL=...@db/...), with no depends_on and folders of its own."""

from backend.services import app_data_guard
from tests.test_fastupd_scope import _every, _names, _part, appdata  # noqa: F401 (the fixture)


def _with_env(part, *env):
    part["Config"]["Env"] = list(env)
    return part


def test_a_database_named_as_a_host_goes_with_the_app_whichever_is_updated(appdata, monkeypatch):  # noqa: F811
    root, _ = appdata
    cloud = _with_env(_part(root, "nextcloud", project="cloud"), "MYSQL_HOST=mariadb", "TZ=UTC")
    db = _part(root, "mariadb", project="cloud")
    other = _part(root, "other", project="cloud")
    assert _names(_every(monkeypatch, [cloud, db, other], [cloud])[1]) == ["nextcloud", "mariadb"]
    assert _names(_every(monkeypatch, [cloud, db, other], [db])[1]) == ["mariadb", "nextcloud"]


def test_an_address_in_a_url_and_the_container_name_count(appdata, monkeypatch):  # noqa: F811
    root, _ = appdata
    app = _with_env(_part(root, "app", project="p"), "DATABASE_URL=postgres://u:pw@P-DB-1:5432/app")
    db = _part(root, "db", project="p")
    db["Name"] = "/p-db-1"
    cache = _part(root, "cache", project="p")
    app["Config"]["Env"].append("REDIS_ADDR=cache:6379")
    assert _names(_every(monkeypatch, [app, db, cache], [app])[1]) == ["app", "p-db-1", "cache"]


def test_a_name_in_a_variable_that_holds_no_address_ties_nothing(appdata, monkeypatch):  # noqa: F811
    root, _ = appdata
    web = _with_env(_part(root, "web", project="p"), "MODE=db", "APP_NAME=db")
    db = _part(root, "db", project="p")
    assert _names(_every(monkeypatch, [web, db], [web])[1]) == ["web"]
    assert app_data_guard._hosts_named({"Config": {"Env": ["DB_HOST=", "NOEQUALS"]}}) == set()
