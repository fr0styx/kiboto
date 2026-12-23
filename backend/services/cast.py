"""Casting to TVs and speakers on the home network: the setting, finding devices, and the list
the player shows.

Off until an administrator turns on "Find TVs and speakers on the home network" (it opens local
network discovery). While it is on, a list is made when someone opens the Cast menu (and kept a
minute): Chromecast and Google TV, DLNA/UPnP renderers and AirPlay receivers that answer on the
home network (cast_find.py). Nothing is looked for on a timer, and nothing is sent anywhere
until a person picks a device for a film (cast_session.py).

Where Kiboto shares the host's network (Kiboto OS, or a container on the host network) it asks
itself. In a container on Docker's own network, multicast does not reach the home network, so
the question is asked by cast_find.py in a short-lived container made from Kiboto's image on the
host's network: no folders, every capability dropped, read-only, as nobody, removed when done.
The administrator's yes when turning casting on is what lets Docker's guard start it.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any

from backend import config, docker_client, product, runtime
from backend.config import logger
from backend.errors import SaidError
from backend.fsutil import atomic_write_json, read_json
from backend.services import cast_chromecast, cast_dlna, cast_find

FINDER = "/app/backend/services/cast_find.py"
HELPER_NAME = "kiboto-cast-find"
HELPER_WAIT_S = 25.0
KEEP_LIST_S = 60.0
# every renderer's description is read at once; one that is slow or never ends is left out after this
DESCRIBE_S = 12.0
DESCRIBERS = 8
ELEVATED = {"X-Kiboto-Elevated": "1"}
# _lock guards the kept list only and is never held while the network is asked: the player's
# look=False, starting a cast and turning casting off never wait for a look in progress
_lock = threading.Lock()
_looking = threading.Lock()  # one look at a time; a second "Look again" waits for it and uses its list
_found: dict[str, Any] = {"at": 0.0, "devices": {}}
# called when casting is turned off (cast_session stops every cast; no upward import)
TURNED_OFF: list[Callable[[], None]] = []
# called with (device id, what takes it: "film" or "slides") before something is sent to a device:
# a film ends the photo slideshow on it and a slideshow the film (one thing per device)
DEVICE_TAKEN: list[Callable[[str, str], None]] = []


def _file() -> str:
    return os.path.join(config.DATA_DIR, "cast.json")


def settings() -> dict[str, Any]:
    data = read_json(_file(), {})
    return {"enabled": bool(data.get("enabled")) if isinstance(data, dict) else False}


def save(enabled: bool) -> dict[str, Any]:
    atomic_write_json(_file(), {"enabled": bool(enabled)})
    if not enabled:
        with _lock:
            _found.update(at=0.0, devices={})
        for fn in TURNED_OFF:
            fn()
    return status()


def status() -> dict[str, Any]:
    return {**settings(), "how": "self" if _on_host_network() else "helper", "found": len(_found["devices"])}


def require_on() -> None:
    if not settings()["enabled"]:
        raise SaidError("Casting is off. An administrator can turn it on in Settings, Network.", "cast_off")


# --- asking the home network ---------------------------------------------------------------------
def _self() -> dict[str, Any]:
    from backend.services import nas_name

    return nas_name._self()


def _on_host_network() -> bool:
    if runtime.native():
        return True
    return ((_self().get("HostConfig") or {}).get("NetworkMode") or "") == "host"


def helper_spec(image: str) -> dict[str, Any]:
    return {
        "Image": image,
        "Entrypoint": ["python3"],
        "Cmd": [FINDER],
        "User": "65534:65534",
        "Healthcheck": {"Test": ["NONE"]},
        "Labels": {"app": HELPER_NAME, "managed-by": product.CONTAINER},
        "HostConfig": {
            "NetworkMode": "host",
            "ReadonlyRootfs": True,
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges:true"],
            "Memory": 128 * 1024 * 1024,
            "PidsLimit": 64,
        },
    }


def _unframe(raw: bytes) -> bytes:
    out, i = b"", 0
    while i + 8 <= len(raw) and raw[i] in (0, 1, 2) and raw[i + 1 : i + 4] == b"\0\0\0":
        size = int.from_bytes(raw[i + 4 : i + 8], "big")
        if raw[i] == 1:  # stdout only; the finder's notes go to stderr
            out += raw[i + 8 : i + 8 + size]
        i += 8 + size
    return out if i else raw


def _ask_with_helper() -> list[dict[str, Any]]:
    image = (_self().get("Config") or {}).get("Image") or product.IMAGE + ":latest"
    name = f"{HELPER_NAME}-{secrets.token_hex(3)}"
    st, made = docker_client.request("POST", f"/containers/create?name={name}", helper_spec(image), headers=ELEVATED)
    if st not in (200, 201) or not isinstance(made, dict) or not made.get("Id"):
        logger.warning("[Cast] the finder's container could not be made (%s): %s", st, str(made)[:200])
        raise SaidError("Kiboto could not look on the home network.", "cast_find_failed")
    cid = str(made["Id"])
    try:
        st, _ = docker_client.request("POST", f"/containers/{cid}/start")
        if st not in (204, 304):
            raise SaidError("Kiboto could not look on the home network.", "cast_find_failed")
        docker_client.request("POST", f"/containers/{cid}/wait", timeout=HELPER_WAIT_S)
        st, raw = docker_client.raw_request("GET", f"/containers/{cid}/logs?stdout=1&stderr=0")
    finally:
        try:
            docker_client.request("DELETE", f"/containers/{cid}?force=true")
        except docker_client.DockerError:
            logger.warning("[Cast] could not remove %s", name)
    try:
        lines = [ln for ln in _unframe(raw).decode("utf-8", "replace").splitlines() if ln.startswith("{")]
        found = json.loads(lines[-1]).get("devices") if lines else []
    except ValueError:
        found = []
    return [d for d in found or [] if isinstance(d, dict)]


def ask() -> list[dict[str, Any]]:
    """What answers on the home network now (raw entries from cast_find)."""
    if _on_host_network():
        return cast_find.discover()
    try:
        return _ask_with_helper()
    except docker_client.DockerUnavailable as e:
        raise SaidError("Kiboto could not look on the home network.", "cast_find_failed") from e


# --- the list -------------------------------------------------------------------------------------
def _id(dev: dict[str, Any]) -> str:
    key = f"{dev.get('kind')}|{dev.get('ip')}|{dev.get('port')}|{dev.get('usn') or dev.get('name') or ''}"
    return dev.get("kind", "x")[:2] + "-" + hashlib.sha256(key.encode()).hexdigest()[:12]


def _complete(dev: dict[str, Any]) -> dict[str, Any] | None:
    """A device as Kiboto keeps it, its renderer description read for DLNA; None if unusable."""
    from backend.services import cast_airplay, cast_appletv

    ip, kind = str(dev.get("ip") or ""), dev.get("kind")
    if not cast_find.home_address(ip) or not isinstance(dev.get("port"), int):
        return None
    out = {k: dev.get(k) for k in ("kind", "ip", "port", "name", "model", "via")}
    raw_txt = dev.get("txt")
    txt: dict[str, str] = raw_txt if isinstance(raw_txt, dict) else {}
    if kind == "chromecast":
        out.update(video=cast_chromecast.plays_video(txt), volume=True)
    elif kind == "airplay":
        pair = cast_appletv.pair_id(txt)
        # a TV that plays video over AirPlay 2 only is listed as one to pair first, while Kiboto can pair
        v2_only = cast_airplay.plays_video_v2_only(txt) and bool(pair) and cast_appletv.available()
        if not cast_airplay.plays_video(txt) and not v2_only:
            return None
        out.update(video=True, volume=False, password=cast_airplay.needs_password(txt) or v2_only, pair_id=pair)
    elif kind == "dlna":
        try:
            desc = cast_dlna.describe(str(dev.get("location") or ""), ip)
            if cast_dlna.AVT not in desc["services"]:
                return None
            sink = cast_dlna.sink_types(desc["services"][cast_dlna.CM]) if cast_dlna.CM in desc["services"] else []
        except cast_dlna.DlnaError as e:
            logger.info("[Cast] renderer at %s left out: %s", ip, e)
            return None
        out.update(
            name=desc["name"] or ip, model=desc["model"], usn=dev.get("usn"), services=desc["services"], sink=sink
        )
        out.update(video=any(s.startswith("video/") for s in sink) or not sink, volume=cast_dlna.RC in desc["services"])
    else:
        return None
    out["name"] = str(out.get("name") or ip)[:100]
    out["id"] = _id({**dev, **out})
    return out


def _completed(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every answer completed at once (DLNA reads two documents each); unfinished ones by
    DESCRIBE_S are left out, so one renderer that drips its answer cannot hold the list."""
    if not found:
        return []
    pool = ThreadPoolExecutor(max_workers=min(DESCRIBERS, len(found)), thread_name_prefix="cast-describe")
    try:
        futures = [pool.submit(_complete, raw) for raw in found]
        done, late = wait(futures, timeout=DESCRIBE_S)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if late:
        logger.info("[Cast] %d device(s) left out: no answer in %.0f s", len(late), DESCRIBE_S)
    return [dev for f in futures if f in done and (dev := f.result())]


