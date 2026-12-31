"""
Destructive-action standard: server-issued confirm tokens plus an audit entry.

Endpoints that delete, format, wipe, restore over, power off or update declare
`Depends(require_confirmation("<action>"))`. A request without a valid
X-Confirm-Token header gets 428 `confirmation_required` with a summary; the
web UI asks the user, fetches a token from POST /api/confirmations and repeats
the request. A token is single use, lasts 2 minutes, and is bound to the user,
the action and its target (the route's path parameters). Every confirmed
action is written to the security audit log.

Scripts using API tokens follow the same two steps, which keeps one stray
request (or an AI tool call) from wiping data on its own.
"""

import logging
import secrets
import threading
import time
from typing import Any, Optional

from fastapi import Depends, Request

from backend.auth import AuthenticatedPrincipal, client_ip, get_current_principal
from backend.ignored_errors import ignored

logger = logging.getLogger("Kiboto")

TOKEN_TTL_SECS = 120
_MAX_PENDING = 1000

# action -> what the user is asked (target is filled in from path parameters)
ACTIONS: dict[str, str] = {
    "fs.trash.empty": "Permanently delete everything in the trash",
    "storage.pool.create": "Create a storage pool, erasing the selected disks",
    "storage.pool.delete": "Disconnect storage pool {target}",
    "storage.pool.erase": "Delete storage pool {target} and erase its drives. Everything on them is lost",
    "storage.drive.replace": "Replace a drive of storage pool {target}. The pool rebuilds onto the new drive",
    "storage.drive.detach": "Spin down and detach drive {target} from the kernel so it can be pulled safely",
    "storage.drive.out_of_use": "Take the drive {target} out of use. Its pool keeps working from its other drives until it is put back or replaced",
    "storage.drive.erase": "Erase the drive {target}. Everything on it is gone for good",
    "storage.drive.copy_to_spare": "Copy the failing drive {target}. The pool keeps its copies while it runs; keep the server on until it has finished",
    "storage.drive.copy_to_spare_auto": "Let Kiboto copy a drive that needs attention now onto a spare that passed its check, by itself. The copy keeps both drives busy for hours",
    "storage.pool.grow": "Add drives to storage pool {target}. The pool copies onto them while it stays in use",
    "storage.system_disk_move": "Move the virtual machines, installer images and apps kept on the system disk to the pool {target}",
    "storage.pool.lock": "Lock encrypted storage pool {target} and unmount its shares",
    "storage.pool.rotate_key": "Rotate the recovery key for encrypted storage pool {target}",
    "storage.pool.aux_add": "Add a cache, write log, or hot spare drive to ZFS pool {target}",
    "storage.pool.aux_remove": "Remove an auxiliary drive from ZFS pool {target}",
    "storage.pool.btrfs_balance": "Run a Btrfs balance on storage pool {target} to reclaim fragmented space",
    "storage.snapshot.delete": "Delete snapshot {target}",
    "share.delete": "Delete share {target}",
    "users.delete": "Delete user {target}",
    "users.delete_files": "Delete user {target} and all their files. This can't be undone",
    "users.erase_data": "Erase the chats, Kib log and search data of user {target}",
    "users.export_data": "Download the chats, Kib log and search data of user {target}. They are told",
    "docker.container.delete": "Delete container {target}",
    "docker.prune.volumes": "Delete every Docker volume that no app uses. What is in them is lost",
    "vm.delete": "Delete virtual machine {target}",
    "vm.restore": "Restore backup {target} over its virtual machine, replacing its disks and settings",
    "vm.place_top": "Move the machines' folder into a dataset of its own. Every machine must stay off while their disks are copied",
    "vm.plan_restore": "Restore a machine from the copies of backup plan {target}; over a machine, its disks are set aside",
    "backup.delete": "Delete backup {target}",
    "system.restore": "Restore system settings from a backup, replacing the current ones",
    "system.apply_restore": "Restart Kiboto now and apply the settings backup that is waiting. It replaces people, passwords, shares and cloud keys",
    "offsite.restore_all": "Put every folder of backup {target} back where it was. Files that are already there stay as they are",
    "system.reboot": "Reboot the server",
    "system.shutdown": "Shut down the server",
    "system.restart_kiboto": "Restart Kiboto, not the machine. Apps, virtual machines and shared folders keep running, except WebDAV",
    "system.restart_kiboto_vms": "Restart Kiboto, not the machine. These virtual machines are shut down first and started again: {target}",
    "updates.apply": "Update Kiboto and restart it",
    "updates.revert": "Revert Kiboto to the previous version and its data",
    "ai.index.forget": "Delete what the AI index learned from a folder",
    "ai.index.flush": "Make Kib forget everything it knows about your files. The files are not touched",
    "webdav.config": "Change who can reach files over WebDAV and which folder it shares",
    "replication.forget_host": "Forget the identity Kiboto remembered for the other machine of copy {target}. The next run trusts the key that machine shows then: do this only when you know it was reinstalled",
    "iscsi.enable": "Offer disks to other computers on your network over iSCSI. Each disk needs its user name and password",
    "iscsi.save": "Save this disk. The iSCSI service restarts, so a computer that is using a disk is cut off for a moment",
    "iscsi.delete": "Remove this disk from the list. Its file stays in its folder, and the computer that uses it can no longer reach it",
    "tiering.enable": "Move the files of {target} that nobody has opened for a long time to the hard drives, at night. Kiboto first watches the folder for that long, and a file that has moved stays on the hard drives",
    "tiering.merge": "Make {target} a merged folder and move its old files to the slower pool at night. Its own files move to a hidden folder on the same pool, and the folder is away for a few seconds. Snapshots of it then hold only the files still on the fast pool",
    "tiering.run": "Move the old files of {target} to the hard drives now. The hard drives wake up for it",
    "security.rotate_key": "Replace the install's secret key; everyone signs in to WebDAV and two-factor again",
    "docker.container.recreate.elevated": "Recreate container {target} with access to the host system",
    "docker.stack.apply.elevated": "Apply the stack {target}, whose file gives containers access to the host system",
    "docker.stack.remove": "Remove the app {target} and all its parts",
    "ai.read_sleeping": "Let Kib read folders on sleeping drives. They spin up for it, and for every later reading while this is on",
    "disk.surface_check": "Read the whole surface of drive {target}. It takes hours and the drive stays awake and busy until it ends. Nothing is written to it",
    "disk.burn_in": "Check drive {target} from start to end: its own long self-tests and a read of its whole surface. It takes a day or more and the drive stays awake and busy until it ends. Nothing is written to it",
    "disk.burn_in_erase": "Check drive {target} and erase it: everything on it is overwritten by the check's write pass. It takes days and the drive stays awake and busy until it ends",
    "disk.wake": "Wake sleeping drive {target}. It spins up now and goes back to sleep on its own later",
    "folder.wake": "Open {target}: its disk is asleep and spins up to show it, then goes back to sleep on its own later",
    "snapshot.rollback": "Put the whole share back as it was in snapshot {target}. How it is now is kept as a snapshot first",
    "storage.kept_copy.delete": "Delete this kept copy for good. It can't be brought back",
    "share.make_subvolume": "Make share {target} snapshot-ready: its files move into a btrfs subvolume of the same name. Close files on it first; changes saved while it runs may be lost",
    "pool.scrub_schedule": "Check pool {target} for errors once a month. Its disks spin up for the check",
    "security.advisor_fix": "Apply the Security Advisor fix '{target}'. People may lose access they had before",
    "network.public_links": "Let anyone who has a share link open it from the internet, through Tailscale Funnel on port {target}. Only share links are reachable that way; the rest of the NAS stays private",
    "network.public_links_move_immich": "Publish share links, and move Immich to {target}. Share links need the port Immich's secure address uses now, and a port on the internet must carry nothing else. Phones and browsers that open Immich at the old address need the new one",
    "network.family_portal": "Put the family portal on the internet at {target}. People you allow can open their own files and photos there with a passkey; nothing else of the NAS is reachable that way",
    "network.family_portal_move_immich": "Put the family portal on the internet, and move Immich to {target}. The portal needs the port Immich's secure address uses now, and a port on the internet must carry nothing else",
    "netboot.arm": "Ready {target} to start from the network once, in the next 30 minutes. At the PC, choose network boot in its start menu; its own installer asks which disk to use before anything is written",
    "network.headscale_on": "Start this NAS's own remote access server in {target}: a container on this NAS's own network that answers on ports 443 and 3478, with a Let's Encrypt certificate for your Dynamic DNS name. Nothing is opened to the internet until you forward those ports and allow them in the firewall",
    "network.netbird_install": "Start NetBird in {target}, a container on this NAS's own network that may change its network settings. NetBird needs that to connect your devices; nothing is opened on your router",
    "network.tailscale_install": "Start Tailscale in {target}, a container on this NAS's own network that may change its network settings. Tailscale needs that to connect your devices; nothing is opened on your router",
    "security.malware_scan": "Start ClamAV in {target} to scan files that arrive from outside. It needs about 1.5 GB of memory, briefly up to 3 GB, and downloads its signatures first",
    "security.malware_restore": "Put {target} back where it came from although ClamAV flagged it as malware",
    "security.malware_delete": "Delete {target} from quarantine for good",
    "users.family_signin": "Start Pocket ID in {target}, give it an https address in your tailnet and an account for each Kiboto user, so the family can sign in to apps with a passkey",
    "users.family_signin_app": "Let the family sign in to {target} with Pocket ID; a client secret for it is shown once",
    "ha.pair": "Make this NAS the second NAS of the one at {target}. It can then keep a copy of that NAS's folders, people and settings and take over for it",
    "ha.folders": "Keep a copy of these folders of the first NAS on this NAS: {target}. They are fetched every night into shared folders of the same names here. Files of this NAS's own are left alone",
    "ha.takeover": "Take over for {target}: this NAS takes its people, their access to the kept folders and its name, and restarts. The people this NAS has now are replaced (they are saved first). You sign in again with an account of {target}",
    "ha.takeover_anyway": "Take over although {target} still answers: two boxes may answer to one name until it is turned off. This NAS takes its people, their access to the kept folders and its name, and restarts",
    "ha.take_back": "This NAS answers to its name again and the second NAS stops. What changed on the second NAS meanwhile is not copied back",
    "ha.take_back_anyway": "Take the name back although the second NAS does not answer: it may still answer to the name until it is turned off or unpaired",
    "ha.app_add": "Set the app {target} of the first NAS up on this NAS and start it. It uses this NAS's copy of its folders, as they were at the last fetch",
    "ha.unpair": "Unpair this NAS from the other one. Neither stands in for the other any more; what was copied stays where it is",
    "fleet.pair": "Pair with the Kiboto box at {target}. Each box then sees the other's name, version, free space and backups",
    "boxes.give_manage": "Let {target} see this box's health or manage it from there. People linked from that box then act here with their own accounts on this box, never with passwords, people, encryption keys or storage that can be erased",
    "boxes.app_stop": "Stop the app {target} on that box. People using it there lose it until it starts again",
    "boxes.app_update": "Update the app {target} on that box. Its folders are kept first and it goes back when the new version does not hold up",
    "boxes.vm_shutdown": "Shut down the machine {target} on that box. The system inside is asked to shut down",
    "boxes.vm_force": "Restart or turn off the machine {target} on that box at once. Unsaved work inside it is lost",
    "boxes.kiboto_update": "Update Kiboto on {target}. It restarts when the new version is ready, and goes back by itself when the new version does not hold up",
    "boxes.power_restart": "Restart {target}. Its apps, machines and files are away for a few minutes",
    "boxes.power_shutdown": "Shut down {target}. It stays off until its power button is pressed or it is woken from here",
    "boxes.drive_test": "Run a short self-test on the drive {target}. It takes about two minutes, and a sleeping drive wakes up for it",
    "boxes.pool_scrub": "Check every block of the pool {target}. The pool is slower until the check ends, which can take hours",
    "boxes.update_all": "Update Kiboto on {target}, one box at a time. The next starts only after the one before is back and passed its checks",
    "fleet.offer_space": "Let {target} back up to this box. Its backups are append-only and encrypted with its own key; they use space here",
    "network.family_invite": "Invite {target} to reach this NAS from anywhere through their own Tailscale account. They see only this NAS and still sign in to Kiboto",
    "network.publish_app": "Put {target} on the internet through Tailscale Funnel, behind Kiboto's sign-in. Anyone with its address sees Kiboto's sign-in first; only administrators get in until you choose who can open it",
    "hardware.helper": "Move the fan and button hardware access into {target}, a small container with no network that alone opens /dev/mem. The next update takes that access away from Kiboto itself",
    "network.snmp": "Let monitoring tools read how the NAS is doing over SNMP v3 on {target}. Only someone with the user name and both passwords gets an answer",
    "system.host_set": "Bring the kernel, ZFS and Docker of {target} to the versions this Kiboto was tested with. Apps keep running; a new kernel takes effect at the next restart",
    "system.boot_delete": "Delete the copy of the system {target}. Starting from it is no longer possible; the space it holds on to comes free",
    "system.disk_clean": "Remove installed update packages, old system logs and old versions from the system disk. They do not come back; files, apps, settings and the versions to go back to stay",
    "system.disk_add": "Erase the disk with the serial number {target} and use it as the second system disk. Everything on it goes and does not come back",
    "system.disk_remove": "Take the disk with the serial number {target} away from the system and empty it. Kiboto goes on with the other one",
    "system.disk_move": "Erase the disk with the serial number {target}, copy Kiboto to it and restart the machine from it. Everything on that disk goes and does not come back; the disk Kiboto is on now stays as it is",
    "system.disk_stop": "Stop moving Kiboto to {target}. Erase the unfinished copy on that disk if it is safe. Keep the original system disk",
    "system.reset": "Set the settings of this machine to new and restart it. The people, the list of apps, the settings, the history and the saved versions of the system go, and only a copy of the settings with its recovery key brings people and settings back; files on the storage pools stay",
    "system.disk_leave": "Go on with the system disk that works. Kiboto stops asking for a second one; nothing is erased",
    "system.boot_promote": "Make the copy of the system {target} the main system at the next start. The accounts, what each may open and the settings go back to how they were then, and everyone signs in again",
    "system.boot_bring_back": "Move the private folders the copy of the system {target} holds into the running system, each into its empty place",
    "system.debian_updates": "Install Debian's waiting updates on {target}. A copy of the system is kept first, ZFS stays at its tested version, and Kiboto does not restart the machine",
    "system.security_off": "Stop installing Debian's security fixes by themselves on {target}. The kernel and Docker are held again, and keeping the machine safe is left to you",
    "system.new_recovery_key": "Make a new recovery key for {target}. The recovery key you wrote down before stops working",
    "system.replace_data_key": "Replace the data key of {target} everywhere. Kiboto starts again, the AI chats and search index are encrypted again under a new key, the encrypted pools and their settings copies take it, and you write down a new recovery key. The recovery key of before still opens copies made before",
    "system.ssh_passwords_on": "Let a password sign in to {target} over SSH again, root's too. Anyone on the network who knows or guesses a password can then try it",
    "system.ssh_on": "Let people sign in to the command line of {target} over the network (SSH). Anyone with an account on the machine and its password or key gets in",
    "network.cast": "Let Kiboto look for TVs and speakers on the home network, so films can be sent to them",
    "network.dlna": "Turn on the media server for TVs and consoles at home. Every device on the home network can see and play the folders you pick, without signing in",
    "network.dlna_folders": "Show {target} to TVs and consoles at home. Every device on the home network can see and play the films in it, without signing in",
    "network.nas_name": "Let the NAS answer to {target} on the home network. A small helper on the host's network does it and only answers name lookups",
    "vm.console_shares": "Allow console share links. Whoever gets one sees, or uses, one machine's screen for up to 24 hours from the home network or the tailnet",
    "vm.desktop": "Start {target}, Apache Guacamole's remote desktop service, in a container that only Kiboto can reach. Machines with a remote desktop server (RDP) can then be opened with sound",
    "apps.access_public": "Give {target} a public link. Anyone on the internet who has it sees Kiboto's sign-in first; only the people you allow get in",
    "apps.weakness_scan": "Download Trivy ({target}) and its weakness database, then read every app's image once to list its software. The database is downloaded again once a day",
    "apps.weakness_java": "Also download Trivy's Java database, about 1 GB more, 1.6 GB on disk, again when there is a newer one",
    "watch.outside": "Let people outside join watch together for {target}. Anyone on the internet with the session's link can watch this film and chat until the session ends, 24 hours at most",
}

