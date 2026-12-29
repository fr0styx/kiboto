"""
Shared pytest fixtures.

The backend reads its configuration from environment variables at import
time, so the sandbox (data dir, fake sysfs, browse roots) is created and
exported *before* any `backend` module is imported.
"""

import contextlib
import os
import shutil
import sys
import tempfile
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Every test runs in UTC, whatever the machine's time zone (the test machine is UTC-4; days and
# "a day from now" came out four hours off there). A test about time zones sets its own.
os.environ["TZ"] = "UTC"
if hasattr(time, "tzset"):
    time.tzset()
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# after ROOT is on sys.path: CI runs a bare `pytest`, which does not put the checkout there
from tests.door_helper import door_fake  # noqa: E402, F401  (a fixture: door.call faked within the door's contract, A11-QA-15)

worker_id = os.environ.get("PYTEST_XDIST_WORKER", "")
# one length whether the tests run alone or on a parallel worker (gw0_ … gw99), so a recording
# of sizes that include a path is the same everywhere (CI speed-up, pytest-xdist)
prefix = f"kiboto-tests-{(worker_id or 'gw').ljust(4, '_')}-"
SANDBOX = tempfile.mkdtemp(prefix=prefix)
DATA_DIR = os.path.join(SANDBOX, "data")
POOL_DIR = os.path.join(SANDBOX, "pool")
OUTSIDE_DIR = os.path.join(SANDBOX, "outside")
FAKE_SYS = os.path.join(SANDBOX, "sys")
FAKE_PROC = os.path.join(SANDBOX, "proc")
FAKE_DEV = os.path.join(SANDBOX, "dev")

for d in (DATA_DIR, POOL_DIR, OUTSIDE_DIR, FAKE_SYS, FAKE_PROC, FAKE_DEV):
    os.makedirs(d, exist_ok=True)

os.environ.update(
    {
        "DATA_DIR": DATA_DIR,
        "POOL_PATH": POOL_DIR,
        "BROWSE_ROOTS": POOL_DIR,
        # remotes mount here, not under the real /mnt/remotes (found by the random-order nightly)
        "REMOTES_PATH": os.path.join(SANDBOX, "remotes"),
        "HOST_SYS": FAKE_SYS,
        "HOST_PROC": FAKE_PROC,
        "HOST_DEV": FAKE_DEV,
        "ENABLE_FB": "0",
        "LED_PORT": os.path.join(FAKE_DEV, "ttyACM-missing"),
        "NAS_NAME": "TESTNAS",
        "WEB_PASSWORD": "admin",
        "TESTING": "1",
        "KIBOTO_TEST_MODE": "1",
        "KIBOTO_FAST_HASH": "1",
        # Most tests log in as admin/admin, so the must-change-password gate is
        # off here; tests/test_sec23_password_change.py turns it back on.
        "KIBOTO_ENFORCE_PASSWORD_CHANGE": "0",
        # Never reach a real Ollama during tests: port 9 refuses at once, so
        # embedding calls fail fast and take their fallback path.
        "OLLAMA_HOST": "http://127.0.0.1:9",
    }
)

try:
    import backend.config

    backend.config.DATA_DIR = DATA_DIR
    backend.config.CLIENT_PREFS_FILE = os.path.join(DATA_DIR, "client_preferences.json")
    backend.config.DB_PATH = os.path.join(DATA_DIR, "history.db")
    backend.config.FAN_STATE_FILE = os.path.join(DATA_DIR, "fan_state.json")
    backend.config.LED_STATE_FILE = os.path.join(DATA_DIR, "led_state.json")
    backend.config.SCREEN_STATE_FILE = os.path.join(DATA_DIR, "screen_state.json")
    backend.config.EVENTS_FILE = os.path.join(DATA_DIR, "events.json")
    backend.config.BUTTON_CFG_FILE = os.path.join(DATA_DIR, "button_state.json")
    backend.config.SECURITY_FILE = os.path.join(DATA_DIR, "security.json")
    backend.config.SESSIONS_FILE = os.path.join(DATA_DIR, "sessions.json")
    backend.config.USERS_DB_PATH = os.path.join(DATA_DIR, "users.db")
    backend.config.WALLPAPER_CONFIG_FILE = os.path.join(DATA_DIR, "wallpaper_config.json")
    backend.config.WALLPAPERS_DIR = os.path.join(DATA_DIR, "wallpapers")

    from backend.users_db import init_users_db

    init_users_db(backend.config.USERS_DB_PATH)
except Exception:
    pass


# --- ARC-13: each test starts from the same data folder --------------------------------------
# Several tests patch os.stat, os.listdir or os.path.realpath to prove that code never touches
# a disk, and their patches may still be in place when this clean-up runs. It therefore calls
# the posix module directly, which those patches do not reach.
import posix  # noqa: E402
import stat as _stat  # noqa: E402

_DB_SUFFIXES = (".db", ".db-wal", ".db-shm", ".db-journal", ".sqlite", ".sqlite-wal", ".sqlite-shm")
_RESTORE_MAX_BYTES = 256 * 1024


def _lstat(path):
    try:
        return posix.lstat(path)
    except OSError:
        return None


def _read(path):
    fd = posix.open(path, posix.O_RDONLY)
    try:
        chunks = []
        while chunk := posix.read(fd, 65536):
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        posix.close(fd)


def _write(path, data):
    fd = posix.open(path, posix.O_WRONLY | posix.O_CREAT | posix.O_TRUNC, 0o600)
    try:
        posix.write(fd, data)
    finally:
        posix.close(fd)


def _remove(path):
    st = _lstat(path)
    if st is None:
        return
    if _stat.S_ISDIR(st.st_mode):
        for name in posix.listdir(path):
            _remove(path + "/" + name)
        posix.rmdir(path)
    else:
        posix.unlink(path)


def _data_snapshot():
    files = {}
    try:
        names = posix.listdir(DATA_DIR)
    except OSError:
        return files
    for name in names:
        path = DATA_DIR + "/" + name
        st = _lstat(path)
        if name.endswith(_DB_SUFFIXES) or st is None or not _stat.S_ISREG(st.st_mode):
            files[name] = None  # databases keep open connections; folders are left as they are
        elif st.st_size <= _RESTORE_MAX_BYTES:
            try:
                files[name] = _read(path)
            except OSError:
                files[name] = None
        else:
            files[name] = None
    return files


@pytest.fixture(scope="module", autouse=True)
def _e2e_admin_chose_password(request):
    """Browser tests: the fresh test server's admin has set its password before the module runs, so the
    own-password dialog never covers a test (tests/e2e_admin.py)."""
    if request.module.__name__.rsplit(".", 1)[-1].startswith("test_e2e_"):
        from tests.e2e_admin import admin_chooses_same_password

        admin_chooses_same_password()
    yield


@pytest.fixture(autouse=True)
def _fresh_data_folder():
    """Files a test adds to the data folder are removed after it, and small settings files it
    changed or removed are put back, so no test depends on what an earlier one left behind
    (ARC-13). Databases are left alone (their connections stay open across tests)."""
    before = _data_snapshot()
    yield
    try:
        names = posix.listdir(DATA_DIR)
    except OSError:
        names = []
    for name in names:
        if name.endswith(_DB_SUFFIXES):
            continue
        path = DATA_DIR + "/" + name
        try:
            if name not in before:
                _remove(path)
            elif before[name] is not None and _read(path) != before[name]:
                _write(path, before[name])
        except OSError:
            pass
    for name, old in before.items():
        if old is not None and name not in names:
            try:
                _write(DATA_DIR + "/" + name, old)
            except OSError:
                pass
    try:
        from backend import fsutil

        fsutil.clear_json_cache()
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _no_system_disk_lookup(monkeypatch):
    """The drives and filesystems this machine runs from (pool_live) are never read in a test: a
    test that needs them says what they are (rule 18)."""
    from backend.hardware.pal import pool_live

    monkeypatch.setattr(pool_live, "system_devices", lambda run: set())
    monkeypatch.setattr(pool_live, "system_uuids", lambda run: set())
    monkeypatch.setattr(pool_live, "live_members", lambda run: (set(), set()))
    from backend.services import shared_keys  # nor this machine's fstab and mounts for the keys' place

    real_missing = shared_keys.mount_missing
    monkeypatch.setattr(
        shared_keys,
        "mount_missing",
        lambda fstab_text=None, mounts_text=None: real_missing(fstab_text or "", mounts_text or ""),
    )
    from backend.hardware.pal import pool_erase  # nor the programs running on it

    monkeypatch.setattr(pool_erase, "PROC", os.path.join(ROOT, "no-such-proc"))


@pytest.fixture(autouse=True)
def _the_installer_reads_no_real_disk(monkeypatch):
    """Kiboto's own installer reads every disk of the machine, in a thread of its own (os_installer/program.py):
    a test gives it the disks it needs."""
    program = sys.modules.get("backend.os_installer.program")
    if program is not None:
        monkeypatch.setitem(program.Core.__init__.__kwdefaults__, "look", lambda _stick: [])


@pytest.fixture(autouse=True)
def _no_restore_note(monkeypatch):
    """Why an earlier test's restore could not keep the sign-ins is never told in this one's result."""
    from backend.services import data_snapshot

    monkeypatch.setattr(data_snapshot, "SIGN_INS_SAID", [])


@pytest.fixture(autouse=True)
def _restore_permit(monkeypatch):
    """The root service's permit for a restore to replace its copies of the administrators
    (restore_permit) is never the machine's /etc: each test starts with none."""
    from backend.services import restore_permit

    path = os.path.join(SANDBOX, f"restore-permit-{os.getpid()}-{time.monotonic_ns()}.json")
    monkeypatch.setattr(restore_permit, "PATH", path)
    yield
    with contextlib.suppress(OSError):
        posix.unlink(path)


@pytest.fixture(autouse=True)
def _second_steps_copy(monkeypatch):
    """The root service's copy of the second sign-in steps (admin_second_steps) is never the
    machine's /etc: each test starts with an empty one that was filled already (nobody has a step
    there), in a folder of its own that goes afterwards."""
    from backend.services import admin_second_steps

    folder = tempfile.mkdtemp(prefix="second-steps-", dir=SANDBOX)
    with open(os.path.join(folder, "seeded"), "w", encoding="utf-8") as f:
        f.write("0\n")
    monkeypatch.setattr(admin_second_steps, "PATH", os.path.join(folder, "second-steps.json"))
    monkeypatch.setattr(admin_second_steps, "SEEDED", os.path.join(folder, "seeded"))
    yield
    # through posix itself: a test may still have os.open or os.unlink stubbed here; a folder left
    # in the sandbox is harmless
    with contextlib.suppress(OSError):
        _remove(folder)


