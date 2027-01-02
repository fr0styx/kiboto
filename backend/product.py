"""The product's names, in one place (the Kiboto rebrand; the old ones are in legacy_names)."""

NAME = "Kiboto"
AI_NAME = "Kib"
SLUG = "kiboto"
IMAGE_REPO = "fr0styx/kiboto"  # ghcr.io/<this>
GITHUB_REPO = "fr0styx/kiboto"
CONTAINER = "kiboto"  # Kiboto's own container on a new install
IMAGE = "ghcr.io/" + IMAGE_REPO
HOST_APPDATA = "/mnt/user/appdata/kiboto"  # Unraid's appdata folder on a new install
MANAGED_LABEL = "com.kiboto.managed"  # on what Kiboto installs: it stops only its own apps on a power cut
APP_LABEL = "com.kiboto.app"  # on an app's own network (NSEC-10)
FOLLOW_TAG_LABEL = "kiboto.image.follow-tag"  # a pinned image whose updates follow its tag
# Containers that are part of Kiboto beside its own (docker-compose.yml): the Docker allow-list
# proxy (docker_box.CONTAINER, which a test keeps equal) and the fan watchdog. Kiboto reaches Docker
# only through the first, so stopping or recreating it from the list of apps cuts Kiboto off.
PART_CONTAINERS = ("kiboto-docker", "kiboto-fan-watchdog")
PART_OF_KIBOTO = "Part of Kiboto; it is updated with Kiboto, not from the list of apps."


def managed_labels() -> dict[str, str]:
    """The label that marks a container or network as Kiboto's (old names are only read: legacy_names)."""
    return {MANAGED_LABEL: "1"}


def follow_tag_labels() -> dict[str, str]:
    return {FOLLOW_TAG_LABEL: "1"}


def is_part(name: str | None) -> bool:
    """A container that ships with Kiboto (PART_CONTAINERS): never stopped, removed, recreated or
    updated from the list of apps."""
    return str(name or "").lstrip("/").lower() in PART_CONTAINERS


def is_headscale(name: str, labels: object = None) -> bool:
    """The server and its saved predecessor share one database and one lifecycle."""
    return name.lstrip("/") in ("kiboto-headscale", "kiboto-headscale-previous") or (
        isinstance(labels, dict) and labels.get("kiboto.part") == "headscale"
    )
