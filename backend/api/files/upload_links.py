"""'Send me files' links (NFEAT-2): someone without an account drops files into one folder.

A share link of kind "upload" on a folder. Its page (under /api/fs/shared, so public links reach it
through Funnel too) has a file picker and nothing else: the folder's contents are never listed or
served. Each file is streamed to disk (no temporary copy elsewhere) as a hidden part file, then
gets its own name, never overwriting one that is there. Limits: the link's total size, enough free
disk, a per-address rate, its expiry and password like any share link, and the person who made it
must still be able to write to the folder, and in the maker's own home a file counts against
their quota. Each file that arrives is noted in the activity log, except in a private folder,
where only the maker is told, without the file's name.
"""

import asyncio
import base64
import errno
import hashlib
import html
import json
import os
import re
import secrets
import shutil
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import unquote

import aiofiles
from fastapi import HTTPException, Request
from fastapi.responses import Response

from backend import owned
from backend.config import logger
from backend.errors import ApiError, said
from backend.fsutil import move_to_free_name, new_file
from backend.services import malware_scan, outside_page

DEFAULT_LIMIT_MB = 5 * 1024
TOLD_AFTER_S = 600  # files closer together than this are one batch: the maker hears of the first
FREE_MARGIN = 1024**3  # leave at least this much free on the disk
CHUNK = 1 << 20

_SCRIPT = r"""
const page = document.getElementById('drop');
const pick = document.getElementById('files');
const pw = document.getElementById('pw');
const list = document.getElementById('list');
const token = page.dataset.token;
const say = JSON.parse(page.dataset.say);
const why = { 401: say.wrong_pw, 403: say.unwritable, 404: say.closed, 410: say.closed, 413: say.no_room, 429: say.busy, 507: say.disk_full };
function row(name) {
  const li = document.createElement('li');
  li.textContent = name + ' … ';
  const s = document.createElement('span');
  li.append(s);
  list.append(li);
  return s;
}
function send(file) {
  return new Promise((done) => {
    const state = row(file.name);
    const x = new XMLHttpRequest();
    x.open('POST', token + '/upload');
    x.setRequestHeader('X-File-Name', encodeURIComponent(file.name));
    if (pw && pw.value) x.setRequestHeader('X-Share-Password', pw.value);
    x.upload.onprogress = (e) => { if (e.lengthComputable) state.textContent = Math.round(100 * e.loaded / e.total) + '%'; };
    x.onload = () => {
      state.textContent = x.status === 200 ? say.sent : why[x.status] || say.failed.replace('{status}', x.status);
      done();
    };
    x.onerror = () => { state.textContent = say.dropped; done(); };
    x.send(file);
  });
}
async function sendAll(files) { for (const f of files) await send(f); pick.value = ''; }
pick.addEventListener('change', () => sendAll([...pick.files]));
page.addEventListener('dragover', (e) => { e.preventDefault(); page.classList.add('over'); });
page.addEventListener('dragleave', () => page.classList.remove('over'));
page.addEventListener('drop', (e) => { e.preventDefault(); page.classList.remove('over'); sendAll([...e.dataTransfer.files]); });
"""
_SCRIPT_HASH = base64.b64encode(hashlib.sha256(_SCRIPT.encode()).digest()).decode()
CSP = (
    f"default-src 'none'; script-src 'sha256-{_SCRIPT_HASH}'; style-src 'unsafe-inline'; "
    "connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'"
)


# the script's words, in the visitor's language: (key, English) by the name the script reads
_SAID = {
    "sent": ("outside.send_sent", "sent"),
    "failed": ("outside.send_failed", "not sent ({status})"),
    "dropped": ("outside.send_dropped", "not sent: the connection dropped"),
    "wrong_pw": ("outside.send_wrong_pw", "not sent: the password is missing or wrong"),
    "no_room": ("outside.send_no_room", "not sent: this link has no room left for that file"),
    "disk_full": ("outside.send_disk_full", "not sent: this Kiboto has no room for that file"),
    "closed": ("outside.send_closed", "not sent: this link no longer works"),
    "busy": ("outside.send_busy", "not sent: too many files at once. Try again later."),
    "unwritable": (
        "outside.send_unwritable",
        "not sent: the folder doesn't take files right now. Tell the person who sent you the link.",
    ),
}

UNWRITABLE = (
    "Kiboto can't write into this folder, so a send-me-files link can't put files there. Choose another folder."
)


def unwritable() -> ApiError:
    """The refusal for a folder Kiboto's own account can't write into (T20-3): to the maker when the
    link is made, to the sender (their page says it in their language) when a file arrives."""
    return ApiError(403, UNWRITABLE, "upload_link_unwritable", text=said("upload_link_unwritable"))


