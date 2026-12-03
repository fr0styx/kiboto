"""What an app's update is, for the update dialog: from which tag and digest to which, whether it
jumps a major version, where its release notes are, and whether its tag is pinned.

Versions are read from image tags ("1.2.3", "v2.0", "4.0.8.1874-ls250", "16-alpine") and from the
local image's label org.opencontainers.image.version. A tag like "latest" names no version: then
the jump is only known when the tags differ. A full version tag ("1.2.3") is pinned: it never moves
to another version, it only gets the same version rebuilt (WUD-style rules).

Everything here reads what the update check already found and the local image's labels: no
network call is made.
"""

from __future__ import annotations

import re
from typing import Any

_VERSION = re.compile(r"^(?:version-|v)?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?(?:[-_+](.*))?$", re.IGNORECASE)
_LS_BUILD = re.compile(r"(?:^|[-_.])ls(\d+)$", re.IGNORECASE)
_ARCH_PREFIX = re.compile(r"^(?:amd64|arm64v8|arm32v7|arm64|armhf|x86_64|aarch64)-", re.IGNORECASE)
SOURCE_LABELS = ("org.opencontainers.image.source", "org.opencontainers.image.url", "org.label-schema.vcs-url")
VERSION_LABELS = ("org.opencontainers.image.version", "org.label-schema.version")


def parse_version(tag: str | None) -> dict[str, Any] | None:
    """{"parts": (major, minor, patch, build), "ls": linuxserver build or None, "suffix": str} or
    None when the tag names no version ("latest", "stable", "alpine")."""
    text = _ARCH_PREFIX.sub("", str(tag or "").strip())
    m = _VERSION.match(text)
    if not m:
        return None
    parts = tuple(int(g) for g in m.groups()[:4] if g is not None)
    suffix = m.group(5) or ""
    ls = _LS_BUILD.search(suffix)
    return {"parts": parts, "ls": int(ls.group(1)) if ls else None, "suffix": suffix}


def major_jump(old: str | None, new: str | None) -> bool:
    """True when both name a version and their major numbers differ."""
    a, b = parse_version(old), parse_version(new)
    return bool(a and b and a["parts"][0] != b["parts"][0])


def pinned_tag(tag: str | None) -> bool:
    """A full version (major.minor.patch, or a linuxserver build): it never moves to another one."""
    v = parse_version(tag)
    return bool(v and (len(v["parts"]) >= 3 or v["ls"] is not None))


def changelog_url(labels: dict[str, Any] | None) -> str | None:
    """The release notes: the GitHub releases page of the image's source repository, when the image
    says where its source is and it is on GitHub."""
    from backend.services.app_catalog import github_repo

    for key in SOURCE_LABELS:
        repo = github_repo(str((labels or {}).get(key) or ""))
        if repo:
            return f"https://github.com/{repo}/releases"
    return None


def _digest(value: Any) -> str | None:
    text = str(value or "")
    if "@" in text:
        text = text.split("@", 1)[1]
    return text or None


def _label_version(labels: dict[str, Any] | None) -> str | None:
    for key in VERSION_LABELS:
        value = str((labels or {}).get(key) or "").strip()
        if value:
            return value
    return None


def build(entry: dict[str, Any], labels: dict[str, Any] | None = None) -> dict[str, Any]:
    """The `update` record of one update-check entry; `labels` are the local image's."""
    from backend.services.image_ref import split_ref

    image = str(entry.get("image") or "")
    target = str(entry.get("tested_image") or image)
    from_tag = split_ref(image)[2] if image else None
    to_tag = split_ref(target)[2] if target else None
    from_version = _label_version(labels) or (from_tag if parse_version(from_tag) else None)
    to_version = to_tag if to_tag != from_tag and parse_version(to_tag) else None
    return {
        "from_tag": from_tag,
        "to_tag": to_tag,
        "from_digest": _digest(entry.get("local_digest")),
        "to_digest": _digest(entry.get("remote_digest")),
        "from_version": from_version,
        "to_version": to_version,
        "major_jump": major_jump(from_version or from_tag, to_version or to_tag) if to_version else False,
        "changelog_url": changelog_url(labels),
        "pinned": entry.get("status") == "pinned" or pinned_tag(from_tag),
    }
