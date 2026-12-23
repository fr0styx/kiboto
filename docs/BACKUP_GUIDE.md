# Backing up your computers to Kiboto

Kiboto is a good target for backups of your Macs and PCs. Keep at least one more copy
somewhere else, for example an off-site backup (Backup → Add a copy) to a USB disk, another
NAS or a cloud remote: a NAS is one copy, not a backup of itself.

## Mac: Time Machine

**On generic Linux (Kiboto manages Samba):**

1. In Kiboto, open **Shared folders → Backups from a Mac → Make a folder for Mac
   backups**. Set a size limit so backups don't fill the pool (for example twice the
   Mac's disk); **Change the size** sets it later.
2. Give the Mac's user an account in Kiboto and access to that share.
3. On the Mac, open Finder → **Go → Connect to Server** and enter
   `smb://<nas-address>/<share>`. Sign in and tick **Remember this password**.
4. Open **System Settings → General → Time Machine → Add Backup Disk** and choose the
   share. Turn on **Encrypt backup**.

**On Unraid:** use Unraid's own share setting (*SMB Security Settings → Export: Yes
(Time Machine)*). Unraid advertises the share, so it appears in Time Machine
directly.

## Windows: File History or Veeam Agent

**File History** (built in, copies your user folders):

1. Create a share for backups in Kiboto and give your Windows account access.
2. Open **Control Panel → File History → Select drive → Add network location** and
   enter `\\<nas-address>\<share>`.
3. Turn it on and set **Save copies of files** to every hour.

**Veeam Agent for Windows Free** (whole-disk image, recommended if you want to restore a
full PC):

1. Install it and choose **Entire computer** (or volume level).
2. As destination pick **Shared folder** and enter `\\<nas-address>\<share>` with your
   Kiboto account.
3. Schedule daily backups and keep at least 14 restore points. Create the recovery
   media it offers, so you can restore a PC that no longer boots.

## Every PC in the house: UrBackup

File History, Veeam and Time Machine each back up one computer and are set up on that
computer. With several PCs, **UrBackup** keeps them all in one place: you see on the NAS
which PC was last backed up, and the schedule, the retention and the restores are managed
there too.

1. In Kiboto, open **Settings → Backup → Computers** and press **Set it up** (or find
   **UrBackup (PC backups)** under **Apps → Get apps**). Under **Keep on a share** pick the
   shared folder the backups go to; left in the app's own folder they go to
   `appdata/urbackup/backups`.
2. Back on **Computers**, press **Connect** and choose the name and password of UrBackup's
   administrator: until it has one, anyone on your network can open its page. Kiboto also
   makes an account of its own there that can only read which PCs are backed up, so the
   page lists each PC with its last backups and Kiboto tells you when one falls behind.
3. Choose **Add new client → Internet client**, give the PC a name and note the server
   address and key it shows. (Inside Docker the server can't find PCs by itself, so each
   PC is added once by hand.)
4. On the PC, install the UrBackup client from urbackup.org, open its settings, turn on
   **Internet mode** and enter the NAS address, port **55415** and that key. Through
   Tailscale the same address works when the laptop is away from home.
5. Under **Settings** pick what to keep. The defaults back up changed files every 5 hours
   and a full disk image every week; on Windows the image can restore a PC that no longer
   starts (make the restore USB stick from urbackup.org once).

UrBackup keeps one copy, on the NAS. Back up the `backups` folder off-site as well
(**Backup → Add a copy**), so a dead pool or a fire doesn't take the PCs' backups with it.

## Linux: restic over SFTP

```bash
restic -r sftp:<user>@<nas-address>:/backups/laptop init
restic -r sftp:<user>@<nas-address>:/backups/laptop backup ~ --exclude ~/.cache
```

Run the backup from a systemd timer or cron, and `restic forget --keep-daily 7
--keep-weekly 4 --prune` once a week.

## Another NAS or a friend: be each other's off-site copy

Install **Backup target (restic REST server)** from **Get apps** on the NAS that keeps the
copy. It is append-only: the sending side can add versions but can't delete or overwrite them,
so ransomware or a mistake there can't wipe the copies. Each account sees only its own folder.
The deploy dialog shows the first account (user `backup` and a generated password); add one per
person with `docker exec -it rest-server create_user <name>`.

On the sending Kiboto, add an off-site backup (Backup → Add a copy) with the destination
`rest:http://<target-address>:8000/backup/` and that user name and password. restic encrypts
everything before it leaves, so the target's owner can't read your files. Over the internet,
reach the target through a VPN such as Tailscale or WireGuard rather than opening port 8000:
the address uses plain HTTP, so the password would otherwise cross the internet unencrypted.