@pytest.fixture(autouse=True)
def _fresh_damaged_files():
    """The pools' last checks kept with the alerts and the damaged-files marks (mkt-b): each test
    starts with none, so a check or a mark of one test never shows in another's list."""
    from backend import config
    from backend.services import pool_alerts

    pool_alerts._cache.pop("checked", None)
    with contextlib.suppress(OSError):
        os.unlink(os.path.join(config.DATA_DIR, "damaged_files.json"))
    yield


@pytest.fixture(autouse=True)
def _no_real_federation_listener(monkeypatch):
    """Friends' Kiboto's listener (services/peer_listener.py) never binds port 8095 or starts its
    server thread in a test: turning the switch on says it started. tests/test_fed1_peer_link.py
    puts the real one back where it means to."""
    from backend.services import fed_headscale, fed_pairing, fed_tunnel, fleet, peer_link, peer_listener

    monkeypatch.setattr(peer_listener, "start", lambda port=8095: True)
    # The process-wide stores start empty in each test: sending numbers set aside (peer_link._next,
    # peer_link._reserved), the tailnet answers cached (peer_listener._mesh), the listener's
    # server (peer_listener._running) and when a link was last offered (fleet._link_tried). The
    # registered tables (peer_link.ID_SOURCE, peer_link.OPS) are copies a test may change.
    monkeypatch.setattr(peer_link, "_next", {})
    monkeypatch.setattr(peer_link, "_reserved", {})
    monkeypatch.setattr(peer_link, "ID_SOURCE", list(peer_link.ID_SOURCE))
    monkeypatch.setattr(peer_link, "OPS", dict(peer_link.OPS))
    monkeypatch.setattr(peer_listener, "_mesh", {})
    monkeypatch.setattr(peer_listener, "_running", {})
    monkeypatch.setattr(fleet, "_link_tried", {})
    # pairing friends' boxes (F2): the transports and the hooks run on unpairing are copies too
    monkeypatch.setattr(fed_pairing, "TRANSPORTS", dict(fed_pairing.TRANSPORTS))
    monkeypatch.setattr(fed_pairing, "ON_UNPAIR", list(fed_pairing.ON_UNPAIR))
    # friends on another network (F3, imported above so their own registrations are in the tables):
    # the hosts, posters, invite hooks and senders are copies; the fresh tags and tunnel addresses empty
    monkeypatch.setattr(fed_pairing, "HOSTS", dict(fed_pairing.HOSTS))
    monkeypatch.setattr(fed_pairing, "POSTERS", dict(fed_pairing.POSTERS))
    monkeypatch.setattr(fed_pairing, "ON_INVITE_GONE", list(fed_pairing.ON_INVITE_GONE))
    monkeypatch.setattr(fed_pairing, "CAN_HOST", list(fed_pairing.CAN_HOST))
    monkeypatch.setattr(peer_link, "SENDERS", dict(peer_link.SENDERS))
    monkeypatch.setattr(fed_headscale, "_fresh", {})
    monkeypatch.setattr(fed_tunnel, "_addresses", {"at": 0.0, "ips": frozenset()})
    # friends' backups (F4): the refusals the listener's proxy logged and the tunnel addresses it keeps
    from backend.services import fed_backup_proxy

    monkeypatch.setattr(fed_backup_proxy, "_logged", {})
    monkeypatch.setattr(fed_backup_proxy, "_tunnels", {"at": -1e9, "by": {}})
    # friends' folders kept in step (F7): the change hooks are a copy, the stopped syncs and runs empty,
    # and no run starts in a real thread
    from backend.services import fed_folders_in, fed_folders_sync

    monkeypatch.setattr(fed_folders_in, "CHANGED", list(fed_folders_in.CHANGED))
    monkeypatch.setattr(fed_folders_in, "_halted", set())
    monkeypatch.setattr(fed_folders_sync, "_running", set())
    monkeypatch.setattr(fed_folders_sync, "_spawn", lambda target, name, *args: None)
    yield


@pytest.fixture(autouse=True)
def _fresh_health_check():
    """/api/health caches its database check (PERF-30): each test starts without a cached answer."""
    from backend.api import system

    system._DB_CHECK.update(state="", at=0.0)
    yield


@pytest.fixture(autouse=True)
def _no_typing_under_way(monkeypatch):
    """Typing into a machine under way (vm_keys): each test starts with none, so one left by a test
    never refuses another's typing."""
    from backend.services import vm_keys

    monkeypatch.setattr(vm_keys, "_UNDER_WAY", {})


@pytest.fixture(autouse=True)
def _no_editor_rooms(monkeypatch):
    """Editing together (editor_rooms): each test starts with no open rooms, so a room one test left open
    never takes in another test's people."""
    from backend.services import editor_rooms

    monkeypatch.setattr(editor_rooms, "ROOMS", {})


@pytest.fixture(autouse=True)
def _own_encrypted_places(monkeypatch, tmp_path):
    """The register of shared folders encrypted as a whole is each test's own: one registered in one
    test never hides another test's files from its indexers."""
    from backend import encrypted_places

    monkeypatch.setattr(encrypted_places, "PLACES_FILE", str(tmp_path / "encrypted_places.json"))


@pytest.fixture(autouse=True)
def _own_encrypted_zfs_shares(monkeypatch, tmp_path):
    """Each test has its own record of shared folders encrypted on ZFS, and its own count of wrong
    passwords for them (fzfs-1)."""
    from backend.services import folder_zfs_shares, folder_zfs_state

    monkeypatch.setattr(folder_zfs_state, "RECORD_FILE", str(tmp_path / "encrypted_shares_zfs.json"))
    monkeypatch.setattr(folder_zfs_shares, "_wrong", {})


@pytest.fixture(autouse=True)
def _own_sealed_folder_keys(monkeypatch, tmp_path):
    """Folder keys sealed to the TPM (fconv-1) are each test's own, never the machine's; a shared
    folder's conversion record and its in-memory hold too."""
    from backend.services import folder_convert_state, folder_seal

    monkeypatch.setattr(folder_seal, "KEY_DIR", str(tmp_path / "sealed-folder-keys"))
    monkeypatch.setattr(folder_convert_state, "RECORD_FILE", str(tmp_path / "folder_conversions.json"))
    monkeypatch.setattr(folder_convert_state, "_held", set())


@pytest.fixture(autouse=True)
def _no_boxes_power_threads(monkeypatch):
    """Several boxes, M5: a restart or shut down asked from another box runs in a thread a few seconds
    later (boxes_power.later), and Update all boxes runs in one (boxes_update_all.start): tests start
    none, unless they put a Thread back themselves."""
    import types

    from backend.services import boxes_power, boxes_update_all

    idle = types.SimpleNamespace(Thread=lambda *a, **k: types.SimpleNamespace(start=lambda: None))
    monkeypatch.setattr(boxes_power, "threading", idle)
    monkeypatch.setattr(boxes_update_all, "threading", types.SimpleNamespace(Thread=idle.Thread))


@pytest.fixture(autouse=True)
def _no_friend_album_add_threads(monkeypatch):
    """Adding photos to a friend's album (fed-9) sends them in a thread: tests start none, unless they
    put fed_albums_in._spawn back themselves."""
    from backend.services import fed_albums_in

    monkeypatch.setattr(fed_albums_in, "_spawn", lambda *_a: None)
    monkeypatch.setattr(fed_albums_in, "wanted", set())  # boxes that said an album changed

    from backend.services import fed_albums_add

    monkeypatch.setattr(fed_albums_add, "_uploads", {})  # photos whose pieces are still coming


@pytest.fixture(autouse=True)
def _no_folder_encrypt_threads(monkeypatch):
    """Encrypting a shared folder by copying (fconv-1) runs its steps in a thread that copies real
    folders: tests start none, unless they put folder_convert._spawn_thread back themselves."""
    from backend.services import folder_convert

    monkeypatch.setattr(folder_convert, "_spawn", lambda _run, _work: None)
    monkeypatch.setattr(folder_convert, "_runs", {})


@pytest.fixture(autouse=True)
def _no_app_names_kept(monkeypatch, tmp_path):
    """The apps' own names (mkt-q): their file, the table, the home ranges and the gates are each
    test's own, so a name turned on in one test never sends another test's requests to a gate."""
    from backend.services import app_names, app_names_store

    monkeypatch.setattr(app_names_store, "STATE_FILE", str(tmp_path / "app_names.json"))
    monkeypatch.setattr(app_names, "_table", [0.0, {}])
    monkeypatch.setattr(app_names, "_home", [0.0, ()])
    monkeypatch.setattr(app_names, "_gates", {})


@pytest.fixture(autouse=True)
def _no_real_dpkg_lock(monkeypatch, tmp_path):
    """dpkg's lock on the machine running the tests is never opened: on the NAS test image it is
    there and not openable by the test user, on the Mac it is missing (rule 2)."""
    from backend.services import package_work

    monkeypatch.setattr(package_work, "DPKG_FRONTEND", str(tmp_path / "no-dpkg-lock"))


@pytest.fixture(autouse=True)
def _no_wait_for_the_name_service(monkeypatch):
    """No name service runs here, so no test waits for it to say which names it answers to."""
    from backend.services import nas_name

    monkeypatch.setattr(nas_name, "SETTLE_SECS", 0)


@pytest.fixture(autouse=True)
def _no_real_windows_listing(request, monkeypatch):
    """mdns_responder starts the listing for Windows on a thread: no test puts this machine on the network."""
    from types import SimpleNamespace

    from backend.services import mdns_responder

    if not request.node.get_closest_marker("real_windows_listing"):
        monkeypatch.setattr(mdns_responder, "windows_answerer", lambda: SimpleNamespace(start=lambda *_a: None))


@pytest.fixture(autouse=True)
def _no_real_machine_accounts_record(monkeypatch, tmp_path):
    """The root service's record of the machine accounts Kiboto made is never this machine's /etc."""
    from backend.services import machine_accounts

    monkeypatch.setattr(machine_accounts, "PATH", str(tmp_path / "machine-accounts.json"))
    monkeypatch.setattr(machine_accounts, "ADOPTED", str(tmp_path / "machine-accounts.adopted"))
    from backend.services import samba_host

    monkeypatch.setattr(samba_host, "_TOLD", set())  # what was said once per run


@pytest.fixture(autouse=True)
def _plenty_of_free_space(monkeypatch):
    """The system disk's free space, which an update and a copy of the system check first, is never
    the free space of the machine running the tests (a small /tmp failed them): plenty, unless a
    test about that check sets its own (boot_environments.free_bytes)."""
    from backend.services import boot_environments

    monkeypatch.setattr(boot_environments, "free_bytes", lambda place, **_kw: 1 << 50)


@pytest.fixture(autouse=True)
def _web_off():
    """A chat turn sets "web allowed" for its context; each test starts with it off (ARC-13)."""
    from backend.services.chat_web_tools import _WEB_ALLOWED

    token = _WEB_ALLOWED.set(False)
    yield
    _WEB_ALLOWED.reset(token)


