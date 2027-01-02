"""
Kiboto - Docker Container Update Detection & Management Subsystem
Provides zero-bandwidth remote image update checks via Docker distribution API,
individual container updates, and batch 'Update All' functionality with automated rollback.
100% OS-agnostic and hardware-agnostic.
"""

import base64
import contextvars
import hashlib
import json
import os
import socket
import threading
import time
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Optional

from backend import legacy_names, product
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json
from backend.services.container_mutator import _docker_request, pull_container_image, recreate_container
from backend.services.way_back_names import is_kept_copy

# Container update policy configuration persistence
DOCKER_POLICIES_FILE = os.path.join(DATA_DIR, "docker_update_policies.json")
_policies_lock = threading.Lock()


def get_container_update_policies() -> dict[str, str]:
    """Returns the map of container name/id to policy ('notify', 'auto', 'off')."""
    with _policies_lock:
        try:
            if os.path.exists(DOCKER_POLICIES_FILE):
                with open(DOCKER_POLICIES_FILE, encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:
            logger.warning(f"[Docker Updates] Error reading update policies: {e}")
        return {}


def get_container_update_policy(name_or_id: str) -> str:
    """Returns the update policy for a container, defaulting to 'notify'."""
    policies = get_container_update_policies()
    return policies.get(name_or_id, policies.get("default", "notify"))


def set_container_update_policy(name_or_id: str, policy: str) -> dict[str, str]:
    """Sets the update policy for a container ('notify', 'auto', 'off'); 'follow' removes the app's
    own choice, so it follows the household's default again (App Center → an app's Settings)."""
    clean_policy = (policy or "notify").lower().strip()
    if clean_policy not in ("notify", "auto", "off", "follow") or (
        clean_policy == "follow" and name_or_id == "default"
    ):
        raise ValueError("Invalid update policy. Must be 'notify', 'auto', 'off' or 'follow'.")
    with _policies_lock:
        policies = {}
        try:
            if os.path.exists(DOCKER_POLICIES_FILE):
                with open(DOCKER_POLICIES_FILE, encoding="utf-8") as f:
                    policies = json.load(f)
        except Exception:
            policies = {}
        if clean_policy == "follow":
            policies.pop(name_or_id, None)
        else:
            policies[name_or_id] = clean_policy
        try:
            atomic_write_json(DOCKER_POLICIES_FILE, policies, indent=2)
        except Exception as e:
            logger.error(f"[Docker Updates] Failed to save policies: {e}")
        return policies


# In-memory cache for update status
_update_cache: dict[str, Any] = {
    "checked_at": 0,
    "total_containers": 0,
    "updates_available_count": 0,
    "containers": {},
}
_update_lock = threading.Lock()


class UpdateRunning(ValueError):
    """This container (or its app) is being updated already: a second update at the same time
    stopped and renamed the same containers, and a way back could restore the wrong copy."""


class KeptCopy(ValueError):
    """The container is the copy an earlier update kept as the way back (way_back_names): it is
    never updated on its own. An update of one took its app's ports (13 Dec)."""


class DatabaseUpgradeWaiting(RuntimeError):
    """The update moves a database to another major version (update_holds.database_jump): it is
    made only when the person confirmed it, after being offered a backup."""

    def __init__(self, name: str, old: str, new: str):
        self.name, self.old, self.new = name, old, new
        super().__init__(f"{name}: its database would move from {old} to {new}, which can convert its data files.")


_UPDATING: set[str] = set()
_UPDATING_LOCK = threading.Lock()


def claim_update(key: str) -> bool:
    """Marks `key` (a container or an app) as being updated; False when it already is."""
    with _UPDATING_LOCK:
        if key in _UPDATING:
            return False
        _UPDATING.add(key)
        return True


def release_update(key: str) -> None:
    with _UPDATING_LOCK:
        _UPDATING.discard(key)


CACHE_TTL_SECS = 300  # 5 minutes


def load_docker_host_credentials() -> dict[str, Any]:
    """
    Parses Docker host configuration credentials from standard paths:
    1. DOCKER_CONFIG_JSON environment variable
    2. ~/.docker/config.json
    3. /root/.docker/config.json
    4. /host/root/.docker/config.json
    5. DATA_DIR/docker_config.json
    Returns the parsed 'auths' dictionary, with the sign-ins saved in App Center's settings
    (app_registries) over it.
    """
    from backend.services.app_registries import docker_auths

    return {**_host_auths(), **docker_auths()}


def _host_auths() -> dict[str, Any]:
    """The first Docker config file on this host that has sign-ins in it."""
    candidates = [
        os.environ.get("DOCKER_CONFIG_JSON"),
        os.path.expanduser("~/.docker/config.json"),
        "/root/.docker/config.json",
        "/host/root/.docker/config.json",
        os.path.join(DATA_DIR, "docker_config.json"),
    ]

    for p in candidates:
        if p and os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        auths = data.get("auths", {})
                        if isinstance(auths, dict) and auths:
                            return auths
            except Exception as e:
                logger.debug(f"[Docker Updates] Error reading docker config at {p}: {e}")
    return {}


def extract_registry_from_image(img: str) -> tuple[str, str, str]:
    """
    Parses an image string into (registry, repository, tag).
    Examples:
    - ghcr.io/org/repo:1.0 -> ('ghcr.io', 'org/repo', '1.0')
    - harbor.internal:8443/library/app:latest -> ('harbor.internal:8443', 'library/app', 'latest')
    - library/ubuntu:22.04 -> ('docker.io', 'library/ubuntu', '22.04')
    - nginx:alpine -> ('docker.io', 'library/nginx', 'alpine')
    """
    from backend.services.image_ref import split_ref

    registry, repo, tag, _ = split_ref(img)
    return registry, repo, tag


def get_registry_auth_for_image(img: str) -> dict[str, Any] | None:
    """
    Finds matching authentication configuration from Docker host credentials for the specified image.
    """
    registry, _, _ = extract_registry_from_image(img)
    auths = load_docker_host_credentials()
    if not auths:
        return None

    # Exact or normalized matching
    candidate_keys = [
        registry,
        f"https://{registry}",
        f"https://{registry}/v1/",
        f"https://{registry}/v2/",
        f"http://{registry}",
        f"http://{registry}/v1/",
    ]
    if registry in ("docker.io", "index.docker.io"):
        candidate_keys.extend(["https://index.docker.io/v1/", "index.docker.io", "docker.io"])

    for k in candidate_keys:
        if k in auths:
            val = auths[k]
            if isinstance(val, dict):
                entry = dict(val)
                entry.setdefault("serveraddress", k)
                return entry

    return None


def get_registry_auth_header(img: str) -> dict[str, str]:
    """
    Generates the X-Registry-Auth base64 JSON header required by Docker Engine API
    for private repository queries.
    """
    auth_entry = get_registry_auth_for_image(img)
    if not auth_entry:
        return {}
    try:
        raw_json = json.dumps(auth_entry).encode("utf-8")
        b64 = base64.b64encode(raw_json).decode("ascii")
        return {"X-Registry-Auth": b64}
    except Exception as e:
        logger.warning(f"[Docker Updates] Failed to encode registry auth header: {e}")
        return {}


def query_remote_registry_v2_manifest(img: str, timeout: float = 10.0) -> str | None:
    """
    Queries the remote OCI / Registry v2 manifest directly over HTTPS with Bearer or Basic authentication.
    Returns the image digest (e.g. 'sha256:...'), or None if unreadable.
    """
    registry, repo, tag = extract_registry_from_image(img)
    host = "registry-1.docker.io" if registry in ("docker.io", "index.docker.io") else registry
    url = f"https://{host}/v2/{repo}/manifests/{tag}"

    req = urllib.request.Request(url, method="GET")
    req.add_header(
        "Accept",
        # the multi-arch index first: its digest is the one tags and pins refer to
        "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, "
        "application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json",
    )

    auth = get_registry_auth_for_image(img)
    if auth:
        if "auth" in auth:
            req.add_header("Authorization", f"Basic {auth['auth']}")
        elif "username" in auth and "password" in auth:
            token = base64.b64encode(f"{auth['username']}:{auth['password']}".encode()).decode("ascii")
            req.add_header("Authorization", f"Basic {token}")

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            digest = resp.headers.get("Docker-Content-Digest")
            if digest:
                return digest
            body = resp.read()
            return f"sha256:{hashlib.sha256(body).hexdigest()}"
    except Exception as e:
        logger.debug(f"[Docker Updates] Direct registry v2 query failed for {img}: {e}")
        return None


def _check_container_image_update(c: dict) -> dict[str, Any]:
    """One container's entry in the update check, with what holds its update for the person
    (update_holds: an admin's password, a database major-version jump)."""
    from backend.services import update_holds

    try:
        c = _by_its_name(c)
    except RuntimeError:  # Docker did not answer: checked as it is listed
        logger.info("[Docker Updates] The image name of %s was not read", (c.get("Names") or ["?"])[0])
    res = _check_image_of(c)
    if res.get("status") != "policy_off":
        update_holds.mark(res, c, str(res.get("tested_image") or c.get("Image") or ""))
        res["update"] = _update_info(res, c.get("Labels") or {})
    res.pop("_labels", None)
    return res


def _update_info(res: dict[str, Any], container_labels: dict[str, Any]) -> dict[str, Any]:
    """From which version to which, with the release notes when the image names its source
    (update_info). A container carries its image's labels; the local image's are used when the
    check read them. Nothing more is asked of Docker or the internet."""
    from backend.services import update_info

    labels = {**container_labels, **(res.get("_labels") or {})}
    return update_info.build(res, labels)


def _by_its_name(c: dict) -> dict[str, Any]:
    """The container with its image's name again. Docker lists a container by the bare image id once
    its tag points to another image: the new one was downloaded and the app still runs the old one (an
    update cut off by the power, or another app with the same image updated). It passed for an image
    made on this machine, and its update was never offered again. An image made here, or a container
    started from an id, stays as it is."""
    running = str(c.get("Image") or "")
    if not running.startswith("sha256:"):
        return c
    st, info = _docker_request("GET", f"/containers/{c.get('Id')}/json", timeout=6.0)
    name = str((info.get("Config") or {}).get("Image") or "") if st == 200 and isinstance(info, dict) else ""
    if not name or name.startswith("sha256:"):
        return c
    for ref in (name, running):  # its tag now, or the old image: one of them came from a registry
        st, image = _docker_request("GET", f"/images/{ref}/json", timeout=6.0)
        if st == 200 and isinstance(image, dict) and image.get("RepoDigests"):
            return {**c, "Image": name, "_runs": running}
    return c


def _check_image_of(c: dict) -> dict[str, Any]:
    """
    Checks if a newer image exists on the remote registry for a single container.
    Queries GET /distribution/{image}/json over the Docker socket with authenticated
    headers from host Docker config credentials, falling back to direct registry v2 query.
    """
    names = c.get("Names", ["unknown"])
    name = names[0].lstrip("/") if names else "unknown"
    cid = c.get("Id", "")[:12]
    img = c.get("Image", "")

    policy = get_container_update_policy(name)
    res: dict[str, Any] = {
        "id": cid,
        "name": name,
        "image": img,
        "has_update": False,
        "status": "up_to_date",
        "update_policy": policy,
        "remote_digest": None,
        "local_digest": None,
        "error": None,
    }

    if not img:
        res["status"] = "unknown"
        return res

    if policy == "off":
        res["status"] = "policy_off"
        return res
    if product.is_part(name):
        # kiboto-docker runs Kiboto's own :latest: it shows "update available" as soon as a release
        # is out, before Kiboto's own update recreates it (OS10-APPSVM-1)
        res["status"] = "with_kiboto"
        return res

    from backend.services.image_ref import name_and_tag, split_ref

    pinned_digest = ""
    if "@sha256:" in img:
        name = name_and_tag(img)
        follows = legacy_names.follows_tag(c.get("Labels"))
        if not follows or ":" not in name.rsplit("/", 1)[-1]:
            # pinned by its owner (or without a tag): nothing to compare against
            res["status"] = "pinned"
            return res
        # a catalog app pinned at install ("repo:tag@sha256:..."): it updates to the version this
        # Kiboto ships (Apps decision 7), not to whatever its tag points to upstream today
        from backend.services.image_ref import tested_ref

        tested = tested_ref(img)
        if tested:
            res["tested_image"] = tested
            res["local_digest"] = split_ref(img)[3]
            res["remote_digest"] = split_ref(tested)[3]
            res["has_update"] = tested != img
            res["status"] = "update_available" if res["has_update"] else "up_to_date"
            return res
        # not from the built-in catalog (or no longer in it): compare the tag with the pin
        pinned_digest = split_ref(img)[3]
        img = name

    try:
        auth_headers = get_registry_auth_header(img)

        # 1. Query remote descriptor digest from registry via Docker Engine daemon with X-Registry-Auth
        st, dist = _docker_request(
            "GET",
            f"/distribution/{img}/json",
            timeout=6.0,
            headers=auth_headers if auth_headers else None,
        )
        remote_digest = None
        if st == 200 and isinstance(dist, dict):
            desc = dist.get("Descriptor", {})
            remote_digest = desc.get("digest")

        # Fallback to direct registry v2 query if Docker daemon did not return digest
        if not remote_digest and (st in (401, 403, 404, 500) or st != 200):
            remote_digest = query_remote_registry_v2_manifest(img)

        if remote_digest:
            res["remote_digest"] = remote_digest

            # 2. Query local image details to check RepoDigests (of the image it runs: _by_its_name)
            st2, img_data = _docker_request("GET", f"/images/{c.get('_runs') or img}/json", timeout=6.0)
            repo_digests = img_data.get("RepoDigests", []) if st2 == 200 and isinstance(img_data, dict) else []
            if st2 == 200 and isinstance(img_data, dict):  # its labels name its version and source
                res["_labels"] = (img_data.get("Config") or {}).get("Labels") or {}
            res["local_digest"] = repo_digests[0] if repo_digests else None

            # 3. If remote digest is known and none of local RepoDigests contain it, update is ready!
            if pinned_digest:
                res["local_digest"] = pinned_digest
                repo_digests = [pinned_digest]
            if not any(remote_digest in rd for rd in repo_digests):
                res["has_update"] = True
                res["status"] = "update_available"
            else:
                res["has_update"] = False
                res["status"] = "up_to_date"
        elif st == 401 or st == 403:
            res["status"] = "auth_required"
            if auth_headers:
                res["error"] = "Private registry authentication rejected"
        elif st == 404:
            res["status"] = "not_found"
        else:
            res["status"] = "unknown"
    except Exception as exc:
        res["status"] = "error"
        res["error"] = str(exc)

    if res["status"] in _NO_ANSWER and _built_here(c, c.get("Image", "")):
        # made on this machine (docker build, docker load) or started from a bare image id: no registry
        # could ever answer for it, so it is not "could not be checked" either
        res["status"] = "local"
        res["error"] = None
    return res


def _built_here(c: dict, img: str) -> bool:
    """True when the app's image never came from a registry: a container started from a bare image id,
    or an image with no registry digest (built or loaded on this machine). Asked of the image the
    container really runs (its ImageID), so a tag moved since does not matter. Any doubt (Docker did not
    answer) is False: the registry check runs as before."""
    if img.startswith("sha256:"):
        return True
    ref = c.get("ImageID") or img
    try:
        st, data = _docker_request("GET", f"/images/{ref}/json", timeout=6.0)
    except Exception:
        return False
    # Docker always lists RepoDigests; an empty list (not a missing one) means no registry ever served it
    return st == 200 and isinstance(data, dict) and data.get("RepoDigests", None) == []


# what a registry check ends in when it did not find out: no answer, not allowed, not found
_NO_ANSWER = ("error", "unknown", "auth_required", "not_found")


def _count_updates(known: dict[str, Any]) -> int:
    """How many containers have a new version (an entry is keyed by name and by id: one each)."""
    return len({str(e.get("name")) for e in known.values() if isinstance(e, dict) and e.get("has_update")})


def without_kept_copies(status: dict[str, Any]) -> dict[str, Any]:
    """The update answer without the copies updates keep as the way back, under their own name or
    under an entry that has one; the count follows."""
    known = status.get("containers")
    if not isinstance(known, dict):
        return status
    shown = {
        k: e for k, e in known.items() if not is_kept_copy(k) and not is_kept_copy(str((e or {}).get("name") or ""))
    }
    if len(shown) == len(known):
        return status
    return {**status, "containers": shown, "updates_available_count": _count_updates(shown)}


def get_cached_update_status() -> dict[str, Any]:
    """Returns the current cached update status without making remote calls."""
    with _update_lock:
        return without_kept_copies(dict(_update_cache))


def check_all_container_updates(force: bool = False) -> dict[str, Any]:
    """
    Checks all containers concurrently for remote image updates.
    Caches the results to prevent repeated registry hits.
    """
    global _update_cache

    now = time.time()

    with _update_lock:
        if not force and _update_cache["checked_at"] > 0 and (now - _update_cache["checked_at"] < CACHE_TTL_SECS):
            return dict(_update_cache)

    try:
        status, containers = _docker_request("GET", "/containers/json?all=1", timeout=10.0)
        if status != 200 or not isinstance(containers, list):
            # nothing was checked: the old answer is returned, marked as that. The page read
            # "0 updates" from it and said "all up to date" (SET-14)
            return {**_update_cache, "checked": False, "reason": "docker"}

        # a kept copy (the way back after an update) is the old version on purpose: never an update
        to_check = [
            c for c in containers if not is_kept_copy(((c.get("Names") or [""])[0]) if isinstance(c, dict) else "")
        ]

        # Check containers concurrently with up to 8 threads
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(_check_container_image_update, to_check))

        # only a check: "auto" apps are installed by the scheduler's daily look, as a job with a
        # copy first (app_updates, safe_update). A check used to pull and recreate them inline.
        container_map: dict[str, Any] = {}
        updates_count = 0
        for r in results:
            container_map[r["name"]] = r
            if r["id"]:
                container_map[r["id"]] = r
            if r.get("has_update"):
                updates_count += 1

        # the apps whose registry gave no answer: "up to date" is not known for them
        unchecked = sorted({r["name"] for r in results if r.get("name") and r.get("status") in _NO_ANSWER})
        with _update_lock:
            _update_cache = {
                "checked_at": int(now),
                "total_containers": len(containers),
                "updates_available_count": updates_count,
                "containers": container_map,
                "checked": True,
                "unchecked": unchecked,
            }
            return dict(_update_cache)

    except Exception as exc:
        logger.error(f"[Docker Updates] Error checking container updates: {exc}")
        return {**_update_cache, "checked": False, "reason": "docker"}


