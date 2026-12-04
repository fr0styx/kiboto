# ADR 0022: Opening a disc image as a read-only folder, and column view

- **Status:** Accepted, built (3 Dec 2026): disc images through a reader with no mount and no root
  (pycdlib), "Open as folder" on right-click, and column view on desktops. Not yet tried with real
  images on the test machine (see "Built" at the end)
- **Date:** 2026-12-03
- **Decides:** how a person looks inside an `.iso` file (and later other archives) without
  copying it out, and how the File Explorer gets a column view, both within the sleep and
  access rules

## Part 1: disc images

### Problem

An `.iso` in a share today can be downloaded, used as a VM's installer disk
(`api/vms.py`, which already tells ISO 9660 from UDF by the volume descriptor at sector 16,
`_image_format`), or extracted if it were a zip or tar (`api/files/operations.py`,
`fs_archive_extract`, which handles zip and tar only, `services/fs_transfer.py`). To get one file
out of a 6 GB disc image (a driver, a manual, a film's `VIDEO_TS`) a person downloads the whole
image.

What Kiboto has to build on:

- USB disks are mounted on request under `/mnt/disks` through the host door
  (`hardware/usb_mount.py`, door operations `usb.open` / `usb.eject`).
- Listings that might hang run in a separate process with a time limit
  (`api/files/browse.py`, `_scan_remote_dir_isolated`).
- Companion's container has `SYS_ADMIN` but no loop devices (`unraid/kiboto.xml` allows block
  majors 8 and 259, not 7).

### What others do

- **Synology File Station:** "Mount Virtual Drive" mounts an ISO as a read-only folder inside a
  shared folder (kernel loop mount, up to a fixed number of images).
- **Asustor ADM:** mounts an ISO as a read-only shared folder.
- **QNAP File Station:** mounts ISO images as read-only shared folders.
- **Windows and macOS:** double-click mounts it as a drive.

### Options

| | How | For | Against |
| --- | --- | --- | --- |
| **A. Kernel loop mount through the door** | `mount -o loop,ro,nosuid,nodev,noexec -t iso9660\|udf` under a Kiboto folder | A real folder: every feature works, fast | The kernel parses a file anyone with write access to a share could have made (the ISO 9660 and UDF drivers have had bugs); needs root; Companion has no loop devices |
| **B. A user-space reader, no mount** | Read the image's directory with a library, serve each file as a byte range of the image | No root, no kernel parsing, works on both editions; reading a file is a plain range read of the `.iso` (ISO 9660 and UDF store files as extents) | Not a real folder: the File Explorer needs an "inside an image" location; no SMB access to the inside |
| **C. Extract on open** | Unpack to a temporary folder | Simple | Copies gigabytes; fills disks |

### Proposed design

**Option B.** A disc image opens as a read-only location in the File Explorer, served by a small
reader in a separate process.

1. **The reader.** A sandboxed child process (as `_scan_remote_dir_isolated` does), started per
   request with a time limit, reads the image's directory (ISO 9660 with Joliet and Rock Ridge
   names, and UDF for images that have it, such as Windows installers) and answers JSON: for
   each entry, name, size, date and, for files, the extents (offset and length in the image).
   It never writes. A directory over 50,000 entries or nesting over 32 levels is refused.
   Library: `pycdlib` (pure Python, LGPL-2.1, reads ISO 9660, Joliet, Rock Ridge and UDF) as a
   new dependency, or `bsdtar` from Debian's `libarchive-tools` for listing only (open
   question 2).
2. **The location.** Inside the File Explorer an image is a folder whose path is the image's path
   plus an inner path: `{image: "/mnt/user/Software/win11.iso", inner: "/sources"}`. Breadcrumbs
   show `Software › win11.iso › sources`, with a disc icon on the image. The pane (phase 1's pane
   object) knows the location is read-only: no paste, no rename, no delete, no new folder.
3. **Reading a file inside.** `GET /api/fs/image/file?image=&inner=` opens the `.iso`, checks the
   extents lie inside it, and serves them with `Range` support: previews, video with seeking, and
   downloads work without extracting. A file split over several extents is served piece by piece.
4. **Copying out.** Select entries, Copy, paste into a writable folder: a transfer task
   (`fs_transfer`, beside `submit_archive_extract`) that copies the byte ranges, with the phase 1
   conflict answers. Download as zip works on a selection inside an image.
5. **Cache.** The directory of an image is cached by (path, size, mtime) for 10 minutes, bounded
   to 16 images, so browsing inside does not re-read the image.
