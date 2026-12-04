# ADR 0021: Cloud accounts and other servers as folders

- **Status:** Proposed (File Explorer phase 3, design only; nothing here is built)
- **Date:** 2026-12-03
- **Decides:** how Google Drive, OneDrive, Dropbox, WebDAV and the SMB or NFS shares of other
  machines appear in the File Explorer's sidebar for the people allowed to use them, with the
  same copy, preview and share features as local folders, and what Kiboto already has

## Problem

Kiboto already connects cloud storage. What is missing is around it.

**What exists** (all through rclone, `services/rclone_engine.py`):

- Providers (`CURATED_PROVIDERS`): S3 and S3-compatible, Backblaze B2, Google Drive, OneDrive and
  SharePoint, SFTP, WebDAV, SMB, Dropbox, Box, and rclone crypt over any of them. Sign-in with
  OAuth for the consumer clouds, including from a phone (`api/remotes.py`:
  `/remotes/oauth/start`, `/remotes/oauth/exchange`, `/remotes/oauth/mobile-exchange`).
- One settings file for the machine, written safely and readable only by Kiboto
  (`services/rclone_conf.py`); secrets masked in lists (`MASKED`).
- Mounting at `/mnt/remotes/<name>` with `rclone mount --vfs-cache-mode writes --dir-cache-time
  30s --poll-interval 1m`, through the host door's `cloud.mount` / `cloud.unmount` on Kiboto OS
  (`services/host_door.py`, ADR 0006).
- The connect page ("Cloud drives") in the Storage window (`components/chassis-visualizer.js`),
  sync jobs and two-way sync (`services/two_way_sync.py`, `components/two-way-sync.js`).
- The File Explorer's sidebar group "Storage and remotes" lists **Cloud folders**
  (`/mnt/remotes`) and each mounted remote (`components/file-manager-helpers.js`, from
  `/api/fs/roots`). A listing inside a remote runs in a separate process with a 2.5-second limit,
  so a hung mount cannot block the server (`api/files/browse.py`, `_scan_remote_dir_isolated`).

**What is missing:**

1. **Only administrators can use it.** Creating and mounting need `storage:admin` or
   `storage:write`. `/mnt/remotes` is in no person's grants (`share_access.grants_for`), so for
   everyone else `level_for` answers `none`: a family member cannot open a cloud folder an admin
   connected, and cannot connect their own account.
2. **Mounts do not come back after a restart**, and a mounted remote keeps asking its cloud for
   changes every minute even when nobody looks.
3. **Only the listing is protected from a hung mount.** Preview, thumbnails, copies, folder sizes
   and the name search's walk read through the mount like a local disk. "Search everywhere" for an
   admin walks `/mnt/remotes` too (`api/files/search.py` searches every browse root).
4. **No NFS**, and no way to find the other machines on the network: every address is typed.
5. **Copies through the mount** have none of rclone's own retries, server-side copies or checksums.
6. **Leaving an encrypted folder** for a cloud folder is not flagged.

## What others do

- **Synology File Station:** "Mount Remote Folder" (SMB/CIFS, NFS, WebDAV) and "Connect cloud
  services" (Google Drive, Dropbox, OneDrive, Box, others) as virtual drives inside a shared
  folder; the shared folder's permissions decide who sees them. It also mounts ISO files.
- **QNAP:** File Station remote connections (SMB, FTP, WebDAV, clouds) per user; HybridMount as a
  cached cloud gateway.
- **Asustor:** cloud connections in its File Explorer and EZ Sync.
- **Unraid:** the Unassigned Devices plug-in mounts remote SMB and NFS shares under
  `/mnt/remotes`; clouds through an rclone plug-in, admin only.
- **TrueNAS:** cloud sync tasks only; no browsing of a cloud in its web pages.

## Options

| | What it is | For | Against |
| --- | --- | --- | --- |
| **A. Keep rclone mounts, add access, lazy mounting and guards** | Today's engine, finished | Built and tested; one engine for clouds and SMB/WebDAV/SFTP | FUSE needs care (hangs, caches) |
| **B. No mounts: browse through rclone's API** | `rclone rc` listing, `copyto` and `cat` per request; a virtual folder in the File Explorer | No FUSE, no hangs | Every feature (preview, share links, zip, copy) needs a second code path for virtual folders |
| **C. Provider APIs directly** | Google, Microsoft, Dropbox SDKs | Native features (provider share links) | Three SDKs and OAuth apps to maintain; WebDAV/SMB still need something else |
| **D. Kernel mounts for servers** | `mount -t cifs` / `mount -t nfs` | Fast, native | Root (the door), and on Companion not Kiboto's to do |

## Proposed design