def _update_target(img: str) -> str:
    """What to pull for an update: a pinned built-in catalog app goes to the version this Kiboto
    ships (Apps decision 7); another pinned image ("repo:tag@sha256:...") follows its tag."""
    from backend.services.image_ref import name_and_tag, tested_ref

    if "@" not in img:
        return img
    tested = tested_ref(img)
    if tested:
        return tested
    name = name_and_tag(img)
    if ":" not in name.rsplit("/", 1)[-1]:
        raise ValueError(
            "This container is pinned to one image digest without a tag, so there is nothing to update to."
        )
    return name


def _repin(img: str) -> str:
    """After pulling a tag, the reference pinned to what was pulled (the tag alone when unknown)."""
    from backend.services.image_ref import split_ref, with_digest

    st, data = _docker_request("GET", f"/images/{img}/json", timeout=6.0)
    if st != 200 or not isinstance(data, dict):
        return img
    registry, repo, _, _ = split_ref(img)
    for rd in data.get("RepoDigests") or []:
        r_reg, r_repo, _, digest = split_ref(rd)
        if (r_reg, r_repo) == (registry, repo) and digest:
            return with_digest(img, digest)
    return img


# How long a running app must keep running on its new version before the old one is removed.
UPDATE_GRACE_SECS = 15.0