# a person's own data is downloaded or erased by a person signed in, never by an API token: no
# confirmation for these goes to a token (the routes refuse tokens too)
PERSON_ONLY = frozenset({"users.export_data", "users.erase_data"})

_pending: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


class ConfirmationRequired(Exception):
    def __init__(self, action: str, target: str, reason: str = "missing"):
        self.action = action
        self.target = target
        self.reason = reason
        super().__init__(action)

    @property
    def summary(self) -> str:
        return ACTIONS.get(self.action, self.action).format(target=self.target or "").strip()


def _owner(principal: Any) -> str:
    return str(getattr(principal, "user_id", "") or getattr(principal, "username", "") or "")


def issue(principal: Any, action: str, target: str = "") -> str:
    if action not in ACTIONS:
        raise ValueError(f"Unknown action '{action}'")
    owner = _owner(principal)
    if not owner:
        raise ValueError("Not signed in")
    now = time.time()
    token = "zcf_" + secrets.token_urlsafe(24)
    with _lock:
        for k in [k for k, v in _pending.items() if v["expires_at"] < now]:
            del _pending[k]
        if len(_pending) >= _MAX_PENDING:
            del _pending[min(_pending, key=lambda k: _pending[k]["expires_at"])]
        _pending[token] = {"owner": owner, "action": action, "target": target, "expires_at": now + TOKEN_TTL_SECS}
    return token


