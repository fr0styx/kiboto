"""The product's name before the rebrand, here and nowhere else in the backend: only what the
one-time moves and the compatibility of installs made before still need. Goes in Kiboto 2.2
(REMOVE_IN), with frontend/src/legacy-names.js and index.html's early move.

Two kinds of names:
- what installs made before still use and Kiboto still accepts until 2.2: the environment
  variables, the image's and repository's earlier name, the labels of containers and networks made
  before (Docker can't relabel one in place: a container gets the new labels when Kiboto makes it
  again, on an update or a change), sidecar and app container names, the session cookie;
- what was stored under the old name and is renamed where it is, the first time Kiboto meets it:
  files and folders on disk, app definitions, ZFS marks, replication snapshots on both sides,
  restic tags and hosts, the search index's ids, and the encryption constants (databases encrypted
  again, secrets sealed again). Some data can't be moved by Kiboto (a settings backup someone
  downloaded, a recovery code's hash), so it is read here too until 2.2.
"""

import os
from typing import overload

REMOVE_IN = "2.2.0"
ENV_PREFIX = "KIBOTO_"
OLD_ENV_PREFIX = "ZETTNAS_"
OLD_IMAGE_REPO = "fr0styx/zettnas-toolkit"  # CI also publishes and signs every image under this name
OLD_GITHUB_REPO = "fr0styx/zettnas-toolkit"  # images signed before the repo's rename carry this identity
OLD_MANAGED_LABEL = "com.zettnas.managed"  # read on what was made before, never written
OLD_APP_LABEL = "com.zettnas.app"
OLD_APP_NETWORK_PREFIX = "zettnas-app-"  # an app's network made before keeps its name
OLD_FOLLOW_TAG_LABEL = "zettnas.image.follow-tag"
OLD_AI_PACK = "zettnas-ai"  # an AI pack made before keeps its container, models folder and model names
OLD_AI_PACK_LABEL = "zettnas.ai-pack"
OLD_AI_PACK_MODELS = ("zettnas-chat", "zettnas-embed")
OLD_SAMBA = "zettnas-samba"  # sidecars made before are found (Samba) or replaced (SFTP, the updater)
OLD_SFTP = "zettnas-sftp"
OLD_SELF_UPDATER = "zettnas-self-updater"
OLD_APP_CONTAINER = "zettnas-toolkit"  # the app's own container on installs made before
OLD_APP_CONTAINER_NAMES = ("zettnas-toolkit", "zettnas", "zettnas_toolkit")
OLD_NAME_START = "zettnas"  # Kiboto's own containers made before (the app, sidecars, model servers)
OLD_ROLLBACK_REPO = "zettnas-toolkit-rollback"  # rollback images tagged before keep their tag
OLD_FAN_HEARTBEAT = "zettnas-fan-heartbeat.json"  # a fan watchdog from before reads this name (written too)
OLD_HOST_APPDATA = "/mnt/user/appdata/zettnas-toolkit"  # Unraid's appdata folder on installs made before
OLD_MODEL_SERVERS = ("zettnas-ollama", "zettnas-ovms")
OLD_SESSION_COOKIE = "zettnas_session"  # browsers signed in before the rebrand still send it
OLD_CANARY_NAME = "!ZettNAS-guard-file.docx"  # the ransomware guard's file before the rebrand
OLD_NAS_NAME = "zettnas"  # a saved name from before becomes kiboto; zettnas.local no longer answers
OLD_NAME_CONTAINER = "zettnas-name"  # the name responder's container before the rebrand: replaced
OLD_PART_SUFFIX = ".zettnas-part"  # a half-copied file left by a transfer before the rebrand: swept
OLD_STAGE_NAME = "zettnas"  # the same staging folder's name part, for the sweep's pattern
OLD_UPLOAD_INFIX = ".zettnas_"  # an upload's part file from before the rebrand: swept
OLD_EXPORTS_NAME = "zettnas.exports"  # NFS: the file from before, removed once the new one is written
OLD_DATA_MARKER = ".zettnas-data-id"  # the data folder's mark: renamed
OLD_ENCRYPTED_HIDDEN = ".zettnas-encrypted"  # an encrypted folder's files in its share: renamed
OLD_APP_MADE_FILE = ".zettnas-secrets.json"  # an app's generated passwords: renamed
OLD_VERSIONS_DIR = ".zettnas-versions"  # a copy job's replaced files at its destination: renamed
OLD_DUMP_NAMES = (".zettnas-dump.sql", ".zettnas-dump.archive")  # an app's database dump: removed
OLD_MANIFEST_NAME = "zettnas-backup.json"  # inside a settings backup made before
OLD_ENCRYPTED_MAGIC = b"ZETTBAK2"  # a settings backup made before starts with it (also its AAD)
OLD_SETTINGS_EXT = ".zettbak"  # a settings backup made before
OLD_EXPORT_PREFIX = "zettnas_backup_"  # a settings backup job's files made before: kept by count
OLD_OFFSITE_SETTINGS_FILE = "kiboto-settings.zettbak"  # settings in an off-site version made before
OLD_REPL_PREFIX = "zettnas-repl-"  # a replication job's snapshots on both sides: renamed before a run
OLD_REPL_DIR = ".zettnas-repl"  # btrfs: the folder of a job's local snapshots: renamed
OLD_LEXICAL_MODEL = "zett_lexical_384d"  # the search index's own embedding id: renamed in its rows
OLD_UNIFIED_MODEL = "zettnas-unified-384-v2"  # the same, an older default for chunks
OLD_VM_SOCK_DIR = "zettnas-vms"  # /tmp/<it>/<vm>/serial.sock: a VM started before
OLD_KDF_SALT = b"zettnas-data-key-v1"  # the AI databases' key salt: re-encrypted once under the new one
OLD_CREDENTIAL_NAME = "zettnas-data-key"  # systemd credential holding the data key, read if the new one is not there
OLD_BOX_KEY_START = b"zettnas-secret-box-v1:"  # sealed values ("enc1:"): re-sealed once as "enc2:"
OLD_BOX_AAD = b"zettnas:mfa_secret:v1"
OLD_RECOVERY_START = "zettnas:recovery:"  # recovery codes made before: accepted until used or made again
OLD_ZFS_NAME_PROP = "org.zettnas:name"  # a ZFS snapshot's own name: copied to the new property once, as root
OLD_ZFS_HOLD = "zettnas-worm"  # a locked snapshot's hold: the new one is placed before this one is released
OLD_BACKUP_TAG = "zettnas"  # the restic tag on off-site file backups made before: retagged once per repo
OLD_RESTIC_HOST_START = "zettnas-"  # the restic host of backups made before: kept hex, moved once per repo
OLD_LOG_FILE = "zettnas.log"  # the log file and its rotations carry on under the new name
# Default texts saved into settings files before the rebrand (a text someone typed is left alone).
OLD_CATALOG_NAME = "ZettNAS Curated Suite"
OLD_CATALOG_DESCRIPTION = "Hand-crafted, tested homelab stacks built directly into ZettNAS."
OLD_SHARE_COMMENT = "ZettNAS Primary Storage Pool"
OLD_SFTP_BANNER = "Welcome to ZettNAS Secure SFTP Storage"