The sender can't prune an append-only target, so Kiboto notices the refusal after the first
backup, stops asking, and shows that old versions stay there. The target's owner decides how
long to keep them: `--max-size` in the app's `OPTIONS` caps a folder's size.

From any other computer with restic: `restic -r rest:http://<target-address>:8000/<name>/ init`,
with `RESTIC_REST_USERNAME` and `RESTIC_REST_PASSWORD` set.

## A locked cloud copy: nobody can delete it for a while

A cloud bucket with **Object Lock** (Backblaze calls it **File Lock**) keeps every file written
to it for a set number of days. Deleting, by restic, by ransomware or by someone with this
NAS's keys, only hides the newest version; the locked versions stay and can be brought back
until the period ends. It works with Backblaze B2, Wasabi, Amazon S3 and other S3 services.

1. Create the bucket with Object Lock turned on. Most services only allow this when the bucket
   is created; it also turns on versioning.
2. Set a default retention in **Compliance** mode, for example 30 days. Governance mode can be
   lifted by a key with the bypass right, so it protects less.
3. Add a lifecycle rule that removes old (noncurrent or hidden) versions a day after the lock
   ends, or they are kept and billed forever.
4. Add the bucket in Cloud Drives (an `s3` remote, or `b2` for Backblaze) with a key limited to
   that bucket, and add an off-site backup to `rclone:<remote>:<bucket>/kiboto` with the same
   number of days under **Days the bucket locks each copy**.
5. Press **Check the lock**. Kiboto reads the bucket's settings from the provider and shows
   whether it is locked, in which mode and for how long; the list then shows **Cloud copy
   locked until** the date the newest copy's lock ends.

Kiboto keeps every version younger than the lock period (pruning them would only hide them)
and prunes the rest as usual. Each backup's new data is locked from the moment it is uploaded,
so the protection covers the last *n* days of backups at any time.

## Two-way sync with a cloud folder

A backup keeps versions; a sync keeps two places the same. **Backup → Two-way sync** pairs a
folder here with a cloud folder (any remote set up in Cloud Drives) and keeps them the same in
both directions, every few hours.

- **Preview first.** A new pair, or one whose folders changed, does nothing until you press
  **Preview** and then **Turn on**. The preview is a dry run listing what would go to the cloud,
  what would come here, what would be deleted and what changed on both sides.
- **The first run only copies.** Files that exist on one side are copied to the other; nothing
  is deleted.
- **Changed on both sides?** Both are kept, as `name.path1` (this NAS) and `name.path2` (the
  cloud). Keep the one you want and delete the other.
- **A mass delete stops it.** If more than a quarter of the files would be deleted (a mistake,
  or ransomware on a PC that syncs into the folder), the run stops, nothing is deleted on the
  other side, and you get an alert; check the preview before turning it on again.
- A sync is not a backup: a file you delete on purpose is deleted on both sides. Keep an
  off-site backup as well.
- **The folder here is a shared folder** or a folder inside one. A sync deletes here what was
  deleted in the cloud, so a drive's top folder (with appdata and system beside the shares) is
  refused. The same holds for a one-way sync from the cloud and for a move to it, on Cloud Drives.

## Keep a PC or phone in sync with the NAS

For a folder that should be the same on a laptop, a phone and the NAS (not a backup: changes
and deletions go everywhere), install one of these from **Get apps**:

- **Syncthing**: peer to peer, no account and nothing in a cloud. Install it, open its page,
  and add the NAS as a device in Syncthing on the PC (Windows, macOS, Linux) or Android phone.
  On the NAS, keep the synced folders under `/data1`. When you install it, **Keep on a share**
  can put `/data1` on a share you already have (say "Family"), so the synced files sit next to
  the rest and Files, SMB and the backups see them; otherwise it is the app's own folder, under
  **App data → syncthing → data1** in Files. A file changed on two devices
  before they met is kept twice, as `name.sync-conflict-<date>-<device>.ext`. Turn on
  **File Versioning** for the folder in Syncthing so a deleted or overwritten file can be
  brought back.
- **Nextcloud**: files plus calendars and contacts, with apps for iPhone and Android and a
  desktop client. Its client keeps a file changed on both sides as `name (conflicted copy).ext`.
  Its files can go on a share the same way, with **Keep on a share** when you install it.

Either way, keep the share in a snapshot schedule or a backup too: a sync passes a mistake on
to every device.

## Protecting the backups themselves

- Use a separate Kiboto account for backups, not your admin account, and give it
  access to the backup share only.
- Don't map the backup share as a drive letter on Windows: ransomware encrypts mapped
  drives. File History and Veeam connect only while they run.
- Turn on **guard files** in the ransomware guard (Security) so an attack on a share
  freezes writes before it reaches the rest.
