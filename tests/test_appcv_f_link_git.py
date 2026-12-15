"""appcv-f: Add your own app › From a link fetches the link's Compose file for review (no catalog entry,
the catalog's host checks); the Git sheet shows the day a commit was applied and what a waiting one
changes."""

import pytest
import yaml

from backend.services import app_catalog, git_stacks, link_compose
from backend.services import template_import as ti
from tests.test_adr11_git_stacks import NEW, _connect, _got, repo  # noqa: F401 (the fixture)
from tests.test_appcv_c_access import _login
from tests.test_template_import import CASAOS, UNRAID_XML

FILE = "name: recipes\nservices:\n  recipes:\n    image: example/recipes:1.5\n"


@pytest.fixture
def web(monkeypatch):
    """The internet as a table of addresses; what each fetch asked for is kept."""
    pages: dict = {}
    seen: list = []

    def fake(url, context="public", **kw):
        seen.append((url, context, kw.get("max_bytes")))
        if url not in pages:
            return 404, {}, b""
        return 200, {}, pages[url].encode()

    import backend.services.safe_fetch as sf

    monkeypatch.setattr(sf, "safe_fetch", fake)
    monkeypatch.setattr(app_catalog, "save_sideloaded_apps", lambda items: pytest.fail("nothing joins the catalog"))
    return pages, seen


def test_a_compose_link_comes_back_as_it_is_with_the_catalogs_host_checks(web):
    pages, seen = web
    pages["https://example.org/recipes/compose.yaml"] = FILE
    out = link_compose.compose_from_link(" https://example.org/recipes/compose.yaml ")
    assert out == {"compose": FILE, "name": "recipes", "kind": "compose", "warnings": []}
    # the same context as an app added from a link to the catalog: the internet or the home network
    assert seen == [("https://example.org/recipes/compose.yaml", "lan", ti.MAX_BYTES)]
    pages["http://192.0.2.7/x.yml"] = "services:\n  Web.Site:\n    image: nginx\n"
    assert link_compose.compose_from_link("http://192.0.2.7/x.yml")["name"] == "web-site"


def test_an_unraid_template_becomes_a_compose_file_of_its_main_part(web):
    pages, _ = web
    pages["https://example.org/jellyfin.xml"] = UNRAID_XML
    out = link_compose.compose_from_link("https://example.org/jellyfin.xml")
    assert out["kind"] == ti.UNRAID and out["name"] == "jellyfin"
    svc = yaml.safe_load(out["compose"])["services"]["jellyfin"]
    assert svc["image"] == "lscr.io/linuxserver/jellyfin"
    assert svc["ports"] == ["8096:8096"]
    assert svc["volumes"] == ["./appdata:/config", "./media:/data/movies"]
    assert svc["environment"]["PUID"] == "99" and svc["environment"]["TZ"] == "Etc/UTC"
    assert "privileged" not in svc and "devices" not in svc  # left out, and said
    assert out["warnings"] == ["Uses the host device /dev/dri"]


def test_a_casaos_app_keeps_its_main_part_and_says_what_it_left_out(web):
    pages, _ = web
    pages["https://example.org/immich.yml"] = CASAOS
    out = link_compose.compose_from_link("https://example.org/immich.yml")
    services = yaml.safe_load(out["compose"])["services"]
    assert list(services) == ["immich"] and out["kind"] == ti.CASAOS
    assert not any("docker.sock" in v for v in services["immich"]["volumes"])
    assert any("database" in w for w in out["warnings"])


def test_a_store_folder_is_read_through_the_template_fetch(web, monkeypatch):
    asked = []
    monkeypatch.setattr(ti, "fetch", lambda url: asked.append(url) or (FILE, {}))
    out = link_compose.compose_from_link("https://github.com/example/apps/tree/main/recipes")
    assert asked == ["https://github.com/example/apps/tree/main/recipes"] and out["compose"] == FILE