def update_single_container(
    cid: str,
    keep_backup: bool = False,
    reauth: Any = None,
    database_ok: bool = False,
    *,
    prepared: tuple[str, str, str] | None = None,
) -> dict[str, Any]:
    """
    Pulls the latest image for a container and recreates it with automated rollback. An app that
    was running must keep running for UPDATE_GRACE_SECS on the new version, or the old one comes
    back (before, an image that crashed at start replaced the old container for good). With
    keep_backup the old container stays (stopped, renamed) so a whole-app update can go back.
    A database moving to another major version raises DatabaseUpgradeWaiting unless database_ok.
    """
    from backend.services.compose_synthesizer import fetch_container_raw_inspect

    inspect_data = fetch_container_raw_inspect(cid)
    if not inspect_data:
        if product.is_headscale(cid):
            raise ValueError("Manage the Headscale server in remote access settings.")
        raise ValueError(f"Container '{cid}' not found.")

    orig_name = inspect_data.get("Name", "").lstrip("/")
    if is_kept_copy(orig_name):
        raise KeptCopy(kept_copy_said(orig_name))
    if not claim_update(f"container:{orig_name}"):
        raise UpdateRunning(f"{orig_name} is being updated already.")
    try:
        res = _update_claimed(cid, inspect_data, orig_name, keep_backup, reauth, database_ok, prepared)
        updated_now(orig_name, str(inspect_data.get("Id") or ""), str((res or {}).get("new_id") or ""))
        return res
    finally:
        release_update(f"container:{orig_name}")


