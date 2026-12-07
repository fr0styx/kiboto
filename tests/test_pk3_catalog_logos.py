"""PK-3: every App Center logo resolves through the catalog logo route.

MiniDLNA named an icon the dashboard-icons set doesn't have, and the set was read from jsDelivr,
which refuses any file of it that it hasn't cached already (the set is over its 50 MB package
limit), so PhotoPrism's logo came and went. The set is now read from GitHub itself."""

import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from backend.services import catalog_logos
from backend.services.catalog_templates import CURATED_APP_CATALOG, ICON_URL

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 64


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog_logos, "cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr(catalog_logos, "_known", {"at": 0.0, "urls": frozenset()})
    return tmp_path


def _logos() -> list[str]:
    return sorted({str(a["logo"]) for a in CURATED_APP_CATALOG if a.get("logo")})


def test_the_icon_set_is_read_from_github():
    assert ICON_URL.startswith("https://raw.githubusercontent.com/homarr-labs/dashboard-icons/")
    assert next(a for a in CURATED_APP_CATALOG if a["id"] == "minidlna")["logo"] == ICON_URL.format("dlna")


def test_every_catalog_logo_resolves_through_the_route(cache, monkeypatch, client, auth_headers):
    fetched = []
    monkeypatch.setattr(catalog_logos, "fetch", lambda url: fetched.append(url) or (PNG, "image/png"))
    missing = []
    for url in _logos():
        r = client.get("/api/docker/catalog/logo", params={"url": url}, headers=auth_headers)
        if r.status_code != 200 or r.content != PNG:
            missing.append(url)
    assert not missing, f"logos the route refuses: {missing}"
    assert sorted(fetched) == _logos()  # each fetched from the address the catalog names, once


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://raw.githubusercontent.com/x.png", code, "no", {}, None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("error", "secs"),
    [
        (_http_error(404), catalog_logos.MISS_SECS),  # not there: asked again tomorrow
        (_http_error(403), catalog_logos.RETRY_SECS),  # jsDelivr's "not cached, too big a package"
        (_http_error(429), catalog_logos.RETRY_SECS),
        (_http_error(503), catalog_logos.RETRY_SECS),
        (TimeoutError("slow"), catalog_logos.RETRY_SECS),
        (urllib.error.URLError("no network"), catalog_logos.RETRY_SECS),
    ],
)
def test_a_logo_the_host_could_not_hand_out_is_asked_for_again_soon(cache, monkeypatch, error, secs):
    now = [1_800_000_000.0]
    monkeypatch.setattr(catalog_logos, "time", SimpleNamespace(time=lambda: now[0]))
    calls = []

    def fetcher(url):
        calls.append(url)
        raise error

    url = ICON_URL.format("photoprism")
    assert catalog_logos.logo(url, fetcher) is None
    now[0] += secs - 5
    assert catalog_logos.logo(url, fetcher) is None and len(calls) == 1
    now[0] += 10
    assert catalog_logos.logo(url, fetcher) is None and len(calls) == 2


def _published(url: str) -> bool | None:
    """True when GitHub has the icon, False when it answers 404, None when it can't be asked."""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Kiboto-catalog/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 (fixed https addresses)
            return (r.headers.get("Content-Type") or "").startswith("image/png")
    except urllib.error.HTTPError as e:
        return False if e.code == 404 else None
    except (urllib.error.URLError, OSError):
        return None


@pytest.mark.real_network
def test_every_catalog_logo_is_published():
    """Against GitHub (skipped without network): every name is in the set."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=8) as pool:
        found = dict(zip(_logos(), pool.map(_published, _logos()), strict=True))
    if any(v is None for v in found.values()):
        pytest.skip("GitHub could not be asked about every logo")
    missing = [u for u, ok in found.items() if not ok]
    assert not missing, f"not in the dashboard-icons set: {missing}"
