# ADR 0018: Copying a failing drive to a spare before it dies

- **Status:** Accepted, built (3 Dec 2026), with the optional setting that lets Kiboto start the copy
  by itself (off by default; see "Built" at the end), and for pools on LUKS-encrypted drives (see
  the last section). Not yet tried on a virtual machine
- **Date:** 2026-12-03
- **Decides:** how Kiboto could move a pool's data off a drive that Drive Health says is failing,
  onto an empty drive that is already in the machine, while the failing drive still reads, and
  what keeps that from ever happening without the owner

## Context

Today a failing drive is replaced after the fact or by hand: Drive Health says "soon" or "now",
the replacement guide (`services/drive_replace_guide.py`) shows the bay, the pool's copies and
the steps, and the pool's own "Replace a drive" (`hardware/pal/drive_replace.py`) rebuilds onto
an empty drive. For a ZFS pool and an mdadm array that rebuild already reads from the old drive
while it is still attached (`zpool replace` keeps it in a `replacing-N` group; `mdadm --replace`
copies it before it is failed), so the pool never loses a copy. For btrfs, `btrfs replace start`
does the same.

What is missing is the step before: a drive whose counters grow is often readable for days or
weeks. A copy started then is a copy *from the drive itself*, with the pool's redundancy intact
the whole time. A copy started after the drive dies is a rebuild from parity or mirrors, with no
redundancy left while it runs (RAIDZ1, a two-way mirror, single-parity mdadm and Unraid arrays),
and the most likely moment for a second drive of the same batch to fail.

## Decision

### When it is offered

All of these, read from records only (no drive is woken to decide):

1. The drive's Drive Health verdict is `now` or `soon`, or its new score (contract field `score`)
   is at or below 30, or its `risk.band` is `very_high`.
2. It is a member of a pool Kiboto runs (`caps.can_destroy_pools`, not an observer), whose own
   tool can replace a drive in place (the replace guide's `replaceable`), not read-only, not
   locked, and no scrub, balance, resilver or replacement runs on it now.
3. A spare is present: a whole drive in no pool with nothing on it, at least as large as the
   failing one (`drive_replace.free_drives`), and either it passed a full new-drive check
   (a `ready` certificate in `drive_certificates.json`) or the owner says to use it anyway.
4. The pool would not be made worse: the failing drive is still `ONLINE` (or `DEGRADED` with
   reads succeeding) in the pool's own status.

Then Drive Health and the replace guide show **Copy to the spare now** beside the reason, and one
notification says so (deduplicated per drive and spare, at most once a week).

### Never without the owner

Proposed rule: **never automatic.** Every copy is started by a person who can change storage
(`storage:admin`), with the server's confirmation token (`storage.drive.copy_to_spare`, naming
the pool, the failing drive and the spare by serial number). Reasons:

- The spare may be meant for something else (a new pool, a backup drive that is only waiting).
- A copy keeps the failing drive and the spare busy for hours and slows the pool; on a NAS used
  at that moment (a film, a backup run) the owner chooses when.
- A wrong verdict (a counter that jumped once and stays still) would cost a spare and a long copy.

The owner decided (3 Dec 2026) to add one opt-in exception: the setting "Copy to a checked spare by
itself when a drive needs attention now", off by default, changed by an administrator only and
confirmed on its own when turned on. Even then Kiboto copies only for a drive whose verdict is
`now` and only onto a spare with a `ready` certificate, and it says so in a notification.

### What it does on each kind of storage