@pytest.fixture(autouse=True)
def _no_rights_followers(monkeypatch):
    """Services that follow a change to people's rights (rights_watch, mkt-r) start unregistered."""
    from backend.services import rights_watch

    monkeypatch.setattr(rights_watch, "_HOOKS", [])
    monkeypatch.setattr(rights_watch, "_timer", {"t": None})


@pytest.fixture(autouse=True)
def _fresh_app_widget_addresses():
    """Where Kiboto found each app for its widgets (mkt-o) is kept a few seconds: each test finds it anew."""
    from backend.services import app_widgets

    app_widgets._BASES.clear()
    yield
    app_widgets._BASES.clear()


@pytest.fixture(autouse=True)
def _fresh_hardware_state():
    """Fan hold trackers, thermal fail-safe flags, standby caches, the detected chassis model,
    drive verdicts and risks, the last published stats and the remembered default UPS settings start
    empty (ARC-13; the last five found by the random-order nightly)."""
    from backend.hardware import ups
    from backend.services import rag_standby, stats_collector
    from backend.state import Z_STATE

    stats_collector._alerted.update(cpu="", fans=set())
    stats_collector._forget_cpu_hold()  # how long the CPU has been hot

    Z_STATE.cached_stats = None  # a test's {"name": "x"} isn't what /api/stats answers next
    ups._DEFAULT_CFG_MEMO.update(until=0.0, cfg=None, env=None)

    Z_STATE.fan_state_tracker.clear()
    from backend.services import sftp_engine

    sftp_engine._SAID.clear()  # an SFTP account's missing folder is said once per process
    Z_STATE.critical_temp_active = False
    Z_STATE.pending_ingest = None  # a card insert one test announced is not the next test's
    from backend.services import copy_engine

    copy_engine._EJECTED_SLOTS.clear()  # a slot one test ejected skipped the next test's card (random order)
    from backend.hardware.pal import pool_rules

    pool_rules._MADE_FOR_TAKE_IN.clear()  # a folder one test's door made is not the next test's
    from backend.services import drive_replace_guide

    drive_replace_guide._PROBE_FAILED.clear()  # a new drive's failed probe is not the next test's (A11-QA-24)
    from backend.hardware import docker_condition

    docker_condition._REFUSED.clear()  # a start one test refused is not why the next test's app stopped
    from backend.services import scheduler

    scheduler._CALENDAR_LINKS["at"] = 0.0  # one test's look at the calendar links does not hold off the next's
    Z_STATE.critical_alert_at = 0.0
    Z_STATE.thermal_watchdog_engaged = False
    Z_STATE.cached_smart_data.clear()
    from backend.hardware import disks

    disks._UNREACHABLE.clear()  # a drive one test's smartctl couldn't open is "couldn't read" on every page
    disks._DETAIL_CACHE.clear()  # nor is one test's reading (or its error) the next test's (A11-QA-14)
    Z_STATE.cached_chassis_model = None
    Z_STATE.chassis_generic_at = 0.0
    Z_STATE.drive_verdicts.clear()
    # a drive's predicted-failure risk one test's SMART poll left ("high" for sda) turned the next
    # test's stale reading into "warn" (random-order nightly, three nights)
    Z_STATE.smart.disk_risk.clear()
    rag_standby._SMARTCTL_STANDBY_CACHE.clear()
    rag_standby._UNRAID_INI_CACHE.update({"ts": 0.0, "disks": {}, "shares": {}})


@pytest.fixture(autouse=True)
def _fresh_job_pauses():
    """A pause one test set on the thumbnail pass or the face reading does not hold the next test's
    (jobscv-b)."""
    yield
    from backend.services import photo_faces, thumb_prefetch

    photo_faces.HELD.clear()
    thumb_prefetch.HELD.clear()


@pytest.fixture(autouse=True)
def _fresh_kept_views(monkeypatch):
    """No view one test kept is served in the next (A11-PERF): a person's Photos library
    (photo_library._SNAPSHOTS), a folder's parsed timeline scan (photo_timeline._PARSED), the Videos
    catalogue (video_catalog._cache), the photos' look-alike hashes (photo_index._HASHES), the
    access rules thumbnails are checked with (rag_engine_search._THUMB_CHECKERS). Face reading never
    waits for this machine to be idle (photo_faces._idle reads its load and heat): a test of that
    wait gives its own."""
    from array import array
    from collections import OrderedDict

    from backend.services import (
        photo_faces,
        photo_index,
        photo_library,
        photo_timeline,
        rag_engine_search,
        video_catalog,
    )

    monkeypatch.setattr(photo_library, "_SNAPSHOTS", OrderedDict())
    monkeypatch.setattr(photo_index, "_HASHES", {"stamp": None, "path": "", "ids": array("q"), "hashes": array("Q")})
    monkeypatch.setattr(rag_engine_search, "_THUMB_CHECKERS", OrderedDict())
    monkeypatch.setattr(photo_timeline, "_PARSED", OrderedDict())
    monkeypatch.setattr(video_catalog, "_cache", {"key": None, "entries": [], "by_path": {}, "stamp": None})
    monkeypatch.setattr(photo_faces, "_idle", lambda: True)


@pytest.fixture(autouse=True)
def _vm_copies_inline(monkeypatch):
    """A copy out of a machine (vm_copy_out) runs inside the test, never on a thread that outlives it,
    and no machine stays marked as being copied from (vm_copy_out._BUSY)."""
    from backend.services import vm_copy_out

    monkeypatch.setattr(vm_copy_out, "_spawn", lambda work, name: work())
    monkeypatch.setattr(vm_copy_out, "_BUSY", set())


@pytest.fixture(autouse=True)
def _fresh_cast_reservations(monkeypatch):
    """No device stays reserved for a film one test was sending (cast_session._starting)."""
    from backend.services import cast_session

    monkeypatch.setattr(cast_session, "_starting", set())


@pytest.fixture(autouse=True)
def _fresh_slideshows(monkeypatch):
    """No photo slideshow outlives its test (cast_slides._shows), and none runs a thread of its own:
    a test that wants the show's loop calls cast_slides.run itself."""
    from backend.services import cast_slides

    monkeypatch.setattr(cast_slides, "_shows", {})
    monkeypatch.setattr(cast_slides, "_start_thread", lambda s: None)


@pytest.fixture(autouse=True)
def _no_light_machine_making(monkeypatch):
    """No test starts lxc_machines' background make for real (it downloads images and calls the
    door); tests that want it run it in place."""
    from backend.services import lxc_machines

    monkeypatch.setattr(lxc_machines, "_spawn", lambda target: None)


@pytest.fixture(autouse=True)
def _fresh_light_machine_checks(monkeypatch):
    """lxc_probe keeps its checks for the process: each test reads them anew."""
    from backend.services import lxc_probe

    monkeypatch.setattr(lxc_probe, "_kept", {})


@pytest.fixture(autouse=True)
def _no_container_bridges(monkeypatch):
    """No test reads this machine's container bridges or tunnel containers for the per-address
    counters (bridge_peers._cache): a CI runner's Docker bridges held addresses tests lock out.
    Tests that need a bridge give their own."""
    from backend import bridge_peers

    monkeypatch.setattr(bridge_peers, "_cache", {"at": float("inf"), "nets": (), "tunnels": frozenset()})


@pytest.fixture(autouse=True)
def _fresh_sign_in_forgetting(monkeypatch):
    """No lockout hook a started app registered (login_lockout._LOCK_HOOKS), and no restart of SFTP
    and WebDAV one test asked for still waiting (file_sign_ins._waiting)."""
    from backend.services import file_sign_ins, login_lockout

    monkeypatch.setattr(login_lockout, "_LOCK_HOOKS", [])
    monkeypatch.setattr(file_sign_ins, "_waiting", None)


@pytest.fixture(autouse=True)
def _fresh_share_link_tries(monkeypatch):
    """No share link stays locked by the wrong passwords one test sent (share_links._LINK_PWD_TRIES),
    and no download one test started goes on in the next (share_links._DOWNLOADS)."""
    from backend.api.files import share_links

    monkeypatch.setattr(share_links, "_LINK_PWD_TRIES", {})
    monkeypatch.setattr(share_links, "_DOWNLOADS", {})


@pytest.fixture(autouse=True)
def _fresh_app_restores(monkeypatch):
    """No app stays "being restored" after the test that restored it (app_restore_one._BUSY)."""
    from backend.services import app_restore_one

    monkeypatch.setattr(app_restore_one, "_BUSY", set())


@pytest.fixture(autouse=True)
def _fresh_terminal_permits(monkeypatch):
    """No terminal permit one test was given is still there for the next (terminal_gate._permits)."""
    from backend.services import terminal_gate

    monkeypatch.setattr(terminal_gate, "_permits", {})


@pytest.fixture(autouse=True)
def _fresh_private_passes(monkeypatch):
    """No private folder an administrator opened in one test is still open in the next (private_pass)."""
    from backend.services import private_pass

    monkeypatch.setattr(private_pass, "_passes", {})


@pytest.fixture(autouse=True)
def _fresh_activity_unlocks(monkeypatch):
    """No household list a reader opened with their password in one test is still open in the next."""
    from backend.services import activity_unlock

    monkeypatch.setattr(activity_unlock, "_passes", {})


@pytest.fixture(autouse=True)
def _fresh_light_terminals(monkeypatch, tmp_path):
    """No light machine terminal or remembered password of one test is still there for the next (lxc_terminal,
    light_pass)."""
    from backend.services import light_pass, lxc_screen, lxc_terminal

    monkeypatch.setattr(lxc_terminal, "_sessions", {})
    monkeypatch.setattr(lxc_screen, "_tickets", {})
    monkeypatch.setattr(light_pass, "_passes", {})
    monkeypatch.setattr(light_pass, "PATH", str(tmp_path / "light_terminal.json"))


@pytest.fixture(autouse=True)
def _no_real_light_desktop(monkeypatch):
    """lxc_desktop runs Add/Remove a desktop in a background thread: in tests a step never reaches a real light
    machine (a test that wants the steps replaces _step and threading.Thread itself)."""
    from backend.services import lxc_desktop

    def refuse(name, step, user, secret):
        raise RuntimeError("tests never change a real light machine")

    monkeypatch.setattr(lxc_desktop, "_step", refuse)


@pytest.fixture(autouse=True)
def _fresh_app_image_cleanup(monkeypatch, tmp_path):
    """No scheduled cleanup of unused images one test ran counts as today's in the next (scheduler._APP_IMAGES),
    and no App Center choice one test saved is the next one's (app_center_prefs.PREFS_FILE)."""
    from backend.services import app_center_prefs, scheduler

    monkeypatch.setattr(scheduler, "_APP_IMAGES", {"at": 0.0})
    monkeypatch.setattr(app_center_prefs, "PREFS_FILE", str(tmp_path / "app_center_prefs.json"))


@pytest.fixture(autouse=True)
def _fresh_video_prepares(monkeypatch):
    """No background conversion one test queued counts against the cap in the next (video_compat, FM-17)."""
    from backend.services import video_compat

    monkeypatch.setattr(video_compat, "_preparing", {})


