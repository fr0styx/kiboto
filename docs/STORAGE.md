# Storage

**Settings → Storage** starts with one sentence about your drives: all fine, how many things
need a look, or which drives Drive Health keeps an eye on (a drive that works but shows
early signs), with when it was checked and **Check again**.

## Sleeping drives stay asleep

Kiboto never wakes a sleeping drive to look at it. A sleeping drive shows its last reading
and says so ("it was not woken"); one that has never been read yet says that too.

Scheduled snapshots, replication jobs, backup jobs and off-site backups wait while the drives
they read (or, on this machine, write) are asleep, and start at the first minute they are
awake. A job whose last good run is older than three of its intervals (at least a day) runs
anyway, so a copy never falls far behind.

## The bays

The picture of the NAS shows each bay with its drive and Drive Health's verdict. Where
Kiboto had to guess which drive sits in which bay, the bay says **Guessed**;
set it in **Which drive is in which bay**. **Find this drive** lights the drive's bay.

## Replacing a drive

A failing drive, and an empty bay, offer a step-by-step guide:

1. Check that your important files have a copy (Backup, "Are your files safe?").
2. The drive: its model, bay and the end of its serial number.
3. Get a new drive at least as large; a NAS drive (CMR, not SMR) of the same kind is the
   safe choice.
4. Shut the server down, swap the drive, start the server again.
5. Let the pool rebuild, with the steps for your system: Unraid (assign the slot, then a
   rebuild from parity, files readable meanwhile), TrueNAS (Replace, then a resilver), or a
   btrfs, mdadm or ZFS pool's own tool. This guide changes nothing on your pools; where
   Kiboto runs the pools, their own **Replace a drive** does the work (see Drive Health's
   **Replace this drive** below). Keep the server on until the rebuild has finished, and
   don't erase the old drive until the new one holds the data.

On Unraid, a data drive's replacement can't be larger than the parity drive, and a new
parity drive must be at least as large as the largest data drive.

## Drive Health

**Drive Health** reads each drive's own health data on a schedule, explains each finding in
plain words with what to do (reseat a cable, watch it, copy what matters and replace it),
and keeps a report you can print or save. It only reads drives that are awake.

Each drive gets one verdict and a score from 0 to 100, and how often drives with the same
counters failed in Backblaze's fleet. Its page has charts over 7, 30 or 90 days, its self-tests,
read and write errors from the system log and the pools, when an SSD will be worn out, and a
reminder 30 days before its warranty ends. A monthly note about the drives can be turned on in
the notification settings.