6. **Later, same location type:** zip, 7z and tar archives ("look inside before extracting").
   Not part of this step.

### Kiboto's rules

- **Sleeping disks:** opening an image reads it, so it follows the rule for opening a file: an
  image on a sleeping disk asks first, as a preview does. Nothing reads images in the background
  (no thumbnails of images' insides, no indexing).
- **Per-person access:** every request checks the **image file** with `check_user_path_access`
  (read). Who may read the image may read inside it; nothing inside can widen that.
- **Kids and guests:** same as any file they may read.
- **Encrypted folders:** an image inside an open encrypted folder opens like any file there; the
  reader writes no copy anywhere.
- **Phones out:** nothing.
- **No kernel parsing of people's files, no root:** the reason for option B.

### API sketch

- `GET /api/fs/image/browse?image=&inner=&offset=&limit=` → `{entries:[{name, inner, is_dir,
  size, mtime}], total, label, format: "iso9660"|"udf"}`; `409 not_an_image`, `422 too_complex`,
  `asleep` like a listing.
- `GET /api/fs/image/file?image=&inner=` → bytes, `Range` supported.
- `POST /api/fs/image/extract` `{image, inner_paths:[...], destination_dir, policies?}` → transfer
  task.

### UI sketch

- Right-click an `.iso`: **Open as folder** (double-click still downloads or previews, as today;
  open question 3). Inside, a strip above the list: "Inside win11.iso. Read-only. Copy files out
  to change them."
- The Inspector shows the image's label, format and the total size of its files.

### Risks

- A crafted image could make the reader loop or use much memory. Mitigation: a separate process,
  a time limit, a memory limit (`resource.setrlimit`), entry and depth caps.
- Hybrid images (a Linux live image that is also a disk with partitions) list only their ISO 9660
  part. Said in the strip when the image has a partition table.
- UDF 2.5 and later (Blu-ray) may not be readable by the chosen library; the strip says
  "This kind of disc image can't be opened here" rather than showing a partial list.

## Part 2: column view

### Problem

The File Explorer has two views, list and icons (`components/file-manager.js`, `viewMode`
`'list'` / `'icon'`, `setViewMode`). Deep folder trees (photos by year and month, projects) mean
many back-and-forth clicks. macOS Finder's column view shows the path as side-by-side lists:
click a folder, its contents open in the next column.

### Options

- **A. A third view mode in the existing pane:** columns of the current path's ancestors, each a
  listing, with a preview column for one selected file.
- **B. The phase 2 split view used as columns:** wrong tool; splits are independent panes.

### Proposed design

**Option A**, desktop only.

1. **Columns.** One column per folder from the location's start (the sidebar place it was opened
   from) to the current folder, then the selected folder's contents, then a preview column when
   one file is selected (the Inspector's preview, smaller). Columns are 240 px, resizable, and
   scroll sideways; the current one is kept in view.
2. **Listings.** Each column is a normal `/api/browse` listing through phase 1's cached, paged
   listings, so ancestors already seen cost nothing. Each column is a virtual list (phase 1's row
   reuse) so a 10,000-item folder scrolls smoothly.
3. **Keyboard.** Up and Down move in a column, Right enters a folder (or focuses the preview),
   Left goes back a column, type-to-jump works per column; `aria-level` per column, the columns as
   a `tree`-like group with labelled lists for screen readers.
4. **Selection and actions** belong to the focused column; copy, move, rename and the context menu
   work as in list view. Drag between columns moves, as between windows.
5. **Phones:** not offered (the phone stays one list with the breadcrumb). Narrow windows on a
   desktop fall back to list view below 600 px, and return when widened.
6. **Remembered** per person like the other view settings (account preference sync), and per
   window in the saved window state.

### Kiboto's rules

- **Sleeping disks:** opening a deep path directly (from search, Recent or a bookmark) would list
  every ancestor. A column is listed only when its folder's disks are awake
  (`is_backing_disk_in_standby`); otherwise the column shows "Asleep. Show anyway" and listing it
  follows the usual ask-before-waking rule. Most ancestors sit on the same disk as the folder
  being opened, which is awake by then.
- **Per-person access:** ancestors above a person's shares have level `list` (`share_access`):
  their columns show only the way down (the folders that lead to shares), as the root listing
  already does. Nothing new is readable.
- **Kids, guests, encrypted folders, phones out:** nothing changes; column view is a way of showing
  listings the person already may see.

### API

None new. `GET /api/browse` with phase 1's paging and `dirs_only` as needed.

### Risks

- Many columns on a deep path mean many listings at once. Mitigation: columns load from the right
  (the current folder first), ancestors from cache, at most 3 listings in flight.
- Wide layouts and the window's minimum size: the fallback to list view under 600 px.

## Editions

Both parts work on Kiboto OS and Companion alike (no root, no loop devices, no door).

## Effort

**M** for disc images (reader and limits M, routes S, location type in the pane M, copy-out
task S). **M** for column view (view and keyboard M, accessibility and fallback S).

## What to test

1. Disc images, unit: small images kept as test files (ISO 9660 with Rock Ridge, Joliet only, and
   UDF, made once with `xorriso` and `mkudffs`), plus a Debian netinst on the test machine;
   names, sizes and extents match what the kernel shows when mounted on the test machine; a truncated image and a looping
   directory are refused within the time limit and memory cap.
2. Disc images, access: a kid cannot open an image in a folder they can't read (403 on browse and
   file); a guest can preview inside an image in a share granted to them, and cannot copy out
   into it (read-only).