@pytest.mark.parametrize(
    "url, text, why",
    [
        ("ftp://example.org/x", None, "http"),
        ("https://example.org/missing", None, "HTTP 404"),
        ("https://example.org/empty", "   ", "empty"),
        ("https://example.org/page", "<html>hello</html>", "not an Unraid template"),
        ("https://example.org/bad.yml", "services:\n  web: [\n", "not valid YAML"),
        ("https://example.org/list.yml", "services:\n", "no services"),
    ],
)
def test_what_is_not_a_compose_file_says_why(web, url, text, why):
    pages, _ = web
    if text is not None:
        pages[url] = text
    with pytest.raises(ti.TemplateError, match=why):
        link_compose.compose_from_link(url)


def test_names_and_a_plain_manifest(web):
    assert link_compose.app_name("My App!") == "my-app"
    assert link_compose.app_name("---") == ""
    out = yaml.safe_load(link_compose.to_compose({"name": "Só", "image": "x/y:1"}))
    assert out == {"services": {"s": {"image": "x/y:1", "restart": "unless-stopped"}}}
    assert "app:" in link_compose.to_compose({"image": "x"})


def test_the_route_needs_manage_rights_and_says_a_refusal_in_the_readers_words(client, auth_headers, web):
    pages, _ = web
    pages["https://example.org/recipes/compose.yaml"] = FILE
    res = client.post(
        "/api/docker/convert/link", json={"url": "https://example.org/recipes/compose.yaml"}, headers=auth_headers
    )
    assert res.status_code == 200 and res.json()["name"] == "recipes"
    res = client.post("/api/docker/convert/link", json={"url": "https://example.org/nope"}, headers=auth_headers)
    assert res.status_code == 400
    assert res.json()["error"] == "convert_refused" and res.json()["text"]["msg_key"] == "srv.convert_refused"
    viewer = _login(client, "linkviewer", "share_user")
    res = client.post(
        "/api/docker/convert/link", json={"url": "https://example.org/recipes/compose.yaml"}, headers=viewer
    )
    assert res.status_code == 403


def test_a_failed_download_is_a_refusal_too(client, auth_headers, monkeypatch):
    import backend.services.safe_fetch as sf

    def down(url, **kw):
        raise OSError("timed out")

    monkeypatch.setattr(sf, "safe_fetch", down)
    res = client.post("/api/docker/convert/link", json={"url": "https://example.org/x.yml"}, headers=auth_headers)
    assert res.status_code == 400 and "timed out" in res.json()["text"]["params"]["reason"]


def test_the_day_it_was_applied_and_what_a_waiting_commit_changes(repo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(git_stacks.time, "time", lambda: 1764666000.0)
    _connect()
    assert git_stacks.pending_diff("shop").count("+    image: nginx:1.27") == 1  # nothing applied yet: all of it
    git_stacks.apply("shop", "c1", False)
    view = git_stacks.view("shop")
    assert view["applied_at"] == 1764666000.0 and view["pending"] is None
    assert git_stacks.pending_diff("shop") == ""
    repo["remote"], repo["got"] = "r2", _got("c2", NEW.replace("1.27", "1.28"))
    git_stacks.check("shop")
    diff = git_stacks.pending_diff("shop")
    assert "-    image: nginx:1.27" in diff and "+    image: nginx:1.28" in diff
    rec = git_stacks.record("shop")
    git_stacks._put("shop", {**rec, "pending": {**rec["pending"], "commit": "other"}})
    assert git_stacks.pending_diff("shop") == ""  # the copy kept is of another commit


def test_the_git_read_carries_the_difference_only_when_a_commit_waits(client, auth_headers, repo):  # noqa: F811
    _connect()
    got = client.get("/api/docker/apps/shop/git", headers=auth_headers).json()
    assert "+    image: nginx:1.27" in got["diff"]
    git_stacks.apply("shop", "c1", False)
    got = client.get("/api/docker/apps/shop/git", headers=auth_headers).json()
    assert got["diff"] == "" and got["git"]["applied_at"] > 0
