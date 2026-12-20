"""SEC-38: the browser gets catalog logos from Kiboto, and every outside host the code can
contact is listed in docs/PRIVACY.md (or is only a link, an example or a namespace)."""

import glob
import os
import re

import pytest

from backend.services import catalog_logos

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 64
ICON = "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/jellyfin.png"


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog_logos, "cache_dir", lambda: str(tmp_path))
    return tmp_path


@pytest.mark.parametrize(
    "url,ok",
    [
        (ICON, True),
        ("https://raw.githubusercontent.com/a/b/main/logo.png", True),
        ("http://cdn.jsdelivr.net/x.png", False),
        ("https://evil.example/x.png", False),
        ("https://cdn.jsdelivr.net.evil.example/x.png", False),
        ("https://user:pw@cdn.jsdelivr.net/x.png", False),
        ("https://cdn.jsdelivr.net:8443/x.png", False),
        ("https://cdn.jsdelivr.net/../x.png", False),
        ("not a url", False),
    ],
)
def test_only_the_logo_hosts(url, ok):
    assert catalog_logos.allowed(url) is ok


def test_the_fetched_address_is_rebuilt_from_the_allow_list():
    assert catalog_logos.rebuilt(ICON) == ICON
    assert (
        catalog_logos.rebuilt("https://cdn.jsdelivr.net/a b/c%20d.png?x=1#y")
        == "https://cdn.jsdelivr.net/a%20b/c%20d.png"
    )
    with pytest.raises(ValueError):
        catalog_logos.rebuilt("https://evil.example/x.png")


def test_fetched_once_then_served_from_the_cache(cache):
    calls = []

    def fetcher(url):
        calls.append(url)
        return PNG, "image/png"

    assert catalog_logos.logo(ICON, fetcher) == (PNG, "image/png")
    assert catalog_logos.logo(ICON, fetcher) == (PNG, "image/png")
    assert len(calls) == 1
    assert any(name.endswith(".png") for name in os.listdir(cache))


@pytest.mark.parametrize(
    "data,ctype",
    [
        (b"<svg onload=alert(1)>", "image/svg+xml"),  # SVG can carry script: never served
        (b"<html>", "text/html"),
        (b"GIF8" + b"x" * 10, "image/png"),  # says PNG, isn't
        (b"\x89PNG\r\n\x1a\n" + b"x" * catalog_logos.MAX_BYTES, "image/png"),  # too big
    ],
)
def test_anything_but_a_small_raster_image_is_refused(cache, data, ctype):
    calls = []

    def fetcher(url):
        calls.append(url)
        return data, ctype

    assert catalog_logos.logo(ICON, fetcher) is None
    assert catalog_logos.logo(ICON, fetcher) is None  # and not asked again for a day
    assert len(calls) == 1


def test_a_host_outside_the_list_is_never_asked(cache):
    def fetcher(url):
        raise AssertionError("fetched")

    assert catalog_logos.logo("https://tracker.example/logo.png", fetcher) is None


def test_the_route(cache, monkeypatch, client, auth_headers):
    fetched = []
    monkeypatch.setattr(catalog_logos, "fetch", lambda url: fetched.append(url) or (PNG, "image/png"))
    monkeypatch.setattr(catalog_logos, "_known", {"at": 0.0, "urls": frozenset()})
    monkeypatch.setattr("backend.services.app_catalog.get_all_catalog_apps", lambda: [{"id": "a", "logo": ICON}, {}])
    headers = auth_headers
    # a file on a logo host that no app in the catalog names: not fetched (code scanning 494)
    stray = ICON.rsplit("/", 1)[0] + "/someone-elses-file.png"
    assert catalog_logos.allowed(stray)
    assert client.get("/api/docker/catalog/logo", params={"url": stray}, headers=headers).status_code == 404
    assert fetched == []
    r = client.get("/api/docker/catalog/logo", params={"url": ICON}, headers=headers)
    assert r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert (
        client.get(
            "/api/docker/catalog/logo", params={"url": "https://evil.example/x.png"}, headers=headers
        ).status_code
        == 404
    )


