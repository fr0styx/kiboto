"""The drive the apps live on: whether it sleeps, and what "Free up space…" could give back on it now.

Both are asked without waking it. Whether it sleeps is read for the apps' data folder and Docker's
own folder (sleep_wait). What can be freed comes from Docker's own records of its images and its
build cache (GET /system/df for those two kinds), the same sums `docker system df` shows; volumes
are left out, because Docker measures them by reading every file in them. Nothing is asked of
Docker while the drive sleeps (App Center → Settings → Clean up, appcv-d).
"""

from __future__ import annotations

from typing import Any

from backend.config import logger


def asleep() -> bool:
    """Whether the drive under the apps' data folder, or under Docker's own folder, is known to be
    asleep (asked without waking it)."""
    from backend.services.app_catalog import default_storage_root
    from backend.services.container_mutator import docker_request
    from backend.services.sleep_wait import path_asleep

    places = []
    try:
        places.append(default_storage_root())
    except (OSError, ValueError, RuntimeError):
        logger.debug("[Apps disk] no apps' data folder", exc_info=True)
    try:
        st, info = docker_request("GET", "/info")
        if st == 200 and isinstance(info, dict):
            places.append(str(info.get("DockerRootDir") or ""))
    except (OSError, ValueError, RuntimeError):
        logger.debug("[Apps disk] Docker did not say where it keeps images", exc_info=True)
    return any(p and path_asleep(p) for p in places)


def unused_image_bytes(df: dict[str, Any]) -> int:
    """The bytes of images no container uses, without the layers they share with images in use."""
    images = df.get("Images") or []
    if not any(int(i.get("Containers") or 0) == 0 for i in images):
        return 0
    total = int(df.get("LayersSize") or 0) or sum(int(i.get("Size") or 0) for i in images)
    used = sum(
        max(0, int(i.get("Size") or 0) - max(0, int(i.get("SharedSize") or 0)))
        for i in images
        if int(i.get("Containers") or 0) != 0
    )
    return max(0, total - used)


def unused_cache_bytes(df: dict[str, Any]) -> int:
    return sum(int(c.get("Size") or 0) for c in df.get("BuildCache") or [] if not c.get("InUse"))


def freeable() -> dict[str, Any]:
    """{asleep, bytes}: bytes is None while the drive sleeps or Docker does not answer."""
    if asleep():
        return {"asleep": True, "bytes": None}
    from backend.services.container_mutator import docker_request

    total = 0
    for kind, count in (("image", unused_image_bytes), ("build-cache", unused_cache_bytes)):
        try:
            st, df = docker_request("GET", f"/system/df?type={kind}", timeout=60)
        except (OSError, ValueError, RuntimeError):
            logger.debug("[Apps disk] Docker did not say what %s space there is", kind, exc_info=True)
            return {"asleep": False, "bytes": None}
        if st != 200 or not isinstance(df, dict):
            return {"asleep": False, "bytes": None}
        total += count(df)
    return {"asleep": False, "bytes": total}