def consume(token: str | None, principal: Any, action: str, target: str = "") -> bool:
    if not token:
        return False
    with _lock:
        entry = _pending.pop(token, None)
    return bool(
        entry
        and entry["expires_at"] >= time.time()
        and entry["owner"] == _owner(principal)
        and entry["action"] == action
        and entry["target"] == target
    )


def target_of(request: Request) -> str:
    params = dict(request.path_params or {})
    return "/".join(str(params[k]) for k in sorted(params)) if params else ""


def require_confirmation(action: str):
    """FastAPI dependency: the request must carry a confirm token for this action and target."""
    if action not in ACTIONS:
        raise ValueError(f"Unknown action '{action}'")

    async def _dep(request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> None:
        confirm_or_raise(request, principal, action, target_of(request))

    return _dep


def confirm_or_raise(request: Request, principal: Any, action: str, target: str = "") -> None:
    """The same check for a route that needs confirming only sometimes (a drive that is asleep):
    raises ConfirmationRequired (428) unless the request carries a valid token, and audits it."""
    token = request.headers.get("x-confirm-token")
    if not consume(token, principal, action, target):
        raise ConfirmationRequired(action, target, "invalid" if token else "missing")
    try:
        from backend.users_db import log_security_event

        log_security_event(
            f"confirm.{action}",
            "success",
            actor_id=getattr(principal, "user_id", None),
            actor_username=getattr(principal, "username", None),
            actor_ip=client_ip(request),
            details={"target": target, "path": request.url.path},
        )
    except Exception:
        ignored("backend.confirmations.confirm_or_raise")


async def confirmation_required_handler(request: Request, exc: ConfirmationRequired):
    from backend.errors import error_response

    return error_response(
        428,
        exc.summary + ". Confirm to continue.",
        error="confirmation_required",
        action=exc.action,
        target=exc.target,
        summary=exc.summary,
    )