def _label_moves() -> dict[str, str]:
    """Each old label and the label it became."""
    from backend import product

    return {
        OLD_MANAGED_LABEL: product.MANAGED_LABEL,
        OLD_APP_LABEL: product.APP_LABEL,
        OLD_FOLLOW_TAG_LABEL: product.FOLLOW_TAG_LABEL,
    }


def with_old_label(label: str) -> tuple[str, ...]:
    """A label and, until 2.2, its old name: what a Docker filter looks for (a filter can't say "either")."""
    old = next((o for o, new in _label_moves().items() if new == label), None)
    return (label, old) if old else (label,)


def relabeled(labels: dict | None) -> dict:
    """A container's labels as Kiboto makes it again: an old label becomes the new one (a new one
    already there wins). The one-time move of a container made before; Docker can't relabel in place."""
    moves = _label_moves()
    labels = dict(labels or {})
    out = {k: v for k, v in labels.items() if k not in moves}
    for old, new in moves.items():
        if old in labels:
            out.setdefault(new, labels[old])
    return out


def is_managed(labels: dict | None) -> bool:
    """Installed by Kiboto: the label, or its old name on a container made before."""
    from backend import product

    labels = labels or {}
    return labels.get(product.MANAGED_LABEL) == "1" or labels.get(OLD_MANAGED_LABEL) == "1"


