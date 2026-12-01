# What Kiboto can do, by edition

<!-- Written by scripts/feature_matrix.py from docs/feature-matrix.json. Change the source, then run
     `python scripts/feature_matrix.py write`. -->

Kiboto runs in three ways. This page says what each can do today.

- **Kiboto Companion beside another NAS system.** The container on Unraid, TrueNAS SCALE, Proxmox, FygoOS, UGOS or ZettOS. That system keeps running the drives and the machine.
- **Kiboto Companion on plain Linux.** The container on Debian, Ubuntu or any Docker host with no NAS system of its own.
- **Kiboto OS.** A machine of its own: Debian 13 set up by the Kiboto OS install image. Kiboto runs the drives and the machine. In beta.

Keep your NAS system: Companion beside it. A Linux machine with Docker and no NAS system: Companion on plain Linux. A machine you give to Kiboto entirely, with a system disk of its own: Kiboto OS. Companion can move to Kiboto OS later, with its pools and a settings backup. [How to choose, and how to move](CHOOSE_AND_MOVE.md).

What the words mean:

- **Yes**: Kiboto does it.
- **Partly**: Kiboto does part of it; the note says which part.
- **View only**: Kiboto shows it; the NAS system changes it.
- **Your NAS system does this**: The NAS system or the Linux beside Kiboto does it, in its own settings.
- **Not yet**: Not there yet on this edition; it is being built.
- **Being checked**: Built, and still being checked on this edition.
- **No**: Not offered here.

## Storage

