"""Consistent app data in backups (REL-20).

A backup copies files as they are. A database that writes while its files are copied can leave a
copy that won't start. So before a backup reads its folders, every running database container
whose data lies in them writes a dump next to its own files (.kiboto-dump.*), finished and
renamed into place before the copy starts: the backup then always holds one consistent copy of
each database, besides the live files. PostgreSQL (pg_dumpall), MariaDB and MySQL
(--single-transaction), Redis and Valkey (SAVE) and MongoDB (mongodump) are recognised by their
image. A dump that fails is reported and the backup goes on.
"""

import json
import os
import re
import threading
from typing import Any

from backend import legacy_names
from backend.config import logger
from backend.services import backup_mounts

DUMP_TIMEOUT = 3600
# All destinations share each database's export file. The off-site job holds
# this across its copy and calls run_dumps itself. Local exports wait too.
COPY_LOCK = threading.RLock()

# a finished dump replaces the one of the name from before the rebrand, which then goes
_PART = '> "$D/{name}.part" && mv "$D/{name}.part" "$D/{name}" && rm -f "$D/{old}"'
DUMPS: list[tuple[re.Pattern, str, str]] = [
    (
        re.compile(r"postgres|postgis|timescale|pgvecto", re.I),
        "postgres",
        'pg_dumpall -U "${POSTGRES_USER:-postgres}" '
        + _PART.format(name=".kiboto-dump.sql", old=legacy_names.OLD_DUMP_NAMES[0]),
    ),
    (
        re.compile(r"mariadb|mysql|percona", re.I),
        "mysql",
        'B=$(command -v mariadb-dump || command -v mysqldump) && P="${MARIADB_ROOT_PASSWORD:-${MYSQL_ROOT_PASSWORD:-}}" '
        '&& "$B" --all-databases --single-transaction --routines -uroot ${P:+-p"$P"} '
        + _PART.format(name=".kiboto-dump.sql", old=legacy_names.OLD_DUMP_NAMES[0]),
    ),
    (re.compile(r"redis|valkey|keydb", re.I), "redis", "redis-cli SAVE >/dev/null"),
    (
        re.compile(r"mongo", re.I),
        "mongo",
        'mongodump --quiet --archive="$D/.kiboto-dump.archive.part" '
        '&& mv "$D/.kiboto-dump.archive.part" "$D/.kiboto-dump.archive" '
        f'&& rm -f "$D/{legacy_names.OLD_DUMP_NAMES[1]}"',
    ),
]


class HookError(RuntimeError):
    pass


def database_kind(container: dict[str, Any]) -> tuple[str, str] | None:
    image = str(container.get("Image") or "")
    return next(((k, cmd) for pattern, k, cmd in DUMPS if pattern.search(image)), None)


def _dump_mount(
    container: dict[str, Any], paths: list[str], request: backup_mounts.Request, issues: list[dict[str, Any]]
) -> tuple[str, str] | None:
    """Select one writable mount. Preserve inspection failures even if Docker recovers before
    the manifest is collected, but don't flag databases belonging to unrelated projects."""
    unknown = False
    for mount in container.get("Mounts") or []:
        if not mount.get("Destination") or mount.get("RW") is False:
            continue
        if mount.get("Type") == "bind":
            source = str(mount.get("Source") or "")
            if backup_mounts.host_metadata(source):
                continue
            if not source or not backup_mounts.covered_folder(os.path.normpath(source), paths):
                unknown = True
                continue
        elif mount.get("Type") == "volume":
            source = backup_mounts.volume_folder(str(mount.get("Name") or ""), request)
            if source is None:
                unknown = True
        else:
            continue
        if source and backup_mounts.covered_folder(os.path.normpath(source), paths):
            return mount["Destination"], os.path.realpath(source)
    folder = str((container.get("Labels") or {}).get("com.docker.compose.project.working_dir") or "")
    if unknown and folder and backup_mounts.covered_folder(folder, paths):
        name = str((container.get("Names") or ["/?"])[0]).lstrip("/")
        issues.append(
            {
                "name": name,
                "kind": "inventory",
                "ok": False,
                "error": "The database location could not be confirmed in the backup.",
            }
        )
    return None


