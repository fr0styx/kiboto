# ADR 0023: Phone photo and folder uploads that carry on after the phone sleeps

- **Status:** Accepted, built (3 Dec 2026): resumable uploads with sessions kept in
  `data/uploads.db`, "Add photos" on phones and the camera backup guide; no native app. Not yet tried
  on real phones (see "Built" at the end)
- **Date:** 2026-12-03
- **Decides:** how uploads from a phone (photos from the camera roll, many files, a folder) pick
  up where they stopped after the screen locks, the browser is put away or the server restarts,
  and what Kiboto offers for automatic camera backup without an app of its own

## Problem

What happens today:

- **The File Explorer** (`components/fm-upload.js`, `sendOne`) sends a file of up to 16 MB in one
  request (`POST /api/fs/upload`), and a larger one in 16 MB pieces, one after another:
  `POST /api/fs/upload/init`, `/fs/upload/chunk?upload_id=&chunk_index=`, `/fs/upload/complete`
  (`api/files/uploads.py`). A piece that fails ends the file's upload. There is no retry and no
  way to ask which pieces arrived.
- **The server** keeps upload sessions in memory (`_CHUNKED_UPLOADS`), for 24 hours
  (`UPLOAD_SESSION_TTL`). Pieces are staged inside the destination folder
  (`.kiboto_staging_<id>_<name>`), noted in the data folder so leftovers are swept
  (`services/upload_staging.py`); the sweep drops every entry made before the process started,
  because its session is gone. A restart or an update ends every upload in progress.
- **Phones:** Kiboto is an installable web app (`frontend/public/manifest.json`, service worker
  `frontend/public/sw.js`). Android's share sheet can send files to it (`share_target`), which
  the service worker posts one by one, each whole, to `POST /api/fs/inbox` (the person's
  `Inbox` folder). iPhones do not support web share targets. **Kiboto has no iPhone or Android
  app** (no native code in the repository).
- When a phone locks its screen or the browser goes to the background, the page stops running
  within seconds (iOS) or minutes (Android). The request in flight fails. With today's code, a
  500-photo upload stops at the photo it was on, and the rest never start.

Also found while reading: `fs_upload_init` makes the upload id twice. The quota hold
(`user_spaces.check_upload`) is taken under the first id and released under the second, so each
large upload leaves its size held against the person's quota until the server restarts. This is
a bug in today's code, to be fixed on its own before this design.

## What others do

- **Synology:** Synology Photos and DS file apps back up the camera roll in the background
  (native apps); File Station's web upload does not resume.
- **QNAP:** Qfile and QuMagie apps with background camera upload.
- **Nextcloud:** its apps auto-upload; its web upload uses resumable chunked uploads (v2 chunking).
- **Immich:** its app backs up in the background; Kiboto can already run Immich and search it per
  person (`services/immich_photos.py`).
- **Web standard:** tus (resumable uploads over HTTP) is what many web uploaders use to resume.
- **Background Fetch and Background Sync** let a web app keep sending while hidden, in Chrome on
  Android only; Safari on iPhone has neither.

## Options

| | What it is | For | Against |
| --- | --- | --- | --- |
| **A. Make Kiboto's own chunked upload resumable** | Sessions survive restarts, the page asks which pieces arrived and sends the rest when it comes back | Small change on both ends; keeps quota, conflict and malware checks | The page must be open to send |
| **B. tus protocol** | A standard resumable server | Clients exist | A second upload path beside today's, with its own checks to redo |
| **C. Background Fetch (Android Chrome)** | The browser sends while the page is hidden | Truly background on Android | Not on iPhone; an extra path |
| **D. A native Kiboto app** | iPhone and Android apps with background upload | Real camera backup | Two apps to build, sign, publish and keep up; App Store accounts |
| **E. Point people to apps that exist** | PhotoSync and similar over Kiboto's WebDAV, or the Immich app | Background backup today, no app of Kiboto's | Another app to install; set-up steps |

## Proposed design

**A for the web upload everywhere, E written up as Kiboto's camera backup guide, D not now.**

### 1. Sessions that survive