| | Companion, beside a NAS system | Companion, on plain Linux | Kiboto OS |
| --- | --- | --- | --- |
| Storage pools: create, grow, see their health<br><sub>Add a drive: a ZFS drive becomes a mirror, mirrors take one more mirror, a RAIDZ group is widened by a drive; a btrfs drive becomes a mirror or a pool gets more space. Adding is tried on a virtual machine. On plain Linux Kiboto makes new pools but does not take over pools that already exist.</sub> | View only | Partly | Yes |
| Replace a failed drive from the app<br><sub>Replace a drive of a ZFS, btrfs or mdadm pool that keeps a second copy, while the pool stays in use; each drive shows its model and serial number. A used drive that nothing uses can be erased first, after its serial number is typed. A notification says when the new drive is filled. Tried on a virtual machine (ZFS, btrfs, an mdadm mirror on loop devices), not yet with a real drive.</sub> | Your NAS system does this | Yes | Being checked |
| Encrypted ZFS storage pools (TPM auto-unlock + recovery key)<br><sub>New ZFS pools can use OpenZFS native AES-256-GCM encryption with a one-time 120-bit recovery key and optional TPM 2.0 auto-unlock at boot (including opt-in Strict Secure Boot PCR 7 sealing after recovery-key confirmation), with Storage UI and API actions to lock, unlock, toggle auto-unlock, and rotate the recovery key. Tried on a virtual machine with a virtual TPM, not yet on real hardware.</sub> | Your NAS system does this | Partly | Being checked |
| ZFS cache (L2ARC), write log (SLOG), and hot spare drives<br><sub>Add or remove read cache (L2ARC), sync write log (SLOG, single or mirrored), and hot spare drives on managed ZFS pools without disturbing data drives. Tried on a virtual machine, not yet on real hardware.</sub> | Your NAS system does this | Yes | Yes |
| ZFS ARC & L2ARC cache telemetry and memory limit<br><sub>Shows live OpenZFS ARC and L2ARC size and hit rate; on Kiboto OS and plain Linux lets you set a live and persistent ARC memory cap (512 MiB to 75% of RAM, or automatic). Tried on a virtual machine, not yet on real hardware.</sub> | View only | Yes | Yes |
| ZFS pool tuning (autotrim, autoexpand, recordsize, compression) & SSD TRIM<br><sub>View ZFS pool properties and SSD TRIM status on any host; on Kiboto OS and plain Linux toggle autotrim, autoexpand, atime, default compression, and recordsize, and run or stop on-demand SSD TRIM. Tried on a virtual machine, not yet on real hardware.</sub> | View only | Yes | Yes |
| ZFS dataset space breakdown (data vs. snapshots, compression) and quotas<br><sub>Lists every dataset in an OpenZFS pool with live data bytes, snapshot bytes, compression ratio, and current quota; on Kiboto OS and plain Linux sets or clears per-dataset quotas through the host door. Tried on a virtual machine, not yet on real hardware.</sub> | View only | Yes | Yes |
| ZFS pool command history and kernel event log<br><sub>Shows the recent OpenZFS pool command audit trail (zpool history) and kernel event log (zpool events), flagging checksum, I/O, or vdev fault ereports. Tried on a virtual machine, not yet on real hardware.</sub> | View only | Yes | Yes |
| ZFS pool feature flags, compatibility profile, and core properties<br><sub>Inspects OpenZFS pool feature flags (active, enabled, disabled/upgradable), ashift, compatibility profile, block cloning stats, fragmentation, and failmode via zpool get. Tried on a virtual machine, not yet on real hardware.</sub> | View only | Yes | Yes |
| ZFS per-vdev and per-drive live I/O statistics (zpool iostat)<br><sub>Samples 1-second live read/write IOPS and throughput per vdev, mirror/raidz group, SLOG/L2ARC device, and member disk via zpool iostat -vHp alongside cumulative averages. Tried on a virtual machine, not yet on real hardware.</sub> | View only | Yes | Yes |
| ZFS pool-wide snapshot explorer, hold protection, and space reclaim<br><sub>Lists every snapshot across an OpenZFS pool with exact reclaimable bytes and hold status; on Kiboto OS and plain Linux places/releases ZFS holds (kiboto-keep) to lock snapshots against pruning or deletes unheld snapshots through the host door. Tried on a virtual machine, not yet on real hardware.</sub> | View only | Yes | Yes |
| Btrfs space allocation, device I/O error stats, and filtered balance<br><sub>Shows Btrfs data/metadata/unallocated chunk breakdown and per-device I/O & corruption counters; on Kiboto OS and plain Linux runs safe filtered or full background balances with live progress and cancel. Tried on a virtual machine, not yet on real hardware.</sub> | View only | Yes | Yes |
| Btrfs subvolumes, snapshot tree, and optional qgroup space explorer<br><sub>Lists every subvolume and snapshot in a mounted Btrfs pool with generation, parent link, read-only status, and qgroup space when enabled, through the host door on Kiboto OS. Tried on a virtual machine, not yet on real hardware.</sub> | View only | Yes | Yes |
| Windows and Mac shares (SMB) | View only | Yes | Yes |
| Active SMB sessions, open files, and client disconnect<br><sub>Shows connected SMB clients, protocol & encryption status, open shares, and open file locks via smbstatus --json, with verified per-session disconnect through the host door on Kiboto OS. Tried on a virtual machine, not yet on real hardware.</sub> | Your NAS system does this | Partly | Yes |
| NFS shares | Your NAS system does this | No | Yes |
| Active NFS clients and applied kernel exports<br><sub>Shows active NFSv4/v3 clients (/proc/fs/nfsd/clients, rmtab) with open state counts alongside live kernel exports (exportfs -v) through the host door on Kiboto OS. Tried on a virtual machine, not yet on real hardware.</sub> | Your NAS system does this | No | Yes |
| A private folder for each person<br><sub>On Kiboto OS each person's folder belongs to their own account: shut to everyone else, open to them in the page and over the network, and its storage limit holds over the network too (ZFS and btrfs). At 90% of the limit the person and the administrators are told, at most once a day and never by waking a sleeping disk.</sub> | Yes | Yes | Yes |
| USB drives: open and eject | Your NAS system does this | No | Yes |
| Drive sleep | Your NAS system does this | No | Yes |
| Drive Health: checks, warnings, history | Yes | Yes | Yes |
| Live per-drive disk I/O throughput, IOPS, and queue depth<br><sub>Samples /proc/diskstats for real-time per-drive read/write MB/s, IOPS, % busy, and in-flight queue depth without ever waking sleeping hard drives.</sub> | Yes | Yes | Yes |
| Disk partition table & block filesystem map (lsblk)<br><sub>Displays the full Linux block device, partition, filesystem, UUID, transport, and mountpoint tree via lsblk without spinning up sleeping drives. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| NVMe controller health, wear endurance & PCIe link telemetry<br><sub>Reads NVMe sysfs controller details (firmware, PCIe speed/width) and NVMe SMART health logs (percentage used, available spare, media errors, total bytes read/written) without waking SATA/SAS HDDs. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Block device I/O scheduler, read-ahead & TRIM queue auditor<br><sub>Reads /sys/block/*/queue directly without waking sleeping drives to audit active I/O scheduler, read-ahead KB, queue depth, 512e/4Kn sector sizes, write cache, and hardware TRIM support. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| MDADM software RAID & Device-Mapper/LUKS volume inspector<br><sub>Reads /proc/mdstat and /sys/block/dm-* without waking drives to surface Linux software RAID rebuild/degraded states alongside LUKS, LVM, and multipath mapper devices. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Settings copy on the pools, to rebuild after a new system disk | No | No | Yes |
| iSCSI targets | Yes | Yes | Yes |
| Merged folders across fast and large drives<br><sub>On Kiboto OS a shared folder on a ZFS, btrfs or ext4 pool can be merged. Merging, the nightly move, the watch on opened files and turning it off were tried on a virtual machine, not yet over weeks on a real one. Not for folders shared over NFS.</sub> | Your NAS system does this | Yes | Being checked |
| Copies of a pool to another machine (replication)<br><sub>On Kiboto OS a copy to another machine signs in with a key of its own, shown when you make the job. When that machine is reinstalled, the job offers to forget its old identity.</sub> | Your NAS system does this | Yes | Yes |

## Files, apps and Kib

| | Companion, beside a NAS system | Companion, on plain Linux | Kiboto OS |
| --- | --- | --- | --- |
| File Explorer, previews and share links | Yes | Yes | Yes |
| Apps from the catalog (Docker) | Yes | Yes | Yes |
| App updates: told daily, by themselves if chosen, with a way back<br><sub>Once a day each app's new version is told about once, or installed by itself where the app is set to; nothing installs by itself unless chosen. A whole-app update makes a copy of the app's folders first, and the version before stays for 7 days so the app can go back.</sub> | Yes | Yes | Yes |
| App catalog outcome bundles (Photos, Cinema, Drive, Home PC Backups)<br><sub>Curated one-click starter collections in the App Catalog (Replace Google Photos, Home Cinema, Private Drive, Protect Every Home PC).</sub> | Yes | Yes | Yes |
| Automatic single sign-in (OIDC) for catalog apps via Pocket ID<br><sub>Automatically registers OIDC clients and injects sign-in configuration for supported catalog apps (Immich, Jellyfin, Nextcloud, OpenCloud) when Pocket ID is installed.</sub> | Yes | Yes | Yes |
| Virtual machines<br><sub>Not in the smaller -core image.</sub> | Yes | Yes | Yes |
| Live VM snapshots (QGA fsfreeze) and automatic snapshot schedules<br><sub>Not in the smaller -core image. Opt-in live filesystem freeze/thaw via QEMU Guest Agent around QMP savevm snapshots, plus per-VM hourly, daily, or weekly retention schedules.</sub> | Yes | Yes | Yes |
| Backups and restore | Yes | Yes | Yes |
| SFTP | Yes | Yes | Yes |
| Kib: answers from your own files, on your own hardware | Yes | Yes | Yes |
| Local AI Pack: Intel OpenVINO, NVIDIA CUDA, AMD ROCm & vision/OCR<br><sub>Auto-detects Intel, NVIDIA, and AMD GPUs for local chat, embeddings, and OpenAI/OVMS-compatible multimodal vision and PDF OCR, with CPU fallback.</sub> | Yes | Yes | Yes |
| People, roles and sign-in with a second step | Yes | Yes | Yes |
| A locked-out administrator gets back in from the console<br><sub>A one-time password from the machine itself, never from the network: `sudo kiboto reset-admin` on Kiboto OS, `docker exec -it kiboto python -m backend.reset_admin` beside a NAS system or on plain Linux. Two-factor sign-in can be turned off with it (a lost phone); the security log records each reset.</sub> | Yes | Yes | Yes |
| Ransomware guard: default inotify canaries and automatic SMB freeze<br><sub>Enabled by default on new installs using zero-wake Linux inotify canary watches, freezing writable SMB shares automatically on tamper detection.</sub> | Yes | Yes | Yes |

## The machine

| | Companion, beside a NAS system | Companion, on plain Linux | Kiboto OS |
| --- | --- | --- | --- |
| Kiboto updates with a way back<br><sub>Kiboto OS follows the Stable and Beta channels; the container can also follow Edge.</sub> | Yes | Yes | Yes |
| System updates: kernel, ZFS, Docker<br><sub>Kiboto OS installs Debian's security fixes by itself, the kernel included, and never restarts the machine for them: it tells when a restart would finish them, and when a day's install failed. A switch on the Updates card turns this off, after a question. ZFS and Docker move to versions a release was tested with.</sub> | Your NAS system does this | Your NAS system does this | Yes |
| Network settings<br><sub>Kiboto OS changes the address, IPv6, further routes, the DNS servers, VLANs, the packet size, a bond of ports and the bridge for virtual machines, each with a way back, and Wake-on-LAN.</sub> | View only | View only | Partly |
| Network diagnostics: NIC error counters, ping, and DNS lookup<br><sub>Shows per-interface link speed, MTU, RX/TX traffic, and error/drop counters from sysfs, plus bounded ping and DNS latency checks from the NAS.</sub> | Yes | Yes | Yes |
| Open listening TCP/UDP ports and process audit<br><sub>Lists open listening TCP and UDP ports with bind address, exposure scope (all interfaces vs. loopback), and owning process via ss (through the host door on Kiboto OS).</sub> | Yes | Yes | Yes |
| Network routing table & ARP/NDP LAN neighbor cache<br><sub>Inspects IPv4/IPv6 kernel routing tables (default gateways, metrics, Docker/VLAN subnets) and live ARP/NDP MAC-to-IP LAN neighbors via iproute2 JSON. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| TCP/UDP socket state summary & connection leak monitor<br><sub>Reads /proc/net/tcp*, /proc/net/sockstat* directly without subprocesses to track ESTABLISHED, LISTEN, TIME_WAIT, CLOSE_WAIT, and UDP socket counts with connection leak advisories. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| NIC hardware offloads, ring buffers & driver firmware (ethtool)<br><sub>Reads NIC driver/firmware, hardware offload flags (TSO, GSO, GRO, RX/TX checksum), and RX/TX ring buffer sizing via ethtool with sysfs fallback to diagnose multi-gigabit NAS throughput bottlenecks. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Netfilter conntrack & SoftIRQ packet drop monitor<br><sub>Reads /proc/net/softnet_stat and /proc/sys/net/netfilter/nf_conntrack_* without subprocesses to detect SoftIRQ packet drops and firewall conntrack exhaustion. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| NIC bonding, Linux bridge & 802.1Q VLAN health inspector<br><sub>Reads /proc/net/bonding/*, /sys/class/net/*/bridge, and /proc/net/vlan/config without subprocesses to verify LACP/failover slave status, link failure counts, STP bridges, and VLAN tags. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Firewall<br><sub>On after an install from Kiboto's USB image; on other installs off until you turn it on. Your home network reaches everything, unsolicited Docker bridge input is dropped, and the outside reaches only what you tick (including iSCSI, configured WebDAV port, and published app ports).</sub> | Your NAS system does this | Your NAS system does this | Yes |
| Restart and shut down | Yes | Yes | Yes |
| Power schedule: wake and sleep at set times<br><sub>On Kiboto OS it is tried on a virtual machine, not yet for a night on a real one.</sub> | Yes | Yes | Being checked |
| CPU power mode (quiet/powersave, balanced, performance)<br><sub>Shows live CPU frequency driver, scaling governor, energy preference (EPP), and clock speed; on Kiboto OS switches between powersave, balanced, and performance and persists via systemd-tmpfiles. Tried in unit tests and on Linux sysfs, awaiting bare-metal Kiboto OS verification.</sub> | View only | View only | Yes |
| ACPI wakeup sources & sleep states auditor<br><sub>Reads /proc/acpi/wakeup and /sys/power sleep modes without subprocesses to verify Wake-on-LAN readiness and diagnose unwanted USB/PCIe wakes. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Battery backup (UPS)<br><sub>On Kiboto OS a UPS on a USB cable or behind a NUT server is found by itself. Tried on a virtual machine with a pretend UPS: on battery it warns, at low battery it stops the apps and shuts the machine down, and the apps start again at the next start. Not yet tried with a real UPS on Kiboto OS.</sub> | Yes | Yes | Being checked |
| Alerts when an app needs a look or Kiboto's disk fills<br><sub>An alert when an app crashes, keeps restarting or fails its health check, and when Docker stops answering; and when the disk with Kiboto's data is almost full. Each is told once, and again when it is well; the Apps switch in Notifications turns the app alerts off.</sub> | Yes | Yes | Yes |
| Server name, time zone and the SSH switch | Your NAS system does this | Your NAS system does this | Yes |
| Clock sync (NTP) status and custom time servers<br><sub>Shows live systemd-timesyncd server, stratum, offset, and jitter, and configures custom NTP time servers (or system defaults) via /etc/systemd/timesyncd.conf.d/kiboto.conf through the host door on Kiboto OS. Tried on a virtual machine, not yet on real hardware.</sub> | Your NAS system does this | Your NAS system does this | Yes |
| System services health, safe restart, and journal logs<br><sub>Shows live systemd health for core NAS services (Samba, NFS, Docker, ZFS, SMART, NTP, Kiboto), streams recent journalctl logs, and restarts safe allowlisted services through the host door on Kiboto OS. Tried on a virtual machine, not yet on real hardware.</sub> | Your NAS system does this | Your NAS system does this | Yes |
| Boot time breakdown & startup unit profiler (systemd-analyze)<br><sub>Shows firmware, bootloader, kernel, initrd, and userspace boot durations plus the slowest systemd startup units through the host door on Kiboto OS. Tried on a virtual machine, not yet on real hardware.</sub> | No | View only | Yes |
| Start from before an update (copies of the system on a btrfs system disk)<br><sub>The install image formats the system disk as btrfs. Before each Kiboto update and before Debian's packages change (at most once in 12 hours), a copy of the system is kept (the newest five); the start menu lists them under "Kiboto: start from before an update". Docker's data is shared by every copy. ext4 system disks keep no copies. Tried on a virtual machine, not yet on real hardware.</sub> | No | View only | Yes |
| Systemd failed units & boot error journal quick-view<br><sub>Lists failed systemd units and recent error-level journal entries from the current boot via kiboto-door so admins can diagnose broken services without SSH. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Scheduled host maintenance timers (systemd timers)<br><sub>Shows all scheduled systemd maintenance timers (fstrim, e2scrub, zfs-scrub, apt-daily, logrotate, and Kiboto timers) with next and last run timestamps through the host door on Kiboto OS. Tried on a virtual machine, not yet on real hardware.</sub> | No | View only | Yes |
| System cron & periodic jobs auditor (/etc/cron.*)<br><sub>Reads /etc/crontab, /etc/cron.d/*, and /etc/cron.{hourly,daily,weekly,monthly} directly without subprocesses so administrators can audit legacy scheduled tasks alongside systemd timers. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Active host login sessions & SSH access audit<br><sub>Shows currently active host TTY/SSH login sessions and recent accepted or failed SSH authentication attempts from the systemd journal through the host door on Kiboto OS. Tried on a virtual machine, not yet on real hardware.</sub> | No | View only | Yes |
| Kernel hardware error log (dmesg) and BIOS/UEFI firmware info<br><sub>Shows kernel version, BIOS/UEFI firmware metadata, and filtered dmesg hardware errors (storage/NVMe/ZFS, memory/MCE, network, USB, thermal) through the host door on Kiboto OS. Tried on a virtual machine, not yet on real hardware.</sub> | View only | Yes | Yes |
| Diagnostics file for support<br><sub>One zip with the system, hardware, drives (read without waking them), apps, VMs, network, logs, the app's own health (memory, databases, last update, settings without secrets), backup jobs, the security check and whether update and app servers answer, plus a README. Passwords, keys and tokens are removed.</sub> | Yes | Yes | Yes |
| Anonymous weekly report (opt-in)<br><sub>Off by default. When turned on, once a week: version, platform, processor type, a drive range and features in use, under a random id that is forgotten when it is turned off. Kiboto's receiver keeps no addresses; totals are public at kiboto.net/v1/stats.</sub> | Yes | Yes | Yes |
| PCIe and USB hardware inventory (drivers & IOMMU groups)<br><sub>Lists attached PCIe cards (GPUs, NVMe controllers, HBAs, NICs with kernel driver and IOMMU group) and USB peripherals (UPS, dongles, hubs) using lspci/lsusb with sysfs fallback.</sub> | Yes | Yes | Yes |
| PCIe link negotiation & bandwidth bottleneck auditor<br><sub>Reads /sys/bus/pci/devices current vs max PCIe link speed and lane width without subprocesses to flag NVMe drives, HBAs, NICs, or GPUs running below rated bandwidth. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Thermal zones, trip points & cooling throttling inspector<br><sub>Reads /sys/class/thermal zones, ACPI trip points, and processor cooling device throttling states without subprocesses or disk wake. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Loaded kernel modules & drivers inspector (/proc/modules)<br><sub>Reads /proc/modules directly without subprocesses to list loaded storage, filesystem (ZFS/Btrfs), network, GPU, and virtualization kernel modules with memory footprint and dependency counts. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Memory breakdown, swap/ZRAM, and Linux PSI stall pressure<br><sub>Reads Linux Pressure Stall Information (/proc/pressure for CPU, memory, and I/O contention), detailed RAM cache/slab/dirty breakdown, and active swap/ZRAM devices without waking drives.</sub> | Yes | Yes | Yes |
| Kernel virtual memory, OOM killer & reclaim stall auditor (vmstat)<br><sub>Reads /proc/vmstat (OOM kills, direct reclaim stalls, compaction stalls, swap I/O) and /proc/sys/vm tuning parameters without subprocesses to diagnose memory pressure. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| NUMA topology & HugePages / THP auditor<br><sub>Reads /proc/meminfo HugePages, sysfs Transparent HugePages policy, and NUMA node memory/CPU topology without subprocesses for VM and database tuning. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Kernel sysctl tuning inspector (VM, network buffers, inotify)<br><sub>Reads curated Linux /proc/sys tuning parameters (swappiness, dirty ratios, TCP congestion control, socket buffers, inotify watch limits) and highlights common NAS bottlenecks. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Mounted filesystems, read-only health & inode capacity<br><sub>Inspects local mounted filesystems (/proc/mounts + statvfs) for disk space, inode exhaustion warnings, and unexpected read-only remounts without blocking on remote shares. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Top CPU & memory process inspector (/proc)<br><sub>Reads /proc directly without spawning subprocesses or waking disks to list top processes by resident memory (RSS) or CPU time, thread counts, and zombie detection. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Open file descriptors & kernel limits auditor (file-nr)<br><sub>Reads /proc/sys/fs/file-nr and per-process /proc/<pid>/fd counts without subprocesses to detect file descriptor leaks before services hit EMFILE. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Filesystem watchers (inotify) & kernel AIO limits auditor<br><sub>Reads /proc/sys/fs/inotify/*, AIO limits, and per-process /proc/<pid>/fdinfo watches without subprocesses to prevent ENOSPC watcher exhaustion for media and sync apps. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Hardware security posture (TPM 2.0, Secure Boot, AES-NI & entropy)<br><sub>Reads sysfs and /proc directly without subprocesses to verify TPM 2.0 readiness, EFI Secure Boot state, hardware RNG, kernel entropy pool, and CPU AES-NI/SHA hardware crypto offload. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| CPU microcode, SMT & hardware vulnerability mitigations<br><sub>Reads /sys/devices/system/cpu/vulnerabilities, SMT control, and /proc/cpuinfo microcode revision without subprocesses to audit Spectre/Meltdown/MDS/Downfall mitigations. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Kernel clocksource & hardening posture inspector<br><sub>Reads sysfs clocksource0 (TSC vs HPET/ACPI fallback) and kernel hardening sysctls (ASLR, kptr_restrict, dmesg_restrict, BPF, Yama ptrace) without subprocesses. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Hardware IRQ interrupts & CPU balance inspector<br><sub>Reads /proc/interrupts without subprocesses to surface top NVMe/NIC/HBA interrupt consumers and flag single-CPU IRQ hotspots. Tried on a virtual machine, not yet on real hardware.</sub> | View only | View only | Yes |
| Dynamic DNS, HTTPS certificates, access from away<br><sub>Getting a certificate over DNS and the HTTPS listener were tried on a virtual machine against a test certificate authority, not yet with Let’s Encrypt and a real Dynamic DNS name.</sub> | Yes | Yes | Being checked |
| Zero-VPN family remote access wizard (Tailscale Funnel & Cloudflare Tunnel)<br><sub>Guided preflight and setup for sharing chosen apps with family over HTTPS without requiring a VPN client on every device.</sub> | Yes | Yes | Yes |
| User scripts (on-demand and scheduled)<br><sub>Runs shell or Python scripts on demand or on a schedule; on Kiboto OS scripts execute in a confined non-root systemd transient unit through the host door.</sub> | Yes | Yes | Yes |

## Front panel hardware (Zettlab D4, D6 and D8 Ultra)

| | Companion, beside a NAS system | Companion, on plain Linux | Kiboto OS |
| --- | --- | --- | --- |
| Fans: curves, quiet at night, fan stop while drives sleep<br><sub>On the D4 the kernel keeps the fans, and Kiboto shows them.</sub> | Yes | Yes | Yes |
| Light bar<br><sub>The Zettlab D4's too, without the rainbow effect. Breathe, Flow, Chase and Flashing can blend into a second colour.</sub> | Yes | Yes | Being checked |
| Front screen<br><sub>Kiboto OS draws the screen with the plain renderer. The D4's screen is not drawn yet.</sub> | Yes | Yes | Partly |
| Start-up and shutdown animation on the front screen<br><sub>Off by default: Kiboto's logo, moving (the bar fills or empties, the eyes blink), Kib (its start-up waits until Kiboto is ready, then finishes), or your own animation from a GIF, animated PNG or WebP (640 x 172, at most 10 seconds), with a preview and a button to play it on the screen. Plays when Kiboto starts and stops. Needs a front screen Kiboto can draw on.</sub> | Yes | Yes | Yes |
| Card copies from the SD and microSD slots | Yes | Yes | Yes |
| Fan watchdog beside the app<br><sub>On Kiboto OS it runs in the machine's root service, which outlives a web process that hangs.</sub> | Yes | Yes | Yes |

## Where it runs

| | Companion, beside a NAS system | Companion, on plain Linux | Kiboto OS |
| --- | --- | --- | --- |
| Processors | amd64 and arm64 | amd64 and arm64 | amd64 |
| Installed as | A container | A container | An install image for a USB stick, or a script on Debian 13 |
| Kiboto's look from the USB stick to the console<br><sub>The USB stick's menu is Kiboto's (Debian's own entries under More options); Debian's installer shows Kiboto's banner, colours and type; the installed machine's start menu says Kiboto OS; a splash with Kib's face shows the first setup's steps; the console shows Kiboto's mark in block characters, the address, pools, updates and SSH, and the first sign-in code while it waits. Tried on a virtual machine, not yet on real hardware.</sub> | No | No | Yes |
| Encrypted system disk install profile and offline image folder<br><sub>The install image's second entry encrypts the system disk (LUKS under LVM; it builds no mirror). An image built with KIBOTO_OFFLINE_DIR carries that folder onto the machine, but the install still downloads what it needs.</sub> | No | No | Being checked |
| Secure Boot<br><sub>May stay on: ZFS is signed with the machine’s own key, which the firmware learns once at the screen after the install. Tried on a virtual machine with Secure Boot, not yet on a real PC or from the USB image.</sub> | Your NAS system does this | Your NAS system does this | Being checked |
| Move to Kiboto OS from the container<br><sub>Import the pools, then restore a settings backup made in the container: people, passwords and shares come along, and each share is pointed at the pool that holds its folder. Drilled on a virtual machine, not yet on a real one.</sub> | No | No | Being checked |

Something here does not match what you see? Please open an issue: the page is kept in step with every
change, and a wrong line is a bug.