| Pool | Copy | While it runs | Afterwards |
| --- | --- | --- | --- |
| ZFS mirror / RAIDZ / dRAID | `zpool replace <pool> <failing> <spare>` with the failing drive still attached: ZFS reads each block from the failing drive or rebuilds it from the others, whichever works | `zpool status` shows `replacing-N`; progress from the resilver line (already read by `drive_replace.zfs_progress`) | ZFS detaches the failing drive by itself when the resilver ends |
| ZFS with a hot spare already added (`zfs_aux`) | ZFS's own spare activation (`zpool replace <pool> <failing> <hot spare>`) | same | the owner then replaces the failing drive for good, or detaches it and the spare stays |
| btrfs RAID1/1C3/1C4/10/5/6 | `btrfs replace start -r <devid> <spare> <mount>`: `-r` reads from the failing drive only when no other copy exists | `btrfs replace status` (`drive_replace.btrfs_progress`) | the failing drive is out of the file system; `mirror_again` checks the profiles after |
| mdadm RAID1/4/5/6/10 | `mdadm <md> --add <spare>` then `mdadm <md> --replace <failing> --with <spare>`: the array copies the drive before it marks it failed | `/proc/mdstat` (`md_detail`) | the failing drive is left as faulty; `mdadm --remove` once the copy ended |
| Unraid array, TrueNAS, other systems Kiboto sits beside | not done by Kiboto: that system owns the drives | | the guide says what that system does (Unraid has no in-place copy for a data drive: a new drive is rebuilt from parity after the old one is taken out; its "parity swap" is for a larger drive; TrueNAS uses `zpool replace` from its own page) |
| Single drive, RAID0, btrfs single/JBOD | not offered as a rebuild (no copy to fall back on); a file copy to a new pool is a different feature | | |

