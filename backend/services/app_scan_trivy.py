"""Runs Trivy for the app image scan (ADR 0009): a short-lived container per step, never left running.

Trivy comes as its official image, pinned to the digest recorded in catalog_digests.json when this
Kiboto version was released (scripts/pin_catalog_images.py checks Aqua's signature before it records
one). Without a recorded digest the scan does not start: a tag alone could be moved to another image.

The scanner never gets the Docker socket. Kiboto exports the one image to a file in its data folder,
Trivy reads that file with no network and writes the package list (SBOM); a second run matches the list
against the weakness database, again with no network. Only the database download has network. Every
run: read-only root, all capabilities dropped, no new privileges, a memory and process limit, and
Kiboto's own user, so what it writes belongs to Kiboto. The download's temporary files (the packed
database, held twice while it is unpacked) go to the scan's own folder on disk: in the container's
/tmp they would count as memory, and they grow with every release of the database.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import shutil
from typing import Any

from backend import docker_client, docker_proxy, product, runtime
from backend.config import DATA_DIR, docker_sock, logger
from backend.fsutil import read_json

IMAGE = docker_proxy.TRIVY_IMAGE
DIR = os.path.join(DATA_DIR, docker_proxy.TRIVY_FOLDER)
NAME = "kiboto-trivy"
MEMORY = 1536 * 1024 * 1024
DB_TIMEOUT = 1800.0  # the database download on a slow line
SBOM_TIMEOUT = 1800.0  # a large image on a slow disk
MATCH_TIMEOUT = 600.0
EXPORT_TIMEOUT = 1800.0
SPARE = 1024**3  # room left on the data folder's disk after an image's export or a database's download
# what one database takes while it downloads: the packed file twice, then the unpacked one (measured Dec
# 2026: 2 x 0.16 + 2.0 GB and 2 x 1.0 + 1.6 GB), with some room to grow
DB_ROOM = {"db": 3 * 1024**3, "java-db": 5 * 1024**3}
# where the databases come from: Google's public mirror first, then GitHub's registry (docs/PRIVACY.md)
DB_REPOS = ("mirror.gcr.io/aquasec/trivy-db:2", "ghcr.io/aquasecurity/trivy-db:2")
JAVA_DB_REPOS = ("mirror.gcr.io/aquasec/trivy-java-db:1", "ghcr.io/aquasecurity/trivy-java-db:1")
# Trivy's own version check and usage report stay off; scans have no network anyway
ENV = [
    "HOME=/tmp",
    "TRIVY_NO_PROGRESS=true",
    "TRIVY_SKIP_VERSION_CHECK=true",
    "TRIVY_DISABLE_TELEMETRY=true",
]
# where the download's temporary files go: a folder on disk, not the container's /tmp (memory)
DOWNLOAD_ENV = ("TMPDIR=/download",)
_ID = re.compile(r"^sha256:([0-9a-f]{64})$")
# its binds are in Kiboto's data folder, which the Docker proxy holds as the host's: on Kiboto OS the
# root service signs a ticket for exactly this locked-down run (docker_proxy._kiboto_trivy); on the
# Companion the header alone lets it through
ELEVATED = {"X-Kiboto-Elevated": "1"}
OFFLINE = ["--cache-dir", "/cache", "--skip-db-update", "--skip-java-db-update", "--offline-scan", "--quiet"]


class TrivyError(RuntimeError):
    """Trivy could not run, or said why it stopped. error_id and error_params name the sentence in the
    reader's language, where there is one."""

    error_id = ""
    error_params: dict[str, Any] = {}


