"""The kiboto-docker container and Kiboto stay one version (OSIMAGE-14).

In the Companion's install files the Docker socket lives in a container of its own, kiboto-docker,
made from the same image as Kiboto. Its allow-list proxy is code from that image, so the two must
not drift apart: Kiboto's own update recreates both on the same image
(backend/services/self_updater.py), and at every start Kiboto asks the proxy which build it runs
(backend.docker_proxy.VERSION_PATH). When the two differ, Kiboto says so in its health answer
(/api/health "checks"), in the log and as an alert, with the plain fix, and keeps working.
"""

import contextlib
import http.client
import json
import logging
import os
import threading
import time

from backend import config, docker_proxy, legacy_names
from backend.docker_client import UnixHTTPConnection

logger = logging.getLogger("kiboto.docker_box")

CONTAINER = "kiboto-docker"
REPORTED = "docker-box-reported"  # in the data folder: the pair of versions last reported
ASK_TRIES = 5  # a container just recreated may take a moment to put its socket back
OLDER = "an older version"  # what an answer from a proxy that predates the version question means

# A public health request must not run the startup retry loop or fan out concurrent probes.
PROBE_INTERVAL = 3.0
_PROBE_LOCK = threading.Lock()
STATE: dict[str, str] = {"check": "", "theirs": "", "ours": ""}
_checked_at = 0.0


def _get(sock: str, path: str, timeout: float) -> tuple[int, bytes]:
    try:
        with contextlib.closing(UnixHTTPConnection(sock, timeout=timeout)) as conn:
            conn.request("GET", path)
            with conn.getresponse() as response:
                return response.status, response.read(65536)
    except (OSError, http.client.HTTPException, ValueError):
        return 0, b""


def ask_version(sock: str, timeout: float = 3.0) -> str | None:
    """An older proxy refuses the local version question. A broken socket is not a version."""
    status, body = _get(sock, docker_proxy.VERSION_PATH, timeout)
    if status != 200:
        return OLDER if status in (403, 404) else None
    try:
        said = json.loads(body).get("version")
    except (ValueError, AttributeError):
        return None
    return str(said) if said else None


def _probe(sock: str) -> str | None:
    # The proxy answers its version locally even when it cannot reach Docker.
    status, body = _get(sock, "/_ping", 1.0)
    return ask_version(sock, timeout=1.0) if status == 200 and body.strip() == b"OK" else None


def fix_words(theirs: str, ours: str) -> str:
    return (
        f"The kiboto-docker container runs {theirs}, Kiboto runs {ours}. Update kiboto-docker to the "
        "same version as Kiboto: on Unraid, update it on the Docker tab; with Docker Compose, run "
        "docker compose pull, then docker compose up -d. Kiboto keeps working meanwhile."
    )


def check(sock: str, data_dir: str) -> str:
    """Check the configured Companion proxy at startup, allowing for the two containers starting together."""
    theirs = None
    for attempt in range(ASK_TRIES):
        theirs = _probe(sock)
        if theirs is not None:
            break
        if attempt + 1 < ASK_TRIES:
            time.sleep(1)
    return _record(sock, data_dir, theirs)


def _record(sock: str, data_dir: str, theirs: str | None) -> str:
    ours = docker_proxy.own_version()
    STATE.update(sock=sock)
    if theirs is None:
        STATE.update(check="failed", theirs="", ours=ours)
        return "failed"
    if theirs == ours:
        STATE.update(check="ok", theirs=theirs, ours=ours)
        return "ok"
    if STATE["theirs"] == theirs and STATE["ours"] == ours and STATE["check"] == "other_version":
        return "other_version"
    STATE.update(check="other_version", theirs=theirs, ours=ours)
    logger.warning("[DockerBox] %s", fix_words(theirs, ours))
    _report(data_dir, theirs, ours)
    return "other_version"


def _report(data_dir: str, theirs: str, ours: str) -> None:
    """An event and an alert, once for each pair of versions (a restart does not repeat them)."""
    pair = f"{theirs} {ours}"
    seen = os.path.join(data_dir, REPORTED)
    with contextlib.suppress(OSError), open(seen, encoding="utf-8") as f:
        if f.read().strip() == pair:
            return
    title = "The Docker helper is another version"
    message = fix_words(theirs, ours)
    try:
        from backend.state import add_event, event_text

        text = event_text("docker_box_version", theirs=theirs, ours=ours)
        add_event("warning", title, message, text)
        from backend.services.notifications import send_notification

        send_notification(
            title,
            message,
            level="warning",
            event_type="system",
            dedup_key=f"docker-box-{pair}",
            record=False,
            text=text,
        )
    except (OSError, RuntimeError, ValueError, TypeError) as e:  # a failing channel never stops the start
        logger.warning("[DockerBox] Could not send the alert: %s", e)
    with contextlib.suppress(OSError), open(seen, "w", encoding="utf-8") as f:
        f.write(pair)


def health_check() -> str:
    """An absent Companion proxy is optional. A configured one must actually reach Docker.

    Startup can time out before check() is even called. Retry on health requests, including
    after success, so both a late socket and a subsequent outage become visible.
    """
    global _checked_at
    sock = legacy_names.getenv("KIBOTO_DOCKER_SOCK")
    if not sock or os.path.exists(config.RAW_DOCKER_SOCK):
        # Where the raw socket is mounted, main sets this variable for its local proxy/host door.
        return ""
    same = STATE.get("sock") == sock
    if same and time.monotonic() - _checked_at < PROBE_INTERVAL:
        return STATE["check"]
    if not _PROBE_LOCK.acquire(blocking=False):
        return STATE["check"] if same else "starting"
    try:
        result = _record(sock, config.DATA_DIR, _probe(sock))
        _checked_at = time.monotonic()
        return result
    finally:
        _PROBE_LOCK.release()
