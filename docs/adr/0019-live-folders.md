# ADR 0019: Live folders in File Explorer

- **Status:** Accepted, built (3 Dec 2026), as the owner decided: on for everyone, a per-person
  switch in the View menu, "This folder changed. Refresh" when a disk sleeps, offered on Unraid
  with a note about the mover. Not yet tried on a real machine
- **Date:** 2026-12-03
- **Decides:** how a File Explorer window learns that the folder it shows changed (a file copied
  in over SMB, a phone upload, an app writing a file) without polling and without waking a disk

## Context

A window reloads after a change made through Kiboto (`fs_change` on
`/api/fs/transfers/stream`, FM-1), but not after a change made anywhere else: a Windows PC
writing over SMB, an app container saving a download, a backup job, someone in a shell. The
person sees an old list until they press Refresh. Polling every window's folder would read
folders all day and keep disks from sleeping, which Kiboto never does (AGENTS.md 1.2).

Linux tells a program about changes to a folder through inotify. A watch lives in the kernel and
reads nothing from the disk; it only reports what the kernel already does. Each watch costs a
little kernel memory and counts against `fs.inotify.max_user_watches`, which media servers and
sync tools on the same machine need too.

## Decision

### One watch per folder, only while a window shows it

- A window asks to follow its folder (`POST /api/fs/live/watch {path, window}`) after a
  successful listing, never before. The server checks the person may list the folder and asks,
  from the path alone and without touching the disk, whether its disk is asleep. On a sleeping
  disk nothing is watched (`live: false, reason: "asleep"`).
- Windows showing the same folder share one inotify watch. A window that moves to another folder
  gives the old one back in the same request.
- Each request is a lease of 90 seconds. The window renews it every 30 seconds while it stays
  open; closing the window sends `POST /api/fs/live/unwatch`. A browser tab that vanishes
  without a word loses its lease within 90 seconds, and the watch goes with the last lease.
- Caps: at most 256 folders on the machine (a quarter of `max_user_watches` when that is less,
  never under 16) and 16 windows per person. Over a cap the window works as before and its View
  menu says why it is not following.
- The watch mask is the changes a listing shows: created, deleted, moved in or out, a file
  closed after writing, attributes. Changes inside sub-folders are not watched (no recursion).
- Without inotify (not Linux, or the call fails) nothing is watched (`reason: "unsupported"`) and
  the window stops asking for that page load.

### Events through the existing stream

- Changes are gathered per folder and told once the folder was quiet for half a second, or every
  two seconds while files keep changing (a long copy).
- Each change goes to `/api/fs/transfers/stream` as `event: dir_changed`, data
  `{"event": "dir_changed", "dirs": [folder], "asleep": bool}`, only to the people whose windows
  follow that folder. The stream drops the list of followers before sending; an administrator
  does not receive other people's events.
- On an awake disk the server first forgets its kept listing of the folder, so the window's
  reload shows the folder as it is. The window reloads in the background as for `fs_change`:
  the scroll, selection and search stay. Every `dir_changed` reloads (the echo filter of
  `fs_change` is not used: a second change soon after the first is not an echo of it).

### When a disk sleeps: "This folder changed. Refresh"

The event says whether the folder's disk is asleep now (the non-waking standby check). Then the
window does not reload by itself; a bar above the list says **This folder changed.** with a
**Refresh** button. Pressing it reads the folder, waking the disk if it must: the person's
choice. The next listing hides the bar.

### Unraid

Live folders are offered on Unraid too. A shared folder (`/mnt/user/...`) is a FUSE folder:
inotify there sees changes made through the shared folder, but not the mover moving files
between the cache and the array, nor changes made through a disk's own folder. The watch answer
carries `note: "unraid_mover"` and the View menu shows, under "Live folders": "On Unraid, files
the mover moves between the cache and the array don't show here by themselves. Press Refresh
after the mover runs."

### The person's switch

"Live folders" is a check item in File Explorer's View menu, on by default. It is the person's
setting, kept in their account preferences (`files_live`) with this browser's copy as the
fallback, so it follows them to every device. Turning it off gives back every watch of their
open windows at once; turning it on starts them again.

## API

- `POST /api/fs/live/watch` `{path, window}` (`window`: 8 to 80 characters, letters, digits,
  `_ . : -`) → `{live: true, reason: null, note: "unraid_mover" | null, lease: 90}` or
  `{live: false, reason: "asleep" | "remote" | "person_cap" | "machine_cap" | "unsupported" | "failed"}`
  (`remote`: a cloud folder or another server, ADR 0021, is never resolved or watched; the
  window says to press Refresh).
- `POST /api/fs/live/unwatch` `{window}` → `{status: "ok", stopped: bool}`.
- `GET /api/fs/live` → `{supported, watches, cap, per_person, mine, lease}`.
- Stream: `event: dir_changed`, data `{event, dirs, asleep}`.
- Account preference: `PUT /api/auth/me/preferences {files_live: bool}`.

## Consequences

- No polling, no disk reads for watching; a sleeping disk is never woken by a window that stays
  open on it.
- Changes in sub-folders, and the mover on Unraid, still need Refresh.
- Tabs and split view (phase 2) follow the folder of the window's current pane; each extra pane
  following its own folder needs a window key per pane (the server already keys by window id).

## Built

`backend/services/live_folders.py` (watches, leases, caps, debounce, inotify through libc),
`backend/api/files/live.py` (routes), `transfer_manager.notify_live` and the follower filter in
`backend/api/files/tasks.py`; `frontend/src/components/fm-live.js` (following, renewal, the View
menu switch, the bar) with hooks in `file-manager.js`, `fm-toolbar-menus.js` (the item and its
note) and `transfer-center.js` (the `dir_changed` listener). Tests:
`tests/test_fe3_live_folders.py`, `frontend/src/__tests__/fe3_live_folders.test.js`.
