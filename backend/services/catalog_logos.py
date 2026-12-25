"""App catalog logos through Kiboto (SEC-38).

The catalog's logos live on raw.githubusercontent.com (the dashboard-icons set, and some catalog
sources) and, for older catalog sources and installed apps' labels, on cdn.jsdelivr.net. The browser used to load them from there, so opening
the catalog told those services which apps someone was looking at. Now the browser asks
Kiboto (/api/docker/catalog/logo), which fetches each logo once, keeps it in DATA_DIR, and
serves the copy. Only those two hosts, https, and raster images up to 512 KB; anything else
gets no logo and the card shows the category's icon instead.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from backend.config import DATA_DIR, logger

LOGO_HOSTS = ("cdn.jsdelivr.net", "raw.githubusercontent.com")
MAX_BYTES = 512 * 1024
# a logo is an image file: plain path characters and an image extension, nothing else on those hosts
# (a query is dropped when the address is rebuilt)
LOGO_PATH = re.compile(r"/[A-Za-z0-9 ._~@+/()-]{1,300}\.(?:png|jpe?g|gif|webp)", re.IGNORECASE)
TIMEOUT = 8.0
KNOWN_SECS = 60.0  # how long the catalog's list of logo addresses is kept
MISS_RELOAD_SECS = 5.0  # an address not on the list: the list is read again, but not on every request
_known: dict[str, Any] = {"at": 0.0, "urls": frozenset()}
MISS_SECS = 24 * 3600  # a logo that isn't there (or isn't a small picture) isn't asked for again for a day
RETRY_SECS = 600  # one the host couldn't hand out just then (no network, a timeout, 403/429/5xx): ten minutes
LOGO_MAX_EDGE = 128
LOGO_WEBP_QUALITY = 82
_SKIP_UPGRADE: set[tuple[str, int]] = set()
_SKIP_UPGRADE_MAX = 2048
TYPES = {  # what the server says it is -> the bytes it must start with
    "image/webp": b"RIFF",
    "image/png": b"\x89PNG\r\n\x1a\n",
    "image/jpeg": b"\xff\xd8\xff",
    "image/gif": b"GIF8",
}


def cache_dir() -> str:
    return os.path.join(DATA_DIR, "cache", "logos")


def from_catalog(url: str, apps: Callable[[], list[dict[str, Any]]]) -> str | None:
    """The catalog's own copy of this logo address, when one of its apps has it. Kiboto then fetches
    an address the catalog names, never one the caller wrote: the two logo hosts serve anyone's
    files, so "a path on those hosts" was still the caller's choice (CodeQL py/partial-ssrf)."""
    now = time.time()
    age = now - _known["at"]
    if age > KNOWN_SECS or (url not in _known["urls"] and age > MISS_RELOAD_SECS):
        listed = frozenset(str(a.get("logo") or "") for a in apps() if isinstance(a, dict))
        _known.update(at=now, urls=listed)
    return next((own for own in _known["urls"] if own and own == url), None)


def allowed(url: str) -> bool:
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return (
        u.scheme == "https"
        and (u.hostname or "") in LOGO_HOSTS
        and u.port in (None, 443)
        and not u.username
        and not u.password
        and ".." not in urllib.parse.unquote(u.path)
        and bool(LOGO_PATH.fullmatch(urllib.parse.unquote(u.path)))
    )