def follows_tag(labels: dict | None) -> bool:
    from backend import product

    labels = labels or {}
    return labels.get(product.FOLLOW_TAG_LABEL) == "1" or labels.get(OLD_FOLLOW_TAG_LABEL) == "1"


def made_before(name: str | None) -> bool:
    """A container Kiboto made before the rebrand: the app itself, a sidecar or a model server."""
    return str(name or "").lstrip("/").lower().startswith(OLD_NAME_START)


def app_container_names() -> tuple[str, ...]:
    """Kiboto's own container: kiboto, or a name from before the rebrand."""
    from backend import product

    return (product.CONTAINER, *OLD_APP_CONTAINER_NAMES)


def is_app_container(name: str | None) -> bool:
    return str(name or "").lstrip("/").lower() in app_container_names()


def old_env_name(name: str) -> str | None:
    """ZETTNAS_X for KIBOTO_X; None for any other name."""
    return OLD_ENV_PREFIX + name[len(ENV_PREFIX) :] if name.startswith(ENV_PREFIX) else None


@overload
def getenv(name: str) -> str | None: ...
@overload
def getenv(name: str, default: str) -> str: ...
def getenv(name: str, default: str | None = None) -> str | None:
    """os.environ.get for a KIBOTO_ variable that falls back to its ZETTNAS_ name; the new name wins."""
    if name in os.environ:
        return os.environ[name]
    old = old_env_name(name)
    if old and old in os.environ:
        return os.environ[old]
    return default


OLD_APP_PLACEHOLDER = "{{zettnas}}"  # app definitions saved before: {{kiboto}}
OLD_APP_NETWORK_FIELD = "join_zettnas_network"  # app definitions saved before: join_kiboto_network


def renamed_app(value):
    """An app definition (any JSON value) with the placeholder and key from before in Kiboto's names."""
    if isinstance(value, dict):
        return {("join_kiboto_network" if k == OLD_APP_NETWORK_FIELD else k): renamed_app(v) for k, v in value.items()}
    if isinstance(value, list):
        return [renamed_app(v) for v in value]
    if isinstance(value, str):
        return value.replace(OLD_APP_PLACEHOLDER, "{{kiboto}}")
    return value


def rename_app_files(data_dir: str, write_json) -> int:
    """Sideloaded apps and cached catalogs saved before the rebrand, renamed where they are stored,
    with `write_json` (fsutil.atomic_write_json: this module imports nothing of Kiboto's, since
    settings imports it). Returns how many files changed."""
    import glob
    import json

    changed = 0
    paths = [
        os.path.join(data_dir, "sideloaded_apps.json"),
        *glob.glob(os.path.join(data_dir, "catalog_cache", "*.json")),
    ]
    for path in paths:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        new = renamed_app(data)
        if new != data:
            write_json(path, new)
            changed += 1
    return changed


def _renamed_text(value: str) -> str:
    return (
        value.replace(OLD_CATALOG_NAME, "Kiboto Curated Suite")
        .replace(OLD_CATALOG_DESCRIPTION, "Hand-crafted, tested homelab stacks built directly into Kiboto.")
        .replace(OLD_SHARE_COMMENT, "Kiboto Primary Storage Pool")
        .replace(OLD_SFTP_BANNER, "Welcome to Kiboto Secure SFTP Storage")
    )