- Upload sessions move from memory to a small database in the data folder (`data/uploads.db`,
  SQLite): id, owner, destination, file name, size, piece size, pieces received with their size
  and SHA-256, the conflict answer, created and last-touched times.
- The staging folder stays inside the destination folder, as today. For a destination inside an
  open encrypted folder, the file name in the database is replaced by its hash, and the real name
  is kept in a small file inside the staging folder, so no name from an encrypted folder is
  written outside it.
- `upload_staging.sweep` keeps entries whose session is in the database and younger than the
  limit, instead of dropping everything older than the process.
- Limit: 72 hours since the last piece (open question 3), with the quota held for the whole time,
  and at most 20 unfinished uploads and 20 GB staged per person.

### 2. Asking what arrived

- `GET /api/fs/upload/{id}` → `{received:[indexes], bytes, total_chunks, expires_at}`, from the
  database only (no disk is touched, so a status check never wakes the destination's disk).
- `POST /api/fs/upload/find` `{dir, filename, size, last_modified, fingerprint}` → the person's
  own unfinished upload of that file, if any. The fingerprint is the SHA-256 of the file's first
  and last MiB with its size, so a re-picked photo is recognised after the page was closed.
- Each piece may carry `X-Chunk-SHA256`; a piece that does not match is refused (422) and sent
  again. The whole-file SHA-256 check at the end stays.

### 3. The page carries on

- The upload queue in `fm-upload.js` keeps, per file, the upload id and what it sent; the list of
  unfinished uploads (names, sizes, ids, folders; never file contents) is kept in the browser's
  storage.
- A piece that fails is tried again after 2, 5, 15 and 30 seconds. When the page comes back
  (`visibilitychange` to visible, `online`, `pageshow`), each unfinished file asks
  `GET /api/fs/upload/{id}` and sends only the missing pieces.
- Pieces are 4 MB on phones and 16 MB elsewhere (the server already allows smaller pieces:
  `fewest <= total_chunks`), two at a time; one at a time on a slow or metered connection where
  the browser says so.
- If the browser threw the page away while it was hidden (iPhones do this to save memory), the next
  visit says: "4 uploads stopped when the phone slept. Choose the same photos to continue." Re-picked
  files are matched with `/upload/find` and continue from their last piece.
- While uploading with the page in front, the page asks the phone to keep the screen on (Screen Wake
  Lock, in Safari since iOS 16.4 and in Chrome), with a "Let the screen turn off" button. The
  transfer centre shows "Paused: the phone is asleep" for hidden pages.
- On Android, files shared to Kiboto from the share sheet go through the same resumable path in the
  service worker, instead of one whole request per file.

### 4. Photos and folders from a phone

- **Add photos** (phones): the photo library picker (`accept="image/*,video/*"`, `multiple`).
  iPhones may hand the browser converted copies (JPEG instead of HEIC, a smaller video); the dialog
  says so and offers **Choose from Files** (`accept="*/*"`), which gives the originals.
- **Only new photos:** at `init`, a file whose name, size and fingerprint match a file already in
  the destination is answered `already_there` and skipped, so choosing "all photos from this week"
  again sends only what is new.
- **Sort by date taken** (a tick, remembered per person): files land in `<folder>/<year>/<month>/`
  by the date in the photo, reusing `services/photo_import.py`'s `file_entry`.
- **Folders:** an **Upload folder** button on desktops (`webkitdirectory`) beside today's drop of
  folders; on phones, where browsers can't pick folders, the photo picker and Files picker with
  many files.
- Destination by default: the person's own `Phone uploads` folder in their home, chosen once and
  remembered per person and per device.

### 5. Automatic camera backup, without an app of Kiboto's

A guide in Kiboto (Help, and a card under "Add photos"): "Back up your phone's camera
automatically" with two ways that already work, both off until the person sets them up:

- **PhotoSync or another WebDAV app** to Kiboto's WebDAV address
  (`services/webdav_engine.py`, port 8084 and `/webdav`), signing in with the person's account.
- **The Immich app**, when Immich runs on Kiboto.
- **iPhone Shortcuts** "Save to Kiboto" in the share sheet, with an API token limited to the
  person's `Phone uploads` folder (tokens limited to folders exist: COMP-06,
  `path_access.within_token_folders`), posting to `/api/fs/inbox`.

