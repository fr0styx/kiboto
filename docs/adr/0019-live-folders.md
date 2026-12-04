# ADR 0019: Live folders in the File Explorer

- **Status:** Proposed (File Explorer phase 3, design only; nothing here is built)
- **Date:** 2026-12-03
- **Decides:** how an open File Explorer window learns that someone else changed the folder it
  shows (a computer over SMB or NFS, another person, an app), without polling and without ever
  waking a sleeping disk

## Problem

A File Explorer window only changes when Kiboto itself changed something. The client bus event
`fm:refresh` reloads every window (`frontend/src/components/file-manager.js`, the listener near
the end of the file), and phase 1 makes it targeted: the server's transfer, delete and rename
events carry `{dirs:[...]}` so only those windows reload. That covers changes made *through
Kiboto*. It misses everything else:

- a laptop saves into a share over SMB, or a Mac copies over NFS;
- a Docker app writes into a folder it has mapped (a download client, a photo app);
- a phone's WebDAV or SFTP upload (`services/webdav_engine.py`, `services/sftp_engine.py`);
- a second person working in the same shared folder from their own window.

Today the person presses Refresh or reopens the folder.

What Kiboto has to build on:

- **No file watcher yet.** `services/host_inotify.py` only reports the kernel's inotify limits
  and who uses them (`/api/system/machine/inotify`). `services/open_watch.py` listens with
  fanotify (`FAN_MARK_FILESYSTEM`, `FAN_OPEN`) on the fast pool for tiering, which needs
  `CAP_SYS_ADMIN`.
- **Server-sent events.** `/api/stats/stream` (`api/stats.py`, one per browser tab,
  `frontend/src/main.js`) and `/api/fs/transfers/stream` (`api/files/tasks.py`, used by
  `components/transfer-center.js`). Both are one long request per tab with bounded queues and a
  keep-alive ping.
- **The sleep rule.** `services/rag_standby.py` (`is_backing_disk_in_standby`) answers "is a disk
  under this path asleep" from Unraid's `disks.ini`/`shares.ini`, the SMART poller's last reading
  or `smartctl -n standby` (`hardware/power_state.py`), never by touching the disk. Folder sizes
  and search already use it (`api/files/details.py`, `api/files/search.py`).
- **Access.** `services/path_access.check_user_path_access` and `services/share_access.level_for`
  decide what a person may list; `fsutil.is_protected` and `fsutil.left_out_of_downloads` hide
  app folders, `.RecycleBin` and unfinished uploads.

## What others do

- **Synology File Station:** no live view; a Refresh button. Synology Drive (the sync client)
  watches on the server for its own sync.
- **QNAP File Station:** Refresh button; Qsync watches for sync only.
- **TrueNAS WebShare and Nextcloud's web files:** reload on navigation; Nextcloud's desktop client
  gets push notifications for synced folders.
- **Windows Explorer and macOS Finder:** live, through SMB change notify on the client side.

No NAS web file manager updates a folder live. Desktop file managers do, so people expect it.

## The file systems Kiboto sits on

inotify is reported by the kernel for operations that go through the same file system
(superblock). A Docker bind mount is the same file system, so a watch made inside Kiboto's
container sees changes made outside it on the same mount.

