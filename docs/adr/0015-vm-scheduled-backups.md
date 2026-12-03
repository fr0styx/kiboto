# ADR 0015: Scheduled machine backups to another pool or a second NAS, with test restores

- **Status:** Proposed (VMs phase 3, design only; nothing here is built)
- **Date:** 2026-12-03
- **Decides:** how a machine's backups run on a schedule, where they go, how many are kept, and
  how Kiboto proves a copy starts

## Problem

A machine backup today is one `tar.gz` of its disks, made on request, with the machine paused for
the whole copy (`app_backup.create_vm_backup`, `_pause_vm`, `app_backup.py:955`), stored in
`vms/.backups` on the same pool (`get_vm_backup_base_dir`, `app_backup.py:933`). Phase 2 turns it
into a snapshot-based job that keeps the machine running (guest agent freeze when present). What
remains: no schedule, no copy on **another** pool or box, no retention, and no proof that a copy
starts. Meanwhile Kiboto already replicates ZFS datasets and btrfs subvolumes, here or to another
machine over SSH, incrementally, with retention and a way back (`services/replication_engine.py`,
`ReplicationJob`, door ops `replication.*`, `host_door.py:1296-1300`), and it holds scheduled copies
while drives sleep (`services/sleep_wait.py`).

## What others do

- **Proxmox:** `vzdump` jobs on a schedule; Proxmox Backup Server with dirty bitmaps
  (incremental), keep-daily/weekly/monthly, and verify jobs.
- **Synology VMM:** protection plans (snapshots on a schedule) and replication to a second box.
- **TrueNAS:** zvol snapshot tasks and replication.
- **Unraid:** a community VM backup plugin (copies disk files on a schedule).

## Proposed design

### Each machine in its own dataset or subvolume

Replication works on a dataset or subvolume, while machines live as folders under `vms/` on the
first pool (`pool_places.vms_root`). New machines get `vms/<id>` as their own ZFS dataset or btrfs
subvolume. An existing machine is converted on a person's yes while it is off (a copy into the new
dataset, then a swap; the old folder kept until the first backup succeeds).

### Two ways, chosen per target

1. **Snapshot replication (ZFS or btrfs on both sides):** consistent point (guest agent
   `guest-fsfreeze-freeze`, pool snapshot, `guest-fsfreeze-thaw`: the guest waits seconds, not
   minutes; without an agent, a crash-consistent snapshot, labelled so), then
   `replication_engine` sends it to another local pool or a second NAS over SSH, incrementally.
2. **Into an off-site repository (any target):** the same snapshot is read and stored with restic
   (`services/offsite_backup.py`) on a USB disk, a NAS share, a REST server or a cloud. Restic
   splits by content, so big disk files are mostly incremental. For ext4 pools, Companion, and a
   second NAS that isn't ZFS/btrfs.

### A backup plan

`data/vm_backup_plans.json`, one record per plan:

`id`, `name`, `vms` (one or more), `method` (`replicate`|`repository`), the target (a
`ReplicationJob` target or an off-site repository id), `schedule` (`daily`|`weekly`|hours, at an
hour), `keep` (`daily`, `weekly`, `monthly` counts, default 7/4/3), `consistency`
(`agent`|`crash`), `test` (`off`|`monthly`|`weekly`, default `monthly` once a plan exists),
`last_run`, `last_ok`, `last_test`, `last_test_shot`.

`replication_engine` keeps a single `retention_count` today; plans need keep-daily/weekly/monthly,
so retention gains that form (pruning on both sides, always keeping the newest as the next base,
as now). The machine's definition (`vms.json` entry, its UEFI variables and TPM state) travels with
each copy, so a copy is a complete machine.

### Test restore

After a scheduled backup, at the plan's test interval:

1. Make a throwaway copy of the newest backup **on this box**: a clone of the received snapshot
   (local target), a restore into a scratch folder (repository), or for an SSH target a
   `replication_engine.bring_back` into a test name (costs a full transfer, so monthly at most).
2. Start it as a hidden machine: **no network** (`-nic none`), no USB or PCI devices, memory from
   the machine budget (skipped and said so when there isn't enough), the screen on its own socket.
3. Pass when the guest agent answers `guest-ping` within 5 minutes, or the screen changes from
   firmware to a login screen (`/screenshot`, already there). Keep that screenshot as proof.
4. Power it off and delete the copy, whatever happened.

The plan's card: "Last test: started fine, 4 Dec (screenshot)", or what went wrong.

### APIs (new)

`GET/POST /api/vms/backup-plans`, `PUT/DELETE /api/vms/backup-plans/{id}`,
`POST /api/vms/backup-plans/{id}/run`, `POST /api/vms/backup-plans/{id}/test`,
`GET /api/vms/backup-plans/{id}/copies` (to restore: as a new machine, or over the machine
while it is off). Runs are jobs, and the plans appear in the protection list
(`services/protection_jobs.py`) and in "Are your files safe?".

## Safety and privacy

- Off by default: no plan exists until made; nothing changes for existing machines until a person
  converts them.
- Waits while the drives sleep (`sleep_wait`), as other scheduled copies do; a run more than three
  intervals late goes anyway, as there.
- Root work (snapshots, sends, clones) only through the host door ops that exist for replication.
  A restore over an existing machine asks first and keeps the replaced disks until the next good
  backup.
- The test machine never reaches a network, so it can't clash with the real machine or send mail.
- Kiboto never restarts the host; a test that can't get memory is skipped, never forced.

## Editions

- **Kiboto OS:** both methods; local and SSH targets.
- **Companion:** pools are the host's, so only the repository method; test restores run in the
  container's QEMU as other machines do.

## Effort

**L** (per-machine datasets and conversion M, plans and retention M, test restore M).

## Risks

- A guest agent freeze that never thaws (rare guest bugs). Mitigation: thaw with a timeout; the
  freeze is skipped next time and the card says so.
- Test boots compete for memory with real machines. Mitigation: only when the budget allows, at a
  quiet hour, never while a real machine is starting.
- Windows may ask for reactivation in a copy. Mitigation: the copy keeps its hardware id and never
  goes online; nobody signs in to it.

## What to test on a VM

- On the test VM (nested KVM, a ZFS pool and a btrfs pool): a plan replicates a running Debian
  guest every hour to the other pool; the guest's uptime keeps counting; the agent log shows the
  freeze and thaw.
- Keep 7/4/3: old copies pruned on both sides; the newest always kept.
- Test restore passes with a screenshot; with the guest's disk corrupted on purpose, it fails and
  says why.
- Repository method to a folder on another virtual disk; restore as a new machine.
- Drives asleep at the scheduled hour: the run waits, then runs when awake.

## Open questions for the owner

1. Keep counts 7 daily / 4 weekly / 3 monthly as the default?
2. Test restores monthly by default once a plan exists, or off until switched on?
3. For SSH targets, is a monthly full transfer for the test acceptable, or should those plans only
   check the copy's integrity?
4. Convert existing machines into their own datasets on a person's yes (proposed), or only new ones?