A native Kiboto app is not part of this design (open question 1).

## Kiboto's rules

- **Sleeping disks:** an upload writes to its destination, which the person chose; that is the
  person's own action (on Unraid most shares write to the cache pool first). Status checks, the
  sweep and the "find" answer read the database only; the sweep still leaves staging folders on a
  sleeping disk alone until it wakes.
- **Per-person access:** every piece checks the session's owner (as today) and `complete` checks
  write access again; `find` only returns the person's own uploads.
- **Kids and guests:** kids upload into their own folder and shares where they have write; quota
  holds for the whole upload. Guests have no write scope (`users_db.py`, role `guest`) and get no
  upload buttons.
- **Encrypted folders:** pieces stay inside the encrypted folder; no file name from it is written
  outside it.
- **Phones out:** nothing. The guide's apps talk to Kiboto only.
- **Malware scan, conflict answers, Recycle Bin on replace, activity log:** unchanged, at
  `complete`.

## Data model

`uploads` (`id TEXT PRIMARY KEY, owner, dest_dir, name_or_hash, size, chunk_size, total_chunks,
on_conflict, fingerprint, created_at, touched_at`) and `upload_chunks` (`upload_id, idx, bytes,
sha256`, primary key `(upload_id, idx)`). Browser: `localStorage['kb.uploads']` =
`[{id, name, size, lastModified, dir, fingerprint}]`, wrapped in try/catch (private windows).

## API sketch

- `POST /api/fs/upload/init` gains `fingerprint`, `last_modified`, `sort_by_date`; may answer
  `{status: "already_there", path}`.
- `GET /api/fs/upload/{id}` (new), `POST /api/fs/upload/find` (new), `DELETE /api/fs/upload/{id}`
  (new: cancel, releases the quota and removes the staging folder).
- `POST /api/fs/upload/chunk` accepts `X-Chunk-SHA256`; sending a piece again replaces it.

## UI sketch

```
Uploading 212 photos to Phone uploads
████████████░░░░░░░░  96 of 212 · 1.2 GB of 2.6 GB
Paused: the phone is asleep. It carries on when you come back.
[ Let the screen turn off ]                     [ Cancel ]
```

## Editions

Kiboto OS and Companion alike.

## Effort

**M** (session database and sweep S, status/find/cancel routes S, piece checksums S, page queue
with retries and resume M, phone pickers, date sorting and "only new" M, guide S). The quota-hold
bug fix is **S** and goes first.

## Risks

- **iPhones end hidden pages quickly.** The design does not pretend otherwise: the upload continues
  when the page is back, and the guide offers real background backup through other apps.
- **Staged space:** 72 hours of unfinished uploads hold disk space and quota. Mitigation: per-person
  caps, the transfer centre lists them with Cancel, and the sweep.
- **Fingerprint clashes:** two different files with the same size and the same first and last MiB.
  Mitigation: the whole-file SHA-256 at `complete` still decides; a clash fails loudly and the file is
  sent again from the start.
- **Browser storage cleared:** the list of unfinished uploads is lost; `find` still recognises
  re-picked files.

## What to test