**Option A for clouds, WebDAV, SFTP and SMB; a kernel NFS mount through the door on Kiboto OS
only** (rclone has no NFS client). Copies with a cloud end use rclone itself, not the mount
(a part of option B where it pays).

### 1. Who may open which remote

Each remote gets a small record of its own beside rclone's file, `data/remotes_meta.json`
(written like `rclone_conf.py` writes: whole, 0600, locked):

```json
{"family-drive": {"owner": "", "kind": "cloud",
                  "access": {"users": {"alex": "write"}, "groups": {"family": "read"}, "default": "none"},
                  "mount": {"on_open": true, "idle_minutes": 15, "read_only": false}}}
```

- A **shared remote** (`owner: ""`) is made by an admin and opened by the people and groups on
  its list, at `read` or `write`. `share_access.grants_for` adds `(/mnt/remotes/<name>, level)`,
  so every existing check (`check_user_path_access`, share links, the transfer manager) applies
  unchanged. A remote with `read` is also mounted `--read-only` when nobody with `write` uses it.
- A **personal remote** belongs to one person: they connect their own Google Drive or OneDrive
  from their own settings (scope `shares:user_write`). Its secrets go in a settings file of their
  own (`data/rclone/people/<user>.conf`, 0600), never in the shared one. It mounts at
  `/mnt/remotes/people/<user>/<name>` and is granted to that person only.
- Kids: may not connect an account by default (a household rule, open question 3). Guests: never.
- The default for a new shared remote is admins only, as today.

### 2. Mounted when opened, let go when idle