@pytest.fixture(autouse=True)
def _fresh_vm_restarts_and_graphs(monkeypatch):
    """No clean restart one test began waits in the next (vm_store.RESTARTING, vm_restart._TASKS),
    and no machine's kept readings (vm_stats._HISTORY, its ranges and their file) carry over, nor
    who had a screen open (vm_viewers._OPEN). No look after a machine stops reads a test's disk
    file with qemu-img (vm_qemu.AFTER_STOP): a test that wants one adds it."""
    from backend import vm_makers
    from backend.services import vm_qemu, vm_restart, vm_stats, vm_store, vm_viewers

    monkeypatch.setattr(vm_makers, "_CACHE", {"at": float("-inf"), "adults": False})
    monkeypatch.setattr(vm_store, "RESTARTING", {})
    monkeypatch.setattr(vm_restart, "_TASKS", {})
    monkeypatch.setattr(vm_stats, "_HISTORY", {})
    monkeypatch.setattr(vm_stats, "_USAGE", {})
    monkeypatch.setattr(vm_viewers, "_OPEN", {})
    monkeypatch.setattr(vm_qemu, "AFTER_STOP", [])
    monkeypatch.setattr(vm_stats, "_USAGE_STATE", {"loaded": 0.0, "saved_at": 0.0, "sampled_at": float("-inf")})
    # no test reads or writes the real file: one that keeps ranges sets its own path
    monkeypatch.setattr(vm_stats, "USAGE_FILE", os.path.join(os.sep, "nonexistent-kiboto-test", "vm_usage.json"))


@pytest.fixture(autouse=True)
def _fresh_intro_pass(monkeypatch):
    """When one test's intro pass ran does not hold back the next test's (video_intros._LAST), and no
    test starts the real fpcalc: a test that reads fingerprints puts its own fake runner there. It is
    always night for the pass (video_intros.at_night reads this machine's clock and zone): a test of
    the night hours calls the real one, kept as video_intros.real_at_night."""
    from backend.services import video_intros

    monkeypatch.setattr(video_intros, "_LAST", {"at": 0.0})
    monkeypatch.setattr(video_intros, "real_at_night", video_intros.at_night, raising=False)
    monkeypatch.setattr(video_intros, "at_night", lambda now: True)
    monkeypatch.setattr(video_intros, "RUNNER", lambda path, **_kw: None)


@pytest.fixture(autouse=True)
def _no_libraw(monkeypatch):
    """No test starts LibRaw's dcraw_emu, even where the test image has it: developing fails as if
    LibRaw could not read the file. A test of developing puts its own fake runner there."""
    from backend.services import raw_develop

    monkeypatch.setattr(raw_develop, "RUNNER", lambda cmd, work: 2)


@pytest.fixture(autouse=True)
def _fresh_offline_copies(monkeypatch):
    """No copy-to-watch-offline job of one test waits in the next (video_offline), nor in the Jobs
    centre, and no test starts its real worker: tests run the queue with run_next()."""
    from backend.services import video_offline
    from backend.services.jobs import job_manager

    jobs: dict = {}
    monkeypatch.setattr(video_offline, "_jobs", jobs)
    monkeypatch.setattr(video_offline, "_worker", {"thread": None})
    monkeypatch.setattr(video_offline, "_ensure_worker", lambda: None)
    yield
    for job in list(jobs.values()):
        job_manager.finish(job["id"], "cancelled")


@pytest.fixture(autouse=True)
def _fresh_docker_proxy_grants(monkeypatch):
    """No container one test created through the Docker proxy is known to the next (_GRANTED)."""
    from backend import docker_proxy

    monkeypatch.setattr(docker_proxy, "_GRANTED", {})


@pytest.fixture(autouse=True)
def _no_host_storage_tools(request, monkeypatch):
    """Tests see the same storage tools everywhere: none. The Docker test image has no btrfs, ZFS
    or mdadm while GitHub's runner has some, and results must not depend on the machine.
    Tests marked @pytest.mark.real_storage_tools ask shutil.which themselves."""
    from backend.hardware.pal import base

    monkeypatch.setattr(base, "_ZFS_PROBLEM", {})  # the once-per-start ZFS check starts fresh
    if request.node.get_closest_marker("real_storage_tools"):
        return
    monkeypatch.setattr(base, "storage_tools", lambda: {"btrfs": False, "zfs": False, "zpool": False, "mdadm": False})


@pytest.fixture(autouse=True)
def _never_the_real_machine(monkeypatch):
    """No test reaches the machine it runs on: not its host door (a test machine that runs Kiboto
    has one, and a test once asked it to power the machine off), and no command that switches the
    machine off or restarts it; a test that tries fails. Fakes made in the temporary folder still run.
    Tests about the door point door.SOCK at a socket of their own; tests about Docker give their own answers."""
    import subprocess

    from backend import door
    from tests.machine_guard import powers_off

    monkeypatch.setattr(door, "SOCK", os.path.join(ROOT, "no-such-door", "door.sock"))
    monkeypatch.setattr(door, "DOCKER_SOCK", os.path.join(ROOT, "no-such-door", "docker.sock"))
    # nor its Docker: a CI job that runs in a container has the runner's socket, and the container's
    # host name finds that very container, so "Kiboto's own container" was the job itself there
    from backend import config

    monkeypatch.setattr(config, "RAW_DOCKER_SOCK", os.path.join(ROOT, "no-such-door", "raw-docker.sock"))
    # the variable under its old name too, which config still reads for older installs (A11-QA-7): a
    # machine whose env file still sets it must not hand its real Docker to the tests
    from backend import legacy_names

    for name in ("KIBOTO_DOCKER_SOCK",):
        for each in (name, legacy_names.old_env_name(name)):
            if each:
                monkeypatch.delenv(each, raising=False)
    # and every test starts and ends outside the door: host_door.main() sets KIBOTO_IN_DOOR in
    # os.environ itself, and a later test on that worker then acted as the door (4 Dec CI)
    monkeypatch.setenv(door.IN_DOOR, "")
    monkeypatch.delenv(door.IN_DOOR)
    from backend import door_places  # nor the door's own record of the homes, apps and machines places

    monkeypatch.setattr(door_places, "FOLDER", os.path.join(ROOT, "no-such-door-places"))
    monkeypatch.setattr(door_places, "PATH", os.path.join(ROOT, "no-such-door-places", "places.json"))
    from backend.hardware.pal import worm_locks  # nor its record of locked snapshots

    monkeypatch.setattr(worm_locks, "FOLDER", os.path.join(ROOT, "no-such-worm-locks"))
    monkeypatch.setattr(worm_locks, "PATH", os.path.join(ROOT, "no-such-worm-locks", "locks.json"))
    from backend.services import native_update

    monkeypatch.setattr(native_update, "UNIT_DIR", os.path.join(ROOT, "no-such-units"))  # not the machine's systemd
    # nor the test process's own signal handlers (the update helper's entry sets them)
    monkeypatch.setattr(native_update, "_stops_bring_kiboto_back", lambda: None)
    monkeypatch.setattr(
        native_update, "APT_PIN", os.path.join(ROOT, "no-such-apt", "kiboto-debian13.pref")
    )  # nor its apt
    from backend.services import firewall, host_basics

    # nor whether it came from Kiboto's install image (a test machine may have)
    monkeypatch.setattr(firewall, "FROM_IMAGE", os.path.join(ROOT, "no-such-mark", "from-install-image"))
    monkeypatch.setattr(firewall, "HOME_FILE", os.path.join(ROOT, "no-such-mark", "home-networks"))
    from backend.services import web_user

    # nor whether Kiboto runs it (the VM and script users are never made for real)
    monkeypatch.setattr(web_user, "MANAGED", os.path.join(ROOT, "no-such-mark", "managed"))
    monkeypatch.setattr(web_user, "SANDBOX_MARK", os.path.join(ROOT, "no-such-mark", "sandbox-users"))
    monkeypatch.setattr(host_basics, "SSHD_DIR", os.path.join(ROOT, "no-such-sshd"))
    from backend.hardware import cpu

    monkeypatch.setattr(cpu, "read_cpu_limit", lambda: None)  # not the machine's processor: 80 °C everywhere
    from backend.services import vm_virtiofs  # nor its virtiofsd (vfs-1): tests give their own

    monkeypatch.setattr(vm_virtiofs, "PROGRAM_PATHS", (os.path.join(ROOT, "no-such-virtiofsd"),))
    monkeypatch.setattr(vm_virtiofs, "_CHILDREN", {})
    from backend.services import zfs_add

    # nor its ZFS (ADR 0027): its packages and module are never read, and a ZFS pool may be made as on
    # every machine before ZFS was added when first needed (tests about that point these elsewhere)
    monkeypatch.setattr(zfs_add, "DPKG_INFO", os.path.join(ROOT, "no-such-dpkg"))
    monkeypatch.setattr(zfs_add, "MODULE", os.path.join(ROOT, "no-such-module", "zfs"))
    monkeypatch.setattr(zfs_add, "ready", lambda: True)
    start = subprocess.Popen._execute_child  # type: ignore[attr-defined]  # where every command starts

    def _guarded(self, args, *a, **k):
        if powers_off(args):
            raise AssertionError(f"a test tried to switch off or restart this machine: {args!r}")
        return start(self, args, *a, **k)

    monkeypatch.setattr(subprocess.Popen, "_execute_child", _guarded)


@pytest.fixture(autouse=True)
def _in_a_container_everywhere(monkeypatch):
    """Tests see Kiboto in a container on every machine, and never a managed host: the test image is
    a container, CI's runner and a developer's machine are not, and a test machine may carry the
    managed-host mark. The tests about a native or a managed host switch it themselves."""
    from backend import runtime

    monkeypatch.setattr(runtime, "CONTAINER_MARKS", (ROOT,))  # a path that is there on every machine
    monkeypatch.setattr(runtime, "MANAGED_MARK", os.path.join(ROOT, "no-such-mark"))
    # root in the test image, not on CI's runner: the tests about a web process without root say so
    monkeypatch.setattr(runtime, "is_root", lambda: True)


@pytest.fixture(autouse=True)
def _a_trial_record_of_its_own(monkeypatch, tmp_path):
    """Root keeps the record of a network trial in one fixed file of the machine. Where the tests
    run as root (the test image, CI's Debian job) every worker would write that same file, and one
    test's trial would end another's."""
    from backend.hardware.net import managed

    monkeypatch.setattr(managed, "ROOT_STATE", str(tmp_path / "door-state" / "network_trial.json"))