def writable(folder: str) -> bool:
    """Kiboto's own account (the web process) may make files in the folder."""
    return os.path.isdir(folder) and os.access(folder, os.W_OK | os.X_OK)


def page(token: str, item: dict[str, Any], lang: str = "en") -> Response:
    """The drop page in the visitor's language (OS9-UI-7): who asks, the limit, a password field
    when the link has one."""
    esc = html.escape
    label = str(item.get("label") or outside_page.say(lang, "outside.send_folder", "a folder"))
    limit = int(item.get("max_upload_mb") or DEFAULT_LIMIT_MB)
    title = outside_page.say(lang, "outside.send_title", "Send files")
    # the folder's name goes in bold: the sentence is escaped around it
    to = esc(outside_page.say(lang, "outside.send_to", "Send files to {folder}.", folder="\x00"))
    to = to.replace("\x00", f"<strong>{esc(label)}</strong>")
    hint = outside_page.say(
        lang,
        "outside.send_hint",
        "Choose files or drop them here. You can't see what is in the folder. Up to {mb} MB in all.",
        mb=f"{limit:,}",
    )
    pw_word = esc(outside_page.say(lang, "outside.pw_label", "Password"))
    pw = (
        f'<input type="password" id="pw" autocomplete="off" placeholder="{pw_word}" aria-label="{pw_word}">'
        if item.get("has_password")
        else ""
    )
    pick = esc(outside_page.say(lang, "outside.send_pick", "Choose files"))
    said = esc(json.dumps({name: outside_page.say(lang, key, en) for name, (key, en) in _SAID.items()}))
    body = f"""<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport"
content="width=device-width,initial-scale=1"><title>{esc(title)}</title><style>body{{font-family:system-ui;background:#0b0f14;
color:#e5e7eb;display:flex;min-height:100vh;align-items:center;justify-content:center;margin:0}}#drop{{background:#111827;
padding:24px;border-radius:12px;width:min(420px,90vw);border:2px dashed #374151}}#drop.over{{border-color:#0ea5e9}}
input{{width:100%;box-sizing:border-box;padding:10px;margin-top:10px;border-radius:8px;border:1px solid #374151;
background:#0b0f14;color:#fff}}small{{color:#9ca3af}}ul{{padding-left:18px;word-break:break-all}}</style></head><body>
<main id="drop" data-token="{esc(token)}" data-say="{said}"><div>{to}</div>
<small>{esc(hint)}</small>
{pw}<input type="file" id="files" multiple aria-label="{pick}"><ul id="list" aria-live="polite"></ul></main><script>{_SCRIPT}</script></body></html>"""
    return Response(
        content=body,
        media_type="text/html",
        headers={"Content-Security-Policy": CSP, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def safe_name(raw: str) -> str:
    """The sender's file name as a plain name in the folder: no path, no control characters, not
    hidden, not one of Kiboto's own part files."""
    name = unquote(raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    if name.startswith((".", "~")):
        name = "_" + name.lstrip(".~")
    name = name.rstrip(". ")  # Windows can't open a name ending in a dot or a space
    if name in ("", "_"):
        name = "file"
    return name[:200]


def land(part: str, folder: str, name: str) -> str:
    """Puts the finished part file in the folder under the first free name (two senders'
    "scan.pdf" arriving at the same moment both stay)."""
    final = move_to_free_name(part, folder, name)
    if final is None:
        raise HTTPException(status_code=409, detail="Too many files with that name.")
    return final


# Bytes of files still arriving, per link: the link's allowance and the disk's room are checked
# against them too, or uploads sent side by side each passed the check and together went past it.
_ARRIVING: dict[str, int] = {}
_ARRIVING_LOCK = threading.Lock()


@contextmanager
def room(key: str, item: dict[str, Any], size: int, folder: str) -> Iterator[None]:
    """Holds `size` bytes of the link's allowance and of the folder's disk while a file arrives and
    until it is counted; 413 when the link has no room left, 507 when the disk has none."""
    limit = int(item.get("max_upload_mb") or DEFAULT_LIMIT_MB) * 1024**2
    free = shutil.disk_usage(folder).free
    with _ARRIVING_LOCK:
        held = _ARRIVING.get(key, 0)
        if size > limit - int(item.get("received_bytes") or 0) - held:
            raise HTTPException(status_code=413, detail="This link has no room left for that file.")
        if size + FREE_MARGIN > free - sum(_ARRIVING.values()):
            raise ApiError(507, "The NAS doesn't have room for that file.", error="disk_full")
        _ARRIVING[key] = held + size
    maker, hold = str(item.get("created_by") or ""), "upload-link-" + secrets.token_hex(8)
    try:
        _within_quota(maker, folder, size, hold)
        yield
    finally:
        from backend.services.user_spaces import release_upload

        release_upload(maker, hold)
        with _ARRIVING_LOCK:
            left = _ARRIVING.get(key, 0) - size
            if left > 0:
                _ARRIVING[key] = left
            else:
                _ARRIVING.pop(key, None)


def _within_quota(maker: str, folder: str, size: int, hold: str) -> None:
    """Into the maker's own home, a file counts against the maker's quota like their own upload,
    held until it lands. Outsiders filled the pool past it where Kiboto keeps the limit itself
    (OS10-SEC-15). 413, as for a link with no room left: the sender is told the same."""
    from backend.services.user_spaces import QuotaExceeded, check_upload

    try:
        check_upload(maker, os.path.join(folder, ".kb-upload"), size, key=hold)
    except QuotaExceeded:
        raise HTTPException(status_code=413, detail="This link has no room left for that file.") from None


async def receive(item: dict[str, Any], folder: str, request: Request) -> tuple[str, int]:
    """Streams the request body into the folder; returns (the name it got, its size)."""
    declared = request.headers.get("content-length")
    if not declared or not declared.isdigit():
        raise HTTPException(status_code=411, detail="The upload needs its size (Content-Length).")
    size = int(declared)
    left = int(item.get("max_upload_mb") or DEFAULT_LIMIT_MB) * 1024**2 - int(item.get("received_bytes") or 0)
    if size > left:
        raise HTTPException(status_code=413, detail="This link has no room left for that file.")
    free = await asyncio.to_thread(lambda: shutil.disk_usage(folder).free)
    if size + FREE_MARGIN > free:
        raise ApiError(507, "The NAS doesn't have room for that file.", error="disk_full")
    name = safe_name(request.headers.get("x-file-name") or "")
    part = os.path.join(folder, f".kb-upload-{secrets.token_hex(6)}.part")
    written = 0
    try:
        try:
            async with aiofiles.open(part, "wb", opener=new_file) as f:
                async for chunk in request.stream():
                    written += len(chunk)
                    if written > size:
                        raise HTTPException(status_code=400, detail="The file was bigger than it said.")
                    await f.write(chunk)
        except OSError as e:
            if e.errno not in (errno.EACCES, errno.EPERM, errno.EROFS):
                raise
            logger.warning("[UploadLink] Kiboto can't write into %s", folder)
            raise unwritable() from None
        if written != size:
            raise HTTPException(status_code=400, detail="The upload stopped before the end.")
        final = await asyncio.to_thread(land, part, folder, name)
        part = ""
        await asyncio.to_thread(owned.like_folder, final)
        malware_scan.queue_scan(final, "upload_link", str(item.get("created_by") or ""))  # NFEAT-11
        return os.path.basename(final), written
    finally:
        if part and await asyncio.to_thread(os.path.exists, part):
            await asyncio.to_thread(os.remove, part)


def in_a_home(path: str) -> bool:
    """The folder is, or is inside, a person's private folder."""
    from backend import places

    real = os.path.realpath(str(path or ""))
    return any(real.startswith(root.rstrip("/") + "/") for root in places.homes_roots())


def note(item: dict[str, Any], name: str, size: int, ip: str) -> None:
    """A file came in through a send-me-files link: the household's log names it (never in a private
    folder), and the link's maker is told once per batch (notifcv-b: the first file after TOLD_AFTER_S
    of quiet), by push and by their own choices for "Files came in through my upload link"."""
    from backend.state import add_event, event_text

    label = item.get("label") or os.path.basename(str(item.get("path") or ""))
    home = in_a_home(str(item.get("path") or ""))
    if time.time() - float(item.get("last_received_at") or 0) > TOLD_AFTER_S:
        # no file name: what arrives in a private folder is written nowhere (OS10-SEC-15)
        from backend.services.notifications import alert_text, tell_about_me

        tell_about_me(
            str(item.get("created_by") or ""),
            "files_upload",
            "Files received",
            f"A file ({size:,} bytes) arrived in {label} through your send-me-files link.",
            "info",
            text=alert_text("files_home", size=f"{size:,}", folder=label),
            mail_without_choices=home,  # a private folder's maker was always told by e-mail
        )
    if home:
        logger.info("[UploadLink] a file (%s bytes) arrived in a private folder from %s", size, ip)
        return
    add_event(
        "info",
        "Files received",
        f"{name} ({size:,} bytes) arrived in {label} through a send-me-files link",
        event_text("files_received", name=name, size=f"{size:,}", folder=label),
    )
    logger.info("[UploadLink] %s (%s bytes) into %s from %s", name, size, label, ip)


def counted(item: dict[str, Any], size: int) -> dict[str, Any]:
    item["received_bytes"] = int(item.get("received_bytes") or 0) + size
    item["received_count"] = int(item.get("received_count") or 0) + 1
    item["last_received_at"] = time.time()
    return item