- Opening a remote in the sidebar mounts it if needed (`POST /api/fs/remotes/{name}/open`,
  through the door's `cloud.mount`). After `idle_minutes` with no listing, preview, copy or open
  file, it is unmounted, so it stops polling its cloud. Nothing mounts at start-up; a restart
  costs nothing until someone opens a remote again.
- The sidebar shows each remote the person may open, with its state: connected, connects when
  opened, or "Can't reach it" (the last error from rclone's log, in plain words).

### 3. Guards on every path into a remote

One helper, `remote_guard.is_remote(path)`, used by:

- **Preview and download:** read in a worker with a timeout for the first byte (10 s), then
  streamed; "Fetching from Google Drive…" while it waits.
- **Thumbnails:** made only when the file is opened or its row is on screen, never by the
  background pass (`services/thumb_prefetch.py` skips remotes), at most 2 at a time per remote.
- **Folder sizes** (phase 1 endpoint): `too_big` for remotes; never walked.
- **Name search:** "here" inside a remote asks rclone (`rclone lsjson --recursive` with a name
  filter, time-limited); "everywhere" leaves remotes out and says "Cloud folders are not
  searched; open one and search there."
- **Content index:** remotes cannot be added to Watched folders (they would be downloaded whole).
- **Live folders** (ADR 0019): not watched; the status line says "Updates every minute"
  after rclone's own poll.

### 4. Copies with a cloud end use rclone

When a transfer's source or destination is a remote, the transfer manager
(`services/fs_transfer.py`) runs `rclone copyto` / `moveto` from the remote's spec (`name:path`)
instead of reading through the mount: retries, checksums where the provider has them, and
server-side copies inside one cloud. Progress goes to the transfer centre as today
(`rclone_engine._apply_stats` already reads rclone's stats). Conflict answers (skip, replace,
keep both) are the phase 1 ones, checked before rclone starts.

### 5. Other machines: SMB, WebDAV, SFTP and NFS

- SMB, WebDAV and SFTP stay rclone remotes (`smb`, `webdav`, `sftp` types exist).
- NFS (Kiboto OS): a new door operation `remote.nfs_mount` mounts `server:/export` at
  `/mnt/remotes/<name>` with `soft,timeo=50,retrans=2,nosuid,nodev,noexec` and NFS 4.2 (falling
  back to 3); `mount.nfs` comes with `nfs-kernel-server`, which Kiboto OS already installs
  (`packaging/install.sh`). Same access record, same idle unmount.
- **Find them:** "Look for computers on the network" sends one mDNS question for `_smb._tcp`
  and `_nfs._tcp` (and WS-Discovery for Windows), from where Kiboto's own name responders already
  run with access to the home network's multicast (`services/mdns_responder.py`,
  `services/wsd_responder.py`, started by `services/nas_name.py`).
  Only on the home network; nothing leaves it. The admin picks a machine; share names come from
  that machine when asked.
- Companion beside Unraid: SMB/WebDAV/SFTP through rclone as above. NFS is not offered (the
  Unassigned Devices plug-in does it on Unraid; the guide says how to map such a folder in).

### 6. Copy, preview and share parity

| Feature | Local folder | Remote, after this design |
| --- | --- | --- |
| Browse, sort, select | yes | yes (listing isolated, cached 30 s by rclone) |
| Preview, video with seeking | yes | yes (rclone reads ranges); first byte timeout |
| Thumbnails | made ahead | on screen only |
| Copy, move, conflicts, undo | yes | yes, by rclone |
| Rename, new folder, delete | yes (Recycle Bin) | yes; deletes go to the provider's own bin where it has one, and the dialog says so (no Kiboto Recycle Bin for remotes) |
| Download as zip | yes | yes, for up to 2 GB; above, "Copy it to the NAS first" |
| Share link | yes | yes, streamed through Kiboto; the dialog notes it uses the home upload |
| Folder sizes, live updates, content search | yes | no (said in place) |
| Previous versions | where snapshots exist | no |

### 7. Leaving an encrypted folder

Copying or moving from an open encrypted folder into a remote that is not an rclone crypt remote
asks first: "These files will be stored in Google Drive without Kiboto's encryption." A crypt
remote is named as such in the sidebar ("encrypted").

## Kiboto's rules

- **Sleeping disks:** remotes never count as asleep (as `docs/RAG.md` says for the index). A copy
  from a local folder to a cloud reads the local disk under the transfer manager's usual rules.
  Nothing about remotes runs on a timer that could touch local disks.
- **Per-person access:** a remote is a grant like a share; personal remotes are their owner's only.
- **Kids and guests:** kids open the shared remotes they are granted; connecting their own needs
  the household rule; guests can only read what they are granted.
- **Encrypted folders:** a question before files leave them unencrypted.
- **Phones out:** nothing until someone connects an account; nothing mounted until opened;
  unmounted when idle, so no polling. "Look for computers" stays on the home network.

## Editions

- **Kiboto OS:** everything above; NFS through the door.
- **Companion:** clouds, SMB, WebDAV, SFTP; no NFS. Mounting needs `/dev/fuse` and
  `SYS_ADMIN`, which the container already has (`docker-compose.yml`, `unraid/kiboto.xml`).

## Effort

**L** (access record and grants M, personal remotes and their own config M, lazy mount and idle
unmount S, guards across preview/thumbs/sizes/search M, rclone-backed transfers M, NFS door
operation S, discovery S, sidebar and dialogs M).

## Risks

- **Admins and personal remotes:** Kiboto's admins can open every private folder; a personal
  cloud account is not NAS data. The record keeps it out of admins' grants, but root on the
  machine can read the file. Said in the connect dialog. (Open question 2.)
- **OAuth tokens expire** (Google revokes unused refresh tokens after months, Microsoft asks
  again). Mitigation: "Can't reach it: sign in again" in the sidebar, with the existing OAuth flow.
- **Provider limits:** listing big folders costs API calls. Mitigation: rclone's directory cache,
  no background walks, idle unmount.
- **FUSE hangs:** mitigated by the isolated listing, first-byte timeouts and `umount -l`
  recovery (already in `mount_remote`).
- **Two sets of credentials files:** a backup must carry both. Mitigation: the settings backup
  includes `data/rclone/` (checked in the backup test).

## What to test

1. Unit: grants for shared and personal remotes, read-only mounting, the guard on each path, the
   idle timer, search "everywhere" leaving remotes out, the encrypted-folder question.
2. Kiboto OS test machine: a WebDAV server and an SMB server in a second VM; a family member opens
   a shared remote with `read`, cannot write; with `write`, copies in both directions with
   conflicts; the remote unmounts after the idle time (`findmnt`).
3. NFS: an NFS server VM; mount, browse, copy; stop the server: the window says "Can't reach it"
   within the timeouts and the server stays responsive.
4. Personal remote: a person connects a Google Drive account (a test account) and sees it; another
   person and an admin's File Explorer do not list it.
5. Hang: block the remote's address with nftables mid-preview; the preview fails in place, other
   requests keep answering.
6. Restart the machine: no remote is mounted until opened.

## Open questions for the owner

1. **Family use of cloud folders:** let admins grant a shared remote to people and groups at read
   or write (recommended), or keep cloud folders admin-only?
2. **Personal cloud accounts:** may each person connect their own Google Drive, OneDrive or Dropbox,
   kept out of admins' File Explorer (recommended), or only shared remotes made by admins?
3. **Kids connecting accounts:** off by default, an admin may allow it per kid (recommended), or never?
4. **NFS on Kiboto OS** through a new door operation (recommended), or SMB, WebDAV and SFTP only?
5. **Looking for computers on the network** (mDNS and WS-Discovery questions on the home network
   only, when an admin presses the button) (recommended), or addresses typed by hand only?
6. **Deletes in a cloud folder:** use the provider's own bin and say so (recommended), or move them
   to the NAS's Recycle Bin first (a download of every deleted file)?