- Send a copy off the box: an **off-site backup** (Backup → Add a copy) to another NAS or a
  cloud remote, and save its recovery key outside the NAS.
- Where Kiboto manages the pools itself (Kiboto OS, plain Linux, ZettOS), **replication** (Storage →
  Replication) copies a ZFS dataset or btrfs subvolume as snapshots to another pool or over
  SSH, sending only what changed. The copy is read-only and keeps the job's last snapshots.
  **Bring back…** on a job lists the copies on the replica; the one you choose comes back to
  this machine as a new folder beside the original (`<name>.restored-<time>`), so neither the
  original nor the replica is changed. Move what you need from there, or make it a shared folder.
  On Kiboto OS the first copy brought back from another machine asks for an administrator's
  password: the root service then keeps a record of that machine with its identity (SSH host key)
  and brings copies back only from it. Forgetting the machine's identity drops the record too.
  On TrueNAS use its own Replication Tasks; on Unraid use an off-site backup.


## Disaster recovery: getting Kiboto itself back

Your files live on the pool; Kiboto's own settings (users and their passwords and two-factor, shares and their permissions, NFS/SFTP/rclone settings, app stacks, VM definitions) live in its data folder. Keep a copy of those somewhere else:

1. **Schedule a settings backup.** Settings → Backup → Kiboto’s own settings → **Back up the settings on a schedule**. Pick a folder in the pool (ideally one that is itself copied offsite) or an rclone remote, a frequency, and how many copies to keep. Every copy is encrypted with the passphrase you set.
2. **Keep the passphrase off the server**, in a password manager. Without it a settings backup can't be opened.
3. **If you set an AI data key** (`KIBOTO_DATA_KEY`), keep a copy with the passphrase. A settings backup holds the encrypted AI chat history as it is; it needs the same key to be read.

To recover on a new install: install Kiboto with the same `KIBOTO_DATA_KEY` (if you used one), open Settings → Backup → Kiboto’s own settings → *Kiboto's settings file* → **Restore from a settings backup**, choose the newest `kiboto_backup_*.kibak` and enter the passphrase. Users, shares and settings come back; the AI index is rebuilt from your files in the background.

## Move app data into a backup

In **Settings → Backup → Copies elsewhere**, under **Copies outside this Kiboto**, expand **How to move missing app data** under a backup that
lists excluded volumes. It groups the apps seen in the last run by volume. This is a
guide. Kiboto leaves the apps and volumes untouched.

1. Check Docker for **all** users of that volume, including stopped apps and projects
   managed elsewhere. Record each internal path and read-only setting. If the volume
   uses a folder this backup already covers, run **Back up now** and check the result.
   If the folder is in a different shared folder, you can create a **separate new backup**.
   Select the shared folder that contains it and **Apps and their data**. This copies the
   whole shared folder. The original backup keeps its selection. Check the new backup
   and test a restore. If the data is covered, no move is needed.
   For a remote volume or a plugin, use its provider's export and restore procedure.
2. Only if you need to move a local volume, save the old Compose file and an independent copy of the data.
   Export databases using their own tools and check that the export can be imported.
   Schedule downtime, block new writes and stop every writer. Keep the old volume.
3. Choose a new, empty folder on the pool in the backup's scope, one per volume. Check
   free space. Copy the stopped app's data with ownership, permissions and hidden files
   intact. Compare the source and copy before changing any mapping. Follow the database
   vendor's import procedure when changing database versions.
4. Change the host side of each mapping to the same new folder for all users of that
   volume. Keep the internal path and access mode. For example, a service mount
   `notes-data:/app/data` can become `/your-pool/apps/notes/data:/app/data` after
   copying. Use the actual host path. Recreate the services without deleting volumes.
5. Before allowing writes, check sign-in, an old record and an attachment. If any check
   fails, stop the services and restore their old mappings. Reconcile new writes before
   switching back if anyone has used the new copy.
6. Run **Back up now**. Confirm the exclusion is gone, check each database export and
   recover a sample into a separate folder. Retain the old volume through that rehearsal.

## Recover on new hardware

Keep your **recovery kit** away from the NAS. It connects a new installation to your off-site
backup. Each run tries to save a copy of your settings alongside the files. Check the backup
status after the first run. If it reports missing settings, a failed database export or app data
outside the copy, fix the reported problem and run the backup again before relying on it.

Kiboto shows the newest files and settings it can match to the same run. If a more recent run
saved only files, you can restore those separately. Older backups may have no recorded link
between files and settings. Check the dates and restore each separately. Without a matching
app list, review each app's folders and start it manually under **Apps**.