| Where | Who writes | Does inotify see it? |
| --- | --- | --- |
| Kiboto OS: ZFS, btrfs, ext4, XFS pools | Samba, the kernel NFS server, Docker apps, Kiboto | Yes: all go through the kernel's file system calls |
| Unraid user shares (`/mnt/user`, the FUSE file system `shfs`) | Unraid's Samba and NFS, apps mapped to `/mnt/user/...` | Yes for writes that go through `/mnt/user` (expected; to be measured, see tests) |
| Unraid, same files reached another way | The mover, apps mapped to `/mnt/cache/...` or `/mnt/diskN/...` | No: another file system; the window shows it at the next listing |
| mergerfs folders (`merged_folders.py`, tiering's merged view) | through the merged mount / straight to a branch | Yes / no, as for Unraid |
| Open encrypted folders (`/mnt/encrypted/<name>`, gocryptfs) | through the open folder / the cipher files | Yes / no |
| Cloud folders (`/mnt/remotes/<name>`, rclone FUSE) | the cloud's own apps | No: rclone polls the cloud (`--poll-interval 1m`) and drops its cache, but sends no inotify event |

## Options

| | What it is | For | Against |
| --- | --- | --- | --- |
| **A. Poll the shown folder** | Re-list every N seconds while visible | Works everywhere | Costs a listing per window per N seconds; on Unraid a listing of a user share reads the folder on every disk that has it, so it can wake one; cloud folders cost API calls |
| **B. fanotify on whole file systems** | One mark per pool, with `FAN_REPORT_DFID_NAME` | One watch covers everything | Needs `CAP_SYS_ADMIN`: on Kiboto OS the web process is not root (ADR 0006), so it would be a door service streaming events; no FUSE support; btrfs subvolume marks need extra care |
| **C. inotify, one watch per shown folder** | Watch only folders a window shows, only while it shows them | No root, no polling, tiny cost (one watch per folder), works on every local file system and on `shfs` for writes through it | Not recursive (fine: a window shows one folder); misses changes made around a FUSE layer |
| **D. Samba's own notify** | Hook Samba's change notify | Sees SMB changes | SMB only; Unraid's Samba is not Kiboto's |

## Proposed design

**Option C**, with Kiboto's own events (phase 1) for what Kiboto does and a quiet "This folder
changed" line where the sleep rule forbids looking.

### 1. A watch only while a window shows the folder

- When a window (or a tab or split pane, phase 2) shows a folder, the browser asks to watch it.
  When the pane moves elsewhere, is minimised, or its tab is hidden (`visibilitychange`), it asks
  to stop. Windows showing the same folder share one kernel watch (a reference count).
- The server adds the watch **only right after a listing of that folder succeeded on an awake
  disk.** The listing proves the folder's entry is in memory; adding the watch then reads
  nothing. A folder whose listing came back "asleep" or from the phase 1 listing cache while its
  disk sleeps is not watched until a later listing on an awake disk.
- A held watch keeps the folder's entry in memory, and events are only made by changes, which
  means something else already has the disk spinning. Watching never wakes a disk.
- Mask: `IN_CREATE | IN_DELETE | IN_MOVED_FROM | IN_MOVED_TO | IN_CLOSE_WRITE | IN_ATTRIB |
  IN_DELETE_SELF | IN_MOVE_SELF | IN_ONLYDIR | IN_DONT_FOLLOW | IN_EXCL_UNLINK`. Not
  `IN_MODIFY`: a large copy would send an event per write; `IN_CLOSE_WRITE` says when it is done.
- Not watched: `/mnt/remotes/*` (cloud: no events would come), `/boot`, app folders
  (`fsutil.is_protected`).

### 2. One watcher thread, small and capped

- A new `services/folder_watch.py`: one thread, one inotify instance through `ctypes` (as
  `open_watch.py` does for fanotify; no new package), `select` on its descriptor.
- Limits: at most 256 watched folders on the machine and 32 per person (settings, read at call
  time). Above the limit the window keeps a Refresh button and says "Live updates are paused for
  this window: too many folders are open." The Machine page's inotify card
  (`host_inotify.py`) shows Kiboto's own count.
- Events for one folder are gathered for 300 ms, then sent at most once a second. More than 200
  names in one batch, or the kernel's `IN_Q_OVERFLOW`, becomes `overflow: true` (the window lists
  the folder again, under the sleep rule below).
- `IN_DELETE_SELF` / `IN_MOVE_SELF`: the window says "This folder was moved or deleted" and
  offers to go up.

### 3. Fan-out over the stream each tab already has

Browsers allow six connections per server over HTTP/1.1, and each Kiboto tab already holds two
streams. A third stream per window would starve normal requests. So the transfer stream becomes
the tab's **file events stream**: same address (`/api/fs/transfers/stream`), new event type
`dir_changed`. Its first `snapshot` event gains a `stream_id`, and watches are tied to it, so
they end when the tab closes or the stream drops (no leaked watches).

### 4. What each person is told

- At watch time: `check_user_path_access(path, principal, allow_list=True)`, the same check as a
  listing. A person who may not list the folder gets 403 and no watch.
- Per event, before it is queued for a person: names left out the way a listing leaves them out
  (`left_out_of_downloads`, `is_protected`, other people's folders inside `homes` for a
  non-admin, dot files when that person hides hidden items). A kid or a guest sees exactly the
  names their listing would show.