def kept_copy_said(name: str) -> str:
    return f"{name} is the copy an update kept to go back to. It is not updated on its own."


# where an update says its steps (safe_update sets it for its job's bar): ("getting", image) before
# the pull, ("restarting", name) before the container is made again
STEP: contextvars.ContextVar[Callable[[str, str], object] | None] = contextvars.ContextVar("update_step", default=None)


def _step(kind: str, value: str) -> None:
    say = STEP.get()
    if say is not None:
        say(kind, value)


def updated_now(name: str, old_id: str, new_id: str) -> None:
    """After an update the old container is the kept copy (renamed, under the old id) and a new one
    answers to the name: the old id's entry goes, and the name's entry is the new container's, up
    to date (it runs what was just pulled). Before, the old id kept its entry, so the kept copy was
    listed with an Update button beside the app."""
    old_ids = {old_id, old_id[:12]} - {""}
    with _update_lock:
        known = dict(_update_cache.get("containers") or {})
        before = known.get(name) or next((known[i] for i in old_ids if i in known), None)
        for key in [k for k, e in known.items() if k == name or k in old_ids or is_kept_copy(k)]:
            known.pop(key, None)
        for key in [k for k, e in known.items() if isinstance(e, dict) and e.get("name") == name]:
            known.pop(key, None)
        if before:
            entry = {k: v for k, v in before.items() if k not in ("update", "database_upgrade")}
            entry.update(name=name, id=new_id[:12], has_update=False, status="up_to_date")
            if before.get("remote_digest"):
                entry["local_digest"] = before["remote_digest"]
            known[name] = entry
            if entry["id"]:
                known[entry["id"]] = entry
        _update_cache["containers"] = known
        if "updates_available_count" in _update_cache:
            _update_cache["updates_available_count"] = _count_updates(known)


