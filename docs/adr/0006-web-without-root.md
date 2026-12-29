# ADR 0006: The web process without root, behind a host door

- **Status:** Accepted (23 Nov 2026: the owner chose group and ACL access for people's files)
- **Progress:** steps 1 (the door), 2 (the machine's settings, the network, the firewall), 3 (accounts, Samba, NFS), 4 (snapshots, scrubs, pools, shared folders, SMART self-tests, drive sleep), 5 (updates, going back, packages; the door checks an image's signature itself), 6 (the data key, fans; the front screen gets its device by group at step 9), 7 (the Docker proxy runs in the door), 8 (the door hands what Kiboto makes to the folder's people) built; step 9 is on by default since 24 Nov 2026 (the door's unit runs `web_user default` before it starts, with Kiboto stopped: at boot, after an install and after an update; root's `web_user off` is kept, `on` undoes it; going back to a version before step 9 runs it as root again) and runs on the test machine: files, uploads, the Recycle Bin, shared folders, snapshots, the data key, drive health, machine settings, the firewall, people, backups, apps and virtual machines (bridged too, on a tap device the door makes), network trials, the name service, restart and shut down, USB disks, homes and their limits, encrypted folders, cloud folders, the restore's look on the drives and the copy button work, with kernel modules, kernel settings, cgroups and set-id files closed to it; tests/test_adr6_spawns.py fails the build when a file starts more programs than its baseline
- **Date:** 2026-11-23
- **Decides:** how a machine Kiboto runs keeps a bug in the web app from becoming root on the machine

## Context

On a machine Kiboto runs, `kiboto.service` runs the whole backend as root: the web app, the API,
the file services and everything that changes the machine. A remote code execution bug in any
route is root on the machine. The build order lists this among the eight things that must be
true before strangers trust Kiboto with their only copy: "the host door accepts only a fixed list
of operations, and the web process no longer runs as root."

What the backend does today that needs root (counted on 23 Nov 2026 from the code):

| Area | What it runs or touches |
|---|---|
| Storage | `zpool`, `zfs`, `btrfs`, `mkfs.btrfs`, `mkfs.ext4`, `mount`, `umount`, `wipefs`, `mdadm`, `chattr`, `udevadm`, `blkid`, `findmnt`; quotas; raw devices for SMART (`smartctl`) and drive sleep (`hdparm`) |
| Accounts and file servers | `useradd`, `userdel`, `smbpasswd`, `smbcontrol`, `exportfs`; `/etc/samba`, the exports file |
| The machine | `hostnamectl`, `timedatectl`, `systemctl`, `systemd-run`, `networkctl`, `ip`, `nft`, `ethtool`; `/etc/systemd/network`, `/etc/hosts`, `/etc/issue.d`, `/etc/motd.d` |
| Packages and updates | `apt-get`, `dpkg`, `apt-mark`; `/opt/kiboto` (the update and the way back) |
| Hardware | `/sys/class` (fans, the RTC wake-up, LEDs), `/dev/fb0` (the front screen), USB serial and HID devices (light bar, UPS), `/dev/kvm`, `/dev/dri/renderD*` (the render group: Videos' graphics chip), `ledctl` |
| Docker | the Docker socket (root-equivalent), already behind the allow-list proxy |
| Keys | `systemd-creds` and the TPM, `/etc/kiboto/keys` |
| People's files | the Files app, uploads, WebDAV, SFTP, copies, the Recycle Bin, snapshots, the AI index, the malware scan, the ransomware guard: reading and writing files owned by many people, and handing new files to the folder's owner (`chown`) |

That is 39 system programs across about 60 modules, and about 230 system paths. Most of them sit
behind a handful of entry points (the storage adapter, `samba_host`, `host_basics`,
`net/managed`, `native_update`, `owned`), which is what makes a split possible.

## Decision (proposed)

### Two processes

- **`kiboto-door`**, a new systemd service running as root, listens on `/run/kiboto/door.sock`
  (mode 0660, group `kiboto`) and accepts connections only from the `kiboto` user (checked with
  `SO_PEERCRED`). It runs a **fixed list of operations**, each a function with typed, checked
  arguments: no shell, no free-form command, no path outside the storage folders and Kiboto's own
  data folder. The Docker allow-list proxy moves into it, since the Docker socket is root.
- **`kiboto`**, the web app and everything else, runs as the unprivileged user `kiboto`, with
  `NoNewPrivileges`, `ProtectSystem=strict` and no capabilities (the full list is under "The
  services' protections" below). It asks the door for anything
  that changes the machine.

The operations are the entry points above, not the programs: `storage.create_pool`,
`storage.import`, `storage.snapshot`, `accounts.ensure`, `samba.reload`, `network.try`,
`host.set_name`, `firewall.apply`, `update.switch`, `hardware.set_fan` and so on, about 60 in
all. Each one validates what it is given as the API does today (pool names, single names, paths
resolved inside the storage roots) and writes an audit line.

### People's files without root

The web process needs to read and write every shared folder and every person's private folder.
Two ways were weighed:

1. **Group and ACL access (chosen).** Shared folders already belong to the file server's
   group `users`; the `kiboto` user joins that group. The folder that holds the private homes gets
   a default ACL giving `kiboto` access, so the web process can enter each home while other people
   still cannot. Handing a new file to the folder's owner (today `owned.py`, a `chown`) becomes a
   door operation confined to the storage roots. Fast (no extra hop for reads and writes) and
   simple.
2. **File descriptors from the door.** The door opens each file and passes the descriptor over
   the socket (`SCM_RIGHTS`). Tighter, because the web process could not open anything by itself,
   but every file operation crosses the socket and the file code changes throughout.

Either way, a bug in the web app can still reach the data in the shared folders (it is the
program that serves them) and the operations the door offers. What it can no longer do is change
the machine outside them: install packages, read other disks, rewrite `/etc`, load modules.

### Order of work

Each step ships on its own and keeps the machine working, with the web process still root until
the last step:

1. The door's skeleton: the service, the socket, the peer check, the operation list, the audit,
   and a client the backend uses when the door is there (and calls the code directly when not:
   containers and tests).
2. The machine's settings through the door (`host_basics`, `net/managed`, the firewall).
3. Accounts and file servers (`samba_host`, the exports).
4. Storage (the storage adapter's changing calls, quotas, SMART and drive sleep).
5. Updates and packages (`native_update`, the held set).
6. Hardware (fans, the RTC, LEDs, the front screen) and keys.
7. The Docker proxy inside the door.
8. People's files: the group and ACL, the door's `chown`.
9. The switch: `kiboto.service` runs as `kiboto` with no capabilities; a test fails the build if
   the backend runs a system program outside the door.

### The services' protections (OS10-DOOR-14)

The web process's are written with the web user, in `kiboto.service.d/web-user.conf`
(`backend/services/web_user.py`; brought up to date at the door's next start on a machine set up
before):

| Directive | Why |
| --- | --- |
| `User=kiboto`, `CapabilityBoundingSet=CAP_NET_BIND_SERVICE` | no root, only the low ports (HTTPS on 443) |
| `NoNewPrivileges`, `RestrictSUIDSGID` | no rights gained through set-user-ID programs, none made |
| `ProtectKernelModules`, `ProtectKernelTunables`, `ProtectControlGroups` | the door loads modules and sets kernel settings |
| `ProtectSystem=strict` with `ReadWritePaths=` the data folder, `/mnt`, `/media`, `/run/kiboto-vms` (and the storage root where it is elsewhere) | the system is read-only to it; it writes its own data (its home too), the pools and what Kiboto mounts, and the machines' sockets |
| `PrivateTmp` | a `/tmp` of its own: nothing it leaves there is shared with another process |
| `RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK` | web, casting and mDNS; the door, Docker proxy and machine sockets; addresses and disk events. No raw packets or Bluetooth, for it or what it starts |
| `LockPersonality` | no other execution domain |

Run as root (`web_user off`), Kiboto mounts and writes `/etc` itself, so `kiboto.service` itself
carries none of these.

The door (`kiboto-door.service`) is root and works on the whole machine: it mounts pools, cloud
folders, cards and copies of the system for everyone, writes `/etc`, loads modules and sets kernel
settings. Anything that gives it a file system of its own (`ProtectSystem`, `PrivateTmp`,
`ReadWritePaths`, `ProtectKernel*`, `ProtectHome`) would keep its mounts from the machine, so it
takes only what needs none: `NoNewPrivileges` (what runs as someone else starts as a systemd unit
of its own, never as its child), `LockPersonality`, `RestrictRealtime`, and
`SystemCallFilter=~@obsolete @cpu-emulation` (refused with EPERM).

## What stays as it is

- In a container (Unraid and the other hosts) Kiboto keeps running as it does: the host there is
  someone else's, and the container is the boundary. The door is for machines Kiboto runs.
- Admins stay root-equivalent: an admin may create pools, accounts and VMs, which the door must
  allow. The door narrows what a bug can do, not what an admin may do.

## What the door never trusts

The web process owns its data folder and may have been taken over, so nothing it wrote decides
where root acts (December 2026):

- **Places.** The homes, apps and machines folders come from the door's own record
  (`/etc/kiboto/places/places.json`, root's, 0600; `backend/door_places.py`), never from
  `storage/places.json`, `storage/apps_place.json` or an account's `home_directory`. A place is
  recorded only inside the storage folders: once from the web process's choices at the door's first
  start without a record, afterwards only by the door when a pool is made, imported or unlocked
  through it. A place still missing while pools are mounted is taken from the web process's files
  again, at each door start and when the web process says a settings restore was applied
  (`restore.applied`, no arguments): only when it passes the same check and lies in a pool the
  kernel has mounted now. A whole-box restore on a fresh install brings those files back after the
  door's first start found none (December 2026). A person's home inside the door is the recorded
  homes folder plus the account name.
- **Pools.** The folders the web user is let into are the pools the kernel has mounted inside the
  storage root, never the rows of `storage/pools.json`; after a pool operation, only the pool that
  operation mounted, and only when it went well.
- **Pool operations.** Unmounting, erasing, exporting, destroying, locking, renaming, growing and
  balancing take a pool's folder from the kernel (`backend/hardware/pal/pool_live.py`): the row's
  folder only while a pool is mounted there, strictly inside the storage root, and only when it is
  that pool by its UUID (ZFS: its own name). A row's folder must lie inside the storage root and
  may not start an option; a row naming the system disk's filesystem, or a `subvol`/`subvolid`
  option, is never mounted; an erase takes only drives the pool's own tool and labels confirm, and
  never one the system runs from. New and imported pools are mounted on a folder the door makes
  directly in the storage root, which only root may change. Paths go to `mount`/`umount` after
  `--`.
- **Accounts.** Account numbers read from the web process's files are Kiboto's own range only; the
  file server's remove, turn-off and password operations act only on a person's account, never on
  root, the web user, the admin sign-in account or another system account.
- **Paths.** A path the door changes owners or rights on has no `..`; the door resolves it once,
  acts on that resolved path through a walk that follows no link, and checks it is still the file it
  looked at (and one Kiboto made) before changing it.
- **Held, not named.** What root reads, writes or hands to another root program inside a pool is
  opened once without following a link and used through that open handle: an iSCSI disk file is
  mounted where only root may write and the iSCSI service is given that place, never the path in
  the share; the settings copies a look finds are read from the files it opened; the tier mover
  reaches both sides and sets owners through open folders; snapshot restores and rollbacks are made
  whole in a folder only root may enter, then renamed into place in the held folder. Snapshots and
  the shares they go back into, and both sides of a merged folder, count only inside pools the
  kernel has mounted now; a snapshot only in a pool's snapshots, and never one the web user made.
- **Merged folders.** The slower pool is one the kernel has mounted inside the storage root. The
  door makes, moves and hands over a merge's folders by name in folders it opened without following
  a link, and mounts (or has ZFS mount) only on a path that is still its own real path; a merge whose
  folders no longer are where it recorded them is neither mounted nor moved back, and the unit's
  script makes the same check at each of its starts.
- **Going back, exports, locks.** Going back to an earlier version takes only a release kept in
  root's own releases folder that is not the one running; the data snapshots are handed to the web
  user through a walk that follows no link. NFS exports name the folder the door checked by its real
  path, and a rule whose path leads through a link is not exported. A snapshot's compliance or
  governance lock is kept in root's own record (`/etc/kiboto/worm/locks.json`, 0600), taken once from
  the lock files beside the snapshots; while it runs the door neither deletes the snapshot nor
  releases its ZFS hold, whatever the file beside the snapshots says.
- **File server accounts.** smbd's settings never let a share act as root, the web user, the sudo
  administrator account or any other system account: a forced user is a person's account (or
  nobody), and those accounts are listed as invalid users in [global]. A share is written with the
  path the door checked, by its real path. smbd's accounts and secrets live in root's own folder
  (`/var/lib/kiboto-samba/private`), moved there once from the data folder at the door's start;
  the copy left in the data folder is root's and is not read again. They are not in the settings
  copy either (they open the shares like the passwords): after settings come back, each person's
  account is made again from the password they next sign in with, and the restore, that sign-in and
  the Shared folders page say so (`services/smb_after_move.py`).
- **Reads and long calls.** Files of the data folder that root reads (settings, notes, markers) are
  read without following a link, never from a pipe and only up to a size limit; anything else reads
  as missing. An operation that can wait long (going back, a merge, moving files between pools,
  waiting for the button) runs only once or twice at a time, so it can never take every place of
  the door.
- **Administrators and the recovery key.** While root's copy of the administrators' passwords was
  never filled, it takes no change until it can be filled from the accounts database; taking an
  administrator out needs an administrator's password. A new recovery key, a replaced data key and
  the key of settings brought back are taken only with an administrator's password checked against
  that copy; the machine's screen then says the recovery key changed for two weeks, and the
  household gets a notification.
- **Administrators after a restore.** Root's copies of the administrators' passwords and of the
  second sign-in steps are filled again from a restored accounts database (read as at the first
  fill: as its owner, active local administrators only, password hashes only; whoever the restore
  took away is gone from them) only when an administrator in root's copy allowed that restore with
  their own password, checked by the door (`restore.permit` before an uploaded backup or an
  off-site settings copy is staged, or the key of a found settings copy, `keys.adopt`): a permit of
  root's (`/etc/kiboto/restore-permit.json`, 0600, a week at most) that `restore.applied`, or the
  door's next start after the restore was applied, uses up. The web process's word that a restore
  was applied is never enough: a web process that had been taken over could otherwise write
  administrators of its own (December 2026, `services/restore_permit.py`).
- **The data folder stays the web process's.** What the door writes there with fsutil's atomic
  writes is handed to the web user (its logs and Samba's private folder stay root's), the door reads
  the ransomware guard's file and never writes it, and a plain root-owned file directly in the data
  folder goes back to the web user at the door's start (never through a link or a second name). A
  guard state the door saved at a fresh install's first start was root's, and every settings copy
  failed on it (December 2026).
  The folders the door makes there are the web user's too (`fsutil.make_dirs`; Samba's private
  folder stays root's, 0700, as smbd insists), and before a staged settings restore is applied the
  door gives back what root made on its way (`restore.prepare`: folders inside the data folder only,
  read from the staged list by the door itself, never through a link). The restore then goes in
  whole or not at all, and one that could not be applied says so in the journal, the event log and
  on the Backup card: Samba's folder, made by the door at a fresh install's first start, had
  stopped one half way without a word (December 2026).
  The web process never makes Samba's private folder (the door and smbd do), and root's logs in
  the data folder (the door's audit log, Kiboto's logs folder) are never in a settings backup and
  never put back by a restore: another machine's copy had replaced root's audit log, which the door
  then removed as not its own, with the lines of the restore itself. One settings restore at a
  time: a second one while one is checked or waits for the next start is refused (409
  restore_busy) before anything is asked, so it never takes the first one's permit away.
- **Folders shared with machines over virtiofs.** `vm.virtiofs_start` (vfs-1) takes a machine's id,
  a folder, the folder's number and read-only. The folder must be its own real path (no `..`, no link
  anywhere on the way), a folder inside the storage folders and not Kiboto's own data folder; the
  socket is the door's choice, in the machine's socket folder. virtiofsd runs in a unit of its own
  (`kiboto-vm-<id>-fs<n>`) as the machines' user with the machine unit's protections and no
  sandbox of its own, every guest account squashed to that user: the guest reaches what QEMU
  reaches with 9p, never more. Only where Kiboto itself runs as root does it run as root, in its
  own namespaces. Which machines use it is the web process's record; only machines an administrator
  made after virtiofs came use it.
- **Several network adapters, each with an optional VLAN.** `vm.tap_at` (vmnet-1) takes a tap name,
  a bridge, the adapter's number (0 to 3, an integer, never a bool) and a VLAN number (0 for none,
  else 1 to 4094). The name must be the one for that adapter (`kbt` + 8 hex, then `n1` to `n3`), the
  bridge one of Kiboto's own list (`vm_net.bridges_in`: never a container network or a VLAN bridge
  Kiboto made). It is an operation of its own: `vm.tap` keeps its two arguments, so a web process of
  the version before still finds it, and Kiboto asks `vm.tap` for adapter 0 without a VLAN. A VLAN
  on a bridge that filters by VLAN becomes the tap's untagged VLAN there; on a plain bridge (br0)
  `vm_tap` makes a VLAN link on the bridge's one network port and a bridge for that VLAN, neither
  with an address, and refuses a VLAN number the NAS itself uses there, so the NAS's own network is
  never changed. A VLAN adapter that gets no tap (an older door) starts on the private network,
  never untagged on the bridge. `vm.tap_remove` also takes the new names, and the VLAN link and
  bridge go with their last tap.
- **People's own passwords for an encrypted folder on ZFS.** `fenc.slots` (zfsown-1, the ninth
  encryption operation) takes a pool's name and a folder's name (found as fenc.* finds them), the
  folder's id, `set` or `remove`, a list of account names (1 to 32, names only), a secret, a new
  password and the digest of the key box the web process read. The door reads the box from the
  dataset itself and refuses one whose folder id is not the one given, or that changed since the
  web process read it (and writes it only while it still holds what was read, so two changes never
  overwrite each other); every other slot stays as it was. `set` adds or replaces one person's own
  slot only with the folder's password, its recovery key or that person's own password as it is
  now: someone else's own password, or a slot sealed to the TPM, is refused with the same words as
  a wrong password. `remove` takes no secret and only ever takes people's own slots out; the
  folder's password and recovery key always stay. Which person may ask is the web process's
  choice (themselves, an administrator with the folder's password changing its list, an account
  deleted). Secrets come over the socket only, never on a command line, in the audit or in an
  answer.
- **What a failed making of an encrypted shared folder left.** `crypt.tidy` (crypttidy-1) takes the
  path of the shared folder whose making failed, checked as a new shared folder's is (a full path,
  no `..`, inside the storage folders, not Kiboto's own data folder, through no link, a name that
  does not start with a dot); the door builds `<parent>/.kiboto-crypt/<name>` from it and removes
  that folder only, never `.kiboto-crypt` or anything else. It refuses unless the folder is empty
  or holds only `data/gocryptfs.conf` and `data/gocryptfs.diriv` (small plain files, gocryptfs's
  first files), nothing is mounted at the shared folder's place, at the hidden folder or below it
  (a mount table it cannot read counts as mounted), and neither the record of encrypted shared
  folders nor the encrypted places name a folder there. Everything is checked through folders held
  open with `O_NOFOLLOW` before the first file goes, then removed one entry at a time (never a
  tree). The web process asks it right after a making that failed was taken off its record;
  before, that empty folder stayed on Kiboto OS (only root may remove it) and the next making of
  that name took it again.
