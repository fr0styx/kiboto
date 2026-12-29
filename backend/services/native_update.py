"""A new Kiboto version on a machine it runs on without a container.

In a container an update swaps the container for one made from the new image. As the service of a
machine there is no container to swap, but the image is still how a version is published, signed
and checked, so the same image is used: Kiboto's own files are copied out of it into a new folder
under /opt/kiboto/releases, a Python environment is made from the locked requirements (kept by the
lock's hash, so versions with the same requirements share one), and the service is pointed at the
new folder and started again.

The switch is done by a helper that outlives the restart (a transient systemd unit running the old
version's code). It stops Kiboto, snapshots the data folder, switches, starts, and waits until the
new version reports "ok" and keeps doing so. If it does not, the helper puts the data and the old
version back and starts that again. `current` and `previous` under /opt/kiboto are the two versions."""

import contextlib
import fcntl
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from backend.config import logger
from backend.services import docker_client, native_bundle, package_work, release_floor
from backend.services.release_floor import LOWEST_VERSION  # noqa: F401 (read here by tests and docs)

PREFIX = "/opt/kiboto"
PARTS = ("backend", "static", "app.py", "requirements.lock", "packaging")  # /app/<part> in the image
NEEDED = ("backend", "static", "requirements.lock")
BUILD_ENV = ("BUILD_COMMIT", "BUILD_DATE", "KIBOTO_IMAGE_VARIANT", "KIBOTO_CHANNEL")
SERVICE = "kiboto.service"
# packaging/, installed by install.sh; kiboto-firewall.service loads the firewall before the network
UNITS = ("kiboto.service", "kiboto-pools.service", "kiboto-door.service", "kiboto-firewall.service")
UNIT_DIR = "/etc/systemd/system"
HEALTH_TIMEOUT_SECS = 240
OK_DWELL_SECS = 20
KEEP_RELEASES = 3
# in a release folder made ready for an update until it is switched to: one whose helper was killed
# before the switch is never counted as a version kept (prune) and goes
UNFINISHED = ".not-switched-to"


class UpdateFailed(RuntimeError):
    """The new version could not be made ready; nothing was switched."""


class Damaged(UpdateFailed):
    """The download is there but its files are empty: a power cut while Docker saved it."""


class UpdateBusy(UpdateFailed):
    """An update or a going back is already running: a second one would build over its files and
    stop and start Kiboto in the middle of its work."""


class StillGettingReady(UpdateFailed):
    """The root service had the request and did not answer in time: it goes on making the new
    version ready, and the result is recorded (update_result.json) as with any update."""


# --- one update at a time -------------------------------------------------------------------------
# A lock in /opt/kiboto (root's folder; the web user cannot write there). The door holds it while it
# makes the version ready and hands it to the helper; the helper takes it over and holds it for its
# whole run, so it holds also when the door's answer timed out. Between the two, the door leaves a
# note that the helper is on its way, for HANDOVER_SECS.
LOCK = "update.lock"
SWITCHING = "switching.json"  # an update or going back between stopping Kiboto and its result
RESTORING = "restoring.json"  # paired with SWITCHING in kiboto.service while a copy can be incomplete
HANDOVER_SECS = 120
BUSY = package_work.UPDATE_SAID  # the clean-up of the system disk holds the lock as well
UPDATE_ROOM_BYTES = 4 * 10**9  # free on the system disk before an update: ~1.9 GB image, 1 GB release, venv, copies
FINISH_UNIT = "kiboto-update-finish"
FINISH_WAIT_SECS = 900  # at a machine's start Kiboto comes after the network and the door


def _open_lock(prefix: str) -> int:
    try:
        return os.open(os.path.join(prefix, LOCK), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError as e:
        raise UpdateFailed(f"the update lock could not be opened: {e}") from e


def _try_lock(fd: int) -> bool:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _note(fd: int) -> str:
    os.lseek(fd, 0, os.SEEK_SET)
    return os.read(fd, 200).decode("utf-8", "replace")


def _set_note(fd: int, text: str) -> None:
    os.ftruncate(fd, 0)
    os.lseek(fd, 0, os.SEEK_SET)
    os.write(fd, text.encode())


def _handed(note: str, now: float) -> bool:
    """Whether the note says a helper was started a moment ago and has not taken the lock yet."""
    word, _, when = note.strip().partition(" ")
    try:
        return word == "handed" and now - float(when) < HANDOVER_SECS
    except ValueError:
        return False


@contextlib.contextmanager
def _update_lock(prefix: str) -> Any:
    """Held while a version is made ready and handed over, and by the clean-up of the system disk;
    UpdateBusy when someone else has it."""
    fd = _open_lock(prefix)
    try:
        if not _try_lock(fd) or _handed(_note(fd), time.time()) or os.path.exists(os.path.join(prefix, SWITCHING)):
            raise UpdateBusy(BUSY)
        yield fd
    finally:
        os.close(fd)  # and with it the lock


def _hand_over(fd: int) -> None:
    _set_note(fd, f"handed {time.time():.0f}\n")


def _take_over(prefix: str, wait: float = HANDOVER_SECS, sleep: Any = time.sleep) -> int | None:
    """The helper's hold for its whole run, taken once the door has let go. None when another
    helper holds it all that time."""
    fd = _open_lock(prefix)
    end = time.monotonic() + wait
    while not _try_lock(fd):
        if time.monotonic() >= end:
            os.close(fd)
            return None
        sleep(0.2)
    _set_note(fd, f"helper {os.getpid()}\n")
    return fd


def _let_go(fd: int) -> None:
    try:
        _set_note(fd, "")
    finally:
        os.close(fd)


def _mark(prefix: str, m: dict[str, Any]) -> None:
    """Where the switch is, for the door to finish or undo when the helper never got to its end."""
    from backend.fsutil import atomic_write_json

    atomic_write_json(os.path.join(prefix, SWITCHING), m)  # whole or not at all, root's only (0600)


def _restore_data(prefix: str, snapshot: str, data_dir: str) -> str:
    """Block automatic web starts before the first file changes, including across a power cut. Returns
    why today's sign-ins could not be kept (data_snapshot, signin_carry), "" when they were."""
    from backend.fsutil import atomic_write_json
    from backend.services import data_snapshot

    guard = os.path.join(prefix, RESTORING)
    if not os.path.exists(guard):
        atomic_write_json(guard, True)
    said = _in_the_owners_name(data_dir, ["restore", snapshot, data_dir])
    return said.removeprefix(data_snapshot.SIGN_INS_MARK) if said.startswith(data_snapshot.SIGN_INS_MARK) else ""


def _with_note(why: str, m: dict[str, Any]) -> str:
    """How it ended, and that day's sign-ins being back when today's could not be kept."""
    return "; ".join(p for p in (why, str(m.get("sign_ins") or "")) if p)


def _allow_start(prefix: str) -> None:
    """The selected release and its data match again. The health check needs the web service."""
    with contextlib.suppress(FileNotFoundError):
        os.remove(os.path.join(prefix, RESTORING))


def _unmark(prefix: str) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.remove(os.path.join(prefix, SWITCHING))


def _marked(prefix: str) -> dict[str, Any] | None:
    try:
        with open(os.path.join(prefix, SWITCHING), encoding="utf-8") as f:
            m = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        logger.error("[Update] The record of an unfinished update could not be read: %s", e)
        return None
    keys = ("to", "from", "restore", "data_dir", "image")
    if not isinstance(m, dict) or m.get("kind") not in ("update", "back") or type(m.get("port")) is not int:
        return None
    return m if all(isinstance(m.get(k), str) for k in keys) else None


def _run(
    cmd: list[str], timeout: float = 60, cwd: str | None = None, env: dict[str, str] | None = None
) -> tuple[int, str]:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env)
    except FileNotFoundError:
        return 127, f"{cmd[0]} is not installed"
    except subprocess.TimeoutExpired:
        return 124, f"{cmd[0]} did not finish in {int(timeout)} s"
    return res.returncode, (res.stderr or res.stdout).strip()[-600:]


def lock_key(lock_path: str) -> str:
    """Names the Python environment a requirements lock gives on this Python."""
    with open(lock_path, "rb") as f:
        digest = hashlib.sha256(f.read() + f"|py{sys.version_info[0]}.{sys.version_info[1]}".encode()).hexdigest()
    return digest[:16]


SITE = "site-packages"  # in a release folder: the image's Python packages, until they go into place


def _site_from_image(cid: str, site: str, dest: str, prefix: str, run: Any) -> bool:
    """The image's own Python packages, copied out when they are for this machine's Python and no
    version has an environment for these requirements yet. False when pip has to make it."""
    here = f"/python{sys.version_info[0]}.{sys.version_info[1]}/site-packages"
    lock = os.path.join(dest, "requirements.lock")
    if not site.startswith("/opt/kiboto/") or not site.endswith(here) or ".." in site or not os.path.isfile(lock):
        return False
    if os.path.exists(os.path.join(prefix, "venvs", lock_key(lock), ".ready")):
        return False  # another version already has it
    code, said = run(["docker", "cp", f"{cid}:{site}", os.path.join(dest, SITE)], timeout=900)
    if code != 0:
        logger.warning("[Update] The image's Python packages could not be copied (%s); pip makes them", said)
        shutil.rmtree(os.path.join(dest, SITE), ignore_errors=True)
        return False
    return True