def _checked_image(cid: str, inspect_data: dict[str, Any], orig_name: str, database_ok: bool) -> tuple[str, bool]:
    """The same checks before a parallel pull and again under the container's update claim."""
    from backend import runtime

    self_hostname = runtime.own_container_hostname()
    if (self_hostname and cid.startswith(self_hostname)) or legacy_names.is_app_container(orig_name):
        raise ValueError(
            "Cannot update the active Kiboto container from within the app. "
            "Please update via Docker Compose or host CLI."
        )
    if product.is_part(orig_name):
        raise ValueError(product.PART_OF_KIBOTO)
    cfg = inspect_data.get("Config")
    labels = cfg.get("Labels") if isinstance(cfg, dict) else None
    if product.is_headscale(cid) or product.is_headscale(orig_name, labels):
        raise ValueError("Manage the Headscale server in remote access settings.")

    img = inspect_data.get("Config", {}).get("Image", "")
    if not img:
        raise ValueError(f"No image configured for container '{orig_name}'.")

    was_pinned = "@" in img and legacy_names.follows_tag(inspect_data.get("Config", {}).get("Labels"))
    if was_pinned:
        img = _update_target(img)
    _refuse_database_jump(orig_name, inspect_data.get("Config", {}).get("Image", ""), img, database_ok)
    return img, was_pinned