1. **Install Kiboto on the new hardware** and create the pool (on Unraid: the array and the shares).
2. **In the setup wizard's first step, choose *Restore from a recovery kit*.** Choose a password for
   now (Kiboto answers nothing else until the first-run password is replaced), then paste the kit or
   pick the saved file. Kiboto connects the backup without writing to it and shows when the settings
   and the files were saved. On a Kiboto that is already set up, the same is in Backup →
   *Connect from a recovery kit*.
3. **Bring back the settings.** Kiboto checks them, restarts to apply them (when Docker restarts it by
   itself, as the compose file and the Unraid template set up; otherwise restart the container) and
   asks you to sign in with your **old** password. Apps do not start yet: their files come first.
4. **Bring back the files**: Backup → *Bring back everything* puts every backed-up folder back
   where it was, the apps' folders first. Files that are already there stay as they are, so it can run
   again if it stops; only an app folder made since the settings came back is replaced, and when the
   app folders hold older files Kiboto asks first. It shows in Tasks.
5. **Start the apps**: in the same window, tick the apps and press *Start the apps*. Each starts with
   its old data, at the image it ran. When that exact image is no longer available, Kiboto says so and
   waits until you choose *Use the current image*. An app that asks for access to the machine itself
   is started under Apps. Press *Finish the restore* when you are done.

The apps are only in a backup that holds **Apps and their data**: new off-site backups tick it when
apps are installed, and a backup made before offers *Add your apps to this copy* once.

A backup made before Kiboto 2.0 has no copy of the settings: use the newest settings backup and its
passphrase with **Restore from a settings backup** (above), then restore the files and review each app.

Without a working Kiboto at all, the files still come back on any computer: step by step for Windows,
Mac and Linux in [OPEN_A_BACKUP.md](OPEN_A_BACKUP.md). The kit is a text file
with the key, where the backup is, the cloud settings it needs and the exact commands. With
[restic](https://restic.net) installed:
```bash
export RESTIC_PASSWORD='<the key from the kit>'
restic -r '<the location from the kit>' snapshots --tag kiboto
restic -r '<the location from the kit>' restore '<file-snapshot-id>' --target ./restored
```
For a cloud location, save the kit's `rclone.conf` part to a file, install [rclone](https://rclone.org)
and run `export RCLONE_CONFIG=./rclone.conf` first.
For a REST server, use the sign-in command from your own freshly downloaded kit.
Copy the entire command, including all quotation marks around apostrophes.
If your password contains an apostrophe and you have only an older kit, use
**Restore from a recovery kit** in setup to read it directly.

Use the file snapshot ID shown by the first command. For older backups, use the
version list command printed in the newly downloaded kit to include older tags.
For a rehearsal, work in a **new empty folder** on another disk. Use the
version list in the saved kit. Confirm that the date and source paths match the
files you expect. Choose a file snapshot ID, list its contents with
`restic -r '<location>' ls <snapshot-id>`, then restore one known file with
`restic -r '<location>' restore <snapshot-id> --target ./trial --include '/exact/path'`.
Compare its contents with the original. Record the date, version and result
separately from the kit. Rehearse again after changing destinations or accounts.

Keep a copy of restic and any required rclone configuration with your offline
instructions. Cloud backups still require access to the provider. Use a terminal
without saved history and clear the exported variables when finished. Never send
the kit, terminal history or provider configuration in a support request.

The Overview shows "Recovery kit not saved" until each off-site backup's kit has been downloaded
or copied, so nobody finds out on the bad day that the key was only on the NAS. If you change the
REST server user name or password, save a new kit even if the server address stays the same.
The old kit still contains the previous sign-in details.

## Back up to another Kiboto box (buddy backups)

Two Kiboto boxes on the same tailnet, at two homes or in two rooms, can keep each other's off-site copy.
Settings → Backup → **Your Kiboto boxes**:

1. On box A, click **Pair this box**. It shows a code (10 minutes, single use) and A's Tailscale address.
2. On box B, type that address and code and click **Pair with that box** (confirmed). Each box now sees
   the other's name, version, free space, how long it has been running and how its backups went,
   nothing else: no files, users or settings. Five wrong codes end the code.
3. On the box that gives space (say A): install **Backup target (restic REST server)** from **Get
   apps**, then tick **Let it back up here** next to B (confirmed).
4. On B: **Back up to this box**, choose the shares, **Set up the backup**. A makes B an account of its
   own on the REST server, and B gets an off-site backup called "Buddy: A" under Backup,
   which runs with the others and has its own recovery kit.

B's backups are encrypted with B's key, which A never sees, and A's REST server is append-only: B can
add versions but never delete them, so ransomware on B can't wipe the copies on A. Versions stay on A
until A's owner removes them. **Unpair** on either box tells the other; backups
already made stay where they are. The boxes talk over the tailnet only, so a box on the open internet
can't be paired with.
