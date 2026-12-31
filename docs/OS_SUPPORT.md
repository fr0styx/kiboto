# Kiboto OS installation and support

**Kiboto OS is in beta.** Use a spare system disk and disposable data for the first
installation. If this machine already runs a NAS system you want to keep, start with
[the edition comparison](FEATURES.md) and [Companion installation](INSTALLATION.md).
Installing the OS replaces the contents of the selected system disk.

## Before connecting the storage drives

| Check | First installation | If unsure |
| --- | --- | --- |
| Computer | Intel or AMD 64-bit PC, Debian 13 compatible | Identify the exact model and controller. ARM boards can use Companion. |
| Memory | 4 GB minimum, 8 GB or more for apps or virtual machines | Start without optional workloads. |
| System disk | Dedicated drive of at least 64 GB, preferably an SSD | Record its model, capacity and serial suffix locally. Disconnect other drives if practical. |
| Network | Wired Ethernet with a Debian driver and a router assigning addresses | Check cable, switch and router before starting. |
| Storage | Directly visible SATA or NVMe drives or a controller in HBA mode | Keep existing pools disconnected until the system starts. Never initialize a pool you intend to recover. |
| Optional hardware | Check each controller, graphics device and front panel separately | A successful boot only proves boot. Keep optional features off until verified. |

The [requirements and limitations](KIBOTO_OS.md#what-it-runs-on) describe the
supported architecture. For each model check the exact release and the test
performed. Treat a missing result as unverified. Preserve a verified backup on a
different device, the recovery kit, any pool keys and the previous installer.

## Install and prove the first share

1. Download the matching installer and verification files from the
   [release page](https://github.com/fr0styx/kiboto/releases).
   [Verify the download](KIBOTO_OS.md#check-the-download). Choose a USB stick
   larger than the ISO, at least 2 GB for the 2.1.5 image. Writing erases the stick.
2. Follow [the USB instructions](KIBOTO_OS.md#install-from-the-usb-image).
   Compare the disk model, capacity and identifier with your notes **before accepting
   any erase prompt**. Stop if two drives could match. Keep the sign-in code private.
3. [Sign in](KIBOTO_OS.md#the-first-sign-in) and save the recovery information away
   from the NAS. On a replacement installation, follow [system disk recovery](KIBOTO_OS.md#a-new-system-disk)
   before creating any storage. For a fresh trial, attach only disposable drives.
4. Create a [shared folder](SHARED_FOLDERS.md) and a separate household account.
   From a second device, open a test document. Confirm that read-only access blocks
   saving and that a different, unauthorized account cannot open it.
5. [Back up the test data](BACKUP_GUIDE.md). Restore a file into an empty folder on
   another disk and compare it with the original. Reboot only when no work is in
   progress. Confirm the share and permissions survive before moving other data.

## If a step fails

| Symptom | First check | Stop and get help when |
| --- | --- | --- |
| USB never starts | Verify the image and choose the USB entry in the boot menu. | A verified image repeatedly stops at the same prompt. |
| No address after installation | Check link lights and the router's address list. Read the console message locally. | The wired port never appears, or the same step keeps failing. |
| Expected disk or pool missing | Compare the local drive list with your notes. Keep the source disconnected if identity is unclear. | Setup offers to erase a disk you need or a previously healthy pool appears empty. |
| Access denied | Check the person, group, folder and app permissions. Reconnect with the intended account. | An unauthorized account can read or change files. Report this privately. |
| Backup incomplete | Review excluded folders, volume names and database export results. Retain the previous copy. | An expected file or database is missing from a test recovery. |
| Failure after update | Record both versions, preserve current data and read [returning to the earlier version](KIBOTO_OS.md#starting-from-before-an-update). | Boot loops, repeated rollback or different data after recovery. |

## GA Support & Lifecycle Promise

Once Kiboto OS exits beta after physical hardware qualification sign-off, the following lifecycle commitments apply to supported amd64 installations:

- **Debian 13 (Trixie) security window:** Kiboto OS 2.1.x tracks Debian 13 (Trixie). Debian's security updates (including kernel and base system fixes) apply automatically on a daily schedule throughout Debian 13's security support window.
- **ZFS and kernel update policy:** OpenZFS and the Linux kernel are tested together in CI before Kiboto advances the ZFS hold. A kernel update that OpenZFS does not yet support is held rather than breaking existing ZFS pools.
- **Stable vs Preview boundary:** Kiboto OS tracks **Stable** releases only. Preview and Edge channels carry `main` builds for Kiboto Companion and testing. Features listed as **Preview** in the [qualification register](OS_QUALIFICATION.md) remain outside the GA support guarantee until promoted.
- **Security-fix commitment:** Security issues follow [SECURITY.md](../SECURITY.md). Urgent security releases bypass any optional local Stable delay (`KIBOTO_STABLE_DELAY_HOURS`) and are offered immediately once signed and promoted.
- **Debian 13 to 14 upgrade stance:** Kiboto OS 2.1.x stays on Debian 13 (Trixie) and never performs an unannounced automatic `dist-upgrade`. Any future major move to Debian 14 will ship as an explicit, tested upgrade path with advance notice and documented rollback steps.

## Contact and handoff

For a potential data mismatch, pause new writes and preserve both copies.
Do not repeat an erase, overwrite a backup or attempt another rebuild to collect
evidence. Report security and access-control problems using the
[private reporting procedure](../SECURITY.md). For other problems, check
[known issues](https://github.com/fr0styx/kiboto/issues) and open a Kiboto OS
installation or recovery report. Beta support has no guaranteed response time.

Include the release, installation method, model family, controller type, boot mode,
last successful step, expected result, observed result and whether the original
data is safe. Review any excerpts locally. Omit names, addresses, serial numbers,
file paths, sign-in codes, credentials, recovery kits and raw diagnostics.

Maintainers should identify the affected release and stage, assign the appropriate
review team, reproduce on disposable equipment and record the retest against a
specific build. Escalate confirmed wrong-disk, data integrity, recovery or boot
failures to the release owner for a [rollout hold](RELEASING.md#stopping-a-release).