def targets(paths: list[str], *, issues: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Running database containers with data inside `paths`: where each writes its dump."""
    from backend.services import docker_client

    if issues is None:
        issues = []
    containers = backup_mounts.containers(docker_client.request, all_states=False)
    if containers is None:
        issues.append(
            {"name": "Docker", "kind": "inventory", "ok": False, "error": "Docker did not list its containers."}
        )
        return []
    found = []
    outputs: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for c in containers:
        kind = database_kind(c)
        if not kind:
            continue
        mount = _dump_mount(c, paths, docker_client.request, issues)
        if mount:
            name = str((c.get("Names") or ["/?"])[0]).lstrip("/")
            dest, folder = mount
            target = {"id": c.get("Id"), "name": name, "kind": kind[0], "cmd": kind[1], "dest": dest}
            # Resolve every destination before any export runs. PostgreSQL and
            # MariaDB both write .kiboto-dump.sql, even under different mount names.
            output = "sql" if kind[0] in ("postgres", "mysql") else kind[0]
            outputs.setdefault((folder, output), []).append(target)
    for group in outputs.values():
        if len(group) == 1:
            found.extend(group)
            continue
        for target in group:
            issues.append(
                {
                    "name": target["name"],
                    "kind": target["kind"],
                    "ok": False,
                    "error": "Another database uses the same export folder. Choose separate folders before backing up.",
                }
            )
    return found


def _demux(raw: bytes) -> str:
    """Docker's multiplexed exec output as text (8-byte frame headers removed)."""
    out, i = [], 0
    while i + 8 <= len(raw) and raw[i] in (0, 1, 2):
        size = int.from_bytes(raw[i + 4 : i + 8], "big")
        out.append(raw[i + 8 : i + 8 + size])
        i += 8 + size
    text = b"".join(out) if out else raw
    return text.decode("utf-8", errors="replace").strip()


def _exec(container_id: str, cmd: str, dest: str, timeout: int = DUMP_TIMEOUT) -> None:
    from backend.services import docker_client

    body = {"AttachStdout": True, "AttachStderr": True, "Tty": False, "Cmd": ["sh", "-c", cmd], "Env": [f"D={dest}"]}
    status, created = docker_client.request("POST", f"/containers/{container_id}/exec", body, timeout=15)
    if status not in (200, 201) or not isinstance(created, dict) or not created.get("Id"):
        raise HookError(f"could not start the dump ({status})")
    start = json.dumps({"Detach": False, "Tty": False}).encode()
    _status, raw = docker_client.raw_request("POST", f"/exec/{created['Id']}/start", start, timeout=timeout)
    _status, info = docker_client.request("GET", f"/exec/{created['Id']}/json")
    code = info.get("ExitCode") if isinstance(info, dict) else None
    if code != 0:
        lines = _demux(raw).splitlines()
        raise HookError((lines[-1] if lines else f"exit {code}")[:300])


def run_dumps(paths: list[str]) -> list[dict[str, Any]]:
    """Dumps every database whose data is in `paths`, before a backup reads them."""
    with COPY_LOCK:
        return _run_dumps(paths)


def _run_dumps(paths: list[str]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for t in targets(paths, issues=results):
        try:
            _exec(str(t["id"]), t["cmd"], t["dest"])
            results.append({"name": t["name"], "kind": t["kind"], "ok": True})
            logger.info("[Backup] %s: %s dump written before the backup", t["name"], t["kind"])
        except Exception as e:
            results.append({"name": t["name"], "kind": t["kind"], "ok": False, "error": str(e)[:300]})
            logger.warning("[Backup] %s: the %s dump failed, its live files are copied: %s", t["name"], t["kind"], e)
    return results
