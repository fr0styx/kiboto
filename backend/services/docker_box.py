"""The kiboto-docker container and Kiboto stay one version (OSIMAGE-14).

In the Companion's install files the Docker socket lives in a container of its own, kiboto-docker,
made from the same image as Kiboto. Its allow-list proxy is code from that image, so the two must
not drift apart: Kiboto's own update recreates both on the same image
(backend/services/self_updater.py), and at every start Kiboto asks the proxy which build it runs
(backend.docker_proxy.VERSION_PATH). When the two differ, Kiboto says so in its health answer
(/api/health "checks"), in the log and as an alert, with the plain fix, and keeps working.
"""

import contextlib
import json
import logging
import os
import socket
import time

from backend import docker_proxy

logger = logging.getLogger("kiboto.docker_box")

CONTAINER = "kiboto-docker"
REPORTED = "docker-box-reported"  # in the data folder: the pair of versions last reported
ASK_TRIES = 5  # a container just recreated may take a moment to put its socket back
OLDER = "an older version"  # what an answer from a proxy that predates the version question means

# what the check found at this start: "" (no kiboto-docker here), "ok" or "other_version"
STATE: dict[str, str] = {"check": "", "theirs": "", "ours": ""}


def ask_version(sock: str, timeout: float = 3.0) -> str | None:
    """The build the proxy at `sock` runs; OLDER when it answers without knowing the question;
    None when it does not answer."""
    raw = b""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(sock)
            s.sendall(f"GET {docker_proxy.VERSION_PATH} HTTP/1.0\r\nHost: docker\r\n\r\n".encode("latin-1"))
            while len(raw) < 65536:
                chunk = s.recv(4096)
                if not chunk:
                    break
                raw += chunk
    except OSError:
        return None
    head, _, body = raw.partition(b"\r\n\r\n")
    status = head.split(b" ", 2)[1:2]
    if status != [b"200"]:
        return OLDER if head.startswith(b"HTTP/") else None
    try:
        said = json.loads(body or b"{}").get("version")
    except (ValueError, AttributeError):
        return OLDER
    return str(said) if said else OLDER


def fix_words(theirs: str, ours: str) -> str:
    return (
        f"The kiboto-docker container runs {theirs}, Kiboto runs {ours}. Update kiboto-docker to the "
        "same version as Kiboto: on Unraid, update it on the Docker tab; with Docker Compose, run "
        "docker compose pull, then docker compose up -d. Kiboto keeps working meanwhile."
    )


def check(sock: str, data_dir: str) -> str:
    """At start, once the proxy's socket is there: "ok", "other_version", or "" when it did not
    answer (Kiboto has said there is no Docker then). Never raises."""
    ours = docker_proxy.own_version()
    theirs = None
    for attempt in range(ASK_TRIES):
        theirs = ask_version(sock)
        if theirs is not None:
            break
        if attempt + 1 < ASK_TRIES:
            time.sleep(1)
    if theirs is None:
        STATE.update(check="", theirs="", ours=ours)
        return ""
    if theirs == ours:
        STATE.update(check="ok", theirs=theirs, ours=ours)
        return "ok"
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
    """For /api/health: "" where there is no kiboto-docker container, else "ok" or "other_version"
    (never "failed": Docker still works through it, so Kiboto is not degraded)."""
    return STATE["check"]