class NoRoomForDb(TrivyError):
    """The database would not fit in Kiboto's data folder."""

    error_id = "ascan.no_room"

    def __init__(self, need: int, free: int) -> None:
        self.error_params = {"need": -(-need // 10**9), "free": free // 10**9}
        super().__init__(
            "Not enough room in Kiboto's data folder: the download needs {need} GB and {free} GB is free.".format(
                **self.error_params
            )
        )


def hex_of(image_id: str) -> str:
    """The 64 hex characters of a local image id ("sha256:..."); ValueError for anything else."""
    m = _ID.match(str(image_id or ""))
    if not m:
        raise ValueError("not an image id")
    return m.group(1)


def sub(name: str) -> str:
    """A folder of the scan's own in Kiboto's data folder (cache, download, sbom, work, records)."""
    return os.path.join(DIR, name)


def image_ref() -> str:
    """Trivy's image at the digest that shipped with this version; TrivyError when none was recorded."""
    ref = docker_proxy.trivy_ref()
    if "@sha256:" not in ref:
        raise TrivyError("This Kiboto version has no tested Trivy image recorded, so the scan can't start.")
    return ref


def pinned_ok() -> bool:
    try:
        image_ref()
    except TrivyError:
        return False
    return True


def ensure_image() -> str:
    """Downloads the pinned image when it isn't here yet; the reference."""
    ref = image_ref()
    status, _ = docker_client.request("GET", f"/images/{ref}/json")
    if status == 200:
        return ref
    from backend.services.container_mutator import pull_container_image

    try:
        pull_container_image(ref, timeout=600.0)
    except RuntimeError as e:
        raise TrivyError(f"Trivy's image couldn't be downloaded: {e}") from None
    return ref


def host_dir() -> str:
    """The scan's folder as the host sees it, for the container's binds."""
    from backend.services import nas_name
    from backend.services.hw_helper_container import host_data_dir

    me = {} if runtime.native() else nas_name._self()
    base = host_data_dir(me)
    if not base:
        raise TrivyError("Kiboto's data folder isn't a folder on the host, so Trivy can't keep its files there.")
    return os.path.join(base, docker_proxy.TRIVY_FOLDER)


def _owner() -> str:
    return f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "0:0"


def spec(args: list[str], binds: list[str], network: bool, env: tuple[str, ...] = ()) -> dict[str, Any]:
    """The container for one run."""
    return {
        "Image": image_ref(),
        "Cmd": args,
        "User": _owner(),
        "Env": [*ENV, *env],
        "Labels": {"app": NAME, "managed-by": product.CONTAINER},
        "HostConfig": {
            "Binds": binds,
            "NetworkMode": "bridge" if network else "none",
            "ReadonlyRootfs": True,
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges:true"],
            "Memory": MEMORY,
            "MemorySwap": MEMORY,
            "PidsLimit": 256,
            "Tmpfs": {"/tmp": "rw,noexec,nosuid,size=256m"},
        },
    }


def unframe(raw: bytes) -> bytes:
    """A log without a terminal comes in frames: 1 byte stream, 3 zero bytes, a 4-byte length."""
    out, i = b"", 0
    while i + 8 <= len(raw) and raw[i] in (0, 1, 2) and raw[i + 1 : i + 4] == b"\0\0\0":
        size = int.from_bytes(raw[i + 4 : i + 8], "big")
        out += raw[i + 8 : i + 8 + size]
        i += 8 + size
    return out + raw[i:]


def _last_words(cid: str) -> str:
    """The last line Trivy wrote, for the error."""
    try:
        status, raw = docker_client.raw_request("GET", f"/containers/{cid}/logs?stdout=1&stderr=1&tail=20")
    except docker_client.DockerError:
        return ""
    if status != 200:
        return ""
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", unframe(raw).decode("utf-8", errors="replace"))
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return lines[-1][-300:] if lines else ""


def run(
    args: list[str],
    binds: list[str],
    network: bool = False,
    timeout: float = MATCH_TIMEOUT,
    env: tuple[str, ...] = (),
) -> None:
    """One Trivy run in a fresh container, removed afterwards. TrivyError says why it failed."""
    name = f"{NAME}-{secrets.token_hex(4)}"
    body = spec(args, binds, network, env)
    status, made = docker_client.request("POST", f"/containers/create?name={name}", body, headers=ELEVATED)
    if status not in (200, 201) or not isinstance(made, dict) or not made.get("Id"):
        raise TrivyError(f"Trivy's container could not be created ({status}).")
    cid = str(made["Id"])
    try:
        status, _ = docker_client.request("POST", f"/containers/{cid}/start")
        if status not in (204, 304):
            raise TrivyError(f"Trivy's container did not start ({status}).")
        try:
            status, done = docker_client.request("POST", f"/containers/{cid}/wait", timeout=timeout)
        except docker_client.DockerUnavailable:
            raise TrivyError(f"Trivy took longer than {int(timeout // 60)} minutes.") from None
        code = done.get("StatusCode") if isinstance(done, dict) else None
        if status != 200 or code != 0:
            raise TrivyError(_last_words(cid) or f"Trivy stopped with code {code}.")
    finally:
        try:
            docker_client.request("DELETE", f"/containers/{cid}?force=true")
        except docker_client.DockerError:
            logger.warning("[AppScan] could not remove %s", name)


def _empty(name: str) -> None:
    """Removes what is in one of the scan's folders for files of the moment."""
    shutil.rmtree(sub(name), ignore_errors=True)
    os.makedirs(sub(name), exist_ok=True)


def clear_leftovers() -> None:
    """What a run cut off by a restart or a power cut left behind: its container, which may still be
    writing, then its files (a half download, an image's export). Only while no run is under way."""
    if not os.path.isdir(DIR):
        return
    base = host_dir()
    status, rows = docker_client.request("GET", "/containers/json?all=1", timeout=10.0)
    if status != 200 or not isinstance(rows, list):
        raise TrivyError(f"Docker did not list its containers ({status}).")
    for c in rows:
        folders = [str(m.get("Source") or "") for m in c.get("Mounts") or []]
        # by its folder too: a second Kiboto on the same Docker has runs of its own
        if (c.get("Labels") or {}).get("app") == NAME and any(f.startswith(base + "/") for f in folders):
            docker_client.request("DELETE", f"/containers/{c.get('Id')}?force=true")
    for name in ("download", "work"):
        _empty(name)


def _room_for_db(name: str) -> None:
    """NoRoomForDb when a database would fill the disk Kiboto keeps its own data on. The one it
    replaces makes room as the new one is unpacked over it."""
    old = 0
    with contextlib.suppress(OSError):
        old = sum(e.stat().st_size for e in os.scandir(os.path.join(sub("cache"), name)) if e.is_file())
    need = max(DB_ROOM[name] - old, DB_ROOM[name] // 2) + SPARE
    free = shutil.disk_usage(sub("cache")).free
    if free < need:
        raise NoRoomForDb(need, free)


def _download(name: str, args: list[str]) -> None:
    """One database, with the packed file on disk in the scan's download folder, emptied afterwards."""
    _room_for_db(name)
    base = host_dir()
    binds = [f"{base}/cache:/cache", f"{base}/download:/download"]
    try:
        run(["image", *args, "--cache-dir", "/cache"], binds, network=True, timeout=DB_TIMEOUT, env=DOWNLOAD_ENV)
    finally:
        _empty("download")


def update_db(java: bool) -> None:
    """Downloads the weakness database (and the Java one when switched on). The only run with network."""
    os.makedirs(sub("cache"), exist_ok=True)
    clear_leftovers()
    args = ["--download-db-only"]
    for repo in DB_REPOS:
        args += ["--db-repository", repo]
    _download("db", args)
    if java:
        args = ["--download-java-db-only"]
        for repo in JAVA_DB_REPOS:
            args += ["--java-db-repository", repo]
        _download("java-db", args)


def drop_java_db() -> None:
    """Frees the Java database's room when it is switched off."""
    shutil.rmtree(os.path.join(sub("cache"), "java-db"), ignore_errors=True)


def db_built_at() -> float:
    """When the database on disk was built (Trivy's own metadata), 0 when there is none."""
    from datetime import datetime

    meta = read_json(os.path.join(sub("cache"), "db", "metadata.json"), {})
    when = str(meta.get("UpdatedAt") or "") if isinstance(meta, dict) else ""
    # "2026-12-03T06:12:44.123456789Z": Python takes at most six digits of a second
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?)", when)
    return datetime.fromisoformat(m.group(1) + "+00:00").timestamp() if m else 0.0


def _room_for(image_id: str) -> None:
    status, info = docker_client.request("GET", f"/images/{image_id}/json")
    size = int(info.get("Size") or 0) if status == 200 and isinstance(info, dict) else 0
    if status != 200:
        raise TrivyError("The image is no longer there.")
    free = shutil.disk_usage(sub("work")).free
    if free < size * 1.2 + SPARE:
        raise TrivyError("Not enough room in Kiboto's data folder to read this image.")


def export(image_id: str, dest: str) -> None:
    """Writes one image as a tar file (Docker's image export of that image only)."""
    _room_for(image_id)
    conn = docker_client.UnixHTTPConnection(docker_sock(), timeout=EXPORT_TIMEOUT)
    try:
        conn.request("GET", f"/images/{image_id}/get")
        res = conn.getresponse()
        if res.status != 200:
            raise TrivyError(f"Docker did not hand over the image ({res.status}).")
        with open(dest, "wb") as fh:
            shutil.copyfileobj(res, fh, 1024 * 1024)
    except OSError as e:
        raise TrivyError(f"The image could not be read: {e}") from None
    finally:
        conn.close()


def make_sbom(image_id: str) -> str:
    """The package list of one image, kept as sbom/<hex>.cdx.json; its path."""
    hexid = hex_of(image_id)
    for name in ("sbom", "work"):
        os.makedirs(sub(name), exist_ok=True)
    tar = os.path.join(sub("work"), f"{hexid}.tar")
    out = f"{hexid}.cdx.json"
    try:
        export(image_id, tar)
        base = host_dir()
        # the database files are opened for writing even to read them: the cache stays writable
        binds = [f"{base}/cache:/cache", f"{base}/work:/work:ro", f"{base}/sbom:/out"]
        args = ["image", "--input", f"/work/{hexid}.tar", "--format", "cyclonedx", "--output", f"/out/{out}"]
        run([*args, "--cache-backend", "memory", *OFFLINE], binds, timeout=SBOM_TIMEOUT)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tar)
    return os.path.join(sub("sbom"), out)


def match(image_id: str) -> dict[str, Any]:
    """Trivy's report for one image's package list against the database on disk (no network)."""
    hexid = hex_of(image_id)
    os.makedirs(sub("work"), exist_ok=True)
    report = os.path.join(sub("work"), f"{hexid}.vuln.json")
    base = host_dir()
    binds = [f"{base}/cache:/cache", f"{base}/sbom:/in:ro", f"{base}/work:/work"]
    args = ["sbom", f"/in/{hexid}.cdx.json", "--scanners", "vuln", "--format", "json"]
    try:
        run([*args, "--output", f"/work/{hexid}.vuln.json", *OFFLINE], binds, timeout=MATCH_TIMEOUT)
        data = read_json(report, None)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(report)
    if not isinstance(data, dict):
        raise TrivyError("Trivy wrote no report.")
    return data