All of it reuses `drive_replace.start` (it already chooses `zpool replace`, `btrfs replace` or
`mdadm --replace` and keeps encrypted pools' keys), run through the host door as today
(`storage.replace_drive`). The new part is only the trigger, the checks above and the watcher.

### What the person sees

1. Drive Health, the failing drive: the verdict and **Copy to the spare now** with one line of
   why ("Sectors waiting to be moved grew from 0 to 24 this week. The spare in bay 6 passed its
   check on 2 Dec.").
2. A dialog: the pool and what its copies mean now (the replace guide's `redundancy`), the
   failing drive and the spare (model, serial, bay; **Light its bay** for both), the time it
   will take (pool's used space over the measured speed), "keep the server on", and the server's
   confirmation.
3. While it runs: progress in Drive Health, Storage and the replace guide (they read the same
   plan). The failing drive stays in until the copy ends.
4. At the end: one notification ("The data of the failing drive is on the spare. Take the old
   drive out of bay 3."), the replace guide turns to its "Check that it worked" step, and the
   spare's Drive Health history notes it joined the pool.

### Safety rules

- The spare must be empty when the copy starts, checked again in the door the way the new-drive
  check's write pass checks a drive (`drive_write_pass.check` with `probe=True`, minus the typed
  serial: the confirmation names it), so a drive that got a file system in between is refused.
- One copy per pool at a time, and none while that pool scrubs, balances or rebuilds.
- Nothing is copied to a drive in another pool, the system disk, or a drive smaller than the
  failing one (the pool's own tool also refuses).
- An encrypted pool on LUKS drives: the spare is encrypted with the pool's key first and opened
  beside the failing drive (see the last section).
- Kiboto never powers anything off or detaches the failing drive itself before the pool's tool
  has finished; a copy interrupted by a restart is resumed by the pool's own tool (ZFS and mdadm
  resume a resilver; btrfs resumes a replace on mount).
- Temperatures: the copy stops being offered when the failing drive is near its limit; ZFS and
  mdadm have no pause, so a running copy is not stopped, but the alert says so.

## Risks

- **The failing drive gets worse under load.** A copy reads every used block; a drive with a
  failing head can die during it. Still better than the alternative (a rebuild with no
  redundancy), but the dialog says the backup should be current first.
- **btrfs `-r`** reads only from the failing drive where no copy exists; without it, btrfs may
  read the failing drive for every block. The design uses `-r`.
- **mdadm `--replace` on a degraded array** behaves like a plain rebuild; the trigger requires
  the array to be complete.
- **A spare that is not really spare** (an empty drive meant for a backup): the confirmation and
  the "never automatic" rule cover it.
- **Unraid**: Kiboto beside Unraid must not touch the array; the button is not shown there.

## What needs testing on virtual machines

On the Kiboto OS test machine, with loop or virtual disks, and failures injected with `dmsetup`
(a `dm-flakey` or `dm-error` target over the "failing" disk):

1. ZFS mirror, RAIDZ1, RAIDZ2: copy to a spare while the source returns read errors on some
   blocks; the pool stays `ONLINE`/`DEGRADED`, never loses a file (checksums after), and the
   failing disk is detached at the end.
2. ZFS with a hot spare already added: the spare is used, and the guide offers to replace for good.
3. btrfs RAID1 and RAID10: `btrfs replace start -r` with read errors on the source; `scrub`
   finds nothing after; the profiles are still mirrored (`mirror_again`).
4. mdadm RAID1 and RAID5: `--replace --with`; the array is never degraded during the copy;
   the old member ends faulty and is removed.
5. Encrypted btrfs (LUKS) and encrypted ZFS: the spare is opened with the pool's key.
6. A restart in the middle of each: the copy resumes and the screen shows it.
7. Refusals: the spare got a partition table in between; the spare is smaller; a scrub runs; the
   pool is read-only; Companion beside Unraid (no button).
8. That no other drive is woken by deciding whether to offer it (drives asleep, `hdparm -C`).

## Built (3 Dec 2026)

- `hardware/pal/spare_copy.py` runs where the pool's tools run (the host door's
  `storage.spare_plan`, `storage.copy_to_spare`, `storage.finish_spare_copy`): the plan (the replace
  plan, only read, plus the spares, the pool's own AVAIL hot spares, what runs on the pool and
  whether all its drives are there), every refusal checked again just before the start, the blkid
  probe of the spare, the copy (`drive_replace.start` with `read_others` for btrfs `-r`; ZFS hot
  spares with `zpool replace`), and the end (an mdadm array's copied drive is removed with
  `mdadm --remove`). Drives are named by serial number from the page to the door.
- `services/spare_copy.py` decides the offer from records (verdict, score, risk band, pool list,
  cached temperature, certificates), starts copies (an unchecked spare only with the person's
  "use it anyway"; Kiboto by itself only a checked one), writes them down (`spare_copy.json`), and
  from the scheduler every five minutes follows them to their end and tells the weekly offer.
- `api/spare_copy.py`: `GET /api/drives/{dev}/copy-to-spare`, `POST /api/drives/copy-to-spare`
  (storage:admin, confirmation `storage.drive.copy_to_spare` naming the failing drive, the pool and
  the spare), `GET`/`PUT /api/drives/spare-copy/settings` (changing it: administrators; turning it
  on: confirmation `storage.drive.copy_to_spare_auto`). The replacement guide carries the same offer
  (`copy_offer`), Storage's replace plan the running copy (`spare_copy`), and the drives' timelines
  the copies.
- Pools on LUKS-encrypted drives were first left out (`encrypted`): `_luks_target` formats and
  opens a new drive only in the place of one that is gone. Built since, as decided below.
- (4 Dec) The record of a pool Kiboto made (`storage/pools.json` members) follows the copy only at
  the end, once the spare has joined (`finish_spare_copy` with the old and new member the start
  answered, kept in the copy's row): a copy that stops leaves the record naming the failing drive,
  which still holds the data. A hot spare never changes it.

## Pools on LUKS-encrypted drives (decided and built 3 Dec 2026)

A btrfs pool on LUKS2 drives (B16) keeps, in its record (`storage/pools.json`), the LUKS UUID of
each drive in a list; drive *n* of the list is opened as `/dev/mapper/kb-<pool>-<n>`, at start
(with the key sealed to the machine) or at Unlock. There is no crypttab: the record is what the
next start opens. An ext4 pool on LUKS is one drive, so it keeps no second copy and is not offered
(`one_drive` / `no_copy`, as an unencrypted ext4 pool); there is no ext4 copy to reuse.

**The copy.** All in the host door, inside the existing `storage.copy_to_spare` and
`storage.finish_spare_copy` operations (no new operation: the web process never sees the key).

1. Every refusal of the unencrypted copy is checked first, with the same words (`not_empty`,
   `no_spare` for a smaller drive, `busy_*`, `gone`, ...). Besides: the machine must keep the pool's
   key (automatic unlock on), else the copy is not offered (`needs_key`): Kiboto never asks for
   the key here. A new recovery key that waits to be confirmed refuses it (`busy_key`), and a key
   change is refused while a copy is recorded, so every drive always opens with the same key.
2. The failing drive's place *n* is found by its LUKS UUID (the drive with the failing serial),
   and its open mapping must be the device btrfs names for that member.
3. A fresh UUID is chosen and written into the record first, beside the list, as
   `luks_copy: {slot, uuid, old, spare}`; the old entry stays where it is. The record is written
   atomically (temporary file and rename), so a start finds either the old record or the new one.
4. The spare is made a LUKS2 container with that UUID and the pool's key (`luksFormat --uuid`,
   key on stdin only, as `_luks_target` does), and opened as a second mapping beside the failing
   drive, `/dev/mapper/kb-<pool>-<n>-copy`. The machine's key box (A1) is written onto it when the
   pool has one.
5. `btrfs replace start -r <devid> /dev/mapper/kb-<pool>-<n>-copy <mount>`: the same copy as an
   unencrypted btrfs pool. If btrfs refuses, the spare is closed and wiped, and `luks_copy` removed.

**A restart in the middle.** The record names both drives, so the start (and Unlock) open the old
drive in its place and the spare as its `-copy` mapping before the pool is mounted (`open_all`;
the pool counts as unlocked only when both are open). btrfs then resumes the replace on mount by
itself. Nothing else changes: the copy is followed as before and its end is told once.

**A start whose answer was lost** (4 Dec). The door's call can time out while it formats the spare,
or Kiboto can stop before it writes the copy's row: the copy then goes on with `luks_copy` set and
no row to follow it. The note carries when it was written (`at`); the five-minute follow takes up a
note that no row names (`copy_uuid`) once 15 minutes have passed, finding the failing drive from
the old container's UUID, so it is finished or rolled back and told like any other.

**The end** (`finish`, from the scheduler through the door, every five minutes):

- The replace has finished, the spare is a member of the pool and the failing drive is not: the
  record is switched in one atomic write (`luks[n]` becomes the spare's UUID, `luks_copy` goes),
  then the old drive's mapping is closed. The next start opens the spare as `kb-<pool>-<n>` and
  never the old drive. The spare's mapping keeps its `-copy` name until then (renaming a mapping
  btrfs holds open is avoided); the pool counts a place as open under either name. The old drive
  is left for removal, as on an unencrypted pool; its container is no pool's any more, so Storage
  offers to erase it.
- The replace stopped (cancelled, refused by the kernel, or never started after a restart before
  it) and the spare is no member: roll back: the spare's mapping is closed, the container Kiboto
  made on it is wiped (only the drive with that UUID and the spare's serial), and `luks_copy` is
  removed. The pool keeps opening from the old drive. Told once as "stopped".
- The order keeps the pool able to open at every moment: before the switch, the record still has
  the old drive (which still opens and still holds the pool until btrfs lets go of it); after it,
  the spare. Both steps are idempotent, so a stop between them is finished at the next look.

**The key** is unsealed in the door, fed to cryptsetup on stdin, and never logged, put in an
argument, written to a file or sent to the web process.

**What needs testing on a virtual machine:** a LUKS btrfs RAID1 of two virtual disks and a third
empty one: copy, restart in the middle (the copy resumes, the pool mounts read-write), restart after
the end (the pool opens from the spare, the old disk stays closed), and a copy cancelled with
`btrfs replace cancel` (rolled back, offered again).