@pytest.fixture(autouse=True)
def _a_syslog_place_of_its_own(monkeypatch, tmp_path):
    """Where the activity's syslog copy got to is a file in the data folder, which the whole run
    shares: one test's place would make another's watcher resend old entries. The watcher's state
    starts fresh too: a poll in one test left the real time it last wrote that file, and the next
    test's writes at a fake time of 1000 then looked too soon (random-order nightly)."""
    from backend.services import activity_watch

    monkeypatch.setattr(activity_watch, "STATE_FILE", str(tmp_path / "activity.json"))
    monkeypatch.setattr(activity_watch, "MARKS_FILE", str(tmp_path / "activity_marks.json"))
    monkeypatch.setattr(activity_watch, "_state", activity_watch._initial_state())


@pytest.fixture(autouse=True)
def _samba_retry_state(monkeypatch, tmp_path):
    """A failed handoff can otherwise trigger a background retry on another test's sign-in,
    even in test mode. Keep both the waiting file and the in-memory success set local."""
    from backend.services import samba_engine

    monkeypatch.setattr(samba_engine, "SMB_WAITING_FILE", str(tmp_path / "smb_waiting.json"))
    monkeypatch.setattr(samba_engine, "_HANDED_THIS_RUN", set())
    yield
    # The sign-in request returns before its retry. Finish it while this test's storage
    # adapter and ZFS cache are still in place, and surface any failure in this test.
    for worker in threading.enumerate():
        if worker.name == "SambaAgain":
            worker.join(timeout=10)
            assert not worker.is_alive(), "Samba retry outlived the sign-in test"


@pytest.fixture(autouse=True)
def _samba_engine_of_its_own(monkeypatch):
    """The Samba engine is made on first use and kept for the run. One made in a test that plays Kiboto OS
    (runtime.managed_host) has no default share, and every later test in the worker then found no shares
    (as root, where making it succeeds: the file API's recording listed each pool folder as a share)."""
    from backend.services import samba_engine

    monkeypatch.setattr(samba_engine, "_SAMBA_ENGINE_INSTANCE", samba_engine._SAMBA_ENGINE_INSTANCE)


@pytest.fixture(autouse=True)
def _short_address_of_its_own(monkeypatch, tmp_path):
    """What uses ports 80 and 443 is remembered for a moment, and is the test machine's own otherwise."""
    from backend import web_front
    from backend.machine_screen import here
    from backend.services import short_address

    monkeypatch.setattr(short_address, "UNIT_DIR", str(tmp_path / "kb-units"))
    monkeypatch.setattr(short_address, "PROC_NET", str(tmp_path / "kb-proc-net"))
    monkeypatch.setattr(short_address, "_seen", {})
    monkeypatch.setattr(web_front, "_app_at", [None])
    monkeypatch.setattr(here, "SHORT_ON", str(tmp_path / "kb-units" / "on"))
    monkeypatch.setattr(here, "PROC", str(tmp_path / "kb-proc"))


@pytest.fixture(autouse=True)
def _a_pool_record_of_its_own(monkeypatch, tmp_path):
    """Each test starts with no recorded pools: the record is a file in the data folder, which the
    whole run shares."""
    from backend.hardware.pal import pool_registry

    monkeypatch.setattr(pool_registry, "_file", lambda: str(tmp_path / "kb-pools" / "pools.json"))
    monkeypatch.setattr(pool_registry, "BY_ID", str(tmp_path / "kb-by-id"))  # never the machine's own drive links


class _NoMailServer:
    """No test reaches a real mail server: opening one is refused, as an unreachable server is."""

    def __init__(self, *_a, **_kw):
        raise OSError("tests reach no mail server")


@pytest.fixture(autouse=True)
def _no_background_threads_of_their_own(monkeypatch):
    """Background threads no test starts for real (caldav4, appcv-c, vidcv-e): calendar_imip sends
    invitation e-mails after the save in a thread of its own (here: at once, in the test), and its
    mail connection is refused below calendar_imip._connect, so a test of _connect still runs the
    real one; app_self_install's install thread is never started (test_appcv_c_access puts in its
    own that runs at once); nor is video_gpu's first test of the graphics chip (vidcv-e), nor
    vm_compact's job that makes a machine's disk smaller (vmcv-g). A real thread outlived its test
    and wrote into a later test's Activity."""
    import smtplib
    import types

    from backend.services import app_self_install, calendar_imip, helper_accounts, video_gpu, vm_compact

    monkeypatch.setattr(calendar_imip, "RUN", lambda work, **_kw: work())
    monkeypatch.setattr(helper_accounts, "RUN", lambda work, **_kw: work())  # a helper's sign-in notice (mkt-g)
    monkeypatch.setattr(
        calendar_imip,
        "smtplib",
        types.SimpleNamespace(SMTP=_NoMailServer, SMTP_SSL=_NoMailServer, SMTPException=smtplib.SMTPException),
    )

    class _NotStarted:
        def __init__(self, *_a, **_kw):
            pass

        def start(self, *_a, **_kw):
            return None

    monkeypatch.setattr(app_self_install, "threading", types.SimpleNamespace(Thread=_NotStarted))
    monkeypatch.setattr(video_gpu, "threading", types.SimpleNamespace(Thread=_NotStarted))
    monkeypatch.setattr(vm_compact, "threading", types.SimpleNamespace(Thread=_NotStarted, Event=threading.Event))
    # mkt-v: the media-pool runner's reader thread only ever reads a snapraid it started; no test starts the
    # machine's own snapraid (a test of the runner puts in a stand-in script and its thread then runs)
    from backend.services import snapraid_runner

    monkeypatch.setattr(snapraid_runner, "SNAPRAID", "/nonexistent/kiboto-test/snapraid")
    # pxe-1: Install on a PC's getting ready, its watcher and its start after a restart never run for real
    from backend.services import netboot

    monkeypatch.setattr(netboot, "_spawn", lambda target, name: None)
    # fed-4: a friend's backup put back, a disk copy followed and the weekly check never run in a real thread
    from backend.services import fed_backup, fed_backup_guest

    monkeypatch.setattr(fed_backup, "_spawn", lambda target, name, *args: None)
    monkeypatch.setattr(fed_backup_guest, "_spawn", lambda target, name, *args: None)
    # fed-5: the friend backup code set up at friends' boxes and the files brought back never run in a thread
    from backend.services import fed_code, fed_restore

    monkeypatch.setattr(fed_code, "_spawn", lambda target, name, *args: None)
    monkeypatch.setattr(fed_restore, "_spawn", lambda target, name, *args: None)
    monkeypatch.setattr(fed_backup_guest, "AFTER_TIDY", list(fed_backup_guest.AFTER_TIDY))


# Process-wide stores (the activity log's, short-lived caches): each lives as long as the process, so
# one test's entries would show up in another test (run 48: test_export_and_erase counted a
# home-folder change kept in memory by the multi-user tests). Every new one is listed here (builder
# rule 31).
_PROCESS_STORES = (
    ("app_logos", "_INDEX"),
    ("btrfs_savings", "_FAILED"),
    ("btrfs_savings", "_KEPT"),
    ("btrfs_savings", "_RUNNING"),
    ("calendar_invites", "_SENT"),
    ("calendar_invites", "_TOLD_SHARED"),
    ("dup_finder", "_RUNNING"),
    ("jellyfin_watch", "_timers"),
    ("public_links", "_DNS_CACHE"),
    ("samba_trusted", "_SAID"),
    ("change_record", "_queue"),
    ("file_activity", "_PRIVATE"),
    ("file_activity", "_cap_state"),
    ("file_activity", "_other_homes"),
    ("firewall", "_PEERS"),
    ("kind_counts", "_KEPT"),
    ("lcd_looks", "SCOPE"),
    ("lcd_pil", "_PREVIEWS"),
    ("photo_smart_albums", "_CARDS"),
    ("place_space", "_LAST"),
    ("share_activity", "_queue"),
    ("share_activity", "_seen"),
    ("smb_audit", "_version"),
    ("smb_audit", "_folders"),
    ("sync_speed", "_LIVE"),
    ("video_compat", "_encoder_choice"),
    ("webdav_activity", "_roots"),
)


@pytest.fixture(autouse=True)
def _no_entries_from_other_tests(monkeypatch):
    """Each test starts with the process-wide stores above empty."""
    import copy
    import importlib

    for module, name in _PROCESS_STORES:
        mod = importlib.import_module(f"backend.services.{module}")
        old = getattr(mod, name)
        fresh = copy.copy(old)
        fresh.clear()
        monkeypatch.setattr(mod, name, fresh)


@pytest.fixture(autouse=True)
def _an_nfs_server_everywhere(monkeypatch):
    """Tests see an NFS server on every machine (the test image has no exportfs, a developer's
    machine may). The tests about an install without one switch it off themselves."""
    from backend.services import nfs_engine

    monkeypatch.setattr(nfs_engine, "can_serve", lambda: True)


@pytest.fixture(autouse=True)
def _auto_confirm_destructive_actions(request, monkeypatch):
    """Most API tests call destructive routes directly; treat them as confirmed.

    Tests marked @pytest.mark.real_confirmations exercise the real 428 / token flow.
    """
    if request.node.get_closest_marker("real_confirmations"):
        return
    from backend import confirmations

    monkeypatch.setattr(confirmations, "consume", lambda *a, **k: True)


@pytest.fixture(autouse=True)
def _page_key_sent(request, monkeypatch):
    """Most API tests sign in and call with the cookie (or the sign-in token as Bearer), as a page
    does; treat them as sending the page key. Tests marked @pytest.mark.real_page_key run the real
    check (ADR 0025)."""
    if request.node.get_closest_marker("real_page_key"):
        return
    from backend import page_key

    monkeypatch.setattr(page_key, "write_refused", lambda *a, **k: False)
    monkeypatch.setattr(page_key, "read_refused", lambda *a, **k: False)
    monkeypatch.setattr(page_key, "websocket_refused", lambda *a, **k: False)


@pytest.fixture(autouse=True)
def _no_busy_work_before_updates(monkeypatch):
    """Jobs other tests leave in the job manager don't hold up an update test (NREL-14); the test
    for that sets busy_work itself."""
    import backend.api.system as system_api

    monkeypatch.setattr(system_api, "busy_work", lambda: [])


@pytest.fixture(autouse=True)
def _no_registry_lookups(monkeypatch):
    """Tests never ask the real registry; tests that need a digest set their own."""
    from backend.api import system

    async def _unknown(tag, image_repo=None):
        return None

    monkeypatch.setattr(system, "_registry_digest", _unknown)
    monkeypatch.setattr(system, "_registry_digest_in", _unknown)  # the update target falls back to the old name


@pytest.fixture(autouse=True)
def _fresh_smart_caches():
    from backend import db, drive_health, drive_temp_limits, drive_timeline
    from backend.hardware import drive_signals

    drive_signals.reset()
    drive_health._RATED.clear()
    drive_health._KIND.clear()
    drive_temp_limits._SEEN.update(key=None, limits={})
    drive_health.set_hdd_warn(None)
    drive_timeline._last.clear()
    db._SMART_STORED.clear()
    db._SMART_PRUNED.clear()
    db._METRICS_COLS.clear()