# Hosts in the code that Kiboto never contacts by itself: links people may click, documentation,
# XML namespaces, examples and placeholders, and addresses on the person's own network.
NOT_CONTACTED = {
    "in-toto.io",  # identifiers in signed statements, not addresses
    # issuers of signing identities a catalog source's signature names (appcv-d), compared, never asked
    "gitlab.com",
    "accounts.google.com",
    "login.microsoftonline.com",
    "sigstore.dev",
    "www.w3.org",
    "schemas.openxmlformats.org",
    "schemas.dmtf.org",  # XML namespaces of an exported machine's OVF description
    "calendarserver.org",  # XML namespaces of the CalDAV answers phones read (ADR 0026)
    "subsonic.org",  # the XML namespace of the music server's answers to phone players (mkt-s)
    "apple.com",
    "www.vmware.com",
    "www.microsoft.com",  # the Windows 11 page a person opens; Kiboto downloads nothing from it
    "www.pfsense.org",  # the pfSense download page a person opens for a router (vmnet-2); Kiboto downloads nothing
    # vendor checksum pages a disc image's pinned checksum was read from; only the repository's weekly check
    # (scripts/check_disc_catalog.py) reads them again, never the NAS
    "api.pop-os.org",
    "www.haiku-os.org",
    "app.lizardbyte.dev",  # Sunshine's and Moonlight's own pages, linked from the Gaming PC (vm_gpu)
    "moonlight-stream.org",
    "www.urbackup.org",  # the UrBackup client page Backup › Computers names as text and a QR code (mkt-f)
    "syncthing.net",  # the Syncthing download page Sync with your computer names as text (mkt-k)
    "example.com",
    "nas.example.com",
    "auth.example.com",
    "nextcloud.example.com",
    "headscale.example.com",  # the placeholder of the Headscale address (COMP-01)
    "netbird.example.com",  # the placeholder of a self-hosted NetBird server (SET-16N)
    "rclone.org",
    # App Center's app page links to where an app's image is published (appui-a); the browser opens them
    "docs.linuxserver.io",
    "quay.io",
    "hub.docker.com",
    "restic.net",
    "caddyserver.com",
    "selfh.st",
    "www.ubuntu.com",
    "www.openstreetmap.org",
    "host.docker.internal",
    "hooks.slack.com",
    "s3.us-west-000.backblazeb2.com",
    "discord.com",
    "calendar.google.com",
    "token.actions.githubusercontent.com",
    "graph.microsoft.com",
    "apps.apple.com",  # store links on the family invite page, opened by the visitor (NFEAT-1)
    "play.google.com",
    "www.backblaze.com",  # where Drive Health's failure rates come from (drive_risk.py), named, never opened
    # names of XML vocabularies in the messages Windows uses to find computers (wsd_responder.py):
    # they are written into the messages, never opened
    "schemas.xmlsoap.org",
    "schemas.microsoft.com",
    # names of the XMP vocabularies in a photo's sidecar (photo_xmp.py, photo_rotate.py): never opened
    "ns.adobe.com",
    "purl.org",
    "darktable.sf.net",
    "www.digikam.org",
}


def _hosts():
    files = glob.glob(os.path.join(ROOT, "backend", "**", "*.py"), recursive=True)
    files += [
        f
        for f in glob.glob(os.path.join(ROOT, "frontend", "src", "**", "*.*"), recursive=True)
        if f.endswith((".js", ".html")) and "__tests__" not in f and os.sep + "locales" + os.sep not in f
    ]
    files.append(os.path.join(ROOT, "frontend", "index.html"))
    found = {}
    for f in files:
        with open(f, encoding="utf-8") as fh:
            for m in re.finditer(r"https?://([a-zA-Z0-9.-]+\.[a-z]{2,})", fh.read()):
                found.setdefault(m.group(1).lower(), os.path.relpath(f, ROOT))
    return found


def test_every_outside_host_is_in_the_privacy_doc():
    with open(os.path.join(ROOT, "docs", "PRIVACY.md"), encoding="utf-8") as f:
        privacy = f.read().lower()
    own_network = (".local", ".lan", ".internal", ".home.arpa")
    undocumented = {
        h: f for h, f in _hosts().items() if h not in NOT_CONTACTED and not h.endswith(own_network) and h not in privacy
    }
    assert not undocumented, (
        "these hosts can be contacted but docs/PRIVACY.md doesn't say when; add them to its table "
        f"(or to NOT_CONTACTED if the code only links to them): {undocumented}"
    )


def test_a_logo_address_is_taken_from_the_catalog(monkeypatch):
    monkeypatch.setattr(catalog_logos, "_known", {"at": 0.0, "urls": frozenset()})
    reads = []

    def apps():
        reads.append(1)
        return [{"logo": ICON}, {"logo": ""}, {"name": "no logo"}, "not an app"]

    own = catalog_logos.from_catalog(str(ICON), apps)
    assert (
        own == ICON and catalog_logos.from_catalog(ICON, apps) == ICON and len(reads) == 1
    )  # the list is kept a while
    assert catalog_logos.from_catalog("", apps) is None
    assert catalog_logos.from_catalog("https://cdn.jsdelivr.net/gh/x/y/z.png", apps) is None
    assert len(reads) == 1  # an unknown address does not make Kiboto read the catalog on every request
