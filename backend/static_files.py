"""Static file serving with precompressed copies and long-lived caching (FE-01).

The build writes name.br and name.gz next to each text asset. When the browser accepts
Brotli or gzip, that copy is sent with Content-Encoding. Files under /assets/ have content
hashes in their names, so they are cached for a year as immutable (and their stat/ETag
metadata is cached in memory to avoid redundant os.stat calls); bundled /wallpapers/,
/map/, and /vendor/ assets are cached for a week with stale-while-revalidate;
everything else (including /img/ and /zi-sprite.svg) is revalidated with 304.
"""

import os
from dataclasses import dataclass

from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

IMMUTABLE = "public, max-age=31536000, immutable"
WALLPAPER_CACHE = "public, max-age=604800, stale-while-revalidate=2592000"
REVALIDATE = "no-cache"

_LONG_CACHE_PREFIXES = ("wallpapers/", "map/", "vendor/")
_ENCODINGS = (("br", ".br"), ("gzip", ".gz"))
_IMMUTABLE_CACHE_MAX = 2048


@dataclass(frozen=True)
class _ImmutableMeta:
    full_path: str
    stat_result: os.stat_result
    content_type: str
    etag: str
    compressed: dict[str, tuple[str, os.stat_result, str]]


def _cache_control(norm: str) -> str:
    if norm.startswith("assets/"):
        return IMMUTABLE
    if norm.startswith(_LONG_CACHE_PREFIXES):
        return WALLPAPER_CACHE
    return REVALIDATE


def accepted_encodings(accept_encoding: str) -> set[str]:
    out = set()
    for part in (accept_encoding or "").lower().split(","):
        name, _, params = part.strip().partition(";")
        if params.strip().replace(" ", "") in ("q=0", "q=0.0", "q=0.00", "q=0.000"):
            continue
        if name:
            out.add(name.strip())
    return out


def pick_precompressed(full_path: str, accept_encoding: str) -> tuple[str, str] | None:
    """(compressed path, encoding) for the best precompressed copy the client accepts."""
    ok = accepted_encodings(accept_encoding)
    for enc, suffix in _ENCODINGS:
        if enc in ok and os.path.isfile(full_path + suffix):
            return full_path + suffix, enc
    return None


def _matches_inm(etag: str, inm_header: str) -> bool:
    if not etag or not inm_header:
        return False
    return etag in [t.strip() for t in inm_header.split(",")]


class CompressedStaticFiles(StaticFiles):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._immutable_cache: dict[str, _ImmutableMeta] = {}

    def _serve_from_meta(self, meta: _ImmutableMeta, headers: dict[str, str], scope: Scope) -> Response:
        ok = accepted_encodings(headers.get("accept-encoding", ""))
        chosen: tuple[str, os.stat_result, str, str | None] = (
            meta.full_path,
            meta.stat_result,
            meta.etag,
            None,
        )
        for enc, _ in _ENCODINGS:
            if enc in ok and enc in meta.compressed:
                comp_path, comp_stat, comp_etag = meta.compressed[enc]
                chosen = (comp_path, comp_stat, comp_etag, enc)
                break
        target_path, target_stat, etag, enc = chosen
        resp = self.file_response(target_path, target_stat, scope)
        resp.headers["Content-Type"] = meta.content_type
        resp.headers["Vary"] = "Accept-Encoding"
        resp.headers["Cache-Control"] = IMMUTABLE
        if enc:
            resp.headers["Content-Encoding"] = enc
        if etag:
            resp.headers["ETag"] = etag
            if _matches_inm(etag, headers.get("if-none-match", "")):
                keep = ("etag", "cache-control", "vary", "content-encoding", "last-modified")
                return Response(status_code=304, headers={k: v for k, v in resp.headers.items() if k in keep})
        return resp

    async def get_response(self, path: str, scope: Scope) -> Response:
        norm = path.replace("\\", "/").lstrip("/")
        is_immutable = norm.startswith("assets/")
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        if is_immutable and "range" not in headers and scope.get("method", "GET") in ("GET", "HEAD"):
            cached = self._immutable_cache.get(norm)
            if cached is not None:
                return self._serve_from_meta(cached, headers, scope)

        response = await super().get_response(path, scope)
        if response.status_code not in (200, 304):
            return response
        cache_ctl = _cache_control(norm)
        response.headers["Cache-Control"] = cache_ctl
        if response.status_code != 200:
            return response
        if "range" in headers:
            return response
        full_path, base_stat = self.lookup_path(path)
        if not full_path:
            return response

        if is_immutable and base_stat is not None:
            base_etag = response.headers.get("etag", "")
            ctype = response.headers.get("content-type", "application/octet-stream")
            comp_map: dict[str, tuple[str, os.stat_result, str]] = {}
            for enc, suffix in _ENCODINGS:
                cand = full_path + suffix
                if os.path.isfile(cand):
                    comp_etag = base_etag.rstrip('"') + f'-{enc}"' if base_etag else ""
                    comp_map[enc] = (cand, os.stat(cand), comp_etag)
            meta = _ImmutableMeta(full_path, base_stat, ctype, base_etag, comp_map)
            if len(self._immutable_cache) >= _IMMUTABLE_CACHE_MAX:
                self._immutable_cache.clear()
            self._immutable_cache[norm] = meta
            return self._serve_from_meta(meta, headers, scope)

        picked = pick_precompressed(full_path, headers.get("accept-encoding", ""))
        if not picked:
            response.headers["Vary"] = "Accept-Encoding"
            return response
        comp_path, enc = picked
        compressed = self.file_response(comp_path, os.stat(comp_path), scope)
        compressed.headers["Content-Type"] = response.headers.get("content-type", "application/octet-stream")
        compressed.headers["Content-Encoding"] = enc
        compressed.headers["Vary"] = "Accept-Encoding"
        compressed.headers["Cache-Control"] = cache_ctl
        if "etag" in response.headers:
            etag = response.headers["etag"].rstrip('"') + f'-{enc}"'
            compressed.headers["ETag"] = etag
            # Starlette compared If-None-Match with the plain file's tag, so a compressed copy was
            # sent whole on every revalidation (the icon sprite eight times a load): answer 304
            if _matches_inm(etag, headers.get("if-none-match", "")):
                keep = ("etag", "cache-control", "vary", "content-encoding", "last-modified")
                return Response(status_code=304, headers={k: v for k, v in compressed.headers.items() if k in keep})
        return compressed