- Access can change while a window is open (a share level lowered, a person removed from an
  encrypted folder's list). Every watch is checked again when `share_access.invalidate()` runs and
  every 5 minutes; one that fails is dropped and the window says "You no longer have access to
  this folder."
- A locked encrypted folder unmounts; its watches end with `IN_UNMOUNT` and the window says the
  folder was locked.
- Nothing about other people is sent: no names of who changed what, only that the folder changed.

### 5. What the window does with an event

1. A few names, the disk awake (checked with `is_backing_disk_in_standby`, which on Unraid looks
   at every disk of the share): the window asks for just those entries
   (`POST /api/fs/entries {dir, names}`: one `stat` per name) and updates the rows in place,
   keeping scroll position, selection and search (the phase 1 targeted refresh).
2. Overflow, or the folder's disks include one that sleeps: nothing is read. The window shows a
   line above the list: "This folder changed. Refresh" (Refresh then follows the usual rule: it
   never wakes a disk without asking). On Unraid a change on the cache pool inside a share that
   also lives on a sleeping array disk lands here, because listing the share's folder would read
   it on every disk.
3. A new file still being written (an SMB copy) appears on `IN_CREATE` and gets its final size on
   `IN_CLOSE_WRITE`. Folder sizes in view (phase 1) are marked stale and asked for again.

### Data

Nothing on disk. In memory: `watches: {real_path: {wd, refs: {stream_id: set(pane_id)}}}`,
`streams: {stream_id: {username, queue, hidden_items}}`. Settings: `folder_watch_enabled`
(default on: it phones out nothing and wakes nothing), `folder_watch_max` (256),
`folder_watch_per_person` (32).

### API sketch

- `POST /api/fs/watch` `{stream_id, pane_id, path}` → `{watching: true}` or
  `{watching: false, reason: "asleep"|"not_supported"|"limit"|"off"}`.
- `DELETE /api/fs/watch` `{stream_id, pane_id}` (also sent with `navigator.sendBeacon` when a tab
  closes; the stream ending is the backstop).
- Stream event `dir_changed` `{dir, changes:[{name, kind:"created"|"deleted"|"changed"|
  "moved_in"|"moved_out"}], overflow: bool, gone: bool}`.
- `POST /api/fs/entries` `{dir, names:[...≤200]}` → entries in the `/api/browse` shape; refuses
  with `asleep` when a backing disk sleeps.

### UI sketch

- No new control. Rows appear, disappear or change in place with a short highlight (none when
  the person has "reduce motion" on). Screen readers get a polite live-region summary at most every
  10 seconds: "2 items added".
- The status line under the toolbar shows "Live" with a dot while the folder is watched, and
  "Updates paused" with the reason otherwise (asleep, cloud folder, limit, off).
- A person can turn live updates off for themselves in the View menu (remembered per person, like
  "Show hidden items").

## Kiboto's rules

- **Sleeping disks:** a watch is added only after a listing on an awake disk; reacting to an
  event reads only when every backing disk is awake; otherwise a "changed" line and no read.
- **Per-person access:** the same check as a listing at watch time, again on every access change,
  and per-event name filtering.
- **Kids and guests:** they see what their listing shows, nothing more; no names of other people.
- **Encrypted folders:** watched while open, through the open view only; locking ends the watch.
- **Phones out:** nothing.

## Editions

- **Kiboto OS:** full, on every pool type. The web process (user `kiboto`, ADR 0006) can watch
  any folder it can list; no door operation is needed.
- **Companion beside Unraid:** user shares through `/mnt/user` and pools mapped into the
  container. Changes made beside `shfs` (the mover, apps on `/mnt/cache`) show at the next
  listing; the guide says so.

## Effort

**M** (watcher service and caps S, stream and subscriptions S, entries endpoint S, window
updates and status line M, Unraid measurement on a test box S).

## Risks

- **inotify on `shfs`** may behave differently across Unraid versions. Mitigation: the first
  step measures it; if events do not come, Companion keeps Refresh only and says so.
- **Busy folders** (a download client's folder) send many events. Mitigation: 300 ms batching,
  one send a second, overflow to a single reload.
- **Leaked watches** if a stream ends badly. Mitigation: watches belong to a stream; the stream's
  end drops them; a sweep every minute drops watches whose stream is gone.
- **The limit is per user id** (`max_user_watches`), shared with Docker apps that run as the same
  user. Mitigation: Kiboto's cap is far below the kernel default, and the count is shown.

## What to test

1. Unit: the event batcher (300 ms, once a second, 200-name overflow), name filtering per role,
   the reference count, the caps, watches dropped on access change. Fake inotify descriptors.
2. Kiboto OS test machine: ZFS, btrfs and ext4 pools; a second VM writes over SMB and NFS, a
   Docker app writes into a mapped folder; the window updates within 2 seconds.
3. Sleep: a pool disk put to sleep (`hdparm -y` on a virtual disk that supports it, or the
   standby answer faked in `power_state`); open, watch and change nothing; `hdparm -C` still says
   standby. A change written to the cache side of a share whose array disk sleeps shows the
   "changed" line and does not wake it.
4. Access: a kid's window in a family share; a file in another person's home folder never
   appears; lowering the kid's level closes the watch.
5. Unraid test box (Companion): writes over SMB to `/mnt/user/...` arrive; the mover's moves do
   not and the window still lists them correctly at the next listing.
6. Encrypted folder: changes through the open folder arrive; locking ends the watch cleanly.

## Open questions for the owner

1. **Default for live updates:** on for everyone (recommended: it wakes nothing and phones out
   nothing), or off until turned on?
2. **When a sleeping disk forbids a look:** show the "This folder changed. Refresh" line
   (recommended), or show nothing until the person refreshes?
3. **Companion beside Unraid:** offer live folders there too, with the note that the mover's
   moves show at the next listing (recommended), or only on Kiboto OS?
4. **Per-person switch:** a "Live updates" item in the View menu, remembered per person
   (recommended), or one machine-wide setting only?
