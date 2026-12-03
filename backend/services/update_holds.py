"""Why an app's new version waits for the person instead of installing by itself.

Two holds, both read by every unattended update (the daily look in app_updates and the auto
policy in docker_updates) before anything is pulled or stopped:

- An admin's password (Kiboto OS): a container the elevation policy says needs one to be
  created again (full control of the machine: elevation_password.needs, which follows
  docker_proxy.password_reasons) is never updated by itself; nobody is there to type it. The
  person is told once per new version and updates it with their password.
- A database's major version: a database image moves by itself only within the same major
  version (postgres 16.4 -> 16.6, redis 7 -> 7). A major jump (postgres 15 -> 16, mongo 7 -> 8)
  can convert the data files in place, so it waits for the person, who is offered an app
  backup first. A tag whose major can't be read ("latest", "lts") counts as a jump.
"""

from __future__ import annotations

import re
from typing import Any

# The last part of a database image's repository ("ghcr.io/immich-app/postgres" -> "postgres")
DATABASE_IMAGES = frozenset(
    {
        "postgres",
        "postgresql",
        "postgis",
        "pgvecto-rs",
        "pgvector",
        "timescaledb",
        "timescaledb-ha",
        "mysql",
        "mysql-server",
        "percona-server",
        "mariadb",
        "mongo",
        "mongodb",
        "mongodb-community-server",
        "redis",
        "redis-stack",
        "redis-stack-server",
        "valkey",
        "keydb",
        "elasticsearch",
        "opensearch",
        "influxdb",
        "couchdb",
        "clickhouse-server",
        "cassandra",
        "neo4j",
        "meilisearch",
    }
)

# "pg16", "pg14-v0.2.0" (pgvecto-rs), then a leading number: "16-alpine", "7.0.14", "v8.1"
_PG_TAG = re.compile(r"^pg(\d+)(?:\D|$)", re.I)
_NUM_TAG = re.compile(r"^v?(\d+)(?:[.\-_]|$)", re.I)


def is_database_image(image: str) -> bool:
    from backend.services.image_ref import split_ref

    if not image:
        return False
    repo = split_ref(image)[1]
    return repo.rsplit("/", 1)[-1].lower() in DATABASE_IMAGES


def major_of(tag: str) -> int | None:
    """The major version a tag names ("16-alpine" -> 16, "pg16" -> 16, "7.0.14" -> 7), None when it
    names none ("latest", "lts", "alpine")."""
    tag = str(tag or "").strip()
    m = _PG_TAG.match(tag) or _NUM_TAG.match(tag)
    return int(m.group(1)) if m else None


def database_jump(old_image: str, new_image: str) -> bool:
    """Whether moving a container from old_image to new_image is a database major-version jump
    (or may be one: another repository, or a tag whose major can't be read)."""
    from backend.services.image_ref import split_ref

    if not (is_database_image(old_image) or is_database_image(new_image)):
        return False
    old_reg, old_repo, old_tag, _ = split_ref(old_image)
    new_reg, new_repo, new_tag, _ = split_ref(new_image or old_image)
    if (old_reg, old_repo) != (new_reg, new_repo):
        return True
    old_major, new_major = major_of(old_tag), major_of(new_tag)
    return old_major is None or new_major is None or old_major != new_major


def create_body_of(inspect: dict[str, Any]) -> dict[str, Any]:
    """The create request a recreate of this container would send, as far as the elevation
    policy reads it (the image, what it runs and its host settings)."""
    config = inspect.get("Config") or {}
    body: dict[str, Any] = {"Image": config.get("Image") or "", "HostConfig": inspect.get("HostConfig") or {}}
    for key in ("Entrypoint", "Cmd"):
        if config.get(key) is not None:
            body[key] = config.get(key)
    return body


def password_reasons(inspect: dict[str, Any]) -> list[str]:
    """What in this container needs an admin's password to create it again (empty: nothing, or
    not on Kiboto OS). The elevation policy decides, so whatever it gates (full control, the
    Docker socket, and what is added to it later) holds the update."""
    from backend.services import elevation_password

    if not inspect or not elevation_password.enforced():
        return []
    return elevation_password.needs([create_body_of(inspect)])


def mark(entry: dict[str, Any], container: dict[str, Any], target_image: str) -> None:
    """Adds the holds to an update check's entry: `needs_password` (and why) for every container
    on Kiboto OS, `database_upgrade` (from -> to) when its new version is a database major jump."""
    from backend.services import elevation_password

    if elevation_password.enforced():
        from backend.services.compose_synthesizer import fetch_container_raw_inspect

        reasons = password_reasons(fetch_container_raw_inspect(str(container.get("Id") or entry.get("name") or "")))
        entry["needs_password"] = bool(reasons)
        if reasons:
            entry["password_reasons"] = reasons
    if entry.get("has_update"):
        from backend.services.image_ref import name_and_tag

        old, new = name_and_tag(str(container.get("Image") or "")), name_and_tag(target_image or "")
        if database_jump(old, new or old):
            entry["database_upgrade"] = {"from": old, "to": new or old}


def held(entry: dict[str, Any]) -> str:
    """Why an unattended update must leave this container alone: "password", "database" or ""."""
    if entry.get("needs_password"):
        return "password"
    if entry.get("database_upgrade"):
        return "database"
    return ""
