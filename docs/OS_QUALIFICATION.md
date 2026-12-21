# Kiboto OS qualification register

This is a proposed scope for the first stable release. The [feature matrix](FEATURES.md)
still marks these features as being checked. Each row assigns a reviewing team and a
specific task. No result is implied. Use only disposable disks and synthetic accounts
and files for the rehearsals. Keep raw test logs and device identifiers private.

**Required** rows need a named reviewer, candidate image digest, configuration,
reproduction steps and evidence of a pass before sign-off. A failed or missing
result holds the candidate. **Preview** rows stay outside the support promise until
tested on the relevant hardware or client. Publish that limitation and a fallback
with the release. A preview feature that can damage supported data or interrupt
boot still blocks release. The reviewer must record any such finding.

Check the [resource and interface worksheet](OS_RESOURCES.md) for each candidate.

Run the [independent hardware pilot](OS_PILOT.md) on a fixed candidate.

Review the [beta exit evidence](OS_RELEASE_DECISION.md) before asking for sign-off.

Keep the Q identifier stable when a feature is renamed. When moving a feature out
of review, update the matrix, preserve the evidence in the release record and remove
its row here. Do not reuse retired identifiers. Keep the [release procedure](RELEASING.md)
and the OS support scope in sync.

| ID | Feature | Review team | Scope | Required evidence |
| --- | --- | --- | --- | --- |
| Q001 | Pools from drives of different sizes | Storage | Required | Grow a two-copy pool with unequal drives. Verify usable bytes, degraded reads and rebuild. |
| Q002 | Media pools: drives of any size with a safety drive (SnapRAID) | Storage | Preview | Remove the largest media drive and restore one missing file from parity. |
| Q003 | Replace a failed drive from the app | Storage | Required | Interrupt a replacement, restart, resume and compare the recovered data with the original. |
| Q004 | Copy a failing drive to a spare before it dies | Storage | Preview | Lose power while copying to a spare and confirm the source still boots or mounts. |
| Q005 | Time-locked snapshots against ransomware | Storage | Preview | Test retention before expiry, after a clock change and after a restart. |
| Q006 | Full check of a new drive, with a certificate | Hardware | Preview | Interrupt a burn-in on a disposable drive and verify that the other bays stay idle. |
| Q007 | Files a pool check found damaged, with an earlier version put back | Storage | Required | Inject damage in a disposable pool. Recover a verified copy without replacing healthy files. |
| Q008 | Kept copies after restores and rollbacks | Recovery | Required | Apply retention twice and restore both the oldest retained and most recent versions. |
| Q009 | Files: a Home page, named places and the last folder per person | Files | Required | Sign in as two people and confirm that each home shows only authorized items. |
| Q010 | Files: click to select, one menu, one details panel, a transfer tray, one clash question and a quieter Trash | Files | Required | Copy a directory with non-ASCII names and compare content and permissions. |
| Q011 | Files: a share sheet, a links page and Files' own Settings | Sharing | Required | Share a folder read-only and check write denial and revocation from a second client. |
| Q012 | Files: big folders, a choice per clash, and batch rename and recent files on the server | Files | Required | Page through a large folder during edits without losing or duplicating entries. |
| Q013 | Earlier versions of files and folders, for everyone who may write there | Recovery | Required | Restore an earlier version beside the current file and compare both contents. |
| Q014 | Free up space: files kept more than once, of every kind, in Files | Files | Required | Preview space reclaimed and confirm that kept items survive cleanup. |
| Q015 | Tasks: an app for every copy, upload and background task, and ⇅ in the top bar for a quick look | Files | Required | Cancel and resume an upload, then compare the result with the original. |
| Q016 | Files: tabs, split view, details, Recent and search filters | Files | Preview | Copy between split panes and verify the selected destination after reload. |
| Q083 | Files: a folder tree in the sidebar | Files | Preview | Open the tree with a pool asleep and confirm the drive stays asleep until its place is opened. |
| Q017 | Live folders: Files windows show changes made elsewhere | Files | Preview | Edit from another client and confirm visible changes without losing the selection. |
| Q018 | Search the text inside files from Files | Files | Preview | Remove access to a folder and confirm that search stops returning its text. |
| Q019 | Cinema: posters, plots and age ratings online, age limits and household subtitles | Media | Preview | Check a child profile with online metadata available and offline. |
| Q020 | Cinema: phone-sized copies to watch offline | Media | Preview | Interrupt an offline conversion and reopen the finished file on a phone. |
| Q105 | Cinema: converting films on the graphics chip (Intel Quick Sync) | Media | Preview | On an Intel chip, turn the setting on and confirm the test clip passes; convert an H.264 and a 4K HEVC 10-bit film to a smaller size and an HDR10 film, checking size, brightness and the HDR picture by eye; run two conversions at once; confirm a 4:4:4 film falls back to the processor and Test again still passes. |
| Q021 | Watch a film together | Media | Preview | Reconnect a viewer during playback and verify position and access. |
| Q022 | Casting films and songs to TVs and speakers (Chromecast, Google TV, DLNA, AirPlay) | Media | Preview | Cast to two supported receivers and verify that stopping revokes the stream. |
| Q023 | Media server for TVs and consoles at home (DLNA) | Media | Preview | Confirm a home player lists only media exposed to it after a server restart. |
| Q024 | Photos: a Library that keeps each photo's shape, Memories, Collections, selection, places, things, a map, look-alikes and search | Photos | Preview | Import a dated album, compare originals and check permissions from a second account. |
| Q025 | Photo settings: your own and the household's, in one place | Photos | Preview | Change one person's preferences and verify household defaults remain unchanged. |
| Q026 | RAW photos developed on the NAS (LibRaw), on demand | Photos | Preview | Develop sample RAW formats, reopen results and compare untouched originals. |
| Q027 | Smart albums: saved searches that fill themselves | Photos | Preview | Change metadata and verify album membership and per-person visibility. |
| Q028 | Moving pictures play in their Photos tile | Photos | Preview | Check animation with reduced motion enabled and on a low-memory phone. |
| Q029 | Desktop widgets from apps | Apps | Preview | Disable an app widget and confirm its content disappears for other users. |
| Q030 | Desktop widget for virtual machines | Virtualization | Preview | Stop a guest from the widget and compare the state on the VM page. |
| Q031 | App updates: told daily, by themselves if chosen, with a way back | Apps | Required | Update a disposable app, roll back and reopen its saved data. |
| Q032 | Known weaknesses in app images (Trivy), with a badge only when a fix exists | Apps | Preview | Test scan status when the local image scanner is offline and its data is stale. |
| Q033 | Before an install: where an app comes from, what it may do, and what would stop it | Apps | Required | Compare requested mounts, permissions and source with the final installed configuration. |
| Q034 | Apps that work together (Sonarr, Radarr, Lidarr, Prowlarr, Bazarr, Seerr, downloaders, Jellyfin) | Apps | Preview | Install linked media apps and check that only intended folders are shared. |
| Q035 | Apps whose Compose file follows a Git repository | Apps | Preview | Change the source revision and verify manual approval of added access. |
| Q036 | One start order for apps and virtual machines | Apps | Preview | Restart with a dependency unavailable and confirm the waiting app reports the cause. |
| Q037 | Kiboto picks: hand-reviewed community apps | Apps | Preview | Review one catalog entry against its installed image, folders and readiness result. |
| Q038 | Who can reach each app: home only, your private network, or a public link behind Kiboto's sign-in | Sharing | Required | Change an app's reach and verify allowed and denied clients after restart. |
| Q039 | Each person's own apps: who can open and look after each app, and "Only through Kiboto's sign-in" | Sharing | Required | Remove one person's app access and verify other people retain their access. |
| Q040 | Each app at a name of its own, over HTTPS | Network | Preview | Renew a local certificate and reconnect by the assigned name from a second client. |
| Q041 | Virtual machines | Virtualization | Preview | Restart the host with a guest running and check guest storage on return. |
| Q042 | PCI and graphics card passthrough page | Virtualization | Preview | Reboot after passthrough setup and verify that host storage stays attached. |
| Q043 | Live VM snapshots (QGA fsfreeze) and automatic snapshot schedules | Virtualization | Preview | Interrupt guest freezing and confirm the guest can write again. |
| Q044 | VM backups while the machine runs, clone, export and import | Virtualization | Preview | Restore a running guest backup into an isolated network and compare files. |
| Q045 | One-click machines: Windows 11, Home Assistant OS and cloud images | Virtualization | Preview | Boot each supported template on documented hardware and verify guest networking. |
| Q046 | Android machine from your own disc | Virtualization | Preview | Install from a supported disc and confirm the guest restarts with persistent data. |
| Q047 | A machine's screen with sound in a desktop app (SPICE) | Virtualization | Preview | Open the machine in Remote Viewer on Windows and Linux through the web port (on Kiboto OS and on a Companion without host networking) with sound; confirm a wrong authority is refused, no SPICE port listens, a guest on the private network can't reach 10.0.2.2:61001, and disconnect closes the console. With spice-vdagent in a Debian guest (the dialog's line) and the guest tools disc in Windows, copy and paste works both ways and the screen follows Remote Viewer's window. With 2 USB slots, a USB stick plugged into the viewer's computer goes to the machine from Remote Viewer's USB menu, also after 5 minutes, and nothing goes by itself; with 2 screens, a Debian machine on virtio and a Windows machine on QXL each show two windows in Remote Viewer. |
| Q048 | Free a machine's unused disk space (Free N GB on its Disk fact) | Virtualization | Preview | Compact an offline disk and compare guest files and reported free space. |
| Q049 | Guest tools put in from a machine's page, and a clean shutdown through them | Virtualization | Preview | Install guest tools and verify clean shutdown and recovery when the agent stops. |
| Q050 | Restore one app from any backup | Recovery | Required | Restore one app with its database and compare a private attachment and record. |
| Q051 | Whole-PC backup of the computers at home (UrBackup) | Recovery | Preview | Recover a supported PC backup into a spare machine and open a sample file. |
| Q052 | Jellyfin on the TV, on Kiboto's library | Media | Preview | Play a library item on a supported TV and verify that restricted folders stay hidden. |
| Q053 | Sign in on TVs with Kiboto (Jellyfin Quick Connect) | Media | Preview | Pair a TV, sign out and verify that a used pairing code cannot reconnect. |
| Q054 | Sync with your computer (Syncthing) | Files | Preview | Edit a synced document offline on both clients and recover both versions. |
| Q055 | Music on your phone with Navidrome | Media | Preview | Play music from a phone offline and verify access after changing accounts. |
| Q056 | Kiboto's own music server for phone players (Subsonic) | Media | Preview | Compare library visibility before and after revocation in a phone player. Play lossless songs converted on three phones at once and confirm each gets a converted stream; seek in an iPhone player and download a converted song for offline play. |
| Q057 | Cameras on Frigate | Media | Preview | Restart recording after a storage interruption and review retention limits. |
| Q058 | Off-site backup: ready-made places with a monthly cost estimate | Recovery | Preview | Compare the estimate with a provider invoice and restore a sample from each preset. |
| Q059 | Kib: answers from your own files, on your own hardware | Search | Preview | Revoke file access, refresh the index and verify answers respect the new scope. |
| Q060 | Start menu: every app in one place, one search, and All apps on phones | Desktop | Required | Find and open an authorized app using keyboard and touch under separate roles. |
| Q061 | Phone shell & installable web app (PWA) | Desktop | Required | Install the web app, reconnect from offline and resume an interrupted task. |
| Q062 | Settings in groups, each page with its own address | Desktop | Required | Reload an addressed settings page and verify the same tab, theme and scroll position. |
| Q063 | Search settings: every page, tab and setting by name | Desktop | Required | Find a permitted setting by its translated name and check that hidden pages stay hidden. |
| Q064 | Helper accounts: a sign-in for someone helping you, for 1 hour to 7 days | Accounts | Preview | Expire a helper account mid-session and verify revocation appears in activity history. |
| Q065 | Root work allowed only with an administrator's password the root service checks | Accounts | Required | Confirm privileged operations need current administrator approval and leave a record. |
| Q066 | Calendar: your own and shared calendars, repeating events, invitations, tasks and reminders | Calendar | Preview | Edit one occurrence across a daylight-saving boundary and verify invites and sharing. |
| Q067 | Calendar on phones: the phone's own calendar app reads Kiboto's calendars (CalDAV) | Calendar | Preview | Sync a phone calendar across time zones and check subscription removal. |
| Q068 | Contacts on phones and computers: the phone's own contacts app syncs with Kiboto (CardDAV) | Calendar | Preview | Edit contacts from two clients and verify conflict handling and access revocation. |
| Q069 | Network diagnostics: NIC error counters, ping, and DNS lookup | Network | Required | Disconnect Ethernet and distinguish link loss, missing address and DNS failure. |
| Q070 | Notifications: what needs you, by app, quiet hours | Desktop | Required | Acknowledge a drive alert, reload and verify preferences remain per person. |
| Q071 | Server name, time zone and the SSH switch | Network | Required | Change name and time zone, reboot and verify remote access remains as configured. |
| Q072 | History: an app of its own with one record of sign-ins, changes, file activity and events, My activity for everyone and its own Settings | Accounts | Required | Reconcile a file and account change with their actor, time, outcome and permissions. |
| Q073 | NVIDIA's own graphics driver (Settings › Hardware & power › Graphics) | Hardware | Preview | Test a supported GPU after a kernel upgrade and recover when the driver fails. |
| Q074 | Built-in HTTPS on the web port, with this NAS's own certificate authority | Network | Required | Trust the local certificate from a second device and check renewal and name changes. |
| Q075 | Front screen | Hardware | Preview | Compare each supported panel with the reported bay status after reboot. |
| Q076 | Front screen looks | Hardware | Preview | Switch panel layouts, verify brightness persistence and confirm desktop isolation. |
| Q077 | ZFS added when it is first needed (faster install) | Storage | Preview | Install on demand, update the kernel and reimport a test mirror with matching files. |
| Q079 | Copy files out of a running virtual machine onto the NAS | Virtualization | Preview | Copy a file and a folder out of Linux and Windows guests, then compare checksums. |
| Q080 | All audio tracks in one stream | Media | Preview | Switch sound tracks of a converted film in Firefox and Safari and confirm the picture never restarts. |
| Q081 | JPEG XL photos: thumbnails, the viewer and Photos | Photos | Preview | Open sample lossless, lossy and sideways JPEG XL photos in Files, the viewer and Photos. |
| Q082 | Folders shared with new virtual machines over virtiofs | Virtualization | Preview | Mount a shared folder in Linux and Windows guests, write files and check owners on the NAS. |
| Q094 | Windows machines: speed settings and Install Windows for me | Virtualization | Preview | Install Windows 11 unattended on virtio, then compare idle load with and without speed settings. |
| Q084 | Disc images: a larger catalog of official downloads, with a search and shelves | Virtualization | Preview | Download each new catalog disc, confirm its checksum passes, and boot its installer in a machine. |
| Q100 | Machines give unused memory back to the NAS | Virtualization | Preview | Free memory in Linux and Windows guests and confirm QEMU's resident memory drops and the ZFS cache grows. |
| Q103 | This NAS's own remote access server (Headscale), off by default | Network | Preview | Turn the server on with a test name, forward TCP 443 and UDP 3478, run the setup's router checks (a CGNAT or second-router verdict where there is one, NAT loopback) and the phone test over mobile data, join the NAS from the setup's This NAS step (from a NAS already on a Tailscale account: the list of what stops, `tailscale switch --list` shows both profiles, the NAS is `tag:nas` in `headscale nodes list`, the join key is in no process list, file or log, and the container's /etc/hosts has the name on 127.0.0.1), restart Tailscale's container and confirm it stays on its own server, Go back to Tailscale and confirm Funnel links answer again; add an adult's Android phone with the one-time key and a kid's iPad (from People) by pasting its sign-in link, confirm the person pages show no refused access rules, the kid's device reaches Kiboto's web page but not SMB (445) or SSH while the adult's reaches SMB, the key is in no log or file under the server's folder, a phone relays through this NAS with UDP blocked, turning the kid off signs their iPad out and Remove takes a device off in one tap; then turn it off and confirm both ports close and the NAS is back on Tailscale. |
| Q098 | Gaming PC and graphics card options for machines | Virtualization | Preview | On a NAS with a second graphics card, make a Gaming PC, read and upload the vBIOS, play over Sunshine and Moonlight with HDMI audio, then stop and start it twice. |
| Q089 | Encrypted folders inside a shared folder (password + recovery key) | Storage | Required | Open a test folder with its recovery key, change its password, and confirm Windows sharing hides its key folder. |
| Q099 | Virtual machine templates | Virtualization | Preview | Make a Linux cloud image and a sysprepped Windows machine templates, make linked and full machines from them, and check new names, MACs and SSH host keys. |
| Q090 | Encrypted shared folders on ZFS pools (password + recovery key) | Storage | Preview | Lock a folder while a computer has it open over SMB, restart, unlock with the recovery key and compare files. |
| Q091 | Encrypted shared folders on pools that are not ZFS (password + recovery key) | Storage | Preview | Restart the root service on btrfs and ext4, confirm Locked after update, and that SMB and backups never saw an empty folder. |
| Q102 | Encrypted shared folders: who may open one, own passwords and a lock strip in Files | Storage | Preview | Take a person off a folder's list with the folder password while their computer has it mapped over SMB and confirm the connection ends and Files refuses them; add an own password on a btrfs folder and on a ZFS folder, lock, unlock with it, then remove it; on ZFS also delete an account that has one and confirm its slot is gone from the folder's key box. |
| Q101 | Encrypting a shared folder that has files (by copying), and Open at start | Storage | Preview | Encrypt a folder with files on ZFS and on btrfs, stop and resume the copy, switch over and compare checksums and owners; turn Open at start on with a TPM and restart. |
| Q092 | Light machines (LXC containers) | Virtualization | Preview | Make Debian and Alpine light machines on ZFS and btrfs pools, check their account numbers (two made at once), a shared folder's file owners, the home network, a Debian 13 one's own network services, Docker inside and deleting it from a Btrfs pool, and a reboot with start with the NAS after a router. |
| Q097 | Cloud images: more systems and ready-made roles (Docker, k3s, dev box) | Virtualization | Preview | Start each new cloud image with every role, then join a k3s agent to a server and run a container. |
| Q095 | Several network adapters per virtual machine, each with an optional VLAN number | Virtualization | Preview | Put a guest on VLAN 20 of br0, capture tagged frames on the switch port and confirm the NAS's own address, routes and untagged traffic are unchanged. |
| Q096 | Router and firewall virtual machine in one click (OPNsense, or pfSense from your own disc) | Virtualization | Preview | Make an OPNsense router with WAN on a VLAN or its own network card and LAN on br0; restart the NAS and confirm it starts first and clients get addresses and internet through it. |
| Q104 | Friends' Kiboto: two households' boxes keep each other's backups and share folders, calendars and albums | Sharing | Preview | Pair two boxes in two separate home networks by invite and check numbers, back up one to the other within a limit, restore it on a fresh box with the friend backup code, and edit a shared folder, calendar and album from both sides. Calendars (F8): share one calendar busy only and another full details to change; on the friend's box an administrator gives them to one adult and one kid; the busy one shows only "Busy" in the window and on a phone, the adult adds, moves and deletes an event of the other from the window and from a phone and it shows on the sharing box with their name, the kid cannot change it, a change made from an older copy is refused, and taking Sharing away or unpairing removes the copies. |
| Q110 | Install on a PC: Kiboto OS and catalog systems over the network (PXE) | Network | Preview | Ready a UEFI PC with Secure Boot on, a UEFI PC with it off and a BIOS PC on the home network, start each from the network and confirm the menu starts its own disk after 30 seconds, then install Kiboto OS on one; confirm a PC that was not readied is never answered, the job ends after one start and after 30 minutes, and the firewall rules are unchanged once it is off. Catalog systems (N2): check the discs of Debian 13, Ubuntu Server 26.04, Fedora Server 45, Alpine and Arch, then start each on a UEFI PC with Secure Boot off (and Debian with it on) and on a BIOS PC, and confirm its installer reaches its first question; confirm a disc changed after its check is refused. |
| Q106 | Sign in to apps with Kiboto (Kiboto's own OpenID Connect provider) | Security | Preview | On each issuer kind (Tailscale HTTPS, home HTTPS, .local with Kiboto's certificate), sign in to a test app, refuse a kid outside sign-in hours, rotate the key and run the OpenID conformance basic plan. Install each App Center app that offers Sign in with Kiboto with the box ticked and sign in as an administrator, an adult, a kid and a guest; check an adult who sets their own e-mail to the app administrator's does not become them; reach the app at a new address; Turn off and check the app's own sign-in is back as before. Install Immich and Audiobookshelf with the box ticked, sign in from their phone apps, check a guest is refused by Immich and a kid is a guest in Audiobookshelf, and Turn off puts their own sign-in settings back. |
| Q107 | Several Kiboto boxes from one place: see and look after the household's other boxes | Network | Preview | On two test machines give one box Show its health there and Manage it from there, confirm a box without them sees nothing, pause it and confirm managing stops at once while the health view stays, and confirm a friend's box can never be given either. Open Boxes on the watching box (desktop and phone): the other box's drives by bay with verdicts and temperatures (a sleeping drive stays asleep), pools, apps, machines, an update waiting and its alerts; switch the other box off for 30 minutes and confirm one away message, the card greyed with the time, and one message when it is back; confirm a new alert there appears once in the bell here and is not sent again by mail or phone. |
| Q111 | A machine's screen with sound in the browser (SPICE) | Virtualization | Preview | Open Screen with sound for a Windows and a Linux machine in Chrome and Firefox: picture from the boot screen on, sound plays, the pointer lands where the mouse is, the screen follows the window with the guest tools in, Ctrl+Alt+Del works; opening it on a second computer closes the first; note the NAS's CPU at 1080p while a video plays. Without the guest agent, the window shows the Debian machine's spice-vdagent line (and the Windows machine's disc) after 10 seconds, and its Copy puts the line on the clipboard. |
| Q108 | Terminal sessions that keep running after their tab closes | Desktop | Preview | Start a long command in a kept host shell, close the browser, reopen it on a phone with the password, then restart Kiboto: on Kiboto OS (tmux installed) the host session is still running with its history and opens again with the password, while an app session shows Kiboto restarted; End it and check the kiboto-term service is gone; reboot with a host session kept and confirm it shows The NAS restarted. |