From a week of stored readings it also says what is getting worse, in one line each ("Sectors
waiting to be replaced grew from 0 to 24 this week"): an error count that rose more than once in
the last 30 days, a week that ran 5 °C warmer than the weeks before, an SSD whose rated writes used
rose 3 points or more. Each lowers the score, and a growing failure count (replaced, waiting,
unreadable or uncorrectable sectors, NVMe media errors) raises the risk a step. It never predicts a
failure date. SAS drives are judged on their grown defect list, the errors they could not correct
(at Home only the read and verify ones that came after Kiboto first saw the drive; older ones, and
write ones, say Keep an eye on it) and their start-stop cycles (their non-medium error count too, where smartctl reports it in its
JSON; smartctl 7.5 prints it as text only). An NVMe drive's own error log is on its page,
harmless entries (requests it refused) are marked, and new real errors are a finding.

**How strict** (in Drive Health's settings, for the whole machine): **Home** (the default) keeps
the usual thresholds. **Careful** warns earlier: any replaced sector says Replace soon (Home: Keep
an eye on it until 100 or the count grows); NVMe media errors say Replace soon, Replace now when
they grow; SSD wear past 80% says Replace soon; an NVMe temperature warning and new errors in an
NVMe error log go up a step; SAS start-stop cycles count from 80% of the rating; every error a SAS
drive could not correct counts, from its whole life, reading, writing and verifying; trend warnings
count a single rise too, and the NVMe error log's own count; a drive first seen with Keep an eye
on it is alerted, and Replace soon is reminded daily like Replace now. Temperature limits stay the
same in both: the fans use them.

## Advanced

Under **Advanced**: creating a pool and the bay setup, for people who manage the pools
themselves.

## Checking a new drive

Before you trust a new drive with data, Kiboto can read it from start to end once. Open **Drive
Health**, choose the drive, and press **Check this drive**. The section is there for a drive
that is not in use: not in a pool, with nothing mounted from it, and not the system's own
drive. Kiboto never starts this check by itself.

The check only reads; nothing is written to the drive. It takes hours (a large hard drive can
take most of a day), and the drive stays awake and busy until it ends. You can close the window
and come back: the section shows how far it is, how fast it reads and about how long is left,
and **Stop the check** ends it at any time. Two drives can be checked at once.

It is not the drive's own long self-test. That test runs inside the drive; this one reads every
part of the drive through the cable and the controller, so it also finds a bad cable or bay, and
it shows where the drive is slow. When it ends, Kiboto compares what the drive reports about
itself (moved sectors, sectors waiting to be moved, sectors it could not read, damaged
transfers) with what it reported before, and says one of:

- **Good to use**: every part was read and nothing got worse.
- **Do not trust it with data**: parts could not be read, or the drive reported damage while it
  was read. Send it back if you can.
- **The cable or the bay**: the drive read to the end, but data was damaged on the way. Reseat
  the drive and check it again.

If the drive gets within 3 °C of the temperature Kiboto treats as critical, the check stops
itself and says so; let the drive cool and see to its airflow before starting again. The last
5 results of each drive are kept, and the end of every check is written to the activity log.

### The full check of a new drive

**Full new-drive check**, in the same section, goes further. In order: what the drive reports
about itself, its own long self-test, the read of every part described above, a second long
self-test, and what the drive reports again. Kiboto waits for each self-test without reading any
other drive. On a large drive it takes a day or more. It ends with one of:

- **Ready to use**: every step passed and nothing got worse.
- **Return it** when any of these grew: moved sectors (5), errors the drive could not correct
  (187), sectors waiting to be moved (197) or sectors it could not read (198), on an NVMe drive
  its media errors; or a self-test failed, or a part could not be read or written. Once the
  answer is clear, the hours left are not spent: the drive's counters are read once more and the
  check ends.

Damaged transfers (199) are said beside the result: that is usually the cable or the bay. The
result is kept as a certificate (the last 10 of each drive), shown in Drive Health and saved as
a text file from there.

**Pause the check** stops it where it is; **Resume** goes on from the same step and place, also
after Kiboto restarted. A check counts towards the two that may run at once.

On Kiboto OS the check can also erase the drive and use that: a pattern is written over every
part and read back. It is offered only for a drive in no pool with nothing on it (no partition,
no file system or other signature, not the system's own), only after you type its serial number
(or its model when it reports none), and the root service checks all of that again before every
512 MiB it writes. Only one such part is written to a drive at a time: when the root service did
not answer in time, a resumed check waits for the part still being written, or pauses and says so.
A drive that drops out or stops answering during the check pauses it and tells you. Kiboto
Companion leaves the drives to the system it runs beside or on, so there the check only reads.

### Replacing a drive

**Replace this drive** in Drive Health shows, for one drive: its bay (and **Light its bay**),
its pool and what the pool's copies mean for your files right now, whether an empty drive large
enough is connected, then the steps. Where Kiboto runs the pools, the pool's own **Replace a
drive** does the work; beside Unraid or TrueNAS the guide gives that system's steps. While the
pool rebuilds, the guide shows how far it is.

## Watching it from your own dashboard

How full the NAS is can be read outside Kiboto, without waking a drive. The metrics page
(`/api/metrics`, Prometheus format) has `kiboto_pool_usage_percent`, `kiboto_pool_free_bytes`,
`kiboto_pool_used_bytes`, `kiboto_pool_total_bytes` and `kiboto_pool_healthy` for each pool, and
`kiboto_storage_usage_percent` and `kiboto_storage_free_bytes` for all of them together. With Home
Assistant connected, the same numbers arrive there as sensors (see
[HOME_ASSISTANT.md](HOME_ASSISTANT.md)), so an automation can warn you when a pool passes 90 %.

Each drive's health is there too: `kiboto_disk_health` is 0 for a good drive, 1 for one showing
wear and 2 for one that is failing, with `kiboto_disk_temp_celsius` and `kiboto_disk_standby`
beside it; Home Assistant gets a "needs a look" sensor per drive.

## When a check finds damaged files

A check (scrub) reads everything on a pool and compares it with its checksums. When it finds
data it cannot repair, a ZFS pool knows which files are hit. Kiboto then sends an alert and
shows a line on the Overview with the pool, how many files and the first names, for example
"Damaged files in tank (3): IMG_0001.jpg, IMG_0002.jpg, report.pdf".

Restore those files from a backup or a snapshot, then run the check again: the list empties
when nothing damaged is left. Up to 100 files are listed. Damage that has no file name (the
pool's own bookkeeping) is counted but not listed. Btrfs pools report how many errors a check
found but not which files, so for them Kiboto shows the count only.

## Encrypted ZFS pools

On Kiboto OS (and plain Linux with OpenZFS), a new ZFS pool can be created with native
`aes-256-gcm` encryption (`encrypt: true`). Kiboto generates a 120-bit recovery key
(`XXXX-XXXX-XXXX-XXXX-XXXX-XXXX`) and shows it once when the pool is created. With
`auto_unlock: true`, the key is sealed to the machine's TPM 2.0 via `systemd-creds` under
`/etc/kiboto/keys/pools/<pool>.cred` (outside the data folder, never included in backups) so
the pool unlocks automatically at boot. Pools can be locked, unlocked, rotated to a new
recovery key, or switched between TPM auto-unlock and manual unlock through the Storage API.

On a btrfs system disk (Kiboto OS's install image) that folder is a subvolume of its own,
`@kiboto-keys`, beside the system's `@rootfs`, and every copy of the system kept before an
update mounts it there. A copy started after a key was changed opens the pools with today's key,
and a key changed while running from a copy is the key everywhere. Kiboto moves the keys there
once, at a start, before it opens the pools: it copies them, tries each on its pool from the new
place without opening anything, and only then writes the mount into the system's and every copy's
`/etc/fstab`; the old copy in `@rootfs` is removed at the next start, after each key has opened
its pool from the new place again. A key that does not open its pool keeps the old place in use.
When a stored key does not open its pool at a start, the boot unit says so, and Kiboto adds it to
the activity log and sends a notification: unlock that pool with its recovery key.

A rotation has two steps. The first shows the new key once; the old key keeps working (a pool
on LUKS drives gets the new key as an extra key slot, a ZFS pool changes nothing yet). The
second takes the new key typed back, and only then is the old key removed and the sealed copy
renewed. A new key not confirmed within 24 hours is removed again and the old key stays the
pool's key; for a LUKS pool that waits until its drives are awake.

## ZFS cache, write log, and hot spares

On managed OpenZFS pools (Kiboto OS and plain Linux), empty unused drives can be added or
removed as auxiliary vdevs through the host door and Storage API (`/api/storage/pools/{id}/aux-vdevs`):

- **Read cache (`cache` / L2ARC):** fast SSD(s) for repeated reads; safely removable at any time.
- **Sync write log (`log` / SLOG):** single SSD or 2-drive mirror for synchronous writes; safely removable.
- **Hot spare (`spare`):** standby drive at least as large as the pool's largest data drive, for redundant
  (mirror or RAIDZ) pools.

## ZFS ARC memory limit

Kiboto reads live OpenZFS cache statistics from `/proc/spl/kstat/zfs/arcstats` (`GET /api/storage/zfs/arc`),
including ARC size, hit rate, and L2ARC usage. On Kiboto OS and plain Linux, administrators can cap ZFS ARC
memory live (`PUT /api/storage/zfs/arc`, clamped between 512 MiB and 75% of host RAM, or `0` for OpenZFS's
automatic default) so Docker apps, VMs, and local AI models keep predictable headroom. The limit is written
to `/sys/module/zfs/parameters/zfs_arc_max` immediately and persisted in `/etc/modprobe.d/kiboto-zfs-arc.conf`.

## ZFS pool tuning and SSD TRIM

Kiboto exposes OpenZFS pool and root-dataset properties (`GET/PUT /api/storage/pools/{id}/zfs-properties`)
and on-demand SSD TRIM (`POST /api/storage/pools/{id}/trim`) through the host door:

- **`autotrim`** (`on` / `off`) and on-demand `zpool trim` / `zpool trim -c` with live progress from `zpool status -t`.
- **`autoexpand`** (`on` / `off`) for automatic expansion after replacing drives with larger ones.
- **`compression`** (`zstd`, `lz4`, `off`), **`atime`** (`off` / `on`), and **`recordsize`** (`16K`–`1M`).

## Btrfs maintenance and balance

For Btrfs pools, Kiboto reports live chunk allocation (`btrfs filesystem usage -b`), per-device
I/O and corruption error counters (`btrfs device stats`), and balance progress via
`GET /api/storage/pools/{id}/btrfs-maintenance`. On Kiboto OS and plain Linux, administrators can
start a safe filtered background balance (`POST /api/storage/pools/{id}/btrfs-balance`, default
`dusage=50`, `musage=50`, or `full=true`) to reclaim unallocated space and cancel an active balance
via `POST /api/storage/pools/{id}/btrfs-balance/cancel`.

## ZFS dataset space and quotas

For OpenZFS pools, Kiboto lists every dataset via `GET /api/storage/pools/{id}/datasets`
(`zfs list -Hp -r <pool>`), separating live dataset data (`usedbydataset`) from snapshot
consumption (`usedbysnapshots`), alongside compression ratio, active compression algorithm,
and current quota. On Kiboto OS and plain Linux, administrators can set or clear (`0` =
unlimited) per-dataset quotas via `PUT /api/storage/pools/{id}/datasets/quota` through the
host door (`storage.zfs_dataset_quota`, minimum 100 MiB when enabled).

## Active SMB sessions and open files

On Kiboto OS (and plain Linux hosts with `smbstatus`), `GET /api/samba/sessions` reads
`smbstatus --json` through the host door (`samba.sessions`) to report connected SMB
clients, SMB dialect (such as `SMB3_11`), transport encryption and signing status,
mounted shares, and open file locks. Administrators can disconnect a stuck or unwanted
client via `POST /api/samba/sessions/{pid}/disconnect` (`samba.disconnect_session`),
which verifies the PID belongs to an active `smbd` session before running
`smbcontrol <pid> shutdown`.

## ZFS pool command history and kernel events

For any OpenZFS pool, `GET /api/storage/pools/{id}/zfs-history` reads `zpool history <pool>`
and `zpool events` on demand, returning recent pool operations newest-first alongside kernel
events with checksum/I/O/vdev error highlighting.

## Active NFS clients and applied exports

On Kiboto OS, `GET /api/storage/nfs/sessions` queries `exportfs -v`, `/proc/fs/nfsd/clients`,
and `/var/lib/nfs/rmtab` through the host door (`nfs.sessions`) to report applied kernel
exports (path, allowed subnet, read/write, sync, squash mode) and currently connected NFSv4/v3
clients with open file/lock state counts.

## ZFS pool-wide snapshot holds and space reclaim

`GET /api/storage/pools/{id}/zfs-snapshots` lists all snapshots across every dataset in an
OpenZFS pool with exact reclaimable bytes (`used`), referenced size, creation time, and
`userrefs` hold count. On managed pools (Kiboto OS and plain Linux), administrators can lock
important snapshots against automatic pruning (`POST /api/storage/pools/{id}/zfs-snapshots/hold`
using `zfs hold kiboto-keep`) or delete unheld snapshots (`POST /api/storage/pools/{id}/zfs-snapshots/delete`).