def _look(seen_at: float) -> None:
    """Asks the home network and swaps the new list in; skipped when another look finished while
    this one waited, and dropped when casting was turned off meanwhile."""
    with _looking:
        if _found["at"] != seen_at:
            return
        kept = {dev["id"]: dev for dev in _completed(ask())}
        with _lock:
            if not settings()["enabled"]:
                return
            for dev_id, dev in kept.items():
                # a receiver that asked to be paired when a film came still says so
                if _found["devices"].get(dev_id, {}).get("asks_pairing"):
                    dev["asks_pairing"] = True
            _found.update(at=time.time(), devices=kept)


def devices(refresh: bool = False, look: bool = True) -> dict[str, Any]:
    """{devices: [public view], looked_at}: the list kept for a minute, asked again on refresh;
    look=False only says what is kept (the player asks so when it opens, to show its button)."""
    require_on()
    with _lock:
        seen_at = _found["at"]
    if look and (refresh or time.time() - seen_at >= KEEP_LIST_S):
        _look(seen_at)
    with _lock:
        listed = sorted(_found["devices"].values(), key=lambda d: (d["kind"], d["name"].lower()))
        return {"devices": [public(d) for d in listed], "looked_at": int(_found["at"])}


def remember_pairing_asked(dev_id: str) -> None:
    """The receiver answered 401, 403 or 470 to a film: the list shows it as one to pair first."""
    with _lock:
        dev = _found["devices"].get(dev_id)
        if dev is not None:
            dev["asks_pairing"] = True