def _pulled_id(image: str) -> str:
    """A mutable tag is not enough to identify an image while it waits to be applied."""
    status, data = _docker_request("GET", f"/images/{image}/json", timeout=6.0)
    if status != 200 or not isinstance(data, dict) or not data.get("Id"):
        raise RuntimeError(f"Could not verify the downloaded image for {image}.")
    return str(data["Id"])


def pull_app_images(
    parts: list[str],
    inspects: list[dict[str, Any]],
    database_ok: bool,
    report: Callable[[list[str], str, str, int], None],
) -> dict[str, tuple[str, str, str]]:
    """After the backup, prepare up to two distinct images at once. Only the caller
    applies them, in start order, once every pull has succeeded."""
    if len(parts) < 2:
        return {}
    # Capture IDs before download workers start, even if the caller refreshes its records.
    by_name = {str(i.get("Name") or "").lstrip("/"): dict(i) for i in inspects}
    if not all(by_name.get(n, {}).get("Id") for n in parts):
        raise RuntimeError("Could not inspect every part of the app. Check for updates again.")
    targets: dict[str, list[str]] = {}
    prepared: dict[str, tuple[str, str, str]] = {}
    for name in parts:
        if is_kept_copy(name):
            raise KeptCopy(kept_copy_said(name))
        info = by_name[name]
        img, _ = _checked_image(name, info, name, database_ok)
        targets.setdefault(img, []).append(name)

    lock = threading.Lock()

    def pull(image: str) -> None:
        def tell(n: int) -> None:
            with lock:
                report(targets[image], image, "pulling", n)

        tell(0)
        pull_container_image(image, timeout=240.0, progress=tell)
        image_id = _pulled_id(image)
        with lock:
            for name in targets[image]:
                prepared[name] = (by_name[name]["Id"], image, image_id)
            report(targets[image], image, "ready", 0)

    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="app-pull") as pool:
        pending = [pool.submit(pull, img) for img in targets]
        try:
            for task in as_completed(pending):
                task.result()
        finally:
            for task in pending:
                task.cancel()
    return prepared


