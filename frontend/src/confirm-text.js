// What the server-required confirmation asks, in the person's language (NUX-2). The server
// sends the action and its target (backend/confirmations.py); its English summary is only the
// fallback for an action this list doesn't know yet.
import { t } from './i18n.js';

// action -> [English title (the button reads like it), English question, destructive]
const ACTIONS = {
  'fs.trash.empty': ['Empty Trash', "Permanently delete everything in Trash? This can't be undone.", true],
  'storage.pool.create': [
    'Create the pool',
    'Create a storage pool? Everything on the selected disks is erased.',
    true,
  ],
  'storage.pool.delete': ['Delete the pool', 'Delete the storage pool {target}? Its data is lost.', true],
  'storage.pool.erase': [
    'Delete and erase',
    'Delete the storage pool {target} and erase its drives? Everything on them is lost.',
    true,
  ],
  'storage.drive.erase': ['Erase the drive', 'Erase {target}? Everything on it is gone for good.', true],
  'storage.drive.detach': [
    'Spin down and detach',
    'Spin down and detach {target} from the kernel so it can be pulled safely?',
    false,
  ],
  'storage.drive.out_of_use': ['Take it out of use', 'Take {target} out of use?', false],
  'storage.drive.replace': [
    'Replace the drive',
    'Rebuild storage pool {target} onto the new drive? Keep the server on until it has finished.',
    true,
  ],
  'storage.drive.copy_to_spare': [
    'Copy to the spare',
    'Copy the failing drive {target}? The pool keeps its copies while it runs. Keep the server on until it has finished.',
    false,
  ],
  'storage.drive.copy_to_spare_auto': [
    'Turn it on',
    'Let Kiboto copy a drive that needs attention now onto a spare that passed its check, by itself? The copy keeps both drives busy for hours.',
    false,
  ],
  'storage.pool.grow': [
    'Add the drive',
    'Add the chosen drives to storage pool {target}? The pool stays in use while it copies onto them.',
    false,
  ],
  'storage.system_disk_move': [
    'Move them',
    'Move the virtual machines, installer images and apps kept on the system disk to storage pool {target}? Each app stops while its folder moves.',
    false,
  ],
  'storage.pool.lock': [
    'Lock the pool',
    'Lock storage pool {target}? Its shares will be unmounted until you unlock it again.',
    true,
  ],
  'storage.pool.rotate_key': [
    'Rotate recovery key',
    'Generate a new recovery key for storage pool {target}? Write the new key down; the old one will stop working.',
    true,
  ],
  'storage.pool.aux_add': [
    'Add auxiliary drive',
    'Add the chosen empty drive(s) as cache, write log, or hot spare on ZFS pool {target}?',
    false,
  ],
  'storage.pool.aux_remove': [
    'Remove auxiliary drive',
    'Remove this cache, write log, or hot spare drive from ZFS pool {target}?',
    true,
  ],
  'storage.pool.btrfs_balance': [
    'Balance Btrfs pool',
    'Run a Btrfs balance on storage pool {target}? Chunks will be reorganized in the background while the pool stays in use.',
    false,
  ],
  'storage.snapshot.delete': ['Delete the snapshot', 'Delete the snapshot {target}?', true],
  'share.delete': ['Delete the share', 'Delete the share {target}?', true],
  'users.delete': ['Delete the account', 'Delete the account {target}?', true],
  'users.delete_files': [
    'Delete account and files',
    "Delete the account {target} and all their files? This can't be undone.",
    true,
  ],
  'users.erase_data': ['Erase their data', 'Erase the chats, Kib log and search data of {target}?', true],
  'users.export_data': [
    'Download their data',
    'Download the chats, Kib log and search data of {target}? They are told.',
    false,
  ],
  'docker.container.delete': ['Delete the app', 'Delete the container {target}?', true],
  'docker.stack.remove': ['Remove the app', 'Remove {target} and all its parts? A backup of it is kept first.', true],
  'vm.delete': ['Delete the VM', 'Delete the virtual machine {target}?', true],
  'vm.restore': [
    'Restore the backup',
    'Restore the backup {target}? The machine’s disks and settings are replaced by the backup’s.',
    true,
  ],
  'vm.place_top': [
    "Move the machines' folder",
    "Move the machines' folder into a dataset of its own? Every machine must stay off while their disks are copied, and the pool needs room for a second copy. The old folder is kept until you delete it under Kept copies.",
    false,
  ],
  'vm.plan_restore': [
    'Restore the copy',
    'Restore a machine from a copy of the backup plan {target}? Restored over a machine, its disks and settings are replaced; its old disks are kept until its next good backup.',
    true,
  ],
  'backup.delete': ['Delete the backup', 'Delete the backup {target}?', true],
  'storage.kept_copy.delete': ['Delete the copy', "Delete this kept copy for good? It can't be brought back.", true],
  'system.restore': [
    'Restore settings',
    'Restore the system settings from a backup? They replace the current ones.',
    true,
  ],
  'offsite.restore_all': [
    'Bring back the files',
    'Put every folder of backup {target} back where it was? Files that are already there stay as they are.',
    false,
  ],
  'system.apply_restore': [
    'Restart and apply',
    'Restart Kiboto now and apply the settings backup that is waiting? It replaces people, passwords, two-step sign-in, shares and cloud keys with the ones in it. What was changed since the backup was made is lost. Everyone signs in again.',
    true,
  ],
  'system.reboot': ['Restart the server', 'Restart the server now?', false],
  'system.shutdown': ['Shut down', 'Shut down the server now?', false],
  'system.restart_kiboto': [
    'Restart Kiboto',
    'Restart Kiboto, not the machine? Apps, virtual machines and shared folders keep running, except WebDAV. Everyone using Kiboto is cut off until it is back.',
    false,
  ],
  'system.restart_kiboto_vms': [
    'Restart Kiboto',
    'Restart Kiboto, not the machine? These virtual machines are shut down first and started again: {target}. Apps and shared folders keep running, except WebDAV.',
    false,
  ],
  'updates.apply': ['Update now', 'Update Kiboto and restart it?', false],
  'updates.revert': ['Go back', 'Go back to the previous version of Kiboto and its data?', true],
  'ai.index.forget': ['Forget the folder', 'Delete what the AI index learned from this folder?', true],
  'ai.index.flush': [
    'Forget and start over',
    'Make Kib forget everything it knows about your files? Your files are not touched.',
    true,
  ],
  'webdav.config': ['Save WebDAV', 'Change who can reach files over WebDAV and which folder it shares?', false],
  'disk.surface_check': [
    'Check the drive',
    'Read the whole surface of drive {target}? It takes hours, and the drive stays awake and busy until it ends. Nothing is written to it.',
    false,
  ],
  'disk.burn_in': [
    'Check the drive',
    'Check drive {target} from start to end? It runs its own long self-tests and every part of it is read, which takes a day or more. The drive stays awake and busy until it ends. Nothing is written to it.',
    false,
  ],
  'disk.burn_in_erase': [
    'Check and erase',
    'Check drive {target} and erase it? Everything on it is overwritten by the check, for good. It takes days, and the drive stays awake and busy until it ends.',
    true,
  ],
  'docker.prune.volumes': [
    'Delete unused volumes',
    "Delete every Docker volume that no app uses? What is in them is lost. This can't be undone.",
    true,
  ],
  'replication.forget_host': [
    'Forget the old key',
    'Forget the identity Kiboto remembered for the other machine of copy {target}? The next run trusts the key that machine shows then. Do this only when you know it was reinstalled.',
    true,
  ],
  'iscsi.enable': [
    'Turn on iSCSI',
    'Offer disks to other computers on your network? Each disk needs its user name and password.',
    false,
  ],
  'iscsi.save': [
    'Save the disk',
    'Save this disk? The service restarts, so a computer that is using a disk is cut off for a moment.',
    false,
  ],
  'iscsi.delete': [
    'Remove the disk',
    'Remove this disk from the list? Its file stays in its folder, and the computer that uses it can no longer reach it.',
    true,
  ],
  'tiering.enable': [
    'Move old files',
    'Move the files of {target} that nobody has opened for a long time to the slower drives, at night? Kiboto first watches the folder for that long, and a file that has moved stays there.',
    false,
  ],
  'tiering.merge': [
    'Make it a merged folder',
    'Make {target} a merged folder and move its old files to the slower pool at night? Its own files move to a hidden folder on the same pool, and the folder is away for a few seconds. Snapshots of it then hold only the files still on the fast pool.',
    false,
  ],
  'tiering.run': [
    'Move now',
    'Move the old files of {target} to the slower drives now? The drives wake up for it.',
    false,
  ],
  'security.rotate_key': [
    'Replace the key',
    'Replace the secret key? Everyone signs in to WebDAV and two-factor again.',
    true,
  ],
  'docker.container.recreate.elevated': [
    'Give host access',
    'Recreate the container {target} with access to the host system?',
    false,
  ],
  'docker.stack.apply.elevated': [
    'Give host access',
    'Apply the stack {target}? Its file gives containers access to the host system.',
    false,
  ],
  'ai.read_sleeping': [
    'Read sleeping drives',
    'Let Kib read folders on sleeping drives? They spin up for it, now and for every later reading while this is on.',
    false,
  ],
  'disk.wake': [
    'Wake the drive',
    'Wake the sleeping drive {target}? It spins up now and goes back to sleep on its own later.',
    false,
  ],
  'folder.wake': [
    'Wake the disk',
    'Open {target}? Its disk is asleep: it spins up to show the folder and goes back to sleep on its own later.',
    false,
  ],
  'snapshot.rollback': [
    'Roll back',
    'Put the whole share back as it was in the snapshot {target}? How it is now is kept as a snapshot first.',
    true,
  ],
  'share.make_subvolume': [
    'Make snapshot-ready',
    'Make the share {target} snapshot-ready? Its files move into a btrfs subvolume of the same name. Close files on it first: changes saved while it runs may be lost.',
    true,
  ],
  'pool.scrub_schedule': [
    'Check monthly',
    'Check the pool {target} for errors once a month? Its disks spin up for the check.',
    false,
  ],
  'security.advisor_fix': [
    'Apply the fix',
    'Apply the Security Advisor fix "{target}"? People may lose access they had before.',
    false,
  ],
  'hardware.helper': [
    'Turn on the helper',
    'Move the fan and button hardware access into {target}, a small container with no network that alone opens /dev/mem? The next update takes that access away from Kiboto itself.',
    false,
  ],
  'network.snmp': [
    'Turn on',
    'Let monitoring tools read how this Kiboto is doing over SNMP v3 on {target}? Only someone with the user name and both passwords gets an answer.',
    false,
  ],
  'system.host_set': [
    'Install',
    'Bring the kernel, ZFS and Docker of {target} to the versions this Kiboto was tested with? Apps keep running; a new kernel takes effect at the next restart.',
    false,
  ],
  'system.boot_delete': [
    'Delete the copy',
    'Delete this copy of the system ({target})? You can no longer start from it; the space it holds on to comes free.',
    true,
  ],
  'system.disk_clean': [
    'Clean up',
    'Remove installed update packages, old system logs and old versions from the system disk? They do not come back. Files, apps, settings and the versions to go back to stay.',
    false,
  ],
  'system.disk_add': [
    'Add second system disk',
    'Erase the disk with the serial number {target} and use it as the second system disk? Everything on it goes and does not come back.',
    true,
  ],
  'system.disk_remove': [
    'Remove system disk',
    'Take the disk with the serial number {target} away from the system and empty it? Kiboto goes on with the other one.',
    true,
  ],
  'system.disk_move': [
    'Move Kiboto to this disk',
    'Erase the disk with the serial number {target}, copy Kiboto to it and restart the machine from it? Everything on that disk goes and does not come back; the disk Kiboto is on now stays as it is.',
    true,
  ],
  'system.disk_stop': [
    'Stop moving Kiboto',
    'Stop moving Kiboto to {target}? Erase the unfinished copy on that disk if it is safe. Keep the original system disk.',
    true,
  ],
  'system.reset': [
    'Reset settings',
    'Set the settings of this machine to new and restart it? People, the list of apps, settings, history and saved versions of the system go; files on the storage pools stay.',
    true,
  ],
  'system.disk_leave': [
    'Continue with one disk',
    'Go on with the system disk that works? Kiboto stops asking for a second one; nothing is erased.',
    false,
  ],
  'system.boot_promote': [
    'Make permanent',
    'Make this copy of the system ({target}) the main system at the next start? The accounts, what each may open and the settings go back to how they were then, and everyone signs in again.',
    false,
  ],
  'system.boot_bring_back': [
    'Bring back',
    'Move the private folders this copy of the system ({target}) holds into the running system, each into its empty place? Nothing is copied or deleted.',
    false,
  ],
  'system.debian_updates': [
    'Install',
    "Install Debian's waiting updates on {target}? A copy of the system is kept first, ZFS stays at its tested version, and Kiboto does not restart the machine.",
    false,
  ],
  'system.security_off': [
    'Turn off',
    "Stop installing Debian's security fixes by themselves on {target}? The kernel and Docker are held again, and keeping the machine safe is left to you.",
    false,
  ],
  'system.new_recovery_key': [
    'Make a new key',
    'Make a new recovery key for {target}? The recovery key you wrote down before stops working.',
    false,
  ],
  'system.replace_data_key': [
    'Replace the key',
    'Replace the data key of {target} everywhere? Kiboto starts again, the AI chats and search index are encrypted again under a new key, the encrypted pools and their settings copies take it, and you write down a new recovery key. The recovery key of before still opens copies made before.',
    false,
  ],
  'system.ssh_passwords_on': [
    'Turn on',
    "Let a password sign in to {target} over SSH again, root's too? Anyone on the network who knows or guesses a password can then try it.",
    false,
  ],
  'system.ssh_on': [
    'Turn on',
    'Let people sign in to the command line of {target} over the network (SSH)? Anyone with an account on the machine and its password or key gets in.',
    false,
  ],
  'network.cast': [
    'Turn on',
    'Let Kiboto look for TVs and speakers on the home network, so films can be sent to them? The TV then fetches the film from this Kiboto over the home network.',
    false,
  ],
  'network.dlna': [
    'Turn on',
    'Turn on the media server for TVs and consoles at home? Every device on the home network can see and play the folders you pick, without signing in.',
    false,
  ],
  'network.dlna_folders': [
    'Show to TVs',
    'Show {target} to TVs and consoles at home? Every device on the home network can see and play the films in it, without signing in.',
    false,
  ],
  'network.nas_name': [
    'Turn on',
    "Let this Kiboto answer to {target} on the home network? A small helper on the host's network does it and only answers name lookups.",
    false,
  ],
  'vm.console_shares': [
    'Allow links',
    "Allow console share links? Whoever gets one sees, or uses, one machine's screen for up to 24 hours from the home network or the tailnet.",
    false,
  ],
  'vm.desktop': [
    'Turn on',
    "Start {target}, Apache Guacamole's remote desktop service, in a container that only Kiboto can reach? Machines with a remote desktop server (RDP) can then be opened with sound.",
    false,
  ],
  'apps.access_public': [
    'Give it a public link',
    "Give {target} a public link? Anyone on the internet who has it sees Kiboto's sign-in first; only the people you allow get in.",
    true,
  ],
  'apps.weakness_scan': [
    'Turn on the scan',
    "Download Trivy ({target}) and its weakness database, then read every app's image once to list its software? The database is downloaded again once a day.",
    false,
  ],
  'watch.outside': [
    'Let them join',
    "Let people outside join watch together for {target}? Anyone on the internet with the session's link can watch this film and chat until the session ends, 24 hours at most.",
    false,
  ],
  'apps.weakness_java': [
    'Add the Java database',
    "Also download Trivy's Java database? It adds about 1 GB, 1.6 GB on disk, downloaded again when there is a newer one.",
    false,
  ],
  'security.malware_scan': [
    'Turn on the scan',
    'Start ClamAV in {target} to scan files that arrive from outside? It needs about 1.5 GB of memory, briefly up to 3 GB, and downloads its signatures first.',
    false,
  ],
  'security.malware_restore': [
    'Restore it',
    'Put {target} back where it came from although ClamAV flagged it as malware?',
    true,
  ],
  'security.malware_delete': ['Delete it', 'Delete {target} from quarantine for good?', true],
  'users.family_signin': [
    'Turn on family sign-in',
    'Start Pocket ID in {target}, give it an https address in your tailnet and an account for each Kiboto user, so the family can sign in to apps with a passkey?',
    false,
  ],
  'users.family_signin_app': [
    'Connect the app',
    'Let the family sign in to {target} with Pocket ID? A client secret for it is shown once.',
    false,
  ],
  'ha.pair': [
    'Pair as the second NAS',
    "Make this Kiboto the second NAS of the one at {target}? It can then keep a copy of that one's folders, people and settings and take over for it.",
    false,
  ],
  'ha.folders': [
    'Keep these folders',
    "Keep a copy of these folders of the first NAS on this Kiboto: {target}? They are fetched every night into shared folders of the same names here. Files of this Kiboto's own are left alone.",
    false,
  ],
  'ha.takeover': [
    'Take over',
    'Take over for {target}? This Kiboto takes its people, their access to the kept folders and its name, and restarts. The people this Kiboto has now are replaced (they are saved first). You sign in again with an account of {target}.',
    true,
  ],
  'ha.takeover_anyway': [
    'Take over anyway',
    'Take over although {target} still answers? Two boxes may answer to one name until it is turned off. This Kiboto takes its people, their access to the kept folders and its name, and restarts.',
    true,
  ],
  'ha.take_back': [
    'Take the name back',
    'Should this Kiboto answer to its name again? The second NAS stops. What changed on the second NAS meanwhile is not copied back.',
    false,
  ],
  'ha.take_back_anyway': [
    'Take it back anyway',
    'Take the name back although the second NAS does not answer? It may still answer to the name until it is turned off or unpaired.',
    true,
  ],
  'ha.app_add': [
    'Add the app',
    "Set {target} up on this Kiboto and start it? It uses this Kiboto's copy of its folders, as they were at the last fetch. If a part of it does not come up, everything is taken back.",
    false,
  ],
  'ha.unpair': [
    'Unpair',
    'Unpair this Kiboto from the other one? Neither stands in for the other any more; what was copied stays where it is.',
    true,
  ],
  'fleet.pair': [
    'Pair the boxes',
    "Pair with the Kiboto box at {target}? Each box then sees the other's name, version, free space and backups.",
    false,
  ],
  'boxes.give_manage': [
    'Allow that box',
    'Let {target} see this box’s health or manage it from there? People linked from that box then act here with their own accounts on this box, never with passwords, people, encryption keys or storage that can be erased.',
    false,
  ],
  'boxes.app_stop': [
    'Stop the app',
    'Stop the app {target} on that box? People using it there lose it until it starts again.',
    true,
  ],
  'boxes.app_update': [
    'Update the app',
    'Update the app {target} on that box? Its folders are kept first and it goes back when the new version does not hold up.',
    false,
  ],
  'boxes.vm_shutdown': [
    'Shut down',
    'Shut down the machine {target} on that box? The system inside is asked to shut down.',
    true,
  ],
  'boxes.vm_force': [
    'Do it now',
    'Restart or turn off the machine {target} on that box at once? Unsaved work inside it is lost.',
    true,
  ],
  'boxes.kiboto_update': [
    'Update Kiboto',
    'Update Kiboto on {target}? It restarts when the new version is ready, and goes back by itself when the new version does not hold up.',
    false,
  ],
  'boxes.power_restart': [
    'Restart the box',
    'Restart {target}? Its apps, machines and files are away for a few minutes.',
    true,
  ],
  'boxes.power_shutdown': [
    'Shut down the box',
    'Shut down {target}? It stays off until its power button is pressed or it is woken from here.',
    true,
  ],
  'boxes.drive_test': [
    'Run the self-test',
    'Run a short self-test on the drive {target}? It takes about two minutes, and a sleeping drive wakes up for it.',
    false,
  ],
  'boxes.pool_scrub': [
    'Check the pool',
    'Check every block of the pool {target}? The pool is slower until the check ends, which can take hours.',
    false,
  ],
  'boxes.update_all': [
    'Update them all',
    'Update Kiboto on {target}, one box at a time? The next starts only after the one before is back and passed its checks.',
    false,
  ],
  'fleet.offer_space': [
    'Give backup space',
    'Let {target} back up to this box? Its backups are append-only and encrypted with its own key; they use space here.',
    false,
  ],
  'network.family_invite': [
    'Send an invite',
    'Invite {target} to reach this NAS from anywhere through their own Tailscale account? They see only this NAS and still sign in to Kiboto.',
    false,
  ],
  'network.publish_app': [
    'Put it on the internet',
    "Put {target} on the internet through Tailscale Funnel, behind Kiboto's sign-in? Anyone with its address sees Kiboto's sign-in first; only administrators get in until you choose who can open it.",
    true,
  ],
  'network.public_links': [
    'Publish share links',
    'Let anyone who has a share link open it from the internet, through Tailscale Funnel on port {target}? Only share links are reachable that way; the rest of the NAS stays private.',
    false,
  ],
  'network.public_links_move_immich': [
    'Publish and move Immich',
    'Publish share links, and move Immich to {target}? Share links need the port Immich’s secure address uses now, and a port on the internet must carry nothing else. Phones and browsers that open Immich at the old address need the new one. If the family signs in to Immich with one account, Kiboto connects it again at the new address and shows the addresses to add in your sign-in provider.',
  ],
  'network.family_portal': [
    'Put the family portal online',
    'Put the family portal on the internet at {target}? People you allow can open their own files and photos there with a passkey. Nothing else of the NAS is reachable that way.',
    false,
  ],
  'network.family_portal_move_immich': [
    'Put it online and move Immich',
    'Put the family portal on the internet, and move Immich to {target}? The portal needs the port Immich’s secure address uses now, and a port on the internet must carry nothing else. Phones and browsers that open Immich at the old address need the new one.',
  ],
  'netboot.arm': [
    'Ready the PC',
    'Ready {target} to start from the network once, in the next 30 minutes? At the PC, choose network boot in its start menu. Its own installer asks which disk to use before anything is written.',
  ],
  'network.headscale_on': [
    'Start your own Headscale server',
    'Start this NAS’s own remote access server in {target}? It is a container on this NAS’s own network that answers on ports 443 and 3478, with a Let’s Encrypt certificate for your Dynamic DNS name. Nothing is opened to the internet until you forward those ports and allow them in the firewall.',
  ],
  'network.netbird_install': [
    'Start NetBird',
    'Start NetBird in {target}, a container on this NAS’s own network that may change its network settings? NetBird needs that to connect your devices. Nothing is opened on your router.',
  ],
  'network.tailscale_install': [
    'Start Tailscale',
    'Start Tailscale in {target}, a container on this NAS’s own network that may change its network settings? Tailscale needs that to connect your devices. Nothing is opened on your router.',
  ],
};

const key = (action) => action.replace(/[^a-z0-9]+/gi, '_');

/** The confirm dialog for a 428 "confirmation_required" answer: title, message, options. */
export function confirmTextFor(info = {}) {
  const action = String(info.action || '');
  const target = String(info.target || '');
  const known = ACTIONS[action];
  if (!known) {
    const summary = String(info.summary || '').trim();
    return {
      title: t('confirm.title', 'Confirm action'),
      msg: summary ? `${summary}?` : t('confirm.cannot_undo', "This can't be undone. Continue?"),
      options: {},
    };
  }
  const [title, msg, destructive] = known;
  const k = key(action);
  return {
    title: t(`confirm.${k}.title`, title),
    msg: t(`confirm.${k}.msg`, msg, { target }),
    options: { destructive, okText: t(`confirm.${k}.title`, title), allowHtml: false },
  };
}