def asks_pairing(dev: dict[str, Any]) -> bool:
    """It needs a pairing before it takes a film (its TXT says so, or it refused one)."""
    return bool(dev.get("password") or dev.get("asks_pairing"))


def pairing(dev: dict[str, Any]) -> dict[str, bool]:
    """An AirPlay receiver's pairing (cast_appletv.py): paired already, or one an administrator can pair."""
    from backend.services import cast_appletv

    key = str(dev.get("pair_id") or "")
    if dev.get("kind") != "airplay" or not key:
        return {"paired": False, "pairable": False}
    return {"paired": cast_appletv.is_paired(key), "pairable": cast_appletv.available()}


def shows_photos(dev: dict[str, Any]) -> bool:
    """Whether Kiboto can show photos on it (Photos' Play on TV, cast_slides.py): a Chromecast with a
    screen, a DLNA renderer that takes JPEG pictures (or does not say what it takes), an AirPlay
    receiver that needs no pairing (photos go the older way, which a paired session does not offer)."""
    kind = dev.get("kind")
    if kind == "chromecast":
        return bool(dev.get("video"))
    if kind == "dlna":
        sink = [str(s) for s in dev.get("sink") or []]
        return not sink or any(s in ("*", "image/*", "image/jpeg") for s in sink)
    return kind == "airplay" and not asks_pairing(dev)


def public(dev: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": dev["id"],
        "name": dev["name"],
        "kind": dev["kind"],
        "model": dev.get("model") or "",
        "video": bool(dev.get("video")),
        "volume": bool(dev.get("volume")),
        "password": asks_pairing(dev),
        "photos": shows_photos(dev),
        **pairing(dev),
    }


def device(dev_id: str) -> dict[str, Any]:
    with _lock:
        dev = _found["devices"].get(dev_id)
    if dev is None:
        raise SaidError("That device is no longer on the list. Look again.", "cast_no_device")
    return dev
