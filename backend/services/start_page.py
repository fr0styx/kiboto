"""Kiboto's start page kept by the browser (later-sw): an administrator's switch, off unless turned on.

When it is on, the start page (index.html) is answered with KEEP_HEADER and the service worker
(frontend/public/sw.js) keeps that copy: Kiboto opens at once from it, and a clear "can't be reached"
page shows instead of the browser's error. Without the header the worker drops what it kept, so turning
the switch off is the kill switch for every browser at its next visit. The page is the same for
everyone (no account, no answers, no files), so keeping it shows nobody anything of anyone.
Kept in the data folder and read on each load of the start page (a small file, cached a few seconds).
"""

import os

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, read_json, read_json_cached

FILE = "start_page.json"
KEEP_HEADER = "X-Kiboto-Keep-Start"


def _path() -> str:
    return os.path.join(config.DATA_DIR, FILE)


def keeps(fresh: bool = False) -> bool:
    """Whether browsers keep the start page (off unless an administrator turned it on)."""
    raw = read_json(_path(), {}) if fresh else read_json_cached(_path(), {})
    return isinstance(raw, dict) and raw.get("keep") is True


def set_keep(on: bool) -> bool:
    atomic_write_json(_path(), {"keep": bool(on)})
    logger.info("[Start page] browsers %s the start page", "keep" if on else "no longer keep")
    return keeps(fresh=True)