1. Unit: sessions survive a restart (a new app instance reads `uploads.db`), the sweep keeps live
   sessions and drops expired ones, the quota hold is released on complete, cancel and expiry (the
   test that would have caught today's bug), piece checksum refusals, `find` returns only the
   person's own uploads, `already_there`, names hashed for encrypted destinations.
2. vitest: the queue retries with back-off, resumes on `visibilitychange`, sends only missing pieces,
   and asks to re-pick after a page reload.
3. Kiboto OS test machine: a 2 GB upload, the server restarted halfway, the upload completes and the
   file's SHA-256 matches.
4. Real phones (an iPhone with Safari, an Android phone with Chrome): 300 photos, lock the phone for
   five minutes mid-way, unlock: the upload carries on; kill the browser: re-pick, only the rest is
   sent.
5. Sleep: with the destination's disk asleep, opening the transfer centre and status checks leave it
   asleep (`hdparm -C`).

## Owner's answers (3 Dec 2026)

1. **A native Kiboto app:** not now; resumable web uploads and a guide to PhotoSync over WebDAV, the
   Immich app and an iPhone Shortcut with a folder-limited token.
2. **Default destination:** a `Phone uploads` folder in the person's home.
3. **How long an unfinished upload waits:** 72 hours since the last piece.
4. **Sort by date taken:** an option, off unless the person ticks it.
5. **The quota-hold bug:** fixed on its own before this work; it stays fixed (the hold is taken and
   released under the same upload id, and taken again after a restart for each upload still open).

## Built (3 Dec 2026)

- `services/upload_sessions.py`: `data/uploads.db` (SQLite, profile `uploads`) with `uploads` and
  `upload_chunks` as in the data model, plus the asked destination, `last_modified`, `sort_by_date`
  and the staging paths. For a destination inside an open encrypted folder only a hash of the name
  is stored; the name is kept in `.name` inside the staging folder. At most 20 unfinished uploads
  and 20 GB staged per person (429 `too_many_uploads`, 507 `too_much_staged`).
- `api/files/uploads.py`: `init` gains `fingerprint`, `last_modified`, `sort_by_date` and
  `total_chunks` and may answer `{status: "already_there", path, name}`; `GET /api/fs/upload/{id}`
  answers `{upload_id, received, bytes, total_chunks, chunk_size, expires_at}` from the database
  only; `POST /api/fs/upload/find` matches the person's own upload by name, size, fingerprint and
  folder; `DELETE /api/fs/upload/{id}` cancels (staging folder removed, quota released); a piece with
  a wrong `X-Chunk-SHA256` is refused (422 `chunk_checksum`), a piece sent again replaces the one
  before. `GET /api/fs/phone-uploads` makes and names the person's `Phone uploads` folder. After a
  restart the quota holds of the open uploads are taken again once (`user_spaces.keep_hold`).
- Expiry: 72 hours after the last piece; an upload whose destination's disk is asleep waits until it
  wakes. `upload_staging.sweep` keeps the staging folder of a live session and, when it removes an
  old one, drops the session and its hold.
- The page (`components/fm-upload.js`, `fm-upload-resume.js`): 4 MB pieces on phones and 16 MB
  elsewhere, two at a time (one where the browser says the connection is slow or metered), each
  with its SHA-256; a failed piece is tried again after 2, 5, 15 and 30 s, only while the page is in
  front, asking first whether it arrived after all; unfinished uploads (names, sizes, ids, folders,
  fingerprints; never contents) are kept in `localStorage['kb.uploads']` for 72 hours; a file chosen
  again continues from its last piece. Screen Wake Lock while uploading on a phone, with "Let the
  screen turn off"; the transfer centre says "Paused: the phone is asleep" while the page is
  hidden. Cancel ends the upload on the server.
- **Add photos** (phones, the "+" sheet; `components/fm-phone-upload.js`): Phone uploads or this
  folder (remembered per person on the device), "Sort into year and month folders by the date
  taken" (the person's `uploads.sort_by_date`, off), **Choose photos** (`image/*,video/*`) and
  **Choose from Files** (the originals), the note about converted copies on iPhones, and the
  re-pick notice for uploads that stopped. Desktops get **Upload a folder…** in the menu of a
  folder's empty space (`webkitdirectory`).
- The guide (from Add photos): PhotoSync or another WebDAV app (port 8084 or `/webdav`), the Immich
  app, and an iPhone Shortcut with an API token limited to the Phone uploads folder. The Shortcut
  posts to `POST /api/fs/upload?path=<Phone uploads>&filename=<name>` rather than `/api/fs/inbox`:
  a token limited to the Phone uploads folder can't write to the Inbox.
- **The Android share sheet (F19, 4 Dec 2026):** the service worker sends shared files into the
  person's Phone uploads through the upload sessions, as the web uploader does: `GET
  /api/fs/phone-uploads`, then `init` (`keep_both`), 4 MB pieces with their SHA-256 (a piece is sent
  again after a network blip, up to three times; a refusal cancels the session) and `complete`. An
  empty file, or a NAS without the folder route, takes `POST /api/fs/inbox`, which an older
  installed app also still uses: it now saves into Phone uploads as well (files already in the old
  `Inbox` stay there).