def _renamed_texts(value):
    if isinstance(value, dict):
        return {k: _renamed_texts(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_renamed_texts(v) for v in value]
    return _renamed_text(value) if isinstance(value, str) else value


def rename_default_texts(data_dir: str, write_json) -> int:
    """The built-in catalog's name and description, the first share's comment and the SFTP banner
    as they were saved before the rebrand, in Kiboto's words; the Samba configuration made from
    them too. Only those exact default texts change. Returns how many files changed."""
    import json

    changed = 0
    for name in ("catalog_sources.json", os.path.join("samba", "shares.json"), os.path.join("sftp", "config.json")):
        path = os.path.join(data_dir, name)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        new = _renamed_texts(data)
        if new != data:
            write_json(path, new)
            changed += 1
    conf = os.path.join(data_dir, "samba", "smb.conf")
    try:
        with open(conf, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return changed
    if OLD_SHARE_COMMENT in text:
        st = os.stat(conf)
        tmp = conf + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text.replace(OLD_SHARE_COMMENT, "Kiboto Primary Storage Pool"))
        os.chmod(tmp, st.st_mode & 0o7777)
        os.replace(tmp, conf)
        changed += 1
    return changed


def rename_at_start(data_dir: str, write_json) -> None:
    """The one-time renames of names stored before the rebrand; each finds nothing once done."""
    rename_app_files(data_dir, write_json)
    rename_default_texts(data_dir, write_json)


def existing(folder: str, name: str, old_name: str) -> str:
    """`folder/name`, or `folder/old_name` while only the old one is there (not renamed yet)."""
    new = os.path.join(folder, name)
    old = os.path.join(folder, old_name)
    return old if not os.path.lexists(new) and os.path.lexists(old) else new


def moved(folder: str, name: str, old_name: str) -> str:
    """`folder/name`, renaming a file or folder of the old name to it first when only that is there.
    Where the rename is refused, the old one is used where it is."""
    new = os.path.join(folder, name)
    old = os.path.join(folder, old_name)
    if not os.path.lexists(new) and os.path.lexists(old):
        try:
            os.rename(old, new)
        except OSError:
            return old
    return new


def is_old_settings_export(name: str) -> bool:
    return name.startswith(OLD_EXPORT_PREFIX) and name.endswith(OLD_SETTINGS_EXT)


def rename_index_models(conn, lexical: str, unified: str) -> int:
    """The search index's model ids from before the rebrand, renamed in its rows; the partial index
    whose condition named the old id is dropped, so the schema makes it again with the new one.
    Tables are looked up first (the index may be SQLCipher, whose errors are its own). Returns
    how many rows changed."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    changed = 0
    for table in ("indexed_files", "document_chunks"):
        if table not in tables:
            continue
        for old, new in ((OLD_LEXICAL_MODEL, lexical), (OLD_UNIFIED_MODEL, unified)):
            cur = conn.execute(f"UPDATE {table} SET embedding_model = ? WHERE embedding_model = ?", (new, old))  # noqa: S608
            changed += max(cur.rowcount, 0)
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_files_fallback_vectors'"
    ).fetchone()
    if row and OLD_LEXICAL_MODEL in str(row[0] or ""):
        conn.execute("DROP INDEX idx_files_fallback_vectors")
    return changed


def adopt_zfs_marks(run, name_prop: str, hold: str) -> int:
    """ZFS snapshots marked before the rebrand take Kiboto's marks, as root (the boot unit on Kiboto
    OS, Kiboto itself where it is root): the snapshot's own name moves to `name_prop`, and a locked
    snapshot gets `hold` before the old hold is released, so it is never without one. `run(argv)`
    returns (code, stdout, stderr). Returns how many marks moved."""
    code, out, _ = run(["zfs", "list", "-H", "-t", "snapshot", "-o", f"name,{OLD_ZFS_NAME_PROP},{name_prop}"])
    if code:
        return 0
    moved, snaps = 0, []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        snaps.append(parts[0])
        if parts[1] not in ("", "-") and parts[2] in ("", "-"):
            if run(["zfs", "set", f"{name_prop}={parts[1]}", parts[0]])[0] == 0:
                run(["zfs", "inherit", OLD_ZFS_NAME_PROP, parts[0]])
                moved += 1
    if not snaps:
        return moved
    code, out, _ = run(["zfs", "holds", "-H", *snaps])
    for line in out.splitlines() if code == 0 else []:
        parts = line.split("\t")
        if len(parts) >= 2 and parts[1] == OLD_ZFS_HOLD:
            if run(["zfs", "hold", hold, parts[0]])[0] == 0:  # never released before the new hold is there
                run(["zfs", "release", OLD_ZFS_HOLD, parts[0]])
                moved += 1
    return moved