def _update_claimed(
    cid: str,
    inspect_data: dict[str, Any],
    orig_name: str,
    keep_backup: bool,
    reauth: Any,
    database_ok: bool,
    prepared: tuple[str, str, str] | None,
) -> dict[str, Any]:
    """update_single_container, once this container is claimed for the update."""
    img, was_pinned = _checked_image(cid, inspect_data, orig_name, database_ok)
    if prepared is not None:
        if prepared[:2] != (inspect_data.get("Id"), img) or cid != orig_name or prepared[2] != _pulled_id(img):
            raise RuntimeError(f"{cid} changed during the download. Check for updates again.")
    else:
        _step("getting", img)
        logger.info("[Docker Updates] Pulling newest image for '%s' (%s)...", orig_name, img)
        if STEP.get() is None:
            pull_container_image(img, timeout=240.0)
        else:
            pull_container_image(img, timeout=240.0, progress=lambda n: _step("downloaded", str(n)))
    if was_pinned:
        img = _repin(img)

    logger.info("[Docker Updates] Recreating container '%s' with new image layers...", orig_name)
    was_running = bool((inspect_data.get("State") or {}).get("Running"))
    _step("restarting", orig_name)
    res = recreate_container(
        cid,
        image=img,
        pull_image=False,
        keep_backup=keep_backup,
        grace_period_seconds=UPDATE_GRACE_SECS if was_running else 0.0,
        starting_ok=True,
        reauth=reauth,
    )

    # the safe update waits for its health only then; the update check's entry follows in updated_now
    return {**(res or {}), "was_running": was_running}