def extract(
    image: str, dest: str, prefix: str = PREFIX, run: Any = None, bundle: native_bundle.Fetched | None = None
) -> dict[str, str]:
    """Copies Kiboto's own files out of the image into `dest`, and its Python packages when this
    machine can use them. Returns the image's build values. Nothing of the image runs: a container
    is made from it, read and removed. With `bundle` (the release's native bundle, its checksum
    checked against the release's signed list) the same files come from the bundle instead."""
    if bundle is not None:
        return _from_bundle(bundle, dest, prefix, run or _run)
    status, made = docker_client.request(
        "POST", "/containers/create", body={"Image": image, "Cmd": ["true"], "NetworkDisabled": True}
    )
    cid = str((made or {}).get("Id") or "") if status == 201 and isinstance(made, dict) else ""
    if not cid:
        raise UpdateFailed(f"the downloaded version could not be opened (Docker answered {status})")
    try:
        os.makedirs(dest, exist_ok=True)
        for part in PARTS:
            st, raw = docker_client.raw_request(
                "GET", f"/containers/{cid}/archive?path={urllib.parse.quote('/app/' + part)}", timeout=300.0
            )
            if st != 200:
                if part in NEEDED:
                    raise UpdateFailed(f"the downloaded version has no {part}")
                continue
            with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
                tar.extractall(dest, filter="data")  # no absolute paths, links out of dest or devices
        st, info = docker_client.request("GET", f"/containers/{cid}/json")
        env = ((info or {}).get("Config") or {}).get("Env") or [] if st == 200 and isinstance(info, dict) else []
        values = dict(str(e).split("=", 1) for e in env if "=" in str(e))
        build = {k: v for k, v in values.items() if k in BUILD_ENV}
        _site_from_image(cid, values.get("KIBOTO_SITE", ""), dest, prefix, run or _run)
        with open(os.path.join(dest, "build.env"), "w", encoding="utf-8") as f:
            f.write("".join(f"{k}={v}\n" for k, v in sorted(build.items())))
        return build
    finally:
        docker_client.request("DELETE", f"/containers/{cid}?force=true")


def _from_bundle(bundle: native_bundle.Fetched, dest: str, prefix: str, run: Any) -> dict[str, str]:
    """Kiboto's own files out of a release's native bundle (ADR 0027): the parts the image gives and
    nothing else, of the version its release names, and its Python packages when this machine's
    Python can use them and no version has an environment for these requirements yet."""
    native_bundle.unpack(bundle, dest, run)  # its checksum once more before anything is unpacked
    told = native_bundle.about(dest)
    for name in os.listdir(dest):
        extra = os.path.join(dest, name)
        if name in (*PARTS, SITE, "build.env"):
            continue
        if os.path.isdir(extra) and not os.path.islink(extra):
            shutil.rmtree(extra)
        else:
            os.remove(extra)
    for part in NEEDED:
        if not os.path.exists(os.path.join(dest, part)):
            raise UpdateFailed(f"the native bundle has no {part}")
    if version_of(dest) != bundle.version:
        raise UpdateFailed(f"the native bundle is not the version its release {bundle.tag} names")
    lock = os.path.join(dest, "requirements.lock")
    here = f"{sys.version_info[0]}.{sys.version_info[1]}"
    if told.get("PYTHON") != here or os.path.exists(os.path.join(prefix, "venvs", lock_key(lock), ".ready")):
        shutil.rmtree(os.path.join(dest, SITE), ignore_errors=True)  # pip makes them, or they are there
    try:
        with open(os.path.join(dest, "build.env"), encoding="utf-8") as f:
            values = dict(line.split("=", 1) for line in f.read().splitlines() if "=" in line)
    except OSError:
        values = {}
    build = {k: v for k, v in values.items() if k in BUILD_ENV}
    with open(os.path.join(dest, "build.env"), "w", encoding="utf-8") as f:
        f.write("".join(f"{k}={v}\n" for k, v in sorted(build.items())))
    return build