@pytest.fixture(autouse=True)
def _signed_updates(request, monkeypatch):
    """Update tests see a valid CI signature; tests marked real_signatures check the real code."""
    if request.node.get_closest_marker("real_signatures"):
        return
    from backend.services import image_signature

    monkeypatch.setattr(
        image_signature,
        "verify_image",
        lambda digest, tags_only=False: image_signature.SignatureResult(True, "test", "https://github.com/test"),
    )


@pytest.fixture(autouse=True)
def _collector_alive(monkeypatch):
    """Tests don't run the stats collector, so /api/health would report it stalled once the
    suite has run longer than the start-up grace (CI is slower than a dev box). Every test
    starts with a fresh heartbeat; health tests set their own."""
    import time

    from backend.state import Z_STATE

    monkeypatch.setattr(Z_STATE, "collector_heartbeat", time.time())


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    from backend import rate_limit

    rate_limit.reset()


@pytest.fixture(autouse=True)
def _fresh_terminal_sessions():
    """Kept terminal sessions (term_sessions._BROKER) are one test's own: each test starts with no broker."""
    from backend.services import term_sessions

    term_sessions.reset_for_tests()
    yield
    term_sessions.reset_for_tests()


try:
    from backend.services import rag_reindex_status as _rrs

    _REINDEX_STATUS_AT_START = dict(_rrs.REINDEX_STATUS)
except Exception:
    _REINDEX_STATUS_AT_START = {}


@pytest.fixture(autouse=True)
def _fresh_idle_caches():
    """The idle-loop caches (PERF-5) start empty, so a test sees the files it writes."""
    import backend.config as cfg
    from backend import fsutil
    from backend.hardware import fans, screen
    from backend.hardware.hal import DiskDiscoveryHAL
    from backend.services import front_screen, rag_reindex_status

    fsutil.clear_json_cache()
    screen._cached_screen_state = None
    screen._screen_checked_at = float("-inf")
    screen._IDLE["at"] = time.monotonic()  # frontcv-b: each test starts with the screen just used
    front_screen._KEPT.update(warn_ts=0.0, look=None, look_at=float("-inf"))
    cfg._default_pw_cache["file_at"] = float("-inf")
    fans._APPLIANCE_CACHE.clear()
    DiskDiscoveryHAL.clear_cache()
    rag_reindex_status._REINDEX_CACHE = {"status": "idle"}
    rag_reindex_status._REINDEX_CACHE_TIME = 0.0
    rag_reindex_status._REINDEX_KEY = ""
    rag_reindex_status._LAST_DB_STAMP = None
    from backend import sqlite_conn
    from backend.api import catalog as catalog_api
    from backend.api import security_hub
    from backend.api.files import browse as files_browse
    from backend.hardware import pal_storage
    from backend.services import calendar_store

    security_hub.invalidate_badge_cache()
    pal_storage.invalidate_storage_cache()
    files_browse.clear_roots_cache()
    calendar_store.clear_read_cache()
    catalog_api.invalidate_catalog_cache()
    sqlite_conn.close_ro_pools()
    rag_reindex_status.REINDEX_STATUS.clear()
    rag_reindex_status.REINDEX_STATUS.update(_REINDEX_STATUS_AT_START)
    from backend.hardware import share_compression
    from backend.services import monitor_alerts

    share_compression._SAVINGS_CACHE.clear()  # one test's pool savings are not the next test's
    monitor_alerts._track.clear()  # nor is a level one test's readings crossed (later-monitor)
    monitor_alerts._last["at"] = 0.0
    from backend.services import papers_mail, scheduler

    papers_mail._BUSY.clear()  # a mailbox one test looked at is not busy in the next (later-papers)
    scheduler._PAPERS_MAIL["at"] = 0.0


def _install_response_hook():
    """Every JSON response of the test client goes through one hook (ARCH-11):
    KIBOTO_RECORD_RESPONSES=<file> records them for scripts/gen_response_models.py;
    otherwise each one is checked against the response schema documented for its route."""
    import json as _json

    from starlette.testclient import TestClient

    if getattr(TestClient, "_kb_response_hook", False):
        return
    record_to = os.environ.get("KIBOTO_RECORD_RESPONSES")
    original = TestClient.request

    def request(self, method, url, *args, **kwargs):
        resp = original(self, method, url, *args, **kwargs)
        if not (200 <= resp.status_code < 300) or "json" not in resp.headers.get("content-type", ""):
            return resp
        if len(resp.content) > 300_000:
            return resp
        try:
            body = _json.loads(resp.content)
        except ValueError:
            return resp
        path = resp.request.url.path
        if record_to:
            with open(record_to, "a", encoding="utf-8") as f:
                f.write(_json.dumps({"method": method.upper(), "path": path, "body": body}) + "\n")
        else:
            from tests.response_contract import check_response

            check_response(self.app, method.upper(), path, body)
        return resp

    TestClient.request = request
    TestClient._kb_response_hook = True


_install_response_hook()


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(SANDBOX, ignore_errors=True)


@pytest.fixture
def paths():
    return {"data": DATA_DIR, "pool": POOL_DIR, "outside": OUTSIDE_DIR, "sys": FAKE_SYS}


@pytest.fixture
def pool_tree():
    """A small directory tree inside the allowed root, plus an escaping symlink."""
    for sub in ("media", "media/photos", "backups"):
        os.makedirs(os.path.join(POOL_DIR, sub), exist_ok=True)
    with open(os.path.join(POOL_DIR, "media", "readme.txt"), "w") as f:
        f.write("hello")
    os.makedirs(os.path.join(OUTSIDE_DIR, "secret"), exist_ok=True)
    link = os.path.join(POOL_DIR, "escape")
    if not os.path.lexists(link):
        os.symlink(OUTSIDE_DIR, link)
    yield POOL_DIR


@pytest.fixture
def fake_hwmon():
    """Fake zettlab_d8_fans hwmon: pwm1/2 with read-only *_enable (always
    manual, like the real driver) and pwm3 with a writable enable (CPU fan)."""
    from backend.state import Z_STATE

    hw = os.path.join(FAKE_SYS, "class", "hwmon", "hwmon7")
    if os.path.isdir(hw):
        for name in os.listdir(hw):
            fp = os.path.join(hw, name)
            os.chmod(fp, 0o644)
        shutil.rmtree(hw)
    os.makedirs(hw)

    def put(name, value, mode=0o644):
        fp = os.path.join(hw, name)
        with open(fp, "w") as f:
            f.write(f"{value}\n")
        os.chmod(fp, mode)

    put("name", "zettlab_d8_fans")
    put("pwm1", 90)
    put("pwm2", 35)
    put("pwm3", 0)
    put("pwm1_enable", 1, 0o444)
    put("pwm2_enable", 1, 0o444)
    put("pwm3_enable", 2)
    put("fan1_input", 1300)
    put("fan2_input", 820)
    put("fan3_input", 2800)

    saved = (Z_STATE.cached_hwmon, Z_STATE.fans_locked, Z_STATE.fans_released)
    Z_STATE.cached_hwmon = None
    Z_STATE.fans_locked = False
    Z_STATE.fans_released = False
    yield hw
    Z_STATE.cached_hwmon, Z_STATE.fans_locked, Z_STATE.fans_released = saved
    Z_STATE.cached_hwmon = None


def read_sysfs(hw, name):
    with open(os.path.join(hw, name)) as f:
        return f.read().strip()


_CACHED_ADMIN_HASH = None


def get_cached_admin_hash() -> str:
    global _CACHED_ADMIN_HASH
    if _CACHED_ADMIN_HASH is None:
        from backend.passwords import hash_password

        _CACHED_ADMIN_HASH = hash_password("admin")
    return _CACHED_ADMIN_HASH


def _reset_admin_password() -> None:
    """Sign-in checks the admin account's own hash, so tests that change it are undone here."""
    from backend.users_db import users_db_session

    with users_db_session(None) as conn:
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (get_cached_admin_hash(), "admin-00000000-0000-0000-0000-000000000001"),
        )


@pytest.fixture
def webdav_on(monkeypatch):
    """The WebDAV portal only answers while WebDAV is switched on (it is off by default)."""
    from backend.services.webdav_engine import WebdavEngine

    real = WebdavEngine.load_config
    monkeypatch.setattr(WebdavEngine, "load_config", lambda self: {**real(self), "enabled": True})


@pytest.fixture
def first_admin_db(tmp_path, monkeypatch):
    """The signed-in admin must be the first administrator, even after tests with an earlier clock."""
    from backend import config, users_db

    path = str(tmp_path / "first-admin.db")
    users_db.init_users_db(path)
    monkeypatch.setattr(config, "USERS_DB_PATH", path)


@pytest.fixture
def client():
    """FastAPI TestClient (lifespan not started: no hardware threads)."""
    from fastapi.testclient import TestClient

    import app as app_module
    from backend import config
    from backend.api import auth as auth_api

    saved_hash = config.STORED_PASSWORD_HASH
    config.STORED_PASSWORD_HASH = get_cached_admin_hash()
    _reset_admin_password()
    auth_api._failures.clear()
    yield TestClient(app_module.app)
    auth_api._failures.clear()
    config.STORED_PASSWORD_HASH = saved_hash
    _CLIENT_USED.append(True)  # the admin's password is put back before the next test starts


# A test that changed the admin's password through the client fixture must not leave it changed for a later
# test on this worker that signs in as admin/admin without the fixture (tests/test_v13_features.py). Put back
# when the next test starts, not in the client fixture's teardown: the test's own patches may still be in place
# then (test_b10_safe_boot hands out a users.db with no tables), and they are all undone by the next test.
_CLIENT_USED: list[bool] = []


@pytest.fixture(autouse=True)
def _admin_password_put_back():
    if _CLIENT_USED:
        _CLIENT_USED.clear()
        _reset_admin_password()


