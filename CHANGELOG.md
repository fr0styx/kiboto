# Kiboto - Release Changelog

Kiboto was called ZettNAS before 2.0; the sections for earlier releases keep that name.

## Unreleased

#### New

Cinema settings: "Scale on the graphics chip" (off unless turned on, under "Use the graphics chip") resizes films converted to a smaller size on the graphics chip instead of the processor, after the test clip passes resizing there; HDR films and anything the chip can't take stay on the processor.

Virtual Machines: Copy files out… in a running machine's ⋯ menu copies a file (on Linux a whole folder too) from inside the machine into a NAS folder you may write to, through its guest tools, as a task you can follow and cancel; a machine that is off or has no guest tools says what to do instead.

Cinema settings: "All audio tracks in one stream" (For me, Playback; off unless turned on) puts every sound track of a converted film into its one stream, so choosing another language in the player switches at once without restarting the picture; only the track you hear is converted, and films with one sound track play as before.

Photos: JPEG XL (.jxl) photos get thumbnails in Files and open in the picture viewer in every browser, upright and with their date; Kiboto's image and Kiboto OS now carry the libjxl decoder, and without it a JPEG XL file keeps its icon.

Virtual machines: new machines share NAS folders over virtiofs when the NAS can (faster than 9p, and Windows can use it too); machines made before keep 9p.

Virtual machines: a machine's Other ways in gives the virtiofs mount command for Linux, and for Windows the WinFsp and VirtIO-FS steps with a button that puts the guest tools disc in.

Files can show a folder tree in its sidebar: turn on Show folder tree in Files' Settings (For me, Look). It is off until turned on, opens one level at a time, marks the folder you are in, works with the arrow keys and Enter, takes drops like the places above it, never wakes a sleeping drive by itself, and is not shown on phones.

My account › Sync with your computer: each computer shows when it was last seen, Folders changes which of your folders it syncs, the add steps name what to install on Windows, Mac and Linux, and a mistyped computer ID is caught before anything changes.

Virtual machines: new Windows machines get Hyper-V speed settings, so Windows idles cooler and its timers run smoothly.

Virtual machines: Windows machines made before can turn the speed settings on with one click on their Overview.

Virtual machines: the Windows 11 setup can install Windows for you: virtio drivers, a local account, language and keyboard, then the guest tools (off by default).

Virtual Machines: the catalog of systems to download has 25 more, each pinned to the vendor's own address and published checksum: Ubuntu 26.04 Desktop and Server, Kubuntu, Xubuntu, Fedora Workstation, Fedora KDE, Fedora Silverblue, Linux Mint (Cinnamon and Xfce), Pop!_OS, Zorin OS Core, Manjaro, EndeavourOS, CachyOS, Omarchy, NixOS, Kali, openSUSE Leap, Arch Linux, Rocky Linux, AlmaLinux, FreeBSD, OpenBSD, OPNsense and Haiku.

Virtual Machines: Get one in Disc images has its own search, which also finds a system by its other names (pfsense finds OPNsense, mint finds Linux Mint), and chips for Desktop, Server, Network and firewall, Home automation and Other. When nothing matches it offers adding your own disc image from a file. The new machine's picker sorts its systems onto the same shelves.

A weekly check, which can also be started by hand, asks every address in the disc image catalog and reads every checksum file again, without downloading a disc, and fails when an entry needs pinning again.

Virtual machines: new machines give memory they don't use back to the NAS, where the ZFS cache can use it; older machines offer it in one click on their page, and machines with a PCI device passed through never get it.

Virtual machines: a graphics card can go to a machine with its sound part (HDMI audio) as one device (off by default).

Virtual machines: a graphics card can be the machine's screen (Primary GPU); the settings warn that the browser console then shows no picture.

Virtual machines: a card's vBIOS can be uploaded as a .rom file, or read from the card on Kiboto OS with an admin's password.

Virtual machines: New machine › Gaming PC makes Windows 11 with a graphics card and the Windows speed settings, with links to Sunshine and Moonlight.

Encrypted folders: open one with its recovery key when the password is forgotten, and change its password with the old password or the recovery key.

Virtual machines: Make this a template… in a stopped machine's ⋯ menu turns it, or a copy of it (the choice picked at first, which keeps the machine as it is), into a template that can't be started and is listed under Templates in Machines.

Virtual machines: New machine from this template… makes a linked clone or a full copy with its own name and network address; a Linux cloud image also gets a new cloud-init identity, and for Windows the template dialog asks to run sysprep first.

Virtual machines: a template that linked machines still use can't be deleted, and the refusal names them.

Shared folders: a new shared folder on a pool that is not ZFS can be encrypted, opened with its password or a recovery key shown once; off unless chosen.

Shared folders: an encrypted shared folder is locked and unlocked from its card, and says when it was locked by an update.

Shared folders: “Encrypt this folder” on a new shared folder made directly in a ZFS pool now uses ZFS's own encryption (AES-256-GCM) on a dataset of its own, so SMB, NFS and snapshots keep working. It opens with its password or its recovery key, shown once to print or save, never with an administrator's own password.

Shared folders: an encrypted folder on a ZFS pool can get a new recovery key from its card; the old key stops opening it. A new password or key rewrites no file, and a copy to another NAS goes on while it is locked, still encrypted, carrying the folder's key box.

Shared folders: while an encrypted folder on a ZFS pool is locked, SMB serves it to nobody, NFS leaves it out, and scheduled uploads, offsite backups and two-way syncs skip it and say why. It stays locked after a restart.

Virtual machines: light machines (LXC containers) on Kiboto OS, off until an administrator turns them on in Settings: made from the Linux Containers image server's signed list, always unprivileged, with a disk on a chosen pool, the same networks as machines, shared folders, processor and memory limits and start with the NAS.

Virtual machines: Companion can run light machines too, only when its compose file's commented-out LXC lines are turned on and its self-check at start passes; the Settings page says which check failed.

Virtual machines: light machines have their own tiles in the Machines window (with a Container badge), a form to make one and a switch in the Machines settings; New machine asks which kind only once an administrator turns them on.

Virtual machines: Fedora, Rocky Linux, AlmaLinux, Alpine, Arch Linux and openSUSE cloud images join Ubuntu and Debian in the catalog, each checked against its project's published checksum.

Virtual machines: a machine made from a cloud image can start as a ready-made Docker host, k3s server, k3s agent or dev box; no role stays the default.

Virtual machines: a machine can have up to four network adapters, each on its own network with an optional VLAN number and an adapter type (VirtIO, or Intel e1000 for older systems); machines made before keep their one adapter and address.

Virtual machines: a VLAN on Kiboto's own bridge gets a link and bridge of its own, so the NAS's own network is not changed; a VLAN the NAS itself uses is refused, and an adapter that cannot get its VLAN starts on the private network instead of untagged.

Virtual machines: New machine › Router and firewall makes an OPNsense machine from the catalog's checked download, or a pfSense CE machine from an installer you download from Netgate yourself, with a home side (LAN) and an internet side (WAN) on a bridge with an optional VLAN number or on a network card of its own.

Virtual machines: a router machine starts with the NAS at once and before every other machine, and the page says plainly that the home's internet goes down while the NAS restarts or is off.

VMs: while a long text is typed into a machine, its window shows how far it got, and Stop typing ends it after the key being pressed.

Encrypted shared folders: an administrator can change who may open one after it is made, but only by typing the folder's password or recovery key; someone taken off loses it at once, over SMB too.

Encrypted shared folders on pools that are not ZFS: each person on the list can add their own password for the folder, then change or remove it themselves.

Files: an encrypted shared folder shows a strip saying whether it is locked or open, with Unlock and Lock for its people.

Shared folders: an administrator can now encrypt a folder that already has files. Kiboto copies them into a new encrypted folder, checks the copy, and then shares it under the same name; the old folder is kept until you delete it.

Encrypting a shared folder by copying can be stopped and goes on later from where it was, and a copy that is not switched to can be kept as a shared folder of its own.

Encrypted shared folders: Open at start, off unless chosen, lets a folder unlock by itself when the server starts, sealed to the server's TPM 2.0 chip.

Remote access: an administrator can turn on this NAS's own remote access server (Headscale), off by default. It answers at the Dynamic DNS name on port 443 with a Let's Encrypt certificate of its own, runs its own relay with STUN on UDP 3478 for its own devices only, and lists Tailscale's public relays beside it. Its container is made only when it is turned on, from an image pinned in this release, with every capability dropped but binding port 443 and a read-only root; on Kiboto OS an admin's password allows it. The setup steps for the router and for devices come next.

Firewall: a Headscale entry (TCP 443 and UDP 3478) that counts only while the remote access server is on; turning the server off closes it first.

Feature list: Friends' Kiboto, where two households' boxes keep each other's backups and share folders, calendars and albums, is listed as a preview; its plan is ADR 0028.

Friends' Kiboto (preview, off by default): an administrator can turn on a switch that gives the box its own key and lets Kiboto boxes linked with it talk in sealed messages over the tailnet, on a port that answers only the tailnet; pairing friends' boxes comes next.

Remote access: a setup window for this NAS's own remote access server (Beta, off by default) walks through the Dynamic DNS name, the server and the router. It says which ports to forward and checks what it can from here: the server answers with a trusted certificate, its relay answers, the firewall lets the ports in, nothing else holds them, the internet address isn't shared by the provider (CGNAT) or behind a second router, and NAT loopback.

Remote access: a phone test for the router's ports. Open the page at home, turn Wi-Fi off and tap Run the test: the phone reaches the server and its relay over mobile data, and the result shows on the NAS once Wi-Fi is back. No outside service is asked.

Music server: players can rate songs, albums and artists, keep a play queue that carries over to another player, set bookmarks in long tracks, and list genres and songs by genre.

Music server: the calls older and newer players make are answered (your own account and picture, scan status, older list and search calls), and an administrator's player can start a scan.

Install on a PC (Kiboto OS): start a PC at home from the network and install Kiboto OS on it, with no USB stick. Off until an administrator turns it on and picks the home network port, with their password; administrators only. Turning it on installs Debian's dnsmasq-base and ipxe and downloads Debian's network installer (about 55 MB), kept only after it is checked with Debian's signing key.

Install on a PC: Kiboto never hands out addresses (the router keeps doing that). It answers only a PC an administrator readied by its network card address, with their password and a confirmation, once, for 30 minutes, on the home network only; the service ends after 2 hours whatever happens, and the firewall opens its ports only while it runs. Every menu starts the PC's own disk by itself after 30 seconds, and the installer asks which disk to use before writing. UEFI PCs start with Debian's signed starter (Secure Boot on or off), BIOS PCs with iPXE. Look for PCs lists PCs that ask to start from the network, answering none.

Sign in to apps with Kiboto (preview, off by default): an administrator can turn on Kiboto's own OpenID Connect sign-in, so apps that support it let people in with their Kiboto account after a "Continue as" page; who may sign in follows each app's sharing and sign-in hours, and only Kiboto administrators become administrators in apps.

Sign in to apps with Kiboto: administrators can add an app by hand, make it a new secret or disconnect it; My account lists the apps you signed in to, with "Sign out of this app", and lets you confirm your e-mail address with a code so apps may be told it.

Feature list: seeing and looking after several of the household's Kiboto boxes from one place is listed as planned, off by default; its plan is ADR 0030.

Several boxes (preview, off by default): a new switch, Manage several boxes, in Settings › Away from home, and for each of the household's other boxes already paired with a code: Show its health there, Manage it from there and Pause.

Several boxes: allowing another box to see or manage this one needs a SuperAdmin's password and a confirmation, alerts the administrators and is kept in the security record; taking it back or pausing works at once.

Screen with sound: a machine with SPICE on shows its screen and plays its sound in a browser window from its console, from the moment it starts, with the pointer landing where the mouse is and the screen following the window once the SPICE guest tools run. One viewer at a time; machines started before this need one restart.

Encrypted shared folders on ZFS pools: people on a folder's list can now add, change and remove a password of their own for it, as on other pools; taking someone off the list or deleting their account removes it too.

Friends' Kiboto (preview, off by default): a card on Away from home to turn it on, invite a friend's box on your tailnet by a one-time text or QR code, and compare check numbers on a call before the boxes are paired.

Friends' Kiboto: choose per friend's box what it may do here (more needs your password), renew the link, unpair, block a stolen box for good, or make a new box key that paired boxes are told of.

Terminal: sessions can keep running after their tab closes. Off until an administrator turns it on in the Terminal's settings with their password; then a closed tab says the session still runs, Sessions lists it with Open and End, reopening it elsewhere asks for the password, the same tab reconnects by itself for 2 minutes, and a session idle at its prompt in the background ends after 8 hours unless chosen (every session ends after 7 days).

Terminal: the Sessions list renames a kept session, shows what ended in the last day and why, and folds other administrators' sessions away with End only (it asks first); on a phone it is a sheet from the bottom. The empty Terminal offers sessions still running in the background, a kept tab has End session, a page reload reopens the same sessions, and a screen shows when other screens show the session too, making its text smaller to fit a wider screen that typed last. Turning the host shell off while host sessions run asks first.

Terminal on Kiboto OS: a kept host shell now runs on through a restart or an update of Kiboto and opens again with what it printed. It lives in a small tmux service of its own, as Kiboto's own user with the same protections; tmux comes with the install and with updates. App shells, and every shell on Companion, still end with a restart and say so.

Music server: converted songs are kept on the system disk (2 GB unless an administrator chooses less), so a repeat play, seeking and a player's offline download get them at once.

Music server: M4A for iPhone players, starting a conversion part-way into a song, and a length up front for players that ask for one.

Music server: each person picks their own format for converted songs in My account › Music, and may play at most four songs at once.

Your own remote access server (Beta): the NAS itself can now join the server's private network from the setup window's last step, or from "This NAS's own server" in Use from anywhere. It joins as a device of its own and reaches the server on this machine whatever the router does. A Tailscale sign-in it already has is kept: the window first lists what stops while the NAS is on its own server (Funnel share links, the family portal, apps from anywhere, share invites, ts.net HTTPS addresses), and one tap goes back to Tailscale. Off by default; nothing changes until an administrator switches.

SPICE guest tools hints: Screen with sound and the Desktop app dialog show the line that installs the SPICE agent for the machine's system (or the Windows guest tools disc), with Copy, for copy and paste and a screen that follows the window.

SPICE in Remote Viewer: a machine can get 2 or 4 slots for USB devices from the viewer's computer (only the ones picked) and up to 4 screens, off until someone who manages it turns them on, from its next start.

Install on a PC: Install another system puts a catalog system on a PC at home over the network: Debian 13, Ubuntu Server 24.04 and 26.04, Ubuntu Desktop 26.04, Fedora Server and Workstation 45, Alpine or Arch. Debian uses Debian's own checked network installer (Secure Boot may stay on); the others start from their disc in the ISO folder, with Secure Boot off on the PC. The window says how much memory each needs.

Install on a PC: a system's disc is given to a PC only after Check the disc passed: the distribution's own signature with its pinned key, and the checksum Kiboto's catalog pins. A disc changed after its check is not served until it is checked again. The other catalog systems install from a USB stick.

Friends' Kiboto (preview, off by default): share a calendar with a friend's box from Calendar's Settings, busy only (just the times) or full details, to look at or to change too.

Calendar: a calendar from a friend's box shows to the people an administrator picks, in the window and on phones; each gets the lower of both boxes' rights, kids only look, and changes are made on the sharing box with who made them.

Boxes (Preview, off by default): a window in Start that shows this box and each of the household's other Kiboto boxes that lets it see its health, on a desktop or a phone: a light in words, version, an update waiting, storage and alerts, and per box its pools, drives by bay with their verdict and temperature, apps, machines, updates and alerts, plus All alerts and All updates. Read-only: nothing is changed on another box. A box that has not answered for 30 minutes is told to the administrators once, and once when it is back; another box's new alerts appear in the bell. No serial numbers, file names, people or secrets leave a box.

Sign in to apps with Kiboto: when an administrator installs Grafana, Open WebUI, Mealie, Paperless-ngx, Nextcloud, Gitea or Forgejo from the App Center, the install offers Sign in with Kiboto, ticked. Kiboto then sets the app up to sign people in with their Kiboto account, with linking by e-mail or name off and only Kiboto administrators as the app's administrators; the app's own administrator sign-in stays.

Sign in to apps with Kiboto: an installed app that supports it has a Sign in with Kiboto section in its Who can open it sheet, for administrators. Turn on restarts the app with the settings added; Turn off restarts it with its settings exactly as they were and ends the sign-ins Kiboto gave it. Apps installed before are never changed by themselves.

Sign in to apps with Kiboto: an app's sign-in addresses follow the addresses Kiboto knows for it, worked out again when someone comes back at a new one, and an app on a .local address gets Kiboto's certificate authority, read only, to reach the sign-in.

Sign in to apps with Kiboto: Immich and Audiobookshelf installed from the App Center with Sign in with Kiboto ticked are set up through their own settings: Kiboto makes their administrator (shown after the install), turns on the Sign in with Kiboto button and keeps their own password sign-in.

Sign in to apps with Kiboto: Kiboto's administrators are administrators in Immich and Audiobookshelf; adults are ordinary users, kids are guests in Audiobookshelf, and guests are kept out of Immich. Turning it off puts the app's own sign-in settings back as they were.

Friends' Kiboto (Preview): a friend's box on another network can pair too, when one of the two owners runs Kiboto's own remote access server. The invite carries a single-use key for one tagged device that may reach only the friends' port, and the other box joins with a small tunnel of its own (the official Tailscale image, made only then, with no rights on the box). The card shows each friend's device or tunnel and can restart a tunnel. Off by default.

Your own remote access server (Beta): people can now add their phones, tablets and laptops. Add a device (My account for adults and administrators; People for a kid's) opens a 15-minute window with the server's address as a QR code, steps for Android, iPhone, Mac, Windows, Linux and Apple TV, and a one-time key, or takes the sign-in link an iPhone or Apple TV shows. Each person's devices reach what their role allows: administrators everything, adults the NAS's web page, apps and files plus their own devices, kids the web page and apps only, guests none. Devices stay signed in, show when they were last seen (marked after 90 days) and are removed in one tap; a person turned off is signed out everywhere at once. Off by default; nothing changes until an administrator turns the server on.

Kiboto's own music server: new, removed and renamed songs show up about a minute after they change in a Music folder, without waking sleeping drives. Every song is checked again each night, and Cinema settings › Music shows whether changes are watched or looked for every hour, and why.

Machines: New light machine looks like New machine, with system tiles, an Express setup, pool and network cards with free space, sliders for processor and memory, and shared folders you switch on one by one.

Machines: a light machine being made shows its steps on its tile: download and signature check, then unpacking.

Machines: a light machine that could not be made or did not start opens its details from its red line, with the reason in plain words, the technical text to copy, Try again and Delete.

Install on a PC: PCs whose wired network card needs firmware (many Realtek and Broadcom cards) can now install over the network; turning it on also downloads Debian's network card firmware (about 9 MB), checked with Debian's archive key.

Several boxes (preview, off by default): a person links their own account to their account on another box of the household once, confirming with their password on that box; kids, guests and helpers cannot be linked. Unlinking works from either box, and removing a person unlinks them on both.

Several boxes: the Boxes window starts, stops, restarts and updates apps on a linked box, starts, shuts down, restarts and turns off its machines, checks it for app updates and marks a drive's findings as seen, each done by that box with the linked account's own rights checked at every action (the lower of both boxes' rights) and never twice for one click. Stopping and updating apps and shutting down or turning off machines ask a confirmation first.

Several boxes: both boxes write every action to their security record; the managed box tells its administrators when a machine was turned off from another box or one box was refused three times in 10 minutes, and Away from home lists the people linked from each box and the last 20 actions they did.

Jobs: the main administrator's own scripts show like other scheduled work: each one on a schedule under Coming up with a link to Scheduled tasks, a run while it goes and how it ended under Finished, and a failed run under Needs you with why and See what it printed (one card per script: a newer run replaces it). Nobody else sees them.

Your own remote access server (Beta): each settings backup now carries a sealed copy of the server's devices, keys and certificate (taken while it pauses for a moment), and restoring the backup puts it back. When Kiboto brings a newer Headscale, Update in the server's setup checks it first, keeps the old one, and goes back by itself if the new one does not start, saying why. Off by default; nothing changes until an administrator turns the server on.

Kids' rules: a Hide explicit songs switch for each kid, off until an adult turns it on; explicit songs then leave that kid's music library, search and phone players on Kiboto's own music server.

Sign in to apps with Kiboto: an app connected to Pocket ID can move to Kiboto's own sign-in, one app at a time. Kiboto first shows what would change (who sets the app up, its addresses, who may sign in and whose confirmed e-mail apps are told), and Move back returns it to Pocket ID, whose client stays in place.

Several boxes: Open box. A linked person opens another box of the household from the Boxes window or the new box switcher in the top bar and is signed in there as their linked account without typing a password. The link works once, for a minute, and only on the home network or the tailnet; that box checks the link, the person and the account again when it is used.

Several boxes: a box opened from another one keeps the session for at most 8 hours and does not remember it, and asks its own password once before people, security, storage or network changes and before showing keys, terminals or machine screens. It counts as that box's second sign-in step only when one was done on the first box in the last 12 hours; otherwise the sign-in screen says so.

Several boxes: the top bar shows which box this is and the worst light of the other boxes while Manage several boxes is on; on a phone it is a button that opens a sheet with each box.

Photos: on a screen that shows HDR, iPhone photos in HEIC (the iPhone's usual format) now keep their HDR brightness in Photos' small pictures and viewer, as JPEG photos with a gain map already did. The photo itself is never changed.

Photos: a folder in Folders has a Map button that shows only the places of the photos in that folder and the folders below it.

Files: the picture viewer's info panel shows the people Photos found in the photo, with the same privacy rules as Photos.

Virtual Machines: an administrator can go back to the kept copy of a disk that Free N GB made smaller, while the machine is off; the smaller disk and what the machine wrote to it since are deleted after one confirm.

Apps: on Kiboto OS an administrator can now replace an app from an off-site backup (Restore this app, Replace); files keep their owners and today's data is kept inside the app's folder. Backups reached through rclone still come back as a copy.

Drive Health: damaged files on btrfs pools that the kernel names only by number are now listed too, with their names looked up for administrators so Put back an earlier version works for them.

Apps: with the Docker details on, each Compose stack in Installed has a heading with an arrow that folds its apps away, its name, how many apps it has and how many run (and how many need a look); the apps in no stack come last under Standalone, which folds the same way. The heading's box still selects the whole stack.

Apps: the cards are grouped under the same stack headings as the list, with the same arrow. What each person folds is kept in their browser, the filters and search work inside the groups (a group with nothing to show is left out), and the "···" menu has Fold all stacks / Unfold all stacks.

Sure, a personal finance app for accounts, budgets and net worth, is in the App Center; its database is ready before the app starts.

AI agents in the App Center: Hermes Agent, Langflow and LibreChat, each kept to its own app folder, with no control over the machine or its other apps.

Drive Health: the replacement guide's swap step says about how long from the swap until the pool has every copy again, worked out only from the pool's own last rebuild (ZFS) or last full check (ZFS or btrfs) of the past year; with neither it says no time.

Screen with sound: copy and paste text both ways with a machine that has the SPICE guest tools: Paste text or Ctrl+V (Cmd+V on a Mac) hands your text to the machine, and what it copies reaches your clipboard while the window has the focus, or with Copy to this computer; up to 256 KB at a time, never in the background, not for those who may only look.

Your own remote access server (Beta): once this NAS is on its own server, its card in Away from home lists the names devices have there and two switches for administrators, both off until an administrator turns one on. Your home network lets administrators' phones and laptops reach the other things at home (the printer, the router's page) through this NAS when away; your home internet lets them send all their traffic through it, for example on hotel Wi-Fi. Adults, kids and guests get neither, and turning a switch or the server off takes it away again.

Friends' Kiboto: give a friend's box space for its encrypted backups (size, pool, hours, speed, pause), and back this box up to a friend's box; a monthly tidy after a snapshot, warnings when space runs low or a backup is late, a first copy on a USB disk, and 30 days to fetch a backup after unpairing. Off until both owners turn it on.

Music: players that sign in with an API key (OpenSubsonic) can use a music key instead of a user name and password. Each person makes one per phone in My account › Music, beside the music phone passwords: it is shown once, kept only as a hash, listed with when it was last used and removable; a password change or Lost phone removes it too. Players that use a password sign in as before.

Music: administrators add any shared folder, or a folder inside one, to the music library in Settings › Apps › Music, and remove it again (its songs leave the library). The shared folders called Music stay in it as before, and each person still hears only what their folder rights open.

Music: each person can add the Music folder in their own folder to their music in My account › Music. It is off until they turn it on, and only they hear it: it is never in anyone else's search, lists, playlists, covers or streams, an administrator's included.

Several boxes: restart or shut down another box of the household from the Boxes window (Kiboto OS only). Shut down asks for that box's name to be typed first; the other box tells its administrators who restarted or shut it down, and the away message waits while it restarts.

Several boxes: Wake it. A box that is off or asleep is woken from the Boxes window with Wake-on-LAN when both boxes are on the same home network; the box told this one how to wake it while it was on.

Several boxes: Back up now, a pool's error check and a drive's short self-test on another box, and Kiboto's own update there. Update all boxes updates the household's other boxes one at a time, the next only after the one before is back on its new version and passed its checks, and stops at the first that does not, saying why.

Music: share a playlist with the household, in your player or with its switch in My account › Music. Each playlist stays private until its owner shares it. Everyone else then sees it in their player, read only, with only the songs their own folder rights let them hear (a kid with Hide explicit songs on, or someone else's own Music folder, leaves those songs out), and an administrator can stop sharing it in Settings › Apps › Music.

Music: Now playing in a phone player shows what your own phones and players are playing, each by its name. Nobody sees anyone else's listening, administrators included.

Several boxes: Pair a box. Two boxes of the household pair from the Boxes window on the home network or over Tailscale, with the same invite (text or QR code, works once for 24 hours) and check numbers that friends' boxes use. Each box asks its SuperAdmin's password, and a new pair may do nothing until its SuperAdmin ticks Show its health there or Manage it from there. Unpair this box is on Away from home.

Friends' Kiboto: a friend backup code, shown once to print or write down, brings this box's backups on friends' boxes back on a new box. When a box is lost, the friend makes a restore invite, the new box pairs with it and types the code, the old box is blocked, and the whole box or some folders come back (into a new folder by default, never over a file that is there).

Several boxes: a guide for owners (docs/BOXES.md) on pairing, what another box may and may never do, Pause and Unpair, and a test where two real Kiboto boxes pair, manage, pause and unpair each other.

Friends' Kiboto: share a shared folder live with a friend's box, to read or to read and change; their administrator picks who there may open it, deletes go to your Recycle Bin and your activity record says who did it. Off until you share a folder.

Machines: a Clipboard button in the console and in Screen with sound shows the text the machine copied, with Copy, and sends text you paste to the machine; the console now shares the clipboard both ways too.

Video player: picture subtitle files beside a film (a Blu-ray .sup, a DVD .idx with its .sub, also in a Subs folder) are listed in the subtitles menu with their language and drawn over the film in the browser, without converting it. They never start on their own.

Video player: while casting is on, Safari shows Send with AirPlay and Chrome shows Cast from this browser beside the Cast button when a device is near; the browser sends the film, and stopping there plays it here again from the same second.

Music: bring over what Navidrome kept, once or again, in Settings › Apps › Music. An administrator brings over each person's playlists, stars, play counts and ratings from the installed Navidrome app, for everyone whose user name is the same in both; Kiboto reads a copy and never changes Navidrome. The page says what came over and which songs it did not find, and running it again brings nothing over twice.

Music: online extras for your own players, off until you turn them on in Settings › Apps › Music. Players then show artist and album notes from MusicBrainz, a cover for albums without one from the Cover Art Archive, and song lyrics from LRCLIB. Only artist, album and song names are sent, no keys or accounts are needed, and kids never get them.

The drive replacement guide shows the front of this Kiboto with the drive to pull, warns which drive holds the only copy, and shows the next steps as cards.

Friends' Kiboto: keep a friend's shared folder in step in one of your shared folders. A dry run shows what it would do first; a file changed on both boxes is kept twice, the friend's copy named after its box, and a folder shared to read is copied one way. What it deletes or replaces here goes to the shared folder's Recycle Bin. Off until an administrator sets it up.

Widgets: each desktop widget has its own size in Settings › Desktop and Start, under Widgets (small, medium or large, offering only the sizes that widget draws well). It applies at once, goes with your account and is in place from the first frame of a refresh. Everyone keeps today's sizes until they pick.

Widgets: app widgets now sit in the same list as the built-in ones, so one can stand anywhere on the desktop, moved by dragging its row or by its up and down buttons. The desktop and the keyboard follow that order. Widgets that no order names go last, as before.

Friends' Kiboto (preview, off by default): share an album with a friend's box from its page in Photos (With a friend's box), to look at or to look and add; they see screen-size copies without places, camera details or people's names, never the originals.

Photos: albums from friends' boxes show under Albums to the people an administrator picks; with look and add, photos added there land in their own folder on the sharing box within a set room, and each box can take out only what it added, into the sharing box's Recycle Bin.

Machines: a light machine's settings are laid out like a full machine's, with sections for Overview, Size, Disks, Network, DNS, Shared folders, Start and stop, Options, Snapshots, Backups, Firewall, Notes and Advanced; on a phone a section picker shows one at a time. Double-click a light machine that is off, or press Enter on it, to open them.

Machines: light machines get many more settings: swap, CPU limit and weight, a size limit for their disk (on ZFS), extra disks, several network interfaces with VLAN tag, fixed addresses, MAC, MTU and rate limit, host name and name servers, start order and delays, protection against delete, time zone, text consoles, tags and notes.

Machines: a light machine's Advanced section offers FUSE, keyctl, NFS and SMB mounts, device nodes, devices (like a graphics card or a Zigbee stick) and Privileged, all off and each saying what it weakens. Privileged and devices ask an administrator's password and are recorded in Activity.

Machines: a light machine's terminal now opens in the Terminal app, as a tab of its own with the key bar, copy and paste, font and theme, History recording and, when keeping is on, a session that keeps running after the tab closes. The Terminal app lists running light machines under Light machines, for administrators.

Machines: a light machine's terminal asks your password once and remembers it in that browser for 15 minutes, 1 hour or until you sign out. An administrator can turn the asking off in Machines › Settings; that asks their password and is recorded in Activity. The host shell still asks every time.

Machines: Add a desktop installs Xfce, a screen server (TigerVNC) and Remote Desktop (xrdp) inside a running Debian or Ubuntu light machine, from its own package servers, for a user you name (never root), with its steps on the tile. Screen opens that desktop in the same viewer full machines use, through Kiboto; a light machine on the home network also shows its Remote Desktop address with Copy. Remove the desktop undoes it.

Header sign-in: an app with no sign-in of its own can let in only the people it is shared with and be told who they are. On its Who can open it sheet, with Only through Kiboto's sign-in on, an administrator turns on Tell the app who signed in; people pick their account on Kiboto's Continue as page, and the app gets their user name, name, confirmed e-mail and group in Remote-User and the like, never such a header sent by a visitor.

Light machines: Add a desktop, Remove the desktop and Screen ask the administrator's password, like the terminal (remembered, with the same off switch).

Light machines: a process limit (4096 by default, changeable under Size) for every machine, from its next start.

Light machines: Shared folders says who owns the files a machine makes there.

Terminal: split a tab into up to 4 panes with the new Split button or Ctrl+Shift+D (right) and Ctrl+Shift+E (down). Each pane is its own session and asks for a password like a new tab; drag the divider to resize, click a pane to use it, and Ctrl+Shift+arrow moves between panes. On a phone a split tab shows one pane at a time with a switcher. Nothing changes until you split a tab.

Sync: a running cloud sync shows a small speed graph with its current, average and peak speed. Recent runs have an Average column, a run's Details show its speed from start to end, and a pair's own history shows its speed over the last 24 hours.

Notes: lock one of your own notebooks with a passphrase; its notes stay encrypted and out of search and Kib.

Backup: Open without Kiboto shows how to get files back from a copy on any computer, with a recovery sheet to print.

Storage: a ZFS pool's card in Settings › Storage says how much space compression saves and the ratio (for example "Compression saves 120 GB (1.4×)"), and the pool's details list it too. A shared folder that is its own dataset says what it saves in its Compression dialog. A btrfs pool says its savings are not shown.

Monitor: Alert levels, for administrators. Set your own warning and critical levels for CPU temperature, each drive's temperature, CPU load, memory, pool fullness and fan speed, and for how many minutes a reading must stay past one. Each reading starts off with Kiboto's own levels; once on, it tells you once through Notifications and once more when it is back to normal. The levels show as dashed lines on the History charts.

Photos: Play on TV shows an album's, a shared album's or the selected photos as a slideshow on a TV that casting finds on the home network (Chromecast, AirPlay or DLNA). Choose the TV, how long each photo stays and Shuffle; videos are skipped. A bar in Photos shows which photo is on the TV, with Previous, Pause, Next and Stop, and comes back when Photos opens again. Only there while casting is on, and only photos the person may open are sent.

Photos: Stack bursts (Photo settings › Bursts and rules, off until turned on) shows a quick series of shots as one tile with a count. Open it to see each photo, pick the one to keep and Keep only this one moves the others to the Trash of their folder, where they can be restored.

Photos: rules for new photos (Photo settings › Bursts and rules). When a new photo is a screenshot, is in a folder, came from a person's phone or shows a person, add it to a shared album, mark it as a favourite or hide it from the Library. None until a person makes one; each rule shows how many photos it matched, acts on new photos only and never deletes a photo.

Photos: a new setting under For me, 'Keep my edits in a file beside each photo' (off by default). When on, the stars (0 to 5), colour label, title, caption, keywords, favourite, crop and turn you set in Photos are written to a .xmp file beside the photo in the standard fields other photo apps read, and edits those apps make there show in Photos after the next index pass. The photo itself is never rewritten.

Photos: the viewer's details show Title, Caption, Keywords, Stars and Colour label to edit. In a folder you can't change, your edits are kept in Kiboto for you only, and the details say so.

Contacts: 'Use a photo from Photos' in a contact's edit form lists the people from Photos you may see (kids' rules and hidden people apply); picking one of their faces makes a square photo of it the contact's photo, synced to phones like an uploaded one. An optional 'Link to this person in Photos' adds a Photos button to the contact that opens their photos.

Kib: a Paperwork view, off until a person turns it on in Kib's settings. It lists the bills and receipts, statements and contracts Kib found in the files that person may open, with the date, total and sender read from each, filters by kind, year and month, and adds up each month. Each document offers a folder to file it in (such as Paperwork › 2026 › Utilities) inside the folder it is in; it moves only when the person chooses Move there, and the folder can be changed first. Kids can look but not move; guests don't get it.

Settings › Updates: Keep Kiboto's start page in browsers, off until an administrator turns it on. Browsers then open Kiboto at once from the copy they keep and show a clear This Kiboto can't be reached page with Try again when it doesn't answer, instead of the browser's error. Only the start page and its files are kept, never answers or files; a new version takes over at the next load with the usual notice, and the copy goes at sign-out, when the switch is turned off, and in a browser opened with ?nosw.

Security: Apps & Hardware suggests what to do about each app's findings from the container scan, most serious first: how many a newer image fixes (Update asks first, as in App Center), which ones the scanner says the app is not affected by, and which have no fix yet and since when. Administrators can set a finding aside for 90 days with a reason, written in Activity. Nothing changes an app by itself.

Papers: From e-mail takes in the PDF and picture attachments of a mailbox's unread mail into your Inbox, with the mail's sender, subject and date. Add a mailbox with its IMAP server and an app password (Gmail and Outlook too: Kiboto doesn't open their sign-in pages), pick the folder to watch, how often to look (15 minutes unless you choose 5, 30 or 60) and the largest attachment to take. Afterwards Kiboto marks the mail read or moves it to a folder named Kiboto; it never deletes mail. Off until you add a mailbox; for adults only, up to 3 each. A mailbox that fails 5 times in a row pauses and tells you once.

Storage: a btrfs pool's details offer administrators Measure savings, to see how much space compression saves on it. It reads every file on the pool, so it asks first, can take a long time and wakes sleeping drives; it never runs by itself. While it runs it shows in Jobs with Cancel, and the result is kept with its date (for example "Measured 3 Dec: compression saves 40 GB (1.3×)") until you measure again.

Photos: with Stack bursts on, an iPhone's or a Pixel's burst stacks as one tile whatever the photos are called, led by the shot the Pixel chose; photos Kib read before join once they are read again.

Add a desktop shortcut describes every place in your language, and key names show as your keyboard prints them (Strg and Entf in German) in the desktop menu, Settings search and Files' keyboard shortcuts.

Editor: Edit together. Turn it on in File details and everyone with it on who may change the same text file edits one copy: you see the others' cursors and selections with their names, and what you type at the same moment is merged so nobody's changes are lost. The header shows who is here; Save writes the file once for everyone, and a change made on disk by someone else shows the reload notice to all of you. Off until each person turns it on; a tab with unsaved changes stays on its own until they are saved or reverted.

#### Fixed

Notes: the window's minimise, maximise and close buttons now have the same colours and hover symbols as every other app, instead of plain grey dots.

Two browser tabs no longer swap their windows after a refresh: refreshing an older tab whose window loads slowly kept making it the layout a new tab opens with. The tab you last used stays the source until you click or type in the refreshed one.

Virtual Machines: Type this text no longer drops keys on long text or leaves Shift held: each key press is waited out, and the modifier keys are always let go at the end.

Virtual Machines: pasting into the browser console keeps capital letters and symbols such as ( ) | " : ? (characters outside plain ASCII are sent as before).

Virtual Machines: a backup plan can no longer target a pool its machines can't be copied to (a btrfs pool for machines on ZFS, or the other way round). A plan saved that way before says why on its card and is no longer run to fail each night.

Virtual Machines: a backup plan that hasn't run yet shows no copies instead of an error.

Virtual Machines: a machine restored over its deleted original is its own dataset again and keeps its SPICE setting.

Virtual Machines: a ready-made raw disk (.img, such as OpenWrt's) is listed with the disk images, not with the installer discs; an .img that is an installer disc stays with the discs.

Shared folders: an encrypted shared folder's people list now also limits a share's own Samba valid users, read and write lists, so an administrator not on it never opens it over SMB.

Tests: the IP block list's read cache is cleared fully between tests, so a block written by another process is always read back.

Tests: a test that changes the admin's password puts it back when it ends, the language-split checks read each unchanged source file once instead of parsing the whole frontend again, and the SFTP front-door test no longer waits out its time on macOS.

Tests: the admin's password is put back before the next test starts, so a test that hands out its own accounts database no longer fails at its end.

VMs: a linked copy of a machine that changed since its last linked copy now has those changes; it gets a fresh shared disk made from the machine as it is now.

VMs: a linked copy of a machine in its own dataset or subvolume whose disk sits on a shared base now starts, and that base stays while the copy uses it.

VMs: machines with folders shared over virtiofs start on Kiboto OS again; if virtiofs cannot start, the folder is shared over 9p instead of the machine failing to start.

Tests: the Find Immich card test no longer fails on a busy machine.

Machines: a router made from the OPNsense disc starts, an adapter whose VLAN was refused says so, light machines can be created, and the Docker recipe works on Alpine.

Encrypted shared folders on pools that are not ZFS: a deleted account now leaves the folder's list, so a new account with the same name can't open it.

Light machines: they start on Kiboto OS again. Their range of account numbers is now written down for root too, which starts them.

Light machines: two made at the same time no longer get the same account numbers.

Light machines: Debian 13 ones get their network again, and Docker inside works when allowed. On Kiboto OS they now run under the AppArmor profile LXC makes for each one.

Light machines: one on a Btrfs pool that ran Docker can be deleted. The subvolumes Docker made inside it are deleted first.

Virtual Machines: at the NAS's start a router ("starts first") starts before light machines, and they wait until it is up.

Security: the HTTPS certificate files and the remote access server's data folder are readable by fewer accounts (tightened).

Apps, virtual machines and light machines are no longer offered encrypted shared folders or encrypted folders, and are refused one with a plain reason when it is picked, typed into a Compose file or already given (a machine with one does not start until it is taken off).

Kiboto OS: an encrypted shared folder on a btrfs or ext4 pool can be made again (it failed with a permission error), and a making that fails no longer blocks the next try with the same name.

A wrong password or recovery key for an encrypted folder is refused the same way as for an encrypted shared folder.

Kiboto OS: machines on the same bridge reach each other again, and a machine on the home bridge reaches the home network, on a NAS with Docker installed (Docker's forwarding policy dropped these frames). Kiboto keeps a few marked lines in Docker's DOCKER-USER chain for the bridges machines are on, for IPv4 and IPv6, and puts them back within a minute after Docker or a restart drops them.

Kiboto OS: light machines on the private network (lxcbr0) reach the internet again on a NAS with Docker installed; nothing outside can start a connection to them.

Machines: a network named like one of the links Kiboto makes for machines (a VLAN link or bridge, a machine's tap) is refused as a machine's or light machine's network.

Sign in to apps: when an app's sign-in request is wrong, the error goes back only to the app address that was already matched for it.

The router check for Kiboto's own Headscale server never accepts TLS older than 1.2, whatever the system allows.

Light machines: nothing on the home network, outside or in an app container can start a connection to a light machine any more, with Kiboto's firewall on or off. Light machines still reach out as before.

Install on a PC no longer offers light machines' own network as a home port.

Light machines without Docker inside: systemd's own /tmp, /run/lock and message-queue mounts start again (AppArmor allows the move they need).

Files: a locked encrypted shared folder says it is locked, with no Upload or New folder, instead of showing an empty folder.

Files: "Who can open" no longer lists someone taken off an encrypted folder's list, and follows a change of that list at once.

Encrypted folders: unlocking, changing who may open one and changing passwords each have their own limit, which counts only wrong passwords.

Changing share access through the API without If-Match changes only the shared folders named, not every folder's access.

Music server: a call it does not know gets the Subsonic "not implemented" answer that players expect, not an HTTP 404.

Machines: starting one whose extra network adapter went on the private network (its bridge or VLAN was missing) now says so.

Turning off the Headscale server on a box where it never ran no longer leaves an empty folder behind.

Terminal: the Sessions list shows plain words for any reason a session ended, even one it does not know yet.

Install on a PC: the network starter no longer stops right after it starts (it tried to write a lease file it does not need). If it ever stops at once, readying a PC now says so instead of showing the PC as ready.

Install on a PC: UEFI PCs started with Debian's GRUB now show the menu: GRUB reads the length of the menu and files again, and is asked with the port form it understands.

Install on a PC: the light machines' bridge (lxcbr0) is no longer offered as the home network port.

Light machines: making one failed with "Missing required tool: xz": the image and Kiboto OS now have xz-utils, which LXC needs to unpack a system, and the light-machine check in Settings also looks for tar and xz, so a missing tool is named there before anything is made.

Machines: the disc catalog's search forgives a small typing slip in a longer word, so "omachy" finds Omarchy and "ubunut" finds Ubuntu; numbers and short words still have to match exactly.

Light machines: two made at the same time on a ZFS pool that had none yet both get their disk. One of them was refused with "a folder of its own".

Shared folders: when an encrypted shared folder can't be made, the reason is shown (for example that gocryptfs is missing), not "Something went wrong on the server".

Friends' Kiboto: a friend's box is paired, asked and answered only while Friends' Kiboto is on. With only Manage several boxes on, it was still answered. Withdrawing an invite, blocking a box and giving a friend less still work while it is off.

Light machines in the Companion app start on their private network instead of failing with a read-only /proc/sys error.

Light machines start in the Companion app: their cgroups, proc and sysfs and network link work inside Kiboto's container, with a seccomp profile that allows pivot_root (kiboto-lxc-seccomp.json).

Companion: a light machine starts again after it was shut down, and several start side by side (each gets a control group of its own).

"Can't reach Kiboto": Retry shows it is checking and waits longer for a busy NAS, offers a reload when it still finds nothing, and after an update the page offers the reload as soon as Kiboto answers again.

Files: Keyboard shortcuts in Files' Settings opens a tidy panel with the keys in groups, each drawn as a key cap, showing the command and option keys on a Mac; Esc closes it.

Encrypted shared folders: when making one fails, the empty hidden folder it left beside the shared folder is now removed on Kiboto OS too.

Files: Show folder tree now puts the folders under each place of the sidebar, opens the way to the folder on screen and scrolls the sidebar to it; before, the tree sat at the bottom of the sidebar, out of sight. The folders a person opens are remembered and never wake a sleeping drive.

A settings backup could fail on Kiboto OS once your own remote access server had run, and carried its live database and keys: it now takes only the server's sealed copy.

Touch screens: tapping buttons and links shows the usual tap highlight again; only the video player keeps it off.

Sign in to apps with Kiboto follows OpenID Connect more closely, for the OpenID conformance suite: apps may send the sign-in request as a form, a nonce is optional, and asking for consent always shows the Continue page.

Helpers are no longer held at two-step sign-in set-up when a rule asks it of every role (a helper can't set it up), and get no Getting started list.

A helper's desktop, dock, Start and phone tabs no longer show Files, the Bin, Photos, Videos, the Editor, notes, papers, docs, calendars, contacts, Kib or other boxes, which the server refuses helpers.

Files Home: the Photos, Videos and Documents counts no longer stay hidden while a folder Kib reads is empty.

On phones and tablets, Away from home now shows its cards in one column instead of squeezing them into two.

My account › Music: the list of music phone passwords is drawn as rows again, with a gap under the format for converted songs.

Apps: an update cut off by a restart between making the new container and starting it left the app "Not started yet"; Kiboto now starts it when it comes back, if the app was running before. Starting or restarting a stack no longer starts its kept old versions.

Friends' Kiboto: after a restore "back where they were" left some folders out, the Jobs list could not be opened. The left-out folders now show in the job like any other left-out items.

Several boxes: the Manage several boxes card on Away from home shows its icon, the Boxes window marks the selected tab, and the link request page has styled text with Close and Link side by side.

Security hardening from code review.

Remote access server: a device sync on your own server keeps Friends' Kiboto access. A friend's box on another network no longer loses its way in at each 15-minute sync of people's devices; a friend that was removed stays removed.

Fans: an acoustic sweep stopped right after it started now stops at once, instead of running all its steps.

Video player: a subtitle file named like Film.en.srt reads "English · file" in the subtitles menu, not "English · en · file".

Sign-in page: on a busy machine, the focus no longer jumps to the name field while you type your password, so the rest of the password no longer lands there in plain sight.

Another box's page shows its health at once after watch is given there, instead of up to 30 seconds later.

Phones: the Editor's file tabs, the Terminal's buttons and its Other administrators fold, and the buttons, choices and folds in Security are now big enough to tap (44 px).

People: a person's page shows their data under its Their data heading, instead of a separate card titled Your data below an empty one.

Photos: the map is easy to read in the light theme, with light water, tinted land and white pins, labels and buttons. The chosen place stays on top of its neighbours, and the map's buttons are big enough to tap on a phone.

Terminal on Kiboto OS: a kept host shell now really runs on through a restart of Kiboto and opens again with what it printed; before, the restart ended it. A shell that exits is still cleaned up.

Music server: phone players that sign in with a token (most of them, such as DSub, Symfonium and Substreamer) now accept the music password typed as Kiboto shows it, with its dashes.

Navidrome from the App Center now gets the Music shared folder when an old, empty "music" folder is also there.

Music server online extras: an album's cover no longer asks MusicBrainz the same question again seconds later, Kiboto waits as long as MusicBrainz asks when it is busy, and the system log no longer holds the artist, album and song names that were looked up.

Music server: asking for the cover of an album that has none now answers "not found" (404), so players show their own placeholder.

Desktop refresh with Settings open: on a busy machine the page no longer opens a second time half drawn and then jumps into place.

Desktop: the AI chips widget no longer counts as moving on a refresh when a chip's state word changes (Standby to Compute).

Friends' Kiboto: giving a friend backup space on Kiboto OS no longer fails with "The backup space's password could not be written". The space's password file is now kept in a folder of Kiboto's own data and given to the backup server read only, on Kiboto OS and on the app alike; a space made by an earlier version is set up again the same way.

Friends' Kiboto: Delete now on a friend's backup really deletes it, also when its backup server never started, and says so when it could not.

Friends' Kiboto: a file changed on the sharing box reads at once in the friend's shared folder, instead of waiting about 40 seconds and failing with an input/output error; the friend's box sees the new size within 5 seconds. Folder listings of a shared folder no longer fail on the way through.

Boxes: pairing two boxes that are already friends' boxes as boxes of one household now says so and leaves the invite unused.

Machines console: at a big browser zoom the machine's screen now gets the room under the toolbar (the row of special keys shows on touch screens only), and the Clipboard panel stays inside the window, so Full screen is pressed where it is shown.

Machines: text sent to a machine from the console's Clipboard panel or Paste text now arrives exactly as typed, without an invisible character at its end.

Machines: the console's Clipboard panel now says when a machine's clipboard channel is off, instead of asking to install guest tools that are already in.

Machines: Screen with sound now scrolls to every edge of a machine's screen that is bigger than its window, before the guest tools are in; before, its bottom and right were cut off.

Machines: a machine on the private network no longer offers an SSH command, a remote desktop file or an address to copy that can't work from the home network; Other ways in says so and how to change it.

Kiboto OS: the service that answers this Kiboto's name on the home network no longer starts again each time one of Kiboto's own internal networks comes or goes, and no longer answers on them.

Widgets: the network and host widget descriptions in Settings say "this Kiboto" instead of "this NAS".

Widgets: an app widget whose page follows Kiboto's light or dark is drawn on the card's glass in both, and loads again in the new look when the desktop turns light or dark (it kept the first look and showed as an opaque box).

Widgets: the network dial no longer shows an empty dash chip when the port speed is unknown.

Machines: closing a light machine's terminal now ends its shell inside the machine and waits for it, so no dead shell is left behind; such a shell kept the machine from stopping and held back Kiboto's update. Stopping a light machine ends its open terminals first.

Sign in to apps with Kiboto: when an app asks for a fresh sign-in (prompt=login or a short max_age), signing in again now carries on to the app instead of asking once more after every sign-in.

Terminal: on a phone, each session still running in the background keeps its Open button at the right of its row; a long name ends in an ellipsis, and the empty screen no longer draws a second frame inside the first.

Friends' Kiboto: a friend's box on another network now connects through its tunnel on Kiboto OS too; the tunnel's sign-in key is kept in a folder of its own that only Kiboto writes, and removed once the tunnel is up.

Updates: when running light machines hold back an update of the Kiboto container, Settings › Updates names them and offers Stop them and update, and a notification says so once for each such version instead of only a log line.

Security hardening from code review: light machines.

Light machines: Add a desktop works on a machine stored on an ext4 pool, and says in plain words what stopped an install inside the machine.

Notes: locking a notebook leaves no word of its notes readable in the notes database file, search index included.

Notes: your only notebook under Mine can be locked; an empty one comes with the lock for new notes, and none is left that can't be deleted.

Kib's Paperwork: a bank statement shows as a statement with its closing balance, and each document's sender is its own, not the index's folder line.

Kib's Paperwork: a document moved with Move there (or in Files) shows at its new place at once.

Kept start page: turning Keep Kiboto's start page off reaches every browser at its next visit.

Storage: a btrfs pool on drives of different sizes shows the free space and size it really holds, and the new-pool sheet's space for drives of different sizes no longer says more than fits.

Sign in with Kiboto: Grafana lets in a person with no e-mail address (it is told a placeholder, as the other apps that need one are).

Header sign-in: signing out of Kiboto also signs that browser out of the apps it opened through Continue as; your other devices stay signed in.

Removing an app removes its Sign in with Kiboto client and gives its own web name back, and a client left by an app removed before can be removed with Disconnect.

#### Changed

Photos: new installs read JPEG XL photos by default; existing installs keep their setting.

Virtual Machines: the search at the top of Disc images now finds files on the NAS only; the downloads have their own search under Get one.

Virtual Machines: a new machine from a catalog system that needs UEFI (Pop!_OS, Omarchy) starts with UEFI, and Haiku with a SATA disk.

Virtual Machines: the guest tools line for Arch Linux and the systems built on it (Manjaro, EndeavourOS, CachyOS, Omarchy) uses pacman; the catalog says which package manager each system has.

Virtual machines: the Memory bar counts what machines that give memory back really hold, and says how much they gave back.

Shared folders: every unlock, lock, password change and new recovery key of an encrypted shared folder goes into the security log, with its outcome.

VMs: "Type this text" types about twice as fast (2,000 characters in about 45 seconds) and no longer drops keys in long text with many capital letters.

VMs: the linked copy hint no longer promises the copy is ready at once, since a machine changed since its last linked copy first gets a fresh shared disk.

VMs: copying files out of a running machine is much faster.

Cinema: "Scale on the graphics chip" is hidden for now: on real hardware it could not turn on and was slower than the processor; a faster path that keeps films on the chip is being tried.

Away from home: what reaches the NAS from outside names the remote access server while it runs.

Music server: albums are grouped by their MusicBrainz id, else by folder, so the discs of one album in CD1/CD2 folders are one album, two albums of the same name in two folders stay two, and a folder of one album by several artists without an album artist is a Various Artists compilation.

Music server: a song moved or renamed keeps its stars, play counts and playlist places, music folders keep their numbers in players, and the stars of a compilation that was split per artist move to the one album it becomes.

Music server: players get the newer OpenSubsonic details from the tags: several artists and genres, sort names, MusicBrainz ids, ReplayGain, release types, disc titles, composers and explicit marks. With the server on, the first scan after the update reads every song's tags again once.

Music server: the household's library is held once in memory instead of once per person, and each person's share of it is worked out per folder, so a 50,000-song library answers lists and searches in milliseconds and a song or cover starts without waiting for it.

Music server: search finds songs by the start of their words with accents left out ("bjork" finds Björk).

Music server: an album has one cover for all its songs (a folder's only picture counts too), so players fetch one per album instead of one per song; covers are kept per size, capped at 500 MB, and dropped when the server is turned off.

Kiboto boxes already paired with a code move onto sealed messages by themselves when both have Friends' Kiboto on, and work exactly as before otherwise.

Music server: podcasts, shares, videos, the jukebox, chat and account changes answer empty or "Manage this in Kiboto" instead of an unknown-call error, so players don't break on them.

Paired Kiboto boxes: a pair gets no new rights from the update, and a friend's box can never see or manage this one.

A machine's desktop app (SPICE) now works in the Companion's standard setup too: Remote Viewer reaches the machine through Kiboto's own web port, encrypted with Kiboto's own certificate, and machines no longer open a SPICE port of their own (from their next start).

Music server: a conversion takes seconds instead of the whole song, half the cores convert at once, and a player that finds them all busy waits a few seconds instead of getting the large original.

Files: the sidebar is in sections (Shared folders, Views, Drives, Cloud and, for administrators, System), each folded by its heading and remembered per person. Drives show one bar and the free space once; App data, System files, Disc images and Machine disks sit under System, folded at first; a cloud account is added with the + beside Cloud.

Scheduled scripts: the page is now called Scheduled tasks (Settings › System), and Spotlight and Find a setting also find it as scripts, user scripts, cron, task scheduler or automation. There is no longer a switch for all scripts: nothing runs until a script is saved, and saving a new script or changing its text, schedule or folder limit asks for the main administrator's password again (an API token cannot skip it). Each script has its own pause switch, which needs no password. Scripts saved while the old switch was off stay paused after the update until the password is given for each one; scripts that ran before keep running. A script opens in a sheet with how it stands, Run now, Edit, Delete and its last runs. PUT /api/scripts/enabled is gone (410).

Music: the music server's settings moved from Cinema settings to Settings › Apps › Music, with a new Connect a phone card that shows the address, your user name and a QR code to scan (over https:// only).

Calendar: Kiboto's own event reminders are now off until each person turns them on; anyone who already chose keeps their choice.

Kids' rules (Settings › People) has the new settings look: a row per kid or guest with their sign-in hours, devices, the Hide explicit songs switch and buttons, and Kib's Ask Kib and AI search switches for kids and guests.

Apps and Start: every Docker app shows its own icon where one can be found: the catalog's logo for its image, the icon its label names, else a catalog logo whose name matches its image ("ghcr.io/immich-app/immich-server" is Immich) or its container's name. A stack's database, cache or worker (immich_postgres, immich_redis, paperless-db-1) wears the icon of the stack's main app instead of a letter. Only logos the catalog or an app's own label names are fetched, once, by Kiboto, so the browser still asks no other site.

Contacts: New contact is the one main button on a computer. On a phone an open contact shows Edit, Call, Email and More (favourite, export, copy, move, delete), the favourite as a tag, copy buttons as icons, and birthdays as a day and month instead of --12-28. Long group names in the sidebar wrap instead of being cut off.

Notes: the toolbar is two tidy rows on a computer, with Template and Mirror under More, and sidebar labels say Import, Export all, All notes and Recently deleted in full. Card snippets show plain words instead of table pipes and Markdown marks. On a phone a note opens to read first, so checklists can be ticked straight away (a new note still opens to write).

Papers: Accept & file is the one main button and the side panel stays readable: Kiboto is sure / fairly sure / not sure, Will be filed in Papers › 2026 › Insurance, Details Kiboto read, Expires or renews, Who sees it. Amounts show with their currency sign, the Inbox list drops its Status column, and a single paper that expires soon is named in the banner. The category chips show a scroll arrow on a computer too.

Papers on a phone: compact rows with category, date and expiry under the title and the amount on the right, and the year, tag and sender filters folded under one Filters button.

Sync speaks plainly: folders as Sam › Documents and Backblaze B2 › family-photos instead of system paths, Both ways / Copy to the cloud / Copy to Kiboto, Keep both / Keep Kiboto's copy / Keep OneDrive's copy, and cloud accounts by their service and owner. Recent runs show Pair, Result, Changes (3 up · 1 down), Moved and When (Today 23:06). Preview, History and Edit sit under a pair's ··· button, and each view has one main button.

Sync on a phone: Sync all and Pause all at the top with Speed limit and Refresh under ···, and each conflict has a short sentence with Keep both, Compare and the two copies two by two.

Docs: files are named without their file endings (Garden project) and folders in words (Sam › Documents) with Today, Yesterday or a short date, and each tile says Document, Spreadsheet or Presentation. The editor has one Heading list instead of H1 H2 H3, Save as web page instead of Export HTML, and the sidebar card says what the built-in editor and an office app do. On a phone the Docs header has a folder button and New.

Apps: the old version Kiboto keeps after an update ("immich_server.backup.…") is no longer listed as an app of its own in Installed, Start or Start's search. It is one line under its app, "Old version kept until <date>", with Go back and Remove (Remove asks first). A kept copy whose app was removed still has a row of its own that says so, so it can be removed.

Start: a Compose stack shows its web apps, each one entry (sonarr, radarr and prowlarr in one stack are three; Immich is one, its server); its database, cache and worker are no longer listed. Docker apps in Start, its search and on the phone are named as the catalog names them ("Immich", "Home Assistant") with the same logo as in Apps, instead of their container's name; other apps use their own name in title case. Pins and hidden apps stay as they were. A person given a stack or any part of it sees all its web apps, and a stack taken out of Start takes all its entries out.

Settings: My account, Keys for apps and scripts and Updates open with the same head as Look, and Updates is one card with the daily check as a switch. On a phone each page's name shows once, at the top, and Look's themes show their whole names.

Sign in to apps with Kiboto: the settings are rows with switches, the signing keys and the apps are tidy lists with their buttons at the end, and Add an app by hand and the values to copy sit in boxes of their own. On a phone an app's buttons no longer overlap.

My account: signed-in browsers are a list of rows instead of a table, the section buttons no longer let headings show above them while you scroll, and TV or Music without its app says how to get it instead of showing a greyed-out switch.

Scheduled tasks: a script opens in a sheet beside the list, with Delete, Edit and Run now at its foot.

Questions that ask you to confirm something no longer show a chat bubble or bin before their title, and the household wallpaper's name shows in full.

Terminal: the settings are rows with switches (Host shell, Keep sessions running, Confirm multi-line paste, Copy on select) instead of On/Off buttons, in two columns on a computer. On a computer the open tabs show again above the toolbar, which wraps instead of cutting off Settings, and the phone-only Targets and Back buttons are gone.

Terminal: the empty screen has one main button, and under an open Settings or Sessions panel it is one short row. On a phone the touch keys no longer cover it, the Sessions sheet is solid, and each session's Open, Rename and End sit in one row of equal buttons.

Editor on a phone: Find and Save stay in the top row (Open, Wrap and Inspector are under ···), file tabs keep their whole names, and the status bar is one line: saved state, file type, cursor position and size.

Monitor speaks plainly: Read cache instead of ZFS ARC, Live drive activity with Operations/s, Waiting and Busy, Measure now, Network connections with Network port, Cable and Not plugged in, and Shared folders open on computers. Sizes are in GB and MB throughout, column headings are in sentence case, each view has one Refresh (the one at the top), and the socket counts fold away under For experts.

Security: Run check is a plain button so the page has one main button, each finding shows its level as a tag beside its name, and checks are named in the same words as in Settings (Two-step sign-in for administrators). The banner's Why gives the reason only, and Scheduled checks no longer looks like an empty card.

Security, Monitor, Terminal and Editor on a phone: rows of tabs and touch keys that scroll sideways fade at the edge instead of showing a round arrow over a tab's name or a key.

Kib: the empty chat shows the Kib you picked in Settings › Look › Kib, in the same style and seasonal outfit as the one by the dock, and changes with it. The question box shows one focus ring, and Kib's notes say Kiboto instead of this NAS.

Drive Health: in the damaged files list each file's name, folder and details stand above its buttons instead of squeezed beside them, a file already put back says where it went with a tick and no longer offers Put back again, and Show the ones marked as handled sits beside Close.

Drive Health on a phone: a drive's page shows one Back arrow and the drive's name on its own line, with Light up and More on the line under it.

Photos: the Look-alikes title is the same size as the other Photos page titles, with the totals beside it.

Notifications: while their settings are open the dock shows one bell, marked as open, instead of two. Notifications on this device has a phone icon, the same size as the other labels, and its button sits under the words. On a phone the table of what reaches you where keeps the app names readable and each tick is easy to tap.

Machines: the Disc images button is as tall as the buttons beside it, the search box shows one focus ring, and a new machine's steps are a round mark per step with a tick for the ones done and a line between them. The details step has room between its parts: a router's two sides and a Gaming PC's graphics cards are cards, and each step of a Windows or pfSense guide is a numbered row with its button at the end. Choosing a new machine's kind shows its title and a close button, as the board does.

Machines: Other ways in has a full-size header with the machine's picture and name, and on a phone each light machine shows its Start or Shut down button as a full-width button under its name, and Disc images has one Back (the phone's own).

Install on a PC: the Name and MAC address fields look like Kiboto's other fields, the MAC address in a fixed-width font, and a PC's status line is the size of the text around it.

Files says Trash everywhere: Move to Trash, Search Trash, Empty Trash and Trash is empty, also in Free up space and Photos.

Files: in a narrower window the search box keeps room for its word; a locked encrypted folder shows a lock, its name and that its files stay encrypted until it is unlocked, and the status bar says nothing shows while it is locked; its strip has a line lock with Unlock and My password at its end.

Files on a phone: the page bar shows the folder's name without a dash, a folder's header is two tidy rows (menu, search and details, then where the folder is with its menu), and Pinned says to pin a folder with its ··· button instead of a right-click.

Calendar opens inside the screen, the event editor and the file picker in it are solid, and the line above an event's name is in plain sentence case.

History on a phone: Household's search takes its own row, Download is a round button, and the filter row fades at its edge instead of an arrow covering the Who choice.

Apps on a phone: the bar at the top shows Discover, Installed, Updates and Settings side by side, and the category chips start at their first one with no arrow over it.

Apps, Installed: the household list shows each app by its name in words ("AdGuard Home", "Home Assistant"), as Start does; with the Docker details on, the names Docker knows stay.

Apps, Installed on a phone: the title has Update all and the menu beside it, an app that stopped by itself has outlined Why? and Start again under its words, the filters and folders are round chips, the search has its sign inside, and each card shows a dot with its state. The cards' tick boxes come with Choose apps in the menu.

Installing an app: Before you install and What is happening are plain lines, Sign in with Kiboto is a row like the shared folders, and the expert part is called For experts. An app whose start Kiboto could not confirm is shown in an amber box that says what to do, with the health check's answer beside a dot, and Open the app as a link under it.

My Apps: every button is outlined, the state has a coloured dot, an app that is not running no longer offers Open (it says who can start it), and requests are rows with the app's name and the answer.

Cameras: a camera icon; the chosen tab is outlined and the others are plain words, the filters are round chips, and on a phone every tab, chip and tick row is easy to tap.

App Network: networks no longer use the colours of a state, an unused one is grey and says Not used, each network says how many apps it has, ports show as :8080 and a stopped app says so. On a phone the map is a list of the networks with their apps and addresses, with Back at the top.

Start: a light machine's chip says Light machine, the Machines app's word (Box is another Kiboto).

Home on a phone: the four readings are two rows of two with each value whole, storage reads 113 GB of 215 GB with spaces as elsewhere, and in a box with both kinds of rows a row that needs a look says Check, as a problem says Problem. A row of a kind the page has no sentence for shows the server's own sentence when it sends one.

Shared folders: each card shows How to connect and Open in Files, with Activity, Where the space goes, Compress, Size limit and Delete under More. Its sharing is said in words, such as Shared with Windows and Mac (SMB), not only by colour, and a locked encrypted folder sits in a calm box with Unlock, Change password and Who may open it spaced apart.

New shared folder uses plainer words (Folder name, Who can open it, Where it lives, Size limit in GB, Make the folder), and its encryption note marks in warning colour that losing both password and recovery key loses the files.

Encrypting a folder: the password step shows both fields side by side with the warning that the old folder and older snapshots and backups keep the files unencrypted, and Close puts the check away.

The Kiboto badge on Shared folders shows only when another system manages the folders.

Backup: Are your files safe? opens with the status, its folders are rows with a coloured dot and Leave out at the end, the count of folders without a copy elsewhere sits under the page's name, and What protects your data is a list of rows with dates such as Yesterday, 21:30. Every Backup page says outside this Kiboto. The Backup pages no longer repeat the same line under each title, and Earlier versions has one form with labels above its fields and a single main button.

Backup of computers says plainly that UrBackup is not installed yet, without the Docker error; Copies elsewhere puts the bucket lock under Lock each copy in the bucket (for experts) and shows the USB disk choices as switches in their own card.

Home network: the three services are cards with switches under Found at home, the address card no longer shows a question mark when the address is unknown, and TVs and consoles at home (DLNA) shows its folders only while it is on.

Boxes on a phone: the tabs fill the row, Pair a box and Close stay at the bottom, and a box's storage bar turns to the warning colour only when it is nearly full.

Away from home: Manage several boxes has a switch like the other settings, and the tailnet devices card shows its icon again.

Away from home: each thing reachable from outside is one short row with an icon, a status line with a dot and one control. Share links, HTTPS at home, the family portal and the http-to-https redirect are switches; Apps from anywhere, Family from anywhere and built-in HTTPS keep their details behind Add an app…, Invite… and Change….

Your own remote access server's setup window: one main button at a time, the checks as a tidy list, the phone test with its code beside the steps and its result in the warning colour when the relay didn't answer, and "Do this from home" as a warning. On a phone the window fills the screen with its buttons always in view.

People › Devices away from home: each device is a row with an icon, its name and address, Online now in green and Remove at the right. Add a device has a label over each field, the code beside the address and the key beside its copy button.

The phone test page uses the app's own type and a filled Run the test button.

Kiboto calls itself Kiboto: about 500 sentences that still said "the NAS" or "this NAS" now say "this Kiboto" in all five languages, including the Sync sheets (Folder on this Kiboto, Copy to Kiboto, Keep Kiboto's copy), the Kib web search switch, power and UPS messages, virtual machines, Photos and Videos. NAS stays where it names a kind of device, such as NAS drives.

Widgets: the built-in widgets' names (in the move buttons and the size pickers) come in every language Kiboto speaks, and an app widget's title follows your language when its catalog entry gives it in that language (an optional "titles" field beside "title").

CI: a push to main no longer runs again the tests its pull request already passed; it builds, checks and publishes the image. The Python unit tests run once, on Debian 13's Python (the one Kiboto OS runs), with coverage. The Kiboto OS install, update and Secure Boot checks run on main only when a push changes the installer, the host door, updates or the boot code, every night on the newest main build, and before every release.

Machines: the Memory card's line under the legend says "Full machines hold … · Light machines use …" at the legend's size, and leaves out a part that is zero.

Machines: a light machine's desktop screen now takes only Kiboto's own Screen connection; other devices on the home network can no longer reach it. Remote Desktop stays reachable at home as before. Desktops added earlier switch over by themselves at Kiboto's or the machine's next start, which restarts their desktop session once.

Machines: a click or double-click anywhere on a light machine's tile opens its settings, running or off, and the pointer shows a hand over it, the same as a virtual machine's tile. The terminal opens from its own button.

Updates: the Beta channel is now Preview. Once a day it offers the newest change that passed every check, including the Kiboto OS install, update and Secure Boot tests; Settings shows the change's date and links to what changed since your version. A server set to Beta follows Preview from now on. Stable and Edge stay as they were.

Updates: Kiboto OS installs only released versions, so its Updates page offers Stable only and says why; a Kiboto OS server set to Beta follows Stable.

Sign in to apps with Kiboto: the OpenID Foundation conformance suite's Basic and Config OP plans were run against Kiboto's provider with no failures; the results and an updated recipe for running it are in docs/SSO.md.

Away from home: Friends' Kiboto looks like the rows above it, with an icon, a Preview tag, this box's key and an on/off switch; a friend's box shows its name, key and state on one line, its three choices as small checkboxes, and the card has one filled button at a time.

Every hardware test run now checks video conversion on the graphics chip: the 5-second test clip, as H.264 and as HEVC, goes through the image built for that commit on a real Intel chip, and a codec that fails turns the run red.

#### Changes

Sync with your computer is for adults only on the server too (kids and guests are refused), Stop syncing asks first, and in My account the section appears only once Syncthing is set up; until then administrators see one line to set it up in App Center.

Encrypted folders: while one is open, only the people on its list can browse it in Files and on the WebDAV page, administrators too.

Encrypted folders are never read by Photos, Videos, music, search, look-alike finding or Kib, open or locked.

Cinema: Use the graphics chip (Video settings, off by default) now keeps a film on an Intel graphics chip from decoding to encoding: an H.264 or HEVC film (8 or 10 bit) is decoded, made smaller and converted there, an HDR10 film tone mapped there too, so converting takes a fraction of the processor it took. Other films are decoded on the processor and still converted on the chip.

Cinema: turning Use the graphics chip on (or Test again) runs one 5-second test clip through the chip, decoded, made smaller and converted there with its brightness checked, and turns it on only for the codecs that passed. A setting an older version turned on is tested again before the next conversion uses the chip.

Cinema: a film the graphics chip refuses before anything is written starts again on the processor; an error part-way turns Use the graphics chip off and says why.

Cinema: the hidden Scale on the graphics chip setting; Use the graphics chip resizes films on the chip now. PUT /api/videos/gpu/scale answers 410.

The amd64 image builds FFmpeg 9.1 with VA-API and PyAV 19.0.2 from their source (packaging/pyav), in place of the av wheel's own FFmpeg, which has no VA-API. Its licence (GPL version 3 or later, as libx264 and libx265 make it) and the libraries in it are listed in the image's third-party licences.

#### Fixes

Virtual machines: a machine's ⋯ menu shows all its items instead of being cut off by the card.

Virtual machines: the ⋯ menus of a machine's page, the backups list and disc images open inside the screen in a small window.

Photos: an album's ⋯ menu opens above the album when it would run past the window, and the arrow keys move in it.

Encrypted shared folders: a folder chosen outside the storage folders is refused before Kiboto looks at it, so the new-folder check no longer tells whether some other folder exists or is empty.

Virtual Machines: a graphics card's vBIOS file kept in a machine's folder is readable by Kiboto and the machine only, no longer by every account on the NAS.

#### Security

Encrypted folders' key files are hidden over Windows sharing and can no longer be deleted or renamed there or in Files.

WebDAV and SFTP servers, remote copies and syncs never show an encrypted shared folder's files.

Light machines' settings are written by root only from a fixed list of keys, and every name, folder and choice is checked first, so no typed value can add a setting.

The root service makes a machine's extra adapters through a new, strictly checked operation (adapter 0 to 3, VLAN 1 to 4094, only Kiboto's own bridges); the old one stays as it was for older versions.

Messages between linked boxes are accepted only once, even after a restart, and their keys change every day; this box's key is never in a settings backup.

Apps signed in with Kiboto get an e-mail address only when an administrator entered it or the person confirmed it, and signing out everywhere or turning an account off also signs it out of these apps.

## v2.1.5 (2026-12-18)
### App Center, Calendar and Files

Every app now follows one design, App Center, Calendar and Files changed most, and a browser refresh
brings the desktop back exactly as it was.

#### Before you upgrade

- Kib deletes unpinned chats not used for 90 days within the hour after the update; pin a chat to
  keep it.
- Changing an account password removes that person's calendar phone passwords.
- App Center: only administrators add catalog sources; Terminal and Compose need the right to manage
  apps.
- Videos uses the graphics chip only after its test clip passes (Video settings).

#### New

- App Center: a sidebar, a page per app with Logs, Terminal and Compose tabs, Settings, and apps
  from a link or Compose file checked before they run.
- Calendar: phones sync over CalDAV, with invitations, reminders and file attachments.
- Files: Shared by me, Bring photos home, a Home page and one sharing sheet.
- Photos: look-alikes, smart albums, RAW photos, a sharper map and moving thumbnails.
- Videos: Skip intro, the graphics chip, HDR on any screen, and Jellyfin on the TV.
- Drive health: a drawing of the NAS's front with each drive in its bay, and Compare all drives.
- Virtual machines: start warnings, why a machine stopped, CPU layout, guest tools, and a home widget.
- Kiboto OS: media pools for drives of any size (SnapRAID), and an NVIDIA driver switch.
- Desktop sync with Syncthing, music for phone players, security cameras with Frigate, helper
  accounts, time-locked snapshots and community apps.

#### Changes

- Kib, Jobs, Notifications, the Bin, Settings and the Front panel (screen, light and copy button)
  are rebuilt to the same design; the light theme is redrawn.
- A browser refresh keeps open windows, their places and the numbers on screen.
- Faster Kiboto OS installs: ZFS is built only when a ZFS pool is made.

#### Security

- Calendar phone passwords end with the account password and are logged when removed; Tailscale
  addresses count as inside only over Tailscale or NetBird.
- Activity's "Ask for my password first" also stops API keys; Bin items from a private folder show
  only to their owner.
- orjson is gone because of open memory-safety advisories.

#### Fixes

- Many fixes across every app; the full list is in the commit history.

Full notes for 2.0.0 to 2.1.4: [docs/changelog-full.md](docs/changelog-full.md)

## v2.1.4 (2026-12-09)
### Files, private folders and Kiboto OS

Files, Settings, Photos, Videos and more apps are rebuilt, and private folders stay private, also
from administrators.

#### Before you upgrade

- Kiboto OS: an update no longer installs any version older than 2.1.4.
- Administrators open another person's private folder only with their own password; it is recorded.
- Links into a private folder stop working; copy such files to a shared folder and share them there.
- With a passkey, your account password no longer opens shared folders, WebDAV or SFTP.
- File Explorer is now Files, Calendar is an app, and Activity lives only in its own app.

#### New

- Files: a Home page, one details panel, one sharing sheet, Free up space and Earlier versions for
  folders.
- Settings: twelve groups, an Overview and a search that finds any setting.
- Photos: a Library with Collections, Memories, People, Places, the Map and albums.
- Videos: film and show pages, Up next, Video settings, night mode and copies to watch offline.
- App Center, Virtual machines, Drive health and Activity are rebuilt.
- Calendar: an app of its own with month and week views, and reminders that reach your phone.
- My account: a profile card, and a picture for each person.
- Jobs: one panel for copies, uploads and every other background job, with pause, cancel and undo.
- Kiboto OS: virtual machines, installer images and apps wait for a storage pool, not the system
  disk.
- Apps: Connect sets up Prowlarr and SABnzbd with Sonarr, Radarr, Lidarr and Readarr.

#### Changes

- Start: Regular or Compact, chosen per account; only guests and children start compact.
- Performance opens on Right now; Settings asks before changes that reach other people.
- Fans: on a PC that isn't a Zettlab board, Kiboto only reads the fans until you turn control on.
- Apps: copies before an update and app backups are written about twice as fast.

#### Security

- The sign-in cookie alone no longer does anything; every request also needs the page's own key.
- Companion: new installs give the Docker socket to a small kiboto-docker container.
- Private folders: links never reach into one, and guests only read their own.
- SMB, WebDAV and SFTP share one lockout, and SMB follows sign-in hours.
- Storage pools are mounted without set-user-ID files or device nodes.
- Kiboto OS: the root service acts only on pools and folders it checked itself.
- Stored secrets (single sign-on, alert channels, cloud drives) are sealed with the install's key.

#### Fixes

- Virtual machines: TPM state is kept in backups, and machines start reliably.
- Storage: snapshots, tiering, encrypted pools and ejecting a pool.
- Kiboto OS: backups, restores, updates, the install image and boot copies.
- Photos imports, Videos subtitles, Calendar, uploads, sleeping disks and light themes.
- Errors from the server read in each person's language.

## v2.1.3 (2026-12-05)
### Start menu, Videos and Apps

Everyone gets a Start menu, Videos and Photos become apps, and a new Activity app records who did
what.

#### Before you upgrade

- Built-in HTTPS makes its certificate authority again once; devices must trust this NAS again.
- API tokens that never ended now end a year after the update unless they are used.
- NFS exports that let a computer act as root are switched to root_squash.
- Apps put straight onto Tailscale Funnel are moved behind Kiboto's sign-in.
- The dock's search button is gone: Start (Ctrl+K, Cmd+K on a Mac) is the one search.

#### New

- Start: every app you may open in one place, with favourites and one search.
- Videos: film and show pages, age limits, Kib captions, Watch together, casting and DLNA.
- Photos: a timeline, places, a map, People in photos and shared family albums.
- Activity: every sign-in and change made through Kiboto, and My activity for everyone.
- File Explorer: tabs, split view, live folders, search inside files and cloud folders.
- Drive Health: a 0-100 score, a full check for a new drive and "Copy to the spare now".
- Apps: choose who can reach each app, share apps per person, and follow a Git repository.
- Virtual machines: backup plans, Remote desktop in the browser and screen share links.
- Off-site backups include apps and their data; each person picks their own wallpaper.

#### Changes

- The apps window is now App Center; an update keeps the app's data and goes back if needed.
- Database images update by themselves only within their major version.
- Drive Health, alerts and fans use one temperature limit.
- Desktop settings follow your account; uploads resend damaged pieces.
- Kiboto OS: scripts run as a user of their own that can't read Kiboto's data.

#### Security

- Kiboto OS: the root service checks administrator passwords itself.
- The lock screen holds on the server, and passkey changes ask for your password.
- Public app links always pass Kiboto's sign-in, and API tokens last at most a year.
- Nothing of an open encrypted folder is kept on the system disk.
- Releases are signed only after the Kiboto OS install, update and Secure Boot checks pass.

#### Fixes

- Phones: messages, Back, dialogs and the installed iPhone app.
- Apps: updates, restores and Compose files keep what they should.
- Scheduled jobs and self-tests no longer wake sleeping drives.
- Virtual machines, Videos, File Explorer, and Kiboto OS updates and installs.

## v2.1.2 (2026-12-03)
### Kiboto OS, built-in HTTPS and storage

Every install answers over HTTPS, and on Kiboto OS a copy of the system can become the main system.

#### Before you upgrade

- The basic weekly report is on unless you switch it off (Settings, General).
- Browsers warn once about the new HTTPS certificate until a device trusts this NAS.
- Kiboto OS: changing your own privileged app asks for an administrator's password.

#### New

- Built-in HTTPS: a certificate from this NAS's own certificate authority.
- Kiboto OS: a copy of the system kept before an update can be made the main system.
- Help improve Kiboto: a basic weekly report and optional usage details.
- AI pack for NVIDIA, AMD and Intel, and starter packs that install their apps.
- Private folders: their own earlier versions and their own Recycle Bin.
- Storage: a dead drive of an encrypted btrfs mirror can be replaced from the app.

#### Changes

- Ask Kib with Web on asks the web first about the world; questions about your NAS stay home.
- Windows open quicker, and on phones wide tables show each row as a card.
- Virtual machines: take or delete a snapshot while the machine runs.
- Kiboto OS: each virtual machine runs as a service of its own.
- Kiboto OS: btrfs and ext4 pools can be encrypted, and private folders are snapshotted hourly.
- A community catalog switch (off by default), a CUPS printer app and new screen savers.

#### Security

- Kiboto OS: an app that asks for full control needs an administrator's password.
- Kiboto OS: virtual machines and scripts run as services with users of their own.
- Kiboto OS: SSH keys go on an administrator account of their own, never root's.
- Replication copies an encrypted ZFS pool still encrypted.
- "Replace the key everywhere" gives the machine a new data key and recovery key.

#### Fixes

- Kiboto OS: boot copies, going back, ZFS hot spares and app backups.
- Ransomware guard: emergency snapshots cover every shared folder.
- Scheduled snapshots and the Recycle Bin sweep no longer wake sleeping drives.
- Virtual machines, SFTP, WebDAV, replication and Kib's web answers.

## v2.1.1 (2026-12-01)
### Kiboto OS, Settings and apps

A safer Kiboto OS, app updates with a way back, and groups of people.

#### Before you upgrade

- Nothing to do. From this release on, Kiboto OS installs no version older than 2.1.1 as an update.

#### New

- Kiboto OS: new installs from the install image use a btrfs system disk and keep a copy of the
  system before each update.
- Kiboto OS: the install image and the machine's start-up wear Kiboto's look.
- Alerts when an app crashes, keeps restarting or fails its health check, when Docker stops
  answering and when the data disk is almost full.
- Replace a drive: each drive's model and serial, erasing a used drive first, and repairing mdadm
  arrays.
- Front screen: an optional start-up and shutdown animation.

#### Changes

- Apps: tell you about new versions, update by themselves or not look; an update keeps the version
  before for 7 days.
- Add your own app from a link to a Compose file, an Unraid template or a CasaOS or Umbrel app.
- People: groups such as family or office, each given a level on a shared folder at once.
- Settings, Hardware, Activity, Power and dialogs share one design, and labels are in sentence case.
- SFTP: choose the port and password, key or both; Backups show recent runs.
- Storage limits warn at 90%, and a locked-out administrator gets back in from the console.
- Kiboto OS: a switch for Debian's own security fixes, and a notice when they fail.

#### Fixes

- Kiboto OS: settings in Kiboto's own data folder can no longer act with root's rights.
- Kiboto OS: share rollbacks, compression, ZFS history and memory cards work again.
- Firewall: apps in containers reach Kiboto again where the firewall is on.
- SFTP follows its password and key settings, and hardware history loads after a restart.
- Window glass, the Front screen animation, keyboard use and screen readers.

## v2.1.0 (2026-11-29)
### App bundles, local AI and encrypted ZFS

App bundles with one sign-in, local AI on more graphics chips, encrypted ZFS pools and a lighter
desktop.

#### Before you upgrade

- New installs turn the ransomware guard's guard files on; existing installs keep their setting.
- Technical desktop icons and top-bar readings are hidden unless Advanced Mode is on.
- Kiboto OS firewall: traffic from Docker bridges is dropped before home-network rules.
- Kiboto OS: updates can no longer go back to a version before 2.1.0.

#### New

- Four starter app bundles with automatic Pocket ID single sign-in.
- A guided wizard to share chosen apps with family over HTTPS through Tailscale Funnel, without a
  VPN.
- Local AI on Intel (OpenVINO), NVIDIA (CUDA) and AMD (ROCm), with reading of pictures and scanned
  PDFs.
- Virtual machines: live snapshots through the guest agent, and snapshot schedules.
- Ransomware guard: guard files watched without waking sleeping drives, and writable SMB sessions
  closed when the Companion freezes writes.
- Storage: encrypted ZFS pools with recovery keys, TPM 2.0 auto-unlock and an optional Secure Boot
  lock.
- btrfs pool maintenance, active SMB and NFS sessions, and network diagnostics.
- Kiboto OS: a boot environments view, a mirrored encrypted install profile, an offline install
  image and more host settings.
- Kib start-up and shutdown artwork for the front screen.

#### Changes

- A smaller English desktop start (about 143 kB less) and Settings markup about half the size.
- This machine moved to System, and the setup wizard is simpler.
- Accessibility and translation fixes, and less work while idle.

#### Security

- User scripts are kept away from Kiboto's data, the host door and the Docker sockets.
- SQLite, shutdown and log redaction are hardened.

#### Fixes

- Fewer drive wake-ups and safer data protection.
- Windows Previous Versions on ZFS shares, guest rights on Kiboto OS shares, and SFTP and WebDAV
  passwords revoked at once.

## v2.0.8 (2026-11-26)
### Kiboto OS, fans and hardware

Kiboto OS runs Kiboto without root and installs only signed releases, and fans follow the hottest
drive.

Version 2.0.7 was not published; its changes are all part of this release.

#### Before you upgrade

- The image is now `ghcr.io/fr0styx/kiboto`; change it where Unraid or Compose updates Kiboto.
- Kiboto OS firewall: home reaches everything; the outside reaches only what you tick.
- Kiboto OS: the kernel takes Debian's security fixes by itself, without restarting.

#### New

- Replace a drive from the app on a ZFS or btrfs pool that keeps a second copy.
- Kiboto OS: SFTP, iSCSI, replication, merged folders and the fan watchdog work.
- Kiboto OS: the firewall can be turned on (Settings, Security).
- Family portal (off by default): family members open their files and photos in a browser.
- Appearance: By sunset, Match my wallpaper, and Kib's face in a corner of the desktop.
- The Hardware button is back, with a tab for each kind of hardware.
- A feature list by edition, and a list of bundled third-party software.

#### Changes

- Fans: Quiet, Balanced and Performance follow the hottest drive, with a floor while drives spin.
- Kiboto OS: Debian 13's own ZFS 2.3, and the machine stays on Debian 13.
- The guides name the two editions, Kiboto Companion and Kiboto OS.
- Every build is installed as Kiboto OS in a fresh virtual machine before it is published.

#### Security

- Kiboto OS: Kiboto runs without root; a small host service changes the machine.
- Kiboto OS: installs only signed release versions, never older than the lowest allowed.
- Kiboto OS: failed network sign-ins to shared folders count like web sign-ins.
- Each release lists signed checksums of install.sh and the install image.

#### Fixes

- Kiboto OS install image: starts by itself on machines that start in BIOS mode.
- Kiboto OS: first start, restores after a new system disk, and updates.
- Fans no longer race on short heat spikes, and drive sleep is noticed within a minute.
- Kib's window, the Hardware panel, light mode, phones and Time Machine.

## v2.0.6 (2026-11-23)
### Kiboto OS preview and storage pools

A first preview of Kiboto as a machine's own system on Debian 13, with its settings kept safe on
every pool.

#### Before you upgrade

- Nothing to do for most installs; everything for a machine of its own is a preview.
- New storage pools are ZFS, btrfs or ext4; XFS is no longer offered for new pools.
- A storage pool from another system opens read-only first; choose Allow changes once checked.
- Kiboto's own file server: each person signs in to their private folder as their own account.

#### New

- An install script and an install image turn a fresh Debian 13 into a NAS that Kiboto runs as its
  service.
- On such a machine: its own file servers, a setup code on screen, updates with a way back, found by
  name, and network settings.
- An encrypted copy of the settings on every pool brings the same Kiboto back on a new system disk.
- Kernel, ZFS and Docker held at tested versions; iSCSI, data tiering and virtual machines on the
  home network.
- Spinning drives can sleep after a time you choose, and USB disks are listed on Backup.
- Eight more tested apps in Get apps.

#### Changes

- Shared folders, home folders, apps and virtual machines live on the pools, never on the system
  disk.
- Storage pools are tested with the real tools on every change, and "Destroy" is replaced by Safely
  eject.
- Keyboard: Tab moves only through the open windows, the top bar and the dock.
- NFS exports on Kiboto's own file server let named computers write as the file server does.

#### Security

- Deleting unused Docker volumes asks for a confirmation Kiboto checks itself.
- Virtual machines can no longer reach Kiboto's own data through the storage path, and snapshot pool
  names stay inside the storage folder.

#### Fixes

- SFTP stays on after a restart, and SFTP keys work.
- Storage limits hold for several files at once, and snapshot errors are reported.
- Catalog apps install on Docker 26.
- btrfs and ext4 pools are listed and mounted, and Kiboto in a virtual machine no longer takes every
  drive for asleep.

## v2.0.5 (2026-11-20)
### Second NAS, Files and phones

A second NAS can now take over from the first, and files made in Kiboto can be changed over the
network share.

#### Before you upgrade

- Nothing to do for most installs: the new features are off until you turn them on.
- Files Kiboto made in shared folders earlier still belong to the system; Files can give them back.
- Reinstall Radarr, Sonarr or qBittorrent if their own folders are not shared folders.
- Linux install with Kiboto's own file server: take the new `docker-compose.linux.yml`.

#### New

- A second NAS that can take over: pairing, a copy of people, settings and chosen folders, and Take
  over now.
- Scheduled scripts, a check for new drives, iSCSI disks and moving old files to slower drives.
- UPS power, storage and drive health for Home Assistant and your own dashboards.
- Windows PCs list the NAS under Network.
- 23 more tested apps; the catalog has 176.

#### Changes

- Ask Kib about the NAS in five languages, with its real readings, uptime and drive health.
- On a phone, rows of buttons and tabs show an arrow where more is hidden.
- Timed jobs start within the minute.

#### Security

- Files, cloud sync, unzip and copy stay inside your shared folders and no longer follow links out
  of them.
- App logos are fetched only from addresses the catalog names.
- A second NAS no longer copies Kiboto's own keys and database.

#### Fixes

- Files: what you make, receive over WebDAV or SFTP, or bring from the cloud can be changed over the
  network share.
- Kiboto's own file server: written to over the network, and reloaded instead of restarted.
- Phones and tablets: the top bar, File Explorer, Alerts, apps and forms fit the screen.
- Files no longer lets anyone delete or rename the system's own folders.
- Share links keep their download limit, and two files sent at once with one name no longer replace
  each other.

## v2.0.4 (2026-11-19)
### Apps, Kib and virtual machines

Apps go back on their own, Kiboto has a way to move in, and everything reads in your language.

#### Before you upgrade

- Nothing to do: everything that reaches outside the home is off until you turn it on.
- Kib's settings are for administrators only.

#### New

- Firewall, Dynamic DNS and HTTPS at home, all off by default.
- Power: switch off at night, switch off when too hot, and electricity used.
- Add your own app from a Compose file, and the catalog has 153 tested apps.
- Bring your files over from another NAS or a PC, and coloured labels in Files.
- Drive replacement guide, damaged files named, and SNMP v3 for monitoring tools.
- Bring a virtual machine over from VMware, Hyper-V or VirtualBox.
- Speed tests, and History saved as a file.
- A guide for every household page.

#### Changes

- Apps: one row per app, updates that go back, whole-app backup, restore and removal, and catalog
  apps on tested versions.
- Kib has its own window, settings that read top to bottom, and favourites per person.
- Virtual machines: a new machine from a preset in three steps (Windows 11 and Home Assistant
  included).
- Power: rebuilt around one shutdown rule, with Restart and Shut down.
- Activity opens on History, read by day; Storage is about drives.
- Shared folders: one access list, and backups say which folders have no copy.

#### Security

- Code-scanning fixes for paths from requests.
- An alert for a sign-in from a new device, and the last sign-in shown.
- Optional checks that use the internet: leaked passwords and apps with a weakness under attack.

#### Fixes

- Every alert, refusal and page in your language.
- Apps: updates and Compose files go back when the new version does not run.
- Off-site backups catch up, and UPS sockets come back on after a power cut.
- Kib answers about the NAS from its real numbers.

## v2.0.3 (2026-11-16)
### People, Backup and Network

People, Backup and Notifications are rebuilt, phones get a home screen, and Storage speaks plain
words.

#### Before you upgrade

- `zettnas.local` no longer answers: use `kiboto.local` or your NAS's name.
- The self-hosted hardware test runner registers under Kiboto's name.
- The backup job dialog backs up Kiboto's settings only; existing jobs keep running.

#### Changes

- People: one row per person, their own page, Add a person in three steps and household rules.
- Invites carry shared folders and sign-in hours, and deleting a person asks what happens to their
  files.
- My account for everyone, and Lost phone or tablet signs someone out everywhere.
- Backup opens with "Are your files safe?" and has one place to get something back.
- Shared folders say who can open them and how to connect.
- Network is one page, and Away from home holds everything that reaches outside.
- Notifications says where alerts go, and a home screen on phones.
- Search settings finds pages, tabs and everyday tasks.
- The last old-name leftovers at run time are gone.

#### Fixes

- The Network page and Away from home say when they can't read their state, and work with a
  keyboard.
- Storage, Backup and General read in five languages.
- Organize Media never replaces a film already there, and Files says what happened.

## v2.0.2 (2026-11-12)
### Settings, Appearance and remote access

A new Settings sidebar, five themes, pages that say only what is true, and remote access cut down to
what works.

#### Before you upgrade

- Kids and guests keep only the folders shared with them.
- WireGuard, Tailscale SSH, Taildrop, Ping and the old Serve and Funnel switches are gone.
- Network settings Kiboto cannot apply are refused.
- Settings pages have new names and places; old links still open the right page.
- "Clear all" and "Clear Event Log" are gone; entries leave by themselves after 90 days.

#### New

- NetBird as a second way in from away, next to Tailscale.
- Away from home says in one line what reaches this NAS from outside.

#### Changes

- A new Settings sidebar with search, and "Show advanced tools" replaces the Advanced switch.
- Appearance: five themes in dark and light, saved with your account, and two tabs.
- The event log keeps what happened, opens the page that deals with it, and its bell shows what
  needs a look.
- Power says where things stand in one sentence, and a home without a UPS sees a plain page.
- Fan modes say what they do, and Kib's switch reads "Kib reads my files".
- Remote access is one card; the network page shows what the host has.
- Delete a pool and erase its drives, where Kiboto manages the host.

#### Fixes

- No sample values on the pages, and the Overview no longer says "Everything is fine" when it does
  not know.
- Apps, Shares, Virtual machines and Power say only what is true.
- The security check is one list in your language and works with a keyboard.
- Tailscale options survive restarts.

## v2.0.1 (2026-11-11)
### Files, Backup and storage

A safety pass over every Settings page, with passkeys and the family's apps from anywhere.

#### Before you upgrade

- Run the security check once after updating (Settings, Security).
- Virtual machines: "Shut down" asks the system inside; only "Turn off now" ends a machine.
- A shared link that never ends needs a password; one made without an end lasts one day.
- Redfish is off until you turn it on, and the SNMP routes are gone.
- The settings backup is always encrypted; its plain download is removed.

#### New

- Passkeys, and two-step sign-in required by role.
- One sign-in for the family's apps, Family from anywhere and Apps from anywhere through Tailscale.
- Pairing two Kiboto boxes for buddy backups, and bringing a whole box back from its recovery kit.
- A malware scan for incoming files, Home Assistant sensors, and where a share's space goes.
- Apps from Unraid, CasaOS and Umbrel templates, and Links I shared.

#### Changes

- The project lives at github.com/fr0styx/kiboto, with Kiboto's own icon, logo and guides.
- Qwen3-4B is the default chat model.
- Backup jobs that make no snapshot fail, and snapshots are named after their folder.
- "Clean up" no longer removes stopped apps unless asked.

#### Security

- Share links no longer put anything else on the internet, and a removed app leaves it.
- An administrator's set-up is for administrators, and Kib shows each person only what they may see.
- Shared folders over the network follow people as they are now.
- A hardware helper, so Kiboto needn't open /dev/mem.

#### Fixes

- Files: uploads ask before replacing a file, Rename works, and the Recycle Bin keeps what was just
  deleted.
- Kib reads only the folders you chose and no longer wakes sleeping drives.
- Virtual machines survive Kiboto updates, and power cuts follow one shutdown rule.
- Storage, Drive Health, sign-in and fans.

## v2.0.0 (2026-11-10)
### The Kiboto name, Kib and the desktop

ZettNAS is now Kiboto and its assistant is Kib; update to this version before any later one.

#### New

- Share links from anywhere, and "Send me files" links.
- Bring photos home from Google Photos and iCloud.
- Find the NAS by name on the home network.
- RAW photos in DNG show their picture.

#### Changes

- Kiboto and Kib on screen in all five languages; the container, image, files and settings use
  Kiboto's names.
- Old names keep working until Kiboto 2.2.
- Kib says "not in your files" instead of borrowing a related fact, and sources from PDFs name the
  page.
- Converted videos play smoothly, and the Jobs centre shows background work.
- The interface moved from inline styles to stylesheet classes.

#### Security

- Dependencies updated.
- Shared folders follow share access over the network, and two-step accounts get their own shared
  folders password.
- Unsafe sign-in setups are refused.

#### Fixes

- A ZFS share rolled back inside Docker no longer loses its files, and btrfs shares roll back by the
  quick swap again.
- No alert storm from a CPU at 80 °C.
- The dock, Jobs centre and number formats in your language.

## v1.11.0 (2026-11-03)
### 🛡️ Safe defaults for families, snapshots on every pool, private AI on the iGPU, and ZettNAS in five languages

Everything from the October audit (plan v2.0 and v2.1) since 1.10.3. New installs get the safer defaults: private
shares, no access until it is given, NFS limited to your network. Existing installs keep their settings, and the
Security Advisor shows what is looser than the new defaults with a one-click fix for each. Nothing to do before
upgrading.

#### Security

- **The test tools are hash-locked too** (NARC-10): CI, the nightly jobs and the development
  image install them from requirements-dev.lock with --require-hashes, like the image's own
  packages, and a test keeps that lock in step with requirements.lock, so installing the tools
  can't change a package the image ships.

- **Code scanning, 37 open findings checked** (CodeQL on main): none could be reached from outside
  with harm, and the ones that relied on checks the scanner can't see now make them where it can.
  A snapshot's share is one folder name inside the pool (a snapshot named `..@x` could have
  made a rollback treat the whole pool as the share); a renamed pool's mount points and a VM's
  folder are single names inside their folder; the share path check returns from inside its
  prefix test; the key rotation no longer logs its counts; the build strips HTML comments until
  none is left.

- **An encrypted folder opens only for the people chosen for it** (NSEC-5): a new one opens for
  the person who made it, and "Who may open it" adds others. Only they can unlock, lock, see and
  read it, even with the share open to the whole family. Folders made before keep working as
  they did, for everyone who may use their share, and say so in the list until people are chosen.

- **The token list says what each token may do**: "Read files", "Read and change files",
  "monitoring", "an AI assistant" or "everything", or how many rights a token chosen by hand
  holds, with the rights themselves on hover (NSEC-2).

- **Code scanning findings checked** (CodeQL, 289 open on main): the real ones are fixed here:
  - an app's data folder can't be a system folder or ZettNAS's own data or install folder, and
    a folder that can't be made stops the install instead of quietly using ZettNAS's data folder;
  - a pool name in an address can't start with a dash, so it can't be read as a zpool option
    (`-a` would have exported every pool);
  - a pool's new name is one folder name: a name with `../` could have moved the pool's folder;
  - importing a pool takes a plain pool name and mounts it only under /mnt, /srv or /media, never
    over a system folder or ZettNAS's own; a virtual machine's id in an address is checked too;
  - two-factor recovery codes are stored like passwords (Argon2id), not with a fast hash; codes
    saved before still work;
  - a filled-in app compose file is written with its final permissions, never readable in between;
  - paths in one log line can't add forged lines.

- **Password guessing over SFTP blocks the address**: failed SFTP sign-ins now count against the
  address they came from, as they do for the web and WebDAV, so trying many accounts from one
  place gets it blocked (NSEC-15).

- **The file activity log keeps home folders private**: the Auditor role sees whose home folder
  a change was in, not the file names, and its search doesn't look inside home folders. A
  person's entries are in their data export, and erasing their data removes their name, address
  and home-folder file names from the log (NSEC-13).
- **Family accounts can't read app settings**: an app's full compose file and the update check
  need container rights now, not just the right to view the system (NSEC-16).
- **Off-site backups warn about plain http**: a restic server address outside your network that
  uses plain http shows a warning, since its password would travel in the clear; the backup
  target app says to use it only on your network or over Tailscale (NSEC-17).

- **The AdGuard password stays where it belongs**: changing AdGuard Home's address needs the
  password again, and ZettNAS doesn't follow redirects to another host with it (NSEC-11).
- **One mistyped password can't lock the family out of the office suite**: the office suite
  checks passwords through ZettNAS from one address, which repeated failures used to block for
  everyone; now only that account is held back (NSEC-6).

- **Sign-in hours hold everywhere**: a family account's sign-in hours now apply to its API
  tokens, WebDAV and SFTP and the office suite as well as the web desktop (NSEC-7).
- **Encrypted folders resist guessing**: opening one is limited to a few tries a minute per
  person, ten wrong passwords lock it for a quarter of an hour, and new ones need at least 12
  characters. WebDAV and SFTP no longer show their hidden folder of encrypted files (NSEC-4).
- **A restore stays in its share**: restoring from the Recycle Bin can no longer be steered
  into another folder by editing the bin's record of where an item came from (NSEC-8).
- **Apps can't be given ZettNAS's own data**: mounting a folder that holds ZettNAS's data
  (such as all of /mnt/user or appdata) counts as host access, and "Keep on a share" no longer
  offers Unraid's system shares (NSEC-9).

- **API tokens get only what their app needs**: making a token now asks what it may do (read
  files, read and change files, monitoring, an AI assistant, or everything), and read-only
  files is the default; before, every token got all of its maker's rights. A token limited to
  folders can't hold rights that reach past them, and the short-lived tickets a token asks for
  keep its folder limit, which they used to drop (NSEC-1, NSEC-2).

- **Encrypted folders**: Shares -> Encrypted folders makes a folder inside a share whose files
  are stored encrypted (gocryptfs). Open it with its password and it appears in Files, WebDAV
  and SFTP for the people who may use that share; lock it, or restart ZettNAS, and only the
  encrypted files are left. SMB from the host, snapshots and backups only ever see the encrypted
  files, a file deleted inside goes to the folder's own Recycle Bin, and the AI index skips it.
  Its recovery key is shown once, when it is made. "Open when ZettNAS starts" keeps the
  password sealed with this server's key, which is easier and weaker, and says so. A folder
  taken off ZettNAS keeps its encrypted files in the share and can be added back (FEAT-13) While it is locked nothing can be written where it was, an open one can't be deleted or
  moved by mistake, and its hidden folder of encrypted files can't be touched from Files.

- **Kids and guests see the desktop, not the machine**: the live stats behind the desktop now
  give accounts without the system view only the server's name, status, storage use and uptime.
  Network addresses, disks, containers, the event log, copies in progress and the
  default-password warning stay with the people who manage the NAS (SEC-33).
- **WebDAV and SFTP behind ZettNAS**: rclone now listens on loopback only, and ZettNAS answers
  on the WebDAV port (8084) and the SFTP port itself, so blocked addresses are refused there
  too, failed WebDAV sign-ins count towards blocking an address, and WebDAV writes on 8084 reach
  the ransomware guard. Clients keep the same addresses; an SFTP sidecar from an older version
  is recreated on the next start (SEC-34).
- **Code scanning findings fixed**: snapshot and subvolume names must be a single name, so a
  name like `../@shares/media` can no longer reach a folder outside the snapshots (deleting one
  that way skipped its WORM lock); the five-minute sign-in token between password and code is
  never signed with a key from the source; a stack's `.env` and its compose backups are
  readable by root only; downloaded ISOs are no longer world-writable; Tailscale's sign-in link
  comes only from login.tailscale.com (or your own login server); the phone sign-in page for
  cloud drives, a few container and network messages, and the VM console escape what they
  show; values from requests are kept on one line in the log; Hugging Face model ids and image
  tags are checked before they go into a URL; and some patterns that could be made slow with a
  long input are bounded. CodeQL no longer scans the tests and developer scripts.
- **WebDAV and SFTP sign-ins work again**: the image ships rclone's sign-in helper without the
  execute bit, so rclone refused every WebDAV client and SFTP sign-in ("permission denied");
  ZettNAS now runs the helper with Python.

#### Updates

- **Stable comes weekly**: a release now spends three days on Beta instead of seven, and
  Stable moves every Tuesday instead of on the first Tuesday of the month, so stable users
  get at most one update a week. Security fixes can still skip the wait.

#### Usability

- **The People pane is built from the shared styles** (NUX-15): its lists, headers and buttons
  use classes instead of 27 inline styles, with the same look in both themes.

- **Kids' rules in one place** (NUX-18): the People pane lists each kid and guest account with
  when they may sign in and whether their devices are filtered, with buttons to change either,
  and the switches for whether kids and guests may ask Zetty or use AI search. Each rule is still
  kept where it was, so it can be changed there too.

- **No emoji left inside translated words** (UX-35): the last 20 strings that carried one (backup
  and VM buttons, the share-link button, pool import, the LDAP and notification card titles, the
  update and setup messages and others) show the icon beside the words in an aria-hidden span, so
  translators see words only and screen readers read only the words; toasts drop it, since they
  have their own icon. The emoji ratchet is at 0. Also: the container window's backup button no
  longer changes its wording after a backup.

- **The Backups pane reads in order with a screen reader** (NUX-24): its title, the Backup jobs,
  Snapshots and "What protects your data" cards are headings now, one level under the other, so
  jumping by heading works; nothing changes on screen.

- **System alerts in your language** (NUX-3): the UPS on-battery and critical-battery alerts, the
  Unraid array error, the memory warning and their all-clear messages are written in the
  household's language for pushes and e-mails and in the reader's for the activity log, as is the
  fan controller's setup warning.

- **Thirteen more settings documented** (NARC-8): the older UPS variables, the TrueNAS and Unraid
  addresses, the LCD framebuffer, light bar port and Chromium, the fan register override and the
  two log switches are in docs/CONFIGURATION.md; they are still read while ZettNAS runs, as before.

- **The header badges and AI index counts in your language** (NUX-20): the LCD and live-data
  badges, the security grade, the UPS badge, the console's goodbye, calendar colours and note
  types, and the AI index counts (108 -> 84 strings left).

- **Seventeen more settings documented** (NARC-8): the desktop layout, backup, ISO and Tailscale
  folders, the Ollama and host addresses, the build stamps and the platform overrides are in
  docs/CONFIGURATION.md with their defaults, and a value that can't be used falls back instead
  of misbehaving.

- **The rest of the activity log in your language** (NUX-3): sign-in, update, restart, app
  install and cleanup, AI indexing, drive wear, virtual machine crash and network-undo entries.
  Left in English: an alert repeated from its own text and the fan controller's setup warning.

- **Settings, system and container messages in your language** (NUX-20): the LCD and copy-button
  badges, the security score, the backup passphrase hint, drive and container counts, and the
  catalog and container load errors.

- **Virtual machine, ISO and network-setting entries in the activity log in your language**
  (NUX-3).

- **The dock, the user menu, window layouts, the desktop menu, the file manager's info panel,
  the calendar and clock widgets and the Add-shortcut dialog in your language** (NUX-20).

- **The translation check sees English left in code** (NUX-20): text in UI-named properties
  (`{ title: 'Open Folder' }`), in ternaries and `||` fallbacks written to visible text, and in
  `setAttribute('title' | 'aria-label' | …)` now counts, so 2,341 untranslated strings show up
  where 2,027 did; each file's count can only go down. Unit-only strings such as `${n} MHz` don't count.

- **More of the everyday screens in your language** (NUX-20): the file manager's phone menus and
  share-link dialog, the preview window, the time picker, wallpapers, share access and the
  confirm dialogs; some wording made plainer on the way ("Make a share link", "The link works for").

- **Family calendar on phones in one step** (NFEAT-7): Users → the family calendar card has a
  button that downloads a profile an iPhone or iPad installs (calendar and contacts together; the
  phone asks for the person's ZettNAS name and password), and a QR code that opens DAVx⁵ on
  Android with the address filled in.

- **The rest of the activity log in your language** (NUX-3): file moves, copies, uploads and the
  Recycle Bin, memory-card imports, the front button, UPS events and drills, drive checks,
  scheduled tasks, damaged or restored settings, updates and the ransomware guard now show in
  the reader's language; the log file keeps English. Also fixed: the ransomware guard and the app
  cleanup wrote "critical" or "info" as the message and their own level as the type, so those
  entries had no colour and no text in the log.

- **A family calendar and address book at home** (NFEAT-7): the office suite now sets up
  Nextcloud's Calendar and Contacts when it is installed, and an office suite installed before
  can add them with one button. Users has a "Family calendar and contacts" card with the address
  to copy and the steps for an iPhone and for Android (DAVx⁵); everyone signs in with their own
  ZettNAS name and password.

- **Pick a child's devices instead of typing addresses** (NUX-12): the family filter has "Choose
  from the network", which lists the devices AdGuard Home has seen by name (a tablet, a laptop)
  as boxes to tick. The app install dialog starts in the folder where this server keeps app data
  (next to ZettNAS's own data folder), not Unraid's /mnt/user/appdata on every system.

- **Clearer small texts** (NUX-24): the USB photo import says which folder the photos go to; an
  app install with no shares to pick from has an "Open Shares" button; the time-zone warning says
  nightly work runs by London winter time (UTC), which may be daytime where you are; the cloud
  lock help is four short steps instead of one long paragraph.

- **Drive alerts in the family's language**: Notifications has "Write alerts in" (English,
  Deutsch, Español, Français, 中文). A drive that needs replacing, gets better, runs hot or is too
  hot is reported in that language on phones, e-mail and the other channels, with the drive's
  verdict and reason translated too. The Activity log shows those entries in the language of
  whoever reads it (NUX-3, first part).
- **More alerts in the family's language**: a backup that finished or failed, a fan that stopped,
  a processor that runs warm or too hot, and the UPS asking for the NAS to be shut down by hand
  are written in the language chosen under "Write alerts in" too (NUX-3).
- **Storage, security and the weekly report in the family's language too**: a degraded pool, a
  disk with errors, a pool filling up, a fixed problem, the security alerts (a locked sign-in, a
  deleted account…) and the Sunday health report follow "Write alerts in". The report counts in
  proper words now ("3 days ago", "1 thing needs attention") (NUX-3).
- **Jobs in your language**: the Jobs centre shows copies, moves, imports, AI indexing, cloud syncs,
  backups, off-site backups and restores in the reader's language (NUX-3).

- **A drive's own temperature limit**: next to its purchase and warranty details, a drive can have
  the temperature above which it counts as warm (30–90 °C; too hot is 10 °C more). Its "runs warm"
  finding and its temperature alert use it instead of the usual 50 °C for hard drives and 70 °C
  for NVMe, for a drive that runs hot by design or sits in a warm room.
- **Every S.M.A.R.T. value, with 30 days of history**: "All readings" lists every value of the
  drive (normalized, worst, threshold, raw) with a small chart of each one that moved. A value
  that only means trouble going up, or a normalized value at its threshold, is highlighted. They
  are kept every six hours, or at once when one moves, and shown for a sleeping drive without
  waking it.
- **Drives taken out**: Drive Health keeps a record of every drive it has seen. One that is no
  longer in the box is listed under "Taken out" with its model, size, last verdict, when it was
  last seen and its warranty; "Forget" drops the record.

- **"I know about this" in Drive Health**: a finding to watch or to plan for (say, 8 replaced
  sectors that haven't moved in a year) can be acknowledged. It then no longer sets the drive's
  verdict, so the drive reads Healthy and no alert or reminder is sent for it, until its numbers
  change: one more replaced sector and it counts again, with an alert. "Count it again" takes it
  back. Findings that say replace now can't be acknowledged. Acknowledged findings are listed in
  the full report.
- **All drives side by side**: "Compare all drives" shows one table of every drive's health,
  temperature, age, size and warranty, sorted by any column (worst, hottest, oldest, biggest or
  soonest-ending first); a row opens that drive. Nothing is read from the drives for it.

- **Drive Health saves reports into a NAS folder**: "Save a report" opens ZettNAS's own dialog
  instead of the browser's download. Pick a folder on the NAS (the folder picker, or the last one
  used) and a file name; it is saved with your folder rights and space limit, never over an
  existing file, and "Show in File Explorer" opens it. Two reports: every drive as a spreadsheet,
  or one drive in full as text (findings, self-tests, 30 days of history and the full S.M.A.R.T.
  output) for a warranty claim. Spreadsheet cells can't be read as formulas.
- **A drive's purchase date, warranty and a note**: "About this drive" takes when it was bought,
  until when the warranty runs (with 2, 3 and 5 year buttons) and a note such as its bay or order
  number. They are kept by serial number, go into the reports, and a drive that needs replacing
  while still under warranty says so, with a button to save the report for the claim.
- **History stays with the drive**: when device names change (a reboot, a drive added or swapped),
  each drive keeps its own temperature and error history, found by its serial number; a drive
  taken out and put back later gets its history back.

- **Pick instead of typing**: after "Check Frigate", camera alerts list Frigate's cameras as
  checkboxes; two-way sync has a "Choose…" button for the folder and suggests the cloud remotes
  already set up (NUX-12, part).

- **Get info on any file or folder**: right-click → Get info opens the info panel on it; for a
  folder it counts straight away how big it is and how many files and folders it holds ("at
  least" when it is very large). On a sleeping disk it says so and offers "Count anyway", which
  asks before waking the disk.

- **Encrypted folders are harder to get wrong**: the password field has a visible label and Enter
  unlocks; the state reads "Unlocked" and the button "Unlock"; adding a folder back has its own
  fields. The recovery key gets the focus, Copy says whether it worked, it can be downloaded as a
  file, leaving the page while it shows asks first, and "I have saved it" asks once more.
  "Take off ZettNAS" is now "Remove from the list" and asks first. Names can be in any language
  ("Fotos Großeltern", "家庭照片"), and the message for a server without the tool is plain (NUX-11).

- **Each account sees what it can use**: on phones, kids, guests and family accounts no longer get
  tiles for Users, Storage, Backup, Apps, Network or AI settings that would only say "no
  permission". The Overview leaves out chores only the manager can do, and for a problem someone
  can't fix it says "Tell the person who manages ZettNAS" instead of an Open button (NUX-5).
- **Mission Control's sidebar by role too**: Storage, Shares, Backup, Apps, Virtual machines, AI,
  Users, Network, Power, Hardware and Activity show only for accounts that can use them (NUX-5).
- **Spotlight too**: commands such as spinning drives down, fan modes, pool snapshots, emptying the
  Recycle Bin or isolating an app show only for accounts allowed to run them (NUX-5).

- **Your clock everywhere**: file dates, a backup's last run, the activity log and every other
  time on screen now use your own time zone and 12/24-hour choice, as the desktop clock does.
  The sign-in hours note says which zone "server time" is and what time it is there (NUX-10).
- **One list of time zones, in your language**: Settings and the setup wizard offer the same full
  list, with city and zone names and times in your language (NUX-22).
- **The time-zone card works by keyboard**: arrow keys move through the zones and Enter picks
  one, 12 h / 24 h is a choice you can tab to, every label is translated, and the discard button
  now puts back what was saved; it is called "Discard changes" (NUX-8).
- **The File Explorer's right-click menu works by keyboard and in your language**: Shift+F10 or
  the menu key opens it with focus inside, arrow keys move, Enter picks and focus goes back where
  it was; every entry is translated, shortcuts show Ctrl or ⌘ to match your computer, and
  "Move to Trash" is now "Move to the Recycle Bin". Column headers sort with Enter and tell
  screen readers how the folder is sorted (NUX-7).

- **The Recycle Bin says where things came from**: in the bin, each item shows the folder it was
  deleted from and when it was deleted; a bar says items stay 30 days, and people who may empty
  the bins get "Empty all Recycle Bins", which asks for a typed word since it covers every share
  (NUX-17).
- **Plain service names on the Overview**: "The drive health check service has stopped
  responding" instead of an internal name, a readable sentence for anything new, and each Open
  button says what it opens to screen readers; the alert by phone or email uses the same names
  (NUX-19).
- **Cards that fail to load offer Retry**: encrypted folders, the family filter, camera alerts
  and two-way sync say what went wrong and offer Try again; check results are read out by screen
  readers, and each person's Save button names them (NUX-14).
- **Readable confirm buttons**: the buttons and title in confirmation dialogs now meet contrast
  in light and dark themes (NUX-16).
- **Installing an app in plain words**: the install dialog talks about apps, not containers, in
  every language, and replacing an app that is already there asks first, naming it (NUX-13).
- **Two-way sync shows what it would delete**: before you turn a sync on, the preview lists the
  files it would delete on each side, and Forget asks first, as it does for off-site backups
  (NUX-23).
- **Compression choices say what they do**: Recommended (zstd), Fastest (lz4) or Off; the dialog
  takes the keyboard focus, keeps Tab inside and gives focus back when it closes (NUX-21).

- **"Are you sure?" in your language**: the confirmation before deleting a pool, share, account
  or snapshot, rolling back, restarting, updating or emptying the Recycle Bin is now asked in
  each of the five languages, as a question with its own title and button, and red when it
  deletes or erases. Spotlight's and the activity log's confirmations are translated too (NUX-2).

- **Errors name the real cause in every language**: a wrong encrypted-folder password, a busy
  folder, a backup that is already running and similar cases now say so in your language,
  instead of a guess from the kind of error ("choose another name") (NUX-1).
- **Your clock is yours**: changing your own time zone no longer changes the server's by
  default; the box for that is now unticked (NUX-9).
- **Healthy is green in every theme**: the Crimson theme showed healthy drives and running apps
  in red, and other accent themes in purple, blue or amber; the healthy colour now stays green
  everywhere, on the front screen too (NUX-4).
- **An office suite in the App Catalog**: "Office suite (Nextcloud + Collabora)" installs
  Nextcloud with Collabora's built-in office server, so documents, spreadsheets and
  presentations open and are edited in the browser, by several people at once. The family signs
  in with their ZettNAS accounts: Nextcloud asks ZettNAS's WebDAV to check each password. ZettNAS
  finishes the set-up itself after the app starts (Nextcloud's address, the sign-in, the office
  server, a large download), and names any step that didn't finish. Built-in apps can now
  carry such steps; community templates can't (COMP-15).
- **Put an app's files on a share when you install it**: the install dialog now has **Keep on a
  share** for the folders an app keeps your files in, such as Syncthing's synced folders,
  Nextcloud's files, Navidrome's music, Jellyfin's or Plex's media and Immich's or PhotoPrism's
  photos. Pick a share and the app works on it directly, so the files sit with the rest, show in
  Files and SMB and are in the backups; they stay there if the app is removed. Settings and
  caches stay in the app's own folder, a share is never re-owned for the app, Jellyfin's media
  library is mounted read-only, and only built-in apps can ask for a share (FEAT-06).
- **Filter the kids' devices**: with AdGuard Home from the App Catalog answering your network's
  DNS, Users -> Filter the kids' devices gives a family account's phones and tablets parental
  control, safe search and safe browsing, and blocks the services you pick (TikTok, YouTube,
  Roblox and more). Everyone else is unchanged.

- **Camera alerts from Frigate**: Frigate NVR in the App Catalog records your cameras and finds
  people, cars and pets on the Intel iGPU (OpenVINO). Under Notifications -> Camera alerts,
  ZettNAS can send what it sees through your alert channels: which objects, which cameras, how
  sure, and a quiet time per camera so one visitor is one alert. Alerts about cameras can be
  routed to your own phone under My alerts.

- **Sort a folder from its right-click menu**: right-click empty space in a folder and choose
  Sort by Name, Size, Type or Date modified, ascending or descending, in list and icon view.

- **Drive Health, expanded**: a line about all drives (total space, the warmest and the oldest,
  how many sleep); **About this drive** with its type, size, connection, firmware, how often
  it was switched on, how much was written to it, and how long it has run; for NVMe drives the
  share of rated writes used and, once it has moved for a week, about how many years are left
  at that pace; a note when a hard drive is past the five years most are built for; **History
  (30 days)** with temperature and every error counter that moved, drawn from the stored
  readings so no sleeping drive is woken; the automatic self-test schedule; and **Save a
  report**, a CSV of every drive for your records or a warranty claim.
- **Two-way sync with the cloud**: Backup → Two-way sync keeps a folder here and a cloud folder
  the same both ways (rclone bisync). A file changed on both sides is kept twice
  (`name..path1` and `name..path2`) instead of one overwriting the other. Nothing runs until you
  have seen its preview, a dry run listing what goes each way, what is deleted and what is kept
  twice; the first run only copies. A run that would delete more than a quarter of the files
  stops and asks again, and syncs wait while the ransomware guard has frozen writes or the
  folder's disk sleeps (FEAT-06).
- **Space limits that hold everywhere**: a person's or a share's limit is now set on the
  filesystem itself where it can be (a btrfs subvolume's quota group, a ZFS dataset's refquota,
  an XFS project quota), so it holds over SMB, NFS and WebDAV too; on ZFS each person's home
  becomes its own dataset when the homes folder is one. Changing a limit later now reaches the
  filesystem (it used to change only the account). People shows "held by the disk" or "checked
  on uploads only" next to each limit. The image gains xfsprogs (FEAT-10, REL-19).
- **A UPS for the whole family**: turn on the NUT server in the UPS settings and the PCs at home
  (upsmon, WinNUT or any NUT client) watch the UPS ZettNAS reads and shut down when the battery
  runs low. When ZettNAS starts its own low-battery shutdown it raises the forced-shutdown flag
  and gives them up to 15 seconds to go first. Only the home network is answered, sign-in takes
  a monitor user and a generated password, and nothing can be switched from a PC (FEAT-11).
- **Plug in a USB disk, one touch**: when a USB disk is plugged in, ZettNAS offers to bring the
  off-site backups on it up to date, or to import the photos and videos of a camera or phone disk
  into dated folders with the card reader's verified copy; it can also back up to such a disk by
  itself as soon as it appears (FEAT-07).
- **A locked cloud copy**: an off-site backup to a cloud bucket with Object Lock (Backblaze B2
  File Lock, Wasabi, Amazon S3 or another S3 service) takes the bucket's lock period. ZettNAS
  then never prunes versions inside it, **Check the lock** asks the provider whether the bucket
  really locks each copy (mode and days; nothing is written), and the list shows **Cloud copy
  locked until** the date the newest copy's lock ends. A delete, even with this NAS's keys, only
  hides a locked version. Setup in BACKUP_GUIDE.md (FEAT-03, COMP-09).
- **Codes, numbers and quoted phrases find the right file**: a search with an invoice number,
  a serial, an order number, a version like v2.3.10 or a phrase in quotes ("…", „…“, «…», 「…」)
  now lets keyword matching lead, and a file holding that exact text ranks first; v2.3.1 no longer
  matches v2.3.10. A new test set of 30 such questions over near-identical files puts the right
  file first in 30 of 30 (27 before); the other test sets are unchanged (AI-12).
- **Answers that stick to your files**: when fewer than half of an answer's facts are backed by
  the documents it cites, Ask Zetty asks the model once more to answer only from them and say
  what they don't contain, and keeps whichever answer is better supported. The list under an
  answer is now called **Sources**, not "Verified Citations", and web results are "found", not
  "verified" (AI-28).
- **An honest model catalog**: the "built-in CLIP + MiniLM NPU engine" is gone (nothing ran it),
  as are the guessed speeds and power figures and the "NPU" labels on models that run in Ollama,
  which never uses the NPU. Every model shows its licence, with research-only licences marked
  "Not for commercial use", and which hardware it suits (CPU, integrated GPU, NPU, discrete GPU).
  The device a chat ran on now comes from the AI server: the GPU memory Ollama reports, or the
  device OpenVINO Model Server was started with; when it doesn't say, ZettNAS says "not
  reported" instead of guessing from the model's name (AI-29). The default model is unchanged.
- **Compression per share**: a share card's **Compression** button shows what the share's data
  really uses and, on ZFS, how much it saves, and changes it for data written from then on
  (zstd, lz4 or gzip on ZFS; zstd, lzo or zlib on btrfs). A ZFS share must be its own dataset,
  so one change can't reach other shares; a sleeping disk is not woken to read a folder's setting;
  where Unraid or TrueNAS manages the storage, the setting is shown and changed there. Pool rows
  now show the compression read from the pool instead of assuming zstd (FEAT-15).
- **Use from anywhere**: a card in Network → Tailscale & WireGuard joins Tailscale, or a
  Headscale server of your own (no account anywhere), with the sign-in link as a QR code. Then
  **Turn on HTTPS** gives ZettNAS and Immich https addresses under the node's MagicDNS name,
  and a second QR code opens ZettNAS on the phone. Nothing is opened on the router. A Headscale
  address is kept on every later sign-in. docs/REMOTE_ACCESS.md (COMP-01).
- **Be a friend's off-site backup**: the App Catalog has a backup target, an append-only restic
  REST server where another NAS or a friend's computer can add encrypted versions but never
  delete them, one private folder per account. Off-site backups can now go to such a server
  (`rest:http://…`), with the server's password kept encrypted on this NAS and in the recovery
  kit; when the server refuses to prune, ZettNAS stops asking and says the versions stay there
  (FEAT-08).
- **Sign-in hours for kids**: an administrator can give a kid's or guest's account the days and
  times it may be used, for example Monday to Friday 07:00 to 20:00 (server time). Outside them
  the person can't sign in and an open session pauses until the hours start again; spans past
  midnight work, and accounts that manage people can't be limited (COMP-13).
- **Private search first**: the README and the setup wizard's welcome now lead with what sets
  ZettNAS apart: finding files by what is in them, on your own server, with no account and no
  subscription. Two new pages: **Search quality** (docs/SEARCH_QUALITY.md), generated from the
  public test set's scores so it can't drift, and **Safe AI** (docs/SAFE_AI.md), what Ask Zetty
  and MCP clients may and may not do, each point tied to a test (COMP-04, COMP-05, COMP-16).
- **Stable once a month**: the Stable channel now updates on the first Tuesday of each month,
  with the newest release that has had its seven days on beta; security fixes still go out at
  once (COMP-10).
- **Lists drawn by the design system**: the people, sign-in and backup lists use shared table, tag
  and state classes instead of about 90 inline styles, checked against before-and-after screenshots
  in both themes; `!important` is now held per CSS file and the use of the UI primitives may only
  grow (UX-32).
- **Tested by keyboard and in German**: CI now adds a person, signs in with a recovery code, opens a
  folder in Files and brings a deleted file back, all by keyboard alone, and fails when the German
  sign-in, People or Backups screens show English at tablet or phone width (UX-38).
- **One voice per language**: German says "Sie", French "vous", Spanish "tú" and Chinese "你"
  everywhere (32 German and 32 Chinese strings changed), and the translation lint keeps it so.
  Counts like "1 files" have plural rules in every language, the weather is described in your
  language, and new strings may not add `toFixed()` numbers or emoji. docs/TRANSLATING.md is the
  style guide (UX-35).
- **One place for each job**: the time zone and 12/24-hour clock are set only in Settings → Time and
  language, and the desktop clock, the front screen's clock and (for an administrator, unless
  unticked) the server follow it; the hardware drawer shows the clock and links there. People,
  where you're signed in and two-step sign-in are one page instead of tabs inside a tab. A new
  backup job asks what, then where to, then when. The photos (Immich) card sends you to Backups to
  back up a phone (UX-25).
- **Sign-in, people and backups in your language**: the sign-in and two-step screens, the lock
  screen, the people list and its dialogs, and the backup pane are translated in full, in plainer
  words (UX-21). The translation lint now also sees text between tags, ALL-CAPS labels and text
  around `${}`, and holds every file to its own count, so translating one screen can't hide new
  English in another.
- **Plainer names**: the management window is called Settings, the product ZettNAS (no more "Mission
  Control" or "Workbench"), and roles have one set of names everywhere (Administrator, Family member,
  Viewer and so on, without emoji); drive temperatures, the network dial and the UPS gauge on the
  desktop are behind Advanced (UX-24).
- **Colours that mean the same in every theme**: OK, warning and critical stay green, amber and red
  in the accent themes (Crimson's OK was pink next to its red); Sapphire's grey text is readable on
  its cards; the light theme lightens a dark wallpaper; Windows high-contrast mode keeps focus
  rings and status dots visible (UX-33).
- **Errors in your language**: in German, French, Spanish or Chinese an error now says what happened in
  that language, with the server's own words under "Details" (UX-22).
- **Toasts you can read**: errors stay until you close them, other messages wait while the pointer or
  keyboard is on them, and Ctrl/Cmd+Z takes the newest Undo offer (UX-27).
- **Quieter screen readers**: status panels that refresh on a timer (Overview, jobs, transfers, drive
  health, the phone launcher) announce a short sentence only when something changes (UX-28).
- **Keyboard**: Shift+F10 or the Menu key opens the focused item's menu; Spotlight is a proper search
  list for screen readers; File Explorer's places are reachable by keyboard and named for your server
  (no Unraid paths elsewhere); Mission Control no longer traps Tab, and Esc in a text field leaves the
  field before it closes anything; dialogs that must be answered can't be minimised; Enter fires a
  button once; the setup wizard moves focus to each step and says which (UX-29, 30, 31, 34).
- **Phones and tablets**: the Alerts tab shows what needs attention (with the activity log one tap
  away); Back in Files goes back a folder first; the browser's Back closes windows at 601-768 px too;
  every layout uses the same three widths (600, 768, 1024 px) (UX-37). The LCD replica's small text
  is the real screen's size, documented as such (UX-36).

#### AI

- **Web pages the assistant reads mid-answer are listed as its sources** (NAI-4): when Ask Zetty
  searches the web while working out an answer, those pages now appear under the answer with the
  ones found up front, each once, and the [n] markers point at them.

- **The AI search test can't flatter the ranking** (NAI-9): questions are held out by file, not
  one by one, so no held-out file is asked about in the questions used for tuning. A new hard mode
  (`run_eval --neutral-names --hard-distractors`) indexes the test files under names that say
  nothing (Scan_0001.md, Document (7).csv) beside three near-topic files each, in the same
  language and folder; with the built-in vectors the right file comes first for 0.675 of
  same-language questions there, against 0.84 normally. Each commit checks that figure
  (tests/rag_eval/baseline_hard.json) and the nightly runs the hard mode with EmbeddingGemma.

- **Searches for "Scan(1)" or "Berlin -> Paris" aren't treated as code**: copy-numbered file names,
  arrows and lists no longer switch search to its code mode, which found worse matches; real code
  still does (NAI-15).

- **Other apps take their turn after the family**: Paperless, Home Assistant and other apps using
  "AI for apps" now wait behind people's chats and searches on the GPU, and each app key runs
  one request at a time; a second one gets "busy, try again" (NAI-13).
- **Search keeps its speed with less memory**: the search connection stays warm as long as people
  keep searching and is closed after ten quiet minutes, which frees its cache (NAI-8).
- **No needless night-long re-embed**: an index that only had keyword vectors before an embedder
  was turned on, or one that was emptied, is no longer re-embedded at night for nothing (NAI-14).

- **The first search after a quiet spell doesn't hang**: when the AI pack had stopped for
  idling, a search could wait up to three minutes for it. It now waits only a few seconds,
  shows "AI search is warming up" with word matches meanwhile, and the next search uses the
  model as soon as it is ready (NAI-1).
- **Zetty's tools behave**: a container action it proposes always shows its Confirm button,
  asking about two places gets two answers, and after reading files or web pages it can't call
  more tools in the same answer (NAI-4, NAI-5, NAI-6).
- **Your files stay in the house when Zetty may use the web**: after reading your files it searches
  the web only when you asked it to, and it looks up the weather only for a place you named
  (NAI-2, NAI-3).
- **AI switches hold over MCP too**: an AI assistant connected over MCP can't search the files of
  someone whose AI search is turned off, and its requests appear in the AI request log; apps
  using "AI for apps" get answers of bounded length (NAI-12, NAI-13).
- **The nightly re-embed keeps to the night**: it stops at the end of its hours and goes on the
  next night, and a re-embed you start from AI settings takes over (NAI-7).

- **Search finds the right file more often, and faster**: compared with DigUp, which uses the
  same EmbeddingGemma 2, three things held our results back and are fixed. Each piece of a
  document was embedded together with a "[Folder: .. | Doc: ..]" label, which made them all look
  alike; questions with words like "where", "from" or "let" were treated as code; and a bonus
  for word fragments decided the order of close results. Now a piece is embedded as its title
  and its own text, only real code is treated as code, and the query's words count beside the
  meaning. On the test files with 2,000 extra ones, the right file came first 95% of the time
  (89% before) for questions in the file's language and 87% (70%) across languages. An
  existing index is re-embedded once, at night, from the index alone without waking a disk.
  Searches also take about a third of the time: they keep one connection to the encrypted index
  warm and rank keyword matches before filtering them.

- **Photo search by meaning without Immich**: with contrib/openvino-clip (SigLIP 2 on the iGPU) set in AI
  settings, every photo gets an image vector from its stored thumbnail (no disk wakes, only while the
  server is idle), and searches find photos by what they show, in any language SigLIP 2 learned.
- **Private AI pack**: one click in the app catalog (or AI settings) installs an OpenVINO Model Server
  for chat and search on the Intel GPU, with models chosen for the box's memory, a memory
  limit and no open port. It stops after the idle time and starts again on the next question.
  "Use it for chat and search" switches ZettNAS over and re-indexes; containers you built yourself
  are never touched.
- **Zetty shows your Immich photos**: a photo question in chat ("photos of the beach last summer")
  also brings the photos Immich's smart search finds, for people who connected their Immich.
- **Voice memos and videos you can search by what is said**: with a Whisper speech server set
  (`transcribe_endpoint` in AI settings, any server that speaks OpenAI's audio API, such as an
  OpenVINO Model Server on the iGPU), audio files are indexed with their transcripts; videos too
  with `transcribe_video`. Files over `transcribe_max_minutes` (30) keep their name only. Off until
  a server is set.
- **AI for apps**: Paperless-ngx, Open WebUI, Home Assistant and other apps that speak the OpenAI API
  can use the server's own chat model and embedder at `/api/v1/ai/openai`, each with its own key
  (`POST /api/v1/ai/apps/keys`, which also returns that app's settings filled in). A key can do
  nothing else, requests take their turn on the GPU like a chat reply, and the owner's AI switch
  still applies.
- **Embedding server for the Intel GPU, locked down**: contrib/openvino-embed exports int8 weights by
  default, runs on the app's Docker network without a published port, and can require a token
  (`TOKEN` on the server, `EMBEDDING_TOKEN` on ZettNAS).

#### Performance

- **The first seconds download a third less** (NPERF-5): an unchanged compressed file is now
  answered with "not modified"; before, the icon sprite was sent whole up to eight times a load.
  The chassis photos were 1,005 pixels wide for an icon shown at 75; they are 320 now (the D6U
  photo 169 kB -> 10 kB). The sign-in page went from 561 to 382 kB, and an E2E check keeps it
  and the 10 s after signing in within a byte budget.

- **Ruff's async checks are on** (NPERF-3): a blocking open, sleep or subprocess call in an async
  route now fails the lint. The three there were moved off the event loop: the ISO upload's file
  open and format check, and starting rclone's sign-in helper.

- **Phones and the sign-in screen load less**: Mission Control, the File Explorer, the settings
  drawer and the users code are fetched ahead of use only for someone signed in at the desktop.
  The sign-in screen, the phone layout, the front screen and a VM console page no longer download
  about 250 kB they don't show; any window still opens at once when asked for (NPERF-5).

- **A slow disk no longer freezes the whole app**: checking someone's rights to a path, the File
  Explorer's activity log, joining a chunked upload, signing in through a proxy and compressing a
  big answer now run beside the app's main loop instead of on it, so one folder on a disk that is
  spinning up doesn't hold every other page and the live updates. The address block-list is read
  at most once a second and no longer rewritten on a request (NPERF-3).

- **The nightly idle check sees short tools**: the app counts every process it starts, and which
  part of it started it (in /api/metrics), and the hardware check counts their CPU too. CPU,
  started processes and memory are now a hard gate instead of a warning (NPERF-1).

- **Faster downloads and streams**: the security headers, sign-in check and request id no
  longer pass every chunk of a download, video or live stream through three extra steps
  (NPERF-4).

- **Quieter when idle**: the storage alert check writes its state only when something changed
  (it used to write every five minutes), and with no app running ZettNAS asks Docker for app
  stats once a minute instead of every five seconds, at once when you open Apps (NPERF-6).
- **The monthly check doesn't ask every minute**: in the hour pool checks may start, each pool is
  asked once whether its check is due, instead of every minute (NPERF-6).

- **A memory warning instead of a limit**: ZettNAS warns when it uses more than `APP_MEMORY_WARN_MB`
  (1536 MB; virtual machines not counted). No memory limit is set by default, since Docker kills a
  container at its limit; docs/INSTALLATION.md recommends values for those who want one.

- **Less work when no UPS is connected**: without a UPS set up, ZettNAS looks for one after 1, 5 and
  then every 15 minutes instead of every 10 seconds (and at once when a USB device is plugged in or
  the Power page is open).
- **Quieter when idle**: the backup scheduler, the event log, the health check, thumbnails and the
  built-in LCD renderer wake and write far less often while nothing changes.
- **Faster AI search on a big library**: searches score candidates faster and find the newest files
  through an index, and the AI index is tidied up once a night while nobody chats.
- **Idle budgets for the whole container**: the nightly hardware check counts every process in the
  app's container and the processes it starts; every pull request now runs one idle minute.
- **Disks can sleep by default**: a spinning disk with no I/O for 10 minutes has its SMART data read
  every 30 minutes instead of every 45 seconds (SMART_IDLE_ADAPTIVE is now on), and NVMe disks are
  read every 60 seconds instead of 15. Set SMART_IDLE_ADAPTIVE=0 or SMART_POLL_NVME=15 for the old
  behaviour.
- **A dark front panel stays asleep**: while the LCD is off it no longer wakes for every stats
  sample, and updating drops LCD_FPS=10 (the old default) so the current default of 5 applies.
- **Lighter start in other languages**: the web app no longer downloads the English strings
  alongside German, French, Spanish or Chinese; it fetches them only if a string is missing.
  The desktop widgets load right after the first paint instead of with it, the Users pane's code
  and the setup wizard only when they are opened. The stylesheets of the VM windows, the file
  explorer, the viewer, and Mission Control's UPS, AI and duplicates panes load with them too.
- **Smaller amd64 image, faster first page**: the amd64 image no longer carries QEMU's ARM
  emulators (virtual machines use the x86 one), the AI index opens beside startup instead of
  before the first answer, and CI checks the image's size and how fast it answers.
- **File search that doesn't wake disks**: searching by name uses the AI index for a folder on a
  sleeping disk instead of walking it, and says when results may be incomplete. Answers are
  compressed, and very large folder sizes stop at a limit and say "at least".

#### Fixes

- **A kid's sign-in hours show when you edit them again**: the list of people didn't carry the
  hours, so the edit dialog showed them as off although they were still enforced. Kid and Guest
  are also named in the person's language in the list, like the other roles.

- **The console's light bar shows what the real one does**: it showed the saved light settings,
  read once when the settings drawer loaded. The stats now say what the bar is showing (your
  settings, or an alert, a copy, a warning or the night taking it over), and the picture follows
  them, including changes made on another device. A theme change no longer resets it to green.

- **A blocked address shows properly in the activity log**: the entry had its level, title and
  message swapped, so it read "warning" with the reason as its title.

- **The LCD badge no longer says 10 FPS**: the LCD has run at 5 FPS since PERF-20; the badge now
  says "active".

- **The memory sampler never fails a stats tick**: a history database without its table is
  skipped and logged, not raised.

- **The nightly AI answers check uses the model ZettNAS ships** (NAI-10): Ollama's `qwen3:4b` tag
  now means a newer model that always reasons at length before answering, which made the
  nightly answers job run past its 5.5-hour limit. It now pulls `qwen3:4b-q4_K_M`, the original
  Qwen3-4B with thinking off, as ZettNAS runs it, pinned by digest.

- **Rolling back a share takes seconds, and older shares can get snapshots** (NREL-7, NREL-5):
  on plain Linux, a share that is a btrfs subvolume is rolled back by putting a clone of the
  snapshot in its place, with no copying and no free space needed (the Recycle Bin and encrypted
  folders carried over as they are now); other shares are copied back as before. A scheduled share
  that is still a plain folder says its snapshots can't work and offers "Make it snapshot-ready",
  which moves its files into a subvolume of the same name as a job.

- **Snapshots and quotas work for new shares on plain Linux** (NREL-5): on a btrfs pool a new
  share is made as a btrfs subvolume, not a plain folder, so its hourly snapshots and its quota
  stop failing; snapshots are offered only when the pool really is btrfs, not whenever the btrfs
  tools are installed. Shares made before stay folders for now.

- **Rolling a share back is safer** (NREL-7): the Recycle Bin and encrypted folders are no longer
  deleted by a rollback; it refuses while an encrypted folder in that share is open, and when the
  copy needs more space than is free (the snapshot of the current state keeps the old data); and
  the copy runs as a job with progress in the Jobs centre instead of inside the request, which
  timed out on big shares while the rollback carried on.

- **The nightly AI checks use pinned models**: embeddinggemma and qwen3:4b are checked against
  the builds the baselines were recorded with (tests/rag_eval/models.json). An upstream rebuild
  behind the same name now fails the pull, saying so, instead of showing up as a quality drop,
  and the job summary lists the models used (NAI-10).

- **Ask Zetty no longer shows a model's thinking as its answer**: models whose chat template
  starts the thinking itself (the Qwen3 thinking models Ollama serves as qwen3:4b) send their
  reasoning with only a closing `</think>`. That text was shown, streamed and saved as the
  answer; it is now the reasoning, taken back from the live answer if it was already streamed.
  The nightly answers check scores the answer the person sees, without the reasoning (NAI-10).

- **A typo in two settings no longer stops ZettNAS from starting**: ZETTNAS_AUDIT_RETENTION_DAYS
  and ZETTNAS_GIL_SWITCH_SECS are declared with the other settings, so a value that can't be used
  keeps its default with a warning, and both are in docs/CONFIGURATION.md (NARC-8).

- **One answer to "is this disk asleep?"**: the AI index, the File Explorer, Drive Health, the
  wake confirmation and the ransomware guard now ask the same way, with one rule and one shared
  10-second memory, so two features no longer start two checks of the same disk. A disk that
  can't be opened is no longer taken for a sleeping one by the AI index's check (NARC-2).

- **Opening a folder asks before waking a sleeping disk**: when the disk holding a folder is
  asleep, the File Explorer (and folder pickers) ask "Open … ? Its disk is asleep" before listing
  it, since listing it spins the disk up. Saying no shows "This folder's disk is asleep" with a
  "Wake it and open" button. Folders on the cache or SSDs open at once, as before.
- **The dark front screen sleeps too**: while the LCD is off it waits until the next minute
  instead of checking every second, and while lit but unchanged it checks once a second instead
  of five times (NPERF-2).

- **Interrupted uploads don't leave hidden folders behind**: the parts of a large upload that an
  update, a crash or a closed laptop cut off are removed from the share within the hour after
  ZettNAS starts again (or after a day), never from a disk that is asleep (NARC-9).
- **A slow server can't hold up snapshots**: camera alerts, two-way sync, alert retries and the
  daily digest run on their own, so Frigate, the cloud or a mail server being slow or offline no
  longer delays snapshots and drive tests; one that hangs is named in the log (NPERF-7).

- **The Recycle Bin lets sleeping disks sleep**: a bin on a disk that is asleep is no longer read
  or emptied when you delete something or open the Recycle Bin; it says how many bins wait and
  shows them once the disk is awake (NREL-16).
- **No gap when a copy job becomes an off-site backup**: the old copy job keeps running until
  the new backup has its first good version, so a failed first run leaves the folder protected
  (NREL-19).
- **A new version won't change your data without a way back**: if the safety copy of the data
  folder fails when a new image starts (a full disk, say), ZettNAS stops before it changes any
  database and says why, so the previous image still works. ZETTNAS_START_WITHOUT_SNAPSHOT=1
  starts it anyway (NREL-19).

- **Updates wait for running work**: an update now says what it would cut off, such as a
  backup, a restore or a sync, or an open encrypted folder, and goes ahead only if you choose to
  (NREL-14).
- **Apps come back after a power cut**: the apps ZettNAS stopped when the UPS ran low now start
  again when the power returns, or when the server starts up again (NREL-10).
- **Nothing stays paused after a restart**: an app or VM paused for its backup is resumed if
  ZettNAS restarted in the middle (NREL-17).
- **Snapshot names never clash**: scheduled snapshots are named in UTC, so the hour that repeats
  when the clocks go back no longer makes one fail (NREL-15).
- **A stuck background service sends an alert**, once a day, instead of only showing on the
  Overview (NREL-18).

- **No backup into thin air**: a backup to a USB disk that isn't plugged in now fails with
  "the disk isn't connected" instead of writing into the container, where it would be lost
  (NREL-11).

- **A database that can't be opened is left alone**: at start, ZettNAS took a database it
  couldn't open (for example after a permission change) for a damaged one and replaced it with an
  older copy, or an empty one, which could reopen the setup wizard. It now leaves it as it is
  and says so (NREL-9).
- **No snapshot schedules that can only fail**: on Unraid and other hosts that keep snapshots
  themselves, ZettNAS no longer says it can take them, so the Security Advisor stops asking for
  them and its fix stops making schedules that fail every hour (NREL-6).
- **No false "fixed" for storage problems**: when reading the pools failed for a moment,
  every open storage problem was announced as fixed; it now stays, and reads that keep failing
  send one warning instead (NREL-8).
- **A first two-way sync keeps the newer files**: the first run (and one after it lost track)
  could overwrite newer files in the cloud with this NAS's copies; it now copies the newer
  version of each file both ways first (NREL-12).
- **Deleting from a USB disk doesn't copy it first**: the item goes to a Recycle Bin on its own
  disk; before, it was copied to another one and then deleted (NREL-13).
- **Two-way syncs with similar names stay apart**: a second pair whose name gave the same id
  (two names in Chinese, say) quietly replaced the first; it now gets its own (NUX-6).

- **A drive that stops answering is no longer shown as asleep**: when smartctl couldn't open a
  drive or it didn't identify itself, ZettNAS took it for a sleeping drive and stayed quiet. It
  is now a warning on the Overview and in the event log, since the drive may be failing or
  unplugged (NARC-1).
- **Encrypted folders leave no traces**: previews of their pictures are no longer kept in
  the thumbnail cache, the file activity log names only the folder, and the AI index never
  reads them (NSEC-3).

- **No made-up photo counts**: the media status no longer reports face, place, album and
  object counts, which were guessed from the number of photos; it reports what the index
  really holds (NFEAT-9).

- **ZettNAS's own searches find files again**: the identity ZettNAS uses for its own work
  lacked one permission question the final access check asks, so every result it searched for
  was refused and it found nothing. People's searches were not affected.
- **Your own time zone, on every device**: the clock follows your browser's time zone unless
  you pick one in Settings -> Time and language, and your choice is kept on your account, so
  another computer or phone shows the same. Picking a zone no longer moves the front screen's
  clock for everyone: that, and the server's zone, change only when an administrator leaves
  "Also the server and the front screen" ticked. A server that has no time zone takes the
  first administrator's browser zone when they sign in, so night work runs at their night;
  a zone chosen in setup or Settings, or TZ from the container, is never replaced. A new front
  screen starts on the server's zone instead of New York's.
- **The Overview asks for the server's time zone**: on a server whose time zone was never set
  (an install from before the setup wizard asked, without TZ in the container), "night" was night
  in UTC, so the nightly backups, checks and the AI's re-index ran in the evening or the
  morning for most families. The Overview now says so, and Open goes to the time zone, where
  an administrator can use the same zone for the server.

- **Apps from the catalog get their starter files**: Caddy, the nginx web server and Glance
  were installed without the Caddyfile, start page or config they come with; they get them now.

- **The Recycle Bin shows everything you deleted**: each shared folder keeps its own Recycle
  Bin, but the File Explorer's Recycle Bin only showed the top one, so a file deleted inside a
  share was kept but couldn't be found there. It now lists the deleted items of every share you
  can open, newest first, and right-click -> Restore puts one back where it was.

- **Deleting a file says which one**: the confirmation showed a raw template ("Move {count,
  plural, …} to the Recycle Bin?") instead of a sentence; it now names the file when one is
  selected, counts several, and says when items in the Recycle Bin will be deleted for good.
  The download, search, copy, cut and upload messages show their numbers again too.

- **The calendar widget fits again**: the month and its arrows no longer cover the country
  badge and the title, the word "Calendar" makes room when the widget is too narrow for it,
  and a long holiday name ends in "…" instead of being cut off at both ends.

- **An API description you can build on**: `/openapi.json` now has the one error body every
  failure returns, the bearer token, token header and session cookie, which operations are public,
  the scopes each one needs (`x-required-scopes`), and the 401, 403, 404, 422 and 429 answers with
  their limits (`x-rate-limit`). The endpoint list in docs/API.md is generated from it, so it lists
  all 594 operations with the access they really need (ARC-25).
- **Type-checked frontend, as a ratchet**: TypeScript now checks the frontend's JavaScript in CI
  (`npm run lint:types`); each file is held to today's number of type errors, so new code can't
  add more (ARC-31).
- **Errors handled in the open**: the 300 places that knowingly carry on after an error call
  `ignored()` directly instead of relying on a patched logger; a request's correlation ID is taken
  from the client only as a short plain token and follows the work the request starts in the
  background; new broad `except` clauses and f-string log calls are held to today's numbers
  (ARC-24).
- **Databases opened one way**: every database connects through one helper with one profile per
  database, and a database update that fails at startup now stops ZettNAS with instructions
  instead of carrying on with the old layout (ARC-30).
- **Architecture that can only get tidier**: a test holds the layering (core, hardware, services,
  api), imports of other modules' private names and function length to today's numbers, so new
  code can't add an upward import or another 300-line function (ARC-22, ARC-23).
- **Nothing waits forever**: short system commands (unmount, qemu-img, ledctl and others) give up
  after a time limit instead of holding a worker for good; the session check every request makes
  no longer runs on the event loop; and the pool for blocking requests has an explicit size,
  `SYNC_ROUTE_THREADS` (ARC-21).
- **CI that can't hang**: every CI job has a time limit, and the coverage floors rose to 80% of the
  backend and 62/60/53/49% of the frontend (lines, statements, functions, branches) (ARC-26).
- **Drive readings never written past each other**: the SMART readings, risk estimates, verdicts
  and running self-tests change only through locked helpers, and lists of them are copied before
  they are walked; the event log too. A test keeps any module from writing them directly (ARC-33).
- **The fan watchdog comes back after a reboot on Unraid**: the image no longer carries Unraid's
  "managed" label, which made Unraid stop every container run from it on purpose at shutdown and
  never start it again. The app keeps the label its Unraid template gave it across updates. A
  watchdog created by hand from an older image needs re-creating once (see docs/FAN_WATCHDOG.md).

#### AI

- **Photos get place names**: the town a photo was taken in is named offline from GeoNames' list
  of 34,000 towns; photos already indexed get theirs overnight.
- **AI checks closer to what you run**: the nightly AI check answers with Qwen3-4B, the chat model
  ZettNAS ships with, checks long, Office and scanned documents too, and fails when the first word
  of an answer takes much longer to arrive.
- **A smaller, equally exact vector index**: the AI search index keeps its vectors as int8, a
  quarter of the size; the full vectors are kept once and still decide the order of results.
  The existing index is converted once in the background, without reading your files.
- **Search speaks your household's languages**: questions in German, French, Spanish and Chinese
  are understood like English ones ("wie", "comment", "怎么" questions, colours and scenes such as
  "rotes Auto" or "海边"), Chinese, Japanese and Korean text is found by keyword too, and photo
  captions are written in the language most of your documents use (or the one you set).
- **Photos by date and place**: the date a photo was taken and where (from its EXIF, iPhone HEIC
  photos too) are read as it is indexed; older photos are read overnight on disks that are awake.
  Search has year and place filters, and "photos from Rome in June 2023" filters by itself. Zetty
  sees each photo's caption, date and place.
- **See your duplicates**: a Duplicates button next to the search filters shows every set of copies
  (photos that look the same, a resized copy included, and identical files), how much space they
  take, and lets you move a copy to the recycle bin; the last copy of a set stays.
- **Document tags you can trust, and Zetty uses them**: words that also mean something everyday
  ("Firma", "premium", "balance") no longer tag a file on their own; a labelled set in five languages
  checks every tag. Asking Zetty for "my bills from 2024" searches the bills of 2024. Browsing by a
  tag no longer claims the AI model didn't answer, and music files are found by title, artist,
  album and year.
- **Better chunks for search**: text is cut at sentence ends into pieces sized in tokens, so long
  PDF lines and Chinese or German text no longer make chunks that were cut off or too large to match
  well. Files learned before are re-made overnight (01:00 to 06:00), never while you chat and
  without waking a sleeping disk; until then they are found as before.
- **Moved, renamed and copied files aren't read again**: a file whose content is already in the
  index keeps what was learned from it when it moves, and a copy gets the same analysis without the
  AI model working on it again. Copies show as one search result that says where the others are, and
  /api/media/duplicates lists files kept more than once (photos that look the same included).
- **Large libraries are learned whole**: an indexing run that reaches its limit of files goes on
  from there next time (it began at the top again, so files past the first 100,000 were never
  learned), and files deleted or moved leave the index folder by folder, also on large libraries.
  The sync status says when the limit was reached. A file that can't be read again keeps what was
  learned from it before.
- **Answers start sooner and are said once**: a stuck embedding model costs a search at most six
  seconds and is then skipped for half a minute (it could stall one for 48); checking an answer
  against its sources is one batched call. When a model server drops mid-answer, the half answer
  is withdrawn before the fallback replies, and a question goes to two servers at most. A long
  question in German or French is no longer cut to fit: the weakest sources are dropped first.
  Ollama models answer without a long reasoning phase, within the same reply cap as others.
- **Search inside a folder finds its files**: the keyword matches are now chosen among the files you
  may open in the folder and with the tags you picked, not among all files and filtered after, and a
  small folder is searched file by file. Before, a folder search could miss its best match when many
  better keyword matches lay elsewhere.
- **The AI Configuration tab is grouped**: a Chatbot section (the model, where it runs, conversation
  history) and a Search & knowledge section (what ZettAI learns from and when, how it reads files,
  the embedding model, and Immich, moved here from the RAG tab).
- Search finds the best matches in large libraries (keyword hits are ranked before they are cut),
  photo search looks past the first 2,000 photos, and results say when the AI model didn't answer
  and only words matched.
- New and deleted files reach the index from SSDs and disks that never sleep (hourly and twice a
  day), not only when a sleeping disk wakes.
- Long document questions on a CPU fallback get their answer instead of timing out; follow-up
  questions about the same files start faster.
- **PDFs are read properly**: text from Word, LibreOffice, Chrome and macOS exports, including
  accents and Chinese, is now indexed (it was often indexed by file name only). Scanned PDFs still
  go to OCR.
- **"Ask Zetty about this" answers "what's in it?"** for a single file, in any language.
- **Document filters**: search can be narrowed by kind (bills, payslips, contracts, insurance,
  tax, medical, manuals, school, travel, home, car, recipes) and by year; older documents get
  their tags from the index without waking a disk.
- **Who may ask Zetty, per role**, with a 90-day request log that never stores the question
  text. Kids and guests are off by default.
- Each install measures the similarity cut-off of its own embedding model, and the GPU serves a
  chat reply before search, indexing and photo reading.

#### Drives

- **ext4 folders can carry a real quota where the tools are there** (FEAT-10): on an ext4 volume
  with project quotas (mounted with prjquota), a share's or home's limit is set with chattr and
  setquota, so SMB and NFS can't go past it either. The container image leaves those tools out
  for its size budget and says so; the standalone OS image is meant to carry them.

- **A folder share on a ZFS pool can be made snapshot-ready** (NREL-5): "Make it snapshot-ready"
  turns it into a dataset of its own with the same name and files, as it already did for btrfs.
  ZFS can't share blocks between datasets, so the files are copied and there must be room for
  them; any failure leaves the share as it was.

- **Shares on a ZFS pool get snapshots** (NREL-5): on plain Linux a new share on a ZFS pool is a
  dataset of its own, so the default hourly and daily snapshots work on it, as they do on btrfs.
  Its snapshots keep their ZettNAS names, show in Previous versions, and a locked one is held
  in ZFS, so not even root can destroy it before its date. A share that is a plain folder on a
  ZFS pool says why it can't be snapshotted. Rolling a ZFS share back copies the files back.

- **Drive Health**: every drive with a plain verdict (Healthy, Keep an eye on it, Replace soon,
  Replace now), the reason, what to do and a button that does it; self-tests with progress and
  history; in all five languages. It opens at once and never wakes a sleeping drive.
- **A sleeping drive is never woken without asking**: reading it now, starting a self-test,
  Locate, folder sizes and AI indexing that would spin a drive up show a confirmation first.
- **Drive alerts no longer repeat**: a drive's condition is alerted once when its verdict
  changes (with a daily reminder while it says "Replace now"), and temperature once per crossing.
- **Storage pools tell you when something is wrong**: a degraded pool, a disk out of the pool,
  disk errors, errors found by the last scrub or parity check, and a pool 85 % or 95 % full
  are alerted (once, daily while critical, and when fixed) and shown on the Overview. A weekly
  health report goes out on Sunday mornings (switch it off under Alerts).
- **What protects your data, in one list** (Backup page): backups, off-site backups, snapshot
  schedules and monthly pool checks, each fine, failed, late, run by the host or off; late and
  failed ones are alerted and shown on the Overview. A monthly check (scrub) runs where ZettNAS
  manages the pools: on by default for SSD pools; for spinning disks you switch it on and
  confirm that they spin up once a month. Unraid and TrueNAS keep running their own.

#### Security and privacy

- **AI clients on a short leash**: an API token can be limited to a few folders, and then
  searches and opens nothing else, even for an administrator. The token list shows when each
  token was last used, from where and by which AI client, with Revoke next to it; tokens used
  to show "never used" because use wasn't recorded. A new token comes with ready settings for
  Claude Code, Cursor and Claude Desktop (COMP-06).
- **File activity**: Settings → Security lists who deleted, moved, renamed, copied, restored or
  uploaded what, from the File Explorer or through the API, with the address and whether an API
  token did it. Search by file, person or action; entries are kept for 90 days (FEAT-12).
- **Sign-in hygiene**: "keep me signed in" now lasts as promised before a restart too; changing your
  own password can also revoke your API tokens; the 10,000 most common passwords are refused for
  people, invites, the admin password and SFTP accounts; failed WebDAV portal sign-ins now lock the
  account, the same counter direct WebDAV and SFTP use (SEC-36, SEC-34).
- **Secrets kept apart**: an unencrypted settings backup leaves out the secret key and the Web Push
  key (an encrypted one keeps them); the key can come from `SECRET_KEY_FILE` or a systemd
  credential instead of the data folder; the first sign-in password is no longer written to the
  log; and the front screen's token travels in a header, never in a URL (SEC-35).
- **Test switches can't weaken an install**: `TESTING`, `ZETTNAS_TEST_MODE` and `ZETTNAS_FAST_HASH`,
  which make password hashing fast, allow the default password and turn the Docker proxy off, now
  do nothing in the released image, whatever a container template sets (ARC-29).
- **No way around the Docker allow-list through dockhand**: redeploying a stack restarts its
  containers through ZettNAS's Docker proxy instead of running `docker compose` in dockhand in a
  folder that container labels could choose (SEC-25).
- **Security checks in CI**: every push now runs a dependency audit for Python (pip-audit) and npm,
  a secret scan (gitleaks) and CodeQL static analysis, and the build and release jobs no longer
  keep the checkout's credentials (ARC-32).
- **Fail closed**: an AI search that arrives without a signed-in person finds nothing instead of
  everything; an update to an older version is refused unless you ask for a revert; only the
  signature statement cosign makes counts as an image signature; stacks and Ask Zetty no longer
  fall back to the docker command line, so everything goes through the Docker allow-list (SEC-37).
- **App logos without third parties**: the app catalog's logos are fetched once by ZettNAS (only
  from the dashboard-icons set or GitHub, only small raster images) and served from the NAS, so
  opening the catalog no longer tells jsDelivr which apps you look at. PRIVACY.md now names every
  outside host, including Web Push and webhooks to your own network, and a test fails when the code
  gains one the page doesn't mention; THREAT_MODEL.md describes SFTP's own accounts (SEC-38).
- **Docs that match the code**: AGENTS.md's file tree and the paths and names in AGENTS.md,
  CONTRIBUTING.md and ARCHITECTURE.md are checked by a test; ADRs 0002 to 0005 record the
  decisions on storage tools, Recycle Bin retention, UPS shutdown and memory limits (ARC-27).
- **Your data, yours to take or erase**: everyone can download their chats, Zetty log and what
  search learned from their folder, or erase it; deleting an account erases it too.
- SFTP and WebDAV accounts and SMB shares can no longer reach ZettNAS's own data folder.
- Resetting another person's password, deleting them or inviting someone needs every right the
  role in question has; turning off two-factor sign-in needs the password and a code.
- Signing in with a recovery code works in every language.
- The app container no longer gets /dev/port, /dev/kmem or /dev/kmsg, and only the misc devices
  virtual machines and FUSE use; updates narrow the rules of existing installs.
- **Safer defaults for new installs**: people reach only their own folder and the shared folders
  they are given; new shares are private (no guest access, wrong passwords are refused); NFS
  exports reach this home network and map remote root to a normal user unless you choose
  otherwise; the Auditor role reads system status, not people's files or chats. The setup
  wizard gives the person it adds the folder it creates, and "Add a person" asks which shared
  folders they can open. Guest access and NFS for every host ask you to confirm first.
- **Upgrading changes nothing you rely on**: an existing install keeps its settings, and the
  Security Advisor lists each one that is looser than the new defaults with a one-click fix
  (it asks you to confirm first). API callers creating NFS exports for every host now send
  `nfs_allow_everyone: true`.
- Downloading someone else's data needs the right to manage accounts and a confirmation, and
  the person is told (on their own alert channel or by email). Public share links need write
  access to the folder; container logs need the containers right.
- Kids and guests no longer read hardware, UPS, fan, share-service and app-catalog details;
  every API read now needs a permission unless it is part of the desktop or their own account.
- **AI search and Ask Zetty are separate switches per role**, both enforced (grounded answers
  and folder summaries included). Kids and guests start with both off on new installs; upgraded
  installs keep AI search on for them and the Security Advisor offers to turn it off. The
  request log now says whether it was a chat, an answer or a search.
- **Zetty's web searches can't carry your files out**: it opens a web page only when you typed
  its address (exactly as you typed it), never one it made up, and opens none at all in a
  chat turn that read your files; it can still search.
- **Sign-in warnings (refused from the next release)**: the Security Advisor names single sign-on
  through an http:// provider, directory (LDAP) sign-in without encryption or certificate
  checks, and a sign-in proxy that can reach accounts it did not create. Single sign-on is now
  tied to the browser that started it.
- **The security log is private by design**: it records which Zetty tool ran, never what was
  asked; it keeps a year (ZETTNAS_AUDIT_RETENTION_DAYS); erasing someone replaces their name,
  address and browser with a pseudonym. Their data download now also holds their calendar
  notes, share links, favourites, phones, alert route and Immich link.
- The Security Advisor warns when network shares (SMB) let in people that share access keeps
  out, and when accounts with two-factor sign-in reach SMB with their password alone; the next
  release makes SMB follow share access and gives those accounts a separate SMB password.

#### Backups and power

- **PC backups for the whole house** (D15): UrBackup is in the App Catalog, so every PC is backed
  up to the NAS on a schedule, files and full disk images, and the backup guide shows how to add
  each PC and keep a second copy off-site.

- **Snapshots are on by default** for new shared folders where the host can take them: one every
  hour, a day of them kept plus one a day for 30 days. Existing folders without snapshots show in the
  Security Advisor with a one-click fix. **Roll a whole share back** to a snapshot from its file
  list; how it was before is kept as a snapshot first, so the rollback can be undone.
- On TrueNAS (with the API key set) share snapshots, their retention and rollbacks go through the
  TrueNAS API, on each share's own dataset.
- **Snapshots and scrubs have their tools**: every image now carries btrfs and mdadm, and the full
  image Debian's ZFS 2.4 tools. ZFS runs only when it matches the host's ZFS module and /dev/zfs
  is passed in; otherwise Backup says why, and ZFS commands answer at once instead of
  waiting 10 seconds each. (On Unraid and TrueNAS the host keeps running its own.)
- Snapshots and off-site backup versions show each person only the folders they may open today.
- "Set up a backup" in Getting started is ticked once a backup has actually reached a cloud remote or
  a USB / network disk, not when one is merely set up.
- **The UPS hands the shutdown to Unraid and TrueNAS**: when the battery runs low ZettNAS pauses
  copies, stops only the apps it installed (all at once, within the timeout) and saves what is in
  memory; the host's own UPS service then shuts the server down, and ZettNAS never cuts the UPS
  outlets there. The outage drill now says what will shut the server down, or that nothing will.
  The second, older UPS failsafe is gone: one engine decides.
- **A recovery kit that has to be saved**: each off-site backup gives a kit with the key, where the
  backup is, the cloud settings it needs and the restore commands; the Overview says "Recovery kit
  not saved" until it is downloaded or copied. BACKUP_GUIDE explains how to recover on new hardware.
- **A Recycle Bin per share, emptied by itself** (REL-15): each share keeps its own `.RecycleBin`,
  and what is deleted over SMB lands there too. An item goes 30 days after it was deleted, the
  oldest first when a bin holds more than a tenth of its disk. **Nothing already in a Recycle Bin is
  deleted until 30 days after this update**: those items count their 30 days from the update, and the
  size limit leaves them alone until then. Bins are emptied when they are used anyway, so no sleeping
  disk wakes for it; the Overview shows how much they hold. Backups skip the bins.
- **Copies and moves can't lose files in a crash**: a move to another disk writes the copy to the
  disk before it deletes the original; replacing a folder builds the new one beside it and swaps it
  in only when complete. What an overwrite replaces (in a copy, a move or a snapshot restore) goes
  to the Recycle Bin instead of being destroyed.
- **Copies and moves survive a restart**: one cut off by a restart or power cut shows in Transfers as
  "Stopped by a restart", with Resume, Undo (copies to the Recycle Bin, moved items back) and Dismiss;
  each clears that transfer's unfinished files, and nothing else on the disk is read.
- **Off-site backups hand you a recovery kit** (key, location and restore commands) when created.
- **Backups hold consistent databases and VMs**: before an off-site backup or a copy job reads its
  folders, the PostgreSQL, MariaDB/MySQL, Redis and MongoDB apps whose data is there write a dump
  next to their files (.zettnas-dump.*), so the backup has one copy of each that starts; a running
  VM is paused while its disks are copied and resumed after (one that can't be paused isn't copied).
- **Protect this NAS**: the Overview says how many current copies of your files exist outside this
  NAS and how new the newest is, or that there is none; one click opens a guide that picks a USB
  disk, another NAS or a cloud account and makes an off-site backup of the shares (all but system and
  isos at first: Docker's image, VM disks and installers; versions,
  encrypted, nightly), starts the first run and hands you the recovery kit.
- **One backup engine for folders** (decision 8): a new copy of a folder to the cloud is made as an
  off-site backup (versions, encrypted). Copy jobs you have keep running, now safely: a file they
  would replace is kept in .zettnas-versions at the destination (as many runs as the job keeps),
  they skip a run while the ransomware guard has frozen writes, and each has **Move to off-site
  backup**, which backs the same folder up next to the copy and turns the copy job off. A settings
  backup to a remote reports success only once the upload finished. While writes are frozen,
  off-site backups keep every old version.
- **Off-site backups are steadier**: each NAS keeps one name in restic across updates, so a backup
  after an update no longer re-reads every file and old versions are pruned again. Files that could
  not be read no longer fail the whole backup: the rest is saved and the backup says how many were
  skipped. Locks left by an interrupted run are cleared first. Backups and restores run as jobs with
  progress. The monthly restore drill picks a random file and compares its checksum with the
  original. A backup on the same storage as its folders is flagged.
- Snapshot, scrub and replication settings are shown only where the host can run them.
- **Replication works again** where ZettNAS manages the pools (ZettOS, plain Linux): ZFS datasets
  and btrfs subvolumes go to another pool or over SSH on their schedule, only what changed since the
  last snapshot both sides have; a target that isn't this job's replica is never overwritten, the
  ZFS copy is received read-only, old snapshots are pruned on both sides, the bandwidth limit holds,
  and a failed or late run is alerted like a backup. TrueNAS and Unraid replicate their own pools.
- On battery, the UPS outlets are switched off only after the host shutdown really started.

#### Setup, phone and alerts

- **Getting started fits the person**: it suggests inviting the people in your home, shows
  only the steps their role can open, and phone backup now opens under Backup.
- **Advanced is each person's own setting**, and it now also tidies the desktop icons, dock,
  phone launcher and Spotlight. It starts off for family members and new accounts; accounts
  that had everything keep it on.
- **Back up your phone**: a QR card sets up Immich's phone app with your ZettNAS sign-in.
- The alert address entered in the setup wizard is saved and tested; personal alert routes work
  while the shared channels are off.

#### Fixes

- On plain Linux a snapshot is no longer reported as taken when the btrfs tools are missing.
- ZettNAS keeps a log file (data/logs, 2 MB and three older files) and the support bundle includes
  it, with secrets removed, so what happened before a restart is not lost.
- **Settings files are harder to lose**: a damaged one comes back from the daily snapshot; one that
  only can't be opened (permissions, a disk error) is reported and never overwritten; smb.conf is
  written in one step.
- **Alerts are not lost when a channel is down**: an alert that could not go out on any channel is
  tried again after 1, 5 and 15 minutes and then hourly for a few hours, and the cooldown starts
  only once an alert actually got through.
- A background service that hangs (instead of crashing) now shows as "stalled" in health and on
  the Overview; backup alerts run in their own thread so a stuck job can't silence them; a backup
  cut off by a restart says "interrupted" instead of looking busy forever.
- The daily summary setting under Alerts is saved again (it was reset on every save).
- "Download as zip" streams while it is built instead of filling the container's disk first.
- The card-reader check no longer probes other USB disks (such as Unraid's boot flash).
- The front LCD no longer crashes the app when a monitor is connected next to the panel (#38).
- Container CPU and memory stats come from the kernel instead of asking Docker each time.

## v1.10.3 (2026-10-25)
### 🧰 Backups that can't lose your data; damaged files repaired at start; uploads over 16 MB fixed

Integrity and hardening from the October audit. Nothing to do before upgrading.

#### Apps

- **Installing an app asks only for a name and a folder.** The port and the Docker Compose
  definition are under Advanced, which opens by itself when the usual port is taken.
- **Built-in apps install the exact image that shipped with this ZettNAS version** (pinned by
  digest, so an app installed today is the one that was tested in the beta), including Ollama.
  Updates still follow the app's tag: the Updates page offers them as before and pins the new
  image. Images you pinned yourself are left alone.

#### Hardware

- **A fan watchdog**: a small second container puts the fans in a safe state if the app is killed
  while it controls them (docs/FAN_WATCHDOG.md; in docker-compose.yml and as an Unraid template).

#### Storage

- A warning appears when the app keeps its data on a spinning disk, which then can never sleep
  (moving it to an SSD or cache pool saves power and noise).

#### Everyday use

- **Easier to read**: no text in the interface is smaller than 13px (the LCD and its previews keep
  their exact sizes). Windows without a saved place open below the top bar instead of under it.
- **The page opens faster**: the first download dropped from 358 kB to 229 kB; File Explorer, the
  hardware settings and other windows load right after the first paint.
- Error messages say what to do next ("Wait a minute, then try again", "Choose another name"), and a
  server error shows the reference to quote when asking for help.
- With reduced motion turned on in the system, the moving screensavers show the still clock.
- The language picker shows each language's own name instead of a flag.
- **The Overview says what needs attention** first: "Everything is fine", or a failing drive,
  nearly full storage, an overdue backup and the like, each with a way to it.
- **An Advanced switch** in Mission Control hides virtual machines, network, hardware, power and
  activity (on for existing setups; new owners start with the shorter list).
- **A six-step first setup**: name the server, choose a password, see your storage, create a
  first shared folder, add someone else, and pick the time zone (schedules follow it) and alerts.
- **Previous versions** in File Explorer (right-click a file): the copies kept in snapshots, to
  open, restore as a copy, or put back in place. Works with ZFS snapshots (TrueNAS, Unraid ZFS
  pools) and the btrfs share snapshots ZettNAS takes.
- **Ask Zetty about this** (right-click a file or folder): the chat answers from that file.
- **Undo after deleting files**: File Explorer's "Moved to the Recycle Bin" message has an Undo
  button. Two files of the same name deleted in the same second no longer collide in the bin.
- Confirm dialogs take keyboard focus (and give it back), keep Tab inside, say what they do on
  the button ("Delete VM", "Move to Recycle Bin") and are red only for destructive actions.
- Deleting a user, a share or a virtual machine asks you to type its name first.
- On a phone, the system Back gesture closes the open dialog or page instead of leaving ZettNAS.
- Text in windows, dialogs and messages can be selected and copied.

#### Backups

- "Hyper-Backup" is now simply **Backups** (backup jobs, VM backups, notifications). A naming
  glossary (docs/GLOSSARY.md) keeps one name per job.
- **Hyper-Backup copies to the cloud instead of mirroring.** A file deleted at home (or
  encrypted away by ransomware) is no longer deleted from the backup. For versions of changed
  files, use **Offsite backup**, which keeps daily, weekly and monthly versions.
- **You hear about a backup that stopped.** A scheduled backup without a successful run in
  twice its interval, or whose last run failed, sends one alert a day.
- **Offsite backups are restore-tested every month**: one small file of the newest version is
  brought back and checked.
- A settings restore is checked, then applied at the next start, never over open databases.
- At start, damaged databases are restored from the newest snapshot; a daily snapshot of the
  data folder keeps the last seven days.

#### Fixes

- Files over 16 MB upload again from the File Explorer.
- **The LCD shows the Streamline (big IP) layout when you choose it.** The setting changed only the
  web preview; the screen itself kept the classic cards.

#### Security

- Diagnostics bundles no longer keep a `NAME_KEY=value` secret that appears in the middle of a log
  line; a test plants fifteen kinds of secret in every source of the bundle and checks none survives.
- The ransomware freeze also makes WebDAV and NFS read-only.
- Guest and kid accounts can't read system details; security alerts go to admins only.
- Folder downloads through share links stream as they're built; at most two run at once.
- Guessing one account's password from many addresses slows every address; IPv6 addresses
  count per /64. The VM console takes only single-use tickets in its address.
- A sign-in without "remember me" lasts a week instead of 30 days, and any session ends after
  three days unused (two weeks with "remember me").
- A superadmin can replace the install's secret key (`POST /api/security/rotate-secret-key`)
  if someone may have copied the data folder; two-factor secrets and backup passphrases are
  re-encrypted.

---

## v1.10.2 (2026-10-25)
### 🔒 Security fixes from the October audit; OpenVINO chat

This release closes weaknesses found in an October 2026 audit. Update soon. After
updating, read the security notice on the **Activity** page.

#### Before you upgrade

- **WebDAV without a password is gone.** If you used WebDAV's "no authentication"
  option, sign in with a ZettNAS account (or the dedicated WebDAV password) after updating.
- **MCP clients that search your files need a new token** with the `ai:knowledge:read`
  permission (Settings → API tokens).
- Scripts that create API tokens through the API must list the scopes they need; a token
  created without scopes gets its creator's permissions, never "everything".

#### Security

- **ZettNAS's own data folder can't be reached through the file features.** On hosts that
  show it inside a shared folder (Unraid's `appdata`), an account allowed to manage shares
  could open the user database and the key that protects two-factor codes.
- **WebDAV always asks for a ZettNAS account.** Its "no authentication" option is gone, its
  shared folder must be inside the storage pool, and only a superadmin can change its
  settings, with a confirmation. Older unsafe settings are fixed on the first start.
- **Recreating a container can't add host access without a superadmin's confirmation.**
  A token allowed only to manage containers could recreate one with the host's root folder
  mounted. The Docker proxy now also checks `/var`, host networking, ZettNAS's data folder
  and volumes that bind host folders.
- **API tokens never do more than their owner's current role.** A token created by an
  admin who was later demoted kept its old reach. Tokens now must name what they may do,
  and an admin resetting someone's password revokes that person's tokens. On the first
  start, "everything" tokens of accounts that are no longer superadmins are revoked.
- Accounts allowed to manage users can only give roles whose permissions they hold.
- **Encrypted backups never fall back to an unencrypted upload.** If encryption couldn't be
  set up, the backup used to mirror plain files over the encrypted copy. Backup
  passphrases are now stored encrypted.
- **Backups never mirror an empty source**, such as a stopped array: the run stops and the
  existing backup is kept. A run that would delete more than 1,000 files at the destination
  stops too. A backup is reported as successful only when the upload finished, and the
  same backup never runs twice at once.
- Reading file contents through the MCP server needs the new `ai:knowledge:read`
  permission; a monitoring token no longer can. Results are short excerpts marked as file
  text, and requests from other websites are refused.

- **Cloud remote passwords never appear on a command line.** They are handed to rclone on stdin; before, anyone who could list the host's processes could read them while a remote was saved.
- Remote names can't start with a dot: a remote named `.` or `..` could unmount every cloud mount or mount over `/mnt`.

#### Fixes

- **A SMART self-test is never reported as passed without a result.** When the drive gave no answer (a timeout, a busy disk), the test was recorded as passed; ZettNAS now asks again, and after two days reports the result as unknown.
- Saving a cloud remote with its password shown as `********` keeps the stored password.

#### AI

- **Ask Zetty can chat through an OpenVINO Model Server**, with an Ollama model as the fallback (`llm_fallback_model`). On an Intel Arc iGPU it starts answering a long document question about three times sooner than Ollama. Reasoning models answer without a thinking pass, and Ask Zetty's tools work there too.
- Long answers without streaming are no longer cut off after 45 seconds.
- **Benchmark shows how long each model takes to start answering a long question** (6,000 tokens from documents, as Ask Zetty asks them), next to its writing speed.
- `scripts/llm_bench.py` compares the same measurement across Ollama (GPU or CPU) and OpenVINO GenAI.

---

## v1.10.1 (2026-10-24)
### 🛡️ Safer usernames and media import

Fixes for 1.10.0. Nothing to do before upgrading.

#### Security

- **Usernames can't name a folder above the private folders.** A name like `..` made the whole pool that person's private folder. Account creation (the admin form, sign-in with OpenID Connect, LDAP or a reverse proxy) refuses names that start with a dot or contain a slash.

#### Fixes

- **Media import never loses the copy you already had.** Overwriting a file used to delete it when the new copy failed its checksum, the card was pulled or you cancelled. Files are now copied next to the destination and swapped in only when complete and verified.
- Two photos with the same name taken on the same day (two cameras, two card folders) both arrive; the second is named `name (2).ext`.
- Removing a VLAN removes only VLANs; it could remove a bridge such as `br0` and cut the NAS off the network. VLAN names longer than 15 characters are refused.
- Cancelling a RAID scrub no longer interrupts the rebuild of a replaced disk.
- Btrfs volumes count as protected only with a redundant profile (raid1, raid10, raid5, raid6).
- Your private folder shows up the first time you open `homes`.

---

## v1.10.0 (2026-10-24)
### 🗂️ Snapshots, offsite backup and family accounts; safer updates; a phone mode and a readable light theme

Includes every fix from 1.9.4. Read **Before you upgrade**: a few defaults are stricter.

#### Before you upgrade

- **In-app updates check the image signature.** ZettNAS installs an update only when this project's CI signed exactly that image (Sigstore, the same check as `cosign verify`). `UPDATE_SIGNATURES=warn` installs with a warning, `off` skips the check.
- **Docker access goes through an allow-list proxy.** ZettNAS forwards only the Docker API calls it uses; containers with host-level access are created only from flows you confirm, and are logged to `data/docker-proxy-audit.log`. `ZETTNAS_DOCKER_PROXY=off` turns the proxy off.
- **The API lives at `/api/v1`.** `/api` keeps working for the web app; token clients there get `Deprecation` and `Sunset` (30 June 2027) headers. Server errors return an error code and a reference instead of exception text. See docs/API.md.
- **The Content-Security-Policy is enforced.** Custom pages or scripts injected into ZettNAS's own pages stop working.
- **Connecting a cloud remote from a phone (QR code)** needs the whole address the sign-in page went to, not only the code.
- **Repeated failed sign-ins block the address** for an hour (web and WebDAV). Trusted networks are set with `ZETTNAS_TRUSTED_IPS`.

#### Storage, backup and people

- **Snapshots you can use**: per-share schedules, browse and restore single files, Windows "Previous Versions", and snapshots the ransomware guard locks.
- **Offsite backup**: versioned, deduplicated, encrypted backups with restic, a restore browser and verification.
- **ZettNAS settings backups** run on a schedule, encrypted, to the pool or a remote, with a disaster-recovery guide (docs/BACKUP_GUIDE.md).
- **Family accounts**: private folders, enforced space quotas, invite links, and guest and kid roles.
- **Ransomware guard**: mass renames or deletes, ransomware file extensions, ransom notes or a changed guard file freeze writes, snapshot the pool where supported, block the source address and send a critical alert. See SECURITY.md.
- **Sign in with Authentik, Keycloak or another OpenID Connect provider, or with LDAP / Active Directory.** Groups map to roles. See docs/SSO.md.
- **Alerts**: a daily summary instead of a message per event (critical alerts still go out at once), and alerts per person.

#### Updates you can trust

- An update keeps the old version until the new one reports healthy for 60 seconds, and rolls back on its own otherwise; you get a notice when it does.
- Every new version snapshots your data first; the last Stable snapshot and rollback images are kept.
- Numbered database migrations, tested from older databases.
- Open pages notice an update and offer a reload, instead of failing quietly on the next click.

#### Apps

- **78 tested one-click apps** in a new catalog layout, with sign-in details for each.
- **One-click Immich** installs the server, machine learning, Valkey and Postgres together, and can sign in with your provider. Photo search in ZettNAS goes through Immich, per person.
- **One-step Jellyfin** with hardware transcoding.
- **Jobs**: one list of everything running and recently finished (copies, imports, backups, AI indexing), with progress and cancel.
- An updated app leaves the Updates list at once.

#### Ask Zetty and search

- **EmbeddingGemma 2 on the Intel GPU** for search, with a re-embed that can't break search while it runs.
- **Multilingual search**: per-model ranking, a multilingual reranker, Chinese, Japanese and Korean text (Chinese went from 3% to 85% in the test set), Word, Excel, PowerPoint, EPUB and email files.
- **Answers are checked sentence by sentence** against your files; unchecked answers say "Unverified", and citations are clickable.
- **Photo search understands what's in a picture**: with a vision model installed (for example Gemma 3 4B), ZettNAS describes photos and reads the text in them while the NAS is idle. Scanned PDFs become searchable the same way.
- **Qwen3 4B** is offered as a multilingual chat model; **Benchmark** (AI → Models) measures each installed model on your hardware and picks a tier.
- The search index and chat history are encrypted at rest.
- **Use ZettNAS from Claude, Cursor and other AI clients (MCP)** within your permissions; changes come back as a link you confirm. See docs/MCP.md.

#### Look and feel

- **Phone mode**: a launcher with large tiles, one full-screen page at a time with Back, and tabs at the bottom. Install ZettNAS as an app from the browser menu; sharing files to it saves them to your **Inbox** folder; turn on notifications on the device for critical alerts.
- **A light theme that is readable everywhere**, with WCAG AA contrast in every window.
- **Drawn icons instead of emoji**, in all themes and languages; screen readers no longer read emoji names.
- A setup wizard and a Getting started checklist; one name and one place for each task; empty states that say what to do next; consistent buttons and text sizes.
- **File Explorer**: works on phones and narrow windows, favourite folders, progress for copy, move and merge, selection actions at the bottom.
- **Photo and video viewer**: next/previous, swipe and pinch, faster large photos, full photo details, subtitles, resume where you stopped; Markdown files shown formatted.
- Everything is translated into German, Spanish, French and Chinese; only the language in use is loaded.

#### Hardware and performance

- **The front LCD works without a browser**: a built-in renderer draws the pages in a few milliseconds and redraws as soon as new numbers arrive. `LCD_RENDERER=pil` turns it on in the full image; the new `latest-core` image (about 500 MB instead of 1.7 GB) uses it and leaves out virtual machines.
- GPU and NPU load show measured values, or "–" when the hardware can't report them.
- Disks that are likely to fail turn amber or red before SMART calls them failed.
- Indexing respects sleeping disks on ZFS, Btrfs, mdadm and LVM, not only Unraid; fewer disk wake-ups overall.
- Lighter SMART, UPS and history polling; container stats only while someone looks; compressed, cached web assets.
- Background services restart on their own after a crash, and `/api/health` shows their state (503 when degraded).

#### Fixes

- VM snapshots list correct sizes and dates; snapshot names and cloud client IDs can no longer be read as command options.
- Powering off through the kernel fallback writes cached data to the disks first.
- Cloud sign-in tokens stay on the NAS; the browser only gets a reference.
- SATA drives report offline-uncorrectable sectors again; whole NVMe disks keep their names in pools.
- The stats loop no longer stops on a machine without disks; 16-bit LCD framebuffers work again.
- Uploading small files from the File Explorer works again; copy buttons work over plain HTTP.

---

## v1.9.4 (2026-10-23) - Security update
### 🛡️ Security fixes for 1.9.3

A security-only update for 1.9.3. It has no new features. Everyone on 1.9.x should install it.

#### Before you upgrade

- **New installs have no default password.** If `WEB_PASSWORD` is empty or `admin`, ZettNAS generates a first-time password on first start, prints it in the container log and saves it as `initial-admin-password` in the app data folder. You choose your own at first sign-in. Existing installs keep their password.
- **Two-factor accounts and WebDAV/SFTP:** an account with two-factor sign-in can no longer use its ZettNAS password for WebDAV or SFTP, which have no second step. Create a dedicated SFTP/WebDAV account for file clients.
- **Turning on or replacing two-factor** asks for your current password, and a code from your current app when you replace it.
- **API tokens act with their own scopes**, not their owner's role. A token cannot confirm an action Ask Zetty proposed; confirm it in ZettNAS.
- **App catalog:** community and sideloaded templates can only use folders inside the app's own folder.
- **Pi-hole from the app catalog** no longer starts with a fixed admin password. Pi-hole generates one on first start and shows it in its container log. If you installed Pi-hole from the catalog before this update, set a new password with `pihole setpassword` in its console.
- **Cloud sync:** sources and destinations must be configured remotes or folders in the storage pool (storage admins may use any local path).
- **Calendar:** notes and feeds belong to the person who made them. Items saved before this update are visible to full administrators only.
- **Backup jobs** back up folders inside the pool only.
- **Public share links** stop working when their creator is disabled or loses access to the shared item.
- **Reverse-proxy sign-in:** changes must come from ZettNAS's own pages, as with browser sessions.

#### Security

- Sign-in: the built-in admin signs in with its own password only; role, status and account changes end that user's sessions and tokens at once; unknown usernames take as long to check as real ones.
- File access: folders above a share can be browsed but not downloaded, zipped, copied or shared; Recycle Bin restore needs write access where the item was deleted; Ask Zetty's folder answers list only files you can read.
- Containers: the terminal needs a valid signed-in session; masked container views also hide passwords in URLs and command-line flags; stack files named in container labels are opened only inside the storage folders.
- Settings: only administrators change the shared client preferences.
- Requests: the size limit also applies to uploads sent without a declared length; the document indexer limits how far a file may expand while it is read.
- VMs: backup restores write only into the VM's own folder and get the same checks as a new VM; console tickets open only their own VM's console.
- Shares: NFS export settings and generic Linux share paths are validated; a refused Samba or NFS setting stops the request.
- Storage: a disk that belongs to an imported ZFS pool can't be formatted, and a failed pool creation is reported as an error.
- CI: workflow permissions reduced to what each job needs.

---

## v1.9.3 (2026-10-22) - Stable
### 🛡️ Security hardening, safer updates, and an honest, permission-aware Ask Zetty

Recommended for everyone on 1.9.2. Read **Before you upgrade**: a few things that used to work loosely are now stricter.

#### Before you upgrade

- **Scripts and integrations must send tokens in a header.** API tokens in the URL (`?token=…`) are no longer accepted; use `Authorization: Bearer <token>`. Browser sessions now live only in a secure cookie.
- **Cross-site requests are refused.** Writes authenticated by the browser cookie must come from ZettNAS's own pages. If you reach ZettNAS through a proxy on another hostname, add it to `CSRF_TRUSTED_ORIGINS`.
- **Non-admin users only reach their home folder and shares.** Existing shares keep working (the default level is "write"), but folders outside any share are now admin-only. Set per-share levels under **Users → Share access**.
- **Virtual machines have their own permission.** The StorageAdmin role no longer controls VMs; give custom roles `vms:manage` if they need it.
- **Password-protected share links** take the password in the page or a header, not `?pwd=` in the link.
- **Ask Zetty uses web search only when you turn on Web** in a chat, and only answers with the model you selected; install it from **AI → Models** if it isn't there.

#### Updates and backups

- **Revert to the previous version** from Settings. Data is snapshotted before every update, and a newer database is never opened by an older version.
- "Update available" is decided by image digest, and the in-app updater installs only images from this project's registry. (Correction: release images are signed and the signature is checked when a release is promoted to Stable, but the in-app updater does not verify signatures yet; that is planned.)
- Release images are built from pinned base images and hash-locked dependencies, smoke-tested, scanned for critical vulnerabilities, and signed before they're published.
- Complete, encrypted backup of the app configuration, and a safer restore.

#### Security

- **SEC-16 / SEC-17 / FE-05:** cookie-only browser sessions, a CSRF check, and no tokens in URLs, logs or browser history.
- **SEC-10 / SEC-11:** per-share file access for non-admins; tighter scopes for logs, AI controls and transfers.
- **SEC-07:** VM disks, ISOs and host shares are confined to storage folders; QEMU options are validated.
- **SEC-06 / SEC-08:** Samba share settings are validated before writing `smb.conf`; disks in use can't be formatted into a pool.
- **SEC-12:** one safe fetcher for user-supplied URLs, blocking local and metadata addresses.
- **FE-08 / FE-09 / SEC-19–21:** HTML from apps and users is sanitised; login and share-link fixes.
- Destructive actions (deleting pools, shares, users, VMs, backups; reboot; update) need a server-checked confirmation.
- Two-factor secrets are encrypted at rest; the legacy token file is retired.
- Security alerts for failed logins, new tokens and role changes go to your notification channels; costly routes are rate-limited.
- Report-only Content-Security-Policy, and a guide for HTTPS with a Caddy sidecar.
- Pillow 13.0.0 fixes a critical JPEG decoder vulnerability.

#### Ask Zetty

- Only offers the tools your role allows, and every action still waits for **Confirm**. Text from files, photos, web pages and containers is treated as data, never as instructions. A 52-case prompt-injection test runs in CI.
- Answers stream as the model writes them, with a **Stop** button that stops the model.
- No canned answers or invented numbers: if no model answered, it says so; speeds and token counts are shown only when measured.
- **Install** downloads a model into Ollama with progress and checks it worked. The catalog lists mainstream models with their licences.
- Stays on the NAS unless you turn on **Web**; the answer lists any outside service used. Security Advisor warns if an AI runtime is reachable from your network without authentication.
- Ollama's context window is sized to the prompt, so long documents aren't cut silently.
- Document indexing embeds in batches and never mixes vector types in one file. New **Forget folder**, and a setting to delete chats after 7–365 days.
- AI-written Compose files that ask for host access (privileged, Docker socket, host network, …) show a warning before deploying.
- New [docs/RAG.md](docs/RAG.md) with measured search quality on a 200-question, five-language test set, and [docs/PRIVACY.md](docs/PRIVACY.md) listing everything ZettNAS sends off the NAS.

#### Fixes

- Staying signed in across reloads; a 401 from a request sent before sign-in no longer signs you out.
- The stats collector keeps running on machines without a CPU temperature sensor.
- Chinese and Japanese web search snippets are no longer dropped.

---

## v1.9.2 (2026-10-21) - Stable (Security Release)
### 🔒 Critical security fixes. Upgrade now.

This release contains important security fixes. **Everyone running 1.9.1 or earlier should upgrade.** See [SECURITY.md](SECURITY.md).

#### What happens when you upgrade

On the first start of 1.9.2, ZettNAS runs a one-time hardening step:

- **Everyone is signed out** and **all API tokens are revoked**. Create new tokens for any integrations (Home Assistant, scripts, monitoring).
- **Every admin account must choose a new password** at the next login. Until then, that session can only change its password.
- **WebDAV is turned off** unless you had set a dedicated WebDAV password. Turn it back on in Settings if you use it; WebDAV now accepts only real ZettNAS user accounts.
- Credential files in the data folder are made readable by the container only.

#### How to upgrade

- **Unraid (Community Apps template):** Docker tab → **Check for Updates** → **Update** next to `zettnas-toolkit`. Your settings are kept.
- **In-app updater:** use the update button in Settings. The update helper runs from the new image, so it uses the fixed update process below.
- **Docker Compose / `docker run`:** `docker compose pull && docker compose up -d` (or pull `ghcr.io/fr0styx/zettnas-toolkit:latest` and recreate).

Then sign in, set a new admin password, and re-enable WebDAV if you need it.

#### Fixes

- **SEC-01 (Critical): revoked sessions became superadmin.** A legacy session store kept every login token; when a user was disabled or deleted or their session revoked, the token fell back to a superadmin session. The legacy store is removed and deleted from disk.
- **WebDAV hardening.** WebDAV now signs in only with ZettNAS user accounts, refuses accounts that must change their password, locks out after repeated failures, uses expiring portal sessions, and is off by default.
- **SEC-23 / SEC-13 (High): password change enforcement.** "Must change password" is now enforced by the server. Changing your own password requires the current one, and ends your other sessions.
- **SEC-03 (High): archive extraction escape.** Extracting a tar with links pointing outside the destination could write anywhere in the container. Links and device files are now checked before extraction.
- **SEC-05 (High): uploaded HTML/SVG ran script.** User files are now served with a sandbox policy, so opening an uploaded page can't act with your session.
- **AI-01 / AI-19 (Medium): AI actions without confirmation.** ZettAI no longer restarts or stops containers, changes fan profiles or starts AI sync on its own; it shows **Confirm** / **Cancel** buttons. Saved chats always use the stored history.
- **FE-07: Spotlight.** Emptying the trash and stopping a container ask first, and failures are shown as errors instead of success.
- **SEC-14 / OPS-09:** credential files are private to the container; the install guide no longer suggests `chmod 666` on the Docker socket.
- **Updater (OPS-01/02/04):** updates now use the new image's command, healthcheck and environment defaults (only your own settings are carried over), keep all networks and static IPs, and keep the previous container until the new one is healthy, restoring it automatically if not.

---

## v1.9.1 (2026-10-16) - Stable
### ⚡ Next-Gen VM Hypervisor & Window Controls, Multi-Tier Persistent UPS Engine, Hardware Safety Invariants & Turnkey OS Interoperability

Version 1.9.1 delivers major hypervisor enhancements, rock-solid power and UPS persistence, hardware safety gatekeepers for custom NAS appliances, and turnkey operating system storage interoperability:

- **Virtual Machines & Next-Gen Hypervisor Capabilities**:
  - **Complete Desktop Window Management for VM Modals**: Integrated VM Creation and Configuration modals (`#modal-vm-create`, `#modal-vm-edit`) into the desktop window management subsystem (`dock.js`), enabling drag-and-drop repositioning, minimize to dock, maximize toggle, and clean `Escape` dismissal with high-contrast acrylic styling that eliminates visual background clash.
  - **UEFI / OVMF Firmware & vTPM 2.0**: Added selectable boot firmware (`OVMF_CODE-pure-efi-tpm.fd`) and software TPM emulation (`vTPM 2.0`) to unlock full guest compatibility with modern operating systems, including Windows 11 and Linux secure boot.
  - **Multi-Protocol Video Adapters & Display Acceleration**: Supported configurable virtual display cards (`virtio`, `qxl`, `std`, `bochs`), dynamic CPU topology (sockets, cores, threads), RAM ballooning, and Docker runtime inclusion of `qemu-ui-spice-core` and `qemu-ui-opengl`.
  - **Host USB Device Passthrough**: Added hardware USB device discovery endpoint (`/api/vms/usb-devices`) with inline pass-through selector in VM inspector, accompanied by responsive layout drawer protection.
  - **Interactive Serial TTY Console Hardening**:
    - Resolved repetitive Enter keypresses by normalizing CR/LF translation in `console_proxy.py`.
    - Implemented full backspace erase handling (`\b \b`) and eradicated stray `[[` escape sequence leakage in serial console sessions.
  - **VM Action Route Resolution**: Fixed 405 Method Not Allowed error on VM start and stop endpoints and ensured seamless auto-loading of VM state when opened via deep links from Mission Control.

- **Power & UPS Subsystem Persistence & Wattage Synthesis**:
  - **Multi-Tier Persistent UPS Configuration**: Implemented dedicated SQLite persistence (`app_config` table in `history.db`) combined with a 6-tier recovery hierarchy (`/api/system/ups/config`), ensuring custom UPS host, port, protocol, and battery names survive container updates and reboots without regression.
  - **Auto-Discovery Fallback on `ERR UNKNOWN-UPS`**: Automatically attempts local USB and gateway probing if a configured UPS daemon returns `ERR UNKNOWN-UPS`, preventing stalled telemetry connections.
  - **DC & Homelab Mini-UPS Wattage Synthesis**: Dynamically computes host load percentage and real-time power draw (`W`) from output voltage (`output.voltage`) and output current (`output.current`) for DC UPS units (e.g. Aoostar W180) where standard AC power registers are absent.
  - **Expanded NUT Telemetry Variables**: Added native parsing for non-standard battery voltage telemetry, float charge states, and status flags.

- **Storage Platform Abstraction (PAL) & Interoperability**:
  - **Accurate Used Space Calculation**: Overhauled storage pool capacity metrics across Linux Software RAID (mdraid) and LVM volume groups, utilizing live mount `statvfs` statistics to reflect actual used data rather than inflated raw block allocations.
  - **Turnkey OS Native Samba Conflict Prevention**: Automatically detects if native host Samba (`smbd`/`nmbd` on port 445) is running on Unraid, TrueNAS, Debian, or other turnkey hosts and switches embedded Samba containers to passive standby, eliminating port binding collisions.

- **Appliance Hardware Safety & Watchdog Invariants**:
  - **Zettlab D4 MMIO Reboot Prevention**: Designed and deployed `is_zettlab_mmio_supported()` gatekeeper. Strictly blocks memory-mapped I/O access to `0xFE0B0456` on Zettlab D4 appliances, ARM64 SBCs, and generic motherboards, eliminating bus abort kernel faults and appliance reboots during diagnostic runs.
  - **Host Power & Test Execution Isolation**: Enforced zero-power-action invariants in tests (`trigger_power_action()` unconditionally short-circuits during `TESTING="1"` or `ZETTNAS_TEST_MODE="1"`).

- **Observability, Diagnostics & User Experience**:
  - **Diagnostics Summary Preview Modal**: Fixed visibility lockout caused by `.smart-modal-backdrop:not(.open)` CSS specificity. Added visual loading spinner to `#btn-preview-diagnostics`, direct DOM clipboard copying, draggable modal header, and `Escape` key dismissal.
  - **Confirmation Toast HTML Rendering**: Safely renders HTML markup in confirmation toasts for bolded and styled action prompts.
  - **Self-Updater Streamlining**: Eliminated premature health check reload loops during updates, resolved GHCR Edge rolling image tag resolution, and pruned stale container labels upon recreation.

---

## v1.9.0 (2026-10-15) - Stable
### 🌟 Consumer-Grade Milestone Release: Interactive WebSocket Terminal, Setup Wizard & Security Advisor, Multi-Container Stacks, Client-Side Crypt Backups & Scrutiny S.M.A.R.T. Telemetry

Version 1.9.0 is a milestone release delivering consumer-grade production readiness, complete hardware orchestration, interactive terminal tooling, enhanced container app synthesis, zero-knowledge cloud backups, and predictive disk failure intelligence:

- **First-Run Setup Wizard & Mandatory Password Rotation**:
  - **Interactive 5-Step Guided Onboarding**: Step 1 Hardware & Chassis Verification, Step 2 Administrator Password Rotation, Step 3 Host Operating Role Selection (Observer Mode vs Native Storage Manager), Step 4 UPS & Power Protection, and Step 5 Notification Channels.
  - **Default Password Invariant & Barrier Enforcement**: Prevents accidental exposure of default `admin:admin` credentials by completely blocking dialog dismissal, escape key, and backdrop clicks until a secure password is created and salted via RFC 9106 Argon2id.
  - **Zero-Downtime Session Refresh**: Automatically re-authenticates the administrator upon rotation and refreshes API tokens seamlessly without interrupting desktop workflows.

- **Live Security Posture Advisor & Real-Time Grading**:
  - **Comprehensive Security Score Engine (`/api/system/security-posture`)**: Continuously analyzes system state and computes a live security score (0–100), letter grade (A–F), and status category (`secure`, `good`, `warning`, `critical`).
  - **5-Point Defense-in-Depth Evaluation**:
    - *Default Password Check* (Weight: 35): Flags default `admin` credential hash.
    - *Administrator 2FA / TOTP Check* (Weight: 15): Validates two-factor authentication setup for superadmin accounts.
    - *HTTPS & Reverse Proxy Transport* (Weight: 15): Verifies TLS transport encryption and SSL offloading.
    - *SMB Network Share Exposure* (Weight: 20): Identifies unauthenticated anonymous/guest access shares on the local LAN.
    - *API Token Hygiene* (Weight: 15): Flags stale API tokens dormant for over 90 days.
  - **Mission Control Security Cockpit**: Live interactive audit checklist displaying passed and actionable checks with direct navigation links to remediation tools.

- **Interactive Bidirectional WebSocket Container Terminal**:
  - **Native Docker Socket PTY Stream (`/api/docker/containers/{id}/terminal/ws`)**: Bidirectional terminal session via direct Docker engine socket hijack (`Upgrade: tcp`), full ANSI color support, real-time typing, and Enter-to-execute streaming.
  - **Dynamic PTY Window Resize (`/exec/{id}/resize`)**: Synchronizes browser modal dimensions (columns/rows) dynamically with container pseudo-terminal allocation.
  - **Multi-Token Authentication**: Secure authentication supporting session cookies and Bearer tokens for WebSocket upgrades.

- **Multi-Container Compose Stacks & App Catalog Synthesizer**:
  - **Dynamic Multi-Service Compose Synthesis**: Expands the built-in 1-click App Catalog to support multi-container stacks with companion databases and cache layers (e.g. Nextcloud + MariaDB + Redis, Vaultwarden, Immich).
  - **Dependency Orchestration (`depends_on`)**: Resolves service startup order and network linkage automatically.
  - **Customizable Environment & Storage Mounts**: Supports granular per-service `.env` overrides and dynamic share volume paths.

- **Client-Side `rclone crypt` Encryption in Hyper-Backup**:
  - **Zero-Knowledge Encrypted Offsite Sync**: Direct integration of `rclone crypt` overlays for hyper-backup cloud repositories.
  - **Client-Side Encryption**: Encrypts all data locally with AES-XTS prior to transmission to cloud storage providers.
  - **Automated Key Obfuscation**: Securely obscures passwords and directory encryption salts in `rclone.conf`.

- **Scrutiny-Style S.M.A.R.T. Velocity & Scheduled Test Runner**:
  - **Failure Probability Scoring & Risk Classification**: Real-time failure risk estimation (`low`, `moderate`, `high`, `critical`) and probability (0.00–0.99) based on attribute velocity across Reallocated Sectors (05), Pending Sectors (C5), Offline Uncorrectable (C6), CRC Errors (C7), and NVMe wear percentage.
  - **Configurable Background Test Scheduler (`/api/storage/smart/schedule`)**: Configurable Short and Extended SMART test runner in `scheduler.py` with custom days, hours, and frequencies.
  - **Thermal & Spindown Safety Invariant**: Strictly enforces `smartctl -n standby` across all scheduled tests, never spinning up sleeping drive platters.

---

## v1.8.2 (2026-10-14) - Stable
### 🛡️ System Observability & Diagnostics Overhaul, Native USB HID UPS Engine, NVMe S.M.A.R.T. Self-Test Reports, Optimized Fan Cooldown & Streamline Front LCD Layout


Version 1.8.2 introduces an enterprise-grade system observability and diagnostics bundle, native direct USB HID UPS monitoring, executive S.M.A.R.T. self-test report cards with NVMe DST initiation, optimized Zero-RPM fan cooldown timers, a streamlined Big IP layout for the front-panel LCD, and expanded storage pool discovery across ZettOS and Zettlab D4/D6/D6U/D8U appliances:

- **System Observability & Diagnostic Bundle Overhaul**:
  - **Comprehensive Multi-Layer Diagnostics**: Revamped `/api/system/diagnostics` to generate an enterprise-grade system bundle covering 6 critical subsystems: Kernel & Hardware Telemetry, Storage PAL & S.M.A.R.T. Health, Docker Containers & Compose Stacks, Hypervisor & Virtualization, Network Topology, and Secrets Redaction.
  - **Direct EC MMIO Fan Controller Diagnostics**: Queries raw EC memory-mapped registers (`0xFE0B0456`), active controller type (`MMIO` vs `hwmon`), per-zone PWM duties, tachometer RPMs, and downward hysteresis hold timers.
  - **Direct USB HID UPS & Bus Telemetry**: Captures raw HID report descriptors (`0x84` Power Device, `0x85` Battery System), device manufacturer/product strings, and cgroup access permissions.
  - **Storage PAL & Btrfs Allocation Profiles**: Collects Btrfs chunk allocation metrics (single vs raid1 metadata, allocated vs unallocated chunks), ZFS pool status summaries, and active storage mounts without waking sleeping drive platters (`-n standby`).
  - **Docker Compose Stacks & App Backups Inventory**: Summarizes active Compose stacks (synthesized vs file-backed), manifest sizes, and per-app backup archive counts.
  - **Container Exit Code Taxonomy & Failure Analysis**: Evaluates recent container exits to categorize failure root causes (OOM-killed, config syntax error, missing device permissions, runtime exception).
  - **Executive Health Status Banner (`/api/system/diagnostics/summary`)**: Lightweight API endpoint providing instant health status rollup (`OPTIMAL`, `ATTENTION`, `DEGRADED`), component status counts, and actionable homelab warnings directly in Mission Control without generating full ZIP archives.
  - **Secrets Redaction Invariant**: Recursive masking of sensitive tokens (`zat_****`), Argon2 password hashes, private keys, bot webhook URLs, SMTP credentials, and container environment variables.

- **Native Direct USB HID UPS Subsystem & Device Permissions**:
  - **Zero-Dependency USB HID Polling**: Direct ioctl descriptor querying (`HIDIOCGRDESC`) and feature/interrupt report extraction on `/dev/hidraw*` without requiring host daemons (`apcupsd` or `nut`).
  - **Universal UPS Hardware Support**: Native plug-and-play support for WalleCube W180, OpenUPS, APC, CyberPower, and Eaton USB battery backup units.
  - **Universal Container Cgroup Rules**: Added `'c 189:* rmw'` (USB Bus), `'c 180:* rmw'` (USB HID), and `'c 240:*..245:* rmw'` (hidraw) across `docker-compose.linux.yml`, `docker-compose.yml`, and `unraid/zettnas-toolkit.xml`.
  - **Proactive Permission Guidance**: Surfaces actionable configuration tips in the UPS Power Cockpit if the container lacks cgroup access to USB device nodes.

- **S.M.A.R.T. Self-Test Diagnostics & NVMe DST Execution**:
  - **NVMe Device Self-Test (DST)**: Resolved NVMe device path canonicalization (`/dev/nvme0n1` vs `/dev/nvme0`) and initiation parameters to trigger Short and Extended DST tests via controller admin commands.
  - **Executive Diagnostic Report Card**: Synthesizes test results into a structured report card displaying test verdict (`PASSED`, `WARNING`, `CRITICAL`), tested sector ranges, power-on hours, operating temperatures, and actionable homelab remediation guidance.
  - **Activity Monitor Integration**: Dispatches test lifecycle events (`Started`, `Completed`, `Failed`) directly to the system audit ledger (`/api/events`), persisting diagnostic report details for review.
  - **Segmented 3-Tab SMART Modal**: Re-architected modal body into *Health & Telemetry*, *Self-Test & Reports*, and *Raw SMART Data* tabs, eliminating vertical layout squashing.

- **Acoustic Fan Control & Zero-RPM Optimization**:
  - **Thermodynamically Optimized Cooldown**: Reduced Zero-RPM standby cooldown timer from 180s to 30s. When drives spin down from 7200 RPM to standby, heat generation drops >90% immediately, making long holds unnecessary.
  - **Responsive Downward Hysteresis**: Reduced downward anti-flutter hold timer to 20s for disk zones (from 120s) and 45s for CPU package (from 90s), preventing acoustic cycling while remaining responsive to temperature drops.
  - **Fixed Double-Hold Lock Bug**: Eliminated compounding delay bug where fans were held screaming at maximum RPM during cooldown instead of ramping smoothly to idle PWM.

- **Physical LCD Framebuffer (`/dev/fb0`) Streamline Big IP Layout**:
  - **Streamline Big IP Screen**: Toggleable high-visibility LCD layout featuring an oversized server IP badge with per-bay status chips.
  - **Unified Glassmorphic Design**: Aligned LCD visual design language with the Web Desktop aesthetic.
  - **Display Isolation & Rendering Polish**: Resolved preview blending overlap, CSS specificity conflicts, compact badge text truncation, and status pill warning colors.

- **Platform Abstraction Layer (PAL) & Storage Topology Expansion**:
  - **ZettOS mdadm RAID Discovery**: Automatic discovery and status parsing for ZettOS software RAID arrays (`/dev/md*`) and root mounts.
  - **Expanded Chassis Detection**: Auto-detection support across Zettlab D4, D6, D6U, and D8 Ultra (D8U) appliances.
  - **Authoritative 8-Bay Model Taxonomy**: Standardized 8-bay appliance models strictly to `D8U` across HAL, visualizer, and API.
  - **Unraid Parity Drive Identification**: Automatic detection of Unraid parity drives with an adaptive orange `P` badge.
  - **7-Column SMART Temperature Parsing**: Resolved parsing anomalies for extended 7-column `smartctl -x` attribute tables.

---

## v1.8.1 (2026-10-14) - Stable
### 🚀 Direct Userspace MMIO Fan Controller, Front LCD Stability, Mobile Responsive Polish & Live SMART Self-Test Reports

Version 1.8.1 delivers critical hardware orchestration resilience, physical front-panel display fixes, mobile ergonomics enhancements, and interactive drive diagnostic tools:

- **Direct Userspace MMIO Fan Controller (Tier 1 Fallback for Issue #18)**:
  - **Kernel-Agnostic Fan Orchestration**: Direct physical memory mapping (`mmap`) of the hardware register block at `0xFE0B0456` via `/dev/mem` (or `/host/dev/mem`). Operates seamlessly on Unraid 7.3.3+, custom homelab kernels, or Alpine without requiring recompiled out-of-tree kernel modules (`zettlab_d8_fans.ko`).
  - **Dual-Path Routing & Automatic Fallback**: Dynamically routes fan telemetry and PWM commands to the Linux `hwmon` driver if present, automatically falling back to the MMIO controller when the kernel module is absent.
  - **16-bit Tachometers & 8-bit PWM**: High-precision RPM reading (Big-Endian 16-bit) and PWM duty control (`0..183`) across Disk Zone 1 (Bays 1–4), Disk Zone 2 (Bays 5–8), and CPU Package.
  - **Strict Thermal Safety Invariants**:
    - **CPU Fan Inviolability**: CPU fan is maintained at $\ge 58\text{ PWM}$ when manually driven, or released to motherboard EC auto mode via `0` when unmanaged.
    - **Emergency $\ge 80^\circ\text{C}$ Thermal Clamp**: Unconditionally clamps all fans to maximum PWM (`183`) regardless of custom curves.
    - **Zero RPM Spindown**: Safely halts disk bay fans only when assigned drives are in standby sleep and temperatures are cool.
    - **Failsafe Release**: Sets disk fans to failsafe PWM and restores CPU firmware auto control on shutdown or process termination.
  - **Container Device Permissions**: Added `'c 1:1 rwm'` under `device_cgroup_rules` in `docker-compose.linux.yml` and `docker-compose.yml` to grant access through cgroups v2 eBPF filters.
  - **Desktop Status Badge**: Dynamic indicator badge in the Fan Settings drawer displaying `KERNEL HWMON` or `MMIO FALLBACK`.

- **Direct USB HID UPS Subsystem & Universal Device Permissions**:
  - **Zero-Dependency USB HID Protocol Engine**: Implemented `_parse_hid_report_descriptor()` and `_query_direct_usb()` in `backend/hardware/ups.py` using standard library `ioctl` on `/dev/hidraw*` to poll HID Power Device (`0x84`) and Battery System (`0x85`) report items directly from connected USB hardware (WalleCube W180, OpenUPS, APC, CyberPower, Eaton) without requiring external host daemons (`apcupsd`/`nut`).
  - **Container Device Permissions & Auto-Linking**: Added `c 189:*` (USB Bus), `c 180:*` (HID dev), and `c 240:*..245:*` (hidraw) under `device_cgroup_rules` in `docker-compose.linux.yml` and `docker-compose.yml`. Auto-links `/host/dev/hidraw*` and `/host/dev/bus/usb` into container `/dev` at boot.
  - **Proactive Permission Diagnostics**: Automatically displays an actionable permission guidance banner in the UPS Power Cockpit if the container lacks cgroup access, preventing silent failures.

- **Physical LCD Framebuffer (`/dev/fb0`) & Screen Isolation**:
  - **Viewport Alignment**: Resolved viewport clipping, truncated card layouts, and header offsets on physical 172×640 front-panel LCD screens.
  - **Screensaver & Lock Screen Isolation**: Screen rendering pipeline is strictly decoupled from desktop lock states and screensaver timeouts, keeping physical telemetry gauges continuously visible.

- **Mobile Viewport & Touch Ergonomics**:
  - **Container List Scrolling**: Fixed touch and wheel scrolling on mobile viewports with native momentum scrolling and compact row layouts.
  - **Virtual Machine List Scrolling**: Enabled smooth vertical scrolling and responsive header layouts for VM cards on phones and tablets.
  - **Responsive System Console**: Re-architected the ZettNAS system console into a fluid, adaptive layout that scales cleanly to narrow mobile screens without clipping or horizontal overflow.

- **S.M.A.R.T. Self-Test Progress & Execution Reports**:
  - **Live Progress Bar**: Real-time progress bar tracking short and extended S.M.A.R.T. self-tests with estimated completion times.
  - **Automatic Completion Polling**: Dynamically detects when self-tests finish and transitions the UI without requiring browser reloads.
  - **Comprehensive Self-Test Report**: Dedicated report viewer dialog presenting past test results, S.M.A.R.T. error counts, and drive health verdicts.

- **Desktop UI & CI/CD Hardening**:
  - **Glassmorphic Paste Modal**: Replaced native browser prompt with an elegant glassmorphic modal for cloud-init and VM configuration snippets.
  - **Channel Toggle Layout Stability**: Eliminated layout shifts during in-app background update checks.
  - **Release CI Workflow**: Updated GitHub Actions to preserve tag and release builds by disabling `cancel-in-progress` on release tags.

---

## v1.8.0 (2026-10-13) - Stable
### 💎 Enterprise Master Architecture: 7-Pillar Mission Control, Storage PAL, Dedicated Containers Window, Observer Mode & Self-Updater

This comprehensive production milestone elevates ZettNAS Toolkit to consumer-grade enterprise maturity. Version 1.8.0 introduces the 7-Pillar Mission Control information architecture, a dedicated Containers Desktop Window with bidirectional synchronization, the unified Option A UPS Power Integrity Cockpit, non-intrusive Observer Mode storage adapters for FygoOS, ZettOS, UGOS, TrueNAS SCALE, and Proxmox VE, an in-app self-updater with Stable vs. Edge channel selection, an automatic desktop icon collision avoidance and grid reallocation engine, advanced storage Platform Abstraction Layer (PAL) with Btrfs chunk allocation and OpenZFS pool member discovery, eMMC OS drive isolation for Zettlab D4 hardware, thermal fan watchdog scrub protections, QMP virtual machine block resize, real-time active listening socket telemetry, automated Samba sidecar user synchronization, full WAI-ARIA and WCAG 2.1 AA accessibility compliance, and complete 5-language dictionary parity (1,100 keys across EN, DE, ZH, FR, ES):

- **Dedicated Containers Desktop Window & Dock Synchronization**:
  - **Standalone Window App (`#containers-manager-window`)**: Registered with DockManager (`#i-chip`), taskbar, and Spotlight palette (`Cmd+K` -> `>containers`).
  - **Permanent Desktop Icon**: Dedicated first-class desktop icon (`containers-desktop-icon`) anchored alongside Mission Control and Virtual Machines.
  - **Two-Way Synchronization**: Seamless bidirectional sync between the dedicated Containers window and the embedded Mission Control Containers tab, featuring 1-click pop-out and return toggles.
  - **Compose Stacks & App Catalog**: Full access to multi-container stack synthesis, live log streaming, container inspection, terminal console, and the 25+ 1-click app catalog from both surfaces.

- **Unified UPS Power Integrity Cockpit (Option A)**:
  - **Single-Screen Information Architecture**: Replaced multi-layer nested subtabs and drawers with a cohesive Power Cockpit in Mission Control (`#mgmt-pane-ups`).
  - **2.5D Animated Digital Twin**: Dynamic SVG power flow visualizer (`#ups-flow-svg`) featuring animated electron particles showing real-time utility AC vs. battery energy flow.
  - **Active Telemetry Grid**: Instant live status cards for battery charge %, estimated runtime, load wattage, line voltage, and operational state.
  - **Inline Safe Shutdown Controls**: In-page policy configuration for battery percentage thresholds (5%–50%), runtime remaining minutes (2–30 min), and immediate graceful shutdown action toggles.
  - **Interactive Battery Drills**: 1-click trigger buttons for on-demand UPS self-tests and simulated power outage drills with event logging.
  - **Outage Event Ledger**: Historical table recording power events, grid failures, battery switchovers, and restoration timestamps.
  - **Top-Bar Power Pill (`#top-ups-pill`)**: Real-time status badge with color-coded charging and battery level indicators for fast 1-click access from anywhere in the OS.
  - **Universal NUT & APCUPSD Auto-Discovery**: Automatic fallback and detection across standard NUT daemons (port 3493) and Unraid APCUPSD daemons (`localhost:3551`).

- **Universal Observer Mode Storage Adapters**:
  - **Host OS Agnosticism**: Dedicated non-intrusive storage adapters for **FygoOS**, **ZettOS**, **UGOS (Ugreen NAS OS)**, **TrueNAS SCALE**, **Proxmox VE**, and **Generic Linux Observer**.
  - **Non-Intrusive Telemetry (`is_observer_mode = True`)**: Discovers native storage pools, Btrfs subvolumes, ZFS vdevs, and drive topology without modifying host configs or interrupting host background services.
  - **Dynamic Environment Override**: Optional manual adapter selection via `ZETTNAS_OBSERVER_ADAPTER` (`auto`, `generic`, `fygoos`, `zettos`, `ugos`, `truenas`, `proxmox`, `unraid`).

- **Release Channel Opt-In & In-App Self-Updater**:
  - **Stable vs. Edge Channels**: Administrators can choose between tagged production releases (**Stable**) or the latest GitHub commits (**Edge**) directly in Mission Control System & Identity.
  - **Live Commit Inspection**: Compares running commit SHA against GitHub repository `origin/main` to surface available features and commit descriptions.
  - **1-Click Self-Update Trigger (`POST /api/system/updates/apply`)**: Pulls target container image via Docker socket, orchestrates container recreation, and polls health check endpoints to ensure uninterrupted availability.

- **Desktop Icon Collision Avoidance & Grid Alignment Engine**:
  - **Spatial Collision Detection (`isPositionOccupied`)**: Computes Euclidean distance ($\Delta X < 80\text{px}$, $\Delta Y < 70\text{px}$) to identify overlapping icons.
  - **Dynamic Slot Re-allocation (`findNextFreeSlot`)**: Automatically cascades colliding icons down the column (`top + 112px`), wrapping to adjacent columns if the screen height boundary is met.
  - **Legacy Profile Migration**: Automatically migrates existing user browser profiles where icons were saved at legacy coordinates, eliminating overlaps between Containers, File Explorer, and Virtual Machines.
  - **Drag & Drop Snapping Guard**: Dropping an icon on top of an existing icon automatically repels it to the nearest unoccupied grid slot.
  - **Grid Snapping Guard**: `alignDesktopGrid()` tracks placed slots to prevent multiple icons from snapping into identical coordinates.
  - **Shortcut Placement**: `calculateNextAvailablePosition()` inspects live DOM `.chassis-hero-box` elements, built-in definitions, and `localStorage` so newly added shortcuts never collide with existing apps.

- **Mission Control Restructuring (The 7-Pillar Architecture)**:
  - **Seven Core Pillars**: Sidebar and HUB re-architected into 7 intuitive, discoverable domains: *Dashboard & Telemetry*, *Storage & Disks*, *Containers & Apps*, *Virtual Machines*, *Network & Sharing*, *Hardware & Power*, and *System & Identity*.
  - **Virtual Machines Pillar**: Dedicated first-class management center in Mission Control with active VM cards, resource telemetry, and 1-click creation wizard launcher.
  - **File Sharing Services**: Centralized Samba (SMB), NFS exports, and WebDAV server configuration grouped under Network & Sharing.
  - **Consolidated Hardware & Power Subsystems**: Thermal cooling fan curves, ARGB LED lightbar effects, front LCD dashboard controls, and UPS battery telemetry unified into Hardware & Power.
  - **100% Backward Compatibility**: Complete preservation of all legacy `SUBPANE_MAP` routes and deep links (screensaver, wallpaper, theme, dock, glass, etc.).

- **Storage Platform Abstraction Layer (PAL) & Hardware Safety**:
  - **eMMC OS Drive Isolation**: Automatic discovery and isolation of `/dev/mmcblk*` internal storage devices on Zettlab D4 and Aoostar appliances, preventing invalid and destructive SMART polling.
  - **Btrfs Chunk Allocation & Topology**: Accurate calculation of unallocated space, single vs raid1 metadata chunks, and data device usage.
  - **OpenZFS Physical Topology**: `zpool status -P` parsing into structured `PoolMember` objects with device paths, mirror groups, and vdev levels.
  - **Thermal Watchdog Scrub Safety**: Automatic Zero RPM inhibition during background Btrfs balances and ZFS scrubs to protect drives from overheating under sustained I/O load.
  - **Front Panel LCD & ARGB Subsystems**: Native 16bpp framebuffer auto-detection (`BGR;16`) for secondary LCD panels, ARGB speed double-inversion fix, and daytime lighting restore.
  - **Zero-Wake Disk Safety**: All SMART and drive temperature queries strictly enforce `smartctl -n standby`, preserving disk spindown and platter sleep.

- **Virtualization, Network & Sharing Hardening**:
  - **QMP VM Block Device Resize**: Explicit device ID assignment (`id=drive0`, `id=sdisk{idx}`) enabling reliable runtime disk expansion via QEMU QMP commands.
  - **Orphaned VM Disk Purging**: Automatic cleanup of virtual disk images and snapshots on guest deletion (`purge_disks=True`).
  - **Active Listening Ports Inspector**: Real-time host socket inspector correlating listening TCP and UDP ports with NAS services and Docker container port bindings.
  - **WireGuard Peer Security**: Automatic redaction of private and preshared keys in WireGuard telemetry.
  - **Automated Samba Sidecar Synchronization**: Event-driven user credentials synchronization directly to `smbpasswd` in the `zettnas-samba` sidecar container via Docker Exec API.

- **Frontend Performance, Accessibility (a11y) & Localization (i18n)**:
  - **Keyed DOM Reconciler Pre-Pruning**: Eliminated layout thrashing and cascading shift mutations in `reconcileKeyedTable()` by pre-pruning stale nodes before table insertion loops.
  - **File Explorer Instance Lifecycle**: Resolved primary window teardown bug, ensuring idempotent re-binding of viewport and ResizeObserver upon re-opening.
  - **GPU Compositing Optimization**: `.window-dragging` disabling expensive `backdrop-filter` and child pointer-events during window drag for fluid 60fps movement.
  - **Offscreen Containment**: `content-visibility: auto` paired with `contain-intrinsic-size` on inactive Mission Control tabs.
  - **WAI-ARIA Standards**: Complete `role="tablist"`, `role="tab"`, `role="tabpanel"`, and dynamic `aria-selected` tracking across sidebar and inner tabs; `role="grid"` and `role="row"` in File Explorer; W3C roving tabindex on Dock items.
  - **Keyboard Ergonomics**: `F2` single-item rename hotkey and `Ctrl+F` / `Cmd+F` in-window search focus in File Explorer; unbind memory leak fix on Quick Look modal dismiss.
  - **Theme Contrast Compliance**: `--muted: #8493a5` in Cyber Teal (WCAG AA compliant) and `--crit: #ff6b6b` in Amber CRT and Yak Bronze; system font fallback stacks.
  - **100% 5-Language Parity**: 1,100 translation keys populated with 100% identical coverage across English, German, Simplified Chinese, French, and Spanish.

- **Testing Pipeline & CI/CD Acceleration**:
  - **Pytest Acceleration**: Argon2 test hashing optimizations and cached tokens reducing Pytest test execution times by > 50% across 620 tests.
  - **Isolated Worker Sandboxes**: Dynamic per-worker test sandboxes (`SANDBOX/data_{worker_id}`) enabling safe parallel test execution (`pytest -n auto`).
  - **Vitest jsdom Optimization**: `pool: 'vmThreads'` and global canvas/ResizeObserver test polyfills reducing Vitest runtime by 65% across 65 test files and 494 tests.
  - **Pre-Commit & Multi-Arch Hardening**: Container-aware path mapping in git pre-commit hooks, multi-arch `qemu-system-arm` Dockerfile provisioning, and GitHub Actions workflow concurrency controls.

## v1.7.0 (2026-10-12) - Stable
### 🚀 Virtual Machines, File Explorer Grid View, Cloud OAuth Assistant & Enterprise Networking

This major milestone expands ZettNAS Toolkit into a complete virtualization and enterprise networking workstation. Version 1.7.0 introduces a dedicated Virtual Machines (VM) Desktop Application with dynamic elastic resource budgeting and an official OS catalog, a redesigned File Explorer with responsive Icon Grid View, multi-instance window workflows and recursive merge, an in-app Cloud Remote OAuth assistant with mobile QR pairing, Combined LAN throughput telemetry, 1-click Tailscale and WireGuard zero-trust mesh networking, OpenZFS RAIDZ pool provisioning, an inbound SFTP server, and DMTF Redfish / SNMP telemetry standards:

- **Virtual Machines (VM) Desktop Application & Hypervisor Engine**:
  - **Dedicated Desktop Window (`#vm-manager-window`)**: Registered with DockManager and Spotlight palette (`Cmd+K` -> `>vms`), featuring live hypervisor telemetry, KVM virtualization status, active VM counts, and aggregated vCPU/RAM allocation.
  - **Dynamic Elastic Resource Budgeting**: Automatically calculates safe host memory headroom (`Host Reserve = max(2GB, 0.10 * Total RAM)`) dynamically scaling from 32GB to 96GB/256GB host servers. Features dynamic vCPU/RAM allocation sliders with real-time headroom visualization, thread overcommit warnings, and an Advanced Override switch for power users.
  - **Curated Official ISO Catalog**: Integrated 1-click download manager for verified, official distribution images (Ubuntu Server 24.04 LTS, Debian 12 Bookworm, Alpine Linux 3.20, Fedora Server 40, TrueNAS SCALE, Windows Server Evaluation, and VirtIO Windows Drivers ISO) with real-time background download progress and SHA-256 verification.
  - **Local ISO Drag-and-Drop Uploader**: Direct browser upload for custom ISO images to `/mnt/user/isos` with chunked transfer progress bars.
  - **In-Browser Interactive Web Console (`#vm-console-window`)**: Low-latency VNC web console powered by `@novnc/novnc` with WebSocket streaming, Canvas hardware rendering, full-screen toggle, and quick Ctrl+Alt+Del signal dispatch.
  - **Multi-Protocol Connection Modal ("Join VM")**: Integrated connection sheet offering 1-click clipboard copy for SSH terminal commands (`ssh root@<ip>`), VNC viewer URIs (`vnc://<host>:<port>`), and direct Web Console launch with fallback clipboard compatibility for non-HTTPS contexts.
  - **VirtIO-FS & Volume Mapping**: Seamless host directory pass-through (e.g. `/mnt/storage` or `/mnt/user/appdata`) via VirtIO-FS/9p and secondary virtual disk attachment.

- **File Explorer Desktop App Overhaul**:
  - **Icon Grid View & List View**: Toggle between a responsive, multi-column grid of file and folder tiles with thumbnail previews and a detailed sortable list view with persistent preference caching in `localStorage`.
  - **Multi-Instance Window Support**: Launch independent File Explorer instances simultaneously from the Dock or Context menu, enabling side-by-side folder navigation and cross-window drag-and-drop file operations.
  - **Keyboard Range Selection (`Shift + Up/Down/Space`)**: Full multi-item keyboard navigation and range selection with complete event isolation, preventing keystroke leakage to underlying desktop icons.
  - **Non-Destructive Recursive Directory Merge**: Unified collision engine supporting atomic folder merging (`CollisionPolicy.MERGE`), cross-device `EXDEV` move boundaries, and native glassmorphic collision modals for Cut/Paste and Drag-and-Drop operations.

- **Cloud Remote Gateway & In-App OAuth Assistant**:
  - **In-App OAuth Authorization**: Streamlined 1-click authentication flow for cloud storage remotes (Microsoft OneDrive, Google Drive, Dropbox, Box, Nextcloud) with PKCE token exchange and instant connection testing.
  - **Explicit Authorization Trigger**: Fixed unintended immediate window pop-ups upon cloud provider selection; authentication flow is now strictly initiated by user confirmation.
  - **Mobile QR Code Assistant**: Generated via `qrcode` library, allowing administrators to complete cloud OAuth authorization workflows on mobile devices or out-of-band browsers.
  - **Native Confirmation Dialogs**: Custom glassmorphic modals replacing default browser `confirm()` pop-ups during cloud drive or bucket deletion.
  - **Real-Time Connection Diagnostics**: Instant visual success badges and latency verification for validated cloud storage connections.

- **Enterprise Network, Virtual Switch & Zero-Trust Mesh**:
  - **Combined LAN Throughput Telemetry**: Aggregate network throughput metrics and real-time SVG sparklines combining all active physical NICs (`eth0`, `eth1`, `bond0`) into a unified interface card.
  - **1-Click Tailscale SSO Integration**: Native zero-trust mesh network provisioning with QR code login, device connectivity status, and optional exit node advertisement.
  - **WireGuard Mobile QR Configuration Export**: Instant mobile VPN configuration via scannable SVG QR codes and one-click `.conf` client profile downloads.
  - **802.1Q VLAN Tagging & Link Aggregation**: Support for IEEE 802.3ad (LACP), active-backup, and balance-xor bonding modes directly in Mission Control.
  - **Canary Rollback Watchdog**: Automated 30-second ping verification guard reverting invalid network configurations automatically to prevent loss of remote server access.

- **Storage Topology, OpenZFS & Inbound SFTP Subsystem**:
  - **OpenZFS RAIDZ Provisioning**: Direct creation and management of RAIDZ1, RAIDZ2, RAIDZ3, mirrors, and striped storage pools within the Platform Abstraction Layer (PAL).
  - **Inbound SFTP Subsystem**: Secure drop-in SFTP server with chrooted user homes, port configuration, and public key authentication.
  - **NPU Neural Accelerator Discovery**: Automatic detection of Intel AI Boost / NPU neural accelerator devices (`/dev/accel/accel0`).
  - **2.5D UPS Power Flow Digital Twin**: Real-time animated SVG power routing telemetry for NUT-supported uninterruptible power supplies.
  - **WORM Immutable Snapshots**: Enterprise Write-Once-Read-Many ransomware protection with legal hold timers and immutable snapshot schedules.

- **Enterprise Standards, DMTF Redfish & SNMP Monitoring**:
  - **DMTF Redfish REST API (`/redfish/v1/`)**: In-memory standard out-of-band management endpoints for Chassis, Thermal, Systems, and Storage.
  - **SNMP v2c/v3 Telemetry Engine**: Standard MIB counters for homelab monitoring platforms (Grafana, Zabbix, PRTG).
  - **High-Concurrency SQLite WAL Optimizations**: Fine-tuned database connection pools and connection timeout handling for heavy background telemetry loads.

## v1.6.0 (2026-10-10) - Stable
### 🛡️ Universal Multi-User RBAC, Enterprise Notifications, Hyper-Backup & Modern Desktop OS

This landmark release transforms ZettNAS Workbench into an enterprise-ready, cross-platform NAS operating environment. Peer-reviewed across multiple systems engineering disciplines, v1.6.0 introduces an enterprise SQLite-backed Multi-User & RBAC engine, multi-channel alerting with Apprise, 3-2-1 Hyper-Backup and disaster recovery, a universal Platform Abstraction Layer (PAL) with Btrfs/Unraid/ZFS coexistence, an in-place Docker Compose Stack Editor, an interactive visual Network Topology inspector, and deep Desktop OS personalization with macOS-style dock magnification, dynamic hardware detection, and an OLED pure black theme:

- **Enterprise Identity, Multi-User & Granular RBAC (Phases 1–5)**:
  - **SQLite WAL User Store (`users.db`)**: High-performance persistence layer operating in Write-Ahead Logging (WAL) mode for users, roles, sessions, scoped API tokens, and structured security audit logs. Features transparent zero-downtime migration from legacy `security.json` and `sessions.json`.
  - **Argon2id Cryptographic Security**: Upgraded credential hashing to RFC 9106 Argon2id (`m=64MB`, `t=3`, `p=4`) with automated transparent rehash on valid user login.
  - **Multi-Factor Authentication (MFA / 2FA)**: RFC 6238 TOTP implementation with QR provisioning (`otpauth://`), time-drift tolerance, replay attack prevention, and 8 single-use cryptographically hashed recovery codes.
  - **Enterprise SSO & Reverse Proxy Header Auth**: Native support for `X-Forwarded-User`, `Remote-User`, and `X-Forwarded-Email` headers from Authelia, Authentik, Traefik, and Cloudflare Access with trusted subnet validation.
  - **Granular RBAC Scope Taxonomy**: Role-based access control with standard roles (`SuperAdmin`, `StorageAdmin`, `AppOperator`, `BackupOperator`, `ShareUser`, `Auditor`) and granular permission scopes (`system:*`, `storage:*`, `shares:*`, `containers:*`, `users:*`, `hardware:*`, `logs:*`).
  - **Scoped API Tokens & Service Accounts**: Token provisioning with customizable scope matrices, CIDR whitelisting, expiration timestamps, and masked secret previews (`zat_****`).
  - **Desktop UX & Authentication Overhaul**: Dual-mode login screen (User Avatar Chooser vs Classic Mode), 6-digit numeric OTP challenge, acrylic glassmorphic Inactivity Auto-Lock screen (`Cmd+L`), and top-bar user account pill and flyout.
  - **Private Home Isolation & Multi-User WebDAV**: Automatic home directory provisioning (`/mnt/user/homes/<username>`) with 0700 permissions, per-user desktop state synchronization (wallpaper, theme, dock pins), and WebDAV authentication proxy.

- **Universal Storage, Multi-Protocol HAL & Platform Abstraction Layer (PAL)**:
  - **Multi-Protocol S.M.A.R.T. Engine**: Universal drive diagnostics supporting SATA (`-d sat`), NVMe (`-d nvme`), SAS (`-d scsi`), and USB bridge enclosures (`-d sntrealtek`, `-d sntjmicron`).
  - **ATA Zero-Wake Spindown Safeguard**: Uses `smartctl -n standby` to query telemetry and temperatures without waking sleeping hard drive platters.
  - **Virtual Block Device Filtering**: Automatically filters out zram, loop devices, and zero-byte virtual blocks from physical disk discovery.
  - **Dynamic 2.5D Parametric Chassis Visualizer**: Dynamically models custom drive counts and backplanes beyond fixed 4/6/8 bay enclosures. Includes an interactive Bay Slots Mapping modal for drag-to-reorder disk identification and quad-action locate strobe.
  - **Platform Abstraction Layer (PAL)**: Dynamic coexistence between Unraid array management and generic Linux storage engines (Btrfs RAID 0/1/5/6/10, mdadm, and ZFS).
  - **Samba Port 445 Paradox Resolution**: Automatically probes port 445; acts as Host Share Auditor on appliance hosts (Unraid/TrueNAS) or provisions active Samba sidecars on Generic Linux.
  - **Universal WebDAV & Rclone Multi-Cloud Gateway**: Zero-conflict WebDAV file server (Port `8084`) and Rclone cloud engine supporting 20+ remote providers (S3, Backblaze B2, Google Drive, Dropbox) directly browseable in File Explorer.

- **Enterprise Multi-Channel Notifications & Alert Routing**:
  - **Unified Apprise Integration**: Native dispatch across Discord (webhooks), Telegram (bot token & chat ID), Email/SMTP (TLS/SSL auth), ntfy (topics & self-hosted servers), Pushover, Gotify, generic webhooks, and raw Apprise URLs.
  - **Mission Control Setup Wizards**: Dedicated `#mgmt-pane-notifications` tab with visual channel cards, active/disabled status badges, 1-click in-place test dispatches, and secret masking.
  - **Dock Notification Center Deep-Link**: Quick header gear button in the Dock's notification flyout linking straight to notification channel settings.
  - **Granular Alert Triggers & Thresholds**: Configurable event rules for S.M.A.R.T. degradation velocity, hard drive and CPU thermal ceilings, fan stalls, UPS power interrupts, container events, and backup status.

- **Hyper-Backup & Disaster Recovery Subsystem**:
  - **3-2-1 Backup Engine**: Automated pipeline supporting local filesystem snapshots and off-site cloud replication via Rclone.
  - **Automated Scheduling & Pruning**: Configurable cron schedules with automated retention policies (hourly, daily, weekly, monthly prune).
  - **1-Click Snapshot Rollback**: Instant filesystem snapshot restoration with transactional safety.
  - **Sanitized Backup Archives**: System configuration exports with automatic exclusion of credentials, API tokens, and sensitive keys.

- **Docker Containers, Compose Stacks & App Catalog**:
  - **Top-Level Mission Control Menu**: Elevated "Apps & Containers" to a primary top-level sidebar menu item with live running container count badges.
  - **In-Place Compose Stack Inspector & Editor**: Interactive editor for `docker-compose.yml` stacks and container configurations with syntax highlighting, validation, and live restart triggers.
  - **Native UI Dialogs & Stack Picker**: Custom glassmorphic modals replacing native browser `prompt()` and `confirm()` dialogs.
  - **Container Mutator & Update Engine**: Clickable container update badges, individual container updates, and "Update All" with automatic image pull, recreate, and rollback protection.
  - **Docker Cleanup & External Templates**: URL-encoded Docker prune filters and support for external app templates (Portainer, Lissy93).

- **Visual Network Topology & Virtual Switch Inspector**:
  - **Interactive Network Interface Cards**: Visual SVG cards for physical interfaces, virtual bridges, and bonding interfaces (`bond0`) with live link speeds, MTU, duplex, and IPv4/IPv6 addresses.
  - **Real-Time Throughput Sparklines**: Keyed zero-flicker table reconciler and SVG throughput graphs for live RX/TX network traffic.

- **Structured Diagnostics & Correlation Tracing**:
  - **Structured JSON Logging**: Uniform JSON logging with UUID `x-correlation-id` request tracing across all API endpoints, SSE streams, and background daemons.
  - **1-Click Anonymized Diagnostics Bundle**: One-click download of sanitized system diagnostics with automatic redaction of passwords, tokens, public IPs, and user hashes.

- **Desktop OS Personalization & UX Polish**:
  - **Visual Wallpaper Gallery Grid**: Thumbnail grid with lazy loading, active wallpaper indicators, drag-and-drop file ingestion, and custom modal for rename/delete.
  - **Parabolic Dock Magnification**: Smooth macOS-style magnification on hover, configurable dock positioning (Bottom, Left, Right), and dynamic desktop workspace bounds.
  - **Acrylic Glassmorphism Controls**: Sliders for blur strength, opacity, and specular highlights (disabled by default for clean contrast).
  - **Themes & Instant Yak Switching**: Cyber Teal, Amber CRT, Emerald Matrix, Sapphire Ice, Amethyst, Crimson, Yak Bronze, and Pure OLED Black (`theme-oled`). Instant wallpaper switch to Yak wallpaper when Yak theme is selected.
  - **Desktop Shortcuts & Context Menu**: Right-click desktop workspace menu with deduplication and alignment tools; custom desktop shortcuts for Containers, Storage, and Activity Monitor.

- **Dynamic Hardware HAL & Custom Chassis Features**:
  - **Dynamic Hardware Settings Button**: Automatically detects whether host has custom appliance hardware (Physical LCD panel `/dev/fb0`, front copy button, SD/TF card slot as on ZETTLABS D6U / Aoostar WTR) vs generic servers, intelligently hiding unsupported menus.
  - **Dynamic MCU & FB Status Badges**: Top-bar MCU (`/dev/ttyACM0`) and FB (`/dev/fb0`) status badges automatically hide if the physical peripheral is not connected.
  - **Universal Card Re-ordering**: Card locking and drag-to-reorder now works universally across all 4 drawer tabs (Dashboard Layout, LED Strip Bar, Fans, Copy Button).

## v1.5.0 (2026-10-08) - Stable
### 🚀 Master UI/UX Evolution & System Hardening (Phases 1–5 Complete)

This major production release elevates ZettNAS Workbench into the premier homelab and NAS operating experience. It delivers next-generation desktop window management, physical chassis digital twins, a curated 25+ container app catalog, in-browser container execution terminals, a universal Spotlight command palette (`Cmd+K`), and a mobile PWA touch experience with zero bundle bloat and complete hardware/OS agnosticism:

- **Phase 1: Core Desktop OS & Window Gestures**:
  - **8-Zone Aero Snap & Acrylic Lens**: Unified pointer capture window tiling supporting edge halves and 4 corner quarters with acrylic translucent snap preview ghost (`#window-snap-ghost`).
  - **Snap Assist Hover Flyout**: Hovering over the maximize button reveals interactive quick-tile layouts (Left/Right half, Full, Top/Bottom split).
  - **A11y & Visual Contrast Overhaul**: WCAG 2.2 AA compliant focus rings adapting across all 7 desktop themes + new `theme-oled` Pure Black theme. Added live `#a11y-live-announcer` screen reader notifications for window snapping and docking operations.

- **Phase 2: Physical Chassis & Storage Visualizer**:
  - **Parametric 2.5D SVG Chassis Digital Twin**: Dynamically models Zettlab D4 (4-bay), D6 (6-bay), D8 (8-bay), and DIY enclosures with live bay drive presence, model tags, and spindown platter animations.
  - **Thermal Heatmap Engine**: Per-bay color-coded heatmaps based on live disk temperature sensors.
  - **Quad-Action "Locate Drive" Strobe**: Non-destructive physical disk locator triggering drive read activity pulses, chassis ARGB alerts, and zero-asset Web Audio high-visibility sonic chirps.
  - **30-Day S.M.A.R.T. Degradation Velocity Sparklines**: Historical degradation trends (reallocated sectors, pending sectors, NVMe wear) embedded into drive diagnostics with predictive health warnings.

- **Phase 3: Container App Catalog & Web Terminal**:
  - **Curated 25+ Homelab App Catalog**: Built-in 1-click application templates spanning Media (Jellyfin, Plex, Emby, Audiobookshelf, Calibre-web), Cloud & Photos (Immich, PhotoPrism, Nextcloud), Automation (Home Assistant, Node-RED, Scrypted, Zigbee2MQTT), Utilities (Vaultwarden, Pi-hole, AdGuard Home, NPM, Uptime Kuma), and Downloads (Radarr, Sonarr, Prowlarr, Bazarr, qBittorrent, Transmission, SABnzbd).
  - **Pre-flight Port Conflict Resolver**: Probes host sockets and container listeners, automatically recommending the next free host port on conflict with live Docker Compose synthesis.
  - **In-Browser Container Web Terminal**: Interactive terminal tab in the Container Inspector modal allowing live shell execution (`/bin/sh` / `/bin/bash`), command history (`Up`/`Down` arrows), and clean terminal output streaming.

- **Phase 4: Spotlight Universal Command Palette & Desktop Workspace**:
  - **Universal Command Palette (`Cmd+K` / `Ctrl+K`)**: Floating glassmorphic spotlight search across applications, active Docker containers, storage browse roots, and hardware quick-actions (`>reboot`, `>spindown`, `>quiet fans`, `>turbo`, `>theme oled`, `>theme cyber`, `>refresh`).
  - **Desktop Lasso Marquee Selection**: Click-and-drag desktop wallpaper marquee selection with boundary intersection detection for desktop icons.
  - **Desktop Context Menu**: Right-click desktop menu featuring Command Palette (`Cmd+K`), Mission Control, File Explorer, Refresh, Align to Grid, and Sort by Name.

- **Phase 5: Mobile PWA, Responsive Touch & Haptics**:
  - **Mobile PWA Capabilities**: Full standalone web app manifest (`manifest.json`) and mobile viewport optimization for mobile home screen installation.
  - **Tactile Touch Haptics Engine (`triggerHaptic`)**: Subtle tactile vibration feedback on window snapping, toast notifications, and interactive controls via `navigator.vibrate()`.
  - **Comprehensive Production Certification**: 100% test pass rate across 295 Pytest backend tests and 110 Vitest frontend tests.

- **Production Audit & System Hardening (Batches 1–5)**:
  - **API Token SHA-256 Hashing**: Stored tokens are cryptographically hashed using SHA-256 with opaque UUID identifiers. `GET /api/tokens` returns masked secrets (`zat_****`) and UUIDs, preventing token leakage. Added automated legacy plaintext token migration and constant-time digest verification.
  - **Symlink Path Containment**: Hardened `_safe_fs_target` and `fs_upload` with strict `resolve_within` canonicalization across `ALLOWED_BROWSE_ROOTS`, rejecting symlink escapes with HTTP 403.
  - **Zip Slip & Zip Bomb Protection**: Reinforced `restore_backup_archive` with symlink rejection (`0o120000`), a 50MB decompression limit, a 1000-member limit, and Python 3.12 `filter="data"`. Excluded `api_tokens.json` from backup exports.
  - **Trusted Proxy CIDR Enforcement**: Restricted Uvicorn `forwarded_allow_ips` from wildcard `*` to `TRUSTED_PROXIES` (defaulting to local loopback `127.0.0.1`), preventing brute-force lockout spoofing.
  - **Auth Rate-Limiter Pruning**: Added automatic TTL expiry pruning to `_failures` dictionary to prevent unbounded memory growth from IP brute-force attempts.
  - **Headless Server Deployment Safety**: Removed mandatory `--device=/dev/fb0` and `--device=/dev/dri` from default Unraid XML template `<ExtraParams>`, preventing container boot crashes on headless hosts.

- **Batch 2: Thermal Safety & Hardware Engine Stabilization**:
  - **Sensor Fault Failsafe Duty**: Hardened `calc_curve_pwm()` in `fans.py` to return `FAN_FAILSAFE_PWM` (150/183 duty cycle, ~82%) whenever sensor readings are missing, None, or invalid, preventing thermal runaway on sensor bus faults.
  - **Synchronous UPS Failsafe Sync**: Joined the filesystem flush worker thread with a strict 10.0s timeout before signaling `_signal_host_powerdown()`, guaranteeing page cache commit before shutdown.
  - **Zero RPM Gating for Under-Populated & All-Flash Arrays**: Fixed Zone 2 lockout when fewer than 5 disks are present (`zone2_disks == []`) and enabled NVMe temperature-based Zero RPM for all-flash arrays (`sata_disks == []`). Added default NVMe cooling ramp (50°C -> 95 PWM, 75°C -> 183 PWM).
  - **Framebuffer Deferred-I/O Synchronization**: Added explicit `fb_mem.flush()` after mmap framebuffer byte copies in `lcd_renderer.py` for tear-free output on Linux deferred-I/O displays.
  - **SMART Velocity Time Delta Validation**: Prevented false-positive stuck pending sector alarms by requiring at least 2 readings spanning $\ge 44$ hours. Integrated NVMe wear percentage and media integrity errors into velocity scoring.
  - **UPS Prober Gateway Network Scoping**: Constrained Docker gateway socket probe to private Docker bridge subnets (`172.16.0.0/12`), preventing port 3551/3493 probes to LAN routers in host networking mode.

- **Batch 3: Backend Concurrency & Database Resilience**:
  - **Event Loop Decoupling**: Offloaded cold-boot `collect()` in `stats.py` to `asyncio.to_thread(collect)` to eliminate event loop blocking during initial SSE connections. Offloaded file deletion, backup archive extraction, and wallpaper image writes to worker threadpools.
  - **SSE Telemetry Connection Throttling**: Introduced `MAX_SSE_SUBSCRIBERS = 32` capacity check with HTTP 429 response, preventing client tab proliferation from exhausting Uvicorn worker pools.
  - **Decoupled Global State Lock from Disk fsync**: Cloned the event log inside `Z_STATE.lock` and executed `atomic_write_json(EVENTS_FILE)` outside the mutex in `add_event()`, ensuring the 1-second fan PWM loop never stalls on storage I/O wait.
  - **SQLite Connection & WAL Pragma Optimization**: Configured `busy_timeout=15000` (15s) in `get_db_connection()`, eliminated redundant per-connection `PRAGMA journal_mode=WAL` executions, and established connection reuse in `query_smart_velocity` and `query_all_smart_velocities`.
  - **Graceful Daemon Shutdown Lifecycles**: Updated `stats_collector_daemon`, `smart_poller_daemon`, `fan_watchdog_daemon`, and `_docker_telemetry_worker` to exit cleanly on `Z_STATE.shutting_down` with responsive sleep intervals and guaranteed socket cleanup.

- **Batch 4: Container Orchestration & DevOps Reliability**:
  - **Container Mutator Self-Termination Protection**: Added pre-flight check in `container_mutator.py` that inspects container hostname and image identifiers, rejecting recreation of `zettnas-toolkit` with HTTP 400.
  - **Dual-Stack Host Port Conflict Detection**: Upgraded `check_port_available()` to inspect host procfs socket tables (`/host/proc/net/tcp`, `/host/proc/net/tcp6`, `/proc/net/tcp`) for active listeners in addition to container socket binding.
  - **Compose Synthesizer Runtime Mount Filtering**: Filtered internal Docker runtime mounts (`/etc/resolv.conf`, `/etc/hostname`, `/etc/hosts`, `/dev/shm`) from synthesized OCI Compose files, preventing deployment conflicts.
  - **TTY Container Log Stream Decoding**: Added raw line-stream fallback in `get_container_logs_chunk` for containers running with `Tty: true` without 8-byte multiplexed headers.
  - **CI/CD Action Pinning**: Pinned verified stable GitHub Actions (`actions/checkout@v4`, `actions/setup-python@v5`, `actions/setup-node@v4`, `docker/build-push-action@v6`) across `.github/workflows/ci.yml`.
  - **Multi-Arch Dockerfile Assets**: Added `libgl1-mesa-dri`, `mesa-va-drivers`, `fonts-noto-cjk`, and `fonts-noto-color-emoji` to prevent tofu glyphs (`□□□`) on physical LCD displays and enable hardware acceleration.

- **Batch 5: Frontend Desktop OS & UX Excellence**:
  - **Background Tab Telemetry Stalling Bypass**: Updated `frontend/src/event-bus.js` to bypass `requestAnimationFrame` coalescing when `document.hidden` is true, ensuring continuous background telemetry ingestion.
  - **Eliminated Synchronous Layout Thrashing**: Replaced `el.innerText` with layout-independent `el.textContent` in `a11y.js` `enhanceInteractiveElements()`, eliminating layout reflow thrashing inside `MutationObserver`.
  - **Container Inspector Window Layering**: Added `container-inspector-window` to `isDesktopApp` whitelist in `dock.js`, integrating it into dynamic desktop window z-index layering.
  - **Pointer Events Touch Window Dragging**: Upgraded window dragging in `dock.js` to unified Pointer Events (`pointerdown`, `pointermove`, `pointerup`, `pointercancel`, `setPointerCapture`), enabling smooth touchscreen window dragging.
  - **In-Memory Secret Handling**: Replaced plain DOM attributes (`data-raw`, `data-val`) in `container-modal.js` with an in-memory JavaScript `Map`, keeping credentials strictly out of DOM inspection.
  - **Monotonic Fan Curve Constraints**: Enforced monotonic PWM constraints (`p = Math.max(p, pts[dragIndex - 1][1])`) in `fan-control.js` to prevent inverted curve configurations.
  - **CSS Token Scoping**: Implemented hierarchical custom properties (`--desktop-accent`, `--desktop-ok2`, `--lcd-accent`, `--lcd-ok2`) and isolated `#screen`, `#console-window`, and `#mini-lcd-canvas`, ensuring desktop appearance accent changes never bleed into the physical LCD or console display.
  - **Test Suite Expansion**: Added unit and integration test suites across all 5 batches, achieving 100% pass rates across 286 Pytest backend tests and 85 Vitest frontend tests.

## v1.4.3 (2026-10-08) - Stable
### 🐳 Enterprise Container Orchestration (Dynamic Compose Synthesizer, Live Logs, Atomic Port Reconfig & Zero-Downtime Resource Tuning) & Strict Theme Isolation

This major release introduces a hardware- and OS-agnostic container management layer, peer-reviewed by an independent Principal Systems Architect. It empowers users to inspect, reverse-engineer Docker Compose configurations, modify published ports atomically with rollback protection, stream multiplexed logs, tune resources on running containers with zero downtime, and enjoy completely decoupled styling between the physical LCD screen and desktop web workspace:

- **Hardware-Agnostic & OS-Agnostic Architecture (HAL & PAL)**:
  - **Dynamic Hardware Abstraction Layer (HAL)**: Added dynamic device detection across hardware vendors without hardcoded chipset paths. Automatically surfaces badges for Intel GPU (`[GPU]`, i915 / Intel Xe), AMD GPU (`[ROCm]`, amdgpu), NVIDIA GPU (`[NVIDIA]`, NVIDIA Container Runtime), and Google Coral Edge TPU (`[TPU]`).
  - **Pure Docker Engine API Compliance (PAL)**: Runs 100% through the standard Docker daemon socket (`/var/run/docker.sock` or TCP socket) without host shellouts, `sudo`, or external CLI dependencies. Operates seamlessly on Debian, Ubuntu, TrueNAS SCALE, Proxmox VE, Arch Linux, Alpine, and Unraid OS.
  - **Stack Classification**: Automatically detects and groups containers by OCI Compose v2 labels (`com.docker.compose.project`), Unraid template metadata, and standalone definitions.
- **Dynamic Docker Compose Synthesizer (OCI Compose Spec v3.8+)**:
  - **Reconstruction Engine** (`backend/services/compose_synthesizer.py`): Synthesizes valid, standardized `docker-compose.yml` definitions directly from container inspect metadata for any container—regardless of whether it was created via Compose, Unraid webGUI, or `docker run`.
  - **Secret Masking & Privacy**: Automatically detects and redacts sensitive environment variables (`PASSWORD`, `SECRET`, `KEY`, `TOKEN`, `CREDENTIAL`, `AUTH`) as `********` by default, complete with an interactive UI reveal toggle, one-click `📋 Copy YAML`, and `⬇️ Download .yml` buttons.
  - **Preserves Critical Directives**: Faithfully reconstructs volume binds, named mounts, published port formats, network links, restart policies, capabilities, devices, and health checks.
- **Atomic Port Reconfiguration Engine & Pre-flight Conflict Checker**:
  - **Pre-flight Socket Validation** (`GET /api/docker/check_port`): Tests socket availability across IPv4 (`0.0.0.0`) and IPv6 (`::`) before modifying container state, actively preventing port binding collisions.
  - **Transactional Clone-and-Recreate** (`backend/services/container_mutator.py`): Safely snapshots existing container state, gracefully stops the container, renames it to a backup tag, spins up the replacement container with updated `HostConfig.PortBindings`, and verifies healthy execution.
  - **Automated Rollback Protection**: Automatically rolls back to the original container and restores its active state if container recreation or startup encounters an error, guaranteeing zero orphaned configurations or service interruption.
- **Zero-Downtime Live Resource Tuning**:
  - **Live Cgroup Hot-Reloading**: Dynamically adjusts memory limits (`Memory`) and CPU core quotas (`NanoCPUs`) on running containers via `POST /api/docker/containers/{id}/resources` with zero downtime or service restart.
- **Multiplexed Live Logs Console**:
  - **8-Byte Frame Multiplexer**: Decodes Docker socket streams natively, accurately separating stdout (Stream Type 1) and stderr (Stream Type 2).
  - **Interactive Terminal View**: Real-time log streaming with configurable tail depth (50, 100, 200, 500, 1000 lines), live keyword search filtering, auto-scroll tracking, color-coded stream output (cyan timestamps, red stderr, clean stdout), and one-click clipboard export.
- **Tabbed Container Inspector Modal**:
  - **Comprehensive Diagnostics**: Tabbed workstation (`Overview`, `Ports & Web`, `Mounts & Storage`, `Environment`, `Docker Compose`, `Live Logs`).
  - **Storage Deep-Links**: One-click "Reveal in File Explorer" button for host volume mounts, deep-linking directly into the desktop File Explorer.
  - **WebUI Auto-Discovery**: Identifies published HTTP/HTTPS service ports (`80`, `443`, `8080`, `8096`, `3000`, `2283`, etc.) and renders clickable `[ 🌐 :PORT ↗ ]` buttons that dynamically resolve using the browser's active host address.
  - **Container Table Enhancements**: Live CPU and RAM metric badges, instant search filter, and stack filter pills (`All`, `Running`, `Stopped`, `Compose`, `Standalone`).
- **Strictly Isolated Theme Architecture: Desktop Theme vs. LCD Screen Themer**:
  - **Decoupled Styling Cascades**: Eliminated theme bleed where desktop accent changes affected the physical front-panel screen (`/dev/fb0`), LCD Live Canvas, or System Console.
  - **Appearance Sub-Tab**: Relocated "Desktop Theme & Accent Color" into Mission Control -> Appearance with aligned preset names (Cyber Teal, Amber Gold, Emerald Matrix, Sapphire Ice, Amethyst Violet, Crimson Ruby, Daylight White, Yak Bronze).
  - **Daylight White Contrast Tuning**: Refined the Daylight White LCD theme with crisp high-contrast dark typography and dark grayish element card styling for optimal legibility.
- **Test Suite Expansion & CI Verification**:
  - Added unit test suites for `container_mutator.py` (7 tests), `compose_synthesizer.py` (10 tests), and `docker_stats.py` HAL enrichment (5 tests).
  - Added Vitest frontend test suites for `container-modal.js` (8 tests) and container table management (3 tests).
  - 100% CI pass rate: 265 Pytest tests, 82 Vitest tests, Ruff format and lint checks, and 958ms production static assets build.

## v1.4.2 (2026-10-08) - Stable
### ❄️ Zero RPM HDD Standby Fan Mode & Dynamic Thermal Safety Architecture (GitHub Issue #13)

This release delivers the complete implementation of **Zero RPM Fan Mode** for hard drive bay exhaust fans when drives are spun down in standby, coupled with fail-safe thermal watchdogs, chassis wind-tunnel overrides, and BLDC motor anti-stall protection:

- **BLDC Motor Stiction & Stall Protection**:
  - **Strict Binary Cutoff**: Enforced binary duty cycle clamping in `backend/hardware/fans.py` (`0` or `58..183` PWM) to eliminate motor buzzing, electrical stall currents, and bearing wear within the 1–57 PWM deadband.
  - **2.0s Kickstart Pulse**: Added non-blocking initial `150 PWM` (~82%) burst upon any transition from stopped (`0`) to spinning (`> 0`) to overcome rotor static friction.
  - **Absolute CPU Fan (`pwm3`) Invariance**: CPU cooling fan is unconditionally excluded from Zero RPM mode under all conditions, maintaining continuous active cooling.
- **Chassis Topology & Thermal Overrides**:
  - **Chassis Topology Awareness**: D4 chassis requires all 4 bay drives to be spun down before stopping its single rear exhaust fan. D6U and D8 chassis support independent spindown per zone (Zone 1: bays 1–4, Zone 2: bays 5+).
  - **NVMe Wind-Tunnel Override**: Automatically revokes Zero RPM across all bay fans if any M.2 NVMe SSD reaches $\ge 50^\circ\text{C}$ (`zero_rpm_nvme_ceiling`) to preserve critical convective airflow.
  - **Continuous 180s Anti-Flutter Delay**: Requires 180 continuous seconds of cold temperatures and disk standby before cutting fan power, preventing rapid acoustic cycling.
  - **Storage Subsystem Interlock**: Active Unraid `mover` or `parity_check` operations automatically prevent fan shutdown.
  - **Intelligent Stall Watchdog Suppression**: Tachometer stall monitor suppresses false-positive 0 RPM alarms during intentional Zero RPM standby and within the 6.0s spinup grace window.
- **Frontend Workstation & Multilingual UI**:
  - **SVG Fan Curve Workstation**: Realigned graphical floor coordinate system ($Y=104$ at $0\%$, dashed threshold line at $Y=77$ for $32\%$ minimum reliable spin). Interactive sliders snap cleanly out of the deadband.
  - **Accurate Thermal Mapping & Granular Axis**: Re-anchored SVG temperature axis across 5 granular positions ($30^\circ\text{C}$, $37.5^\circ\text{C}$, $45^\circ\text{C}$, $52.5^\circ\text{C}$, and $60^\circ\text{C}+$) with vertical guide gridlines. Fixed CPU dot coordinate projection to use `tempToX()` identically with disk dots, eliminating coordinate distortion.
  - **6-Point Dynamic Curve Controls**: Expanded interactive SVG fan curve from 4 to 6 control points (`ch-0` through `ch-5`) with automatic linear midpoint interpolation (`expandTo6Points`), boundary locking at $30^\circ\text{C}$ and $60^\circ\text{C}$, and full multi-touch/mouse drag support.
  - **Calm Ice-Cyan Status Badges**: Stopped fans in Zero RPM mode display `0 (PASSIVE)` with `#38bdf8` styling across dashboard cards, drawers, and LCD previews.
  - **Fan Drawer Streamlining & Header Integration**: Removed obsolete static "Thermal Threshold Inspector" and redundant "Custom Ramp Temperatures" cards (~260px vertical drawer reduction). Placed the dynamic ramp range badge (`#fan-curve-range-val`) directly into the interactive curve legend row alongside live telemetry readouts, preserving clean single-line headline alignment for the card title and `HOLD: READY` badge without text wrapping or wasted space.
  - **Contextual Event Detail Action Routing**: Re-engineered the action button and subsystem classifier in the Event Detail modal (`modals.js`). SD Card and media slot events (`SD Card Ejected`, `SD Card Inserted`, `TF Card Inserted`, `Media Ingest`, `Auto-Ingest Started`) now display the `MEDIA & INGEST` subsystem and feature a direct `Open Media Card Settings` action that opens the drawer's Copy Button & Media Slots tab (`tab-buttons`). Added dedicated associations across all subsystems: ARGB Lightbar (`tab-led`), File Explorer & Recycle Bin (`file-manager-window`), Security & Tokens (`mgmt-pane-security`), Power & UPS (`mgmt-sec-ups`), Unraid Array (`mgmt-pane-unraid`), System Console (`console-window`), and Wallpaper/Theme (`mgmt-pane-wallpaper`), complete with multilingual translations across 5 languages.
  - **Multilingual i18n**: Added complete translations for Zero RPM controls and descriptions across English, German, French, Spanish, and Simplified Chinese.
- **Desktop Window Management & Stacking Hierarchy**:
  - **Dynamic Stacking Order**: Refactored `bringToFront()` in `dock.js` so desktop application windows (ZettNAS System Console, Mission Control, File Explorer, Notification Center) utilize standard dynamic z-index stacking (`1000..4900`), seamlessly alternating foreground elevation on click or focus.
  - **Overlay Stacking Synchronization**: Synchronized parent overlay wrappers (`#console-modal-overlay`, `#management-modal-overlay`) with active desktop window elevation, preventing the Console from remaining persistently pinned over newly opened applications.
  - **Slide Drawer & Modal Layer Separation**: Enforced strict layer boundaries where the Hardware Settings slide drawer (`z-index: 7100`) smoothly renders above all open desktop windows, while true modal dialogs (S.M.A.R.T. diagnostics, Setup Wizard, Fan Preset modals) retain modal protection at `9000/9100`.
- **Configuration & Deployment Templates**:
  - **Generic Host IP in `.env.example`**: Replaced specific local host IP with generic RFC 1918 example address (`192.168.1.100`) for seamless new-user setup and documentation privacy.
  - **Generic UI Placeholders in Mission Control**: Sanitized static Unraid subsystem cards in `frontend/index.html` to display neutral placeholders (`NAS`, `Unraid OS`, `–`) prior to live telemetry arrival.
  - **Configurable CI Verifier**: Parameterized remote host and path variables (`ZETTNAS_SSH_HOST`, `ZETTNAS_REMOTE_DIR`) and added local Docker fallback in `scripts/verify_ci.sh`.
  - **Generic Test Fixtures**: Updated mock Unraid telemetry fixtures in `tests/test_unraid_telemetry.py` to use generic `ZettNAS` hostname.
- **Unified Configuration Backup & Client Customization Sync**:
  - **Eliminated Duplicate Stub Card**: Removed legacy un-wired "Suite Configuration Backup" stub card from the Dashboard Layout drawer (`tab-layout`) in `frontend/index.html`.
  - **Single Consolidated Backup System**: Centralized all suite configuration export and import controls into Mission Control -> System Settings & API (`mgmt-pane-system`).
  - **Server-Synced Client Customizations**: Added `GET /api/system/client-preferences` and `POST /api/system/client-preferences` backed by atomic persistence to `client_preferences.json` inside `DATA_DIR`.
  - **100% Comprehensive Backup Coverage**: Backup archives now bundle all server hardware configurations (`fan_state.json` 6-point curves and Zero RPM settings, `led_state.json` ARGB profiles, `screen_state.json`, `button_state.json`, `notifications.json`, `wallpaper_config.json`, `wallpapers/`, `security.json`, `api_tokens.json`) AND all client desktop customizations (`zettnas_desktop_widgets_config`, `zettnas_win_bounds`, `zettnas_dock_pinned_v1`, `lcd_theme`, `zettnas_language`, `zettnas_collapsed_cards`, `zettnas_layout_lock`, `zettnas_layout_sections_order`).
  - **Seamless Restore & Client Hydration**: Restoring a backup zip automatically hydrates restored preferences directly into browser `localStorage` before initiating an automated reload. Added cross-device hydration on uninitialized browser sessions.
- **Relocated Language & Localization to Mission Control Appearance**:
  - **Drawer Decluttering**: Removed "Display Language & Localization" (`data-layout-card-id="sec-language"`) from the Dashboard Layout drawer (`tab-layout`), keeping the drawer dedicated strictly to physical dashboard module sizing, presets, and live arrangement.
  - **First-Class Appearance Sub-Tab**: Added a dedicated "Language" sub-tab (`mgmt-pane-language`) within Mission Control -> Appearance alongside Wallpaper and Widgets.
  - **Bi-Directional State Synchronization**: Fully registered `mgmt-pane-language` in `management.js` (`SUBPANE_MAP`) and wired `#mgmt-lang-select` (`.language-picker-select`) to automatically synchronize across the suite navbar header, command palette, and Mission Control in English, German, French, Spanish, and Simplified Chinese.
- **Strictly Isolated Theme Architecture: Desktop Theme vs. LCD Screen Themer**:
  - **Desktop Theme Workstation (Mission Control -> Appearance)**: Moved the full desktop theme customization workstation to a dedicated "Desktop Theme" sub-tab (`mgmt-pane-theme`) in Mission Control. Offers 8 presets (Cyber Teal, Amber Gold, Emerald Matrix, Sapphire Ice, Amethyst Violet, Crimson Ruby, Daylight White, and Yak Bronze), quick color chips, hex picker, and reset button. Updates the web desktop, windows, dock, and notification center without altering the physical front-panel screen or console canvas.
  - **Compact LCD Screen Themer (Dashboard Layout Drawer)**: Replaced the layout drawer card with a sleek, dedicated "LCD Screen Theme" card (`sec-lcd-theme`) featuring 8 compact color chips, custom accent picker, and "High-Contrast Text on Physical Screen" toggle. Modifies `--brand`, `--ok2`, and `lcd-theme-*` specifically scoped to `#screen`, `#mini-lcd-canvas`, and direct LCD framebuffer renderers without touching the web desktop.
  - **Strict CSS Isolation**: Scoped palette variables (`--bg`, `--card`, `--fg`, `--brand`, `--ok2`) directly onto `#screen` and `#mini-lcd-canvas`, breaking stylesheet cascading from `body.theme-*`.
  - **Independent Server Persistence**: Persists web workstation preferences under `desktop_theme` and `desktop_custom_accent`, while physical display settings are stored under `lcd_theme`, `lcd_custom_accent`, and `lcd_text_clarity`.
  - **Headless Framebuffer Renderer Isolation**: Playwright renderer in `mode=lcd` listens exclusively to `lcd_theme` SSE events and synchronizes the physical screen without being affected by desktop theme toggles.
- **Automated Verification**:
  - 8 new integration tests in `tests/test_zero_rpm_integration.py`, 3 new tests in `tests/test_audit_batch2.py`, and 27 frontend tests across `zero_rpm_fan_control.test.js`, `backup_system.test.js`, `theme_customization.test.js`, and `batch9_frontend_hardening.test.js`.
  - Full suite verification: 243/243 backend pytest tests and 71/71 frontend Vitest tests passing with 100% success rate.

## v1.4.1 (2026-10-07) - Stable
### 🛡️ Enterprise Subsystems Hardening, Safety Watchdogs, Container Lockdown & Telemetry Modernization (Audit Batches 7–10)

This release delivers the full implementation of the peer-reviewed Enterprise Production Audit roadmap across hardware safety, container isolation, access control, front-end architecture, and performance:

- **Critical Hardware & Systems Safety (Batch 7)**:
  - **Inviolable Thermal Watchdog**: Clamped fan curve calculation to full hardware PWM (`183`) at $\ge 80^\circ\text{C}$ with a $74^\circ\text{C}$ release hysteresis in `backend/hardware/fans.py`, overriding any flat custom curves during emergency thermal events. Added `cpu_temp >= 85°C` to critical override rules.
  - **SQLite Connection & Transaction Safety**: Implemented `@contextmanager def db_session()` in `backend/db.py` with `check_same_thread=False`, auto-commit, explicit rollback on errors, and guaranteed connection teardown, refactoring all 8 database callers.
  - **LCD Renderer Termination Invariance**: Bound Chromium browser supervisor loop in `backend/services/lcd_renderer.py` to `Z_STATE.shutting_down` with clean process termination to eliminate zombie process respawns during host shutdown.
  - **Non-Blocking UPS Emergency Sync**: Offloaded blocking `os.sync()` calls during critical UPS failsafes to background daemon threads to prevent ASGI event loop stalls.
- **Enterprise Security Hardening & Container Lockdown (Batch 8)**:
  - **Explicit Device Cgroups**: Removed wildcard device cgroup rules (`c *:* rwm`, `b *:* rwm`) in `docker-compose.yml`, strictly isolating container access to designated framebuffers (`29:*`), DRI (`226:*`), serial (`188:*`, `166:*`), SCSI/SATA (`8:*`), and NVMe (`259:*`).
  - **Host Sysfs Masking**: Added read-only `tmpfs` masks over `/host/sys/firmware` and `/host/sys/kernel/debug` to prevent host kernel exposure while preserving necessary `/host/sys/class/hwmon` and backlight controls.
  - **In-Memory Auth & Token Cache**: Replaced blocking disk reads with an in-memory session/token cache validated via file modification timestamps (`st_mtime_ns`) protected by `threading.RLock()`, mitigating disk I/O exhaustion DoS attacks on invalid token sweeps.
  - **Timing Attack Mitigation**: Replaced standard equality string comparisons with constant-time `hmac.compare_digest` across all session tokens and API keys.
  - **ASGI Security Headers**: Injected standard HTTP security headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy`).
- **Frontend Architecture, UX & Accessibility Compliance (Batch 9)**:
  - **WCAG 2.1 AA Accessibility Remediation**: Stripped raw `el.className` fallbacks from automated aria-label generation in `frontend/src/a11y.js`, formatting semantic labels from `data-title`, inner text, or formatted `data-action`, and applying `aria-hidden="true"` to purely visual decorative icons.
  - **Full-Spectrum Theme Tokens**: Defined comprehensive CSS design tokens for `theme-amber` (CRT monochrome phosphor) and `theme-emerald` (cyberpunk matrix green) with high-contrast `theme-light` support in `frontend/src/style.css` and added Cmd+K quick-switch actions.
  - **Window Z-Index & Modal Stacking**: Guarded modals and backdrops from being assigned window-level z-indices (`--z-modal: 9100`), and implemented linear re-normalization when stacking reaches $\ge 4900$ to prevent z-index exhaustion.
  - **Scoped Event Bus Registry**: Added `createScope()` to `ZettEventBus` for bulk event listener teardown on component destruction, preventing memory leaks.
  - **Vite Vendor Chunk Splitting**: Reconfigured Vite/Rollup with `manualChunks` to split heavy charting and gesture dependencies (`vendor-chartjs` and `vendor-zoom`), slashing initial bundle size from 630 kB to 393 kB.
- **Performance Optimization & Subsystems Modernization (Batch 10)**:
  - **Structured `smartctl -j` JSON Telemetry**: Switched from regex text scraping to structured JSON parsing for ATA SMART attributes and NVMe health information logs in `backend/hardware/disks.py`, with graceful fallback to legacy text parsing.
  - **Persistent Serial Connection for Chassis ARGB**: Replaced per-frame port open/close cycles at 25 Hz in `backend/hardware/led.py` with a persistent, thread-safe serial handle and automatic 3-second reconnect backoff.
  - **Physical Media Bit Verification**: Enforced `os.fdatasync()` and `os.posix_fadvise(..., os.POSIX_FADV_DONTNEED)` before computing SHA-256 verification hashes in `backend/services/copy_engine.py`, guaranteeing direct physical drive sector reads.
  - **Vitest Coverage Automation**: Integrated `@vitest/coverage-v8` with text, lcov, html, and json reporters, and updated `.github/workflows/ci.yml` to run automated coverage on every pull request and release build.

## v1.4.0 (2026-10-07) - Stable
### 🚀 NAS WORKBENCH, Multi-Arch Distribution, Predictive Diagnostics, UPS Protection & Desktop OS Polish

This major stable release introduces a complete hardware orchestration suite: native dual-architecture builds (`linux/amd64` and `linux/arm64`), native NUT protocol communication with automated emergency power failsafes, SQLite-backed predictive drive degradation tripwires, NVMe endurance metrics, custom named fan profiles, robust media slot auto-ingestion with user confirmation, and refined desktop workspace persistence.

#### 🖥️ Desktop OS Metaphor, Persistence & UI/UX Polish
- **Branding & Layout Modernization**: Renamed Toolkit Settings to **Hardware Settings** and elevated suite identity to **NAS WORKBENCH**; unified window headers with consistent 3-dot Mac-style window controls and top-right close dots.
- **Persistent Window Bounds**: Floating windows (`management`, `file-manager`, `fan-control`, `led-control`, `console`, `notification-center`) now automatically save their `(x, y, width, height, z-index)` in `localStorage` and clamp dynamically to screen boundaries upon resolution changes.
- **Instant Desktop Initialization**: Completely eliminated widget layout shift and initial page load jumping by computing CSS geometry in early `<head>` scripts before first paint.
- **Wallpaper Delivery Streamlining**: Replaced heavy PNG background assets with pre-optimized WebP images (`<link rel="preload">`), eliminating visual redraw jitter during initial load.
- **Enhanced Notification Center**: Converted Notification Center into a dedicated floating window with severity filtering tabs (All, Errors, Warnings, Info), unread count badges, memoized event rendering, and single-click event inspection modals.
- **File Manager Multi-Selection**: Upgraded File Explorer with Shift-click contiguous selection and Ctrl/Cmd-click multi-selection for bulk operations.

#### 🛡️ Advanced Hardware Intelligence & Predictive Diagnostics
- **Live Docker Container Telemetry**: Streamlined persistent Docker telemetry polling calculating real-time container CPU %, memory usage (excluding page cache/buffers), and network I/O stats without daemon CPU spikes.
- **SMART Historical Trends & Velocity Degradation**: Introduced SQLite-backed `smart_history` table in `backend/db.py` tracking drive health over 7-day and 30-day sliding windows to flag shedding sectors, stuck pending sectors, and thermal friction drift before catastrophic drive failure.
- **NVMe Endurance & Wear Monitoring**: Parsed and exposed critical NVMe telemetry: Percentage Used, Total Bytes Written (TBW), Available Spare %, and Media Error tallies in both REST APIs and UI diagnostics.
- **Custom Named Fan Curves**: Full-stack CRUD engine allowing users to create, save, load, and delete custom named acoustic profiles (e.g., "Silent Noctua", "High Altitude", "Crypto Rig") alongside standard presets.

#### ⚡ UPS Protection & High-Integrity Media Automation
- **Native NUT Socket Client**: Replaced external subprocess invocations with a zero-subprocess asynchronous TCP socket client querying NUT daemon port `3493`.
- **Automated Emergency Power Failsafe**: Configurable threshold rules (battery charge $\le 20\%$ or runtime $\le 5$ min) that automatically pause active file transfers, flush OS disk buffers via `os.sync()`, broadcast high-priority Apprise notifications, and signal safe host shutdown.
- **Media Slot Auto-Ingestion**: Kernel block device monitoring detects SD/TF card insertion, displaying an interactive ingestion confirmation prompt. State machine tracks ejected cards to prevent re-prompting while physical cards remain in slot until physical re-insertion.

#### 🐳 Multi-Arch Containerization & CI/CD Release Automation
- **Native Dual-Arch Docker Support**: Re-engineered `Dockerfile` for native `linux/amd64` and `linux/arm64` cross-compilation utilizing Debian system `chromium` and `chromium-sandbox` without proprietary browser binary downloads.
- **Automated GitHub Container Registry Publishing**: GitHub Actions Buildx pipeline publishes unified multi-architecture manifests (`ghcr.io/fr0styx/zettnas-toolkit:latest` and tagged releases) with layer caching (`type=gha,mode=max`).
- **Headless Playwright E2E Suite in CI**: Spin up background test server in GitHub Actions to validate real browser rendering, LCD geometry, and session state before container release.
- **Node.js 24 & JSDOM 30 Compatibility**: Upgraded CI and build toolchain to Node.js 24 and `jsdom: 30.1.2`, eliminating Node 20 deprecation warnings and ensuring fast, robust Vitest execution.


## v1.3.2 (2026-10-07)
### 🛡️ Enterprise-Grade System Hardening, Concurrency, Stability & Quality Assurance

Comprehensive multi-domain architectural hardening based on the enterprise-grade audit plan across backend concurrency, systems integration, UI performance, and testing infrastructure:

- **Critical Stability & Concurrency (Batch 1)**:
  - **FastAPI Threadpool Routing**: Converted non-awaiting FastAPI handlers (`fans`, `led`, `notifications`, `stats`, `metrics`, `auth`, `backup`, `system`) to synchronous `def` functions, allowing FastAPI to route them automatically to worker threadpools and preventing event loop stalls on blocking SQLite and filesystem operations.
  - **OOM Prevention on File Ingestion**: Refactored `fs_upload` in `backend/api/system.py` to stream client bodies iteratively (`async for chunk in request.stream()`) with path traversal guards.
  - **Telemetry Database Concurrency**: Migrated background daemon in `backend/services/stats_collector.py` to use `backend.db.log_metrics()` with SQLite WAL mode and a 5000ms `busy_timeout`, eliminating `database is locked` errors during concurrent API traffic.
  - **Concurrent S.M.A.R.T. Drive Polling**: Refactored `poll_all_disks_smart` in `backend/services/disks.py` to poll drives in parallel via `ThreadPoolExecutor(max_workers=min(8, len(targets)))`, slashing latency from ~15s to <2s and preventing UPS telemetry starvation during power events.
  - **Atomic Unraid Telemetry Retries**: Added retry backoff mechanism (`max_retries=3`, `retry_delay=0.05s`) in `backend/services/unraid.py` for reading `var.ini`, preventing transient incomplete writes from triggering false array error alerts.
  - **Decoupled SSE Reconnection**: Isolated SSE reconnection timers and polling fallback in `frontend/src/main.js` to eliminate competing network requests upon connection drops.
  - **Production Docker Volume Isolation**: Removed code mounts (`./backend`, `./static`) from production `docker-compose.yml`, strictly isolating them to `docker-compose.dev.yml` to prevent shadowing built assets.

- **Performance & Architecture Hardening (Batch 2)**:
  - **Native Static File Streaming**: Replaced hand-rolled in-memory static file caching with FastAPI's native `fastapi.staticfiles.StaticFiles`.
  - **Clean Architectural Relocation**: Relocated root entrypoint to `backend/main.py`, providing a backward-compatible root shim in `app.py`.
  - **Clean Top-Level Imports**: Cleaned up inline imports across all API and service modules to standard top-level definitions.
  - **Dedicated Backup Engine**: Extracted zip archive creation and extraction into `backend/services/backup_engine.py` with zip-slip path traversal validation.
  - **Asynchronous HDD Wake**: Converted spinning drive `dd` wake calls to non-blocking `subprocess.Popen` in `backend/services/disks.py`.
  - **Resource Leak Prevention**: Wrapped `/dev/fb0` memory maps in explicit `fb_mem.close()` within a `finally` block in `backend/services/lcd_renderer.py` to prevent descriptor leaks.
  - **Crash Recovery Exponential Backoff**: Replaced static 2s restart sleep with exponential backoff (2s → 60s) for Chromium crash recovery on `/dev/fb0`.
  - **Fan State Pruning**: Added `cleanup_stale_fan_trackers()` in `backend/services/fans.py` to evict stale PWM keys and wrapped sysfs fan reads in safe non-blocking context managers.
  - **UI Render Optimization**: Introduced `requestAnimationFrame` debouncing on `EventBus.emit()` and state diffing in `frontend/src/state.js` before dispatching updates.
  - **Docker BuildKit Caching**: Added `--mount=type=cache,target=/root/.cache/pip` to `Dockerfile` for accelerated container builds.

- **UI/UX, Accessibility & Quality Hardening (Batch 3)**:
  - **DOM Diffing Guards**: Added `setText()` and `setHtml()` helpers in `frontend/src/components/dashboard.js` to eliminate layout recalculations and DOM thrashing on high-frequency SSE telemetry ticks.
  - **Generic Mobile Touch Scrolling**: Replaced brittle hardcoded class selector exclusion lists with generic `[data-scrollable="true"]` handling.
  - **Automated Accessibility (A11y) Layer**: Built `frontend/src/a11y.js` with delegated keyboard event handlers (`Enter`/`Space`) and an automated `MutationObserver` attaching `role="button"`, `tabindex="0"`, and `aria-label` to interactive elements.
  - **Frontend Unit Testing**: Added Vitest + JSDOM testing framework (`npm test`) with passing unit test suites.
  - **Playwright E2E Integration Testing**: Added end-to-end integration test suite (`tests/test_e2e_integration.py`).
  - **Test Coverage Reporting**: Integrated `pytest-cov` (195 passed tests, 53% coverage across 3,808 lines of Python code).
  - **Hardware LCD Orientation**: Calibrated front-panel 172x640 portrait scan orientation (`rotate(90deg) translate(0, -172px)`) ensuring upright display.

## v1.3.0 (2026-10-06)
### 🚀 Desktop Web OS, Mobile Optimizations, File Explorer & Architecture Audit

- **Desktop OS Metaphor & Window Management**:
  - Halved the vertical spacing between desktop icons (from 48px to 20px) for a tighter, cleaner aesthetic.
  - Reordered desktop icons to match a logical visual flow: *Management* → *ZettNAS* → *File Explorer* → *Recycle Bin*.
  - Standardized window controls across all UI panels to a clean 3-button layout (`Minimize`, `Maximize`, `Close`), replacing convoluted multiple close buttons.
  - Implemented the Command Palette (`Cmd+K` / `Ctrl+K`) for rapid keyboard-driven navigation across the toolkit.
  - Initial startup now boots with the ZettNAS console window minimized by default, presenting a clean desktop workspace.

- **File Explorer & Recycle Bin**:
  - Introduced a fully featured floating File Explorer window with robust drag-and-drop file support, interactive breadcrumbs, and row-level sorting.
  - Added a functional Recycle Bin directly onto the desktop.

- **Mobile & Touch UI Overhaul**:
  - Fixed mobile UI viewport issues where windows would overflow past the top navigation bar and dock. Windows are now strictly clamped to the screen constraints with internal scrolling.
  - Prevented background body scrolling on mobile while floating windows are active, preserving the top navigation bar visibility.
  - Replaced the convoluted default mobile view with a streamlined, minimized-first experience.

- **UI & Widget Enhancements**:
  - Changed the primary management label to simply "**HUB**".
  - Enhanced the Calendar widget to automatically highlight country official holidays, complete with a glanceable hover tooltip displaying the holiday name.
  - Upgraded the Weather/Location widget with a dynamic auto-complete dropdown for major cities, automatically saving the user's selection and instantly updating weather telemetry.

- **Production Readiness & DevOps Audit**:
  - Removed source code volume mounts (`./backend`, etc.) from the production `docker-compose.yml`, preventing host directories from overwriting built production assets.
  - Resolved Python backend test suite issues, successfully expanding and passing 189 `pytest` cases.
  - Performed a full Enterprise-Grade System Audit resulting in a batched strategic roadmap (`master_audit_plan.md`) for stability, security, and performance optimizations.

## v1.2.0 (2026-10-05)
### 🚀 Major Upgrade: Full Internationalization (i18n), System Management Hub, Unraid & Docker Controls, UPS Monitoring, Interactive Charts & Ingest v2

- **Frontend Internationalization (i18n) Engine**:
  - Complete zero-dependency client-side localization engine (`frontend/src/i18n.js`) with 347 localization keys across 5 languages:
    - **English** (`en`) — Standard Homelab & Hardware terminology.
    - **German** (`de`) — Full German translation ("Systemverwaltung", "Hardware-Toolkit-Einstellungen", etc.).
    - **Simplified Chinese** (`zh`) — Native Chinese localization ("系统控制台", "系统管理中心", etc.) with high-fidelity CJK font fallback stack (`PingFang SC`, `Hiragino Sans GB`, `Microsoft YaHei`, `WenQuanYi Micro Hei`).
    - **French** (`fr`) — Full French translation ("Console Système", "Centre de Gestion", etc.).
    - **Spanish** (`es`) — Full Spanish translation ("Consola del Sistema", "Centro de Gestión", etc.).
  - 100% localization coverage: All views, desktop icons, dock tooltips, S.M.A.R.T. modal, Setup Wizard, Management hub, and Hardware Toolkit Settings.
  - 1-click quick language picker select in top navigation bar (`#suite-lang-select`) and dedicated "Display Language & Localization" card in Toolkit Settings.
  - Reactive DOM translation scanner (`data-i18n`, `data-i18n-title`, `data-i18n-placeholder`) and `zettnas:lang-changed` event bus dynamically translating components on the fly without page reload.
  - User language preference saved in `localStorage` (`zettnas_language`) with automatic browser language detection.

- **System Management Hub & Left-Sidebar Architecture**:
  - Modernized category navigation from top horizontal tabs to a responsive full-height left sidebar (`.mgmt-sidebar`).
  - Dynamic active tab indicators, glowing accents, and real-time live telemetry badges (Docker container counts, active alerts).
  - Reordered desktop icons: **Management** is placed first (featuring official 3D chassis artwork `chassis-d6u.png`), followed by **ZettNAS** (renamed from ZettNAS Console with screen display glyph).
  - Persistent drag-and-drop desktop icons: users can drag and position desktop icons anywhere on screen with automatic viewport boundary clamping, saved in `localStorage` (`zettnas_desktop_icon_positions`).
  - Intelligent drag-vs-click arbitration (>5px movement threshold) preventing accidental window launches on drop.

- **Unraid Host Subsystem & Parity Integration**:
  - Live telemetry parser for `/var/local/emhttp/var.ini` and `mover.ini` with caching and graceful non-Unraid fallback.
  - Monitors array state (`STARTED`, `STOPPED`), array health, server hostname (e.g. `NAS`), chassis model (`D6U`), OS version (e.g. `Unraid 7.x`), and assigned disk topology.
  - Real-time parity check monitoring (`action`, `progress_pct`, `errors`) and Mover activity tracking (`remain_files`).
  - Real-time navbar pills (`Array: STARTED`, `Parity: 0%`, Mover status) and storage card badges in WebUI and LCD.
  - Dedicated REST API endpoint `GET /api/unraid` and Unraid card inside System Management window.

- **Docker Container Introspection & Lifecycle Controls**:
  - Zero-dependency Unix domain socket client communicating directly with `/var/run/docker.sock` via Python standard library `http.client` and `AF_UNIX`.
  - Introspection table returning container list, state (`running`, `exited`), health status (`healthy`, `unhealthy`), uptime, image, and ID.
  - Direct container lifecycle control (`Start`, `Stop`, `Restart`) within the Management window Docker table.
  - REST endpoints `GET /api/docker/containers` and `POST /api/docker/containers/{container_id}/action` with robust ID sanitization and asynchronous non-blocking execution.
  - In-place action button spinners, error notifications, and automated container list re-polling.

- **UPS & Power Integrity Monitoring**:
  - Native telemetry provider for Uninterruptible Power Supplies supporting Network UPS Tools (NUT) and apcupsd NIS protocol (port 3551) with fallback to `/sbin/apcaccess`.
  - Reports daemon status, battery percentage, estimated runtime, load percentage, and line input voltage.
  - REST endpoint `GET /api/ups` and dedicated "UPS & Power Integrity" card in System Management window.

- **Interactive Historical Charts (Pan & Zoom)**:
  - Integrated `chartjs-plugin-zoom` dynamically loaded on-demand alongside Chart.js (`chartjs-plugin-zoom.esm-*.js`).
  - Enabled mouse-wheel and touch pinch zooming along the horizontal time axis, accompanied by click-and-drag panning and boundary clamping.
  - Dynamic "↺ Reset Zoom" button appearing automatically upon viewport interaction to restore default time range.
  - Granular multi-device historical metrics view split into dedicated category tabs: "All Devices", "CPU & RAM", "Storage Disks", and "Cooling Fans".
  - Individual drive temperature curves (`sda`, `sdb`, `nv0`, `nv1`, etc.) and dual-axis cooling fan RPM tracking across granular time windows (`1h`, `6h`, `24h`, `7d`, `30d`).
  - Live summary telemetry pills displaying instantaneous CPU, memory, drive temperatures, and fan speeds above the charts.

- **Active S.M.A.R.T. Drive Self-Tests**:
  - REST endpoint `POST /api/disk/smart_test` triggering background `smartctl -t short` or `smartctl -t long` self-tests on SATA/NVMe drives.
  - Input validation strictly guarding device names against shell injection.
  - Interactive "Run Short Test (~2m)" and "Run Extended Test" buttons added directly into S.M.A.R.T. Diagnostics modal with real-time toast feedback.

- **Copy Engine v2 - SHA-256 Checksums & Persistent History**:
  - Post-ingest streaming SHA-256 integrity verification (`verify_checksum=True`) verifying source and destination files match bit-for-bit.
  - Persistent SQLite audit log in `history.db` (`copy_history` table) tracking timestamp, source, destination, file counts, bytes, duration, checksum status, and error logs.
  - Dedicated `Media Ingest & Checksum History` app card and table in System Management window with dynamic refresh.
  - REST endpoint `GET /api/copy/history?limit=50`.

- **LCD Multi-Page Carousel & Hardware Button Cycling**:
  - Modular 4-page LCD carousel strictly fitted to 640x172 (and rotated 172x640 `/dev/fb0` display):
    - **Page 0 (Overview Dashboard)**: Gauges, storage pool rings, fans, and disks row.
    - **Page 1 (Drive Bay & S.M.A.R.T. Matrix)**: 6-bay visual chassis layout, disk temperature pills, S.M.A.R.T. health badges, and alert summary.
    - **Page 2 (Network & Storage I/O Telemetry)**: Inbound RX rate & peak, Outbound TX rate & peak, real-time interface IP, storage I/O throughput, active device count.
    - **Page 3 (Unraid Array & Media Ingest Hub)**: Array state badge, disk assignment, parity check progress bar, media slot status, copy progress bar.
  - Screen header pagination dots `(1) (2) (3) (4)` with interactive click navigation and active state sync.
  - Physical front-panel chassis button cycling: pressing the hardware button advances through LCD pages when copy is not active.
  - Configurable auto-cycle interval in Toolkit Settings (`Off`, `5s`, `10s`, `15s`, `30s`) and REST endpoints `GET/POST /api/lcd/page`, `POST /api/lcd/cycle`.

- **Acoustic Profiles & Auto Dynamic Synchronization**:
  - System Acoustic profile presets ("Quiet", "Balanced", "Performance") mapping fan curve ceilings and ARGB brightness/effects.
  - Direct 1-click switcher in System Management window and REST endpoint `POST /api/system/profile`.
  - Dynamic synchronization with live `stats.fan_control.profile` and dedicated "Auto Dynamic" status pill.

- **Aero Snap Desktop Window Management**:
  - Interactive window snapping to screen edges: Dragging a window header to the left or right edge triggers a translucent animated ghost outline (`#window-snap-ghost`) for a half-screen snap; dragging to the top edge snaps to full screen.
  - Header double-click toggles maximize / restore with saved geometry.
  - Natural un-snapping allows windows to restore to original bounds when dragged away from snapped edges.
  - Dedicated maximize/restore button in window header and dock integration.

- **Dedicated Mobile Stacked Mode & Responsive Layout**:
  - Top navigation bar toggle (`#mobile-view-toggle-btn`) allowing 1-click toggling between floating desktop windows and vertical mobile stacked cards.
  - User preference persisted across reloads in `localStorage` (`zettnas_mobile_mode`).
  - Mobile layout automatically handles narrow viewports (`@media (max-width: 768px)` and `body.mobile-mode`) stacking CPU, storage, fans, drives, and ARGB lights into full-width cards.
  - Dock and modals scale proportionally with touch-friendly button targets.

- **Dynamic Code-Splitting for Chart.js**:
  - Migrated `chart.js/auto` from monolithic initial bundle to dynamic on-demand import (`import('chart.js/auto')`).
  - Reduced initial bundle size by over 203 kB (`index.js` drops from ~324 kB to 121 kB), dramatically accelerating first paint and mobile load times.

- **Database & Architecture Optimizations**:
  - Configured SQLite connection pool with Write-Ahead Logging (`PRAGMA journal_mode=WAL;`), `PRAGMA synchronous=NORMAL;`, and `PRAGMA busy_timeout=5000;` for zero write contention during heavy telemetry ingest.
  - Wrapped synchronous filesystem directory scans (`os.scandir`) in `asyncio.to_thread` for fast, non-blocking folder exploration in `POST /api/browse`.
  - Re-themed native select dropdowns (e.g. LCD Auto-cycle) to match project dark/teal design language with custom SVG chevron arrow, dark menu styling, and focus glow.

- **Accessibility & Focus Trapping**:
  - Built-in `trapFocus(element, onEscape)` utility cycling focus strictly inside open dialogs (S.M.A.R.T., Metrics, Management, Settings).
  - ARIA dialog attributes (`role="dialog"`, `aria-modal="true"`, `aria-label`) added to modals and management window.
  - Dock toolbar (`role="toolbar"`) with left/right arrow key navigation and Enter/Space actuation.
  - Universal `Escape` key dismissal for all active overlays and modals.
  - Automatic `prefers-color-scheme` media query synchronization.


## v1.1.0 (2026-10-05)
### ⚡ Performance, Telemetry Broadcaster & Multi-Channel Alerting
- **Multi-Channel Notifications Engine**:
  - Unraid native notification subsystem integration (`/usr/local/emhttp/webGui/scripts/notify` with host fallback).
  - ntfy.sh push notification dispatcher with priority levels, custom topics, tags, and Bearer token authentication.
  - Generic Webhook and Discord webhook dispatcher with rich embeds and severity coloring.
  - Automated alerting for fan stall events, CPU thermal warnings/critical throttling, drive S.M.A.R.T. health failures/overheats, and media ingest completion/error.
  - Per-event deduplication and rate-limiting cooldown with critical-level bypass.
  - REST API configuration management (`GET/POST /api/notifications/config`) and test dispatch endpoint (`POST /api/notifications/test`).
- **Centralized SSE Stats Broadcaster**:
  - High-performance fan-out broadcaster (`StatsBroadcaster`) with bounded subscriber queues and instant initial state delivery.
  - Thread-safe serialization and dispatch from the background collector daemon to asyncio clients via `loop.call_soon_threadsafe`.
  - Replaced per-client polling loops in `/api/stats/stream` for 0ms telemetry reaction times and zero redundant sysfs polling.
  - Added periodic keepalive SSE comments (`: keepalive\n\n`) on 15s intervals to keep idle reverse proxy connections alive.
- **LCD Renderer Performance & Dynamic Hardware Discovery**:
  - Dynamic discovery of backlight sysfs paths (`/sys/class/backlight/*/brightness`, `/host/sys/class/backlight/...`), gracefully adapting to GPU variations.
  - Dynamic discovery of framebuffer resolution and stride via sysfs (`stride`, `virtual_size`), falling back to 704 stride.
  - Screen-off pause: drops render loop to 0 FPS (0% CPU) when screen brightness is 0 or night mode is blanked.
  - Adaptive FPS backoff: incrementally scales idle rendering down to 1 FPS when display is static, bursting back to target FPS instantly on frame change or `ui_wake` event.
- **Per-Zone Fan Curves**:
  - Extended fan curve configuration to support independent multi-point curves for HDD backplanes (`zone1_curve_points`, `zone2_curve_points`), NVMe cache drives (`nvme_curve_points`), and CPU cooling (`cpu_curve_points`).
  - Thermal monitoring and telemetry tracking for NVMe cache drives with airflow boost logic.
- **CSS Modularization & Frontend Sanitization**:
  - CSS `@layer reset, base, layout, components, themes;` established in `style.css`.
  - Centralized `escapeHtml` utility in `frontend/src/utils.js` for safe user string rendering.
- **Quality Assurance & Verification**:
  - 171 automated unit tests passing (100% pass rate).
  - Verified live physical `/dev/fb0` LCD display (640x172, 704 stride) with zero visual regressions.

## v1.0.0 (2026-10-05)
### 🚀 Release Engineering & Production Readiness
- **Offline-First Frontend & Local Chart.js Bundling**:
  - Eliminated all external CDN dependencies (including `cdn.jsdelivr.net` for Chart.js).
  - Bundled Chart.js (`^4.5.1`) directly into the production asset bundle via Vite (`import Chart from 'chart.js/auto'`).
  - ZettNAS Toolkit is now 100% offline-first and runs cleanly on air-gapped or isolated homelab networks.
- **Frontend Architecture & API Client Refactor**:
  - Eliminated the global `window.fetch` monkey-patch in `frontend/src/api.js`.
  - Refactored all network calls across `folder-browser.js`, `modals.js`, and components to use the centralized `api` client (`api.get`, `api.post`, `api.request`).
  - Purged legacy `window.` global variable pollution (`window.DockManager`, `window.showToast`, `window.confirmCopy`, `window.abortCopyConfirm`, `window.openDrawer`, etc.), migrating to direct ES module imports and `ZettEventBus`.
- **First-Run Setup Wizard**:
  - Built an interactive, dark glass initial onboarding wizard (`setup-wizard.js`).
  - Prompts the user on initial startup to change the factory default password (`admin` -> secure password, min 8 characters) with confirmation and validation.
  - Displays hardware detection summary (Chassis model, `/dev/fb0` LCD status, hwmon cooling fans, ARGB lightbar).
  - Includes a manual launcher button in Settings so users can revisit the wizard anytime.
- **Static File Serving & Immutable Caching**:
  - Configured `Cache-Control: public, max-age=31536000, immutable` for all Vite hashed assets in `/assets/*`.
  - Configured `Cache-Control: no-cache, no-store, must-revalidate` for `index.html` to guarantee instant pickup of frontend upgrades.
  - Preserved dynamic `mode=lcd` body class injection for the physical LCD screen.
- **Multi-Stage Dockerfile & Container Permissions**:
  - Re-architected `Dockerfile` with a multi-stage build:
    - Stage 1: `node:20-alpine AS frontend-builder` compiles the Vite frontend from source.
    - Stage 2: `python:3.12-slim` runs the backend with minimal runtime footprint.
  - Created `docker-compose.dev.yml` for local bind-mount development (`./app.py`, `./backend`, `./static`, `./data`).
  - Standardized `docker-compose.yml` for production image deployments, targeting persistent data in `./data:/app/data`.
  - Tightened container device permissions (`SYS_RAWIO`, `SYS_ADMIN`, and specific major numbers for fb0, DRI, serial, and block devices).
  - Updated `unraid/zettnas-toolkit.xml` to pull from `ghcr.io/fr0styx/zettnas-toolkit:latest`.
- **GitHub Container Registry (GHCR) Publishing Workflow**:
  - Updated CI configuration in `ci/github-actions-ci.yml` with automated Docker Buildx and GHCR publishing on version tags (`v*`).
- **Comprehensive Documentation Suite**:
  - Created `docs/ARCHITECTURE.md`: High-level system architecture, threading model (`StatsCollector`, `LcdRenderer`, `ButtonListener`, `FanWatchdog`), data persistence, and frontend design.
  - Created `docs/HARDWARE_PROTOCOL.md`: Physical hardware interfaces, WS2812B serial packet protocol, sysfs thermal and PWM fan paths, direct `/dev/fb0` framebuffer memory mapping, and chassis button events.
  - Created `docs/REVERSE_PROXY.md`: Production reverse proxy configuration guides for Nginx, Caddy, Traefik, and Nginx Proxy Manager with SSE buffering disabled.
  - Created `CONTRIBUTING.md`: Development guidelines, local setup, running tests (`pytest`), and PR standards.

## v0.9.5 (2026-10-05)
### 🧪 Tests, CI & Observability
- **Pytest Suite (144 tests, 100% passing)**:
  - Added comprehensive automated test suite in `tests/`:
    - `test_fan_curves.py`: Monotonic sorting, bounds clamping, curve interpolation, PWM floor/ceiling, and zone ramp/hold timing.
    - `test_fan_sysfs.py`: Hardware sysfs writes against simulated `zettlab_d8_fans`, firmware handover of CPU fan, failsafe pin on shutdown, and watchdog resumption.
    - `test_smart_parsing.py`: SMART attribute parsing for both ATA HDDs and NVMe SSDs, wear warnings, pending sectors, offline uncorrectable, and health alerts.
    - `test_core_utils.py`: Salted scrypt hashing, legacy SHA-256 transparent upgrade, atomic JSON file writes, path containment checks, and night-window calculation.
    - `test_copy_policy.py`: Media ingest file discovery, EXIF date folder grouping, symlink filtering, and collision policies (skip vs overwrite).
    - `test_api_auth.py`: Authentication, bearer/query token validation, rate-limiting lockout backoff, password validation rules, and docs gating.
    - `test_api_guards.py`: Allowed root containment on `/api/browse` and `/api/mkdir`, wallpaper type verification, upload size caps, traversal rejection, and Pydantic schema validation.
- **Continuous Integration Workflow (`ci/github-actions-ci.yml`)**:
  - Full CI pipeline configuration ready for GitHub Actions:
    - Ruff linting and format verification.
    - Pytest test suite execution (144 tests).
    - Frontend Vite production compilation.
    - Docker container build verification.
  - Ready to be activated into `.github/workflows/` (requires PAT with `workflow` scope).
- **Docker Container HEALTHCHECK**:
  - Added dynamic `HEALTHCHECK` directive in `Dockerfile` testing `GET /api/health` against `$PORT`. Unraid Dockerman now natively reports container health status (`healthy`).
- **Unified API Error Schema (`backend/errors.py`)**:
  - Standardized all error responses to `{ "error": "<slug>", "detail": "<message>", "code": <status> }`.
  - Integrated FastAPI exception handlers for `HTTPException`, `RequestValidationError`, and unhandled exceptions.
  - Upgraded frontend API client (`frontend/src/api.js`) with an `ApiError` class that preserves response details.
- **Legacy Route Deprecation**:
  - Deprecated and removed legacy state-mutating GET routes (`GET /api/mkdir`, `GET /api/events/clear`).
  - Updated frontend to use standard `DELETE /api/events/clear` and `POST /api/mkdir`.
- **Dependency Security & Dependabot**:
  - Bumped Pillow to `10.4.0` (resolving security advisories) and Playwright to `1.47.0`.
  - Added `.github/dependabot.yml` tracking `pip`, `npm`, and `github-actions` updates weekly.

## v0.9.0 (2026-10-05)
### 🛡️ Safety & Security
- **Fan failsafe**:
  - On shutdown or `docker stop`, the disk fans are pinned at PWM 150 (~82%) and the CPU fan goes back to firmware auto. The disk-fan channels have no firmware mode on this driver (`pwm1/2_enable` are read-only), so they hold that value after the container exits.
  - A new watchdog thread engages the same failsafe if the stats collector stops updating for 20 s. Software control resumes automatically once the collector recovers.
- **Fan curve safety**:
  - Curve points are clamped, de-duplicated and made non-decreasing.
  - Fan output never drops below the 58 PWM floor. It used to be able to reach 0, which once left a fan at PWM 35.
  - Any spinning disk at or above **55°C** forces the disk fans to 100% regardless of profile, and logs an event.
- **Passwords & login**:
  - Passwords are hashed with salted **scrypt**. Old SHA-256 hashes are upgraded automatically on the next login.
  - Repeated failed logins are rate-limited per IP with exponential backoff (HTTP 429 + `Retry-After`).
  - New passwords need at least 8 characters, and `admin` is rejected.
  - New `POST /api/auth/logout` revokes the session.
- **No more localhost bypass**: the physical LCD renderer now uses a random internal token generated each time the server starts. Requests from inside the container without credentials now get 401.
- **Wallpaper uploads**:
  - The file content is checked with Pillow; only PNG, JPEG, GIF and WEBP are accepted, up to 10 MB.
  - The stored file's extension comes from its detected type, not the uploaded name.
  - Filenames are reduced to a bare name, so paths can't be smuggled in.
  - Downloads send an explicit content type with `nosniff`.
- **Filesystem containment**:
  - `/api/browse`, `/api/mkdir` and the copy-button destination only accept paths inside `BROWSE_ROOTS` (default `/mnt/user`).
  - Paths are fully resolved first, so `..` tricks and symlinks can't escape.
  - The folder browser only lets you navigate within those folders.
- **API hardening**:
  - `/docs`, `/redoc` and `/openapi.json` are off unless `ENABLE_API_DOCS=1`, and need a login when on.
  - `/layout`, `/state` and `/fans` requests are validated against typed schemas.
  - Request bodies over 16 MB are rejected (HTTP 413).
  - Error responses no longer include raw exception text.
- **Crash-safe config**: all JSON state (sessions, events, fans, LED, layout, buttons, wallpapers, security) is written atomically (temp file → fsync → rename).
- **New `GET /api/health`** (no login needed): reports version, collector heartbeat age, LCD renderer status, failsafe state and critical-temperature state.
- Cleanup: removed the dead `_old_collect_wrapper`, and moved the mobile CSS fix from an HTML injection in `app.py` into `style.css`.

## v0.8.6 (2026-10-05)
### 🪟 Dock Hover Previews & Alert Cleanup
- **Dock Hover Preview Cards & Live Thumbnails**:
  - Implemented an interactive mouse-over hover preview card for all OS dock items (`#dock-hover-tooltip`).
  - Displays the target window title, icon, and dynamic status pill (`ACTIVE`, `MINIMIZED`, or `WORKSPACE`).
  - Renders a live miniature visual thumbnail preview:
    - **System Console**: A scaled replica of the live 640×172 hardware LCD display with real-time gauges, dials, temperatures, and disks.
    - **S.M.A.R.T. Diagnostics**: Disk model, health status indicator, and power-on hours summary.
    - **Media Card Ingest**: Live copy status, progress bar percentage, and active filename.
    - **Destination Folder**: Target storage filesystem path.
    - **Dashboard Home**: NAS chassis thumbnail with workspace shortcut hint.
- **Removed Debug Minimize Toast Alert**:
  - Removed accidental `showToast("Minimize clicked")` call from `modals.js`, preventing spurious red alert notifications from appearing when minimizing diagnostic windows.

## v0.8.5 (2026-10-05)
### 🖥️ Desktop Workspace Icon & Console Window Enhancements
- **Top-Left Scaled Chassis Desktop Icon**:
  - Relocated the NAS chassis hero image from the center stage to the top-left corner of the desktop workspace (`top: 24px, left: 24px`).
  - Scaled down to 20% width (`136px`) and encapsulated it in a sleek interactive desktop card (`.chassis-desktop-icon`) featuring glassmorphism backdrop blur, live telemetry pulse indicator dot, and tactile hover elevation.
- **Click-to-Open Dashboard Window Management**:
  - Clicking the top-left chassis desktop icon immediately restores and brings the System Console window (`#console-window`) to the front, complete with a focus-pulse animation.
- **Window Controls (Close & Standalone Pop-out)**:
  - Added a dedicated Close button (`✕`) to `#console-window` header alongside the Minimize button (`–`), allowing users to close the dashboard window and enjoy an unobstructed desktop wallpaper.
  - Added a Pop-out button (`↗`) allowing users to launch the LCD dashboard into a dedicated standalone popup window (`/?mode=lcd`) for secondary displays.
- **Physical LCD Isolation Guarantee**:
  - Explicitly added `.chassis-desktop-icon` to [lcd-direct.css](frontend/src/lcd-direct.css) to ensure the physical 172×640 LCD display (`/dev/fb0`) remains 100% untouched and renders pure hardware telemetry without desktop shortcut elements.

## v0.8.4 (2026-10-05)
### 🛠️ Hardware Integration & WebUI Controls Restoration
- **ARGB LED Strip Control & Stability**:
  - Realigned all component IDs and classes in `led-control.js` (`#led-slider`, `#led-val-display`, `#speed-slider`, `#btn-toggle-led`, `#reactive-toggle`, `.color-chip`, `.color-chip2`, `.effect-btn`, `.profile-pill`) to match the HTML structure, restoring click actions across all colors, effects, brightness sliders, and preset pills.
  - Added `-hupcl` (disable hangup on close) serial configuration in `backend/hardware/led.py` to prevent CDC-ACM microcontrollers from dropping DTR and rebooting upon packet transmission.
  - Prevented routine background disk I/O in `stats_collector.py` from repeatedly overriding manual user lighting preferences.
- **Dynamic Fan Curve Custom Points & Drag Controls**:
  - Corrected SVG curve path element selector IDs (`curve-svg-path` and `curve-area-path`) in `fan-control.js`, resolving an issue where control point handles (`ch-0`, `ch-1`, `ch-2`, `ch-3`) defaulted to `(0, 0)` in the top-left corner.
  - Enabled smooth interactive mouse and touch drag handles across the thermal gradient map.
- **CPU Fan Software Control**:
  - Reconnected the `cpu-fan-toggle` switch in `fan-control.js` to control `pwm3` and `pwm3_enable` (1 for manual curve with 90s hold timer, 2 for firmware/BIOS auto).
- **Manual PWM Override Status Indicator**:
  - Updated `#fan-pwm-val-display` so that when automatic curve control is engaged, "Auto Curve" is displayed in a grayed-out, dimmed state (`color: var(--muted); opacity: 0.5`). When the manual override slider is actively used, the badge updates dynamically to `${pct}% (Manual Active)` in bright accent styling.
- **Chassis Media Slots & Capacity Badges**:
  - Added live capacity formatting to the Source Media Slot dropdown (`SD 4.0 Slot [125.3 GB]` or `[Empty]`).
  - Added a dedicated `#media-slot-info-badge` indicator badge in the Copy Button drawer tab showing current inserted media status (`SD: 125.3 GB` or `SLOTS EMPTY`).
- **Hardware Copy Button & Collision Rule Handling**:
  - Restored full copy toast lifecycle (`#copy-toast`) in `dashboard.js`, providing live transfer progress, file counts, transfer rate (MB/s), ETA estimations, pause/resume, and abort confirmation.
  - Added an "Existing File Collision Rule" setting in the Copy Button tab (`skip`, `overwrite`, or `ask`), defaulting to automatic skipping so that front-panel copy button presses never hang indefinitely on file collisions.
  - Added interactive collision action buttons (`Skip Existing`, `Overwrite All`, `Cancel`) to the copy toast modal for manual confirmation when configured.
- **Physical LCD Real-Time Layout & Timezone Synchronization**:
  - Added layout version detection and `applyDashboardLayout()` trigger directly inside `applyStats()` in `dashboard.js`.
  - Reordering cards, toggling card visibility, resizing modules, or updating timezones and clock formats (12h/24h) on the Live Canvas or Settings drawer now immediately synchronizes to the physical `/dev/fb0` LCD screen in real time.
- **Console Overlay Pointer-Events Fix**:
  - Set `pointer-events: none` on `#console-modal-overlay` while keeping `#console-window` interactive, eliminating invisible fullscreen click interception over the top bar and Toolkit Settings button.

## v0.8.3 (2026-10-05)
### 🔔 Toast System Refactor & Standby Confirmation
- **Top-Centered Notification Toasts**: Re-engineered system notification toasts to always render centered at the top of the browser window below the top navigation bar (`top: 64px`, `z-index: 100000`). Solved the issue where default password security warnings and system alerts were hidden behind the ZETTNAS System Console window.
- **Standby Drive Confirmation Toast**: Fixed confirmation prompt for sleeping/standby drives, rendering a focused dialog below the top bar (`z-index: 100002`) with a subtle backdrop. Users can choose to cancel (leaving the disk asleep) or confirm (`⚡ Wake & Inspect`) to spin up the drive and retrieve SMART health details.
- **Robust Standby Drive Detection**: Enhanced click delegation in `dashboard.js` to cross-reference both DOM classes and reactive telemetry data (`stats.disks`), guaranteeing standby drives are accurately identified.
- **Separation from Media Card Ingest**: Decoupled general system alerts from the media card copy-engine UI (`#copy-toast`), eliminating unnecessary full-screen backdrops and copy progress artifacts during system notifications.

## v0.8.2 (2026-10-05)
### 🐛 Bug Fixes & Drive Interaction Reliability
- **Invisible Modal Click Interception**: Resolved an issue where closed diagnostic modals (SMART diagnostics, metrics, confirm dialogs) remained present in the DOM over `#diskRow` with `pointer-events: auto` at zero opacity. Added explicit `display: none !important`, `pointer-events: none !important`, and `visibility: hidden !important` to all inactive modal backdrops and child windows.
- **Disk Row DOM Preservation & In-Place Updates**: Fixed `renderDisks()` continually destroying and recreating the entire `#diskRow` DOM every 2 seconds caused by comparing role-ordered arrays against raw hardware-ordered arrays. Switched to sorted device comparison and smooth in-place updates of temperatures, standby states, activity dots, and bar gauges.
- **Event Delegation on Disk Tray**: Implemented robust event delegation on `#diskRow` for disk selection, guaranteeing click events are never dropped or detached during stats polling cycles.
- **Device Parameter Normalization & SMART Detail**: Updated `/api/disk_detail` to automatically strip `/dev/` prefixes and translate device aliases (e.g., `nv0` -> `nvme0n1`), eliminating 400 "Invalid device parameter" errors.
- **Standby Drive Wakeup Timeout**: Increased `smartctl` execution timeout in `backend/hardware/disks.py` from 12s to 20s, allowing high-capacity mechanical hard drives sufficient time to spin up from standby sleep mode without timing out.
- **Modal Dismissal Enhancements**: Added click-outside backdrop dismissal to confirmation dialogs and the folder browser modal.

## v0.8.1 (2026-10-05)
### 🐛 Bug Fixes & Hardware Display Restoration
- **Physical LCD Hardware Rendering**: Fixed display cutoff in headless framebuffer output (`lcd-direct.css`) by ensuring `.smart-modal-backdrop` does not hide `#console-modal-overlay` and restoring hardware orientation transforms (`rotate(90deg) translate(0, -172px)`).
- **Physical LCD Output Isolation**: Suppressed WebUI toast alerts, confirm dialogs, and desktop background wallpapers in direct LCD mode (`mode=lcd`), ensuring clean, distraction-free hardware telemetry.
- **Toolkit Settings Drawer Restoration**: Corrected drawer element selectors (`#led-drawer`, `#drawer-overlay`), reconnected tab navigation (Dashboard Layout, LED Strip bar, Fans, Copy Button, Misc), and restored settings keyboard shortcuts.
- **Dashboard Layout Persistence**: Added missing `GET /api/layout` endpoint in `backend/api/system.py` to prevent 404 errors when loading dashboard arrangements.

## v0.8.0 (2026-10-05)
### 🎨 Frontend Modularization & Component Architecture (Phase 3)
- **Monolithic main.js Deconstruction**: Decomposed the monolithic 3,604-line `main.js` into focused, reusable ES modules under `frontend/src/`:
  - `api.js`: Centralized API client managing Bearer token auth, 401 Unauthorized handling, and JSON serialization.
  - `event-bus.js`: Reactive pub-sub event bus supporting `.on()`, `.off()`, `.emit()`, and `.once()` while retaining backward compatibility with the `EventTarget` DOM API.
  - `state.js`: Centralized reactive state store maintaining active layout, telemetry cache, theme, fan curve points, and view preferences.
  - `components/dashboard.js`: Hardware telemetry renderers, radial gauges, fan tachometers, and dynamic drive trays.
  - `components/dock.js`: MacOS-style dock manager, active window depth stack (`bringToFront`), modal minimize/restore, and universal window dragging (`makeDraggable`).
  - `components/fan-control.js`: Interactive SVG fan curve editor with drag-and-drop thermal nodes, zone isolation filters, and PWM profile management.
  - `components/led-control.js`: Physical and virtual ARGB lightbar effects, color hex palettes, speed, and night schedule.
  - `components/mini-preview.js`: 640x172 mini LCD canvas preview, drag-and-drop card rearrangement, scaling, and layout persistence.
  - `components/wallpapers.js`: Custom wallpaper gallery, upload, selection, rename, and deletion.
  - `components/events.js`: Hardware alert and diagnostic event logger with log filtering and clearing.
  - `components/settings.js`: Toolkit settings drawer, auto-copy button options, screen backlight dimming, and security forms.
  - `components/metrics-chart.js`: Chart.js telemetry line graphs across historical ranges (1h, 6h, 24h, 7d, 30d).
  - `components/auth.js`: Login dialog controller, credential verification, and token storage.
- **Dedicated Framebuffer Isolation (`lcd-direct.css`)**: Extracted all headless LCD framebuffer (`172x640`) rendering rules out of `style.css` into a dedicated stylesheet.
- **CSS Specificity Overhaul**: Slashed `!important` declarations by **84%** (from 114 down to 18), eliminating specificity wars while preserving responsive layout integrity.
- **Robust Error Handling**: Added modal confirmation dialogs for drive wakeups and error-handled API requests across all user interactions.

## v0.7.0 (2026-10-05)
### 🏛️ Backend Modularization & API Architecture (Phase 2)
- **Monolithic Deconstruction**: Refactored the monolithic ~2,300-line `app.py` into a clean, maintainable `backend/` Python package with clear separation of concerns across configuration, state management, database telemetry, hardware interfaces, background daemons, and route handlers.
- **Dedicated Hardware Layer (`backend/hardware/`)**:
  - `cpu.py`: CPU core telemetry, thermal readings with fallback across sysfs hwmon sensors.
  - `memory.py`: `/proc/meminfo` RAM parser.
  - `fans.py`: PWM fan curves, fan speed reading, zone-based thermal holds.
  - `led.py`: ARGB LED protocol, CRC table calculation, rainbow effect worker.
  - `screen.py`: Screen brightness controls and scheduled night mode logic.
  - `network.py`: Network interface traffic calculation and IP resolution.
  - `storage.py` & `disks.py`: Storage pool capacity metrics, SMART health attributes, chassis model detection.
- **Background Daemon Services (`backend/services/`)**:
  - `stats_collector.py`: Continuous hardware telemetry collector and 5-minute SQLite metric logger.
  - `lcd_renderer.py`: Low-latency Playwright Chromium framebuffer (`/dev/fb0`) renderer.
  - `button_listener.py`: Hardware button interrupt and SD/TF media copy trigger listener.
  - `copy_engine.py`: High-speed multi-threaded media backup engine with EXIF metadata parsing.
- **Validated Data Models (`backend/models/schemas.py`)**: Implemented strict Pydantic v2 schemas for all API inputs (`LoginRequest`, `SecurityUpdateRequest`, `FanConfigRequest`, `LedConfigRequest`, `WallpaperSelectRequest`, `WallpaperRenameRequest`, `ButtonConfigRequest`, `CopyConfirmRequest`, `MkdirRequest`).
- **Modular API Routers & Versioning (`backend/api/`)**:
  - Segmented routes into dedicated domain routers: `auth`, `stats`, `fans`, `led`, `wallpapers`, and `system`.
  - Added modern `/api/v1/*` routes alongside 100% backwards-compatible `/api/*` aliases for frontend stability.
  - Standardized REST compliance for event clearing (`GET`, `POST`, and `DELETE` on `/api/events/clear`).
  - Auto-generated interactive OpenAPI / Swagger docs at `/docs` and `/redoc`.
- **Slim Entrypoint & Docker Compose Mount**:
  - Root `app.py` reduced from 2,300+ lines to ~140 lines using FastAPI `lifespan` lifecycle management.
  - Updated `docker-compose.yml` to bind-mount `./backend:/app/backend` for hot code changes without full container rebuilds.

## v0.6.0 (2026-10-05)
### 🛡️ Security & Stability Hardening (Phase 1)
- **Session-Based Authentication Engine**: Eliminated critical auth token leak where raw SHA-256 password hashes were returned to the client and accepted as bearer tokens. Implemented cryptographically secure, random session tokens via `secrets.token_urlsafe(32)` with 30-day TTL expiration, active session pruning, and server-side persistence in `sessions.json`.
- **Default Password Audit & Alerts**: Added proactive default credential detection (`is_using_default_password()`). The system now displays prominent startup console warnings, exposes password health via `/api/security`, and automatically logs a warning alert to the dashboard Event Log if the default `"admin"` password is still in use.
- **Thread Lock Integrity (RLock)**: Resolved a critical race condition where `Z_STATE.lock` was reassigned 4 separate times across module load, breaking mutual exclusion. Consolidated all state initialization inside `ZettState.__init__` with a single, persistent `threading.RLock()`.
- **Deduplication & Error Recovery**: Removed redundant duplicate definitions of `_load_events()` and `add_event()` (lines 1599/1609). Fixed an interrupted `except Exception as e:` handler in `render_lcd_loop()` to ensure the LCD framebuffer streamer can cleanly recover from frame capture errors.
- **Robust Exception Handling**: Replaced all 15 bare `except: pass` blocks across file operations, hardware sysfs reads, and JSON loading with explicit, targeted exception tuples (`json.JSONDecodeError`, `OSError`, `ValueError`, `IndexError`), preventing suppression of critical system signals (`KeyboardInterrupt`, `SystemExit`).
- **Container Build Hardening**: Added `.dockerignore` to keep development dependencies (`node_modules/`, ~25MB+), `.git/`, `.env`, and local `data/` out of production Docker container builds.
- **Pinned Dependencies**: Explicitly pinned all runtime packages in `requirements.txt` (`fastapi==0.115.0`, `uvicorn==0.32.0`, `sse-starlette==2.1.3`, `aiofiles==24.1.0`, `exifread==3.0.0`, `Pillow==10.2.0`, `playwright==1.42.0`).

## v0.5.1 (2026-10-02)
### 📱 Mobile UI Viewport Constraint Fix
- **System Console Clipping Fix**: Constrained the physical `.chassis-front-panel` modal to `max-height: 85vh` with `overflow-y: auto` in mobile responsive views (<= 720px). This prevents the vertically centered fixed modal from getting pushed off the top edge of mobile browser viewports.


## v0.5.0 (2026-10-02)
### 🖼️ Wallpaper Gallery & UI Polish
- **Custom Wallpaper Engine**: Upload custom images from your device to instantly overwrite the default studio background. Wallpapers are permanently saved in the Unraid `appdata` directory.
- **Wallpaper Gallery Management**: Added a dropdown gallery to browse, switch between, rename, and selectively delete past wallpaper uploads without needing to re-upload.
- **Zero-Latency Authentication Exception**: Added a precise middleware exception allowing the browser to natively GET and render wallpaper images seamlessly without triggering API authentication `401 Unauthorized` blocks.

### 🪟 Windows Depth & Dock Management
- **MacOS-Style Persistent Dock**: Pinned the ZettNAS dock `z-index` to absolute foreground. The dock now intelligently tracks active windows via depth tracking and brightly highlights the icon of whichever application currently holds foreground focus.
- **System Console Refinements**: 
  - The System Console now perfectly centers itself on the dashboard viewport upon initial page load.
  - The draggable hitbox has been expanded to encompass the entire top bezel.
  - The console bezel geometry has been re-architected with absolute positioning to perfectly match the top and bottom padding for symmetrical hardware aesthetics.
  - Fixed a collision bug between Javascript position dragging and CSS `transform` animations that caused the console to rapidly slingshot across the screen when first grabbed.
  - Eliminated `.card-collapsed` CSS padding stripping, restoring cohesive 14px padding to all minimizable toolkit sections.


## v0.4.1 (2026-10-02)
### 📱 Mobile UI/UX Optimization
- **Dashboard Z-Overlap Fix**: Overrode flex-basis collapse issues on mobile viewports. Upper dashboard cards and lower disk groups now correctly stack in a column on narrow screens instead of overlapping.
- **Top Navigation Compaction**: Dynamically hides the `/dev/ttyACM0` and `/dev/fb0` telemetry pills on screens under 720px to prevent layout squishing.
- **Iconographic Toolkit Settings**: Compresses the "TOOLKIT SETTINGS" drawer button into a sleek, center-aligned `⚙` icon-only button on mobile to preserve critical header space.
- **Chassis Touch Targets**: Slashed the excessive side padding on the physical `.chassis-front-panel` box specifically for mobile, expanding the interactive dashboard closer to screen edges for easier tapping.
- **LCD Preview Responsiveness**: Protected the 640x172 "Live Canvas Re-arrange" mini-preview from inheriting the mobile dashboard's vertical column wrapping, keeping the drag-and-drop tiles perfectly aligned.
- **Dynamic Mini-Canvas Downscaling**: Added a `--mini-scale: 0.46` hook to the mobile layout. The preview canvas now perfectly fits within the mobile settings drawer without horizontal compression or text clipping.


## v0.4.0 (2026-10-01)
### 🏗️ Major Architectural & Decoupling Upgrades
- **Frontend Modularization (Vite ES6)**: Eradicated the monolithic `app.js` file. The frontend has been entirely decoupled into strictly scoped ES6 modules (`api.js`, `state.js`, `ui-layout.js`, `hardware-events.js`, `modals.js`, `toast.js`, `folder-browser.js`, `event-bus.js`).
- **Vite Build Pipeline**: Transitioned from raw static files to a modern Vite build pipeline (`npm run build`), delivering minified, hashed, and optimized assets directly to the Python backend.
- **ZettEventBus Custom Event System**: Implemented a native Javascript `CustomEvent` bus to completely decouple the layout engine, modals, and hardware telemetry events.
- **Backend Thread-Safety & Optimization**: 
  - Restructured `app.py` to decouple global state into a thread-safe `ZettState` manager.
  - Implemented dynamic `ETag` and `gzip` compression caching for static assets.
  - Reduced Python `os.walk` passes during SD card ingestion from O(2n) to O(n).
  - Stopped spawning `stty` subprocesses on every single LED packet transmission, drastically reducing CPU overhead during smooth lighting animations.
  - Extracted repetitive GET/POST routing logic into DRY helper methods.

### 🐛 Bug Fixes & Refinements
- **LCD Preview Sync Issues**: Fixed a race condition where the mini-preview canvas structure would trap the disk row inside a restricted flexbox container, causing it to render as 0 pixels high until dragged. 
- **Telemetry Live-Sync Re-Write**: Replaced fragile `querySelector` ID polling for the preview canvas with robust 10 FPS `innerHTML` cloning, fixing an issue where preview numbers remained stuck at 0GB.
- **Cooling Duty Profile Calibration**: Fixed a UI bug where Fan PWM sliders and presets misleadingly presented the 8-bit limit as `255`. The interface now correctly scales and displays the true hardware limits (67, 120, 155, 183 PWM).
- **Modal Event Crashes**: Fixed silent `ReferenceError` crashes in the main update loop that occurred after decoupling modal functions.
- **AbortControllers**: Added `AbortController` signals to S.M.A.R.T. modal fetches to gracefully cancel obsolete disk queries.

### 🎨 UI / UX Enhancements
- **Responsive Tablet Overlay**: Added a `max-width: 1100px` breakpoint so the dashboard elegantly scales on tablets without clipping into the sliding settings drawer.
- **GPU-Accelerated Animations**: Replaced expensive CSS `box-shadow` animations with pseudo-element `opacity` transitions (`boxEmber`), eliminating continuous browser repaints.
- **Accessibility (A11y)**: Fortified all modals and toasts with proper `role="dialog"`, `aria-modal`, and `aria-label` tags for screen readers.

## v0.3.1 (2026-10-01)
- **Fix:** Fixed hardware mapping issue where the container lost access to `/dev/mem` due to stripped `privileged` mode, preventing the physical Copy button from functioning.
- **Fix:** Unified the UI alert system to use the native, centered Modal UI for all frontend and validation errors, ensuring critical config errors are visible.
- **Fix:** Corrected an aggressive frontend bug where `applyStats` instantly hid active UI toasts.
- **Fix:** Implemented `mtime` file modification tracking on the backend Python static cache to safely allow instantaneous frontend JS edits.
- **Fix:** Added deep directory verification on "Save Configuration" to prevent saving bogus destination paths before copy operations.
- **Enhancement:** Increased visual error toast duration to 8 seconds for improved readability.



## 🚀 New Features & Capabilities

**1. Hardware Copy Ingestion System**
- **Physical "Copy" Button Integration**: The front panel "Copy" button on the Zettlab chassis can now be bound to instantly mount, read, and ingest contents from an inserted SD or TF card directly to your Unraid/Debian array.
- **Interactive Copy Progress UI**: Real-time copy progress, speed (MB/s), file-count estimates, and ETAs are now seamlessly streamed to a centered, blurred-backdrop modal on the web dashboard.
- **Dynamic Slot Capacity Detection**: The UI intelligently queries the Linux `sysfs` tree in real-time to auto-detect and report the live capacity of inserted SD/TF media cards.

**2. Intelligent File Collision Engine**
- **Overwrite Handling**: The ingestion backend now actively pre-scans for file collisions before copying. If duplicates are found, it safely halts and invokes a UI dialog allowing the user to "Skip Existing", "Overwrite All", or "Cancel".
- **Secure Abort Mechanism**: Added a "Cancel Transfer" UI drawer (Red `×`). Triggering this safely kills the ingestion thread and immediately purges any partially-written files to strictly prevent media corruption.

**3. Performance & Backend Upgrades**
- **Zero-Latency Telemetry**: Ripped out the standard polling delays. The physical front-panel button now triggers a `threading.Event()` to instantly wake the SSE engine, resulting in 0ms latency UI reactions.
- **Server-Sent Events (SSE)**: Upgraded the entire `/api/stats` architecture to use SSE (`/api/stats/stream`), drastically lowering overhead and browser network flooding.
- **In-Memory Caching**: Implemented a rigorous caching mechanism for disks, chassis detection, and static assets, utilizing dynamic `gzip` compression and `ETag` generation for near-instant dashboard loads.
- **Kernel USB I/O Tuning**: Ingestion mounts now leverage `-o noatime,nodiratime` kernel flags, freeing up maximum USB 4.0 read bandwidth (stress-tested to over 1000+ MB/s internal routing throughput).

## 🛠️ Bug Fixes & Stability

- **I2C Tachometer Filtering**: Patched an elusive hardware bug where the `hwmon` sensor would occasionally report spurious tachometer spikes (e.g. `8000 RPM`). Erroneous data above expected bounds is now aggressively filtered and safely zeroed out.
- **Hardware Bus Mapping Bug**: Explicitly filtered ingestion targets to the `usb` bus block-symlinks, ensuring the ingestion tool never accidentally attempts to mount your internal `sata` array disks.
- **Browser Memory Leak / Endless Prompts**: Fixed a DOM event-listener leak by implementing `dataset.listening` locks. This guarantees that UI cancellation prompts only fire exactly once instead of triggering 50 consecutive `confirm()` boxes and blocking browser execution.
- **Python Thread Scoping**: Restructured how asynchronous thread-locks and global variables are scoped, fixing a `SyntaxError: name used prior to global declaration` crash across endpoints.

## 🎨 UI / UX Polish

- The Toast overlay layout has been entirely rebuilt, detaching it from the right-hand panel and securing it as a true fixed `absolute` overlay with backdrop blurring.
- Text & Menu clarity tweaks: Correctly labeled the "Media card ingest" UI, updated the Copy Button setup description, and explicitly renamed the right-hand drawer tab to "Copy Button".
- Visually improved the interactive thermal map by explicitly restricting the olive green (`#6b8e23`) highlights specifically to the "Zone 1" active telemetry dot, leaving the overarching interactive curve and nodes at their original teal styling for maximum contrast.
