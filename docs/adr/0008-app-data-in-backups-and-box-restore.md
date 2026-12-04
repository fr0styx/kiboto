# ADR 0008: App data in the backup plans, and a whole-box restore that brings the apps back

- **Status:** Accepted, built (the owner's answers of 3 Dec 2026: new off-site copies tick "Apps and
  their data"; database dumps by default and a per-app opt-in "stop while backing up"; a restore asks
  before it uses a tag's current image when the recorded digest is gone). See "As built" below.
- **Date:** 2026-12-03
- **Decides:** how apps and their data become part of the ordinary backup, and in which order a
  whole-box restore puts settings, files and apps back

## Problem

Most of the pieces exist, but they do not add up to "my apps came back":

- On Kiboto OS each app keeps its files in its own folder under `appdata` on the first pool
  (`services/apps_place.py`), named volumes included (`compose_apply.volume_dir`,
  `compose_apply.py:482`). An off-site backup copies only the folders a person picked
  (`offsite_backup.save_repo`, `paths`), so `appdata` is protected only if someone thought of it.
- Each off-site run dumps the databases first (`backup_hooks.run_dumps`, called from
  `offsite_backup.backup`, `offsite_backup.py:612`) and stores a copy of the settings, so the
  recovery kit can bring a whole box back (`services/box_restore.py`).
- The restore order is wrong for apps. The guide says: settings first (Kiboto restarts), then
  files (`docs/BACKUP_GUIDE.md`, "Recover on new hardware"). On Kiboto OS the restart after the
  settings starts every app folder that has a Compose file and no container (`main.py:614-616`,
  `services/apps_back.py`). If `appdata` was not restored yet, apps start on empty folders and
  make fresh databases. The files restore that follows runs with `--overwrite never`
  (`box_restore._files_plan`, `box_restore.py:243`), so it keeps those fresh files and skips the
  backed-up ones. The app looks restored and holds none of its data.
- App backups of one app (`services/app_backup.py`) live beside the apps on the same pool. They
  help with a bad update, not with a lost box.

## What others do

- **umbrelOS 1.5:** backups to a NAS or USB disk include every app and its data; a restore puts
  the data back first, then reinstalls each app from the store.
- **Synology Hyper Backup:** an "Applications" step backs up packages with their settings; a
  restore reinstalls them.
- **Unraid (Appdata Backup plugin):** stops containers, archives `appdata`, restores it, and the
  apps come back from saved templates ("Previous Apps").
- **TrueNAS:** app datasets replicate like any dataset; apps are not reinstalled for you.

## Proposed design

### In the backup plan

- **"Apps and their data" is one entry** in the folder list of Backup → Your folders, next to the
  shared folders. It stands for the apps' folder (`apps_place.recorded()`), so the person never
  types a path. The "Are your files safe?" verdict (`backup_verdict.py`) counts it like a folder:
  apps installed and no copy outside counts as Not protected.
- **New off-site copies tick it by default** when apps are installed. Existing copies are not
  changed; the Backup page offers "Add your apps to this copy" once.
- **An app list in each backup version.** Each run writes a small `apps.json` beside the settings
  copy: per app its name, catalog id and version, image digests, the Compose file's hash, and the
  folders it uses, including any bind mount outside `appdata` (a media share, a config folder).
  A mount outside the backed-up folders is named on the page ("Plex's library folder is not in
  this copy"), the way `skipped_mounts` should already be shown for app backups.
- **Consistency stays as it is:** database dumps before the copy (`backup_hooks`). An app may be
  marked "stop while backing up" (a few seconds to minutes) for software with no dump support.
  Off by default per app.

### The whole-box restore

The restore becomes one guided flow with a fixed order (setup wizard → *Restore from a recovery
kit*, and Backup → Off-site):

1. **Connect** the kit (as now, `box_restore.connect`).
2. **Settings**, staged and applied at a restart (as now). New: the restart **does not start the
   apps** while a whole-box restore is in progress. A flag file in the data folder (`restore.json`,
   state `files_pending`) makes `apps_back.start_soon()` wait.
3. **Files**, `appdata` first, then the shared folders. The `appdata` part restores with
   `--overwrite always` into folders that are empty or were made since the settings came back;
   for an `appdata` folder that already holds older files the page asks.
4. **Apps**: a list from `apps.json` with a tick per app, all ticked. Kiboto applies each Compose
   file through `compose_apply` (as `apps_back.start_one` does), in the start order of
   ADR 0012, pulling the recorded digest first and the tag only if that digest is gone. An app
   that asks for host-level access waits for a person (on Kiboto OS the admin's password,
   `services/elevation_password.py`). A catalog app whose files are missing is offered as a fresh
   install instead.
5. **Done:** one summary (started, waiting for an OK, failed with the reason) and the flag is
   cleared.

### APIs (new)

- `GET /api/backup/offsite/{repo}/versions/{id}/apps`: the app list of a version.
- `POST /api/backup/restore-box/apps` `{repo, version, apps: [names]}`: step 4 as a job
  (`jobs.job_manager`), followed like other jobs.
- `GET /api/backup/restore-box/state`: where the flow stands, so a page reload or a second admin
  sees the same step.

## Safety and privacy

- Off by default where it changes behaviour: existing backup plans are not widened by themselves.
- A restore never overwrites newer files without asking; the restore flag only holds apps back.
- Restored apps keep their stored secrets (sealed in the settings copy); nothing new is sent out.
- The scheduled backup already waits while its drives sleep (`services/sleep_wait.py`); nothing
  here adds a timer that reads the pools.
- Kiboto never restarts the machine; the one restart is Kiboto's own service, as today.

## Editions

- **Kiboto OS:** everything above; `appdata` and named volumes are on the pool.
- **Companion:** Kiboto backs up only the apps it manages (label `com.kiboto.managed`). Their
  folders are wherever the host keeps them (`/mnt/user/appdata` on Unraid); named volumes stay in
  the host's Docker folder and are named as "not in this copy" unless the app was made with
  folders. Apps the host manages (Unraid templates, TrueNAS apps) are the host's to back up.

## Effort

**L** (backup entry and app list M, restore flow and the apps step M, tests across both
editions).

## Risks

- Apps whose data is mostly outside `appdata` (media libraries) restore their settings but point
  at folders that may not be back yet. Mitigation: they are listed; the apps step waits until
  those folders' restore is done.
- A digest gone from its registry forces a newer image onto old data. Mitigation: say so before
  pulling; database apps with a major version jump get the existing upgrade warning
  (`whole_app.database_upgrades`).

## What to test on a VM

- Install three apps (one with Postgres), back up to a USB-like disk, wipe the VM, reinstall
  Kiboto OS, restore from the kit: each app starts with its old data; Postgres from the dump.
- Restore with `appdata` left out of the copy: the page says so; no app starts on empty folders.
- Stop the files step half way and run it again; then the apps step.
- An app with host network: waits for the password; starts after it.
- Companion on a Debian VM with Docker: only Kiboto-managed apps are listed.

## The owner's answers (3 Dec 2026)

1. New off-site copies tick "Apps and their data" by default: yes. Existing copies are not changed.
2. Database dumps by default, and "stop while backing up" offered per app, off until a person ticks it.
3. When a recorded digest is gone, the restore asks before it uses the tag's current image.

## As built

- **The entry.** A backup record has `apps` (bool) and `apps_offered`. `offsite_backup.save_repo`
  keeps `apps` as it was when the caller leaves it out, and a new record starts with it off: the
  pages (Protect this Kiboto, the Off-site form) tick the box for a new backup when apps are
  installed, so a backup made by any other path (a backup buddy, a converted copy job, a kit
  connected for a restore) is never widened by itself. A backup made before shows "Add your apps to
  this copy" / "Not now" once. What the entry stands for is worked out at each run
  (`services/backup_apps.py`, `folders`, `paths_for`): the apps' folder on Kiboto OS; the folders of
  the apps Kiboto made (label `com.kiboto.managed`) on Companion. A backup of only the apps needs no
  shared folder.
- **Which apps there are** is asked of Docker (Compose project labels), never by listing a pool.
  The Backup page gets `apps: {count, names, stop}` with `GET /api/offsite`.
- **Each run** dumps the databases in every copied folder (`backup_hooks`, unchanged), stops the
  running apps marked "stop while backing up" whose folder is copied for the restic step only and
  starts them again whatever happened (`backup_apps.stopped_for_backup`), and writes `apps.json`
  beside the settings copy (`backup_apps.manifest`): per app its folder, whether it is in this copy,
  the Compose file's sha256, each service's image with the registry digest it ran, the data folders
  it binds, those outside the copy and its named volumes, and whether it stops for backups. The
  record keeps `apps_seen` and `apps_outside`; the page names each app's folders and volumes that are
  not in the copy.
- **The verdict** gets the line `apps_out` (Needs a look) when the last backup saw apps and no backup
  holds them. It reads the backups' own records, so it asks neither Docker nor the pools. A box that
  installs its first apps shows the line after its next backup.
- **Where a restore stands** is `box_restore.json` in the data folder (`services/box_restore_apps.py`),
  never part of a settings export. `restore_settings` writes `files_pending`; the restart that
  applies the settings does not start apps while it says `files_pending`, `apps_pending` or
  `apps_running` (`apps_back.start_all`). The flag names the backup by location, because the restored
  settings bring the backup back under its old id.
- **Files.** During a whole-box restore the apps' folders are restored first. They get
  `--overwrite always` when nothing in them is older than the moment the settings came back (a scan
  that stops at 20,000 entries; more counts as older). Otherwise `POST .../restore-all` answers 409
  with `ask: "apps_overwrite"` and the folders; the page asks "Replace with the backup" / "Keep what
  is there" / Cancel and sends `apps_overwrite`. The answer is kept, so a files restore that stopped
  half way runs again without asking. Shared folders stay `--overwrite never`. A finished files job
  moves the flag to `apps_pending`.
- **Apps.** The list of a version comes from the settings copy of the same run (the newest one dated
  no later than the version). Each ticked app is checked in this order: its Compose file is there
  (else `no_files`: the page says to install it again from the App Store), the data folders it uses
  outside the copy exist (else `folders_missing`, it waits), then each image: already here at the
  recorded digest, or pulled as `repo@digest` and named with its tag again; a digest the registry no
  longer has gives `needs_tag_ok` with the registry's answer, and the page offers "Use the current
  image", which sends the image in `use_tag`. Then the Compose file is applied as at any start after
  a restore (`apps_back.start_one`); an app that asks for host-level access gives `needs_ok` and is
  started under Apps with the admin's password, as before. The results stay in the flag (`done`)
  until a person presses "Finish the restore".
- **APIs** (under `/api/offsite`, beside the restore routes that were there):
  `GET /offsite/repos/{repo}/snapshots/{id}/apps` (read), `POST /offsite/repos/{repo}/restore-apps`
  `{snapshot, apps, use_tag}` (admin, a job), `GET` and `DELETE /offsite/restore-state`,
  `POST /offsite/repos/{repo}/apps` `{apps}` (the offer), `PUT /offsite/apps/{name}/stop` `{stop}`,
  `apps` on `PUT /offsite/repos` and `apps_overwrite` on `restore-all`.
- **Start order (A15, 4 Dec 2026).** The apps step starts the ticked apps in the household's one
  start order for apps and machines (ADR 0012, `start_order.apps_in_order`), which came back with
  the settings in step 1; apps not in that list follow by name, and name is the tie-break. The walk
  of ADR 0012 then waits and restarts as it does after any start.
- **Not built here.** A catalog app whose files
  are missing is named, not reinstalled by itself. The recovery kit's "Folders in it" line still names
  the shared folders only; the apps' folder rides in each version's paths.