def venv_for(rel: str, prefix: str = PREFIX, run: Any = None) -> str:
    """The Python environment for this version's requirements, made when no version had them yet.
    One that was not finished (no .ready in it) is made again."""
    run = run or _run
    lock = os.path.join(rel, "requirements.lock")
    venv = os.path.join(prefix, "venvs", lock_key(lock))
    ready = os.path.join(venv, ".ready")
    if not os.path.exists(ready):
        shutil.rmtree(venv, ignore_errors=True)
        os.makedirs(os.path.dirname(venv), exist_ok=True)
        code, said = run([sys.executable, "-m", "venv", venv], timeout=120)
        from_image = os.path.join(rel, SITE)
        if code == 0 and os.path.isdir(from_image):  # the image's own packages: nothing downloaded
            site = os.path.join(venv, "lib", f"python{sys.version_info[0]}.{sys.version_info[1]}", SITE)
            shutil.rmtree(site, ignore_errors=True)
            os.makedirs(os.path.dirname(site), exist_ok=True)
            shutil.move(from_image, site)
        elif code == 0:
            pip = [os.path.join(venv, "bin", "python"), "-m", "pip", "-q", "install", "--no-compile"]
            code, said = run([*pip, "--require-hashes", "-r", lock], timeout=1200)
        if code != 0:
            shutil.rmtree(venv, ignore_errors=True)
            raise UpdateFailed(f"its Python packages could not be installed: {said}")
        with open(ready, "w", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S\n"))
    shutil.rmtree(os.path.join(rel, SITE), ignore_errors=True)  # not needed: the environment was there
    link = os.path.join(rel, "venv")
    if os.path.islink(link) or os.path.exists(link):
        os.remove(link)
    os.symlink(venv, link)
    return venv


def prepare_code(rel: str, run: Any = None, limit: int = 600) -> bool:
    """This version's Python code prepared once, by its own Python, so its starts need not do it
    (prepared_code.py). Never a reason to fail: without it Kiboto only starts a little slower."""
    from backend.services import prepared_code

    script = os.path.abspath(prepared_code.__file__)
    try:
        code, said = (run or _run)([os.path.join(rel, "venv", "bin", "python"), "-I", script, rel], timeout=limit)
    except OSError as e:
        code, said = 126, str(e)
    if code != 0:
        logger.warning("[Update] %s: its code was not prepared ahead: %s", os.path.basename(rel), said)
    return code == 0


def prepare_kept(prefix: str = PREFIX, run: Any = None) -> bool:
    """The version before this one prepared too, while nobody waits for it: `kiboto revert` runs that
    version's own code, and one from before prepared_code.py cannot do it for itself."""
    rel = _release_named(os.path.basename(_previous(prefix)), prefix)
    return bool(rel) and prepare_code(rel, run)


_SHELL_LIST = r'^{name}="((?:[^"\\]|\\\n)*)"'
_PACKAGE = re.compile(r"^[a-z0-9][a-z0-9.+-]+$")


def _shell_list(text: str, name: str) -> list[str]:
    m = re.search(_SHELL_LIST.format(name=name), text, re.M)
    words = m.group(1).replace("\\\n", " ").split() if m else []
    return [w for w in words if _PACKAGE.match(w)]


def tools_of(rel: str) -> list[str]:
    """The machine's packages this version's install script installs (TOOLS in packaging/install.sh),
    less the held ones (HELD), which only the held-set step brings to their tested versions."""
    try:
        with open(os.path.join(rel, "packaging", "install.sh"), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return []
    held = set(_shell_list(text, "HELD"))
    return [p for p in _shell_list(text, "TOOLS") if p not in held]


APT_WAITS = ("-o", "DPkg::Lock::Timeout=600")  # waits for package work running just then, not fails at once


def add_missing_tools(rel: str, run: Any = None) -> list[str]:
    """A newer version can need a package an install made by an older one does not have (hdparm, for
    drive sleep, came with 2.0.6; ZFS's event daemon, add_zfs_events, with 2.1.2). What is missing is
    installed from Debian before the switch; when that fails the update goes on, and what needs the
    package says it can't be used. Returns what was missing (of TOOLS)."""
    run = run or _run
    add_zfs_events(run)
    missing = []
    for pkg in tools_of(rel):
        code, said = run(["dpkg-query", "-W", "-f=${Status}", pkg], timeout=20)
        if code != 0 or "ok installed" not in said:
            missing.append(pkg)
    if not missing:
        return []
    apt = ["apt-get", "install", "-y", "-qq", "--no-install-recommends", *APT_WAITS, *missing]
    env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
    code, said = run(apt, timeout=900, env=env)
    if code != 0:  # the package lists may be out of date: once more after reading them again
        run(["apt-get", "update", "-qq"], timeout=300, env=env)
        code, said = run(apt, timeout=900, env=env)
    if code != 0:
        logger.warning("[Update] %s could not be installed, so what needs it waits: %s", " ".join(missing), said)
    else:
        logger.info("[Update] installed what this version needs from Debian: %s", " ".join(missing))
    return missing


ZED = "zfs-zed"
_DEB_VERSION = re.compile(r"^[0-9][0-9A-Za-z.+~:-]{0,63}$")


def add_zfs_events(run: Any = None) -> bool:
    """ZFS's event daemon (zfs-zed) starts a hot spare when a drive fails. zfsutils-linux only
    recommends it, and installs made before 2.1.2 left recommends out, so their hot spares never took
    over. It is installed at exactly the installed ZFS tools' version and held with them, so it can
    never pull ZFS past the version Kiboto tested. True when it was installed now."""
    run = run or _run
    code, said = run(["dpkg-query", "-W", "-f=${Status} ${Version}", "zfsutils-linux"], timeout=20)
    if code != 0 or "ok installed" not in said:
        return False  # no ZFS on this machine
    version = said.split()[-1]
    code, has = run(["dpkg-query", "-W", "-f=${Status}", ZED], timeout=20)
    if (code == 0 and "ok installed" in has) or not _DEB_VERSION.match(version):
        return False
    env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
    # exactly the tools' version, so passing a hold (a host-set move may have held it unborn) is safe
    apt = ["apt-get", "install", "-y", "-qq", "--no-install-recommends", *APT_WAITS, "--allow-change-held-packages"]
    code, said = run([*apt, f"{ZED}={version}"], timeout=600, env=env)
    if code != 0:
        # Debian's archive keeps only the newest point release: an older held ZFS then waits for
        # Updates to move it to the tested version, which brings zfs-zed along (host_set.apply)
        logger.warning("[Update] ZFS's event daemon could not be installed, so hot spares wait: %s", said)
        return False
    run(["apt-mark", "hold", ZED], timeout=60)
    logger.info("[Update] installed ZFS's event daemon %s (hot spares)", version)
    return True


APT_PIN = "/etc/apt/preferences.d/kiboto-debian13.pref"


def _same_text(path: str, text: str) -> bool:
    if not os.path.isfile(path):
        return False
    with open(path, encoding="utf-8") as f:
        return f.read() == text


def keep_debian(rel: str, path: str | None = None) -> str:
    """Keeps this machine on Debian 13: apt installs no package of another Debian release while the
    release's packaging/kiboto-debian13.pref is in apt's preferences, since Kiboto's Python
    environment, the root service and the updater would stop together on Debian 14's Python.
    KIBOTO_KEEP_DEBIAN=0 takes the file away. Returns "written", "kept", "removed" or "" (no apt
    here, or a version without the file)."""
    from backend.config import SETTINGS

    path = path or APT_PIN
    if not os.path.isdir(os.path.dirname(path)):
        return ""
    if not getattr(SETTINGS, "keep_debian", True):
        if os.path.exists(path):
            os.remove(path)
            logger.warning("[Update] KIBOTO_KEEP_DEBIAN=0: apt may now move this machine to another Debian release")
            return "removed"
        return ""
    try:
        with open(os.path.join(rel, "packaging", "kiboto-debian13.pref"), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return ""
    if _same_text(path, text):
        return "kept"
    tmp = path + ".new"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
    logger.info("[Update] This machine stays on Debian 13 (%s)", path)
    return "written"


def _may_write(folder: str) -> bool:
    return os.access(folder, os.W_OK)


def _drop_part(dst: str) -> None:
    """The part an earlier write of a service file left beside it (cut off by a power cut or a kill)."""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(dst + ".new")


def put_unit(dst: str, text: str) -> None:
    """A service file written whole beside its place and renamed over it; a part an earlier write
    left goes first, and this one's own part when it fails."""
    part = dst + ".new"
    _drop_part(dst)
    done = False
    try:
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, dst)
        done = True
    finally:
        if not done:
            with contextlib.suppress(OSError):
                os.unlink(part)


def ensure_units(rel: str, run: Any = None, unit_dir: str | None = None, door_current: Any = None) -> list[str]:
    """The service files of the running version where an update made by an older one left older
    ones, or none (the host door's came after install.sh had run). The door is (re)started at each
    start of Kiboto, so it runs the same version; Kiboto's own service takes a new file at its
    next start. Returns the files that changed."""
    unit_dir = unit_dir or UNIT_DIR  # read now, not when the module was loaded
    run = run or _run
    changed, waiting = [], []
    may_write = _may_write(unit_dir)  # not the web process without root: the update helper (root) writes them
    for name in UNITS:
        src = os.path.join(rel, "packaging", name)
        try:
            with open(src, encoding="utf-8") as f:
                want = f.read()
        except OSError:
            continue
        if not want.strip():  # an empty unit file is a masked service to systemd: never put one in place
            logger.warning("[Update] %s of %s is empty: the one in place stays", name, os.path.basename(rel))
            continue
        dst = os.path.join(unit_dir, name)
        try:
            with open(dst, encoding="utf-8") as f:
                have = f.read()
        except FileNotFoundError:
            have = ""
        except OSError:
            continue  # one this process may not read is not its to replace
        if not may_write:
            waiting += [name] if have != want else []
        elif have == want:
            _drop_part(dst)
        else:
            put_unit(dst, want)
            changed.append(name)
    if waiting:
        logger.info("[Update] service files root puts in place at the next update: %s", " ".join(waiting))
    if changed:
        run(["systemctl", "daemon-reload"], timeout=60)
        run(["systemctl", "enable", "-q", *changed], timeout=60)
        logger.info("[Update] service files of this version put in place: %s", " ".join(changed))
    # the door again only when it runs other code: a restart also ends what it started (the
    # encrypted folders and cloud folders it opened)
    stale = "kiboto-door.service" in changed or door_current is None or not door_current()
    if os.path.exists(os.path.join(unit_dir, "kiboto-door.service")) and stale:
        run(["systemctl", "restart", "kiboto-door.service"], timeout=60)
    return changed


def version_of(rel: str) -> tuple[int, int, int] | None:
    """The version an unpacked image says it is, from its own code, not from what was asked for."""
    try:
        with open(os.path.join(rel, "backend", "__init__.py"), encoding="utf-8") as f:
            return release_floor.version_from_text(f.read())
    except OSError:
        return None


def _not_too_old(rel: str, older_ok: "bool | release_floor.AdminWord" = True) -> None:
    """Never below the release floor (release_floor); older than the running version only with an
    administrator's password, which the root service checked (`older_ok`)."""
    found = version_of(rel)
    if found is None:
        raise UpdateFailed("the image does not say which version it is, so it is not installed")
    if release_floor.below_floor(found):
        shown = release_floor.shown(found)
        raise UpdateFailed(f"this machine installs Kiboto {release_floor.shown()} or newer, and the image is {shown}")
    if found < release_floor.running() and not release_floor.allowed(older_ok):
        raise UpdateFailed(f"{release_floor.NEEDS_PASSWORD} (the image is {release_floor.shown(found)})")


def prepare(
    image: str,
    version: str,
    prefix: str = PREFIX,
    run: Any = None,
    older_ok: "bool | release_floor.AdminWord" = True,
    bundle: native_bundle.Fetched | None = None,
) -> str:
    """Makes the new version ready beside the running one. Returns its folder. A version older than
    the running one only with `older_ok` (the root service checked an administrator's password).
    From the release's native bundle instead of the image when `bundle` is given."""
    run = run or _run
    rel = os.path.join(prefix, "releases", f"{version or 'new'}-{time.strftime('%Y%m%d%H%M%S')}")
    try:
        if bundle is None:
            extract(image, rel)
        else:
            extract(image, rel, prefix, run, bundle=bundle)
        with open(os.path.join(rel, UNFINISHED), "w", encoding="utf-8"):
            pass  # until point_at switches to it
        _whole(rel)
        _not_too_old(rel, older_ok)  # before its Python packages are installed or any of its code runs
        venv_for(rel, prefix, run)
        add_missing_tools(rel, run)
        code, said = run(
            [
                os.path.join(rel, "venv", "bin", "python"),
                "-c",
                "import backend.runtime, backend.services.native_update",
            ],
            timeout=120,
            cwd=rel,
            env={**os.environ, "DATA_DIR": os.path.join(rel, ".check")},
        )
        shutil.rmtree(os.path.join(rel, ".check"), ignore_errors=True)
        if code != 0:
            raise UpdateFailed(f"the new version does not load here: {said}")
        rel = _named_by_its_build(rel)
        prepare_code(rel, run)
    except release_floor.WrongPassword:  # said as it is: the page asks again
        _drop_failed(rel)
        raise
    except (UpdateFailed, OSError, tarfile.TarError, docker_client.DockerError, native_bundle.Refused) as e:
        _drop_failed(rel)
        if isinstance(e, Damaged) and bundle is None:
            _forget(image)
        raise UpdateFailed(str(e)) from e
    return rel


def _drop_failed(rel: str) -> None:
    """A version that could not be made ready goes where it stands: often the disk is full, and moving it
    aside first (remove_whole) could then fail and leave it. Its venv link goes first, so what a power cut
    leaves of it counts as no version (_unfinished)."""
    with contextlib.suppress(OSError):
        os.unlink(os.path.join(rel, "venv"))
    shutil.rmtree(rel, ignore_errors=True)


def _whole(rel: str) -> None:
    """A download cut short (the machine lost power while Docker saved the image) can leave all of
    the image's files in place but empty, and Docker serves them as they are. Such a version is
    refused before anything is switched: its service files would read as masked services."""
    try:
        with open(os.path.join(rel, "backend", "__init__.py"), encoding="utf-8") as f:
            named = "__version__" in f.read()
    except OSError:
        named = False
    units = [os.path.join(rel, "packaging", name) for name in UNITS]
    if not named or any(os.path.isfile(u) and os.path.getsize(u) == 0 for u in units):
        raise Damaged("the downloaded version is damaged (its files are empty); it is downloaded again next time")


def _image_repo(ref: str) -> str:
    """ghcr.io/fr0styx/kiboto from ghcr.io/fr0styx/kiboto:2.0.7 or ...@sha256:..."""
    repo = ref.split("@", 1)[0]
    head, _, tail = repo.rpartition("/")
    return f"{head}/{tail.split(':', 1)[0]}" if head else tail.split(":", 1)[0]


def own_images() -> list[dict[str, Any]]:
    """Kiboto's own images in Docker: {id, size in bytes}. [] when Docker does not answer."""
    from backend.services.image_signature import IMAGE_REPOS

    try:
        status, images = docker_client.request("GET", "/images/json")
    except docker_client.DockerError as e:
        logger.warning("[Update] Kiboto's old images could not be listed: %s", e)
        return []
    own = []
    for img in images if status == 200 and isinstance(images, list) else []:
        refs = [*(img.get("RepoTags") or []), *(img.get("RepoDigests") or [])]
        if any(_image_repo(str(r)) in IMAGE_REPOS for r in refs):
            own.append({"id": str(img.get("Id") or ""), "size": int(img.get("Size") or 0)})
    return own


def forget_images(only: set[str] | None = None) -> list[str]:
    """After an update held: Kiboto's images left in Docker go (about 1.9 GB each). A machine Kiboto
    runs uses the files copied out of them, and going back uses the versions kept on disk, never an
    image. One a container still uses is left (Docker refuses). `only`: these ids and no others (the
    system disk's clean-up). Returns the image ids removed."""
    gone = []
    for img in own_images():
        image_id = img["id"]
        if only is not None and image_id not in only:
            continue
        try:
            st, said = docker_client.request("DELETE", f"/images/{image_id}?noprune=false")
        except docker_client.DockerError as e:
            st, said = 0, str(e)
        if st == 200:
            gone.append(image_id)
        else:
            logger.info("[Update] Kiboto's image %s stays: %s", image_id[:19], said)
    if gone:
        logger.info("[Update] Removed %d of Kiboto's images no version needs", len(gone))
    return gone


def _forget(image: str) -> None:
    """The damaged image goes, so the next try downloads it again instead of reading the same."""
    try:
        status, said = docker_client.request("DELETE", f"/images/{image}")
    except docker_client.DockerError as e:
        status, said = 0, str(e)
    if status not in (200, 404):
        logger.warning("[Update] the damaged download %s stays: %s", image, said)


def _named_by_its_build(rel: str) -> str:
    """The folder takes the name of what it holds, version and build (2.0.5-cdfc428-<when>), so a
    person going back sees which version, not the channel's tag it came by."""
    text = ""
    for part in ("backend/__init__.py", "build.env"):
        try:
            with open(os.path.join(rel, part), encoding="utf-8") as f:
                text += f.read() + "\n"
        except OSError:
            continue
    version = re.search(r'^__version__ = "([0-9A-Za-z.+]+)"', text, re.M)
    commit = re.search(r"^BUILD_COMMIT=([0-9a-f]{7})", text, re.M)
    if not version:
        return rel
    named = os.path.join(
        os.path.dirname(rel),
        "-".join([version.group(1), *([commit.group(1)] if commit else []), time.strftime("%Y%m%d%H%M%S")]),
    )
    if os.path.exists(named):
        return rel
    os.rename(rel, named)  # its venv link points into venvs/ by full path and still holds
    return named


DOOR_START_SECS = 1800  # kiboto-door.service's TimeoutStartSec: its first hand-over chowns the data folder


def _start_and_check(port: int, run: Any) -> tuple[bool, str]:
    """Starts the service and waits for it to hold; a start systemd refuses (a masked or broken
    unit) is an answer at once, not after the whole wait.

    The root service is waited for first: kiboto.service starts after it, and an update from a
    version whose web process ran as root makes the door's first start hand the data folder over
    (chown -R, before-update copies included), which can take far longer than the 120 s this start
    is given; the update was then rolled back as "could not be started"."""
    if os.path.exists(os.path.join(UNIT_DIR, "kiboto-door.service")):
        run(["systemctl", "start", "kiboto-door.service"], timeout=DOOR_START_SECS)
    code, said = run(["systemctl", "start", SERVICE], timeout=120)
    if code != 0:
        return False, f"the new version could not be started: {said.strip()[-200:] or code}"
    return healthy(port, stopped=lambda: restarts(run))


def door_runs(rel: str, wait: float = 60.0) -> tuple[bool, str]:
    """Whether the root service answers with the new version's code (A5). The page answered while
    the root service did not start (an import error, a crash loop): the update was kept, and every
    pool, share, firewall change and Revert went through a root service that was not there. Only
    where Kiboto's own user runs the page (elsewhere the page is root and needs no root service)."""
    from backend import door
    from backend.services import web_user

    if not web_user.is_on():
        return True, ""
    if not door.wait_open(timeout=wait):
        return False, "the root service of the new version did not start"
    want = door.version(os.path.join(rel, "backend")).rsplit(":", 1)[-1]
    try:
        have = str(door.call("door.version", timeout=10)).rsplit(":", 1)[-1]
    except (OSError, door.DoorError) as e:
        return False, f"the root service of the new version did not answer: {e}"
    if have != want:
        return False, "the root service still runs other code than the new version"
    return True, ""


def _record(data_dir: str, result: str, why: str = "", **extra: Any) -> None:
    """How the update ended, for Kiboto to say after its start; written by the helper (root), so
    the file goes to the data folder's owner, who must read it and mark it reported."""
    from backend.services import self_updater

    self_updater.write_update_result(data_dir, result, why, **extra)
    path = os.path.join(data_dir, self_updater.RESULT_FILE)
    try:
        st = os.stat(data_dir)
        if st.st_uid != 0 and os.path.exists(path):
            os.lchown(path, st.st_uid, st.st_gid)
    except OSError as e:
        logger.warning("[Update] %s stays root's: %s", self_updater.RESULT_FILE, e)


def _hand_back(data_dir: str) -> None:
    """What the helper (root) made in the data folder goes to the folder's owner before Kiboto
    starts: the user kiboto when Kiboto is not root (ADR 0006), which could not open it otherwise.
    That is the before-update snapshots alone (an earlier helper took them as root; this one takes
    and puts them back as the owner, _in_the_owners_name). Never the rest of the data folder: what
    root's services keep there, Samba's private folder (password databases, its msg.sock) and root's
    logs, stays root's, also inside a snapshot. Nothing changes where the folder is root's."""
    try:
        st = os.stat(data_dir)
    except OSError:
        return
    from backend.services import data_snapshot

    top = data_snapshot.snapshot_root(data_dir)
    if st.st_uid == 0 or os.path.islink(top) or not os.path.isdir(top):
        return
    from backend.services.dir_fds import open_dir_nofollow

    try:  # every name is changed in a folder held open, reached through no link (the web user's folder)
        parent = open_dir_nofollow(os.sep, os.path.dirname(top))
    except OSError as e:
        logger.warning("[Update] %s stays root's: %s", top, e)
        return
    try:
        for folder, dirs, files, fd in os.fwalk(os.path.basename(top), dir_fd=parent):
            dirs[:] = [d for d in dirs if not _roots_own(folder, d)]  # never walked into
            if folder == os.path.basename(top):
                os.chown(fd, st.st_uid, st.st_gid)
            for name in [*dirs, *files]:
                if _roots_own(folder, name):
                    continue
                try:
                    os.chown(name, st.st_uid, st.st_gid, dir_fd=fd, follow_symlinks=False)
                except OSError as e:
                    logger.warning("[Update] %s stays root's: %s", name, e)
    finally:
        os.close(parent)


def _roots_own(folder: str, name: str) -> bool:
    """Samba's private folder (in a snapshot taken as root) or a log root writes: root's for good."""
    from backend.services import web_user

    return (name == "private" and os.path.basename(folder) == "samba") or web_user.is_roots_log(name)


WEB_USER_DROP_IN = "/etc/systemd/system/kiboto.service.d/web-user.conf"  # services/web_user.DROP_IN


def _in_the_owners_name(data_dir: str, what: list[str]) -> str:
    """Takes or puts back a snapshot (data_snapshot's `take` or `restore`). Where this is root and the
    data folder is someone else's (the web user's, ADR 0006), it is done as that user in a process of
    its own: root following that folder's links and file lists could be made to write anywhere.
    Returns what was printed (a new snapshot's folder); an OSError says why it failed."""
    from backend.services import data_snapshot

    st = os.stat(data_dir)
    if os.geteuid() != 0 or st.st_uid == 0:
        try:
            if what[0] == "take":
                keep = what[4] if len(what) > 4 else None
                return data_snapshot.take_snapshot(what[1], label=what[2], extra=json.loads(what[3]), protect=keep)
            data_snapshot.SIGN_INS_SAID.clear()
            data_snapshot.restore_snapshot(what[1], what[2])
        except OSError:
            raise
        except data_snapshot.failures() as e:
            raise OSError(str(e)) from e
        return "".join(data_snapshot.SIGN_INS_MARK + why for why in data_snapshot.SIGN_INS_SAID[:1])
    _hand_back(data_dir)  # what root left there earlier is the owner's to replace
    code_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    res = subprocess.run(
        [sys.executable, "-m", "backend.services.data_snapshot", *what],
        user=st.st_uid,
        group=st.st_gid,
        extra_groups=[],
        cwd=code_root,
        env={**os.environ, "DATA_DIR": data_dir, "HOME": data_dir},
        capture_output=True,
        text=True,
        timeout=3600,
        check=False,
    )
    if res.returncode != 0:
        raise OSError((res.stderr or res.stdout or "it did not finish").strip()[-400:])
    return (res.stdout.strip().splitlines() or [""])[-1]


def _root_for_older(rel: str, run: Any, drop_in: str = WEB_USER_DROP_IN) -> None:
    """A version from before ADR 0006 step 9 cannot run as the user kiboto (it does root's work
    itself): going back to one, Kiboto runs as root again."""
    if os.path.exists(drop_in) and not os.path.exists(os.path.join(rel, "backend", "services", "web_user.py")):
        os.remove(drop_in)
        run(["systemctl", "daemon-reload"], timeout=60)
        logger.warning("[Update] %s runs as root: it is older than Kiboto without root", os.path.basename(rel))


def _door_follows(rel: str, run: Any) -> None:
    """The helper (root) puts this version's service files in place and starts the host door again
    on its code before Kiboto starts: once Kiboto is not root (ADR 0006) it cannot do that itself."""
    _root_for_older(rel, run)
    try:
        ensure_units(rel, run)  # no door_current: the door is started again whatever it runs
    except OSError as e:
        logger.warning("[Update] the service files of %s were not put in place: %s", os.path.basename(rel), e)
    from backend.services import screen_unit

    try:
        screen_unit.help_goes(rel, run)
    except OSError as e:
        logger.warning("[Update] Help and repair could not be taken away: %s", e)


def point_at(rel: str, prefix: str = PREFIX) -> str:
    """Makes `rel` the version the service starts. Returns the folder it started before ('' if none)."""
    current = os.path.join(prefix, "current")
    before = os.path.realpath(current) if os.path.islink(current) else ""
    swap = current + ".new"
    if os.path.islink(swap):
        os.remove(swap)
    os.symlink(rel, swap)
    os.replace(swap, current)  # one step: there is always a version to start
    with contextlib.suppress(FileNotFoundError):
        os.remove(os.path.join(rel, UNFINISHED))  # a version that ran: kept as one (prune)
    if before and before != rel:
        with open(os.path.join(prefix, "previous"), "w", encoding="utf-8") as f:
            f.write(before + "\n")
    return before


def restarts(run: Any = None) -> int:
    """How often systemd has started the service again since it was last started by hand."""
    code, said = (run or _run)(["systemctl", "show", SERVICE, "-p", "NRestarts", "--value"], timeout=10)
    return int(said) if code == 0 and said.strip().isdigit() else 0


DEGRADED_FOR_SECS = 60.0  # "degraded" this long in a row: the new version has a failed part


def _health_status(port: int) -> str:
    """The status the app reports: "ok", "degraded" (a 503 with its body) or "" (no answer)."""
    url = f"http://127.0.0.1:{port}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=5) as r:  # noqa: S310 (this machine)
            return str(json.load(r).get("status") or "")
    except urllib.error.HTTPError as e:  # a 503: the answer is in its body
        try:
            return str(json.loads(e.read() or b"{}").get("status") or "")
        except (OSError, ValueError):
            return ""
    except (OSError, ValueError):
        return ""


def healthy(
    port: int,
    timeout: float = HEALTH_TIMEOUT_SECS,
    dwell: float = OK_DWELL_SECS,
    sleep: Any = time.sleep,
    stopped: Any = None,
) -> tuple[bool, str]:
    """True once the app itself reports "ok" and keeps doing so for `dwell` seconds. `stopped`
    says how often the service has stopped and been started again: three times is an answer."""
    deadline = time.time() + timeout
    good_since: float | None = None
    degraded_since: float | None = None
    said = "the new version did not answer"
    while time.time() < deadline:
        status = _health_status(port)
        if status == "degraded":
            # answered 503 with "degraded": a part failed. Read as "no answer" before (urlopen raises
            # on a 503), so a broken version was rolled back only after the whole wait, said as "did
            # not answer". A part can be slow to come up, so only a minute of it is an answer.
            degraded_since = degraded_since or time.time()
            if time.time() - degraded_since >= DEGRADED_FOR_SECS:
                return False, "the app reported a failed part (degraded)"
        else:
            degraded_since = None
        if not status and stopped and stopped() >= 3:
            return False, "the new version stops as soon as it starts"
        if status == "ok":
            good_since = good_since or time.time()
            if time.time() - good_since >= dwell:
                return True, f"ok for {int(dwell)} s"
        else:
            good_since = None
            said = "the new version did not report ok" if status else said
        sleep(2)
    return False, said


def _previous(prefix: str) -> str:
    try:
        with open(os.path.join(prefix, "previous"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _set_previous(prefix: str, rel: str) -> None:
    path = os.path.join(prefix, "previous")
    if rel:
        with open(path, "w", encoding="utf-8") as f:
            f.write(rel + "\n")
    elif os.path.exists(path):
        os.remove(path)


def _unfinished(rel: str) -> bool:
    """A folder in releases/ that is no version: never switched to (UNFINISHED: its helper was killed
    before the switch), or cut off (a power cut) while it was unpacked or while _drop_failed removed it.
    The link to its Python environment is made after the unpacking and goes first."""
    return os.path.exists(os.path.join(rel, UNFINISHED)) or not os.path.lexists(os.path.join(rel, "venv"))


def releases_to_prune(prefix: str = PREFIX, keep: int = KEEP_RELEASES) -> list[str]:
    """The version folders prune() removes: older than the newest `keep`, never the current or the
    previous one. An _unfinished() folder is not one of them: it goes, and takes no place of a real
    earlier version."""
    root = os.path.join(prefix, "releases")
    current = os.path.realpath(os.path.join(prefix, "current"))
    previous = _previous(prefix)
    kept = (current, os.path.realpath(previous) if previous else "")
    try:
        rels = sorted((os.path.join(root, n) for n in os.listdir(root)), key=os.path.getmtime, reverse=True)
    except OSError:
        return []
    half = [r for r in rels if _unfinished(r) and os.path.realpath(r) not in kept]
    finished = [r for r in rels if r not in half]
    return [*half, *(r for r in finished[keep:] if os.path.realpath(r) not in kept)]


def left_aside(prefix: str = PREFIX) -> list[str]:
    """What an interrupted update or removal left in the download folder. Only under the update's lock
    is none of it in use."""
    folder = os.path.join(prefix, native_bundle.DOWNLOADS)
    try:
        return [] if os.path.islink(folder) else [os.path.join(folder, n) for n in sorted(os.listdir(folder))]
    except OSError:
        return []


def remove_whole(path: str, prefix: str = PREFIX) -> bool:
    """Removes a version, a Python environment or something left_aside(). A folder is renamed into the
    download folder first and emptied there: cut off half way (a power cut), what is left of it is no
    version any more, and the next prune() or clean-up takes the rest. Emptied in its place it had the
    newest date of all, took the place of a good version and was offered to go back to. When it can't be
    renamed it stays whole. Whether it is gone."""
    folder = os.path.join(prefix, native_bundle.DOWNLOADS)
    aside = path
    if os.path.dirname(path) != folder:
        aside = os.path.join(folder, f"old-{secrets.token_hex(4)}-{os.path.basename(path)}")
        try:
            os.makedirs(folder, mode=0o700, exist_ok=True)
            if os.path.islink(folder):
                raise OSError(f"{folder} is a link")
            os.rename(path, aside)
        except OSError as e:
            logger.warning("[Update] %s stays: it could not be moved aside (%s)", path, e)
            return False
    if os.path.isdir(aside) and not os.path.islink(aside):
        shutil.rmtree(aside, ignore_errors=True)
    else:
        with contextlib.suppress(OSError):  # it stays, and the next run tries again
            os.unlink(aside)
    return not os.path.lexists(aside)


def prune(prefix: str = PREFIX, keep: int = KEEP_RELEASES) -> None:
    """Removes what an interrupted update or removal left, releases_to_prune(), then the Python
    environments no version uses any more. Called by the helper, which holds the update lock, so no
    version is being made ready meanwhile."""
    for path in (*left_aside(prefix), *releases_to_prune(prefix, keep)):
        remove_whole(path, prefix)
    prune_venvs(prefix)


def venvs_to_prune(prefix: str = PREFIX, without: list[str] | None = None) -> list[str]:
    """The Python environments no kept version uses (about 460 MB each), `without` being versions about
    to go. One that is not finished (no .ready in it) is left: it may be being made for a version right
    now."""
    root, venvs = os.path.join(prefix, "releases"), os.path.join(prefix, "venvs")
    try:
        names = os.listdir(venvs)
    except OSError:
        return []
    used = set()
    for rel in os.listdir(root) if os.path.isdir(root) else []:
        link = os.path.join(root, rel, "venv")
        if os.path.islink(link) and os.path.join(root, rel) not in (without or []):
            used.add(os.path.realpath(link))
    return [
        venv
        for venv in (os.path.join(venvs, name) for name in names)
        if os.path.realpath(venv) not in used and os.path.exists(os.path.join(venv, ".ready"))
    ]


def prune_venvs(prefix: str = PREFIX) -> list[str]:
    """Removes venvs_to_prune(); returns their names."""
    gone = []
    for venv in venvs_to_prune(prefix):
        if remove_whole(venv, prefix):
            gone.append(os.path.basename(venv))
    if gone:
        logger.info("[Update] Removed %d Python environment(s) no kept version uses", len(gone))
    return gone


def _keep_a_copy(rel: str, data_dir: str) -> None:
    """A copy of the whole system to start from (btrfs system disk); never stops the update. Taken
    holding dpkg's lock, so no package work is half way through in it (package_work)."""
    from backend.services import boot_environments

    with package_work.dpkg_quiet() as quiet:
        if not quiet:
            logger.warning("[Update] no copy of the system was kept: Debian's packages were changing")
            return
        boot_environments.before_update(_shown_version(rel), data_dir)


def _shown_version(rel: str) -> str:
    """A release folder's name as people read it: "2.1.1 (93e69b8)", or "2.1.1" without a build id."""
    parts = os.path.basename(rel).split("-")
    build = next((p for p in parts[1:] if re.fullmatch(r"[0-9a-f]{7,12}", p) and not p.isdigit()), "")
    return f"{parts[0]} ({build})" if build else parts[0]


def apply(rel: str, data_dir: str, port: int, image: str = "", prefix: str = PREFIX, run: Any = None) -> str:
    """The helper's work, run outside the service: switch to `rel`, and back if it does not hold.
    Returns "updated", "rolled_back" or "not_applied"."""
    run = run or _run
    held = _take_over(prefix)
    if held is None:
        if os.path.realpath(rel) != os.path.realpath(os.path.join(prefix, "current")):
            remove_whole(rel, prefix)
        _record(data_dir, "not_applied", BUSY, to_image=image)
        return "not_applied"
    try:
        current = os.path.join(prefix, "current")
        m = {
            "kind": "update",
            "to": rel,
            "from": os.path.realpath(current) if os.path.islink(current) else "",
            "earlier": _previous(prefix),
            "restore": "",
            "data_dir": data_dir,
            "port": int(port),
            "image": image,
        }
        return _stopped_for(m, prefix, run, _switch)
    finally:
        _let_go(held)


def _stopped_for(m: dict[str, Any], prefix: str, run: Any, work: Any) -> str:
    """Do not start a second switch or touch data while the previous recovery is pending."""
    if os.path.exists(os.path.join(prefix, SWITCHING)):
        raise UpdateBusy(BUSY)
    _allow_start(prefix)  # no pending switch above, so any leftover guard belongs to a finished operation
    _mark(prefix, m)
    finished = False
    try:
        code, said = run(["systemctl", "stop", SERVICE], timeout=180)
        if code:
            logger.error("[Update] Cannot confirm service stop: %s", said)
            finished = True
            return "recovery_pending"
        result = work(m, prefix, run)
        finished = True
        return result
    finally:
        if not finished:
            _never_left_stopped(m, prefix, run)


def _never_left_stopped(m: dict[str, Any], prefix: str, run: Any) -> None:
    err = sys.exc_info()[1]
    why = f"it stopped part way ({err.__class__.__name__}: {err})" if err else "it stopped part way"
    if _marked(prefix) is None:  # its result was recorded already (stopped while tidying up): Kiboto runs
        logger.error("[Update] %s after its result was recorded", why)
        run(["systemctl", "start", SERVICE], timeout=120)
        return
    logger.error("[Update] %s: putting the version before back", why)
    # Never start against partially restored data. If recovery itself fails, the
    # durable switch record is the only safe route back on the next attempt.
    _undo(m, why, prefix, run)


def _switch(m: dict[str, Any], prefix: str, run: Any) -> str:
    rel, data_dir, image = m["to"], m["data_dir"], m["image"]
    try:
        # the version this data belongs to: going back takes both together
        extra = {"kind": "update", "to": os.path.basename(rel), "from_release": os.path.basename(m["from"])}
        snapshot = _in_the_owners_name(data_dir, ["take", data_dir, "before-update", json.dumps(extra)])
    except OSError as e:
        _hand_back(data_dir)
        run(["systemctl", "start", SERVICE], timeout=120)
        _record(data_dir, "not_applied", f"could not snapshot the data folder: {e}", to_image=image)
        _drop_never_used(m, prefix)
        _unmark(prefix)
        return "not_applied"
    _keep_a_copy(rel, data_dir)
    m["restore"] = snapshot
    _mark(prefix, m)
    point_at(rel, prefix)
    _door_follows(rel, run)
    _hand_back(data_dir)
    ok, why = _start_and_check(m["port"], run)
    if ok:
        ok, door_why = door_runs(rel)
        why = why if ok else door_why
    if ok:
        return _kept(m, why, prefix)
    logger.error("[Update] The new version did not hold (%s): going back", why)
    return _undo(m, why, prefix, run)


def _kept(m: dict[str, Any], why: str, prefix: str) -> str:
    if m["kind"] == "back":
        _record(m["data_dir"], "reverted", _with_note(why, m))
        _unmark(prefix)
        return "reverted"
    _record(m["data_dir"], "updated", why, to_image=m["image"])
    _unmark(prefix)
    prune(prefix)
    forget_images()
    return "updated"


def _undo(m: dict[str, Any], why: str, prefix: str, run: Any) -> str:
    """Back to the version the switch started from, with its data where the data was changed: the
    new version ran on it (switched), or going back had begun to put older data in."""
    data_dir, update = m["data_dir"], m["kind"] == "update"
    current = os.path.realpath(os.path.join(prefix, "current"))
    switched = bool(m["from"]) and current == os.path.realpath(m["to"])
    # Remember the decision before touching the data. After a cut the candidate might
    # start with the restored snapshot and look healthy despite having failed already.
    undoing = m.get("undoing") is True
    if switched and not undoing:
        try:
            _mark(prefix, {**m, "undoing": True})
        except OSError as e:
            logger.error("[Update] Cannot record rollback. No data was restored: %s", e)
            return "recovery_pending"
    # The link changes only after the restore. Finish the service files and previous
    # pointer without replaying the snapshot over any writes since that restart.
    returned = undoing and not switched and bool(m["from"]) and current == os.path.realpath(m["from"])
    restore = m["restore"] if switched or (m.get("data_changed") and not returned) else ""
    note = ""
    if switched or restore:
        code, said = run(["systemctl", "stop", SERVICE], timeout=180)
        if code:
            logger.error("[Update] Cannot confirm service stop before recovery: %s", said)
            return "recovery_pending"
    if restore:
        try:
            note = _restore_data(prefix, restore, data_dir)
        except (OSError, ValueError) as e:
            logger.error("[Update] %s. Restore failed, leaving recovery pending: %s", why, e)
            return "recovery_pending"
    if switched:
        point_at(m["from"], prefix)
    _allow_start(prefix)
    if switched or returned:
        _door_follows(m["from"], run)
        if update:
            _set_previous(prefix, m.get("earlier") or "")  # the version that failed is nobody's "previous"
    run(["systemctl", "reset-failed", SERVICE], timeout=30)  # a crash loop may have used up its starts
    _hand_back(data_dir)
    code, said = run(["systemctl", "start", SERVICE], timeout=120)
    if code:
        logger.error("[Update] Could not restart after recovery: %s", said)
        return "recovery_pending"
    if update:
        result = "rolled_back" if switched or returned else "not_applied"
        _record(data_dir, result, _with_note(why, {"sign_ins": note}), to_image=m["image"])
        _drop_never_used(m, prefix)
    else:
        result = "not_reverted"
        _record(data_dir, result, f"{why}; the version before going back runs again" if switched else why)
    _unmark(prefix)
    return result


def _drop_never_used(m: dict[str, Any], prefix: str) -> None:
    """An update's new folder that was never switched to goes (about 1 GB), else it stayed and took
    a kept version's place. Only a folder in releases/ that is neither current nor previous."""
    rel = os.path.realpath(m["to"])
    previous = _previous(prefix)
    if (
        m["kind"] == "update"
        and os.path.dirname(rel) == os.path.realpath(os.path.join(prefix, "releases"))
        and rel != os.path.realpath(os.path.join(prefix, "current"))
        and rel != (os.path.realpath(previous) if previous else "")
    ):
        remove_whole(rel, prefix)


def after_cut_off(prefix: str = PREFIX, run: Any = None) -> bool:
    """At the root service's start: an update or going back the machine stopped in the middle of
    (a power cut, a helper that was killed) goes to a helper that finishes it or goes back. Not
    while a helper runs: the helper itself starts the door again on the new version. True when
    one was handed over."""
    m = _marked(prefix)
    if m is None:
        return False
    run = run or _run
    fd = _open_lock(prefix)
    try:
        if not _try_lock(fd) or _handed(_note(fd), time.time()):
            return False
        current = os.path.realpath(os.path.join(prefix, "current"))
        if m["kind"] == "back" and m.get("undoing") and m["from"]:
            # The failed older release may predate durable rollback. Only a kept
            # release inside the installation can supply a recovery helper.
            source = _release_named(os.path.basename(m["from"]), prefix)
            if source and os.path.realpath(source) == os.path.realpath(m["from"]):
                current = source
        code, said = run(
            [
                "systemd-run",
                "--no-block",  # the door is starting: never wait for the machine's start here
                "--unit",
                FINISH_UNIT,
                "--collect",
                "--quiet",
                f"--working-directory={current}",
                f"--setenv=DATA_DIR={m['data_dir']}",
                os.path.join(current, "venv", "bin", "python"),
                "-m",
                "backend.services.native_update",
                "finish",
            ],
            timeout=30,
        )
        if code != 0:
            logger.error("[Update] An unfinished update could not be handed to a helper: %s", said)
            return False
        _hand_over(fd)
        logger.warning("[Update] An update the machine stopped in the middle of is being finished")
        return True
    finally:
        os.close(fd)


def finish(prefix: str = PREFIX, run: Any = None) -> str:
    """The helper after_cut_off starts: the version switched to stays when it holds now, else the
    one before comes back with its data. "" when there was nothing left to do."""
    run = run or _run
    held = _take_over(prefix)
    if held is None:
        return ""
    try:
        m = _marked(prefix)
        if m is None:
            return ""
        if m.get("undoing") is True:
            return _undo(m, "the machine stopped during rollback", prefix, run)
        if os.path.realpath(os.path.join(prefix, "current")) != os.path.realpath(m["to"]):
            return _undo(m, "the machine stopped before the switch", prefix, run)
        # A revert can stop between switching the link (copy complete) and permitting startup.
        _allow_start(prefix)
        run(["systemctl", "start", "--no-block", SERVICE], timeout=30)
        ok, why = healthy(m["port"], timeout=FINISH_WAIT_SECS, stopped=lambda: restarts(run))
        if ok and m["kind"] == "update":
            ok, door_why = door_runs(m["to"])
            why = why if ok else door_why
        if ok:
            return _kept(m, why, prefix)
        return _undo(m, f"the machine stopped during the switch, and then {why}", prefix, run)
    finally:
        _let_go(held)


# --- going back to the version before ---------------------------------------------------------------
def versions_to_go_back_to(data_dir: str, prefix: str = PREFIX) -> list[dict[str, Any]]:
    """The versions this machine can go back to: an update's snapshot whose release is still here,
    with the data as it was before that update. Newest first."""
    from backend.services.data_snapshot import list_snapshots

    out = []
    for snap in list_snapshots(data_dir):
        name = _goes_back_to(snap, prefix)
        if not name:
            continue
        out.append(
            {
                "id": snap["id"],
                "created_at": snap.get("created_at"),
                "version": _shown(name),
                "image": "",
                "tag": name,
                "image_available": bool(_whole_way_back(snap, prefix)),
            }
        )
    return out


def _goes_back_to(snap: dict[str, Any], prefix: str = PREFIX) -> str:
    """The release an update's snapshot belongs to; "" for any other snapshot, and for the release
    running now, which is no way back."""
    name = str(snap.get("from_release") or "")
    current = os.path.basename(os.path.realpath(os.path.join(prefix, "current")))
    return name if snap.get("kind") == "update" and name != current and "/" not in name else ""


def _whole_way_back(snap: dict[str, Any], prefix: str = PREFIX) -> str:
    """The folder of the release this snapshot goes back to: kept in root's releases, and whole. Or ""."""
    name = _goes_back_to(snap, prefix)
    rel = _release_named(name, prefix) if name else ""
    return rel if rel and not _unfinished(rel) else ""


def _shown(name: str) -> str:
    """2.0.5 (cdfc428) for 2.0.5-cdfc428-20261122171949; the first part of an older name."""
    parts = name.split("-")
    if len(parts) >= 3 and re.fullmatch(r"[0-9a-f]{7}", parts[1]):
        return f"{parts[0]} ({parts[1]})"
    return parts[0]


_RELEASE_NAME = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,99}$")


def _release_named(name: str, prefix: str = PREFIX) -> str:
    """The folder of a kept release by its name, "" when the name is not one: never ".", "..", a
    path, or a link leading out of releases/."""
    root = os.path.join(prefix, "releases")
    rel = os.path.join(root, name)
    if not _RELEASE_NAME.match(name or "") or os.path.dirname(os.path.realpath(rel)) != os.path.realpath(root):
        return ""
    return rel if os.path.isdir(rel) else ""


# the release root checked, given to the helper for going back in its environment: a helper from
# before this was done takes no notice of it
CHECKED_RELEASE = "KIBOTO_BACK_TO"


def back(snapshot: str, data_dir: str, port: int, prefix: str = PREFIX, run: Any = None) -> str:
    """The helper's work for going back: the release the snapshot belongs to and the data as it
    was, together. The data of now is saved first. Only to the release that was checked
    (CHECKED_RELEASE), when the caller named one. Returns "reverted" or "not_reverted"."""
    run = run or _run
    from backend.fsutil import read_small_file

    try:  # the web user's file: never through a link, never a pipe, never without end
        name = str(
            json.loads(read_small_file(os.path.join(snapshot, "manifest.json"), 1 << 20) or b"{}").get("from_release")
            or ""
        )
    except (ValueError, AttributeError, RecursionError):
        name = ""
    checked = os.environ.get(CHECKED_RELEASE, "")
    if checked and name != checked:
        _record(data_dir, "not_reverted", "the saved copy no longer belongs to the version that was chosen")
        return "not_reverted"
    rel = _release_named(name, prefix)
    if not rel:
        _record(data_dir, "not_reverted", "the version to go back to is no longer here")
        return "not_reverted"
    held = _take_over(prefix)
    if held is None:
        _record(data_dir, "not_reverted", BUSY)
        return "not_reverted"
    try:
        current = os.path.join(prefix, "current")
        m = {
            "kind": "back",
            "to": rel,
            "from": os.path.realpath(current) if os.path.islink(current) else "",
            "restore": "",
            "data_dir": data_dir,
            "port": int(port),
            "image": "",
            "snapshot": snapshot,
        }
        return _stopped_for(m, prefix, run, _go_back)
    finally:
        _let_go(held)


def _go_back(m: dict[str, Any], prefix: str, run: Any) -> str:
    rel, data_dir = m["to"], m["data_dir"]
    try:
        m["restore"] = _in_the_owners_name(
            # keep the snapshot this puts back: taking one prunes the oldest, and it may be that one
            data_dir,
            ["take", data_dir, "before-revert", json.dumps({"kind": "revert"}), m["snapshot"]],
        )
        m["data_changed"] = True  # from here on the data of now is what a way back puts in
        _mark(prefix, m)
        m["sign_ins"] = _restore_data(prefix, m["snapshot"], data_dir)
        if m["sign_ins"]:
            _mark(prefix, m)  # said also when a power cut comes before the end
    except (OSError, ValueError) as e:
        if m.get("data_changed"):
            # A snapshot is copied file by file. Put today's copy back before the service starts.
            return _undo(m, f"the earlier data could not be put back: {e}", prefix, run)
        _hand_back(data_dir)
        run(["systemctl", "start", SERVICE], timeout=120)
        _record(data_dir, "not_reverted", f"the earlier data could not be put back: {e}")
        _unmark(prefix)
        return "not_reverted"
    point_at(rel, prefix)
    _allow_start(prefix)
    _door_follows(rel, run)
    run(["systemctl", "reset-failed", SERVICE], timeout=30)
    _hand_back(data_dir)
    ok, why = _start_and_check(m["port"], run)
    if ok:
        return _kept(m, why, prefix)
    # the older version does not start: back to the one it came from, with its data (A3), as an
    # update that does not hold goes back; else the machine was left on a version that does not run
    logger.error("[Update] The version gone back to did not start (%s): returning", why)
    return _undo(m, why, prefix, run)


def _door(op: str, here: Any, **args: Any) -> Any:
    """`op` in the host door where it runs (ADR 0006), else `here`; a failure is UpdateFailed."""
    from backend import door

    try:
        return door.via(op, here, **args)
    except UpdateFailed:
        raise
    except door.DoorLost as e:  # it may still be running there: never "not applied"
        raise StillGettingReady(str(e)) from None
    except (RuntimeError, ValueError) as e:  # the door's refusal or failure, said as it was
        if str(e) == BUSY or str(e).endswith(package_work.LATER):  # the class does not cross the door:
            raise UpdateBusy(str(e)) from None  # said as busy (409), not as failed (502)
        raise UpdateFailed(str(e)) from None


def add_missing_tools_now() -> list[str]:
    """What the running version needs from Debian (add_missing_tools), at start; through the door
    where it runs."""
    return _door("packages.add_missing", lambda: add_missing_tools(os.path.join(PREFIX, "current")))


def start_back(
    snapshot_id: str,
    data_dir: str,
    port: int,
    prefix: str = PREFIX,
    run: Any = None,
    user_id: str = "",
    password: str = "",
    older_ok: "bool | release_floor.AdminWord | None" = None,
) -> None:
    """Hands going back to a helper that outlives the restart. Raises UpdateFailed when it cannot.
    Through the host door where it runs (ADR 0006), with the door's own data folder and port. A
    release older than the floor only with an administrator's password (OS10-DOOR-7), which the door
    checks; PermissionError when it is wrong."""
    if run is None and prefix == PREFIX:

        def here(snapshot_id: str, user_id: str, password: str) -> None:
            ok = release_floor.AdminWord(user_id, password) if older_ok is None else older_ok
            _start_back_here(snapshot_id, data_dir, port, older_ok=ok)

        _door("update.back", here, snapshot_id=snapshot_id, user_id=user_id, password=password)
        return
    _start_back_here(snapshot_id, data_dir, port, prefix, run, older_ok=True if older_ok is None else older_ok)


def _start_back_here(
    snapshot_id: str,
    data_dir: str,
    port: int,
    prefix: str = PREFIX,
    run: Any = None,
    older_ok: "bool | release_floor.AdminWord" = True,
) -> None:
    from backend.services.data_snapshot import list_snapshots

    snap = next((s for s in list_snapshots(data_dir) if s["id"] == snapshot_id), None)
    if not snap:
        raise UpdateFailed("that earlier version is not available")
    _begin_back(snap, data_dir, port, prefix, run, older_ok)


def _begin_back(
    snap: dict[str, Any],
    data_dir: str,
    port: int,
    prefix: str = PREFIX,
    run: Any = None,
    older_ok: "bool | release_floor.AdminWord" = True,
) -> None:
    """Hands going back to `snap` to the helper. The list is not read again: everything here, and the
    helper, goes by the release this one reading of the snapshot's note names."""
    run = run or _run
    kept_rel = _whole_way_back(snap, prefix)
    if not kept_rel:  # only a version kept in root's releases, never the running one
        raise UpdateFailed("that earlier version is not available")
    kept = version_of(kept_rel)
    if release_floor.below_floor(kept) and not release_floor.allowed(
        older_ok
    ):  # a kept release with a known bug in the door
        raise UpdateFailed(
            f"{release_floor.NEEDS_PASSWORD} (the kept version is {release_floor.shown(kept) if kept else 'not known'})"
        )
    code_dir = _code_for_going_back(snap, prefix)
    with _update_lock(prefix) as lock:
        _one_at_a_time(run)
        data_key_first(data_dir)
        # a version from before this was done has nothing prepared. The page waits for this answer:
        # what takes longer is prepared at that version's own start
        prepare_code(kept_rel, run, limit=60)
        unit = f"kiboto-revert-{int(time.time())}"
        code, said = run(
            [
                "systemd-run",
                "--unit",
                unit,
                "--collect",
                "--quiet",
                f"--working-directory={code_dir}",
                f"--setenv=DATA_DIR={data_dir}",
                f"--setenv={CHECKED_RELEASE}={os.path.basename(kept_rel)}",
                os.path.join(code_dir, "venv", "bin", "python"),
                "-m",
                "backend.services.native_update",
                "back",
                snap["path"],
                data_dir,
                str(port),
            ],
            timeout=30,
        )
        if code != 0 and code != 127 and not _surely_no_unit(unit, run):
            _hand_over(lock)  # it may come for the lock: nothing else begins before it had the time to
            raise StillGettingReady(f"it is not known whether going back began: {said}")
        if code != 0:
            raise UpdateFailed(f"going back could not be handed over: {said}")
        _hand_over(lock)


def _surely_no_unit(unit: str, run: Any) -> bool:
    """After systemd-run failed: systemd itself says it knows no such unit. systemd-run gives up waiting
    for its answer before we do (25 s) and ends as with any refusal, and systemd may start the helper all
    the same. Asked twice: a request it still had before the first question is done by the second."""
    for pause in (0, 2):
        time.sleep(pause)
        code, said = run(["systemctl", "show", "--property=LoadState", "--value", f"{unit}.service"], timeout=10)
        if code != 0 or said.strip() != "not-found":
            return False
    return True


def _code_for_going_back(snap: dict[str, Any], prefix: str = PREFIX) -> str:
    """Whose code runs the way back: the release gone back to, which ran here before, not the one
    being left, which may be the broken one (an error in its `back`, a damaged venv). The release
    being left only where the one gone back to has no venv, or is too old to go back the way this
    one does (before Kiboto without root and the console's revert, before its before-revert
    snapshot kept the one being put back, before today's sign-ins and lists of what is on the disks were kept, or before it went only
    to the release that was checked)."""
    current = os.path.realpath(os.path.join(prefix, "current"))
    rel = _release_named(str(snap.get("from_release") or ""), prefix)
    if not rel or not os.access(os.path.join(rel, "venv", "bin", "python"), os.X_OK):
        return current
    try:
        with open(os.path.join(rel, "backend", "services", "native_update.py"), encoding="utf-8") as f:
            code = f.read()
        with open(os.path.join(rel, "backend", "services", "data_snapshot.py"), encoding="utf-8") as f:
            snap_code = f.read()
    except OSError:
        return current
    # its before-revert snapshot must keep the snapshot it puts back (protect): an older release's
    # pruning deletes it, and the revert then fails after the page was told it had begun
    able = (
        "def _root_for_older" in code
        and '"back-latest"' in code
        and "protect=protect" in snap_code
        and '"recovery_pending"' in code
        and "signin_carry" in snap_code  # keeps today's passwords and people, not that day's
        and "records_carry" in snap_code  # and which folders are encrypted, where machines' disks are
        and CHECKED_RELEASE in code
    )
    return os.path.realpath(rel) if able else current


def _one_at_a_time(run: Any) -> None:
    """No update or going back while Debian's packages change (package_work), nor the other way round:
    the copy of the system would hold half-configured packages."""
    said = package_work.debian_at_work(run)
    if said:
        raise UpdateBusy(said)


def data_key_first(data_dir: str) -> None:
    """Before anything is downloaded or stopped: an update and going back both copy the data folder once
    Kiboto is stopped, and without the data key that copy fails. UpdateFailed with that sentence alone.
    The copy is the web user's work, which has the key from the root service. While that does not answer (an
    update broke it: what `kiboto revert` is for) the copy takes the encrypted chats as they are, so a key
    root itself could not open is no reason to refuse."""
    from backend import db_crypto, door
    from backend.services import data_snapshot

    try:
        owner = os.stat(data_dir).st_uid
    except OSError:
        return  # no data folder, no chats: what follows says what is wrong
    if owner != 0 and not (door.inside() or door.wait_open(timeout=5)):
        return
    try:
        data_snapshot.ask_for_key(data_dir)
    except db_crypto.DataKeyError as e:
        raise UpdateFailed(str(e)) from None


def _room_for_an_update(prefix: str = PREFIX, docker: str = "/var/lib/docker") -> None:
    """An update needs room on the system disk (the download, the release, a new venv, a copy of the
    data folder and of the system): refused in plain words before anything is downloaded."""
    from backend.services import boot_environments

    for place in (prefix, docker):
        try:
            free = boot_environments.free_bytes(place)
        except OSError:
            continue
        if free < UPDATE_ROOM_BYTES:
            raise UpdateFailed(
                f"there is not enough free space on the system disk ({free / 1e9:.1f} GB free, about "
                f"{UPDATE_ROOM_BYTES / 1e9:.0f} GB needed). Delete copies of the system you no longer need "
                "(Updates, Starting from before an update) or app images you no longer use, then try again"
            )


def start(
    image: str,
    version: str,
    data_dir: str,
    port: int,
    prefix: str = PREFIX,
    run: Any = None,
    unpack: str = "",
    user_id: str = "",
    password: str = "",
    older_ok: "bool | release_floor.AdminWord | None" = None,
    bundle: native_bundle.Published | None = None,
) -> str:
    """Makes the new version ready, then hands the switch to a helper that outlives the restart.
    Returns the new version's folder. Raises UpdateFailed when it could not be made ready.
    Through the host door where it runs (ADR 0006): the door checks the image's signature itself
    (image_signature.install_allowed) and uses its own data folder and port. A version older than
    the running one only with an administrator's password, which the door checks (OS10-DOOR-7).
    `bundle` is the release's native bundle, which the door found and checked in place of the image
    (ADR 0027); the door's operation takes no such argument, so only the door itself gives one."""
    if run is None and prefix == PREFIX:

        def here(image: str, version: str, user_id: str, password: str) -> str:
            ok = release_floor.AdminWord(user_id, password) if older_ok is None else older_ok
            return _start_here(image, version, data_dir, port, unpack=unpack, older_ok=ok, bundle=bundle)

        return _door("update.start", here, image=image, version=version, user_id=user_id, password=password)
    return _start_here(
        image,
        version,
        data_dir,
        port,
        prefix,
        run,
        unpack,
        older_ok=True if older_ok is None else older_ok,
        bundle=bundle,
    )


def _start_here(
    image: str,
    version: str,
    data_dir: str,
    port: int,
    prefix: str = PREFIX,
    run: Any = None,
    unpack: str = "",
    older_ok: "bool | release_floor.AdminWord" = True,
    bundle: native_bundle.Published | None = None,
) -> str:
    run = run or _run
    with _update_lock(prefix) as lock:  # UpdateBusy or no data key: before anything is made or recorded
        _one_at_a_time(run)
        data_key_first(data_dir)
        try:
            rel = _ready_and_handed(image, version, data_dir, port, prefix, run, unpack, older_ok, bundle)
        except UpdateFailed as e:
            # recorded too: whoever asked may no longer wait for the answer (the door's timed out)
            # and watches update_result.json instead
            _record(data_dir, "not_applied", str(e), to_image=image)
            raise
        _hand_over(lock)
    return rel


def _ready_and_handed(
    image: str,
    version: str,
    data_dir: str,
    port: int,
    prefix: str,
    run: Any,
    unpack: str,
    older_ok: "bool | release_floor.AdminWord" = True,
    bundle: native_bundle.Published | None = None,
) -> str:
    _room_for_an_update(prefix)
    if bundle is None:
        rel = prepare(unpack or image, version, prefix, run, older_ok=older_ok)
    else:
        rel = _ready_from_bundle(bundle, image, version, prefix, run, older_ok)
    python = os.path.join(os.path.realpath(os.path.join(prefix, "current")), "venv", "bin", "python")
    unit = f"kiboto-update-{int(time.time())}"
    code, said = run(
        [
            "systemd-run",
            "--unit",
            unit,
            "--collect",
            "--quiet",
            f"--working-directory={os.path.realpath(os.path.join(prefix, 'current'))}",
            f"--setenv=DATA_DIR={data_dir}",
            python,
            "-m",
            "backend.services.native_update",
            "apply",
            rel,
            data_dir,
            str(port),
            image,
        ],
        timeout=30,
    )
    if code != 0:
        remove_whole(rel, prefix)
        raise UpdateFailed(f"the update could not be handed over: {said}")
    return rel


def _ready_from_bundle(
    bundle: native_bundle.Published,
    image: str,
    version: str,
    prefix: str,
    run: Any,
    older_ok: "bool | release_floor.AdminWord",
) -> str:
    """The new version made ready from the release's native bundle: downloaded into root's own
    folder, checked against the release's signed checksum, unpacked, and the download removed."""
    try:
        fetched = native_bundle.fetch(bundle, os.path.join(prefix, native_bundle.DOWNLOADS))
    except native_bundle.Refused as e:
        raise UpdateFailed(str(e)) from None
    try:
        return prepare(image, version, prefix, run, older_ok=older_ok, bundle=fetched)
    finally:
        native_bundle.forget(fetched.path)


def _stop_as_an_error(signum: int, _frame: Any) -> None:
    """The helper told to stop (`systemctl stop` of its unit, its terminal gone): an exception, so
    _stopped_for puts the version before back and starts Kiboto. A second signal is ignored, so the
    way back itself is not cut short."""
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, signal.SIG_IGN)
    raise SystemExit(128 + signum)


def _stops_bring_kiboto_back() -> None:
    """The helper only: without this a SIGTERM ended it where it stood, with Kiboto stopped until
    the door's next look (watch_unfinished_updates). SIGKILL cannot be caught; the door's look
    handles that."""
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, _stop_as_an_error)


def main(argv: list[str]) -> int:
    if argv[1:2] in (["apply"], ["back"], ["finish"]):
        _stops_bring_kiboto_back()
    if len(argv) >= 5 and argv[1] == "apply":
        time.sleep(2.5)  # the answer to the person's click goes out first
        result = apply(argv[2], argv[3], int(argv[4]), argv[5] if len(argv) > 5 else "")
        print(result)
        return 0 if result == "updated" else 1
    if len(argv) == 5 and argv[1] == "back":
        time.sleep(2.5)
        result = back(argv[2], argv[3], int(argv[4]))
        print(result)
        return 0 if result == "reverted" else 1
    if len(argv) == 3 and argv[1] == "back-latest":  # `kiboto revert` at the console, as root (A5)
        return back_latest(argv[2])
    if len(argv) == 4 and argv[1] == "back-shown":  # `kiboto revert --shown=...`, Help and repair's
        return back_shown(argv[2], argv[3])
    if argv[1:] == ["finish"]:  # started by the door after a power cut in the middle of a switch
        result = finish()
        print(result or "nothing to finish")
        return 0 if result in ("", "updated", "reverted") else 1
    print("usage: python -m backend.services.native_update apply <release> <data dir> <port> [image]")
    return 2


def _newest_way_back(data_dir: str, prefix: str) -> dict[str, Any] | None:
    """The snapshot the console goes back to, from one reading of the list. The same versions the page
    offers: never the release running now (after a rolled-back update, or a revert, the newest snapshot
    names it, and its data from before would replace today's), and only one still here and whole."""
    from backend.services.data_snapshot import list_snapshots

    return next((s for s in list_snapshots(data_dir) if _whole_way_back(s, prefix)), None)


def _older_all_the_same(rel: str) -> bool:
    """At the console: a version below the release floor only after a typed yes. True for any other."""
    kept = version_of(rel)
    if not release_floor.below_floor(kept):
        return True
    why = f"is older than {release_floor.shown()}" if kept else "does not say which version it is"
    print(
        f"Kiboto {_shown(os.path.basename(rel))} {why}: it may have security faults that were fixed since. "
        "Type yes to go back to it all the same: ",
        end="",
        flush=True,
    )
    return sys.stdin.readline().strip().lower() == "yes"


def back_latest(data_dir: str, prefix: str = PREFIX, run: Any = None) -> int:
    """At the console: back to the version before the last update, with its data, the way the
    page's Revert goes (that goes through the root service, which a broken update may lack)."""
    from backend import config

    snap = _newest_way_back(data_dir, prefix)
    if not snap:
        print("There is no version from before an update to go back to.")
        return 1
    if not _older_all_the_same(_whole_way_back(snap, prefix)):
        print("Nothing was changed.")
        return 1
    try:
        _begin_back(snap, data_dir, int(config.PORT), prefix, run)
    except StillGettingReady as e:
        print(f"{str(e)[:1].upper()}{str(e)[1:]}. `kiboto update-status` says how it ended, if it did.")
        return 1
    except UpdateFailed as e:
        print(f"Going back could not start: {e}")
        return 1
    print(f"Going back to {_shown(_goes_back_to(snap, prefix))}: Kiboto restarts in a moment.")
    return 0


NOT_BEGUN = 3  # back_shown: refused, nothing was changed


def back_shown(data_dir: str, shown: str, prefix: str = PREFIX, run: Any = None) -> int:
    """For Help and repair, which showed the release `shown` and asked an administrator's password: goes
    back the way back_latest does, only if that is the release it goes to. The name never chooses one.
    0: going back has begun. NOT_BEGUN: refused with nothing changed, the reason is the last line printed.
    Any other ending: no answer, it may have begun."""
    from backend import config

    snap = _newest_way_back(data_dir, prefix)
    if not snap or _goes_back_to(snap, prefix) != shown:
        print("the version to go back to is not the one that was shown")
        return NOT_BEGUN
    try:
        _begin_back(snap, data_dir, int(config.PORT), prefix, run)
    except StillGettingReady as e:
        print(e)
        return 1
    except UpdateFailed as e:
        print(e)
        return NOT_BEGUN
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
