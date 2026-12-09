# ADR 0015: Scheduled machine backups to another pool or a second NAS, with test restores

- **Status:** Accepted, built (owner's answers of 3 Dec 2026, below; the repository method is not built yet)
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

## Owner's answers (3 Dec 2026)

1. Keep 7 daily / 4 weekly / 3 monthly as the default.
2. Test restores monthly by default once a plan exists.
3. SSH targets: an integrity check only, no full transfer for a test.
4. Existing machines move into their own datasets only on a person's yes; new ones automatically.

## What was built

- **Own datasets** (`services/vm_places.py`). On a managed host a new machine's folder (created,
  cloned, imported, or restored as new) is made a ZFS dataset or btrfs subvolume through the door
  (`vm.place_make`, the share folder maker `_make_share_dir`; the machines' folder itself first
  when it is not there yet, so ZFS can hold one per machine). An existing machine moves only on a
  person's press in its Backups tab, while off (`vm.place_convert`, the share conversion
  `convert_to_subvolume`); it can't start meanwhile (`vm_store.MOVING`), and its old folder is
  removed after its first good scheduled backup. A deleted machine's emptied dataset goes too
  (`vm.place_drop`, only when empty, or a copy brought back). On ZFS a plain `vms` folder made
  before this (or by hand) can't hold datasets: when it holds only empty folders, making a
  machine's dataset makes it a dataset first; otherwise the tab names what is in it and offers the
  move as a confirmed action while every machine is off and held (`vm.place_top`, the same share
  conversion: a copy in a dataset beside it takes its name); the old folder is kept, listed in Kept
  copies. A linked copy of a machine in its own dataset
  or subvolume is made by the storage (`vm.place_link`): a ZFS snapshot `<dataset>@kiboto-linked-<copy>`
  and a clone of it as the copy's dataset, or a writable btrfs snapshot. While a ZFS copy is there,
  the original and its snapshot are not deleted (the card and the pool's snapshot list say which
  copies hold them); the snapshot goes with the copy's dataset (`vm.place_drop`).
- **Plans** (`services/vm_backup_plans.py`, `data/vm_backup_plans.json`): name, machines, target
  (another ZFS/btrfs pool here, or a NAS over SSH, with the replication key), daily or weekly at an
  hour, keep counts, test monthly or off. Only the snapshot replication method is built; each
  machine is a replication job of the plan's (`kiboto-<vm>-<plan>` on the target), never shown on
  the Replication page.
- **A run**: the machine's definition is written into its folder (`kiboto-machine.json`); a
  running machine's agent freezes its files, the snapshot is taken in a step of its own
  (`replication.run` with `step: "snapshot"`), the thaw follows the snapshot or 60 s, whichever is
  first; then `step: "send"` sends it. Without an agent the copy is crash-consistent and the card
  says so; an agent that does not thaw is not frozen again. A snapshot never sent is dropped at the
  next run. `replication_engine` gained the calendar keep (`keep: {daily, weekly, monthly}`),
  pruning both sides, never the newest.
- **Schedule**: the scheduler's minute look; waits for sleeping drives (`sleep_wait`), runs anyway
  when three intervals late. Failed or late plans go to the backup watch (alert once a day), the
  protection list and "Are your files safe?"; plans to another NAS count as copies outside.
- **Test starts** (`services/vm_backup_test.py`), monthly after a scheduled run, or on "Test now":
  one machine per plan in turn. A copy here is opened read-only where it lies
  (`replication.open_copy`: a read-only ZFS clone, or the received btrfs subvolume), and started
  with thin overlays in a scratch folder (`kbtest-<vm>`), `-nic none`, no USB, PCI or shared
  folders, its own TPM state copy, only with room in the memory budget (else skipped and said). It
  passes on a guest agent answer within 5 minutes, or a screen that changed while it kept running;
  the last screen is kept (`GET …/test-shot`). Then QEMU quits, the overlays go and the clone is
  destroyed (`replication.close_copy`), whatever happened. A copy on another NAS is checked only
  (`replication.check_copy`): the same ZFS guid / btrfs received UUID as the snapshot here, and the
  other pool healthy (`zpool list -o health`, `btrfs device stats -c`); no data is read.
- **Restore** from a copy: as a new machine (new id, name and MAC) or over the machine while off;
  the replaced files stay in `.replaced-<stamp>` inside its folder until its next good backup. A
  copy on another NAS is brought back first (`replication.bring_back`) and removed after; on Kiboto OS
  only from a NAS the host door holds a record of (`replication.remote_save`, made with an
  administrator's password, its host key pinned: OS10-DOOR-5).
- **APIs**: `GET/POST /api/vms/backup-plans`, `PUT/DELETE /api/vms/backup-plans/{id}`,
  `POST …/{id}/run`, `POST …/{id}/test`, `GET …/{id}/test-shot`, `GET …/{id}/copies?vm_id=`,
  `POST …/{id}/restore` (confirmed: `vm.plan_restore`), `GET /api/vms/{vm_id}/place`,
  `POST /api/vms/{vm_id}/place/move`. Runs, tests, restores and moves are jobs (`vm_plan`,
  `vm_plan_test`, `vm_plan_restore`, `vm_place`).
- **UI**: the machine's Backups tab: its plans (target, schedule, kept copies, each machine's last
  copy and how it was held still, the last test with its screen), Back up now, Test now, Copies…
  (restore), Edit, Delete; New plan…; and the move into its own dataset.

Not built: the repository (restic) method for ext4 pools, Companion and non-ZFS/btrfs second
NASes; Companion says plans need Kiboto OS.
