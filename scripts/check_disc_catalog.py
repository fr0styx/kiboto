"""Checks the Virtual Machines download catalog against the vendors' own servers (weekly in CI).

    python scripts/check_disc_catalog.py [--summary $GITHUB_STEP_SUMMARY] [--json out.json] [id ...]

For every entry (backend/services/vm_catalog.py) it asks for the download's address the way the
NAS fetches it (safe_fetch: every redirect checked, five at most) without downloading it, compares
the size the server gives with the pinned size, reads the checksum file or page the checksum was
pinned from and looks for the pinned checksum in it, and asks for each mirror address.

Exits 1 when a download or checksum address no longer answers, when a size differs, or when the
vendor no longer publishes the pinned checksum: the entry needs pinning again. A mirror that does
not answer is only listed, since most are archive addresses that fill once a newer release is out.
Nothing here runs in the normal test suite, which never uses the network.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import pathlib
import sys
from collections.abc import Callable
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from backend.services import safe_fetch, vm_catalog  # noqa: E402

CHECKSUM_MAX = 4 * 1024 * 1024  # a checksum file or page is small; read no more than this
GITHUB_API = "https://api.github.com/"
USER_AGENT = "Kiboto-Hypervisor/2.0"  # as the NAS downloads (api/vms.py): some mirrors refuse others
FAILED = (OSError, ValueError, http.client.HTTPException)  # ValueError: safe_fetch's UnsafeURLError


def _headers(url: str, token: str) -> dict[str, str]:
    headers = {"User-Agent": USER_AGENT}
    if token and url.startswith(GITHUB_API):  # GitHub's per-address limit is shared on a runner
        headers["Authorization"] = f"Bearer {token}"
    return headers


def probe(url: str, token: str = "") -> tuple[int, int]:
    """(status, size) of an address, without its body: HEAD, then GET when HEAD is refused."""
    for method in ("HEAD", "GET"):
        try:
            resp = safe_fetch.safe_open(url, method=method, headers=_headers(url, token), timeout=30)
        except FAILED:  # refused, unresolvable, too many redirects
            continue
        try:
            if method == "HEAD" and resp.status in (403, 405):
                continue  # a server that answers HEAD differently from GET
            return resp.status, int(resp.headers.get("Content-Length") or 0)
        finally:
            resp.close()
    return 0, 0


def fetch_text(url: str, token: str = "") -> str:
    """A checksum file or page, as text ("" when it does not answer)."""
    try:
        resp = safe_fetch.safe_open(url, headers=_headers(url, token), timeout=30)
    except FAILED:
        return ""
    try:
        return resp.read(CHECKSUM_MAX).decode("utf-8", "replace") if resp.status == 200 else ""
    finally:
        resp.close()


def digest_of(entry: dict[str, Any]) -> str:
    return str(entry.get("sha512") or entry.get("sha256") or "").lower()


def check_entry(
    entry: dict[str, Any],
    probe_fn: Callable[[str], tuple[int, int]],
    text_fn: Callable[[str], str],
) -> dict[str, Any]:
    """What is wrong with one entry ("problems", which fail the run) and what is only noted."""
    problems: list[str] = []
    notes: list[str] = []
    url = str(entry.get("download_url") or "")
    if not url:  # Windows: the person saves it from Microsoft's page
        status, _ = probe_fn(str(entry.get("guided_url") or ""))
        if status != 200:
            problems.append(f"guided page answers {status or 'nothing'}")
        return {"id": entry["id"], "problems": problems, "notes": notes}
    mirrors = {m: probe_fn(m) for m in entry.get("mirror_urls") or []}
    status, size = probe_fn(url)
    if status != 200:
        # the NAS goes on to the mirrors (api/vms.py _first_answer): a mirror that answers will do
        working = [m for m, (m_status, _) in mirrors.items() if m_status == 200]
        if not working:
            problems.append(f"download answers {status or 'nothing'}")
        else:
            notes.append(f"download answers {status or 'nothing'}; {working[0]} does")
            size = mirrors[working[0]][1]
    if entry.get("size_bytes") and size and size != entry["size_bytes"]:
        problems.append(f"download is {size} bytes, pinned {entry['size_bytes']}")
    source = str(entry.get("checksum_url") or "")
    if source:
        text = text_fn(source).lower()
        if not text:
            problems.append("checksum source does not answer")
        elif digest_of(entry) not in text:
            problems.append("the pinned checksum is no longer the one published")
    else:
        notes.append("no checksum source (pinned from a measured download)")
    notes += [f"mirror not there (yet): {m}" for m, (m_status, _) in mirrors.items() if m_status != 200]
    return {"id": entry["id"], "problems": problems, "notes": notes}


def report(results: list[dict[str, Any]]) -> str:
    bad = [r for r in results if r["problems"]]
    lines = [f"## Disc image catalog: {len(results) - len(bad)} of {len(results)} entries fine", ""]
    for r in results:
        mark = "needs pinning again" if r["problems"] else "fine"
        lines.append(f"- **{r['id']}**: {mark}")
        lines += [f"  - {p}" for p in r["problems"]]
        lines += [f"  - ({n})" for n in r["notes"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("ids", nargs="*", help="only these catalog entries")
    ap.add_argument("--summary", help="also append the report to this Markdown file")
    ap.add_argument("--json", help="also write the results to this file")
    args = ap.parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN", "")
    entries = [e for e in vm_catalog.CATALOG if not args.ids or e["id"] in args.ids]
    results = []
    for entry in entries:
        result = check_entry(entry, lambda u: probe(u, token), lambda u: fetch_text(u, token))
        print(f"{entry['id']}: {'; '.join(result['problems']) or 'fine'}", flush=True)
        results.append(result)
    text = report(results)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as f:
            f.write(text)
    if args.json:
        pathlib.Path(args.json).write_text(json.dumps(results, indent=1), encoding="utf-8")
    return 1 if any(r["problems"] for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