- **Kept terminal sessions.** `terminal.keep_start` and `terminal.keep_stop` (term-3, December 2026)
  take no arguments. `keep_start` starts one transient service, `kiboto-term`, running the system's
  own tmux (root's file, nobody else may change it) with a fixed command: `tmux -D -S
  /run/kiboto-term/keep.sock -f /dev/null`, no configuration file. The service has exactly the
  user and the protections of `kiboto.service` (`web_user.unit_text()`: Kiboto's own user, no new
  privileges, a read-only system, the same folders to write), and runs as root only where Kiboto
  itself runs as root (`web_user off`). Beyond those it has its own socket folder (0700, that
  user's), `Restart=no`, `KillMode=control-group` and `TasksMax=1024`. A shell kept there has the
  web process's powers, never more: whoever reaches the socket already is that user. Kiboto starts
  it only while an administrator kept a host shell with "Keep sessions running" on, and sets the
  options and the sessions itself through the socket. `keep_stop` stops the service and every
  shell in it: when keeping or the host shell is turned off, or when Kiboto can no longer reach
  the server. Both are in the door's audit log like every operation.
- **A power-off past updates.** `power.off_past_updates` (December 2026) takes only `ups` or `heat`.
  `power.run` stays as it was: while apt changes packages, systemd refuses its power-off, for root too.
  This one operation then starts systemd's own `poweroff.target`, one fixed command, which stops every
  service in order. The door looks itself whether apt's lock is what refuses; otherwise it does no more
  than `power.run`. It cannot check the reason: a web process that was taken over could use it to
  switch the machine off during an update, which can leave packages half installed. Only the UPS and
  the heat guard ask for it, after the normal way was refused.
- **The address without a number.** `address.short` (December 2026) takes only on or off. On: the door
  writes `kiboto-address.service` from its own version's file (root's), enables and starts it; off: it
  stops, disables and removes it. No port, address, name or rule comes with the request. The unit is a
  oneshot that loads one nftables rule as a throwaway user with `CAP_NET_ADMIN` and nothing else, then
  ends: new connections from home networks and the tailnet to ports 80 and 443 go to the web port,
  unless something on the machine listens there. A web process that was taken over could use it to turn
  that rule on or off, no more. The unit is not among those an update puts in place; at its start the
  door refreshes it only where it already is, and never turns it on.
- **Packages.** No operation installs a package the web process names. `packages.nvidia` (NVIDIA's
  own graphics driver, Settings → Hardware & power → Graphics, December 2026) takes only on or off:
  the package list, the package source file and its contents are `nvidia_driver`'s own, and the
  door checks itself that this is Kiboto OS, that no Kiboto update runs and, to turn it on, that an
  NVIDIA card is there.
- **One app replaced from an off-site backup.** `apps.replace_folder` (feat-offsite-replace,
  December 2026) takes an app's folder, a stage and on or off. The folder must be
  `<apps folder>/<name>` of the door's own record (no other depth, no link, not one of Kiboto's own
  folders, nothing of Kiboto's data inside it); the stage must be
  `<that apps folder>/.kiboto-app-replace-<12 hex>`, where the existing `offsite.restore` put the
  version keeping each file's owner. Both are opened through the apps folder held open with
  `O_NOFOLLOW`, and so is the copy's way inside the stage. With on, each entry the copy holds is
  swapped in by rename; what the folder held under those names is kept inside it, in a new
  `.kiboto.before-restore-<time>` folder (0700, Storage's kept copies), and a rename that fails puts
  everything back. With off, or after the swap, only the stage is removed, through the held folder.
  Nothing else is deleted. The web process stops the app's containers first; only an administrator
  may ask it, and a backup the door does not read (rclone) still comes back only as a copy.
- **A damaged file's name on btrfs.** `storage.btrfs_inode_paths` (feat-btrfs-path, December 2026)
  takes a pool's id and two numbers, a subvolume id and an inode number, as the kernel's read
  error gave them. The mount point is the pool's own (`pool_rules`), the subvolume's place is read
  from `btrfs subvolume list` and must stay inside it, and only names inside the mount point are
  returned, at most 20. It reads, never writes; the web process asks only for an administrator's
  list of damaged files, at most 50 a time, and never for a sleeping pool.
- **Going back to a machine's kept copy** (feat-vm-keptcopy, December 2026) needs no operation:
  the disk files in the machines' folders are Kiboto's own, so the web process moves the kept copy
  into a folder only its user may enter, checks it is the file it kept, and renames it over the disk.

## Risks

- The door's operation list becomes the security boundary, so each operation needs the same
  validation tests the API has (path traversal, option-like names), and a ratchet test that no
  system program is run outside it.
- Elevated containers (December 2026): the door signs a Docker elevation ticket only for a
  request it has read itself, single-use and bound to the request's digest. What is the host's
  root (privileged, host PID/IPC/user namespaces, another container's namespaces, the Docker
  socket, `/`, system folders or Kiboto's data bound in, `SYS_ADMIN` and similar capabilities,
  unconfined security options, raw block devices) or its whole network (the host's network,
  `NET_ADMIN`) is signed only after an admin's password (and code), checked by the door the way it
  checks the SSH-key ticket (`ssh_admin._reauth`), for the exact digests named, once each, within
  15 minutes (`services/elevation_grants`, op `docker.elevation_grant`); wrong passwords are
  counted in the door as well. That is the confirmation the web process cannot make by itself.
  Kiboto's own GPU containers and the tier mover (by its exact shape) need none; Tailscale,
  NetBird and catalog apps on the host's network or with `NET_ADMIN` ask once at install. A
  container recreated by an unattended app update is not made (before anything is stopped): the
  update is told instead, until a person allows it.
- The administrators' passwords the door checks (December 2026): never the accounts database,
  which the web process owns and could write a hash of its own into, but the door's own copy,
  `/etc/kiboto/admin-verifiers.json` (root's, 0600: each local administrator's password hash).
  Only op `accounts.admin_verifier` changes it, checking each change itself: a new password with
  the old one or the resetting administrator's, a new administrator with the creating
  administrator's password; only the very first administrator, while the copy is empty, is taken
  without one. The web process records a change there before it writes the accounts database and
  makes no change the door did not record. A machine from before is filled from the accounts
  database once at the door's start, when the copy never existed (`admin-verifiers.seeded`): a
  trust-on-first-use window. `kiboto reset-admin` copies the one password it sets, as root.
  The second sign-in step those operations ask for is checked the same way, against the door's
  own copy `/etc/kiboto/second-steps.json` (each account's authenticator secret and recovery-code
  hashes), changed only through op `accounts.second_step`, which checks each change itself (for an
  administrator: their password, and a current code to replace or remove one), filled once from
  the accounts database and kept in step when two-step sign-in is turned on, renewed or off, and
  when a recovery code is used. What the door cannot fix: a web process that has been taken over
  sees every password and code typed into it, and can use them while they are good.
- Diagnostics (December 2026): `machine.failed_units` gives the failed units and the errors since the
  start, `diagnostics.dmesg` and `host.kernel_diag` the kernel's log, for the diagnostics pages, drive
  health and the list of damaged files. They keep to the limits of `machine.log_read` below: the errors
  are read the same way, and of the kernel's log only what the kernel wrote itself, without audit
  records, all with known secrets hidden. The web process gives the errors, the units' descriptions and
  the sign-ins of `machine.logins` only to an administrator who is signed in, not to a helper or an API
  token. `machine.log_read` (Services and logs) reads the journal for
  administrators: of one service on the fixed list, of the kernel, of a unit that is failed at that
  moment, or, with no name, of all of these. The door finds out itself which units have failed. Of a
  listed service only its own lines count, by the names in `journal_log.py`: a shell of the Terminal
  app runs inside `kiboto.service`, and apps may log through Docker. The door leaves out everything
  else, whatever it is asked: other programs, sessions and what is typed in them, lines of `sudo`,
  `su` and `login` wherever they were started, audit records (also in the kernel's log), what a
  program writes into the kernel's log, and an app's output in Docker's lines. A failed unit that runs
  what people typed or scheduled (`cron`, `getty@`, `ssh@`, a scope, anything made with `systemd-run`)
  gives neither its log nor its description, which may be the command itself. Of a virtual machine that
  crashed the page gives its name, which Kiboto knows without the door. It runs `journalctl`
  and asks `systemctl` which units have failed, with arguments it builds itself from its own list, the
  names systemd gives, a level and two times; the service's name and the word to look for are compared
  in the door and are never part of a command. One look ends
  after 200 rows, about three seconds or 512 kB, and two run at once. Secrets that `log_secrets.py`
  knows are hidden in the door, before the word is compared, so that searching cannot find them
  out; a private key printed line by line is hidden as a whole, wherever a page of rows begins. Anything
  else these services, the failed units or the kernel write there is readable by the web process: with
  SSH that includes sign-ins and the names that were tried.
- NFS (December 2026): the door serves every export with root squashed and an anonymous user and
  group from 1000 or the file server's own (nobody:users), whatever the web process's rules file
  says; the page refuses `no_root_squash` and system numbers, and older rules are switched.
- The machine's own screen (December 2026): `kiboto-screen.service` runs as a user of its own,
  `kiboto-screen`, in a sandbox (the first console, `/dev/fb0` through the group `video` with every
  other device closed, no network, nothing it may write, no other program to see). systemd gives a
  console to the user that runs on it, and whoever has a console can read what is typed there and
  write on it: so nothing on a console may run as the web process's user. The door makes the user and
  the folder `/run/kiboto-screen` (the web process's to write in, the screen's group to enter); the web
  process answers only that user there, and the screen asks only the user the folder belongs to. The
  door does not answer the screen: without Kiboto, the person at the keyboard restarts the machine
  with Ctrl+Alt+Del, which is systemd's own, or from Help and repair.
- Help and repair (December 2026): one program does run as root on a console, `autovt@tty6.service`,
  because it must work when both the web process and the door are down. Its door is the keyboard:
  the login manager starts it when somebody goes to the sixth console, nothing else does, and it has
  no port, no socket anyone else can reach and no door operation. Without a password it reads,
  starts `kiboto-door.service` and `kiboto.service` again (never while software is being changed)
  and restarts the machine, which Ctrl+Alt+Del allows anyone there already. With a password, an
  administrator's (root's copy of the checks, `/etc/kiboto/admin-verifiers.json`) or root's own
  (Debian's `unix_chkpwd`), it puts the network back to automatic: it removes Kiboto's own
  `05-kiboto-*` files and writes one per connected port, as a trial that the machine ends by itself
  when no router answers. It keeps two capabilities, reading any file and changing the network, and
  hands the second to a child before the parent reads its first key. For an administrator who forgot
  theirs it makes a one-time password: the child asks `backend/services/help_reset.py` through
  `systemd-run` who is turned on and has a second step, and has the authenticator's code of the
  administrator who typed the password checked by root's own copy (`second-steps.json`), which a
  recovery code is taken out of; then it runs `kiboto reset-admin`. Which administrators there are
  is root's copy to say; the accounts, which the web process can write, only ever take somebody off
  the list. The choice is an account's id: `kiboto reset-admin` is given it beside the name (`--id`,
  not for people), changes nothing where the accounts have another name for it or no administrator,
  and root's copy takes the new password for that id alone, and only if it has it already. It alone
  remembers whose password was right, for one minute (and one more after the code), and for one
  reset. Nobody takes away their own second step (`may_clear`). To go back a version the child runs
  `kiboto revert` the same way, with the running version's code. The version the page named goes along
  only to be compared with the one that command takes itself: it chooses none, and when they differ
  nothing begins. Whether it
  worked is read from what only root can write (the link to the current version, the update's lock
  and the switch's record), never from the recorded result, which the web process can write. When
  the version that runs afterwards is another than the one named, the page says so. To let Kiboto's
  page past the firewall the child runs `backend.services.help_aside let-in` with the network the page
  named, which has to be one the machine's own ports are on: that leaves root's mark in
  `/run/kiboto-firewall`, gone after a restart, and loads the same rules with one line more, this page
  from that network. The door reads the mark whenever it loads the rules, counts it only while the
  machine is on that network, and removes it when the machine has moved to another, when the owner has
  said which networks are home, or with the firewall off. The web process can read it, to say so, and
  not write it. That command reads the web process' files as the door does, and has an end before the
  screen stops waiting: what the screen calls not done does not happen later. For a full system disk
  the child runs `backend.services.help_aside room`, which takes no name and no path: the same code as
  the door's `system_disk.clean`, but update packages and old logs alone. Both run with a key made up
  for that run: Kiboto's own is neither read nor made. The child
  (`backend/services/help_guard.py`) lists Kiboto's firewall table (the kernel shows rules to nobody
  without it), and checks a password and makes the change in one request, so the parent cannot ask
  for the change without one. The two talk over a socket pair with no name. Tries are written down
  before they are checked, five in 15 minutes, on the disk and in memory. The kernel separates the
  two only for the network: both are root, and the unit may write the network's files, the door's
  own folder and its log, and nowhere else on the disk. It sees no one's files and neither of
  Kiboto's keys. Its start script lies outside the releases (`/usr/lib/kiboto/help.sh`), so that a
  broken release still leaves the one before, and then words.
- Some features read root-only files (`/dev/mem`, kernel logs, other processes in `/proc`); each
  needs a door operation or loses that detail on a machine Kiboto runs.
- Nine steps of about a week each, at our pace: the largest item left before strangers.

## Alternatives not chosen

- **Capabilities on the web process** (`CAP_DAC_OVERRIDE`, `CAP_CHOWN`, `CAP_SYS_ADMIN`): read and
  write any file and mount anything, which is root in all but name.
- **Keep root and add systemd hardening only** (`ProtectSystem`, `ProtectKernelModules`): worth
  doing early as a partial step, but a root process with a writable `/etc` and the Docker socket
  is still root.