@pytest.fixture
def token(client):
    r = client.post("/api/auth/login", json={"password": "admin"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


@pytest.fixture
def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


def pytest_addoption(parser):
    parser.addoption(
        "--random-order",
        nargs="?",
        const="random",
        default=os.environ.get("KIBOTO_RANDOM_ORDER"),
        help="run the tests in a shuffled order (optionally with a seed) to find order dependencies",
    )


def pytest_configure(config):
    seed = config.getoption("--random-order")
    if seed == "random":
        import random

        seed = str(random.SystemRandom().randrange(1, 10**6))
    config._kb_random_seed = seed


def pytest_collection_modifyitems(config, items):
    seed = getattr(config, "_kb_random_seed", None)
    if seed:
        import random

        random.Random(seed).shuffle(items)


def pytest_report_header(config):
    seed = getattr(config, "_kb_random_seed", None)
    return f"random order: seed {seed} (re-run with --random-order={seed})" if seed else None


@pytest.fixture(autouse=True)
def _ai_pack_never_started(monkeypatch):
    """The AI pack's start, running and last-use times are module state that tests set with fake
    clocks: a start at a fake 1960 s left by one test made the pack look warming up on a CI runner
    booted about that long ago, and the next test's stuck embedder tripped no breaker (random-order
    nightly). Each test starts with the pack never started."""
    from backend.services import ai_pack

    monkeypatch.setattr(ai_pack, "_LAST_USE", {"at": ai_pack._clock()})
    monkeypatch.setattr(ai_pack, "_RUNNING", {"at": -1e9, "value": False})
    monkeypatch.setattr(ai_pack, "_STARTED", {"at": -1e9})
    monkeypatch.setattr(ai_pack, "_NOT_READY", {"at": -1e9})


@pytest.fixture(autouse=True)
def _reset_embed_breaker():
    """A test whose embedder fails trips the shared breaker (AI-27); the next test starts clean."""
    from backend.services import rag_embeddings

    rag_embeddings._EMBED_BREAKER["until"] = 0.0
    yield
    rag_embeddings._EMBED_BREAKER["until"] = 0.0


@pytest.fixture(autouse=True)
def _reset_encrypted_share_guesses(monkeypatch):
    """Wrong passwords counted for an encrypted shared folder stay with the test that typed them."""
    from backend.services import encrypted_share_people, encrypted_shares

    monkeypatch.setattr(encrypted_shares, "_wrong", {})
    monkeypatch.setattr(encrypted_share_people, "_wrong", {})  # the list editor's and own passwords' tries


@pytest.fixture
def search_as_system(monkeypatch):
    """For tests of ranking and indexing, not of permissions: a search without a principal sees
    every file, as it did before SEC-37 (in the app it now sees nothing). Permission tests pass
    real principals."""
    from backend.services import rag_engine_search as res

    real = res.RagSearchMixin._build_rbac_clause

    def as_system(principal, table_alias="f"):
        return real(res.SYSTEM_PRINCIPAL if principal is None else principal, table_alias)

    monkeypatch.setattr(res.RagSearchMixin, "_build_rbac_clause", staticmethod(as_system))


@pytest.fixture(autouse=True, scope="session")
def _no_host_flush(tmp_path_factory):
    """Tests never flush the host's disks. A global `sync` waits for every disk; on 12 Nov 2026
    one failed drive on the build machine left it waiting for ever, and the test with it.
    A `sync` that does nothing goes first on PATH (no wrapper, so process counts stay right)."""
    fake = tmp_path_factory.mktemp("fakebin")
    (fake / "sync").write_text("#!/bin/sh\nexit 0\n")
    (fake / "sync").chmod(0o755)
    old_path, old_sync = os.environ.get("PATH", ""), os.sync
    os.environ["PATH"] = f"{fake}{os.pathsep}{old_path}"
    os.sync = lambda: None
    yield
    os.environ["PATH"], os.sync = old_path, old_sync


class OutsideLookup(AssertionError):
    """A test asked this machine's DNS for a name: it would pass or fail with the network."""


# Public names tests use as examples, at fixed addresses: no test asks the network for them.
KNOWN_NAMES = {
    "en.wikipedia.org": "208.80.154.224",
    "api.github.com": "140.82.112.5",
    "discord.com": "162.159.128.233",
    "ntfy.sh": "159.203.148.75",
    # mail servers and Apprise servers are checked against loopback and metadata addresses too
    "smtp.mailgun.org": "192.0.2.25",
    "gotify.example": "192.0.2.80",
}


@pytest.fixture(autouse=True)
def _diagnostics_checks_no_internet_names(monkeypatch):
    """The diagnostics file looks up a few internet names (diag_more.CHECKED_HOSTS); in a test that
    would pass or fail with the network, so the list is empty unless a test gives its own."""
    from backend.services import diag_more

    monkeypatch.setattr(diag_more, "CHECKED_HOSTS", ())


@pytest.fixture(autouse=True)
def _no_outside_lookups(request, monkeypatch):
    """No test looks a name up on the network. Addresses and this machine's own names resolve as
    always; the names in KNOWN_NAMES resolve to fixed addresses; a name without a dot (a container
    on a Docker network, such as a model server) does not resolve, on every machine; any other
    name is an error that says so. Two guard tests resolved wikipedia and github for real, and a
    lookup that failed for a moment failed the gate (19 Nov 2026).
    Tests marked @pytest.mark.real_network reach the internet and skip themselves when they can't."""
    import ipaddress
    import socket

    if request.node.get_closest_marker("real_network"):
        return
    real = socket.getaddrinfo
    own = {"", "localhost", "testserver", "ip6-localhost", socket.gethostname().lower()}

    def lookup(host, port=None, *args, **kwargs):
        name = host.decode("ascii", "replace") if isinstance(host, bytes) else host
        low = str(name).lower()
        if name is None or low in own:
            return real(host, port, *args, **kwargs)
        try:
            ipaddress.ip_address(low.split("%")[0])
            return real(host, port, *args, **kwargs)
        except ValueError:
            pass
        if low in KNOWN_NAMES:
            return real(KNOWN_NAMES[low], port, *args, **kwargs)
        if "." not in low:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        raise OutsideLookup(f"a test looked up {name!r} on the network; give it an address or add it to KNOWN_NAMES")

    monkeypatch.setattr(socket, "getaddrinfo", lookup)


@pytest.fixture
def fixed_dns(monkeypatch):
    """Names resolve from a fixed table for the address guard: a test must not depend on this
    machine's DNS. Two guard tests looked up wikipedia, github and discord for real, and a
    lookup that failed for a moment failed the gate (19 Nov 2026)."""
    import ipaddress

    from backend.services import ssrf_guard

    table = {**KNOWN_NAMES, "localhost": "127.0.0.1", "metadata.google.internal": "169.254.169.254"}

    def resolve(hostname):
        try:
            return [ipaddress.ip_address(table.get(str(hostname).lower(), hostname))]
        except ValueError:
            return []  # a name nobody listed does not resolve

    monkeypatch.setattr(ssrf_guard, "_resolve_host_ips", resolve)
    return table


@pytest.fixture(autouse=True)
def _no_host_usb_or_busy_drives(monkeypatch):
    """No test reads this machine's USB devices or its swap (AV-21, AV-9): a test machine with a
    stick of a test's model, or live swap, changed the answer. Tests that need devices give their own.
    Nor its default route (vm_uplink, OS10-APPSVM-6): no network port is the NAS's own."""
    import subprocess

    from backend.services import vm_host, vm_passthrough, vm_uplink

    monkeypatch.setattr(vm_host, "scan_host_usb_devices", lambda: [])
    monkeypatch.setattr(vm_passthrough, "PROC", os.path.join(ROOT, "no-such-proc"))
    monkeypatch.setattr(vm_uplink, "_run", lambda cmd, timeout=30, **_kw: subprocess.CompletedProcess(cmd, 0, "", ""))


@pytest.fixture(autouse=True)
def _photo_settings_apart(monkeypatch, tmp_path_factory):
    """Photos' settings, its folders' app ticks and the folders it added start empty in every test,
    and no test puts a folder photos arrive in on Kib's real list (photo_folders._add): the phone
    uploads and import routes would otherwise change the shared list for every later test."""
    from backend.services import media_folders, photo_folders, photo_settings

    base = tmp_path_factory.getbasetemp() / f"photoset-{os.getpid()}"
    base.mkdir(exist_ok=True)
    for old in base.iterdir():
        old.unlink()
    monkeypatch.setattr(photo_settings, "_prefs_file", lambda: str(base / "photo_prefs.json"))
    monkeypatch.setattr(photo_settings, "_house_file", lambda: str(base / "photo_household.json"))
    monkeypatch.setattr(media_folders, "_file", lambda: str(base / "media_folder_apps.json"))
    monkeypatch.setattr(photo_folders, "_add", lambda path, **_kw: True)


@pytest.fixture(autouse=True)
def _fresh_system_disk_move(monkeypatch):
    """No move one test started stays busy for the next (system_disk_move._BUSY, _PROCS)."""
    from backend.services import system_disk_move

    monkeypatch.setattr(system_disk_move, "_BUSY", set())
    monkeypatch.setattr(system_disk_move, "_PROCS", [])


@pytest.fixture(autouse=True)
def _fresh_catalog_signatures(monkeypatch):
    """No signature check one test ran is kept for the next (catalog_signature._CACHE, P2-4)."""
    from backend.services import catalog_signature

    monkeypatch.setattr(catalog_signature, "_CACHE", {})


@pytest.fixture(autouse=True)
def _fresh_calendar_reminders(monkeypatch):
    """No next-due time one test worked out is kept for the next (calendar_reminders._NEXT)."""
    from backend.services import calendar_reminders

    monkeypatch.setattr(calendar_reminders, "_NEXT", {"due": None, "gen": 0, "seen": -1, "at": 0.0})


@pytest.fixture(autouse=True)
def _own_calendar_file(monkeypatch, tmp_path_factory):
    """Each test has its own calendar file and change count (calendar_store.DATA_FILE, CHANGES), and
    its own contacts file beside it (contacts_store.DB_PATH)."""
    from backend.services import calendar_store, contacts_store

    folder = tmp_path_factory.mktemp("cal")
    monkeypatch.setattr(calendar_store, "DATA_FILE", str(folder / "calendar_data.json"))
    monkeypatch.setattr(calendar_store, "CHANGES", {"gen": 0})
    monkeypatch.setattr(contacts_store, "DB_PATH", str(folder / "contacts.db"))


@pytest.fixture(autouse=True)
def _fresh_family_dav_trust(monkeypatch):
    """No office suite name one test saw trusted is kept for the next (family_dav._TRUSTED)."""
    from backend.services import family_dav

    monkeypatch.setattr(family_dav, "_TRUSTED", set())


@pytest.fixture(autouse=True)
def _no_ups_grace_thread(monkeypatch):
    """No test starts the grace time's stop of every app for real (ups_watchdog._in_background), and
    none sees another's "stopped early" mark."""
    from backend.services import ups_watchdog

    monkeypatch.setattr(ups_watchdog, "_in_background", lambda fn: None)
    monkeypatch.setattr(ups_watchdog, "_apps_stopped_early", False)


@pytest.fixture(autouse=True)
def _fresh_music_server(monkeypatch, tmp_path_factory):
    """Each test has its own music library file, no library kept from another test, and the music
    server's hourly round not yet run (music_library, subsonic_view._CACHE, music_phones._LAST). No test
    starts a scan thread (music_own._scan_soon, subsonic._scan_soon) or a conversion thread (music_stream.start_conversion
    answers "none free", so the original file is sent) unless it asks for one."""
    from backend.api import music_own, subsonic
    from backend.services import music_library, music_phones, music_stream, subsonic_view

    monkeypatch.setattr(music_own, "_scan_soon", lambda *_a, **_k: None)
    monkeypatch.setattr(music_own, "_sync_soon", lambda *_a, **_k: None)  # music-6: folders added or removed
    monkeypatch.setattr(subsonic, "_scan_soon", lambda *_a, **_k: None)  # music-1: a player's startScan
    monkeypatch.setattr(music_stream, "start_conversion", lambda *_a, **_k: None)

    monkeypatch.setattr(music_library, "DB_FILE", str(tmp_path_factory.mktemp("music") / "music_library.db"))
    monkeypatch.setattr(music_library, "_STATE", {"scanning": False, "generation": 0})
    monkeypatch.setattr(subsonic_view, "_CACHE", subsonic_view.OrderedDict())
    monkeypatch.setattr(subsonic_view, "_SHARED", {"gen": -1, "lib": None})  # music-3: the household's library
    monkeypatch.setattr(music_stream, "COVER_DIR", str(tmp_path_factory.mktemp("music-art")))
    monkeypatch.setattr(music_library, "_MIGRATED", set())
    monkeypatch.setattr(music_library, "_NO_FTS", set())
    monkeypatch.setattr(music_phones, "_LAST", {"at": 0.0})
    from backend.services import music_now

    monkeypatch.setattr(music_now, "_NOW", {})  # music-7: what people's players play now
    monkeypatch.setattr(music_now, "_SAYING", set())
    _no_music_online(monkeypatch, tmp_path_factory)


def _no_music_online(monkeypatch, tmp_path_factory):
    """music-8: online extras never go online in a test (every request is refused unless a test sets its own
    transport), keep answers in the test's own folder and wait for nothing of another test; no import from
    Navidrome runs on a thread or reads another test's database."""
    import httpx

    from backend.api import music_own
    from backend.services import music_extras, music_import

    def refused(request):
        raise httpx.ConnectError("tests never go online", request=request)

    monkeypatch.setattr(music_extras, "TRANSPORT", httpx.MockTransport(refused))
    monkeypatch.setattr(music_extras, "CACHE_DIR", str(tmp_path_factory.mktemp("music-extras")))
    monkeypatch.setattr(music_extras, "GAP_S", 0.0)
    monkeypatch.setattr(music_extras, "_JOBS", {})
    monkeypatch.setattr(music_extras, "_FAILED", {})
    monkeypatch.setattr(music_extras, "_UNTIL", {"at": 0.0})
    monkeypatch.setattr(music_import, "_STATE", {"running": False, "error": ""})
    monkeypatch.setattr(music_import, "SOURCE", "")
    monkeypatch.setattr(music_own, "_import_soon", lambda *_a, **_k: None)


@pytest.fixture(autouse=True)
def _no_music_watch(monkeypatch):
    """music-5: no test watches folders with the real inotify or starts the watch thread: the household's
    watch is one whose inotify is not there (the walk does the work), and no night's full scan was done.
    tests/test_mus5_watch.py makes its own."""
    from backend.services import music_watch

    def none_here():
        raise OSError("no inotify in tests")

    monkeypatch.setattr(music_watch, "WATCH", music_watch.MusicWatch(backend_factory=none_here, threaded=False))
    monkeypatch.setattr(music_watch, "_NIGHT", {"day": ""})


@pytest.fixture(autouse=True)
def _no_light_machine_slices_held(monkeypatch):
    """No test sees a slice of account numbers another test's light machine make held (lxc_host)."""
    from backend.services import lxc_host

    monkeypatch.setattr(lxc_host, "_RESERVED", set())


@pytest.fixture(autouse=True)
def _fresh_sso_provider(monkeypatch):
    """Sign-in to apps (sso-1): each test makes its tables again in its own users database
    (sso_store._made) and loads no signing key another test kept (sso_keys._cache)."""
    from backend.services import sso_keys, sso_store

    monkeypatch.setattr(sso_store, "_made", set())
    monkeypatch.setattr(sso_keys, "_cache", {})


@pytest.fixture(autouse=True)
def _fresh_spice_gate(monkeypatch):
    """SPICE sessions and tickets (spice_gate, ADR 0031) are each test's own, and so is the cached
    SPICE TLS context (a test's own authority)."""
    from backend.services import spice_gate

    monkeypatch.setattr(spice_gate, "_SESSIONS", {})
    monkeypatch.setattr(spice_gate, "_NEWEST", {})
    monkeypatch.setattr(spice_gate, "_CTX", [None, 0.0])


@pytest.fixture(autouse=True)
def _fresh_music_conversions(monkeypatch, tmp_path_factory):
    """music-4: each test keeps converted songs in its own folder, and sees no conversion or player's
    stream hold of another test (music_stream._JOBS, _STREAMS), nor its look at the encoders (_USABLE)."""
    from backend.services import music_stream

    monkeypatch.setattr(music_stream, "CONV_DIR", str(tmp_path_factory.mktemp("music-conv")))
    monkeypatch.setattr(music_stream, "_JOBS", {})
    monkeypatch.setattr(music_stream, "_STREAMS", {})
    monkeypatch.setattr(music_stream, "_USABLE", {})


@pytest.fixture(autouse=True)
def _no_netboot_menu_given_before(monkeypatch):
    """Install on a PC (pxefix-1): no test sees a menu another test's PC was given (netboot._given)."""
    from backend.services import netboot

    monkeypatch.setattr(netboot, "_given", {})


@pytest.fixture(autouse=True)
def _no_real_netboot_disc_check(monkeypatch):
    """Install on a PC (pxe-2): a test that presses Check the disc never starts the real check thread
    (it would read a whole disc and reach the distributions' servers); tests pass their own spawn."""
    from backend.services import netboot_systems

    def _refuse(work):
        raise RuntimeError("netboot_systems would start a real disc check: pass spawn=")

    monkeypatch.setattr(netboot_systems, "_spawn", _refuse)
    monkeypatch.setattr(netboot_systems, "_checking", {})


@pytest.fixture(autouse=True)
def _fresh_friends_calendars(monkeypatch):
    """Calendars shared with friends' boxes (ADR 0028 F8): which boxes were read when, which said
    something changed and which are to be told start empty in each test (services/fed_calendar.py)."""
    from backend.services import fed_calendar

    monkeypatch.setattr(fed_calendar, "_pulled", {})
    monkeypatch.setattr(fed_calendar, "_wanted", set())
    monkeypatch.setattr(fed_calendar, "_told", {"gen": -1})
    monkeypatch.setattr(fed_calendar, "_to_tell", set())
    yield


@pytest.fixture(autouse=True)
def _fresh_friends_folders(monkeypatch):
    """Folders shared with friends' boxes (ADR 0028 F6): tickets, this run's certificate, the last
    changes, who is to be told or read, the relay's tickets and clients, the writers noted and the
    carried connections start empty in each test (services/fed_folders*.py)."""
    from backend.services import fed_folders, fed_folders_in, fed_folders_pipe, fed_folders_relay, fed_folders_who

    for name, empty in (("_tickets", {}), ("_tls", {}), ("_last", {}), ("_to_tell", set())):
        monkeypatch.setattr(fed_folders, name, empty)
    monkeypatch.setattr(fed_folders_in, "_pulled", {})
    monkeypatch.setattr(fed_folders_in, "_wanted", set())
    for name in ("_tickets", "_clients", "_bridges", "_slots"):
        monkeypatch.setattr(fed_folders_relay, name, {})
    monkeypatch.setattr(fed_folders_who, "_notes", {})
    monkeypatch.setattr(fed_folders_pipe, "_carried", {})
    monkeypatch.setattr(fed_folders_pipe, "_servers", {})
    monkeypatch.setattr(fed_folders_pipe, "_held", {})
    yield


@pytest.fixture(autouse=True)
def _fresh_boxes_window(monkeypatch):
    """The Boxes window (ADR 0030 M2): each test counts another box's asks from zero, reads this
    box's own overview anew and holds none of another test's per-box locks."""
    from backend.services import boxes_console, boxes_watch

    monkeypatch.setattr(boxes_watch, "_asked", {})
    monkeypatch.setattr(boxes_watch, "_own", {"at": -1e9, "overview": None})
    monkeypatch.setattr(boxes_console, "_look_locks", {})


@pytest.fixture(autouse=True)
def _fresh_sso_app_refresh(monkeypatch):
    """Sign in with Kiboto for App Center apps (sso-3): no test sees when another last worked out an
    app's addresses again (sso_apps._LAST_REFRESH)."""
    from backend.services import sso_apps

    monkeypatch.setattr(sso_apps, "_LAST_REFRESH", {})


@pytest.fixture(autouse=True)
def _fresh_boxes_actions(monkeypatch):
    """Several boxes M3 (ADR 0030): each test starts with no link request, action id, job, action count or
    refusal of another test's."""
    from collections import OrderedDict

    from backend.services import boxes_act

    for name in ("_requests", "_jobs", "_acts", "_refusals"):
        monkeypatch.setattr(boxes_act, name, {})
    monkeypatch.setattr(boxes_act, "_seen", OrderedDict())


@pytest.fixture(autouse=True)
def _fresh_header_sign_in(monkeypatch):
    """Header sign-in (sso-7): sign-ins on their way through "Continue as" (app_gate.FLOWS) are each
    test's own, and a test that swaps a function of app_access.SIGN_IN_KIBOTO changes its own copy."""
    from collections import OrderedDict

    from backend import users_db
    from backend.services import app_access, app_gate, sso_provider

    monkeypatch.setattr(app_gate, "FLOWS", app_gate.Flows())
    monkeypatch.setattr(app_access, "SIGN_IN_KIBOTO", dict(app_access.SIGN_IN_KIBOTO))
    # which Kiboto session each header sign-in came from (sso_provider._CODE_SESSION, _SESSION_CHAINS)
    monkeypatch.setattr(sso_provider, "_CODE_SESSION", OrderedDict())
    monkeypatch.setattr(sso_provider, "_SESSION_CHAINS", OrderedDict())
    # a hook a test adds for one session's sign-out stays that test's own; the one the provider's routes
    # add on import is added first, so it is in every test's copy
    import backend.api.sso_provider  # noqa: F401

    monkeypatch.setattr(users_db, "_SESSION_ENDED_HOOKS", list(users_db._SESSION_ENDED_HOOKS))


@pytest.fixture(autouse=True)
def _fresh_machine_screen(monkeypatch):
    """The machine's own screen (Kiboto OS): no test starts the restart thread for real, and none sees when
    another's restart failed or which copy another's machine was started from."""
    from backend.services import machine_screen

    monkeypatch.setattr(machine_screen, "_restart_now", lambda power: None)
    monkeypatch.setattr(machine_screen, "RESTART", {"failed_at": 0.0})
    monkeypatch.setattr(machine_screen, "_COPY", {})


@pytest.fixture(autouse=True)
def _fresh_system_disk(monkeypatch):
    """The system disk's clean-up (Kiboto OS): what a full disk did not take is each test's own."""
    from backend.services import system_disk_care

    monkeypatch.setattr(system_disk_care, "_UNSAVED", {})