class _SameHostRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102 (urllib's hook)
        if not allowed(newurl):
            raise urllib.error.HTTPError(newurl, code, "redirect off the logo hosts", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def rebuilt(url: str) -> str:
    """The address Kiboto fetches: the host is one of LOGO_HOSTS' own strings and the path is quoted,
    so nothing from the request decides where the connection goes (CodeQL py/full-ssrf)."""
    if not allowed(url):
        raise ValueError("not a logo host")
    u = urllib.parse.urlsplit(url)
    host = next(h for h in LOGO_HOSTS if h == u.hostname)
    return f"https://{host}{urllib.parse.quote(urllib.parse.unquote(u.path), safe='/@:+-._~')}"


def fetch(url: str) -> tuple[bytes, str]:
    """The logo's bytes and media type, from one of the logo hosts only."""
    target = rebuilt(url)
    opener = urllib.request.build_opener(_SameHostRedirects)
    req = urllib.request.Request(target, headers={"User-Agent": "Kiboto-catalog/1.0", "Accept": "image/*"})
    with opener.open(req, timeout=TIMEOUT) as r:  # noqa: S310 (https to LOGO_HOSTS only, checked above)
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        data = r.read(MAX_BYTES + 1)
    return data, ctype


def _write(path: str, data: bytes) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def _valid(data: bytes, ctype: str) -> bool:
    magic = TYPES.get(ctype)
    return bool(magic) and len(data) <= MAX_BYTES and data.startswith(magic)


def _lasting(error: Exception | None) -> bool:
    """Whether a failed fetch says the logo isn't there, rather than that the host couldn't hand it out
    just then (jsDelivr answers 403 for files it hasn't cached, PK-3)."""
    if not isinstance(error, urllib.error.HTTPError):
        return False
    return error.code < 500 and error.code not in (403, 408, 429)


def _mark_miss(path: str, secs: float) -> None:
    """Notes a logo as not there for `secs` (the file's age is what logo() reads)."""
    with open(path, "w", encoding="utf-8"):
        pass
    at = time.time() - MISS_SECS + secs
    os.utime(path, (at, at))


def _optimize_logo(data: bytes, ctype: str) -> tuple[bytes, str]:
    """Resizes raster logos to at most 128x128 RGBA WebP (q=82, metadata stripped) to cut wire bytes.
    Animated GIFs/WebPs or undecodable inputs fall back cleanly to the original bytes."""
    if ctype not in TYPES:
        return data, ctype
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as img:
            if getattr(img, "is_animated", False) and getattr(img, "n_frames", 1) > 1:
                return data, ctype
            orig_max = max(img.size)
            has_alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)
            work = img.convert("RGBA" if has_alpha else "RGB")
            if orig_max > LOGO_MAX_EDGE:
                work.thumbnail((LOGO_MAX_EDGE, LOGO_MAX_EDGE), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            work.save(out, format="WEBP", quality=LOGO_WEBP_QUALITY, method=4)
            webp = out.getvalue()
            if webp and len(webp) < len(data):
                return webp, "image/webp"
    except (OSError, ValueError, ImportError):
        return data, ctype
    return data, ctype


def logo(url: str, fetcher: Callable[[str], tuple[bytes, str]] | None = None) -> tuple[bytes, str] | None:
    """The cached logo for url (fetched the first time), or None when there is none to show."""
    fetcher = fetcher or fetch
    if not allowed(url):
        return None
    key = hashlib.sha256(url.encode()).hexdigest()[:40]
    base = os.path.join(cache_dir(), key)
    for ctype in TYPES:
        path = f"{base}.{ctype.split('/')[1]}"
        if os.path.exists(path):
            with open(path, "rb") as f:
                data = f.read()
            if ctype != "image/webp":
                try:
                    mtime_ns = os.stat(path).st_mtime_ns
                except OSError:
                    mtime_ns = 0
                skip_key = (path, mtime_ns)
                if skip_key not in _SKIP_UPGRADE:
                    opt_data, opt_ctype = _optimize_logo(data, ctype)
                    if opt_ctype == "image/webp":
                        _write(f"{base}.webp", opt_data)
                        try:
                            os.remove(path)
                        except OSError:
                            logger.debug("catalog logo old cache removal skipped")
                        return opt_data, opt_ctype
                    if len(_SKIP_UPGRADE) >= _SKIP_UPGRADE_MAX:
                        _SKIP_UPGRADE.clear()
                    _SKIP_UPGRADE.add(skip_key)
            return data, ctype
    miss = base + ".miss"
    if os.path.exists(miss) and time.time() - os.path.getmtime(miss) < MISS_SECS:
        return None
    os.makedirs(cache_dir(), exist_ok=True)
    failed: Exception | None = None
    try:
        data, ctype = fetcher(url)
    except Exception as e:
        logger.debug(f"catalog logo not fetched: {type(e).__name__}")
        data, ctype, failed = b"", "", e
    if not _valid(data, ctype):
        _mark_miss(miss, RETRY_SECS if failed is not None and not _lasting(failed) else MISS_SECS)
        return None
    data, ctype = _optimize_logo(data, ctype)
    _write(f"{base}.{ctype.split('/')[1]}", data)
    return data, ctype