def check_database_jump(inspect_data: dict[str, Any], database_ok: bool = False) -> None:
    """Raises DatabaseUpgradeWaiting before anything is copied or pulled, as the update would."""
    img = str((inspect_data.get("Config") or {}).get("Image") or "")
    if not img or database_ok:
        return
    target = img
    if "@" in img and legacy_names.follows_tag((inspect_data.get("Config") or {}).get("Labels")):
        try:
            target = _update_target(img)
        except ValueError:
            return
    _refuse_database_jump(str(inspect_data.get("Name") or "").lstrip("/"), img, target, database_ok)


def _refuse_database_jump(name: str, old: str, new: str, database_ok: bool) -> None:
    """Before anything is pulled: a database's major-version jump only once the person said so."""
    from backend.services.image_ref import name_and_tag
    from backend.services.update_holds import database_jump

    old_ref, new_ref = name_and_tag(old), name_and_tag(new)
    if not database_ok and database_jump(old_ref, new_ref):
        raise DatabaseUpgradeWaiting(name, old_ref, new_ref)


def mark_update_pending(name: str) -> None:
    """After a whole-app update went back: the part runs its old version again, so its update is
    still there to install."""
    with _update_lock:
        for entry in (_update_cache.get("containers") or {}).values():
            if entry.get("name") == name and not entry.get("has_update"):
                entry["has_update"] = True
                entry["status"] = "update_available"
        names = {e.get("name") for e in (_update_cache.get("containers") or {}).values() if e.get("has_update")}
        if "updates_available_count" in _update_cache:
            _update_cache["updates_available_count"] = len(names)


def update_all_containers() -> dict[str, Any]:
    """
    Applies updates to all containers that have an update available.
    Skips the toolkit container itself to prevent host disconnection.
    """
    check_status = check_all_container_updates(force=True)
    containers = check_status.get("containers", {})

    # Deduplicate by container name
    unique_candidates = {}
    for entry in containers.values():
        name = entry.get("name")
        if name and entry.get("has_update") and not is_kept_copy(name):
            unique_candidates[name] = entry

    updated = []
    failed = []
    skipped = []

    for name, _cinfo in unique_candidates.items():
        if legacy_names.is_app_container(name):
            skipped.append({"name": name, "reason": "Self-recreation protected"})
            continue
        if product.is_part(name):  # never seen as an update (_check_image_of); kept out all the same
            skipped.append({"name": name, "reason": product.PART_OF_KIBOTO})
            continue

        try:
            res = update_single_container(name)
            updated.append({"name": name, "new_id": res.get("new_id")})
        except DatabaseUpgradeWaiting as exc:
            # "Update all" never moves a database to another major version: that is asked app by app
            skipped.append({"name": name, "reason": str(exc), "database_upgrade": {"from": exc.old, "to": exc.new}})
        except Exception as exc:
            logger.error(f"[Docker Updates] Failed to update '{name}': {exc}")
            failed.append({"name": name, "error": str(exc)})

    # Refresh update cache
    check_all_container_updates(force=True)

    return {
        "status": "completed",
        "updated": updated,
        "failed": failed,
        "skipped": skipped,
        "total_updated": len(updated),
    }