3. Video inside an image: seeking in a `.vob` or `.mkv` inside works through `Range`.
4. Sleep: an image on a sleeping disk asks before opening; nothing reads it otherwise.
5. Column view (vitest + the review harness): keyboard paths, `aria` attributes, fallback under
   600 px, an asleep ancestor shows the "Asleep" column and lists nothing.

## Owner's answers (3 Dec 2026)

1. **How to open disc images:** a user-space reader with no mount and no root.
2. **Which reader:** the `pycdlib` Python library.
3. **Double-click on an `.iso`:** unchanged; "Open as folder" on right-click.
4. **Column view on phones:** not offered; desktops only.

## Built (3 Dec 2026)

- `services/disc_image_reader.py` runs as its own process (`python -I`, no Kiboto imports) with a
  45 s time limit (`services/disc_image.py`), a 768 MB memory limit and 40 s of processor time
  (`resource.setrlimit`; macOS refuses the memory limit, the time limits hold), and refuses more
  than 50,000 entries or 32 levels. Names come from UDF, else Rock Ridge, else Joliet, else ISO 9660
  without `;1`. For each file it prints the extents in the image: ISO 9660 records follow their
  continuation records (files over 4 GB), UDF allocation descriptors are placed from the
  partition's start; a small UDF file kept inside its own entry is listed but can't be opened
  (`readable: false`). Every extent is checked to lie inside the image.
- `services/disc_image.py` caches a directory by (path, size, mtime) for 10 minutes, at most 16
  images, serves a file as byte ranges of the `.iso`, and copies entries out as a transfer task
  (`fs_transfer.submit_work`, shown like an extraction) with "keep both" (`name (2)`) or "skip" for
  a taken name. The per-item conflict answers of a normal paste are not offered for a copy out of
  an image: names are kept beside.
- `api/files/disc_image.py`: `GET /api/fs/image/browse` (an image on a sleeping disk that is not
  cached answers 428 `folder.wake` first, as a folder there does), `GET /api/fs/image/file` (Range,
  206, `download=1`), `POST /api/fs/image/extract`. Every request checks the image file with
  `check_user_path_access`; extracting checks write access to the destination.
- File Explorer (`components/fm-disc-image.js`): the location is `<image>::<folder inside>`;
  right-click an `.iso` for **Open as folder**; inside, a strip says "Inside win11.iso. Read-only.
  Copy files out to change them." (and that only the disc part of a hybrid image is shown); the menu
  offers open in a new tab, download and copy; pasting or dropping the copied entries into a folder
  copies them out. Breadcrumbs show `win11.iso`; Up from the image's top goes to its folder. No
  thumbnails, folder sizes or video marks are asked for inside an image.
- Not built as written: the Inspector's image label and format (the strip names the image) and
  "Download as zip" of a selection inside an image.
- Column view (`components/fm-columns.js`): a fourth view mode beside list, compact and icons, in
  the View menu and remembered with the other view settings (`FilesView.view = "column"`). Columns
  of the folders on the way (from the server's place, at most 8), the current folder and a preview
  column for one selected item; 240 px columns, each drawn as it scrolls. Listings are asked for
  without waking a disk (428 shows "Asleep." with **Show anyway**, which asks before waking), kept
  30 s, at most three at once. Up and Down move in the current column, Right opens the selected
  folder, Left goes back a column with the folder left selected; each column is a listbox labelled
  with its folder's name (listboxes take no `aria-level`, so the order is the columns' order). Phones and windows under 600 px show the list; a search shows its hits as a
  list. Not built as written: resizable columns and dragging between columns.
