# Kiboto - Release Changelog

Kiboto was called ZettNAS before 2.0; the sections for earlier releases keep that name.

## Unreleased

#### Security

Kiboto OS and the Companion: the Docker proxy now reads app settings the way Docker does, whatever their letter case, refuses a request that names a setting twice, and checks folder-binding volumes before they are made; a container whose real settings were never allowed is not started.

A locked desktop no longer opens files through the WebDAV page, which now also waits for a required password change or two-step sign-in set-up.

The container terminal and VM consoles now wait for a required password change or two-step sign-in set-up, as the rest of Kiboto does.

A one-time ticket made from an API token is still treated as an API token, so what only a signed-in person may do stays refused to it.

A container terminal, VM console or remote desktop that is open when the desktop locks or signs out is now closed instead of staying usable.

API tokens can no longer add, list, remove or test the phones and browsers that get a person's alerts.

Apps from Git: a commit that gives an app devices, ports, extra rights, another user, other networks or a new container name now waits for you even with "Apply by itself" on, and the notice says what it changes.

Kiboto OS: a container whose name looks like a real host name (with a dot, or the machine's own name) is no longer written into the system's hosts file, so an app can't take over names such as the time or update servers.

Virtual machines: a USB device given to a machine is no longer left open to virtual machines after that machine stops or the device is taken from it.

Machine key: replacing the machine's data key or making a new recovery key now changes all of its files together, so a power cut or a full system disk can no longer leave a recovery key that opens nothing; a mismatch is shown and no settings copy is made from it.

Pool encryption: unlocking a pool tied to Secure Boot (PCR 7) with "Remember" now keeps that lock and no longer lets the machine's recovery key open the pool.

Kiboto OS: an update or going back no longer gives Samba's password databases or root's older audit logs to Kiboto's own user, and the root service gives them back at its start, so the file server starts again after an update.

Kiboto OS install image: until setup has finished, root's install password signs in over SSH only from the home network; a key or the machine's own screen works from anywhere.

Activity no longer shows the new name of a file moved into someone's home folder; the older security log routes mask home folders too.

A sign-in name that has no account is no longer written to the security log, and syslog lines can't be split by a value.

The old API tokens list is shown only to the built-in administrator.

Files: Create archive no longer reads files through links; a link is now stored as a link, and extracting a tar refuses a link that points out of its own folder.

Recycle Bin: emptying a bin no longer follows a folder that was replaced by a link while it was being emptied.

Files: only the real homes folder now counts as homes; a folder called "homes" anywhere else no longer gives anyone a private folder in it.

Share links and the family portal now keep age limits: a video above the limit of the person who shared it is refused, and a shared folder's zip leaves it out.

Network shares: sign-in hours and "must change password" now apply to SMB; the person's network account is off outside their hours and until they choose their own password.

Network shares: SMB now follows what a person's role may do; a guest can no longer write to shared folders over SMB.

Recycle Bin: a sleeping bin is no longer named to people who can't open its folder.

Photos: a new kid account given the name of an allowed kid is no longer allowed in People; faces read from an account that became a kid are forgotten.

Kib: search and chat no longer show videos above a person's age limit, transcripts included.

Files: making or unpacking an archive from an encrypted folder into a cloud folder that doesn't encrypt now asks first, as copying does.

DLNA: the media server no longer answers app containers, virtual machines or the machine itself.

Subtitles: a kid's or guest's download is no longer added to the household's list.

Files: resuming or undoing a transfer stopped by a restart is refused when the person lost access in the meantime.

Trusted reverse proxies are now checked against the address that really connected: Remote access devices count as home for console share links again, and proxy single sign-on works behind a proxy that adds X-Forwarded-For.

A container bridge address, which every visitor behind a tunnel app shares, is no longer blocked or locked out; the Cloudflare Tunnel app's visitors are counted one by one.

Share-link and album-link passwords: wrong tries now count IPv6 addresses per /64, and 50 wrong passwords within an hour lock that link for 15 minutes and tell the person who made it.

The directory sign-in password, the single sign-on client secret and the alert channels' passwords, tokens and webhook addresses are now stored encrypted with the install's key; settings saved before are encrypted at the next start.

A sign-in name that has no account is no longer stored in the lockout records or named in the security log.

Kiboto OS: the root service keeps its own record of where homes, app data and virtual machines live, takes only folders inside the storage folders, and no longer trusts the web process's files or the accounts database for them.

Kiboto OS: the root service refuses to hand folders or files to system accounts, and the file server's remove, turn-off and password operations now refuse system accounts and the admin sign-in account.

Kiboto OS: the root service now refuses file paths with ".." when it hands files back to their owners, acts only on the path it checked, and changes a file only if it is still the one Kiboto made.

Kiboto OS: Kiboto's own user is let into a pool's top folder only for pools actually mounted in the storage folders, and only after the pool was made, imported or unlocked successfully.

Pool operations in the root service (eject, disconnect, delete and erase, lock, rename, grow, balance) now act only on a pool the system has mounted inside the storage folder and that matches the pool by its id; a pool record that points elsewhere, names the system disk or carries a subvolume option is refused, and new or imported pools are mounted only on a folder the root service makes in the storage folder.

The root service now serves iSCSI disks, reads settings copies, moves tiered files and restores or rolls back snapshots only through files and folders it opened itself on pools that are mounted now, never through a path that could be swapped for a link after it was checked.

Root service: merged folders, going back to an earlier version and NFS exports now act only on folders it checked itself, never through a link, and only on pools that are mounted.

Root service: compliance and governance snapshot locks are kept in a record only root can change, so a locked snapshot can no longer be deleted by removing its lock file.

Root service: the file server can no longer be set to act as root, the administrator's sign-in account or any system account, and its accounts and secrets now live in a folder only root can open.

A new recovery key, a replaced data key and settings brought back from a pool now need your own password, checked by the root service; the machine's screen and a notification say when the recovery key changed.

Root service: files it reads from the data folder are never read through a link or from a pipe, and long operations can no longer take all of its capacity. Deleting an administrator now asks for your own password.

Root service: SSH keys, an app's full control and the machine cards and IOMMU settings now check your two-step code against the root service's own copy, which changes only with your password and a current code; a deleted person's entry is removed from it.

Root service: apps' names in the system's hosts file are plain names with real addresses only; cards, USB disks and drives of a mounted pool are never opened or offered for erasing; ejecting unmounts only what Kiboto opened.

Root service: kept copies, shared folders and their size limits are handled through the folders that were checked, never through a link put in their place; pool names reach the machine's screen without control characters.

Wrong passwords tried through WebDAV or SFTP now count against the same account lockout as the web sign-in, and every way in waits while it holds, so an account's password can't be guessed with a fresh allowance at each way in.

Kiboto OS no longer takes a public network as home for the firewall by itself: an administrator is asked at sign-in which network is home, and a machine that recorded one before shows a warning on the Security page until the owner chooses.

A terminal or a command into an app with host powers (Docker socket, privileged, host processes) now asks for an administrator's password first.

App operators who are not administrators give an app another person's private folder, the virtual machines' disks or a whole pool only with an administrator's password.

Kids and guests can no longer make download or "send me files" links for outsiders; links they made before stop working and stay listed for administrators.

Guests only read their own private folder, over SMB, in Files and through restoring an earlier version too.

Blocking an address by hand is refused for your own address, the reverse proxy's and the NAS's own, and Activity shows no block button on them.

Lost phone or tablet also removes the person's passkeys (ticked by default) and stops their alerts on every device.

Kiboto OS: before setup is done, the install's root password over SSH is also accepted from the machine's own global IPv6 network; other global addresses are still refused.

Administrators give their own password to open another person's private folder; it stays open to them for 15 minutes in that browser, and each opening is recorded (who, whose folder, when).

API tokens no longer open another person's private folder.

A network share or NFS export can no longer be made over the homes folder or inside a person's private folder, which went around the private-folder password. Shares made before keep working and show a warning with a fix on the Shares page.

Photos, People, Kib's search and photo thumbnails no longer show administrators other people's private photos until that person's folder is opened with the administrator's password; TVs over DLNA never get private folders.

A removed person's private-folder snapshots are deleted with their files, or renamed with the folder when it is kept, so a new person with the same name never sees them.

Removing a person forgets their Immich key and iCloud session; Immich keys are stored sealed and iCloud sessions stay out of settings backups.

Cloud drive sign-ins (rclone) get a sealed copy, and settings backups carry that copy instead of the plain file.

A removed person's cloud sign-ins, home-folder limit record, file-server account number and Kib folder entries are all removed, and a restart brings none of them back.

People with an age limit can't copy, move, rename or zip a video their limit refuses.

Videos in private folders are never looked up on TMDb, and a year alone in a name no longer makes a clip a film.

The DLNA media server never shows or plays anything in a person's private folder, whatever folder is picked.

Every storage pool is now mounted without set-user-ID files or device nodes (ZFS pools by their setuid and devices properties), so a file on a share or written by an app can't be used to gain root or reach the drives.

SFTP: every wrong password now reaches the sign-in lockout, also right after a good sign-in. Kiboto ships its own rclone, one pinned version checked against its makers' signed checksums, and no longer uses Debian's older one.

Companion: the install files and Unraid templates no longer give Kiboto's own container the Docker socket. A second small container, kiboto-docker, holds it and lets Kiboto make only the Docker calls it needs, keeping its own log of containers made with host access. Kiboto's own update takes kiboto-docker to the same version, and Kiboto says at start when the two differ. Installs made before keep working until they are moved (see the installation guide).

Kiboto's sign-in cookie alone no longer changes anything: every change, and every terminal or console connection, also needs a page key that only Kiboto's own page holds. An app at another port of the same address that receives the cookie can't act as the person. Pages signed in before the update keep working until their session ends; reading and downloads follow in a later step.

Making an older copy of the system the main one keeps today's keys and today's changed passwords, signs everyone out, and the confirmation lists which accounts go back to that day; the previous system is kept until the owner deletes it.

SFTP and WebDAV now refuse an account at once when it is locked after wrong passwords, turned off or given another role, instead of a few minutes later. Open SFTP and WebDAV connections end for a moment and clients sign in again.

Snapshots: deleting a snapshot no longer reads its lock file through a link placed beside the snapshots.

A cloud drive's settings can no longer change the kind of drive it is, and a person's own drive is mounted only if it is a kind Kiboto offers.

Moving apps to a pool: rewriting an app's Compose file during the move no longer writes through a link found in the app's folder.

Moving to a pool: the move now refuses when a folder on the pool on the way to the new place is a link, and the machines' disk renaming no longer follows links in the copy.

Sign-in: an app at another port of the NAS's address can no longer read through Kiboto with the sign-in cookie it receives: reads, downloads, pictures, films and live streams now need the page's own key too, which pictures, films and download links carry as a signature in their address (ADR 0025 step 2).

WebDAV: the WebDAV portal's web pages no longer open with Kiboto's sign-in cookie alone; they ask for the portal's own sign-in.

Single sign-on (OIDC and LDAP) settings can now be saved only by an administrator, and they can no longer give a role that can do more than the person saving them.

The list of share links no longer shows an administrator the address of a link into another person's private folder until they open that folder with their own password; they can still stop the link.

A share link to a single file now stops working when its file is replaced by a link to another file, instead of serving that other file.

A console share link stops working when the person who made it is deleted, turned off or may no longer share a screen, and a Watch together session ends when its host becomes a kid or a guest.

Files sent through a send-me-files link into a person's own folder now count against that person's quota, and their names no longer appear in the household's event log; only the person who asked is told.

Files: zipping, copying, moving or archiving the homes folder or the pool above it now asks for each other person's private folder first; share links on them are refused, and the homes folder can't be renamed or deleted in Files.

Files and search: another person's private folder opened through its snapshot folders (btrfs `@snapshots`, ZFS .zfs/snapshot) now asks for the administrator's own password, like the folder itself.

SMB: a failed sign-in with a name that has no account no longer keeps, shows or forwards that name; it is recorded as "(no such account)", as on the web.

Previous versions: a link kept inside a snapshot is no longer followed, so it can't serve another shared folder's file as a version.

Files: an administrator's transfer list, Recycle Bin restores and the list of casts no longer show or move another person's private files until that folder is opened with the administrator's password.

Push alerts: a browser that already receives another person's alerts can no longer be moved to a different account.

Apps: someone who manages apps but is not an administrator now needs an administrator's password to give an app another person's private folder, the virtual machines' disks or a whole pool, even when they may write to a shared folder that holds them.

Apps: a Compose file can no longer set the labels Compose and Kiboto keep for themselves; one could point "remove without a copy" at another app's folder.

Apps: an app's "Web UI" and "Open the web page" links now lead only to a web page on this NAS; an app's label could point them at another site.

SFTP: when wrong SFTP passwords lock a name, SFTP now forgets that name's sign-in within a few seconds, so the right password no longer keeps working from SFTP's own memory while the name is locked.

Sign-in: a lock with under a second left now still refuses the name at WebDAV and SFTP, instead of ending a second early.

Lock screen: screen readers and the Tab key can no longer reach widgets and buttons behind the lock screen.

Kiboto OS: "Make permanent" and "Bring these private folders back" on the Boot copies page are now confirmed by the server and recorded in the security log, and an API token can no longer use them.

Switch account now signs the current person out; before, a reload showed their lock screen or desktop again.

Pictures, files and streams opened by a signed address are no longer kept in the browser's cache longer than the address stays valid (thumbnails were kept for a year).

Updated cryptography to 51.0.1, uvicorn to 0.55.0 and fastapi to 0.165.2.

Virtual machines: an extra disk, disc image or shared folder attached to a machine now needs the person's own access to it, as in File Explorer; the right to manage machines no longer reaches other folders.

A snapshot under a compliance lock can no longer be deleted after it was renamed or its pool was renamed, and lock files on a pool that was still locked at start are now taken into the system's own record when the pool appears.

Taking in a btrfs, ext4 or XFS pool by its name now refuses a filesystem of the system disk itself, such as a boot partition that happens to carry that name.

Compliance locks of a renamed pool keep the pool's own folder even when the pool comes back locked, a lock file is no longer written for a snapshot that failed, the main storage folder is never taken in as a pool's locks, and ZFS locks taken in from lock files are now tied to their snapshot's identity.

Kiboto OS: making, keeping, giving or deleting a person's private folder refuses a link put in place of the homes folder or of the person's folder, and the root service no longer takes the web process's pool list for where the pools are.

Kiboto OS: Make permanent refuses a copy whose accounts database has a link or anything but a plain file in its place, and no longer writes the copy's database through files the web process could have left there.

Kiboto OS: the off-site restore's root service makes only the chosen folder writable, whatever its name holds.

Kiboto OS: making or removing a virtual machine's own folder refuses a machines' folder that is not on a mounted pool or has a link in its place.

Kiboto OS: off-site backups and restores run with the machine's keys, password files and service secrets out of their sight.

Replication: a copy brought back from the replica no longer takes the mount point, sharing or set-user-ID rights its stream carries, and one that would open outside its pool is refused.

Kiboto OS: off-site backups and restores write their progress only into plain files of Kiboto's own, refuse a link or anything else in their place, and see no devices.

Replication: a btrfs job's own snapshots are kept in a folder only the root service can change, and a link in place of a snapshot is refused instead of deleted through.

Storage: converting a folder to a subvolume or dataset copies only into the new subvolume held open, and a link put in its place is refused instead of copied into.

Move from the system disk: the source is deleted only after its copy on the pool is marked finished and compared with it file by file; a copy made by hand or reached through a link is refused.

Cloud drives: the root service makes a drive's cache folders only through real folders in the data folder, and a link put in place of one is refused instead of followed.

Settings: the secret key is read only from a small plain file, so a link, FIFO or endless file in its place no longer hangs the root service or apt; apt's hook gives up after two minutes.

Console reset: the root service keeps its own hash of the one-time password it made, and no longer copies a password hash or second step from the accounts database.

Make permanent: a passkey removed or an API token revoked since the copy was made stays removed, and each account keeps today's second sign-in step.

Make permanent: the root service's administrator password checks, second sign-in steps and the file shares' passwords follow today's accounts, so a password changed since the copy was made is refused.

Catalog: "Check the signature" verifies an app image's Sigstore signature for the exact digest against the maker the catalog names (Home Assistant, Seerr); the "Signed image" badge shows only after it passed.

Share, send-me-files and album links never reach another person's private folder, not even an administrator's; links made before stop working. To share such files, copy them to a shared folder first.

Administrators signed in through a sign-in proxy (Authelia, Authentik) no longer open other people's private folders; there is no password step for them, so these folders stay shut.

For people with an age limit, an archive or disc image named like a film or show their limit hides is refused like the video itself: it can't be opened, extracted, downloaded, copied or renamed, and the refusal says why.

Kiboto OS: the lowest version an update installs is now 2.1.4. Installing an older version, going back to a kept release older than that, or starting or making permanent a copy of the system from before it asks for an administrator's password, checked by the root service.

Kiboto OS: a copy is brought back from another machine only once an administrator has confirmed that machine with their password; Kiboto then remembers its identity (SSH host key) and brings copies back only from it.

Kiboto OS: Kiboto's web service now sees the system read-only except its own folders, has a temporary folder of its own and uses only the network kinds it needs; the root service refuses gaining rights and a few system calls nothing uses.

A ZFS pool taken in from another system mounts inside its own folder under the storage folder, never over the system's own folders; before allowing changes, Kiboto lists any of its folders that would mount elsewhere and moves them only after you agree.

A pool can't be erased while any snapshot on it holds a compliance lock; the refusal names each snapshot and its date. Snapshots under a governance lock are named in the erase dialog.

SFTP accounts can no longer be given people's private folders, an SFTP account no longer opens the private folder of a person with its name, and SFTP accounts and people can no longer share a name.

Signing a person out everywhere, the lost phone or tablet action, a new password or removing their passkeys now also signs them out of the family portal, and the portal keeps to their sign-in hours.

When a person is turned off or their sign-in hours end, their open network-share (SMB) connections are closed and their SFTP and WebDAV sign-in ends at once, instead of staying open.

WebDAV sign-ins are now accepted only through Kiboto's own WebDAV front, which counts every wrong password; tries sent to the internal WebDAV port directly are refused.

Administrators who sign in over SFTP, WebDAV or the WebDAV page no longer see other people's private folders; Files still opens them after the administrator's password

With a passkey as the second step, the WebDAV page, WebDAV and SFTP no longer accept the account password alone

Adding your first passkey gives the shared folders (SMB) a password of their own, shown once; mapped drives ask for it, and Security makes a new one

The WebDAV page's sign-in no longer reaches programs on other ports and works only from the browser and address it was made on; everyone signs in to the page once more

Wrong passwords coming only from outside your home network no longer lock you out at home; each address keeps its own limit

Wrong passwords on shared-folder (SMB) drives now count toward the same account limit as the other ways in, without switching your drives off

On Kiboto OS an SFTP account with no folders gets its own folder on the pool that holds people's private folders, not on the system disk; before the first pool it is refused with why, and the log says so once.

An SFTP account's folder "homes" means the real homes folder, which SFTP refuses as private folders; on Kiboto OS a folder on the system disk can't be an SFTP folder.

Shared-folder (SMB) drives follow a person's sign-in hours again: outside them the network account is turned off and open drives are closed.

The WebDAV page and the family portal say when it is the sign-in hours that keep someone out, and the right passkey at the wrong hour no longer counts as a failed try.

Lost phone counts the family portal sessions it ended.

A private-folders folder left on Kiboto OS's system disk by an earlier install is no longer shown over SFTP, WebDAV or the WebDAV page.

Adding a first passkey stops the account password working over SFTP and WebDAV at once, not a few minutes later.

Turning on two-step sign-in ends the person's open network drive connections, so a drive mapped with the account password has to use the shared folders' own password.

Replace current in an item's earlier versions is now refused on the server for people who are not administrators in a shared folder (it stays theirs in their own private folder); everyone who may write in a folder restores a copy instead, which never overwrites anything, and the list of versions no longer shows them the snapshots' names.

The setting that keeps automatic self-tests from waking sleeping drives can no longer be turned off through the API.

Pictures are decoded safely (pixel limit, metadata removed), a photo is read only where the person may open it and never from another person's private folder, and the sign-in page shows no pictures.

The people route no longer lets a person change their own name or e-mail address without these checks.

Family calendar: phones are set up only with the office suite's encrypted address in your private network (Tailscale). Before, the iPhone profile and the Android code sent the Kiboto name and password unencrypted over the home network; without an encrypted address the card now explains how to get one instead.

The live system stats no longer list every app's name, picture and ports for people who may not see the apps (Family members, storage and backup Viewers); they keep the counts, as the app access rules say.

Clearing finished transfers in File Explorer clears only your own; a family member could clear everyone's list.

Deleting an item from a shared folder's Recycle Bin for good now needs an administrator, like emptying the bin; your own private folder's bin stays yours.

Listing folders and following transfers now need a files permission, so an API token made for something else can no longer list folder names.

Settings asks before changes that reach other people or the internet: a new role (saying what it can do, with a red button for administrator, storage admin and backup manager), turning an account off, revoking an invite, deleting from quarantine, turning on single sign-on or directory sign-in, a token that can do everything, taking an app off the internet and offering your home internet to your devices.

Turning on HTTPS at home says that it accepts the Let's Encrypt Subscriber Agreement, with a link to it, and the server refuses to turn it on without that answer.

My activity no longer shows a row's stored fields (the request's route, method and internal ids) to people who are not administrators; administrators find them under Technical details.

Activity: Storage admins now see only file changes in shared folders, not sign-ins, devices or addresses. An existing Storage admin role is changed once when Kiboto updates.

#### Fixes

Virtual machines: a machine's TPM state is now part of its backups and comes back with a restore, so Windows no longer asks for its BitLocker recovery key after one.

Virtual machines: on Kiboto OS, cloning a machine with a TPM (Windows 11), the backup plan's test start and a restore from a plan copy no longer fail with a permission error.

Virtual machines: on Kiboto OS, files a machine writes into a shared folder can now be changed and deleted by the household over the network.

Virtual machines: processor cores chosen for a machine are now kept and used, also on Kiboto OS, where such a machine could not start before.

Storage: a dead drive of an encrypted mirror is no longer replaced while a new recovery key waits to be confirmed, and a key change waits while a drive is rebuilt; a mirror with one drive that refuses the key now opens without it instead of staying locked.

Pool encryption: a pool's copy of the machine's recovery key is renewed after a key change, written to every drive before the old one goes, and the page now says when it could not be kept.

Storage: creating an encrypted pool no longer ends in an error page that hides its recovery key when the first shared folder can't be made.

Drives: a drive under the new-drive check can no longer be made a pool, added to one or rebuilt onto while the check writes to it.

Storage: the pools step at start no longer reports success when automatic unlock of an encrypted pool failed, and it waits for the security chip.

Storage: a dead drive of an encrypted mirror can now be replaced with the machine's recovery key as well as the pool's own.

Storage: the delete-and-erase dialog no longer lists the shared folders of another pool whose name begins the same way.

Data tiering on Kiboto OS now moves files when thousands are due in one night; before, a long list was refused and nothing moved.

A tiering run that is stopped or loses power no longer leaves a visible half copy that blocks that file on later nights.

Tiering no longer removes a file that was changed or opened while its copy was being checked.

One file too big for the slower drives no longer stops the whole tiering run; it is skipped and the rest still move.

Nightly tiering and the off-site check and restore drill wait while the drives they read are asleep.

"Snapshot now" on the private folders keeps their saved daily snapshots instead of deleting about three weeks of them.

A full pool frees space by pruning old snapshots before it tries a new one, and lowering how many snapshots to keep prunes at once.

On Kiboto OS app backups no longer fail on a file only the app can read, and restores keep each file's owner and permissions.

An off-site restore is refused when its folder is on the system disk, on a pool that is not connected, or does not exist.

Previous versions on btrfs find a file's snapshots on any pool, and open much faster.

A restore can no longer run while a scheduled off-site backup is still pruning the same repository.

The Linux install file now includes the fan watchdog.

Kiboto OS: a Kiboto update waits for Debian's package work to finish (and the other way round), so the copy of the system kept before it never holds half-installed packages.

Kiboto OS: an update is refused in plain words when the system disk is almost full, and a copy of the system can be deleted from the copies list to free its space.

Kiboto OS: going back to the version before an update, also with `kiboto revert` at the console, runs that version's own code, so a broken new version can still be reverted.

Kiboto OS install image: a disk that still carries parts of a RAID array or volume group (old NAS drives) is no longer taken apart without asking, and the encrypted install asks before it writes to the disk.

Installing on a Debian set up with Debian's own installer no longer stops at ZFS for a missing contrib source, and a restart during the first start's package step no longer leaves setup stuck.

Uninstalling Kiboto now restores Debian's own boot menu entry and removes Kiboto's boot theme, console banner and firewall rules.

Kiboto OS install image: an offline folder without Debian's packages no longer skips waiting for the network, and the offline cache is removed after a good install.

Notifications: the app-crash alert switch and the monthly drive report now save when changed.

Live folders, transfer progress and container logs recover after the screen locks, without a reload.

A password set in the first-run wizard, for an SFTP user or for WebDAV keeps a space at its end, so signing in with it works.

The sign-in screen says what to do about a forgotten password.

Sharing files from a phone into a locked Kiboto asks to unlock and share again instead of losing them.

Ctrl+K inside Remote desktop goes to the remote machine instead of opening Start.

Light themes: Kib chat messages and unread alerts are readable.

An upload to a full disk or past your space says which it is and what to do.

Sign-in, passkey, people, invite and password errors show the reason in your language.

Expired, used-up or stopped share links and a wrong link password show a page in the visitor's language instead of raw data.

Pinning an app to Start before the pins loaded no longer removes the default pins.

German texts all use Sie, and counts read right in German, French and Spanish.

The offline cache stays small and refreshes pictures in the background.

Renewing the UPS server password asks first and shows what to change on the PCs.

Kids and guests can download the certificate to trust the NAS on their own devices.

Windows left past the browser's edge come back within reach; Enter confirms the admin password dialog.

Photos: Takeout and iCloud imports on Kiboto OS no longer count every photo as failed; photos keep the date they were taken, and iCloud no longer downloads the whole library again on each run.

Photos: turning a photo whose date is in the future no longer fails on Kiboto OS.

Videos: closing the player while a film is being converted no longer keeps a conversion slot busy until Kiboto restarts.

Merged (tiered) folders and open encrypted folders no longer wake sleeping disks for thumbnails, Kib's index or Photos.

Files: searching everywhere and opening the Recycle Bin no longer wake a sleeping disk.

Photos: people whose photos are gone no longer fill the People limit.

Files: a private folder made on first opening is now made with its own owner, quota and snapshots, not as a plain folder.

Photos: a sidecar copied with its photo now gets the new folder's owner.

The send-files page, family invite page, WebDAV portal and the phone page for connecting a cloud folder now show in the visitor's browser language instead of English only.

A WebDAV or SFTP sign-in whose home folder is missing is refused with a reason in the log, instead of making a plain folder that missed the person's storage limit and snapshots.

Activity describes every kind of security entry in words, and the syslog card says in words why sending failed.

Every error the server can send now reads in the person's language instead of a general message picked by its status.

The file label picker keeps keyboard focus inside and returns it when it closes; scrolls follow the reduced-motion setting.

Batch rename shows why a name check failed (for example, no connection) instead of hiding the message.

The real-disk test job sets the storage folder its pools are made in, so the pool checks accept them.

Kiboto OS: browsing, restoring from and rolling back to a snapshot work again, also for folders on a second pool.

Snapshots of a folder shared with neither SMB nor NFS are taken on the pool the folder is on.

Deleting a shared folder also removes its snapshot schedule; schedules of folders deleted earlier are removed at start.

Restoring an app backup that was given its own name brings the app back under the app's own name.

Kiboto OS: Windows Previous Versions finds the snapshots of shared and private folders again.

Adding a person with a role that does not exist is refused instead of quietly making them a family member.

A change to the file server's settings now takes effect at once on Kiboto OS instead of waiting for the next restart.

Opening WebDAV in the browser with no home folder yet makes it the way every home is made (with its size limit and snapshots) instead of a plain folder.

Kiboto OS: deleting a person while Kiboto's root service is not answering is refused before anything changes, instead of leaving their machine account and file server sign-in behind; a deletion that still could not finish says so, and the root service removes a left-over account at its next start when it is one Kiboto made itself (never an account made by hand).

Snapshot schedules for a folder made as a ZFS dataset without a shared folder now take the snapshot on its ZFS pool instead of failing, and Run now stores its result, so an old error no longer stays on the schedule after a good snapshot.

Apps: an update of one app in a Compose project of several unrelated apps copies only that app (and its database or anything tied to it) first, not every app in the project, so it finishes much sooner.

Apps: the copy kept before an update, and an app backup, are written about twice as fast (the app is paused for less time); older backups restore as before.

Apps: an update shows how far its copy is ("1.2 of 6.5 GB") and a bar that only moves forward, and says when a parity check or drive rebuild makes it slower.

Apps: cleaning up unused Docker images removes four at a time, so a cleanup of hundreds of old images finishes much sooner.

The stacked-view button no longer shows on a wide screen with a mouse, where pressing it left the screen blank; on tablets and touch screens it loads the stacked layout before switching, and its icon stays visible while it is on.

Several buttons, borders and window shadows that used a colour that was never defined now draw with the theme's colours.

Borders, focus outlines, tints, warning colours and shadows that drew a fixed colour in every theme now follow the chosen theme.

Settings: "Search settings" now works. It is a search field at the top of the sidebar (and above the page list on a phone; Ctrl+F or Cmd+F inside Settings) that finds any page, tab or single setting by name as you type, also by words such as 2FA, SMB, fan or DHCP. Choosing a result opens it where it lives and highlights it. Settings that show only with "Show advanced tools" are listed and marked; choosing one points to that switch.

Desktop icons side by side are now as far apart as icons above and below each other; icons placed before move onto the wider grid once, without overlapping.

A desktop icon you placed where another icon normally sits no longer gets pushed to a different spot the next time the desktop is drawn.

Videos: the Library button is now Settings, with the gear, and opens one Video settings page: folders, online details and artwork, age limits and family lists, sharing at home (DLNA and casting open in Settings → Network) and privacy, with the household's settings apart from each person's own (their online accounts, their age limit). The section tabs step aside while it shows.

Photos no longer asks you to type a folder path ("Pick a folder"); an empty library points to Folders, and administrators to Photo settings.

Share-link, send-files, invite, phone sign-in and WebDAV portal pages use the language the link's maker chose when the visitor's browser asks for none of Kiboto's languages.

A long upload pauses while the desktop is locked and carries on by itself after unlocking, instead of failing.

Apps: containers and networks Kiboto installs now carry only Kiboto's own label names; an app installed before gets them the next time it is updated or changed.

Kiboto OS: changes to shared folders are saved again when the file server's settings folder had been made by the system; it is given back to Kiboto at start.

Kiboto OS: no more warning at start that the service files were not checked, and no half-written service file left behind after a power cut.

Snapshots: taking a snapshot of a pool's folder, "Snapshot now" and the override delete of a locked snapshot now answer with an error and its reason when nothing was made or deleted, instead of a success.

The features page no longer says private folders are shut to everyone else without mentioning administrators.

Removing an app without keeping a copy now removes its own folder in the apps' folder too.

A refused terminal into an app with host powers now says why it closed.

The Activity rows for an administrator's password given for an app change now show the address it came from.

On a PC that isn't a Zettlab board, Kiboto now only reads the fans until you turn fan control on in the fan window and choose which fans cool the drives; the others are never written, and each fan gets the board's own settings back when Kiboto stops driving it.

On Kiboto OS, virtual machines, installer images and apps now wait for a storage pool ("Make a storage pool first") instead of filling the system disk.

Deleting a storage pool is refused while apps or programs still use it, instead of leaving it unmounted but not deleted; an erase that stops before any drive is erased mounts the pool again.

Kiboto OS: the drive keys sealed to the machine are now in one place that every copy of the system mounts, so starting a copy from before an update after a key was rotated, renewed or replaced still opens the pools with today's key. They move once at a start, and only after each key has opened its pool from the new place; the old copy is removed at the following start.

Storage: deleting a pool is refused again while a program has files open on it; the check no longer needs a tool that Kiboto OS does not include.

Storage: moving what stayed on the system disk to a pool now lists the virtual machines even before the Virtual machines page has been opened.

Snapshots: "Snapshot now" on Private folders no longer says a snapshot was taken when none could be; it says why.

Snapshots: a snapshot of a plain folder on a Btrfs pool now says in plain words that the folder must be made snapshot-ready first.

Snapshots: a ZFS snapshot can be deleted by the name ZFS shows for it, and a name that matches no snapshot is said plainly.

Activity: a terminal opened into an app with full control of the machine now reads as a sentence and shows the address it came from.

Activity: a wrong administrator's password typed for an app change is now recorded under the person who typed it, not under the administrator.

Picking a folder in a dialog no longer changes the card copy destination or shows "Button configuration saved".

Shares: only people who manage shares are told which shares open people's private folders.

Kiboto OS: no private folder is made on the system disk. A person added before the first storage pool gets their folder when that pool is made, and People says so until then; a folder made there earlier stays, with a warning.

Kiboto OS: making a copy of the system the main system now moves people's private folders into it; a copy that still holds one is never deleted, and says whose folder it holds.

Kiboto OS: after making a copy the main system, the boot menu lists every copy the page lists.

Kiboto OS: a power cut during the start that makes a copy the main system no longer leaves it half done; the next start finishes it.

Kiboto OS: a copy of the system whose description could not be read is listed as of a kind not known, not as a copy before package updates.

Kiboto OS: erasing a pool no longer leaves people's private folders, the apps' data or the virtual machines recorded on it; people's folders are made on the next pool.

Kiboto OS: after the file server's accounts moved to a new folder, network sign-ins no longer fail as an unknown user until a restart.

Kiboto OS: a copy of the system that still holds private folders says Delete is refused until they are brought back, before you try.

Kiboto OS: making a copy the main system names each person once in its confirmation, and says which copy their private folder is in.

Storage: ejecting a pool on Kiboto OS now checks first for programs that still have files open on it and names them, as it does elsewhere, instead of failing later with a plain busy error.

Snapshots: "Snapshot now" on Private folders now says how many snapshots were taken, instead of a message with a blank where a name should be.

Two-way sync's preview lists the files it would copy again with rclone 1.76, which colours its log.

Boot copies: a copy whose record is damaged is no longer the first one removed; it is kept until you delete it and shows "date not known".

Boot copies: why Delete is unavailable is now shown under the button, also on touch screens.

Boot copies: Make permanent's confirmation uses the normal (not red) button.

After the only pool is erased and a new one made, people's private folders are made on the new pool and their accounts name it again.

In a virtual machine, opening a folder no longer asks to wake a disk that cannot sleep.

Storage no longer calls an ordinary system disk "System Boot Flash (eMMC)" when there is no pool; it shows the disk's model.

Videos: reading a very long video name (from a lookup or a play request) no longer keeps the server busy for seconds; a lookup's path is now limited to 4096 characters.

Sign-in lockout: a name typed at a WebDAV or SFTP sign-in can no longer start a line of its own in the log.

Tapping a video on a phone to show its controls no longer flashes a blue box over the whole player.

GET /api/roles lists Kiboto's own roles and any custom ones; it was missing, so a client saw an empty list.

Boot copies: "Start from this copy once" and "Bring these private folders back" ask with the usual go-ahead button in their own words; red stays for Delete.

A role change that only gives someone more access reloads the file server's settings instead of restarting it, so nobody's network share connection drops; a change that takes access away still restarts it.

After a pool is erased or exported, the network shares on it are left out of Samba's settings until the pool is back, instead of pointing at folders that are gone.

Share links, app backup downloads and data exports of files or folders named in Chinese, Polish or with emoji now download instead of failing.

Photos: the upgrade no longer turns on adding phone and import folders by themselves for installs set up after October; only installs set up from this version on start with it on.

Videos: clips a kid sends with the phone uploader now count as home videos from their camera folder, so their age limit no longer hides them.

Uploads: a large upload is refused up front when the pool lacks room for it twice (its pieces and the joined file) plus 1 GB, instead of filling the pool and failing at the end.

Files: the Permissions dialog no longer says the change worked when the system refused it; it names the item that kept its rights.

Videos: a folder set to "Photos only" no longer shows its clips in Videos.

Casting and Watch together: stopping a cast, turning casting off, removing a guest or ending a session now stops its live conversion, so a TV that ignores Stop no longer keeps the NAS busy.

Videos: choosing Automatic quality now follows you to your other devices, like the other player settings.

Videos: converted copies kept in the background are limited to one per person and four at once, so one reader can no longer keep the NAS busy for days.

Age limits: a film's subtitles and details files are now held back with the film in Kib and Files, and Ask Kib no longer reads out a film the limit hides.

Remote desktop: keys typed into the machine no longer reach Kiboto, so Ctrl+Alt+L no longer locks Kiboto and typing "t" or "d" no longer opens Settings over the machine.

Auto-lock: a changed lock time is saved on the server again and follows the person to their other browsers; it no longer logs a false security warning.

Error messages: a refusal because something is busy or not set up is no longer described as a name clash that asks you to choose another name.

Photo settings: with a keyboard or a screen reader the focus now stays on the switch you changed, Tab stays inside the sheet, Escape closes it and the focus returns to the gear.

Storage: the Create pool button now shows on a machine with no pool, also when another Settings page was opened first.

Notifications: when a change can't be saved, the switches go back to what is saved, and a later save no longer sends the refused change.

Settings: opening a page from the sidebar while a search is typed now clears the search, and clearing the field no longer shows a different page than the one marked.

About: the update controls are shown to administrators only, and Search no longer lists them for family members, guests and share users.

Desktop: icons can be moved by touch (hold, then drag) and with the keyboard ("Move" in the icon's menu, then the arrow keys and Enter); the icon menu works with the keyboard.

Videos: refusals about My list and family lists are now explained in every language.

Snapshot now, the folder picker, front-screen animation and drive report uploads, the file preview and AI re-indexing now explain failures in the reader's language.

Activity: the Everyone / My activity tabs work with the arrow keys; the stacked-view button tells screen readers whether it is on.

Apps: a terminal that closed while Kiboto was locked opens again after unlocking.

Share links: people outside the household now get a page in their language, not raw data, when a link is locked after wrong passwords, gets too many requests, points to a moved file, is above an age limit or is a folder too large to download.

Kiboto OS: "Install the tested versions" is no longer offered or run while the machine is started from a copy of the system, where the install would be lost at the next start.

Apps: kiboto-docker and kiboto-fan-watchdog are part of Kiboto. They can no longer be stopped, paused, removed, edited or updated from the list of apps, and "Update all" leaves them out; stopping kiboto-docker used to cut Kiboto off from Docker.

VMs: a disk can now be made bigger while its machine runs; it always failed with a locked-file error before.

VMs: on Kiboto OS a linked clone of a machine in its own dataset or subvolume is now refused at once with a plain reason (make a full clone), and no longer leaves an empty dataset behind each time.

Apps: the copy made before an update now also keeps a database the app reaches by its name only (such as DB_HOST=db), so "Go back with data" puts the database back too.

VMs: a machine can no longer be deleted while it is being moved into its own dataset, restored, backed up or copied; deleting one then left half its files or an orphan dataset behind.

SFTP and WebDAV: many account changes in a row (several people turned off or locked one after another) now start the servers again once, instead of once a second, so people signed in over SFTP or WebDAV are not signed out several times.

Storage: when a pool can't be ejected because programs still have files open on it, the message now names those programs, for example "sleep (14428)", not only their process numbers.

Watch together and console share links: the guest pages show their words in the browser's language again instead of English.

Sign-in: a kid's sign-in hours and the reasons a new password can't be used are shown in the reader's language again, not in English.

First run: the setup wizard, the own-password dialog and two-step setup no longer show English buttons in another language on a slow connection; the offline banner on the sign-in screen is translated too.

Kiboto OS: on a network with public addresses, "Which network is home?" is now asked at the end of setup and when an administrator comes back to a kept session, instead of only at a later sign-in, so shares are not left blocked for days; setup also keeps "Keep me signed in".

The Jobs centre names app updates, virtual machine work, system disk moves and other jobs instead of showing an internal word such as app_update.

Photo settings no longer lets the Photos sidebar and buttons show through its text.

Settings search scrolls to and highlights cards that appear a moment after their page opens, such as Firewall and the syslog copy, and lists Network, Shared folders and Virtual machines once each.

The calendar shows next January's events in December, and December's in January.

A desktop icon dropped under the Getting started panel moves to the next free spot instead of hiding where it cannot be picked up.

Error messages are no longer hidden behind an open dialog's blurred backdrop.

The default-password warning no longer appears in English during first-run setup or stays after it; it shows once, in your language, only if setup was put off.

The console share page names its screen in your language for screen readers.

"Ask me later" on the home-network question at the end of setup now holds when the page is reloaded.

On a phone, Sign out and the password form in Settings > My account did nothing; they work now.

A password that is too short at an invite, at first sign-in or for a new person now says so in your language instead of "Some details are not valid".

The default-password warning now goes away in every language once the password is replaced.

Sign-in: after Switch account or Sign out, the sign-in form no longer shows the name of the person who left.

WebDAV: clients that don't ask for compressed answers no longer get gzipped ones.

App Center: logos that went missing at random (PhotoPrism and others) now show, and MiniDLNA, the AI pack and LanguageTool have logos again.

Files: download managers and players that check a file with a HEAD request first now get its size and type instead of "not found".

Fans: Kiboto no longer announces "disk fans at full speed" for a drive without a temperature reading when it can only read the fans (a container without access to the fan controls).

People: the sign-up form an invite link opens is styled again; before, it showed as plain unstyled text over the sign-in screen.

People: an invite link that is no longer valid now says so first, instead of asking for a better password.

Settings no longer opens on a status box that says only "Permission denied" for kids and guests: they start on their first page, and the desktop stops asking for fan, light and screen settings their account cannot read.

Sign-in: a person asked to choose their own password gets the dialog again after reloading the page. Before, it opened only right after signing in, and a reload left them on a desktop where everything was refused.

Files: the "/" and › buttons in the path bar are at least 24 px wide, so they are easier to tap on a phone.

Snapshots: deleting a snapshot checks its lock file by the same normalised path it then reads, so the check and the read can never disagree.

Desktop: the Start button on the dock, and Ctrl/Cmd+K, open Start while the Settings window is open; before, they did nothing until Settings was closed.

Start menu: a right-click on an item opens only that item's menu; before, the desktop menu opened beside it.

Desktop: a dock button chosen with the keyboard keeps focus when the dock redraws, so Enter opens it; before, a window opening or closing could drop focus to the page.

Kiboto OS install: Debian's daily security-fix job no longer fails while Kiboto installs (it could start in the middle of the install and find apt busy), so a new machine no longer shows a failed service or a "security fixes did not install" warning; the job runs again on its own schedule afterwards.

Pressing T or D no longer opens the Hardware page, so typing in a Remote desktop session, on a photo or on the desktop stays where it is.

A phone turned sideways keeps the phone layout with its tabs, and turning it back shows the same page; tablets and touch laptops keep the desktop.

Messages to one person (a locked share link, a download of their data, a changed sign-in, files received, a new sign-in, a full space) are written in their own language, else the household's; test alerts and the test push are translated; setup sets the household's alert language from the administrator's.

Virtual machines: the USB network adapter this NAS's own connection runs through can no longer be given to a machine (the NAS would drop off the network); the device picker marks it and the start refuses it.

VMs and apps: on Kiboto OS, VM backups and app archives now go to a storage pool, never the system disk, and a backup that does not fit says how many GB are missing before it starts. Backups written on the system disk before are moved to the pool once.

Apps: Docker cleanup no longer removes the old versions kept for "Go back" or the images Settings -> Updates goes back to; "Go back" for an app whose old version is gone now keeps the app running instead of leaving it with no container.

VMs: a clone or a backup restored as a new machine no longer takes over the original's notes: its first backup can no longer remove the original's kept folder, it starts even when the original's restore was cut off, and a full copy of a linked clone is backed up like any machine.

Storage: when the shared place that holds the drive keys does not mount at start (for example after a broken line in the system's mount table), Kiboto now leaves the keys stored there as they are and says the place is missing. Before, it could copy the system's own empty or older keys folder over it and delete the stored keys.

Video player: subtitles show one line at a time again; after a change of subtitles or a restart of a converted stream, earlier lines could stay on screen and stack up.

Video player: a film the NAS converts while it plays no longer stops and jumps back; after a hiccup or a seek it goes on from the frame you were at.

A ZFS pool taken in (as every pool is after a move from the Companion) now has its empty folder locked while it is locked or away at start, so apps no longer start fresh on the system disk under it.

When the system disk's place for stored drive keys does not mount at start, the start-up step now fails visibly, one notification is sent, the Storage page says why encrypted pools stayed locked, and no key is stored until a restart brings the place back.

A snapshot asked of one pool is no longer taken of another pool's folder with the same name, and a pool that is not mounted is refused instead of the main storage folder being snapshotted in its place.

A snapshot asked of a locked or unmounted pool is refused instead of being taken of another pool's folder with the same name, and a pool whose top ZFS dataset does not mount no longer gets a folder of snapshots or lock files on the system disk.

Taking in a ZFS pool by a name that no attached drive carries now says so in words instead of failing with a server error.

Locking an encrypted ZFS pool now makes its empty folder unwritable at once, not only at the next start, so apps can no longer write onto the system disk in its place.

Desktop: virtual machine consoles, remote desktops and windows still loading stay open after the page is refreshed, and minimised windows come back minimised.

Transfers: opened from Start or the top bar, the panel now shows your copies and moves right away, without opening File Explorer first, and pressing the Start entry again closes it.

Links I shared: no longer listed in Start or File Explorer for guests, kids and others who cannot make share links, where it only showed an error or an empty list.

Duplicate files: no longer listed in Start for guests and other read-only people, who could see the list but not move any copy to the Recycle Bin.

Start: storage administrators and backup operators no longer get Earlier versions pinned by default, as it only shows their own private folder. It stays in All apps, and pins you already changed are kept.

Previous versions: when a file has none, people who cannot open Backup are now told to ask an administrator, instead of being sent to a Backup page they cannot open.

Kiboto OS: restoring an off-site backup into a folder whose name has a space works; it failed before.

Replication to a btrfs pool deletes its old snapshots again, as many as the job keeps; before, none were deleted and they piled up.

Making a share snapshot-ready works again: on btrfs it always stopped saying the read-only hold could not be lifted, and on ZFS that the folder above the share was not a dataset.

Moving an app or the installer images off the system disk finishes again; it stopped saying the copy was not marked finished.

kiboto reset-admin at the console now really signs the administrator out everywhere; a session from before the reset kept working until Kiboto restarted.

When the homes folder has been replaced by a link, deleting a person or changing their storage limit is refused before anything changes, and says which link; before, the account could be deleted with its folder left behind.

A virtual machine whose folder can't be made is no longer left in the list without one; a link in place of the machines' folder is refused before anything is created.

The message shown when a home folder is a link, not a folder, now appears in the person's language on the sign-in and invite screens.

A linked VM copy on ZFS that fails half-way no longer leaves a stray dataset and snapshot behind.

Virtual machines: saving Settings a few seconds after the page opened no longer removes the machine's USB and PCI devices, shared folders and extra disks, and the cards keep their description and size.

Virtual machines: "Why it stopped" shows the last lines of the machine's log one per line instead of run together with commas.

Virtual machines: starting with the NAS no longer starts a machine whose USB or PCI device another running machine uses, or one that needs more memory than is really free; the activity log says why, and the other machines still start.

Drive Health: an NVMe self-test that was stopped before it finished (by a restart or a reset) no longer raises a hardware failure alert or marks a healthy drive "Replace now"; the test list shows it as stopped.

Virtual machines: a machine made with a raw disk gets a raw disk instead of one its system saw as a few hundred KiB, and a machine whose disk file is in another format than it is set to is not started; it says why.

Kiboto OS: adding a person while the private folders' place is a link is refused with the link named, instead of making an account with no private folder.

Kiboto OS: an off-site backup whose result file can't be written is stopped before it reads anything, and its settings file is not left behind.

A cloud drive that could not be mounted no longer leaves an empty folder under the cloud folders.

VMs: saving a machine's settings no longer changes its place in the start order; the order now goes from 0 to 999, like the server's.

VMs: shared folders no longer offer a VirtIO-FS choice that did nothing; they show 9p, the way the NAS really shares them.

VMs: when a machine fails to start, its card and "Why it stopped" now show the reason instead of the error log's date line.

VMs: a machine whose disk file is in another format than its settings say is now refused with a clear message in your language, not as a server error.

Drive Health: on Kiboto OS in a virtual machine, its virtio disks now open their details and self-test history instead of an "Invalid device" error.

Storage: a move from the system disk where nothing could be copied (a folder on the pool was a link) now rolls back cleanly, and the next move can start without the error "a move cut off before could not be finished".

Storage: a move from the system disk no longer deletes the old machines folder when a machine was made or changed there after it was copied; the old folder stays and the move says which file changed.

Virtual machines: while a move from the system disk runs, making, cloning, importing or restoring a machine, growing a disk, and taking, reverting or deleting a snapshot are refused with a message saying why, and scheduled snapshots wait until the move is done.

Storage: an installer image uploaded while a move from the system disk was running no longer leaves the move unfinished for good; it is copied to the pool too before the old folder is deleted, and uploads and catalog downloads wait until the move is done.

Files: a shared folder's Recycle Bin opened before its first delete, and folders a restore makes again, now belong to the folder's people, so deletes and writes over SMB keep working there.

Activity: file changes are no longer kept or shown past 90 days when few are written, and a search never matches inside a home folder kept outside the homes folder.

Photos: adding phone folders by themselves no longer puts back a folder Kib was told to forget, tries again after a failed add, and a folder taken off Kib's list starts again in both Photos and Videos.

Photos: two imports into the same folder at once (iCloud, Takeout) no longer overwrite or remove each other's photos.

Uploads: the older phone inbox now counts against the person's space and, like whole-file uploads, keeps 1 GB of the pool free; unfinished send-me-files uploads stay out of folder downloads.

People in photos now says plainly that photos in kids' private folders are left out, instead of "kids' photos".

When Files can't change the rights of some items, the message now says which and how many in your language instead of a generic error.

Folder sizes in Files no longer count uploads that are still arriving or were left unfinished.

Send-me-files links and files shared from a phone now accept files larger than 16 MiB, up to the link's own limit.

A send-me-files link can no longer be made on a folder Kiboto can't write into, and a file sent to such a folder is refused with a plain message instead of a server error.

Activity's counts by person and by address no longer include file changes older than the log keeps.

Files deleted over the network in shared folders on a storage pool now show in the Files Recycle Bin, and deleting in Files puts them in the share's own bin.

A photo import that fails no longer leaves its never-made destination on the list of folders Photos reads.

Kiboto OS: after Make permanent, passwords changed and passkeys or tokens removed before the restart are carried into the new main system too, not only those changed before the click.

Replication: when the other machine can't be reached or its identity changed, listing copies and bringing one back now say so, instead of "That copy is not on the replica".

Kiboto OS: when the root service is stopped, actions such as starting once from a kept system copy now say "the root service is not running" instead of a bare server error.

Videos: the menu on a film or show card is nearly solid, so the posters behind it no longer show through its items.

Video player: after moving along the timeline, a converted video no longer plays a second and then jumps back.

Video player: two captions on screen at once sit one above the other instead of drawn over each other.

Deleting a person whose private folder is still in use ends their file-sharing sessions and tries again; if it is still busy, the folder is set aside under a name nobody has, so a new person with the same name always starts with an empty folder.

On btrfs pools, quotas are turned on only once a folder gets a size limit, as the lighter simple quotas where the system supports them; a new private folder without a limit no longer slows the whole pool.

Apps moved off the system disk always go to the apps' pool, so their backups and the copies kept before updates cover them; the move card says so.

Force eject of a busy pool now works: Kiboto lists the programs holding files on it, and after you agree stops Kiboto's own services cleanly and closes the others (ended after 10 seconds) before ejecting; the system and Kiboto itself are never stopped.

SFTP accounts can upload into their own folder again, and an upload the folder refuses over SFTP or WebDAV now ends in an error instead of looking finished.

On Kiboto OS an administrator sees the pool that holds people's private folders again over SFTP and WebDAV, with its shared folders and without other people's private folders.

WebDAV from home keeps working while an account is locked by wrong passwords from outside, and no longer extends that lock to home.

A mapped drive that keeps reconnecting while its account is switched off (for example outside sign-in hours) no longer counts as wrong passwords and can't lock the account or block the computer.

Security: after turning on two-step sign-in or adding a first passkey, a mapped drive that keeps trying the old password no longer locks the person out or blocks their computer's address for everyone; those tries still show in the sign-in history.

"Last sign-in" after signing in shows the newest sign-in even if the clock was set back since.

Activity's search no longer shows file rows from a home folder kept outside the homes root.

A photo import that brought no photo home no longer adds its folder to Photos.

People: deleting someone whose computer was still connected to a shared folder now removes their account on the machine too, instead of reporting it as left unfinished.

Storage: a ZFS pool taken in from another system no longer leaves empty folders on the system disk, and erasing it removes its folder.

Check the signature no longer says "Signature does not match" for a signed image that also carries a large attestation: parts too large to read are skipped, and a signature that could not be read is said as such.

Starting an app from the Apps list now says why Docker refused (a port in use and by which app, or a missing folder) and offers Change the port or Make the folder, as the details window does.

Starting a virtual machine right after Force off no longer fails with a server error: Kiboto waits for the last run to finish stopping, and says so in plain words if it takes too long.

The install dialog names the image a passed signature check was for, instead of showing empty brackets.

When an app cannot start because its port is taken, Kiboto names the app that holds it even if that app started only moments before.

Drive Health on a Kiboto OS machine in a VM shows the history, timeline and copy-to-spare state of its virtio disks, and names them "Virtio block device" instead of a vendor number.

Making a folder inside a locked or read-only folder now says so in plain words instead of reporting a server error.

Earlier versions and the private folder's days show when each snapshot was taken, newest first.

Earlier versions: a folder holding group-sharing folders comes back whole; a file Kiboto can't read is named instead of an error.

A test of restoring set-group-id folders no longer fails when the suite runs as root.

Updates: going back to an earlier kept version no longer fails with "the earlier data could not be put back" when it was the oldest kept data snapshot; that snapshot is now kept while the way back runs.

Opening a folder on a sleeping disk no longer wakes the disk while checking whether it is asleep.

Saying no to waking a sleeping disk in File Explorer now really leaves it asleep.

Opening File Explorer no longer wakes a sleeping disk that holds one of your favorite folders.

Folder sizes in File Explorer no longer wake a sleeping disk to say that it is asleep.

File Explorer's "disk is asleep" and "couldn't be opened" messages are a warning banner across the file area, readable on a phone too.

Duplicate files left the Start menu: its search, old pins, Storage's Find duplicates and Kib open File Explorer's Free up space, which covers every folder you may open instead of only Kib's indexed ones.

An app whose folder on the storage is gone is no longer started on a new empty folder: Start says the folder is missing and offers to make it, and the app's details say why it did not start.

On phones the Jobs panel opens as a sheet from the bottom, as tall as its list, instead of a full page.

When an app could not be started and Kiboto offers the fix (change the port, make the folder), the message is shown as an error.

Turning a virtual machine off with Force off no longer leaves it listed among the system's failed services.

Drive Health on a virtual machine's disks: the model reads "Virtual disk", no self-test is offered on a disk that has none, and the line about the oldest drive only shows with a number of years.

Photo settings opens as a solid panel inside the Photos window instead of a see-through sheet over all of it.

A storage pool made after Kiboto started no longer shows as Not found with a critical alert while it is mounted and in use.

Drive Health no longer shows a self-test list or an automatic-test schedule for a virtual machine's disk, which cannot run self-tests.

Drive Health shows a virtual disk's own serial number and says it is a virtual disk instead of USB flash media.

Performance → Apps by use shows each app's share of the whole processor (Docker counts per core), so the bars and the busy sentence match the processor figure; an app's row adds about how many cores it uses.

Performance → Over time: the row of last values wraps instead of scrolling sideways, and says "Last reading at" its time.

Search finds Performance's History tab by its name (it said "Event Log"), and a reload with History open no longer flashes the System page first.

Performance's history chart uses the light theme's colours (its legend was white on a light page) and follows a switch between light and dark; on a phone, app and job names wrap instead of being cut off.

Automatic drive self-tests no longer start when Kiboto cannot tell whether a drive is asleep: the drive is skipped and the reason is noted, so a sleeping drive is never woken for a test.

A drive running a self-test is asked how far it is once every 10 seconds instead of twice.

A drive whose maker rates it for a lower temperature than usual now counts as too hot at that rating on the Overview and in its basic health, as it already did in Drive Health, the alerts and the fan control.

On a phone, the tab strip of Settings' General pages stays in view while the page scrolls.

Activity names a changed picture, a removed kid's picture and a changed name or e-mail address in words.

Photos: people you hide in Photo settings now really leave your People; "Show hidden people" shows them again, each with a Show again button.

An error message with a fix button (such as Make the folder) has a red heading like other errors, and on a phone its text uses the full width with the button underneath.

Storage no longer says a pool was imported when taking it in by its label failed; it shows why the pool could not be mounted.

A photo you delete or move to the Recycle Bin leaves Photos, look-alikes and Kib's search at once, instead of showing until its folder is read again.

Snapshot now works in the same minute as a scheduled snapshot (it failed with a read-only error); the second one gets the seconds in its name.

A btrfs, ext4 or XFS pool taken in by its label now records its drives by their lasting id instead of names like /dev/sdb that can change at a restart; pools taken in earlier are updated once at start.

The feature list on kiboto.net and GitHub says what each edition can really do: about 30 entries marked Being checked or Partly are Yes, with a note saying where each was tried, and the ones that stay say why.

The feature list no longer says Companion on plain Linux shows open SMB sessions, or that a machine's desktop file and remote desktop work in the standard Companion setup.

The app image weakness scan could not start its scanner on Kiboto OS or download its database; Kiboto now lets exactly its own locked-down scanner through.

Kiboto OS install image: "Install Kiboto with an encrypted system disk" now always encrypts the system disk; before, pressing Enter at Debian's partitioning menu chose its unencrypted default.

Kiboto OS install image: answering No at "Write the changes to disks?" now goes back to the overview of the disk (to undo or choose another disk) instead of asking the same question again.

Kiboto OS install image: the encrypted entry's key in the start menu is L; E opened GRUB's entry editor instead.

Kiboto OS: when the first setup stops, the reason on the screen is no longer cut off in the middle of a word.

Virtual machines: a machine with the desktop app (SPICE) turned on starts again; before, every start failed.

Calendar: a repeating event from a subscribed calendar (Google, school, holidays) now shows on every day it repeats, not only the first.

Calendar: events from a subscribed calendar in another time zone now show at the right local time.

Calendar: the exported .ics file keeps titles and notes with commas, semicolons or line breaks intact, and carries the time zone, so other calendar apps import it correctly.

Virtual machines: on ZFS, a machines' folder that already existed as a plain folder no longer keeps machines from datasets of their own and from scheduled backups: an empty one becomes a dataset by itself, and one with machines in it is moved into a dataset on a confirmed press in a machine's Backups tab, its old folder kept.

Kiboto OS: after settings are restored from the copy on the pools, the restore, each person's next sign-in and the Shared folders page say that shared folders from other computers work again once that person signs in on the web (or, with two-step sign-in, makes a new shared folders password).

The "Can't reach Kiboto" banner and the sign-in screen's single sign-on and passkey buttons are styled from the first page load, not only after App Center was opened.

An install's progress stays visible on its card and page after its window was closed, and the install window shows the app's name instead of its id in capitals.

Family members and auditors are no longer shown App Center buttons the server refuses; accounts that may only look at apps see no install or update buttons.

Kiboto OS install image: starting an entry with its key no longer shows "null src bitmap" over the menu (the highlight bar now has every piece GRUB reads, on the install menu and on the installed machine's boot menu), and the menu's footer names the entries' keys.

Files: an administrator set up with the machine gets their own folder the first time they open My files, instead of a message that it is not there and a greyed-out New folder.

Phone: the All apps search says it searches apps, which is what it does.

#### New

Video settings: a Playback and subtitles section for each person (subtitle size, background and position, the quality the NAS converts to, keeping surround sound), the same choices as the player's menus, kept with the person's account.

Photos: settings of your own and for the household on the server, a Folders view of only the folders Photos reads, and a Photos / Videos / both choice for each of Kib's folders.

Kib reads HEIF and AVIF photos; RAW beyond DNG and JPEG XL when an administrator turns them on.

Album links: a new link ends after 30 days unless its maker picks 7 days or never.

Photos: a gear opens Photo settings, with For me (how Photos opens and sorts, People, memories, the map, phone uploads, album links) and, for administrators, Household (folders, kinds of photo, Immich, new folders, Scan now).

Settings → My account and Kib's folder list lead to Photo settings.

Photos: a Timeline | Folders switch. Folders shows the folders Photos reads as a tree with breadcrumbs, says when Kib is still reading a folder, and shows a sleeping drive's small copies without waking it. The choice is kept for each person.

"This wasn't me" in My activity lists your passkeys, access tokens and shared folders password, each with a link to remove or change it; failed sign-ins now show there too.

On Kiboto OS, virtual machines, installer images and apps put on the system disk before there was a pool can be moved to a pool from the pool list: each machine gets its own subvolume or dataset, each file keeps its rights and is compared before the old copy is deleted, an app's own Compose file follows its folder, and a move cut off by a restart is finished or rolled back at the next start.

Kiboto OS: when the drive key stored on the machine does not open its pool at a start, the start says so plainly, and Kiboto adds it to the activity log and sends a notification: that pool opens with its recovery key.

Kiboto OS: the list of copies of the system says private folders are not part of a copy, and "Make permanent" names the private folders that move into it.

Kiboto OS: a copy of the system that still holds people's private folders offers "Bring these private folders back": they move into the running system without rolling it back, only into an empty place.

Start menu and the phone's All apps: Docker apps the household installed carry a small "Docker app" chip after their name, so they are told apart from Kiboto's own apps.

Virtual machines: "Clone, linked copy" now works on Kiboto OS for machines in a dataset or subvolume of their own. The storage makes the copy (a ZFS clone or a btrfs snapshot), it is ready at once, and on ZFS the original can't be deleted while a linked copy uses it.

Apps: an app Docker refused to start says why: a port already used (and by which app) or a folder that is not there, with the fix beside it.

Apps: Connect writes the address and API key into Prowlarr (Sonarr, Radarr, Lidarr, Readarr) and SABnzbd into their download clients, after showing exactly what goes where; a partner that is not installed gets Install in the app's menu.

Video player: night mode in the sound menu makes loud scenes quieter and voices clearer. It is kept with your account, and works both on videos the NAS converts and on files your browser plays as they are, without converting them.

Videos: "Save for offline" on a film's page makes a smaller 720p copy on the NAS in the background, which you then download to your phone. It is off until an administrator gives these copies room in Video settings; copies never wake a sleeping drive, and they go when the film changes or is deleted.

Links I shared moved out of the Start menu into File Explorer, where its side panel lists your links under Shared by me; Start's search still finds it by its old name and opens it there, and old pins and desktop shortcuts of it open it there too.

The Jobs panel (the ⇅ button in the top bar) now shows your copies, moves, uploads and deletes in one list with every other background job, with pause, resume, cancel and undo, under two tabs, Now and Finished; administrators also choose between their own jobs and everyone's.

A folder's earlier versions can be restored too, as a whole copy beside it or, for administrators and in your own private folder, in its place; a restore counts against your storage limit and leaves the pool's last gigabyte free.

Start menu: pick Regular or Compact under Settings → Appearance → Dock; the choice follows your account.

File Explorer's Free up space finds files kept more than once, of every kind and in every folder you may open, when you ask; keep one copy of each set and move the others to the Recycle Bin.

Photos has a Photos that look the same view: keep one photo of each look-alike set and move the others to the Recycle Bin.

Drive Health's self-test list opens the full report of each test Kiboto ran, and the printed or PDF health report includes those reports.

Drive Health's "Compare all drives" table has a 30-day trend column that says whether each drive got better, stayed the same or got worse.

A drive alert that says to replace a drive has a button that opens Drive Health on that drive with its replacement guide.

The replacement guide's last step notices the new drive once it is in and shows its model, serial number, size and Drive Health verdict, read once and never from a sleeping drive.

Each person can have a picture: an upload, one of their own photos in Kiboto or a ready-made drawing, kept small on the system disk without the camera's location data (API first; My account follows).

People change their own display name, and adults their e-mail address with their current password; kids change their name only, guests nothing (API first; My account follows).

A person's picture shows wherever their initial showed: the top bar, the user menu, Start, People and their own lock screen; without one, their initial in the colour they picked.

My account opens with a profile card; Edit profile changes the display name, the e-mail address (adults, with the current password), the picture (an upload or a photo cut to a circle, a ready-made picture, or none) and the colour of the initial.

A person's page in People shows their picture, and an administrator can remove a kid's picture there.

Apps: deleting several apps at once can also delete their unnamed storage, with the same tick (off by default) as deleting one app; the question says how many apps lose it.

Calendar reminders now really notify you: choose "Remind me" on a note, task or event and it reaches your phones and browsers (and your own alert e-mail or ntfy, if you set one), opening Calendar on that day. A reminder missed while Kiboto was off is sent late or shown as missed.

Photos has a new sidebar: the Library (the timeline) on top and, under Collections, Memories, People, Places, Things, the Map, Albums, Shared albums, Look-alikes, Folders and Favourites, each with a count where Photos has one and shown only when you can use it. On a phone three tabs at the bottom take its place: Library, Collections and Search.

A row of Memories over Photos' Library: On this day in earlier years and your recent trips, with covers from Kib's small copies so no drive wakes. Turn it off with Show Memories in the view options.

Select photos in Photos (the Select button, a circle on a photo or a day, Shift for a range, a long press on a phone) to add them to a shared album, mark them as favourites, make a share link, download them or move them to the Recycle Bin.

Photos says what Kib is doing: how many files it has read so far, or how many folders wait for their drive to wake. An empty library says who adds folders.

Videos: Films and TV shows have a toolbar with sort (including age rating), a Filter menu for genres and decades, how many are shown and Compact tiles, kept for each person. Home videos come by month like photos, each called by the day it was taken.

Every app in App Center's catalog has its own page: what it does, what it can reach on this machine in plain sentences, where it comes from, its version, and the Docker details folded under "For experts".

Adults who may not install apps can ask for one in My apps, with a note. Administrators and app managers are told, see the requests at the top of App Center's Installed tab and on the app's page, and approve or decline; the person who asked is told either way. Kids and guests cannot ask.

App Center has its own Settings page: your own choices (Docker details, list or cards, kept with your account) above the household's default for new versions, the time of the daily check, registry sign-ins, the 7-day way back, the apps' data folder and, for administrators, who can open each app.

An app's name in App Center opens its own Settings: Update automatically, who can open it, Git, start order, pin, folder, notes and its configuration.

Files opens at a Home page with pinned folders, recent files, folders shared with you and your storage places with their free space; it never wakes a sleeping drive.

Files' search has Person and Label filters, and "Inside files" replaces the Names menu in the search box.

Files says when a folder is still opening, and an empty folder offers Upload and New folder where you may add files.

Settings › You holds your own things: My account, Appearance, Language and time, and My notifications. Children and guests see only You.

Settings opens on an Overview with your account, four tiles of what needs a look (updates, drive health, last backup, alerts), every group with a line about it, and the settings people changed lately.

Search in Settings and in the Start menu finds the cards drawn by code (pool scrub, the light bar, invitations, Kids' rules, Backup cards, Kib's folders), the settings of apps such as App Center, Photos, Videos and Drive Health (opened in the app) and the old names of pages, each with the way to it.

Virtual machines: a settings page in the app (the gear) where an administrator turns Remote desktop and console share links on or off, stops live links and checks hardware virtualization again.

Settings › Apps lists every app that has its own settings, with a short status and a button that opens them. Home Assistant is set up there too.

Kib's settings › Household › More settings: where Kib runs, when it frees memory, the language of photo descriptions, the chat and search servers, and other settings that had no place on screen before.

The UPS page shows the card for sharing the UPS with your other computers (NUT server), and Notifications has a switch for Unraid's own notifications on Unraid.

#### Changed

Activity's Right now shows with Advanced off too; only the load, each device's figures and the chart's zoom stay behind Advanced.

Before sign-in, a browser in German, Chinese, French or Spanish loads only the sign-in screen's words of its language; the rest follows after sign-in, so the first load stays within the size budget English has.

Two-way sync names the two copies of a file changed on both sides name.path1 and name.path2 (was name..path1 and name..path2).

Start's compact view (one A to Z list without Pinned, groups or Recent) now goes to guests, children and everyone with an administrator role (including storage, app and backup operators), whatever the number of apps; adults and Auditors keep Pinned and groups, even with only a few apps.

File Explorer's Transfers button now opens the Jobs panel on your own copies and uploads, and a copy that takes a while makes the ⇅ button in the top bar pulse instead of opening a Transfers window by itself.

Transfers left the Start menu: your copies and uploads are in the Jobs panel (the ⇅ button in the top bar). Start's search still finds Transfers by name and opens the panel, and old pins and desktop shortcuts of it open it there too.

On a phone the Jobs panel opens as a sheet from the bottom of the screen, as tall as its list, instead of taking the whole screen; Back closes it.

Previous versions in File Explorer's right-click menu is now Earlier versions, and it is there for folders too; its panel shows Restore a copy and Replace current only where you may use them, and says why one is missing.

Earlier versions left the Start menu: right-click a file or folder in File Explorer and choose Earlier versions. Start's search still finds it by name (or by previous versions or snapshot) and opens File Explorer at your private folder with its earlier versions; old pins and desktop shortcuts of it open it there too.

On a phone an item's ··· menu in File Explorer has Earlier versions, and the versions panel and your private folder's list of earlier versions open as sheets from the bottom with buttons big enough to tap; Back closes them.

Start menu: administrators start with Pinned and groups again; only guests and children start compact.

Settings → Performance opens on Right now, its first tab; History is the second tab, and links to History still open it.

Apps by use names App Center apps by their App Center name, shows the image beside a container that only has Docker's made-up name, and opens an app's details from its row.

Performance → Right now: the load says how many cores share it and is coloured by the load per core; new tiles show the network now and the hottest temperature (processor or drive, and which), and Kib's graphics processor or NPU when it has one.

Performance → Over time opens on Processor and memory, with the processor's temperature on its own °C axis; the "All" chart, which mixed °C and % on one axis, is gone (its lines are in Processor and memory and in Drives).

Performance → Right now reads top to bottom: what the server is doing, then the jobs running, then the apps by use, then the chart.

The browser tests' setup keeps its downloaded system packages fresh and gives up on a stalled package mirror after 10 seconds, so one slow mirror no longer holds a CI run for 18 minutes.

Performance's Load tile, which now says how many cores share the load, shows for everyone instead of only with Advanced on.

The readings above Performance's Over time chart show only the group the chart is on, instead of every reading at once.

Performance no longer repeats "Right now" as a section title under its own tab.

Performance's Over time chart opens on the group each person chose last, on any device.

The website's edition list shows each feature as one short line with what each edition can do; a feature's details open when its name is clicked or tapped.

The front screen shows each drive with the same words and score as Drive Health (Healthy, Keep an eye on it, Replace soon, Replace now) instead of FAIL, WARN or OK.

A guest account can no longer change the colour of its initial.

My account is one page in four groups (Profile, Sign-in and security, My activity and data, Connected services) with an index that stays in view; the password is a row whose form opens in place, and Sign out is in the profile card.

Photos: Folders remembers the folder you were in and opens there again, on any device; a folder that is gone or no longer yours opens the top instead.

Calendar is now an app in its own window, opened from Start, the dock, the desktop calendar widget and the phone's Calendar tile, with a month and a week view, the day's items and editor side by side, and outside calendars behind a gear. It is no longer a page in Settings; old links open the app.

Photos: the Timeline keeps each photo's shape in even rows (or square tiles, a switch in its view options kept for each person), with short day headings, the month at the top while scrolling and a Years · Months · Days zoom (buttons, Ctrl or Cmd with the wheel, a pinch, + and -). A date scrubber on the right edge (a grab tab on a phone) jumps to any month, also from the keyboard. Months load as you scroll instead of behind Show more, and the arrow keys move between photos.

Videos: Home opens with a banner for the video you were watching (Resume and Show details) and a line about the library (folders, videos, sleeping drives, what is being read). Up next shows one card per show, new episodes come grouped by show, and every tile has its title and a line such as the minutes left. Rows scroll sideways on their own and work with the arrow keys, and Remove from Up next can be undone.

Videos: a film's or episode's page shows its backdrop behind the title, one line of facts (year, length, age rating, genres) and one main button (Resume or Play) with at most two more; everything else (Mark watched, family lists, Show in File Explorer, Download, subtitles online, the offline copy) is in the ⋯ menu, and the file's details are in a section you open.

Videos: a show's page has its backdrop behind the header and episode rows with each episode's own picture, length, progress and a watched tick. Turn on Hide spoilers (in Video settings or above the episodes) to blur the pictures and hide the plots of episodes you have not watched yet.

Photos' small pictures in Kib's index are now 512 px and upright, so the Timeline's rows are sharp and reach their full height; portraits taken with the phone turned no longer lie on their side or show the wrong shape. Photos read before this get theirs made again in the background, a few at a time while the NAS is idle and only from drives that are already awake; Photo settings shows how many are left.

Virtual machines: Restart now restarts the system inside cleanly; Force restart (the reset button) is offered if it does not come back within two minutes.

Virtual machines: names may contain spaces, and new machines use the private network unless they need the home network (Home Assistant OS).

Virtual machines: each machine has its own page (overview with live graphs, snapshots, backups, devices and settings); the list shows one main button per machine and a short menu.

Virtual machines: one way to make a machine, also from the ISO library's Boot, with Small, Medium and Large sizes and More options for firmware, the security chip, screen, disk type, a driver disc and extra memory.

Start: an app hidden because Show advanced tools is off (such as Virtual machines) is still found by search, which says how to turn it on.

App Center has three tabs, Discover, Installed and Settings, each with its own address, so a link or the Back button lands on the right one.

Discover shows the search on top, the categories in a list at the side and a row of apps per category; choosing a category or typing keeps your place, and each card has one button (Install, Open or Update).

Catalog cards carry no badges any more: one line says Kiboto checked its apps, and only community apps are marked "Not checked".

Drive health opens on a home page: one sentence about every drive, the bays as they sit in the box with each drive's verdict word, the temperature now and what changed lately. Drives are named by their bay instead of sdb or nvme0n1.

Drive health: "Replace soon" is a filled amber pill, "Keep an eye on it" an amber outline and red is kept for failing or too hot; a sleeping drive with a known problem keeps its problem, with a moon and the time of its last reading.

Drive health: the title bar has labelled "Check awake drives" and "Save a report" buttons with the time of the last check, errors offer Try again, and the window follows the see-through chosen in Appearance.

Drive health: a drive's page reads as a short story: its bay and verdict, the signs that matter in plain words with last week's value, the temperature with stretches it was asleep marked "not read", its checks, and the technical details folded.

Drive health: a quick or full check on a sleeping drive says in place that it wakes the drive before anything happens, and a sleeping drive's details are no longer shown in English placeholders.

Drive health: "Replace this drive" appears only for a drive that should be replaced and walks through seven steps, including checking the pool's other drives; "Check a new drive" appears only for a drive not in use yet.

Drive health shows buttons only to people allowed to use them, and a drive's activity now and an NVMe drive's wear moved from Settings › Storage › Disks into its technical details.

Drive health has its own Settings for the whole household: never waking a sleeping drive (always on), the automatic checks, Home or Careful, copying to a spare, drive alerts, the monthly report and the temperature limits per kind of drive.

Settings › Notifications: drive alerts, the monthly drive report and the drive warning level moved to Drive health's Settings, with a button that opens them; a drive's page no longer repeats these household settings.

Virtual machines: the ISO library also lists exports and other disk images so they can be deleted, and a machine without a disc says it starts from its disk.

Files: the window follows Appearance's see-through like every other window, and its folder icons, rename box and AI search button take the theme's colours in light themes too.

File Explorer is now called Files everywhere it is shown, in all five languages; searching for "File Explorer" still finds it.

Files' side panel is grouped into Home, Pinned, Views and Storage, with the Recycle Bin last, and the path at the top names the place, such as "My files".

The folder Files last showed and its open tabs now follow you to every browser you sign in to.

Files' search shows where it looks (this folder or everywhere); searching everywhere uses the index only, so no drive wakes.

Settings' sidebar is in twelve groups (You, People, Storage, Shared folders, Backup, Apps, Network, Away from home, Security, Notifications, Hardware & power, System); each page has its own address and Back returns to the page before.

Settings has no Show advanced tools switch any more: every page, desktop icon, command and Start entry shows for whoever may open it, and only the person's rights decide.

Settings: Virtual machines now links to the app's own settings instead of repeating its list.

Virtual machines: a machine's settings are in sections with a side nav, Network near the top, and say it plainly first with the technical term second.

Virtual machines: the screen's toolbar keeps Keyboard shortcuts, Paste text, Power and Full screen in sight and the rest under a More button; it wraps on phones.

Files: a click selects and a double click opens; while something is selected a selection bar with the main actions takes the toolbar's place, the right-click menu, the selection bar's ⋯ and the phone's sheet show the same short list with More for rare actions, and a status bar under the list counts the items and what is selected.

Files: one details panel took the place of the Inspector, the Preview pane and Properties: a preview, the facts, who can open it (Read & write, Read only or No access per person), its links and earlier versions; the Linux permissions are under "For experts" for administrators only.

Files: the transfers running now are in the status bar with Pause and Cancel; a drag moves within one place and copies to another (Shift moves, Alt copies, the folder says which); copies, moves and uploads ask the same question when a name is taken, with Existing and New side by side and "Do the same for the other N".

Files: Delete moves to the Recycle Bin at once with Undo; each item in the bin says how many days it has left; Empty all leaves bins on sleeping drives as they are and says so; the Recycle Bin opens in Files and is no longer an app of its own in Start; every kind of file has its own icon, dates read as Today or 3 Dec, the icon view has a size slider, and folders have no ".." row.

Settings › Storage has three pages, Drives and pools, Drive care and Cloud drives. Drive care holds drive sleep, the monthly pool check, moving old files to slower drives and the recovery key.

Settings › System has pages of its own on Kiboto OS: Date and time, Start from before an update, Services, Diagnostics, and Restart or shut down. SSH is on Security, Wake-on-LAN and the virtual machine bridge are on Network, and the system disk is on About.

Redfish and SNMP are under Network › Monitoring tools; Security's Connections page is called Keys and company sign-in. Old links still open the right page.

Kib's settings are behind the gear in Kib's window: For me shows what you can do with Kib, Household holds Kib's settings for everyone.

The virtual machine host details (processor threads, faster networking, network bridges) are in the Virtual Machines app's settings; Settings no longer has a page for them.

The NAS's time zone is set under Settings › System › Date and time. Changing your own clock no longer changes the server's.

The household wallpaper and the Start pins for each role are under Settings › People › Everyone's desktop, apart from your own look in Appearance.

Your own TMDb and OpenSubtitles keys are in the Videos app's settings, under For you.

Wake-on-LAN is set only on its card on the Network page; the port dialog shows its state and opens the card. Saving a port no longer turns Wake-on-LAN off.

Tailscale's options (reach things at home, use your home internet) are in Away from home, under Tailscale's details.

Household rules show the two-step rule and the Kib rules for kids with a button to where each is changed, instead of a second copy.

Activity: how long sign-ins and changes are kept (90 days, 1 year, 2 years or until deleted) and how long file changes and system events are kept (30, 90 or 180 days) can now be chosen.

Activity: changes that had no description of their own now read as a plain sentence instead of the part of Kiboto they touched.

Activity: you can choose to get an e-mail too when your account signs in on a new device.

Activity: My activity and Household are now lists grouped by day, with a plain sentence and an icon per entry, repeats merged, When and Type filters you can see and clear, and "Show older".

My activity: a "Needs a look" box for a sign-in from a new device or repeated wrong passwords, the devices signed in now with Sign out, and who else can see your activity.

Activity: kids get a plain list without devices or places, with a summary of their week on top.

Activity: Household shows the week in numbers, people as faces to filter by, and saves exactly what is shown as CSV or JSON; system events show only when you choose them.

Activity has its own Settings: when it opens, how times show, what is recorded, recording per shared folder, who sees it, how long it is kept, alerts and the syslog copy.

Activity now lives only in its own app: Settings → Security, My account and History lead there instead of showing a copy.

Files: Share opens one sheet with the people at home who can open the item and a link for anyone else (who can use it, what they can do, when it stops, a password, more options folded); a new link stops after 7 days unless chosen otherwise, and administrators set the household's link rules and the one Recycle Bin rule (30 days, at most 10 % of a drive) for every drive.

Files: the links page shows each link as Valid, Expired or Broken (and why it is broken), with a filter by them and Stop on every link; a link to a sleeping drive is not checked.

Files: a gear in the toolbar opens Files' own Settings: for me (start page, one or double click, reopen tabs, view, hidden files, pictures of files, ask before the bin, one answer for taken names) above the household's bin rule, link rules, text search and upload limits for administrators; pictures of files never wake a sleeping drive.

Files on a phone: Home's Pinned folders scroll sideways in one row with an arrow at the edge, Recent says what was done with each file and when, and selecting shows a two-line bar at the bottom with 44 px buttons labelled under their icons.

The Front screen app is in Start only on machines with a front display Kiboto can drive. Elsewhere search still finds it and says there is none.

Settings cards that could not load stay on the page and offer Try again; a card your account may not use says so calmly instead of disappearing.

Turning off the check for known weaknesses in app images asks first.

Settings pages show a line under their name with how that part stands, and pages whose switches save at once say so.

On a phone, Back from a Settings page opened from the list of all settings returns to the list. The Settings tab has an All settings tile.

Settings › Apps › Files opens Files' own Settings.

#### Fixed

After a whole-box restore onto a fresh Kiboto OS install, virtual machines start again: the root service now takes the restored places of the homes, apps and machines folders (only folders on a pool that is mounted), right after the restore and at each start. A machine whose folder cannot be found gets a start error that says so instead of "process exited immediately".

After a whole-box restore, people with a second sign-in step can sign in at once: Kiboto and its root service now use the restored install's secret key right after the restore, not only after another restart. Backup passwords kept with the restored settings open again at the same time.

A shared link with a download limit counts one download per visit, not one per piece a video player asks for, so playing a shared video no longer uses up the link.

A single file over 20 GB can be uploaded in File Explorer; the 20 GB limit applies to unfinished uploads side by side.

Using a saved theme file and the eight Appearance resets ask first and say what changes.

Links to #/activity open the Activity app instead of Performance.

Activity says how long entries are really kept, following the security log's retention setting, and My activity names every role that can read it, Storage admins included.

Photos: closing the window right after scrolling the timeline no longer leaves an error behind.

Virtual machines: the list says when it cannot be read and offers Try again, and accounts that may only look no longer see buttons that are refused.

Virtual machines: machine names may contain spaces in every form, and the ISO library names this NAS's real installer folder instead of a fixed Unraid path.

Virtual machines: on phones a shutting-down machine's Turn off now button is no longer hidden.

After a whole-box restore on Kiboto OS, the restored administrators can do root work again (setting SSH keys, allowing an app full control) with their own password and code: the root service takes them from the restored settings. It does so only when an administrator it already knows allowed the restore, so bringing back settings from an uploaded backup or an off-site backup now asks for your own password on Kiboto OS.

On Kiboto OS, settings copies to the pools and off-site no longer fail for good on a fresh install with "Permission denied": the root service could leave the ransomware guard's settings file as its own, which Kiboto could not read. The file is given back at the next start, and a settings copy that cannot read a file now says which one.

On Kiboto OS, a settings restore on a fresh install no longer stops half way at the next start with "Permission denied": it now goes in whole or not at all, and one that could not be applied says why on the Backup card and in the activity log, and is tried again at the next start.

On Kiboto OS, adding SSH keys for the SSH admin account no longer fails with "is a person's" on a new machine.

On Kiboto OS, settings from an off-site backup can be brought back on a new machine: they carry the data key of the machine they come from, and Kiboto asks for that machine's recovery key.

Restoring settings found on the drives with a wrong password no longer leaves a copy of today's settings behind, and a second try at once no longer fails.

On Kiboto OS, settings from an off-site backup now come back on a new machine: the restore no longer stops with "file is not a database", and Kiboto no longer fails to start afterwards because of the old search index, which is now built again.

A settings restore that could not be applied is now shown in the activity log after the restart.

Settings backups no longer contain the machine's own logs, so a restore no longer replaces the root service's audit log with another machine's.

Starting a second settings restore while one is under way or waiting for a restart is now refused with a message, instead of mixing the two.

Settings backups no longer contain a set-aside search index or the marks a restore leaves for the next start, so restoring one on another machine no longer drops its search index.

Virtual machines: a machine with a SATA disk and a driver disc (Windows 11 setup) starts again.

Virtual machines: copies and imports accept names with spaces, and a refused value is said in one plain sentence.

Virtual machines: accounts that may only look no longer see Restore, Delete, Download or host buttons they would be refused.

Drive health no longer offers the new-drive check to people who may only look; the check itself and its results stay visible to them.

Drive health shows every size in decimal units, matching the drive's own capacity.

Drive health on a phone: the refresh and report buttons sit in a bar under the title instead of overhanging it, and the window's tiny close button is gone (Back closes it).

Virtual machines: Force restart no longer starts a stopped machine past the memory check; it is offered and accepted only for a running machine.

Virtual machines: the copy and restore dialogs say the name rule in words, and the ISO library deletes exports and cloud images as disk images, with their empty exports folder.

Virtual machines: opening the screen of a machine that had stopped no longer starts it past the memory check; Start does that.

Virtual machines: the screen no longer shows a made-up resolution, display adapter and frame rate.

Virtual machines: a Remote desktop window restored after a reload has its styles.

Virtual machines: dialogs take their colours from the theme, so they read well in light themes.

Virtual machines: opening the screen of a machine that is not running says so instead of retrying a broken connection.

Virtual machines: deleting a machine whose last run failed no longer leaves a failed system unit behind.

Virtual machines: buttons and status badges in the machine dialogs read well in light themes.

Virtual machines: on phones the screen's More panel no longer runs off the left edge.

Virtual machines: the screen's Keyboard shortcuts menu closes on Escape.

The account card on Settings' Overview shows your picture, name and role with proper buttons, instead of an empty box with grey buttons.

The virtual machine host page spells virtualization the US way and explains plainly what it shows.

The auto-lock time you choose on the lock screen is now saved for everyone, not only administrators, and follows you to your other browsers.

My activity: "Sign out that device" signs out only the sign-in it is about, not every other device of the same kind.

Activity names the device that was signed out ("Sam signed out Safari on iPhone").

Activity for Storage admins: the week shows only files changed, the who-sees line reads correctly, and a file's place is named as Files names it.

Activity says how long entries are kept in the same words in My activity and Household.

Activity on phones: every choice and switch is easy to tap, one Back button, and the tab bar no longer lights Home while Activity is open.

Files: selecting an item no longer moves the rows down (the selection bar now lies over the toolbar), so a double-click opens the row under the pointer; the item count leaves out the ".." row, and sidebar views no longer say "Copy here" when nothing can be dropped there.

Files: a folder that can't be opened keeps saying so (it could show "This folder is empty" with Upload), with its own name in the path and title; the Recycle Bin says where items were in place names, and a search of everywhere that finds nothing says only indexed files are searched, with Search this folder and a way to the index setting.

Files: a copy or move that finished with failed items stays in the tray as "Finished: N items failed" with Details and Hide, each reason in plain words without system paths, and a cancelled copy says how many files were already copied and where.

Files: on a phone, rows and buttons are 44 px for a finger, the toolbar keeps one row (More offers Forward, Refresh and Files settings), View has its own icon, the + button hides while selecting, and Details fits between the top bar and the tabs.

Viewers and storage admins no longer get switches they cannot use on Power and Drive care: the night and heat switch-off and drive sleep are shown switched off.

Diagnostics for support in System › About is shown to administrators only, who are the only ones it works for.

In a narrow window, the strip of Settings page names shows an arrow when more names are hidden to the side.

#### Changes

App Center's Installed tab says how many apps run and stop in one line, has one main button (Check for updates, or Update all) and a ⋯ menu; Clean up and the Docker networks show only with the Docker details. Each app is one Tab stop, with the arrow keys inside.

Files: the sidebar no longer has a Continue watching group; it is in Videos. Thumbnails still show how far into a video you got.

#### Removed

Virtual machines: the Manage snapshots button inside a machine's settings, which opened a second dialog; snapshots are on the machine's page.

The Front screen icon on the desktop. The app opens from Start or search; a desktop layout that had the icon drops it.

## v2.1.3 (2026-12-05)
### 🔒 A Start menu for everyone, Photos and Videos apps, and one record of who did what

Every person now gets a Start menu: one place for Kiboto's apps, the household's apps and their
virtual machines, with the one search on Ctrl+K. Videos becomes an app of its own with Continue
watching, film and show pages, family lists and per-person age limits, and films can be watched
together over a link, cast to a TV or AirPlay 2 receiver, or served to TVs over DLNA. Photos
arrives as an app with a timeline, places, People in photos and shared family albums, all from
Kib's index so browsing never wakes a drive. A new Activity app records every sign-in and every
change made through Kiboto, with My activity for everyone. File Explorer gains tabs, split view,
cloud folders and search inside files; Drive Health, App Center and the virtual machines window
are rebuilt, and virtual machines open with Remote desktop in the browser. On the security side,
the root service checks administrator passwords itself, the lock screen holds on the server, NFS
no longer lets clients act as root, public app links always pass Kiboto's sign-in, and API tokens
end on a date.

#### Before you upgrade

- Built-in HTTPS makes its certificate authority again once, so devices that trusted this NAS
  warn again until they trust the new one: Settings, Away from home, Trust this NAS on your devices.
- API tokens that never ended now end a year after the update unless they are used; a token in
  use renews itself. Kiboto tells you how many tokens this affects.
- NFS exports that let a computer act as root (no_root_squash) or as a low user or group number
  are switched to root_squash with a notice; a computer that wrote as root now writes as nobody.
- Apps an older version put straight onto Tailscale Funnel are moved behind Kiboto's sign-in, so
  visitors need a Kiboto account, or taken off the internet if they can't be moved.
- Kiboto OS: apps on the host's network or with NET_ADMIN (Tailscale, NetBird, VPN and DNS apps)
  and apps that load kernel code need an administrator's password, and their updates wait for it
  instead of installing by themselves. Database images no longer jump a major version by themselves.
- Kiboto OS, machines updated in place: virtual machines and scripts run as users of their own
  from the next restart; a script that read Kiboto's own data folder can't any more.
- Dynamic DNS publishes the machine's IPv6 address only while Kiboto's firewall is on.
- Drive heat alerts use the same limit as fans and Drive Health (55 C, lower for drives rated
  lower), so they can come earlier than the 60 C before; the trend-line failure estimate is gone.
- The dock's search button is gone: Start (Ctrl+K, Cmd+K on a Mac) is the one search. The apps
  window is now App Center, the Settings page with the system graphs is Performance, and the
  security log and File activity are in the Activity app. File Explorer no longer records changes
  inside private home folders.
- Age limits in Videos let home videos through only from folders marked as home videos (in Videos'
  Library) or camera folders; mark those folders before you set a limit.

#### Security

- Kiboto OS: allowing an app full control, setting SSH keys, adding an administrator, making someone one and resetting another administrator's password all check your password against the root service's own copy, which only the root service can change, so a taken-over web process can no longer approve itself.

- Kiboto OS: apps on the host's network or with NET_ADMIN (VPN, DNS and multicast apps, Tailscale, NetBird) ask for an administrator's password once at install, and no app gets the right to load kernel code without one; the WireGuard app's module is loaded by the system instead. An app that needs such a password is never updated by itself: each new version is announced once, and its Update button asks for the password.

- Kiboto OS: machines updated in place get the Docker proxy's ticket marker, so the web process can no longer make a privileged container with a bare header.

- The Docker gatekeeper judges each folder an app mounts by where it really leads, checks it again when the app starts, and treats /opt, /home, /srv and /lib64 as the system's.

- NFS shares no longer let a computer act as root or as a system account. Older exports with no_root_squash or low user and group numbers are switched to root_squash with a notice, and the machine serves the safe settings as soon as Kiboto starts.

- Apps from anywhere: a public link puts Kiboto's own sign-in in front of the app, and Tailscale Funnel publishes only that sign-in, never the app's own port. Apps an older version put straight onto Funnel are moved behind the sign-in once, or taken off the internet if they can't be.

- Built-in HTTPS no longer vouches for the machine's bare name; its certificate authority is made again once.

- The lock screen now holds on the server: a locked session is refused everything but unlock and sign out, a new tab opens on the lock screen, and the desktop is hidden completely, also in Eco mode and with reduced transparency. Locking or unlocking in one tab does the same in the others.

- Adding or removing a passkey asks for your password, and your code when two-step sign-in is on; an administrator's password reset removes the account's passkeys.

- A wrong two-step code sent with the password counts toward the account lockout, and a right password alone no longer resets the failed count while the second step is still due.

- API tokens last at most a year (90 days by default) and end on their date when unused; a token in use renews itself, so nothing that uses it breaks. Tokens can no longer download or erase their owner's data, change alerts, account details or sign-ins, or make new tokens, and a token whose rights your role no longer allows stops working.

- Deleting an account removes its name from shared-folder access, encrypted folders' people lists and alert settings, and deletes its share links, phone and browser alerts, cloud accounts, watch progress and lists, so a new account with the same name inherits none of it. Share links of people deleted earlier are removed once at start.

- Someone who manages accounts can no longer change the e-mail address or settings of a person with more rights, and sign-in hours also apply to the WebDAV page and to sign-in through a reverse proxy.

- Family accounts no longer read every app, its update logs, Git source and the start order, and Kib no longer lists every app's name and image to them; widgets get counts only.

- Streaming and downloading a file need the same permission to read it as previewing it.

- Nothing of a file in an open encrypted folder is kept on the system disk: no seek previews, subtitle copies, converted copies or turn-undo copies, and watch progress keeps only the encrypted folder's name. Names older versions kept in those caches are removed once after the upgrade.

- App restore puts folders back only inside the apps' folders, and only the folders Kiboto recorded for the app when the backup was made, so a changed backup file can no longer point it at a shared folder, a person's folder or Kiboto's own data. Restores from off-site backups can't bring back set-user-ID programs.

- Virtual machines: a disk that names files outside itself (a qcow2 backing or data file, a VMDK extent or parent, a QED backing file) is refused on import, attach and first start, so a crafted image can't copy the host's files into a machine.

- Virtual machines: passing a PCI device through needs the right to change system settings, a device under any drive the NAS uses (mounted, swap, an array member or spare) is refused, and a USB disk that holds a storage pool's drives can't be given to a machine.

- Notification addresses for Apprise (json://, form://, xml://, mailto:// and others) and the mail server can't point at the NAS itself or a cloud metadata address.

- Connections that never send anything can no longer hold the web page from everyone.

- File and folder names with line breaks can no longer write fake lines into Kiboto's log, and syslog forwarding, casting and the app-address check never use TLS older than 1.2.

- With Web ticked, Ask Kib shows the exact search text and asks before a web search that would carry words from an earlier answer from your files.

- Kiboto OS: failed SMB sign-ins count toward blocking an address again; Samba wrote them where Kiboto couldn't read them. Samba's logs move to Kiboto's own log folder once, without disconnecting anyone.

- Encrypted pools: rotating a recovery key takes two steps. The new key works beside the old one until you type it back, and one not confirmed within 24 hours is removed while the old key keeps working.

- Firewall: turning it on from the page is a trial; if the page can't keep it on within a minute (you shut yourself out), the machine turns it off again. On Kiboto OS its rules load before the network comes up at every start, also when the root service doesn't start.

- Kiboto OS: password sign-in over SSH goes off after the first sign-in even when the first try failed; it is tried again at each start until done, unless you chose on the page.

- Going back to an earlier version accepts only a version kept on the machine, and network settings read from the machine (bridge, bond, VLAN, packet size) are checked like values typed on the page.

- Releases: a version's image is signed and the beta channel moves only after the Kiboto OS install, update and Secure Boot checks have passed, and every helper image Kiboto pulls must have a pinned digest.

#### New

- Start menu for everyone: the Start button at the start of the dock (or Ctrl+K, Cmd+K on a Mac) shows every app you may open in one place, Kiboto's own apps, the household's installed apps and your virtual machines, A to Z or in groups.

- Start: pin favourites to the top and order them by dragging or from an app's menu, which also adds an app to the desktop or the dock. Showing recently opened apps stays off until you turn it on, and Clear empties it. Administrators choose the apps Start pins for each role (Settings, Appearance, Desktop) and can move a household app to another group; a person's own pins still come first.

- Start's search is the one search: it finds apps, Settings pages and actions, and can search your files; the magnifier has left the dock. Kiboto's apps are found by their English names in every language too ("photo" finds Fotos), and typed commands such as ">snap" show only to people who may run them. On phones the Apps tab is now All apps, the same list with a search field, and tablets get it as a sheet.

- Videos: the video player is an app of its own in the dock, on the desktop, on the phone and in File Explorer's sidebar, with tabs for Home, Films, TV shows, Home videos and Folders. Home shows Continue watching, Next up, Recently added, My list and family lists; films and shows sort by date added, name, year or last watched and filter by watched, with an A to Z jump.

- Videos: each show has a page with a season picker and watched ticks, each film a page with its plot and buttons to play, resume, mark as watched, add to a list or download. Everything comes from Kib's index, so browsing never wakes a drive. A Library view shows which folders feed Videos and lets administrators say whether a folder holds films, shows or home videos.

- Videos: an administrator can set one TMDb key for the household, and posters, backdrops, plots, genres and age ratings are then fetched in the background from the names Kib already read, never waking a drive or writing into your folders; episode names can come from TVmaze. "Find subtitles online" searches OpenSubtitles with your own account or the household's, and kept subtitles are stored in Kiboto's own data folder.

- Age limits per person in Videos: an administrator picks a country's rating and the highest age, and whether unrated videos may show. A person with a limit sees and plays only what fits, in Videos, in the player, in File Explorer's previews and downloads, and in posters. Home videos always show when their folder is marked as home videos or is a camera folder; folder permissions still decide who opens them. Nobody has a limit until you set one.

- Video player: every sound track and subtitle a film has, including subtitle files next to it, with a quality choice and a timing nudge for subtitles. Where you stopped is kept on the NAS for each person, with a Resume prompt on any device, watched marks and the next episode after a short countdown. Seek previews while you drag, posters and plots from the files next to a video, songs with their cover and the folder as a playlist, and speed, volume, languages and subtitle look follow you to every device.

- Make captions with Kib: for a film without subtitles, Kib can write captions from its speech as a background job, saved as name.language.srt next to the film. Only a speech server on this NAS is used; one anywhere else gets no sound of a film.

- Watch together: start a session from the video player and share its link. Guests without an account reach only that film, its subtitles and the session's chat; the host plays, pauses and seeks for everyone, sees who is there and can remove someone, with Undo. The link ends with the session, after 24 hours at most. People outside the home network can join through a public HTTPS link (Tailscale Funnel), off by default, per session, after an administrator confirms. Kids and guests can't start a session.

- Casting: the video player sends a film or song to a Chromecast, Google TV, DLNA TV or AirPlay receiver on the home network, with play, pause, position, volume and stop. Newer Apple TVs are paired once by an administrator (the TV shows four digits) and then take films over AirPlay 2; the pairing is kept encrypted. Off until an administrator turns on Settings, Network, Find TVs and speakers on the home network.

- A media server for TVs, game consoles and media players at home (DLNA): turn it on in Settings, Network and pick the folders TVs may see. DLNA has no sign-in, so Kiboto warns and asks before turning it on and before adding a folder; only the home network can reach it. Browsing never wakes a drive, and films play as they are, so some TVs can't play MKV, HEVC, AV1, WebM or DTS sound yet.

- Photos: an app in the dock, on the desktop, on the phone and in File Explorer's sidebar, with a timeline by day, On this day, places, things, a map and search, all from Kib's photo index so browsing never wakes a drive. Each person sees only photos in folders they may open.

- People in photos: faces grouped by person on the NAS only, off until an administrator turns it on, which offers a one-time download of the face model (about 90 to 112 MB, every file checked against a fixed checksum; the image does not grow). The model runs in a process of its own. Kids' photos are left out unless allowed per kid, names are shared by the household, kids and guests can't name, hide or merge people, and Forget everything deletes every face and name, and the model too if you choose.

- Shared family albums in Photos: invite people and groups, and everyone invited adds photos. The maker can make an expiring link for people outside that shows screen-size copies without the photos' details; it shows only photos the maker added and may open, says how many, and is listed under Links I shared.

- Activity is an app of its own, opened from Start or Settings, Security: one list of every sign-in, every change made through Kiboto, file activity and system events.

- Activity: each change says who made it (a person, an API token or Kiboto itself), from which device and address, what changed and whether it worked; what was typed, passwords and tokens are never stored. Administrators and viewers see the whole household's; administrators and auditors can filter and group it, open an entry and save what they see as CSV or JSON, and administrators can block an address from an entry. Sign-ins and changes are kept a year, file activity and system events 90 days, with an alert before a full record removes old entries early.

- My activity under My account, for everyone: your own sign-ins with device and address and the changes you made; "This wasn't me" leads to a new password and signing out your other devices.

- Shared folders can record changes made over the network (SMB and WebDAV): new files, saves, renames, moves, deletes and permission changes, and opened files if chosen, with people left out if you like. Off by default for every folder; the dialog says per protocol whether this machine can record it (SMB on Kiboto OS and Linux with Kiboto's file server, not on Unraid; SFTP and NFS not).

- Activity can be copied to a syslog server (UDP, TCP or TLS) with a test button, and alerts can go out for chosen kinds of activity: a failed sign-in from outside, settings changed by someone who is not an administrator, an address blocked, a change made with an API token. Both off by default.

- File Explorer: tabs and split view in one window (Ctrl+Alt+T, Ctrl+Alt+W, F3), each pane with its own folder, history and selection, and files drag between them; each window keeps its folder, size and place after a reload, and a middle click, the dock menu or Ctrl+Alt+N opens another.

- File Explorer: column view with a preview, an optional preview pane, a Recent place, Properties in plain words (who can open it, and the Linux permissions for administrators), renaming several items at once with a live preview, New text file, type-ahead, PageUp and PageDown, and Ctrl+Z for the last move, rename or delete.

- File Explorer search shows results as you type, with filter chips for kind, date, size and place, and can look inside files ("Names and text inside") from Kib's index without waking a disk; each person finds only files they may open, and encrypted folders are never searched.

- Live folders: a File Explorer window shows files added, removed or changed in its folder from anywhere by itself; when the disk is asleep it says "This folder changed." with a Refresh button instead of waking it.

- Disc images: right-click an .iso and choose "Open as folder" to look inside it and open, play, download or copy out its files, with nothing mounted or changed.

- Cloud folders for everyone: administrators share a connected cloud folder or another computer's folder with people and groups to view or change, and each person may connect cloud accounts of their own that nobody else sees (kids only when an administrator allows it).

- Cloud folders connect when opened and let go after 15 idle minutes; copies use rclone with its retries, and a delete says whether it goes to the provider's bin. A person's own account is checked before every use and can't point at the NAS, its apps or machines, or a cloud's metadata service. On Kiboto OS other computers' NFS folders show too.

- Uploads: "Upload a folder…" on desktops, and "Add photos" on phones into your own Phone uploads folder, optionally sorted into year and month folders. Large uploads carry on after the phone sleeps, the page closes or Kiboto restarts, and the share sheet lists an item's links, can ask for files into a folder and shows a QR code.

- The picture viewer opens iPhone HEIC, TIFF, AVIF and the RAW files of 18 camera makes, shows the real photo at 100% with deep zoom, and turns or mirrors a photo in the file without losing quality, with Undo for 10 minutes. Favourites, stars, tags, captions and crops are kept in an .xmp file beside the photo that digiKam, darktable and Lightroom read, and it moves with the photo. It also shows what Kib found with a map, RAW+JPEG and Live photos as one, two photos side by side and a look-alikes review.

- Drive Health rebuilt: each drive opens with its verdict in one sentence, what to do, a 0-100 score with the reasons, its risk against large drive fleets, its model's failure rate, an SSD wear forecast and a warranty badge. Read and write errors from the kernel log and the pools, a slow-drive flag, a timeline, history up to 90 days and charts with the limits; a line on what is getting worse; a Home or Careful setting for how early you are warned. Reports print or save as PDF, Compare maps the bays, and on a phone a drive opens as its own page.

- Drive Health: a full check for a new drive (long self-tests, a read of every part, a before and after comparison) ending in Ready to use or Return it with a certificate, paused and resumed as you like; on Kiboto OS it can also write a pattern over an empty drive after its serial number is typed. "Replace this drive" shows the bay, what the pool's copies mean right now and the steps with rebuild progress.

- Drive Health: "Copy to the spare now" copies a failing drive in a pool that keeps a second copy onto an empty drive while it still reads, also on btrfs pools of encrypted drives with automatic unlock; an optional setting, off by default, starts it by itself onto a checked spare. SAS drives are judged on their own counters, an NVMe drive's error log is shown, and a reminder comes 30 days before a warranty ends, with an optional monthly drive report.

- Apps: choose who can reach each app from its menu: Home only (the default), Your private network (Tailscale or NetBird), or a Public link behind Kiboto's sign-in that administrators, adult accounts or chosen people and groups may open. "Only through Kiboto's sign-in" asks for a Kiboto account at home too, over IPv4 and IPv6.

- My apps: each person sees only the apps shared with them; a new app is for administrators only until shared (Kiboto offers to share it right after the install), and chosen people can look after an app (restart, logs, update).

- Apps: a Compose file can follow a branch or tag of a Git repository, with the change shown and applied on Apply; looking on a timer, applying by itself and a home-network webhook are each off until chosen. One start order for apps and virtual machines starts each after the ones above it are healthy or after a delay, and a whole-box restore follows it.

- Apps can be checked for known weaknesses with Trivy (Settings, Security, off by default); only Critical or High weaknesses that a newer image fixes give an app a badge.

- Off-site backups include apps and their data by default, with database dumps (the app's own folders, Compose folder and appdata; shared folders are backed up with the shares), and an app can be stopped briefly while it is backed up if you choose.

- Virtual machines: a new machine starts from what to run: a checked download (now with OpenWrt and Ubuntu and Debian cloud images), Windows 11 set up, a cloud image with your user and SSH key, Home Assistant with its Zigbee or Z-Wave stick, your own ISO or disk, or an imported machine. Machines can be cloned, exported and imported, and on Kiboto OS each gets a dataset of its own.

- Virtual machine backup plans copy machines on a schedule to another ZFS or btrfs pool, or to a second NAS a replication job reaches, keeping 7 daily, 4 weekly and 3 monthly copies; once a month a plan test-starts the newest copy hidden and without network and keeps its screen as proof. A running machine backs up as a job from a snapshot, and backups of deleted machines restore as a new machine.

- VMs, Devices lists PCI and graphics cards with why a card can't go to a machine; on Kiboto OS it turns on the IOMMU and can keep a card for machines from the start, each with an administrator's password. USB devices are found by serial number or socket, can be attached to and detached from a running machine, and "Attach when plugged in" brings one back after it is plugged in again.

- Remote desktop (RDP) to virtual machines on the home network, from their console, in a browser window with keyboard, mouse, clipboard both ways, sound and a screen that follows the window; on phones it fills the screen with a Keyboard button. "Remember for this machine" keeps a password only after the machine accepted it, and "Release keyboard" or Ctrl+Alt+Shift gives the keys back to the page. Includes guacd 1.6.0 and Apache Guacamole's browser client (Apache-2.0).

- A machine's screen can be shared through a link, to watch or to use, for 15 minutes up to 24 hours with an optional PIN; links are off until an administrator allows them and work only at home or on your private network. The Desktop app button opens a machine's screen with sound in a SPICE viewer.

- Each person picks their own wallpaper, and it follows them to every browser and device; "Household default" goes back to the administrator's choice. People can add up to 50 pictures of their own (50 MB together, kept in settings backups); administrators choose whether an upload goes to everyone's pictures.

- Wake-on-LAN on the Power page: each wired port's switch and address, with a copy button for a wake app.

- Storage, Pools lists the copies that restores and rollbacks set aside, with their size, and deletes one after a confirmation; administrators are reminded after a week, then monthly, and Kiboto never deletes them by itself.

- Right-click a desktop icon to pin its app to the dock, or unpin it.

#### Changes

- The apps window is now App Center: each app is one line at every width with its state and why in words, Open, one main action and a menu, or a cards view with a live processor line. Apps that stopped unexpectedly gather under Needs a look with their last health checks; the install dialog shows the template's trust facts, every power an app asks for and this machine's checks; Add your own app turns a docker run line into Compose; Connect two apps gives each pair a network of its own.

- Every app update keeps the app's own data first, watches the app afterwards and puts the old version back by itself if it does not hold up, for every container of a Compose app together; if the folders can't all be put back, the copy is kept and the alert says where. Update all runs as one job with a line per app, and checking for updates only checks: apps set to update by themselves are updated by the daily look.

- Database images update by themselves only within their major version; a major jump (postgres 15 to 16, or tags like lts) waits as Database upgrade waiting and offers a backup first.

- Apps connected to family sign-in from now on let in only administrators and the people they are shared with; apps connected before keep letting the whole family in. With Kiboto's firewall on, devices on your private network can no longer reach apps set to Home only; apps already reachable there stay that way.

- The virtual machines window shows one card per machine in plain words: its state, where it starts from, its network with a warning when it fell back, its address while it runs, live processor and memory bars and a screen picture. A machine can say why it stopped and show its guest tools; the console types text in a keyboard layout, sends your clipboard and fits the window. New machines join the home bridge by default, Docker's own bridges are never offered, and a bridge that can't be used is said instead of falling back silently.

- Drive Health, alerts and fans use one temperature limit (alerts said too hot at 60 C while fans and Drive Health said 55), lowered for drives rated lower; the separate trend-line failure estimate and its alert are retired. The self-test schedule names the day, and weekly tests let you pick the weekday.

- One name per app everywhere: App Center, Front screen, Kib (Ask Kib is the chat inside it), Files on the phone's tab bar, and Performance for the Settings page with the system graphs. The menu shown while the machine starts is called the boot menu, and desktop shortcuts to Settings pages use the page's name in your language.

- The security log and File activity are now part of Activity. Private home folders are never recorded there by any route, File Explorer no longer writes entries for changes inside them, and their file names are hidden in full; your own Recent list still shows your changes.

- Captions for films are made only with a speech server on this NAS; Kib's speech server card says where they come from and warns when the server set there is elsewhere. Voice memo transcripts still use it.

- Desktop settings follow your account: signing in on another browser, or at another address of the same NAS, keeps your weather place and widgets, dock, glass, wallpaper dimming, screen saver and lock, language, desktop icons and folded sections.

- Desktop icons close up around the ones your role can't open instead of leaving gaps, and children and family members are only offered shortcuts to pages they can open.

- The update channel (Stable, Beta or Edge) is kept by Kiboto itself, so every browser shows the same choice and the daily update check follows it; Settings describes Beta as it works now, with no test week.

- The Power page (UPS, switch off at night, heat shutdown, drive sleep) is shown to every administrator, not only with Advanced on.

- On a phone the Hardware panel fills the whole screen with its close button at the top, and the phone's Back closes it; tapping a tab while a dialog is open closes the dialog, and VM Create and Edit ask first when they have unsaved changes.

- The security check folds the passed checks under one line, so what needs a look stands out.

- Dynamic DNS publishes the machine's own IPv6 address only while Kiboto's firewall is on, and says why when it doesn't.

- Alerts about the machine on a person's own e-mail or ntfy need a role that can see the system; kids and guests are offered none.

- Files sent from Android's share sheet to the installed Kiboto go to your Phone uploads folder in pieces that survive a weak connection; files already in the Inbox folder stay there.

- Uploads check each piece and send it again when it arrives damaged or the network drops, phones send smaller pieces and keep the screen on, and an unfinished upload waits 72 hours since its last piece (was 24).

- Search ranks results better: whole names first, then name starts, word starts and initials; ae, oe and ue match umlauts, one typo is forgiven from four letters, and typing in Chinese or Japanese no longer searches half-composed words.

- Kiboto OS: scripts run as a user of their own that can't read Kiboto's data, on new installs and, from the next restart, on machines updated in place, where virtual machines get their own user too; files scripts write in shared folders stay writable by everyone with access.

- Kiboto OS: on a machine installed from the USB image, the networks it was on at its first start count as home for the firewall, so a home network on 100.64.x or public addresses is no longer shut out.

- Kiboto OS: running install.sh again on a machine Kiboto already runs updates it through Kiboto's updater (copy first, check, automatic way back); --force reinstalls as before.

- The image ships pyatv with aiohttp and zeroconf for AirPlay 2, about 6 MB more to download, loaded only when an Apple TV is paired or sent a film.

- The README and every guide describe Kiboto as it is now.

#### Fixes

- Kiboto OS: a virtual machine set to a bridge joins it instead of falling back to the private network, its console and monitor work again, and Turn off really ends it (and says so when it can't), so the next start works.

- Phones: messages come in under the top bar instead of half behind the tabs, pages and dialogs end above the tab bar, the strip of next photos in Quick Look is no longer hidden, and Quick Look shows the file's name on the top row beside the close button.

- Phones: Back closes an open dialog (Add a person, Save preset, VM pop-ups) before the page and keeps working after turning the phone, a tab closes the Hardware panel, Escape no longer closes the panel under a pop-up, and Tab works in pop-ups over it.

- The installed iPhone app no longer draws the page under the clock, so the top bar is no longer covered.

- Ask Kib on a phone lays out its chats again: the header takes two lines and the messages get the room.

- The Hardware panel shows the front screen preview on a phone, the card copy history loads, and the Hardware page's front screen button opens the Front screen tab.

- Ask Kib with Web on: a short follow-up searches the question it follows, Kib answers from the sources found instead of its own older knowledge, a follow-up never carries an earlier question about your own things to the web, a search that finds nothing no longer leads to stale facts presented as current, and a dead network can no longer hold a chat.

- App updates: an app that needs an administrator's password is told about instead of stopping the daily updates or leaving a whole-app update half done. An update no longer carries the old image's settings into the new one or empties unnamed volumes, two updates of one app can't run at once, and the Cloudflare Tunnel image is pinned like the others.

- Apps that need full control and were approved with an administrator's password are now created; before, they were refused right after the approval.

- Restart policy "no" stays "no" in rebuilt Compose files and backups, deleting an app keeps its anonymous volumes unless asked, and backups name the folders they left out.

- The Compose editor no longer refuses valid files over quotes, and the stack editor asks before unsaved changes are lost.

- Making a share snapshot-ready and rolling a share back no longer lose writes: the apps using it stop, Samba and NFS close for the time it takes, a stop half-way leaves the share as it was, and its files from before are kept.

- Restoring an app, or its files from a backup, stops it first, keeps what its folders held beside them and starts it again even if the restore fails; a damaged backup changes nothing.

- Whole-box restore replaces the apps' folders instead of laying the backup over them (an app that started too early is stopped and what it wrote kept aside), touches only the apps the backup holds, starts the apps again, and asks before using a newer image when the recorded one is gone.

- After a suspected ransomware attack, the newest share snapshot, replication copy, backup-job snapshot and off-site version from before it are kept for 14 days after the freeze is lifted, and the Recycle Bins aren't emptied while writes are frozen.

- Scheduled replication, backup jobs, off-site backups and scheduled VM snapshots no longer wake sleeping drives; they start once the drives are awake, or anyway when the last good copy is older than three runs (at least a day).

- Drives no longer get a short self-test every hour, so a spinning drive can sleep again; a long test owed to a drive that slept runs once it is awake, a weekly test runs on the chosen weekday, and switching between weekly and monthly no longer leaves a day that never comes.

- Errors a SAS drive could not correct are counted again; they were read under a field name smartctl does not print.

- Saving a cloud drive can no longer wipe the other cloud drives' settings when rclone.conf can't be read, and the file is written whole and private. On Kiboto OS cloud drives mount again, and a mount that fails because of the NAS says so instead of blaming the cloud.

- A failed btrfs replication leaves no half-made copy, and drives of a pool that didn't come up are never offered for erasing.

- Two-step replication no longer deletes a snapshot the replica may already hold when its list of copies could not be read, and a ZFS copy builds on the newest snapshot both sides have, so a lost record no longer makes every later run fail.

- ZFS system snapshots keep the copy from before the last Kiboto update, and a card import that overwrites a photo keeps the old one in the Recycle Bin.

- An upload into a home folder with a quota no longer stays counted against it after it has finished, and the same upload piece sent twice at once can no longer mix into a damaged file.

- Virtual machines: an address shows only while a machine runs, SATA and NVMe disks start, switching to UEFI moves to q35, live snapshots restore memory (also after an unrelated start error), snapshots taken while off include every disk, and a hardware change after going back to a live snapshot no longer leaves a machine unable to start.

- Virtual machines: a machine can't start, back up or move while it is restored; a restore checks for room first and says how many GB are missing on which pool, and one that fails half-way leaves the machine exactly as it was. Two running machines can no longer both be given the same USB device, and a double-click on Start sends one start.

- The mount command shown for a folder shared with a virtual machine is the 9p one Kiboto really uses.

- Videos: subtitles stay in time after a seek or a resume while a video is converted, a seek no longer makes a converted video show as unplayable, .m4v, .ts, .m2ts, .mts, .wmv, .mpg, .3gp and .ogv files open as videos, and full screen fills the screen.

- File Explorer: downloading several items zips all of them, a copy into the same folder makes "name (copy)", cancelling the name question keeps what was cut, and buttons that would fail where you may only read are greyed out or left out.

- The built-in app catalog, the main shared folder's description and the SFTP greeting no longer show the old product name on servers set up before the rename.

- A window with a long title keeps its minimise, maximise and close buttons in sight; the title ends in "…" and shows in full when you point at it.

- Dock pins: a pinned Drive Health shows once and opens again after a restart, Jobs reopens from its pin, and pins that opened nothing are gone. Virtual machines open the same window from the phone, search and alert links as from the desktop, and the phone's General tile and the installed app's Settings shortcut open the right page.

- The lock card and the user menu show each person's real role instead of "Family member" after a reload.

- Phones in German: the Settings tab is labelled "System", so all five tabs have the same width.

- On Unraid's template (Docker's default bridge), the malware scan reaches its scanner, also after a Kiboto update.

- The high-availability takeover, take-back and app confirmations are translated in German, Chinese, Spanish and French.

- Updates: a degraded new version is recognised and rolled back after a minute of it, a stopped or killed update helper never leaves Kiboto stopped (the root service brings it back within a minute), a second update or going back answers "already running", and a version never switched to no longer stays on the disk or pushes out a real earlier one.

- Kiboto OS: an update cut off by a power cut is finished, or the version before is put back, when the machine starts again; a slow update is no longer reported as "not applied". A network change on trial is put back at start-up if the machine restarted during it.

- Kiboto OS install: the network moves to systemd-networkd only from a plain wired port and keeps the new setup when the router answers ARP even if it ignores ping; a second run with Secure Boot on keeps the waiting code, and a --force reinstall that stops early no longer turns off the safe update path.

- Kiboto OS: "Delete and erase drives" works again (it was refused for every pool), and its messages no longer show a tool's raw error.

- Encrypted pools: "Replace a drive" no longer offers a drive that is still there, and a locked pool at start-up is no longer logged as an error.

- HTTPS: a new Let's Encrypt certificate and its key are put in place together, so a full disk can't leave a key that matches no certificate.

## v2.1.2 (2026-12-03)
### 🔒 Built-in HTTPS, boot copies made permanent, and a weekly report you can read

Every install now answers `https://` on its usual port with a certificate from its own small
certificate authority, and a browser opening `http://` is sent on to it. On Kiboto OS a copy of
the system kept before an update can be made the main system, swapping itself in at the next
start. The weekly report has two levels: a basic one, on unless you switch it off, and usage
details that stay off until you turn them on; Settings shows exactly what each sends. Ask Kib with
Web on looks up questions about the world on the web again while anything about your NAS stays
home. An app of your own that wants full control of a Kiboto OS machine now needs an
administrator's password, and the root service checks much more carefully what it is asked to do.
Private folders get their own earlier versions, a dead drive of an encrypted btrfs mirror can be
replaced from the app, encrypted ZFS pools replicate still encrypted, and "Replace the key
everywhere" gives the machine a new data key.

#### Before you upgrade

- The basic weekly report is on unless you switch it off (Settings, General, Help improve Kiboto);
  the first report goes out after a day of running. Usage details stay off until you turn them on.
- Browsers warn once about the new HTTPS certificate until a device trusts this NAS: Settings, Away
  from home, Trust this NAS on your devices. Bookmarks with `http://` keep working.
- Kiboto OS: changing your own app that runs privileged or uses Docker's socket asks for an
  administrator's password; an automatic update of such an app waits until someone allows it.

#### New

- Built-in HTTPS: the web port (8082) answers `https://` with a certificate from this NAS's own certificate authority, made at the first start and limited to home-network names and addresses; a browser opening `http://` from another device is sent on to `https://` on the same port, while scripts, apps and API calls keep working over `http://`. Settings, Away from home, shows how to trust this NAS on each device so the browser stops warning. The redirect can be switched off; `KIBOTO_BUILTIN_HTTPS=false` turns HTTPS off behind your own TLS proxy.

- Kiboto OS: a copy of the system kept before an update can be made the main system. It swaps itself in at the next start, in one step a power cut can't leave half done, and the system before it is kept as a copy to start from. It is offered from the current system only, and Cancel takes it back.

- Help improve Kiboto, two levels: the basic weekly report (version and build channel, edition, platform, processor, how long the install has run and a range for the drives) is on unless you switch it off, and goes out only after a day of running; usage details (features in use, ranges for memory, cores, storage, apps and people, the graphics maker, sharing protocols, catalog apps, the AI server kind, the language) are off until you turn them on. Settings, General shows exactly what each sends; `HEALTH_SIGNAL=off` switches it off for good.

- AI pack for NVIDIA, AMD and Intel: the right Ollama build for the card, sized by the card's own memory, with the NPU handed over on a machine without a GPU; scanned PDFs are read by the vision model page by page.

- Starter packs make their folder on the pool, install their apps one after another and pick that folder for them; a Cloudflare Tunnel app asks for its token before it installs and publishes no port.

- UEFI virtual machines keep their firmware settings with each snapshot, so going back to one restores both.

- Kiboto OS can be installed from an offline package cache; the cached image is checked against the signed digest before it is used.

- Private folders: each person opens their own folder's earlier versions from the File Explorer and gets files back into it themselves.

- Private folders: Windows' Previous Versions show each person the earlier versions of their own folder.

- Storage: a dead drive of an encrypted btrfs mirror can be replaced from the app; the new drive is encrypted with the pool's key first.

#### Changes

- Ask Kib with Web on: a question about the world goes to the web first, with your files searched only if the web finds nothing; a question about the NAS or anything of yours (my, mein, mi, mon, 我的 …) never goes to the web.

- Opening windows is quicker: their code is fetched as the pointer reaches an icon, Settings loads its page and its code together, and Ask Kib loads on its own.

- Virtual machines: take or delete a snapshot while the machine runs (memory and disk); going back to one still needs it off.

- On phones, wide tables show each row as a card with its headings instead of scrolling sideways.

- Change a shared folder's size limit and the drive self-test schedule from their pages.

- Alerts when Kiboto's root service stops, when a virtual machine stops by itself and when a snapshot schedule fails.

- Dynamic DNS also points at this machine's IPv6 address; Kib knows whether it runs on Kiboto OS.

- Kiboto OS: Debian's own monthly ZFS scrub is turned off on Kiboto's pools; scrubs run when chosen on the Protection page.

- Security: a switch to show the people on the sign-in page (off by default).

- Kiboto OS: an app image is not downloaded while less than 4 GB is free on the system disk; 64 GB is the advised size.

- Get apps: a switch for the community catalog (about 800 apps not reviewed by Kiboto), off by default.

- Drive Health: a long self-test missed because a drive slept runs once the drive is awake, never waking it.

- Kiboto OS: start from a copy of the system kept before an update for the next start only, from Settings, This machine.

- Private folders have their own Recycle Bin, also for deletes over SMB, and the ransomware guard watches inside them.

- Every release is published as the latest once its install check passes, without a beta wait.

- Kiboto OS install image: the installer asks for your keyboard layout.

- Kiboto OS: each virtual machine runs as a service of its own, so Kiboto updates and restarts leave it running.

- Kiboto OS: USB and PCI devices are handed to a virtual machine as it starts; a hub, a bridge or the system disk's controller never is.

- Kiboto OS: Debian's other updates are counted on the Updates card and installed on a click, with a copy of the system first.

- Kiboto OS: the machine's own network, time and power settings go with the settings copy and are offered back, one click, after a restore on a new system disk.

- A CUPS app in the catalog shares a USB or network printer with every computer and phone at home.

- Kiboto OS: btrfs and ext4 pools can be encrypted too, with the same recovery key and automatic unlock as a ZFS pool.

- Replication: Bring back… returns one of the replica's copies as a new folder beside the original.

- Kiboto OS: the named volumes of a Compose app keep their files in the app's folder on its pool, so snapshots and backups keep them.

- Kiboto OS: SSH keys go on an administrator account of their own, never on root's; saving them asks for your password and second sign-in step again.

- Kiboto OS: each person's private folder is snapshotted hourly like a shared folder; only someone who may open the folder restores out of it.

- Kiboto OS: the machine's recovery key also opens an encrypted pool that unlocks by itself, so setup finds the settings copy on it after a new system disk.

- A pool's running check shows how far it is and about how long it still needs, on the pool's card in Storage and in Jobs.

- The CUPS app's description says how computers add the printer, and that phones don't find it by themselves yet.

- Node.js 26.14.0 in the image build; Trivy 0.77.0 checks the images.

- Screen savers: each style shows a moving preview; five more styles (Aurora, Fireflies, Constellation, Bubbles, Black); Speed and Amount sliders.

#### Fixes

- English: alerts, job titles and drive findings use Kiboto's own wording instead of the server's.

- Creating a pool never offers a drive of a mounted btrfs pool as empty.

- The ransomware guard's emergency snapshots are taken of every shared folder, and SFTP stops while writes are frozen.

- WebDAV and SFTP refuse a sign-in whose own folder can't be made instead of opening all of the storage.

- Scheduled snapshots wait while the drives sleep instead of waking them every hour.

- Editing a virtual machine keeps its extra disks; a renamed disk no longer comes back empty.

- Kiboto OS: the firewall is loaded as soon as the root service runs, not only once Kiboto has started.

- Going back to the version before hands back to the running one if the older version does not start.

- Kiboto OS: ZFS hot spares take over when a drive fails (ZFS's event daemon is installed, held at the tested version).

- Kiboto OS: while a ZFS pool is missing or locked, its empty folder can't be written to, so apps don't fill the system disk.

- The virtual machine, Apps, Kib and ISO library windows follow the see-through setting chosen in Appearance.

- Settings, Virtual machines: the button that opens the VM window no longer runs past its edge.

- Apps: a stack's band runs across every column, not just Name.

- Kib: a web answer is no longer overruled by its own earlier answers in the chat, and subtitles found in your files are not taken as real-world facts.

- The Solid window look stays solid after the page is refreshed; windows came back see-through until Appearance was opened.

- Unraid: "Check for errors" said a check was started and nothing ran; Unraid runs its own checks, so the button is gone there, and the running parity check shows on the array's card.

- The Jobs window has the same title bar as the other windows.

- Unraid: a folder opened through a pool or a disk in the File Explorer shows only the files kept on that drive; a bar now says so and opens the whole shared folder, and the path bar keeps the pool's name.

- File Explorer: searching no longer shows a "Searching for {q}" and a "Found N items" toast each time; the list shows the results.

- Kiboto OS: encrypted btrfs and ext4 pools can be made; the root service refused them.

- Encrypted pools: a new or rotated recovery key is always shown, also when automatic unlock could not be set up.

- While writes are frozen after a suspected attack, scheduled snapshots and replication keep their old copies.

- Kiboto OS: an SFTP account without folders, and the WebDAV fallback, use the person's real home folder.

- Kib no longer stops or restarts Kiboto's own containers, its AI model servers among them.

- Ransomware guard: ejecting or locking a pool, a pool not back at the start, or removing a person no longer freezes every shared folder.

- Kiboto OS: an app's backup no longer fails because of a folder Kiboto can't read (a database's own folder); that folder is named as left out, and app updates go ahead.

- Replication refuses a pool or folder whose shared or private folders are datasets or subvolumes of their own (a copy of it left them empty); replicate each of them instead.

- Kiboto OS: after settings came back from a pool copy, the search index is rebuilt and the apps started once, not at every start while a pool is still away.

- Kiboto OS: an update whose root service does not start is rolled back; `kiboto revert` and `kiboto update-status` at the console.

- Kiboto OS: the copy chosen to start once is not pruned before that start.

- Encrypted pools: unlocking after a new system disk keeps the pool's key box, and turning on automatic unlock checks the key first (the machine's recovery key stands for the pool's own).

- Virtual machines: a storage pool's controller, the NAS's own network port and the graphics card it shows its screen on can't be passed through.

- Ransomware guard: each private folder gets its guard file in the hourly pass, not only when the settings are saved.

- The daily Recycle Bin sweep no longer reads the homes folder while its drive sleeps.

- Kiboto OS: starting from a copy of the system from before an update uses a kernel that has ZFS, and while running from that copy the pools' settings copy is left as it is and updates wait.

- Virtual machines on Kiboto OS: a USB device passed through keeps working after it resets or is plugged in again.

- Settings: a page's tab strip stays solid in the Solid look when the page opens already scrolled (from a widget, for one).

- Setup: looking on the drives for earlier settings asks for the recovery key first, so encrypted pools are looked into too.

- Kiboto OS: uninstalling removes Kiboto's apt pin and hooks, start-menu entries, the SSH admin's sudo rule and its SSH settings, and puts Debian's Samba settings back.

- Kiboto OS: an app's image download stops before it fills the system disk.

- Kiboto OS: when Secure Boot is turned on after the install, the machine's key is asked for at the next start, so ZFS pools come back.

- Going back to the version before an update waits while a backup, restore or replication runs.

- SFTP: an account with several folders sees each of them, and a read-only account can sign in and only read.

- Virtual machines: the USB re-plug rule never covers disks or hubs; passthrough also refuses the port under Kiboto's network bridge and controllers of pools imported without a record.

- Replication copies a plain folder at a pool's top again; `kiboto revert` never goes back to the release running now.

- Going back to an earlier version can be asked anyway while work runs, and is refused while running from a boot copy.

- Replication: Bring back opens an encrypted copy with the pool's own key when the pool unlocks by itself, or says how to open it with the recovery key.

- Kiboto OS: started from a copy of the system from before an update, Debian's security fixes wait for the restart into the current system, and the Updates card says so.

- Kiboto OS: a copy of the system chosen to start once is no longer kept after that start has been used.

- Kiboto OS: app backups keep a database's folder too (the root service archives and restores it with its owners), so updates and "keep a copy" have the app's data.

- AI: the stats no longer stop for a moment while the AI index is encrypted again (after a new data key, or the first start with encryption).

#### Security

- Kiboto OS: an app of your own that asks for full control of the machine (privileged, Docker's socket, the host's processes or system folders) installs or changes only after an administrator confirms with their password, which the root service checks itself; Kiboto's own apps are unaffected.

- Kiboto OS: virtual machines and scripts run as services of their own with their own users and no view of other processes; the root service signs a Docker request only after checking exactly what it asks for, hands an app's folder only to that app's user, restores an app's folder next to it and never deletes the old one before the new one is in place, and never lowers the kernel's ptrace protection.

- Kiboto OS: root no longer writes through links in the web user's data folder (the boot copies list, the settings-copy look, the Docker proxy log); "Start once" checks the copy on the disk.

- Virtual machines: a machine's screen is served on a socket of its own, and on Kiboto OS a machine on private networking can no longer reach the NAS's own local services (other machines' screens among them).

- Kiboto OS: the root service reads and hands over files in the web user's folder more carefully (no links, no blocking files), and replication sees a freeze that started after the service did.

- Kiboto OS: a person can't be named like one of the machine's own accounts (sshd, backup, kibadmin and the like), and such an account is never replaced.

- Erasing an encrypted pool confirms each drive against the pool's open containers.

- Setting the SSH admin keys asks a passkey account for an authenticator code, and every try goes to the security log.

- Kiboto OS: an update unpacks exactly the image whose signature was checked.

- Replication: an encrypted ZFS pool is copied still encrypted, and a job says when its copy is not (a copy started plain, or a btrfs pool on encrypted drives).

- Kiboto OS: SSH admin keys are set only with a one-time confirmation the root service gives after checking your password and code itself.

- Recovery key: "Replace the key everywhere" gives the machine a new data key and recovery key; the encrypted pools, the AI data and the settings copies move to it, and copies made before still open with the recovery key of before.

## v2.1.1 (2026-12-01)
### 🔧 A safer Kiboto OS, app updates with a way back, and groups of people

On Kiboto OS, settings in Kiboto's own data folder can no longer act with root's rights through
the file server, NFS, cloud drives, off-site backups or replication, and the remote access guide
puts only the family portal and share links on the internet. Rolling a share back to a snapshot,
compression, ZFS history, memory cards and a removed person's folder work there again. The
install image and the machine's start-up wear Kiboto's look, and new installs keep a copy of the
system before each update to start from if one goes wrong. Replace a drive now shows each drive's
model and serial, can erase a used drive first and repairs mdadm arrays too. Alerts tell you when
an app crashes or keeps restarting, when Docker stops answering and when the data disk is nearly
full. Apps can tell you about new versions, update by themselves or be left alone, and an
update keeps a copy of the app's folders and the version before for 7 days. People can be put in
groups that get a level on a shared folder at once. A locked-out administrator gets back in from
the console, backup runs, SFTP settings and the devices that get notifications are shown, and you
can add an app from a link. Activity, Power and every Settings page are easier to read, and the
hardware history loads again after a restart.

#### Before you upgrade

- Nothing to do. From this release on, Kiboto OS installs no version older than 2.1.1 as an update,
  because it fixes the system helper; starting the copy kept from before an update still works.

#### New

- Start from before an update: Kiboto OS installs from the install image now use a btrfs system disk. Before each Kiboto update and before Debian's packages change, the machine keeps a copy of its system (the newest five); if an update leaves it unable to start, choose "Kiboto: start from before an update" in the start menu. This machine shows the copies. Machines installed earlier (ext4) keep no copies.

- Kiboto OS install image and start-up in Kiboto's look: the USB stick's menu is Kiboto's (Debian's own entries under More options), Debian's installer shows Kiboto's banner and colours, the installed machine's start menu says Kiboto OS, a splash with Kib's face shows the first setup's steps, and the console shows Kiboto's mark with the address, pools, updates and SSH, and the first sign-in code while it waits.

- Alerts when an app crashes, keeps restarting or fails its health check, and when Docker stops answering (Notifications: An app crashes, keeps restarting or Docker stops answering).

- An alert when the disk with Kiboto's data (the system disk on Kiboto OS) is almost full, and when there is room again.

- Replace a drive: each drive shows its model and serial number, a used drive can be erased first (after its serial number is typed), mdadm arrays can be repaired too, and a notification says when the new drive is filled.

- Front screen: a start-up and shutdown animation, off by default: Kiboto's logo or your own from a GIF or animated PNG, with a preview and a button to play it on the screen.

#### Changes

- Activity → Right now: the processor, memory, drives and load as figures at the top, running jobs and the busiest apps side by side with bars, and the chart under Over time with plain names and sentence case.

- Shared folders: everything under the folder cards looks like them, with the small cards side by side, the new encrypted folder form in the app's own fields and one line per folder for moving old files to the slower drives.

- Backups & Recovery: the forms for a new copy and a two-way sync line their fields up in a panel, the settings file has two ordinary buttons instead of two bars across the page, and the table of what protects your data looks like the app backups table.

- Settings: fields, checkboxes, boxes and links that act as buttons look the same on every page; the invite and My alerts forms line up their fields; Security's checks read in plain words, the roles for two-step sign-in sit in columns and the first setup is an ordinary button.

- The Front panel switches (light and screen) are on top of the Hardware page instead of under About; About & Updates speaks plainly (Updates, Check now, Diagnostics for support) and no longer offers to "Revert to vedge"; Network puts the speed test first and the tools for a closer look in a row of their own, and its port list reads in plain words.

- Hardware opens on an Overview of this NAS (processor, memory, mainboard, graphics, AI chip, drives and the front panel switches), with tabs like Activity's for Fans, Front screen, LED bar and Copy button that show only when that hardware is found; the fan readings are small cards with plain names.

- Connections: single sign-on, directory sign-in, SNMP and the token form lay their fields out in columns at a readable width, every card has the same title size, and the tokens card says in plain words what a token is for.

- Hardware -> Fans: the hardware helper is a card of its own at the end of the tab and says plainly what it does; fan stop while the drives sleep is named so, with left and right fans spinning or stopped.

- Settings: every page in the current design. Inline colours, glows, capitals and monospace are gone (Kib's Advanced section most of all), states are drawn by the stylesheet, labels are in plain words in five languages, the bay map is readable, and the LED tab never opens onto an empty page.

- Dialogs and hardware cards in the current design: the app install dialog, the virtual machine window and dialogs, the container and stack dialogs and the fan, light bar and screen cards draw their states from the stylesheet, and their badges say Ready, Done or Waiting for the drives instead of capitals.

- About & Updates: the Kiboto card comes first with its technical details open; the diagnostics file also holds the app's own health, the last update, settings without secrets, backup jobs, the security check and whether update and app servers answer, with a README; the anonymous weekly report can now be turned on (off by default) and goes to kiboto.net.

- Appearance -> Desktop: the dock, screen saver and widgets settings in plain words and one layout; each section heading has its room, and the screen saver's first row is laid out properly again.

- Front screen: Kib can play when Kiboto starts and stops; at start-up he waits until Kiboto is ready, then finishes.

- Backups: "Recent runs" under the scheduled settings backups shows each run, its result with the reason, and how long it took.

- Notifications: see the devices that get your notifications and remove one, such as a lost phone.

- SFTP: set the port and whether people sign in with a password, a key or both; with passwords off, only keys sign in.

- Storage limits: at 90% of a person's limit, the person and the administrators are told, at most once a day and never by waking a sleeping disk.

- Locked out of the administrator account? `sudo kiboto reset-admin` on Kiboto OS (or `docker exec -it kiboto python -m backend.reset_admin`) prints a one-time password; --clear-2fa also turns off two-factor sign-in.

- Kiboto OS: you are told when Debian's daily security fixes fail to install, and when a restart would finish them; Kiboto still never restarts by itself.

- Add your own app: paste a link to a Compose file, an Unraid template or a CasaOS or Umbrel app; it joins the catalog as not reviewed and can be removed again.

- Apps: each app can tell you about new versions (the default), install them by itself, or not look; a daily check does what each app chose.

- App updates keep a copy of the app's folders first and keep the version before for 7 days: "Go back to the version before" in the app's menu.

- Kiboto OS: a switch on the Updates card turns Debian's own installs of security fixes on or off.

- Labels across the apps and windows are in sentence case.

- People: groups such as family or office, each given a level on a shared folder at once; a person's own level still wins, and network shares follow.

#### Fixes

- Firewall: apps in containers reach Kiboto again where the firewall is on (AI for apps, a tunnel app); other services of the machine stay closed to them.

- VM snapshot schedules keep only as many automatic snapshots as set; older ones were never removed.

- Encrypted pools: a new recovery key or a renamed pool stays locked to Secure Boot (PCR 7) when that lock was on.

- Install image: the second menu entry is named for what it does (an encrypted system disk; it builds no mirror), and an image with an offline folder waits for the network as the install still needs it.

- Remote access guide: uses this Kiboto's own port.

- Ransomware guard: on a new install its guard files are really placed, in every share on a drive that is awake, and shares made later get one too; an install that was already in use keeps them off until turned on. Before, the guard showed them on while no share had one.

- The Hardware button in the top bar shows again with Advanced off.

- Install image: on UEFI machines without boot entries or with read-only firmware variables, the installer no longer stops to ask where to put GRUB.

- Kiboto OS: settings in Kiboto's own data folder can no longer act with root's rights through the file server, NFS, cloud drives, off-site backups or replication; the remote access guide puts only the family portal and share links on the internet, never Kiboto's own page.

- AI Chips shows the GPU's clock and load on newer Intel graphics (xe driver), and Kib names the device its model really runs on.

- Overview: the status heading opens the list of things to look at; no marks and no repeated words in each line.

- Turning off UPS notifications also silences "UPS on battery" and "critical battery".

- Kiboto OS: Docker gets Debian's security fixes like the rest of the system, and the machine keeps its address when the install moves the network to systemd-networkd.

- Power: the live picture of mains, UPS battery and this NAS comes first, with your UPS beside what happens in a power cut; changing the connection is one click away, and restart and shut down come last.

- Hardware history and drive test results load again after a restart: the start-up database check no longer removes the history database's working files while it is in use.

- Activity → History shows its entries as soon as it opens, and the list fills the window's height instead of stopping at five entries.

- Kiboto OS: rolling a share back to a snapshot, making a share snapshot-ready, changing a share's compression, reading a ZFS pool's history, ejecting and rescanning memory cards, and handling a removed person's folder work again, now done by the system helper.

- Network: the port list's column for TCP or UDP is called Type in English.

- Hardware: a section opened straight from a link stays open on a machine without that hardware; only its tab is left out.

- Cloud drives take only the kinds Kiboto offers, without settings that run programs; notification tests check their addresses and follow no redirect; unpacking a zip file never writes outside the folder it unpacks into.

- Recycle Bins that only Windows or a Mac fill over the network now empty too: once a day, on awake disks only, as when a bin is opened.

- Sign-in accounts, icon buttons and wallpaper actions work with the keyboard and screen readers; the signed-in devices list no longer shows a made-up address; German says Sie throughout.

- A restored file or folder that was root's takes the owner of the folder it is restored into, and no restored file keeps a set-user-id or set-group-id bit, however deep it is.

- Kib: with Web on, a general question is answered from the web first, not from a film's subtitles or other files that happen to mention it; your files are still searched first when the question is about them, and when the web finds nothing.

- Appearance: Glass and Soft windows are see-through again (the panels inside them were solid), Solid is fully opaque, the background blur no longer applies twice and its slider is finer at the low end, and Fine-tune sits inside the Windows card.

- Front screen: the Kiboto logo animation was a still picture; the bar now fills, the eyes blink and the dot hops.

- Window glass: the tab strip at the top of settings pages, "Show advanced tools" and the Hardware panel follow the transparency chosen in Appearance; the tab strip runs from the sidebar to the window edge.

- Activity history on a phone reaches down to the bottom tabs instead of stopping halfway.

- SFTP: the password and key settings were saved but not followed; the dialog showed port 2222 whatever the port was.

- Dashboard: a drive's health is said in words on its tile (Likely to fail, Problem, Needs a look), not only shown by colour.

- Firewall card: a refused tick no longer stays ticked, and focus stays where it was after each change.

- Boot copies dialog: the "started from a copy" line is a notice, not an error; plain names and full sentences.

- VM snapshot schedule: if it can't be read, it says so instead of offering defaults that Save would write over it.

- UPS: after power came back before the NAS shut down, the PCs sharing the UPS were no longer told to shut down again.

- On phones, wide tables show that they scroll sideways.

## v2.1.0 (2026-11-29)

### Consumer App Bundles, Multi-Vendor Local AI, Encrypted ZFS & Resilient Kiboto OS

Kiboto 2.1 brings one-click consumer app bundles with automatic Pocket ID single sign-in,
guided VPN-free family sharing, multi-vendor GPU acceleration (Intel OpenVINO, NVIDIA CUDA,
and AMD ROCm) with multimodal vision and PDF OCR, OpenZFS native encryption with TPM 2.0
auto-unlock, live QEMU Guest Agent VM snapshots with automatic schedules, OS Boot Environments
and offline/mirrored ISO support, Kib splash artwork tools for the 640×172 front display, and a
calmer, significantly lighter desktop and Settings UI.

#### Before you upgrade

- **Ransomware guard canaries default on for new installs:** Fresh installations now enable
  zero-wake Linux `inotify` canary watches automatically. Existing installs keep their saved
  setting.
- **Calmer default desktop:** Technical desktop icons (Containers, Drive Health, Chassis) and
  host telemetry pills in the top bar are hidden unless **Advanced Mode** is enabled or an active
  alert fires. Turn on Advanced Mode in Settings at any time to restore them.
- **Firewall (Kiboto OS):** Unsolicited traffic arriving from Docker bridge interfaces
  (`docker0`, `br-*`) is now dropped before home-network rules, iSCSI (`3260/tcp`) is selectable
  for outside access, and WebDAV uses your configured port dynamically.
- **Kiboto OS minimum update floor:** The root updater floor (`LOWEST_VERSION`) is raised to
  `2.1.0` so machines cannot be downgraded to pre-hardened host-door releases.

#### New

- **Consumer app bundles & automatic Pocket ID SSO:** Four curated starter bundles (**Replace
  Google Photos**, **Home Cinema**, **Private Drive**, and **Protect Every Home PC**) appear at
  the top of **Get apps**, with automatic OIDC single sign-in wiring for Immich, Jellyfin,
  Nextcloud, and OpenCloud whenever Pocket ID is installed. All 194 built-in catalog images ship
  with refreshed pinned digests.
- **Zero-VPN family remote access wizard:** Guided preflight and setup in **Network → Remote
  Access** for sharing chosen apps with family over HTTPS via Tailscale Funnel or Cloudflare
  Tunnel without installing a VPN client on every device.
- **Multi-vendor local AI Pack & vision/OCR:** Automatic hardware detection and runtime profiles
  for **Intel OpenVINO**, **NVIDIA CUDA**, and **AMD ROCm** alongside CPU fallback, plus
  OpenAI/OVMS-compatible multimodal photo captioning and up to 24-page PDF OCR, 32K context
  budgets for `qwen3`/`gemma3`, and singleflight container wake locking.
- **Live VM snapshots & automatic schedules:** Opt-in live filesystem freeze/thaw via QEMU Guest
  Agent (`guest-fsfreeze-freeze`/`thaw`) around QMP `savevm` snapshots, plus per-VM hourly,
  daily, or weekly retention schedules managed directly inside the VM Snapshots modal.
- **Ransomware guard `inotify` watcher & Companion SMB freeze:** Sub-second Linux `inotify`
  canary tamper detection without waking sleeping drives, and automatic closing of writable SMB
  sessions on Companion freeze.
- **OpenZFS storage suite:** Native AES-256-GCM encrypted ZFS pools with 120-bit recovery keys,
  optional TPM 2.0 auto-unlock, and opt-in **Strict Secure Boot lock (PCR 7)** gated behind
  recovery-key confirmation; plus L2ARC cache, mirrored/single SLOG, and hot spare management,
  live/persistent ARC memory caps, pool/dataset tuning and SSD TRIM, dataset space & quota
  explorer, pool-wide snapshot explorer with hold protection, command/event history, feature
  flags, and live per-vdev `zpool iostat`.
- **Btrfs pool maintenance & subvolumes:** Space chunk breakdown, per-drive device I/O error
  counters, background filtered or full balance with live progress, and subvolume/snapshot/qgroup
  explorer.
- **Active sharing & network diagnostics:** Active SMB sessions and open-file disconnect, active
  NFS clients and kernel exports, interactive Ping/DNS diagnostics with reverse PTR and TCP
  fallback, listening TCP/UDP ports, routes & ARP/NDP neighbors, socket states, NIC offloads &
  rings (`ethtool`), Netfilter conntrack/SoftIRQ counters, and NIC bonding/bridge/VLAN health.
- **Kiboto OS: OS Boot Environments, mirrored boot & offline ISO:** New **OS Boot Environments**
  inspector on **System → This machine** for ZFS/Btrfs pre-upgrade snapshots and root resilience,
  mirrored LUKS preseed profile (`preseed-mirror-luks.cfg`), and `KIBOTO_OFFLINE_DIR` air-gapped
  ISO image bundling.
- **Kiboto OS: Host & hardware administration:** Confined user scripts via `kiboto-door`, NTP
  clock sync and custom time servers, core systemd services health/logs/safe restart, CPU power
  profiles (`powersave`/`balanced`/`performance`), boot profiler, failed units, host timers, cron
  auditor, active SSH logins, PCIe/USB/block/NVMe/RAID-DM/queue/IRQ/thermal/pressure/VM/sysctl/FD/
  `inotify`/ACPI/clocksource/hardware-security diagnostics grouped cleanly under a collapsible
  section on **System → This machine**.
- **Kib splash artwork & offline KBSA validation (`contrib/splash`, PR #74):** Community-contributed
  editable SVG scenes, four lossless 640×172 30 fps startup/shutdown KBSA assets, preview GIFs,
  bounded Python codec, and offline C11 validator (`kbsa_check.c`) laying the foundation for
  future front-panel boot/shutdown animations.

#### Performance, UX & Accessibility

- **~143 kB smaller English desktop boot:** Replaced the eager `en.js` locale fetch with compact
  `en-boot.js`, deferred mobile/tablet CSS into `responsive-lazy.css`, and lazy-loaded secondary
  window chunks (`184.9 kB` Brotli first-load, well under the `221 kB` budget).
- **50.8% smaller Settings initial markup:** Split seven heavy Settings panes into on-demand
  virtual chunks while keeping a single template source of truth.
- **Cleaner navigation & onboarding:** Relocated **This machine** out of Network into **System →
  This machine** (`#/machine` + Spotlight), consumerized the Setup Wizard with collapsed hardware
  details and alert preset chips, and overhauled the Settings dialog and responsive layouts.
- **Accessibility & i18n polish:** Burned the frontend unstyled `<button>` ratchet to `0`, added
  global `<dialog>` opener focus restoration, WCAG 2.4.1 skip-to-workspace link, `.kb-skeleton`
  shimmer primitives, WCAG 2.5.3 time-picker labels, translated 51 leaked English strings across
  `de`/`fr`/`es`/`zh`, and pruned 613 dead i18n keys.
- **Lower idle host overhead & leaner images:** Cached DRM sysfs paths and SQLite WAL pragmas,
  throttled idle telemetry polls, added SHA-256 read-back verification in `tier_mover`, and
  deduplicated Playwright/Node layers while dropping Playwright from `-core` images.

#### Security, Reliability & Fixes

- **Host-door & script isolation:** Applied `InaccessiblePaths` (`DATA_DIR`, `/run/kiboto-door`,
  Docker sockets) unconditionally to user scripts, bounded host-door concurrency, and added
  symlink-safe size rotation for `door-audit.log`.
- **SQLite, shutdown & redaction hardening:** Released SQLite write locks during blocking HTTP
  vision inference, added graceful shutdown WAL checkpointing, added `DATA_DIR` low-space
  warnings, sanitized all support-bundle sections, and closed all open CodeQL alerts (`0` open).
- **Spindown & data protection:** Eliminated HDD-waking `realpath()` calls in RAG standby/lookup
  paths, added standby-safe opportunistic short SMART checks, and hardened symlink traversal
  checks across encrypted folders, merged folders, ransomware canaries, and Recycle Bin.
- **Sharing, alerts, hardware & Kiboto OS fixes:** Fixed Windows Previous Versions on ZFS shares,
  guest write permissions on Kiboto OS shares, immediate SFTP/WebDAV password revocation,
  pre-restore UID collisions, multi-channel ntfy deduplication and non-ASCII titles, secret-key
  re-encryption for SNMP/DDNS/NUT/iSCSI/Home Assistant, Zettlab D4 dual-fan/bay/front-screen
  fixes, Spotlight photo search handoff, mobile disk-table CSS selectors, and `GET /api/auth/users-list`
  fallback field redaction.

## v2.0.8 (2026-11-26)
### 🛡️ Kiboto OS without root and on signed releases, with drive replacement and a move from the container

Kiboto OS, Kiboto on a machine of its own, moves towards leaving its preview. Kiboto itself now
runs as an ordinary user: only a small host service changes the machine, from a fixed list of
checked operations. The machine installs only versions the project's build service signed for a
release, never older than the lowest one the running release allows, and its install script
checks a version's signature before unpacking it. Debian's security fixes are installed by
themselves, the kernel included, and Kiboto never restarts the machine for them. SFTP, iSCSI
disks, replication, merged folders, the fan watchdog, a UPS on a USB cable and the front COPY
button now work there too, and a failed drive can be replaced from the app. The firewall can be
turned on, with the home network open and the outside reaching only what you tick. Every build is
installed as Kiboto OS in a fresh virtual machine before it is published, and every release from
its own install image. A new guide says which edition to choose and how to move from the
container to Kiboto OS with your pools and a settings backup. In the container nothing changes in
how you run Kiboto; there are many fixes, a moving Kib on the desktop, and fans that follow the
hottest drive.

Version 2.0.7 was not published: its install image did not start Kiboto's installer on machines
that start in BIOS mode. Its changes are all part of this release.

#### Before you upgrade

- **The image is now `ghcr.io/fr0styx/kiboto`.** Kiboto's own updater already moved to it. Where
  Unraid or your own Compose file does the updating, change the image name there; the old name
  keeps working until Kiboto 2.2.
- **Firewall (Kiboto OS):** the choice between "only devices at home" and "any address" is gone.
  Your home network reaches everything; the outside reaches only what you tick, and nothing is
  ticked at first. If you reached the machine from outside, tick what it needs.
- **Kiboto OS:** after this update the kernel takes Debian's security fixes by itself. The machine
  is never restarted for them: Updates says when a restart finishes one.

#### New

- Replace a drive from the app (Kiboto OS, and Kiboto on plain Linux): on a ZFS or btrfs pool that keeps a second copy, Storage offers "Replace a drive". Choose the drive to replace and an empty one at least as large; the pool rebuilds onto it while it stays in use, and the dialog shows how far it is.

- Kiboto OS: merged folders and data tiering work (off until you turn them on for a shared folder). Making the merge, the nightly move to the slower pool and the watch on which files are opened run in the machine's root service or under Kiboto's own user with only the rights they need.

- Kiboto OS: replication to another machine over SSH works. It signs in with a key of its own, which the job form shows so you can add it to the user on the other machine; the other machine's identity is remembered the first time.

- Kiboto OS: the fan watchdog works there too. If Kiboto stops answering while it controls the fans, the machine's root service puts them in their safe state. It does nothing while fan control is off, the default.

- Kiboto OS: a UPS on a USB cable can be read without root, so battery backup works there too (not yet tried with a real UPS on Kiboto OS).

- Kiboto lists the third-party software it bundles and its licences at /third-party-licences.txt, and the install image says which Debian image it is made from and where Debian publishes its sources.

- For a machine of its own: the install guide says what is promised during the beta, the security policy covers such a machine, and scripts/hardware_report.sh lists what a machine is made of (read-only, without serial numbers) for reports of hardware that works.

- Kib's face now floats in a corner of the desktop: click it to ask Kib, without going through Settings.

- Appearance: a By sunset mode (light by day where the NAS is), Match my wallpaper (the accent follows your wallpaper), and the sign-in screen shows the look of the person signing in on this browser.

- Hardware opens with what the temperatures and fans are doing now, in words, and the Overview shows a Cooling tile on machines whose fans Kiboto drives.

- The installed app: long-press its icon for Files, Ask Kib, Drive health and Settings; the icon shows how many notifications are unread; when Kiboto can't be reached, a page in your language says so and opens Kiboto again by itself once it answers.

- Family portal (off until you turn it on, in Away from home): family members who can't install Tailscale open their own files and photos in a browser from anywhere, signed in with a passkey made from a one-time join link. Nothing else of the NAS is reachable there.

- The Hardware button is back in the top bar for the people who may change the hardware. It opens a panel with a tab for each kind of hardware the machine has (cooling and fans, lights, front screen, card copies), with the same controls as the Hardware page.

- A feature list by edition (docs/FEATURES.md): what Kiboto Companion beside another NAS system, Kiboto Companion on plain Linux and Kiboto OS can each do today, and what is not there yet.

- Kiboto OS: the firewall can be turned on (Settings, Security). When it is on, your home network reaches everything on the machine and the outside reaches only what you tick, apps included. It is off until you turn it on.

- Zettlab D4: the front light bar works (it is on the board's serial port /dev/ttyS7, which the container needs). Its effects work, without the rainbow: that bar keeps each effect in its own memory, so Kiboto writes it only when the effect changes.

- Kiboto OS: SFTP works. It runs as a service of the machine under Kiboto's own user, never as root, and what arrives over SFTP can be changed over the network share too.

- Kiboto OS: iSCSI disks work. The machine's root service checks each disk before it serves it and writes the service's settings itself, so nothing Kiboto's web service writes is run as root.

- Kiboto OS: replication works between the machine's own pools (ZFS or btrfs snapshots, only what changed after the first copy). Copies to another machine over SSH are not available on Kiboto OS yet.

- Kiboto OS on a Zettlab D6 or D8: the front COPY button works (it copies the card, or turns the front screen's page, as set).

#### Changes

- Kiboto OS installs Debian 13's own ZFS (2.3) instead of the newer one from Debian's backports, and new ZFS pools are limited to ZFS 2.3's features, so a pool opens on any Debian 13 and on every later ZFS. A machine installed by an earlier version keeps its ZFS.

- About says when Kiboto's container was started from the image's old name (ghcr.io/fr0styx/zettnas-toolkit), which Kiboto 2.2 stops publishing, and what to change in Unraid's template or your Compose file.

- On a machine of its own, a separate system service (the host door) now changes the machine's name, time zone, clock and SSH setting for Kiboto, from a fixed list of operations: the first step towards Kiboto's web service running without full system rights (docs/adr/0006-web-without-root.md).

- Kib on the desktop is now a small moving character, the Kiboto mark with Kib's eyes, that perks up when you point at it; Kib's window is no longer see-through.

- On a phone, messages such as "Last sign-in" now appear at the top of the screen, under the top bar.

- The Kib page in Settings starts with Kib itself: its face, its name, what it does and Open Kib. Each Settings page shows its own icon in the title bar.

- Ask Kib looks like the rest of Kiboto: the theme's colours and buttons, and Kib greets an empty conversation.

- The Kib window now has the same colours and toolbar as the other app windows.

- Fans: Quiet, Balanced and Performance now follow the temperature of the hottest drive on a curve (Balanced is the recommended one), and fan stop while every drive sleeps works in each of them. Custom keeps your own curve; Full stays fixed.

- Hardware is one page: cooling, fans, lights, front screen and card copies one under the other, without tabs or the slide-out drawer.

- While a hard drive spins, the disk fans never run below a safety floor: lowest speed up to 45 °C, full speed at 52 °C, in every fan mode and under your own curve. Fans can still stop while every drive sleeps (Zero RPM).

- The Hardware page's Cooling list says when a spinning drive has no temperature reading and when that runs the fans at full speed. Drives show as too hot from 52 °C, where the fans reach full speed.

- Kiboto OS has a guide of its own: what hardware it runs on, writing and checking the USB stick, the first sign-in, updates and what to do with a new system disk.

- The Yak themes are gone: the hidden desktop theme with its top-bar button, and the Yak Bronze front-screen theme. Anyone who had one chosen gets the default look.

- The Hardware panel looks like the drawer it replaces again, with its header and tab bar, and its status follows the live readings.

- The hardware cards look alike again: Card copies and the other sections get their labels and descriptions back, Quieter at night matches the other cards, and the Front light and Front screen switches say what they turn on or off.

- The test suite also runs on Debian 13's own Python, the one Kiboto OS uses, before anything is published.

- The opt-in health report (off by default) now also says which edition is running: Kiboto OS or the container. The card shows the exact report before you turn it on, as before.

- Firewall: the choice "only devices at home" or "any address" is gone. The home network always reaches everything; the ticks say what the outside may reach, and nothing is ticked at first.

- The compose files, the Unraid templates and the guides now use the image name `ghcr.io/fr0styx/kiboto`. The old name keeps working until Kiboto 2.2; where Unraid or your own Compose file does the updating, change the image name there before then.

- The guides name the two editions, Kiboto Companion (the container) and Kiboto OS, and call the connection to Unraid's or TrueNAS's API "the API link" instead of "companion mode".

- Every build is now installed as Kiboto OS in a fresh Debian 13 virtual machine, and checked before and after a restart, before it is signed or published.

- Releases: Stable now takes only an image signed for that exact version, and the update test fails instead of passing when it could not try enough older versions.

- Kiboto OS: the machine stays on Debian 13. apt no longer installs packages of another Debian release, since a move to Debian 14 would stop Kiboto; KIBOTO_KEEP_DEBIAN=0 allows it.

- About says which edition is running: Kiboto OS or Kiboto Companion.

- The list of third-party software in the image (/third-party-licences.txt) now also names its Debian packages, where their source is published, and the offer of GPL source code.

#### Fixes

- Kiboto OS install image: on a machine that starts in BIOS mode, "Install Kiboto" now starts by itself after ten seconds. Before, Debian's own graphical installer or its speech installer started instead. Machines that start in UEFI mode were not affected.

- Kiboto OS: after restoring a settings backup made in the container, shared folders are pointed at the pool that holds them, and each person's shares open again once they have signed in.

- Releases now carry the install image: it was built, but saved in a folder that was removed before the upload, so v2.0.6 went out without it.

- On a machine of its own, an update now also installs the system tools the new version needs, such as the one drive sleep uses.

- "Allow changes" on a storage pool brought in from another system no longer fails with "pool is busy" when it is pressed right after the pool was opened.

- On a machine of its own, Macs now find its Time Machine folders by themselves; they were never announced there.

- Copying a folder from a Mac onto one of Kiboto's own shared folders no longer fails with "you don't have permission": the new folder was made, then nothing could be put in it. Folders a Mac made before this fix may need their permissions set again.

- A Time Machine folder can no longer be given a size limit larger than its storage pool (Time Machine filled the whole pool first), and a new Time Machine folder no longer gets automatic snapshots, which would have kept the old backups Time Machine deletes.

- Kib's window looks like the other app windows: the wallpaper no longer shows through it.

- Importing a pool by a name no drive carries no longer leaves a locked, empty folder in the storage folder.

- On a phone, messages such as "Last sign-in" are no longer half hidden under the tab bar.

- A NAS with several network ports is found by its name on each of its networks, not only on the main one.

- An update now refuses a download that came out damaged (empty files after a power cut), removes it so the next try downloads it again, and goes back at once when the new version cannot start, instead of after four minutes.

- When the security chip is busy for a moment while the machine starts, the AI index now opens a minute later instead of staying shut until Kiboto restarts.

- Answers in the Kib window are laid out as intended again: small photo previews, the model and time on one line, in the window colours. New chat titles keep your words as typed.

- On a machine Kiboto runs, a network card moved to another slot keeps its fixed address: the port keeps its name.

- Fans: a short spike of processor heat no longer sends the disk fans to full speed for half a minute, and fan stop no longer switches the fans on and off every minute or two when NVMe drives are near their limit.

- The Hardware page fits a phone: the screen theme buttons stay on the screen, sliders and size buttons are easier to tap, and the card copies table shows that it scrolls sideways.

- On machines whose front screen runs through the graphics driver, Kiboto no longer makes the kernel log graphics-memory warnings each time it starts a helper process.

- A spinning drive whose temperature can't be read for 3 minutes now runs the disk fans at full speed and sends a notification, instead of counting as cool. Idle drives no longer lose their temperature between reads.

- Escape closes only what is on top: with a window above the notification centre it no longer closes both, and with the notification centre in front it no longer closes the window underneath.

- Kiboto notices within a minute when a hard drive goes to sleep or wakes up, instead of up to half an hour later, so the fans stop sooner when every drive sleeps (Zero RPM).

- The processor counts as too hot 15 °C under the limit it is made for (95 °C for a chip made for 110 °C), not at a fixed 80 °C, so the fans no longer race and alerts no longer pile up while the processor is merely busy.

- Kib's settings say when Docker can't be reached, instead of failing to load the AI pack card.

- The list of folders Kib has indexed shows them again; it was always empty.

- Light mode: the front screen's preview stays readable, and its card, theme buttons and Kib's Clear All have enough contrast. The metrics page's time range and device strip work with a keyboard and screen reader.

- A fresh install on a machine of its own starts again and shows the code for the first sign-in on the machine's screen and in its SSH greeting; with Kiboto running without root, neither worked.

- On a machine of its own, bringing the settings back from the pools after a new system disk works again: the pools come back and Kiboto restarts by itself. The install stops at once on a machine with Secure Boot on and says what to change, instead of failing after a quarter of an hour.

- A fresh install no longer warns that the password is "admin" while it waits for the first sign-in.

- Kiboto OS from the USB stick: when the install on the first start stops (no network, for example), the screen says why, and restarting the machine tries again instead of refusing it as already set up. The sign-in code shows on the screen without pressing a key.

- No more "app data on a spinning disk" notification for virtual machine disks, or on Kiboto OS, where the data folder belongs on the system disk.

- Indexing a scanned PDF no longer adds an ignored error to Diagnostics.

- Kiboto OS: the first start no longer shows a ZFS failure or a screenful of virtual-machine messages over the sign-in code, and a failed first start gives advice that fits the reason.

- Kiboto OS: fresh installs from the main branch stopped at "Unable to locate package zfs-dkms"; fixed. The first start also waits for the network, and an unreachable package server is now named as such.

- Kiboto OS: when the first start finishes, the sign-in code is drawn again at the bottom of the screen, below the install's last message.

- Zettlab D4 and other ARM boards: fans the kernel already controls are left to it and both are shown, the storage pool is no longer counted twice, the Mali GPU and Rockchip NPU are named correctly, and KIBOTO_OBSERVER_ADAPTER=generic works as documented.

- Card copies: the default folder is the storage pool on every kind of host, a card formatted on a Mac copies from its photos partition, videos land in the right date folder, and only photos, videos and their side files are copied. The Generate button for API tokens works again.

- Zettlab D4: the front COPY button starts a card copy.

- The Hardware panel shows every section with its controls, and the dock no longer covers it on a tablet or phone.

- The Hardware panel no longer shows a tab's name twice.

- Kiboto OS: the power schedule can be turned on (the wake-up clock is now set through the root service).

- Kiboto OS: iSCSI, SFTP, replication and merged folders now say they are not available there yet, instead of failing with a misleading reason; SFTP no longer shows "running" when nothing is listening.

- Install image: a first start that stopped late (after Kiboto was set up but before it answered) is tried again at the next start.

- A release can no longer look complete when its Kiboto OS install image is missing (v2.0.6 had none): the release job now checks the release for it.

- Kiboto OS: the Edge update channel is no longer offered there, because such a machine installs only releases and Edge was always refused.

- Firewall: the switch now looks on when the firewall is on.

- Guides: the image sizes, where the first-time password is kept, the arm64 testing, ZettOS and the list of systems Kiboto runs on now match what Kiboto does.

- Kiboto OS: an update now also removes the Python environments no kept version uses (about 460 MB each).

- Kiboto OS: an update now removes Kiboto's old images from Docker (about 1.9 GB each), and the install no longer keeps the image it copied Kiboto out of.

#### Security

- Kiboto OS: the nightly mover of a merged folder no longer follows a link put in a share while it moves a file, so it can never copy a system file into the share or hand a system folder to someone.

- Kiboto OS: making or removing an iSCSI disk's file no longer follows a link put in a shared folder, so it can never create or delete a file outside the storage folder.

- On a machine of its own, failed sign-ins to shared folders over the network now count like web sign-ins: 20 in 15 minutes block the address for an hour, and they show under History, Sign-ins.

- On a machine of its own, Kiboto installs only release versions, and a release is signed only after the project owner approves it, so a change pushed to the main branch alone can no longer reach those machines.

- Pool names sent to the storage and snapshot settings are checked the same way everywhere: a name, never a path.

- On a machine Kiboto runs, Kiboto itself now runs without root by default; only its small host service changes the machine, from a fixed list of checked operations.

- Each release lists the checksums of install.sh and the install image, signed by the project's build service, and the install guide shows how to check a download.

- Bringing storage pools back at start checks each pool record before acting on it as root, so a changed record cannot mount a pool over a system folder or with unsafe options.

- Kiboto OS: the root service no longer acts on unchecked files in the web process's folder (the network trial record, a snapshot's file list, its own log), which could have let a fault in the web process become root.

- Kiboto OS: updates always check the image's signature there; the UPDATE_SIGNATURES setting can no longer switch that off on a machine that takes only releases.

- Kiboto OS: an update no longer installs a version older than the lowest one the running release allows, read from the downloaded image itself. Revert to a version kept on the machine still works.

- The light bar no longer sends an error's internal text to the page, and the root service's audit log is no longer readable by every user of the machine.

- Kiboto OS from the USB image: the first sign-in to Kiboto turns password sign-in over SSH off (keys keep working; Network, This machine has the switch to turn it back on), and the firewall starts on, with the home network open and nothing open to the outside.

- Kiboto OS's install script checks the signature of a version it does not name (`--image`) with its own pinned copy of cosign before anything of that version is unpacked. Before, the check ran the code of the version being installed.

- Kiboto OS installs Debian's security fixes by itself every day, the kernel included, and never restarts the machine for them: Updates says when a restart finishes one. A new kernel starts only once ZFS is built for it; until then the machine keeps starting the kernel it runs, and Updates names the kernel that waits. ZFS and Docker still move only to versions a Kiboto release was tested with. KIBOTO_SECURITY_UPDATES=0 turns the automatic fixes off.

## v2.0.6 (2026-11-23)
### 🖥️ Kiboto on a machine of its own (preview), with its settings kept safe on every pool

A first preview of Kiboto as a machine's own system: an install script, or Kiboto's own install
image, turns a fresh Debian 13 into a NAS that Kiboto runs as its service, with no container. It
serves shared folders with the machine's own file servers, is found by name, sets its own network,
updates itself and goes back when an update fails, and holds the kernel, ZFS and Docker at the
versions it was tested with. Shared folders, home folders, apps and virtual machines live on the
pools, never on the system disk, and an encrypted copy of the settings on every pool brings the
same Kiboto back on a new system disk. Storage pools are tested with the real tools on every
change, a pool from another system opens read-only first, and spinning drives can sleep after a
time you choose. On Unraid and in a container, Kiboto works as before, with many fixes.

#### Before you upgrade

- **Nothing to do for most installs.** Everything for a machine of its own is a preview, and
  drive sleep is off until you turn it on.
- **New storage pools are ZFS, btrfs or ext4.** XFS is no longer offered for new pools; XFS drives
  you already have are still read and shown.
- **A storage pool from another system** is opened read-only first. Choose **Allow changes** once
  you have checked it.
- **Kiboto's own file server:** each person now signs in to their private folder as a system
  account of their own. Shared folders and existing NFS exports keep their settings.

#### Changes

- Keyboard: while a window is open, the Tab key moves only through the windows, the top bar and the dock, not the desktop's icons and widgets behind them. The desktop comes back when no window is open; you can still click it beside a window.

- NFS on Kiboto's own file server: a new export lets the Linux computers it names write as the file server does, so what they save can be changed over SMB and the other way round. Existing exports keep their settings; the other choices stay on the folder's NFS settings.

- Kiboto's own file server: each person signs in to their private folder as a system account of their own, and what they save there is theirs on disk. Shared folders work as before. Nothing changes on Unraid.

- Files suggests the folders this server really has when you type a path, and the folder picker opens on its main folder, on Unraid and on any other system.

- Storage no longer has a "Destroy" button on a pool. It only disconnected the pool, while its question said the data would be lost. "Safely eject" disconnects a pool and "Delete and erase drives" deletes one.

- A new storage pool is ZFS, btrfs or ext4. XFS is no longer offered for new pools; XFS drives you already have are still read and shown.

- Storage pools are now also tested with the real tools on every change: a pool of each kind is made, checked, ejected, imported, lost and deleted on pretend drives.

- A storage pool from another system is now opened read-only first, so nothing on it changes until you choose "Allow changes". If the pool was last used by another system, Kiboto says what importing it risks and asks before it goes on.

- **Apps on a machine of its own keep their data on a pool (preview)**: on a Debian machine set up for Kiboto, apps store their data on the first pool instead of the system disk, so a failed system disk no longer takes it with it.

- **Setup of a machine of its own looks for the Kiboto before (preview)**: on a fresh install the first-run wizard offers to look on the machine's drives for the settings of the Kiboto that was there before, next to the recovery kit.

- **The install script for a machine of its own checks the signature (preview)**: it installs a version only when Kiboto's own build service signed it; anything else is taken out again and nothing changes.

- **Network settings also on a Debian installed with Debian's own installer (preview)**: the install script moves such a machine's network to systemd-networkd, so Kiboto can change its address. If the machine cannot reach its router afterwards, it goes back to its old settings by itself.

- On a machine set up for Kiboto, shared folders live only on pools: the system disk is no longer listed as a pool, a new shared folder goes on the first pool, and the first pool gets the starting "storage" folder.

- Setup on a machine set up for Kiboto asks for a storage pool before the first shared folder, a folder left on the system disk says its files are at risk, and This machine shows the system disk's space.

- On a machine set up for Kiboto, people's home folders are made on the first pool instead of the system disk; home folders that were never used move there once a pool exists.

- On a machine set up for Kiboto, new virtual machines and downloaded installer images are kept on the first pool instead of the system disk.

- Machines set up for Kiboto may move to Linux 6.12.118, tested with ZFS 2.4.4 and Docker 26.1.5.

#### Fixes

- A person with a storage limit could go over it by sending several files at once. Files still arriving now count against the limit.

- The install guide and the Unraid template said the first password is shown in the container log. It is not: it is saved as a file only root can read, and the guide now says so. SECURITY.md names 2.0 as the supported version.

- Deleting or bringing back a snapshot no longer says it worked when the file system's tool is missing or failed, and a restore that fails puts the folder back as it was.

- An install that has no NFS server no longer shows a folder as shared over NFS. The NFS box in the new-folder dialog is greyed out there and says why, and a folder that already had NFS turned on shows it as not running.

- On a system where Kiboto makes the storage pools itself, a btrfs or ext4 pool is now listed after it is made, mounted again after a restart, and shown as "Not found", with an alert, when its drives are away. While a pool is away nothing can be written into its empty folder, and a btrfs mirror that lost a drive comes up read-only so its files stay readable.

- An ext4 pool that Kiboto made can now be deleted with "Delete and erase drives", and after a ZFS pool is deleted its drives read as empty. A ZFS pool with parity (raidz) shows the space you can really store, and the main storage pool lists only the drives it is on.

- On systems with an older Linux kernel, a setting saved twice within a few thousandths of a second could be read back in its first form for a moment. Kiboto now notices such a change every time.

- Installing an app from the catalog failed with "invalid reference format" on systems with Docker 26 (Debian 13 and others). Apps now install there too.

- On a machine of its own, Kiboto can reach the apps it works with (its AI servers, the office suite, the camera recorder) by name, as it does inside a container.

- **Kiboto in a virtual machine no longer takes every drive for asleep**: virtual disks answered the "are you asleep?" question with nonsense, so file listings and the AI index waited for drives that were awake.

- **Going back to the previous version works on a machine of its own (preview)**: it switches back to the version before the last update, with the data as it was then. A failed download of an update now says why instead of "Something went wrong".

- **A shared folder whose pool is away says so**: instead of an empty folder with the system disk's space, its card names the pool that is missing and says nothing in it is lost.

- **The first administrator's home folder outside Unraid**: it pointed at Unraid's folder on every system; it is now in the storage folder of this install, like everyone else's.

- **SFTP stays on**: every restart or update of Kiboto turned SFTP off, and it stayed off. It now keeps serving, and comes back by itself after a restart.

- **SFTP sign-in with a key works**: a key added to an SFTP account was never accepted; only passwords worked.

- **A btrfs pool that lost a drive says which**: it said it needed attention while every drive read OK; the missing drive is now named.

- **Apps on a machine of its own named like "cafe" or "bead"**: with such a name, some apps passed for Kiboto itself and could not be updated or removed.

- Nextcloud's Kiboto sign-in is set up with Kiboto's real address again, and on a machine of its own apps and the AI pack reach Kiboto too.

- On a machine of its own, a NAS named like the start of a container id no longer makes Kiboto mistake an app's container for itself.

- On a machine of its own, the malware scan and family sign-in can be turned on (they stopped with "Docker didn't answer").

- On a machine set up for Kiboto, snapshots work for shared folders on its btrfs and ZFS pools, and a folder on an ext4 pool says it keeps no snapshots.

- On a machine set up for Kiboto, the AI pages no longer wait about 25 seconds when no AI runtime is installed.

- A machine set up for Kiboto can still be reached after its network card moved to another slot or was replaced: the port gets an address by DHCP.

- After a system disk was replaced, "Look on the drives" now finds the settings copy on ZFS pools too (it found only the ones on btrfs and ext4).

#### Security

- Apps, Docker clean-up: deleting unused volumes now asks for a confirmation that Kiboto checks itself, so it can't happen without your say-so.

- Virtual machines: a disk, an installer image or a shared folder can no longer reach Kiboto's own data (its people and keys) through the storage path.

- Snapshots: a pool name sent to the snapshot pages can no longer point outside the storage folder.

- On a machine of its own, a username starting with a dash no longer reaches the machine's account tools, and the first-time sign-in code on its screen is readable only by the system.

#### New

- Eight more apps in Get apps, each tried on a real install: Homarr (a start page), Speedtest Tracker (your internet speed over time), Gatus (a status page), Monica (the people in your life), Lychee (a photo gallery), HortusFox (plant care), Zipline (file and screenshot sharing), and rsync over SSH, a place other computers can back up to with rsync. 184 apps in all.

- A first step towards Kiboto on a machine of its own: an install script turns a fresh Debian 13 into a machine that Kiboto runs as its service, without a container. Storage pools are mounted before apps start. This is for trying in a virtual machine, not yet for real data.

- On a machine of its own, Kiboto now serves shared folders with the machine's own file servers: people sign in over the network with their own password, and folders shared over NFS are served by the system itself.

- On a machine of its own, Kiboto shows a setup code on the machine's screen (and when you sign in to it over SSH). You sign in with that code the first time and choose your own password. The sign-in page now says where the first password is found, on every kind of install.

- On a machine of its own, Kiboto can now update itself: the new version is made ready beside the running one, and if it does not start properly Kiboto goes back to the version before, with your settings as they were.

- **Kiboto on a machine of its own (preview)**: the install script for a fresh Debian 13 now takes Kiboto from a published release, named by its digest, and every release from here on carries its own `install.sh`. The install guide says what it sets up, what it changes on the machine and what is not there yet.

- **A machine of its own is found by name (preview)**: on a Debian machine set up for Kiboto, the NAS answers to `name.local` and is listed in Finder and under Network in Windows from the first start, with no helper container. The machine's own host name and time zone follow what you choose in Kiboto.

- **This machine (preview)**: on a Debian machine set up for Kiboto, Network shows what the machine is called, its time zone, whether its clock is set from the internet, and a switch for signing in to its command line over the network (SSH). Turning SSH on asks first.

- **Network settings on a machine of its own (preview)**: on a Debian machine set up for Kiboto you can give the machine a fixed address or let the router choose, and set its DNS servers, from Network. New settings are tried for 60 seconds: keep them from the page, or by opening Kiboto at its new address through the link shown. If nobody does, the machine goes back to the settings from before by itself, so a wrong address locks nobody out.

- **A machine of its own keeps your AI data encrypted by itself (preview)**: on a Debian machine set up for Kiboto, the AI chats and the search index are always encrypted. The machine makes the key at its first start and seals it to its security chip (TPM), or to its system disk where there is no chip. Security has a new **Recovery key** card: write the key down once, and it opens the AI data again after a repair or when the machine is set up again.

- **Your settings survive a dead system disk (preview)**: on a Debian machine set up for Kiboto, an encrypted copy of Kiboto's settings is kept on every pool, written at most once a day and never by waking a sleeping pool. Backup shows when each pool got its copy.

- **A new system disk, the same Kiboto (preview)**: on a Debian machine set up for Kiboto, Backup can look on the drives for the settings of the Kiboto before and bring them back with its recovery key: people, passwords, shared folders, pools and the AI chats. Pools are only read while looking.

- **Apps come back with the settings (preview)**: after the settings of a machine of its own are brought back from its pools, its apps start again by themselves. An app that needs access to the machine itself waits for your OK and is named in the activity log.

- **Kernel, ZFS and Docker on a machine of its own (preview)**: Updates shows the three held packages and brings them to the versions this Kiboto was tested with, never past them. ZFS is checked to be built for a new kernel before a restart is suggested, and apps keep running while Docker is updated.

- **Virtual machines on your home network (preview)**: on a Debian machine set up for Kiboto, Network, This machine has a switch that puts virtual machines on the home network, each with its own address. It is tried for 60 seconds like any network change, and goes back by itself if this page stops working.

- **Disks for other computers (iSCSI) on a machine of its own (preview)**: on a Debian machine set up for Kiboto, iSCSI runs as a service of the machine. Tried with a real initiator: the disk was found, signed in with its user and password, and used as a drive.

- **Data tiering on a machine of its own (preview)**: on a Debian machine set up for Kiboto, a shared folder can show two pools as one, so old files move to the slower pool and stay in the same folder. It keeps working while Kiboto restarts.

- **Kiboto's own install image (preview)**: a build script turns Debian 13's official installer into Kiboto's install image. It asks two things only, which disk becomes the system disk and a root password, touches no other disk, and Kiboto installs itself at the first start.

- **Every release carries Kiboto's install image (preview)**: built from Debian's official installer, checked against Debian's signing key.

- On a machine set up for Kiboto, plugged-in USB disks are listed on the Backup page with Use this disk and Eject, so backups to a USB disk and the camera import work there.

- On a machine Kiboto runs, the Power page can let spinning hard drives sleep after 10 minutes to 3 hours with nothing to do (off by default). A drive that is already asleep is never woken to set it.

## v2.0.5 (2026-11-20)
### 🏡 A second NAS that can take over, files you can change over the network, and 176 tested apps

A second NAS can now stand in for the first: the two pair over an encrypted link, the second keeps a
sealed copy of the people and settings and the folders you tick, warns when it falls behind, and
can take over the people, the name, the backups and the apps when the first is gone. Scheduled
scripts, a check for new drives, iSCSI disks for other computers and moving old files to slower
drives arrive, each off until you turn it on. What you make in Files, receive over WebDAV or SFTP,
or bring from the cloud now belongs to the folder it lands in, so it can be changed over the
network share; Kiboto's own file server is reloaded instead of restarted, and its shared and
private folders can be written over the network. Files can no longer rename or delete the
system's folders, and sync, tidy-up, unzip and copy stay inside your shared folders. Kib answers
about the NAS in five languages from its real readings. The catalog has 176 apps, every one
installed again on a real engine for this release.

#### Before you upgrade

- **Nothing to do for most installs.** Scheduled scripts, iSCSI, moving old files to slower drives,
  the new-drive check and the second NAS are all off until you turn them on.
- **Files Kiboto made in your shared folders with an earlier version** still belong to the system.
  To hand them to the folder's people, open the folder's details in Files, **Permissions**, **Give to
  this folder's people**. It reads the whole folder, so it wakes the drives it is on.
- **Apps such as Radarr, Sonarr or qBittorrent** installed earlier whose own downloads or media
  folder is not a shared folder: install them again over their data (**Stop & replace**) so the app
  can write to that folder.
- **Linux install with Kiboto's own file server:** take the new `docker-compose.linux.yml` for the
  right workgroup on Windows PCs and for folders that move old files to slower drives.

#### Fixes

- **Kib makes up no CPU numbers**: in the first seconds after a start, before the first reading, Kib answered
  "8.5 % at 42 °C", and an idle CPU at 0 % was reported as 8.5 %. It now says the CPU has not been read yet.

- **The NAS's name follows its address**: when the router gave the NAS a new address, `kiboto.local` kept
  pointing at the old one until the name service was restarted. It now notices within a minute and announces
  the new address. Started before the network is up (after a power cut the NAS is often faster than the
  router), it waits for an address instead of stopping with an error.

- **Kib does not call an empty pool healthy**: a pool that reports no size (an empty slot, or one that is not
  mounted) was described to Kib as "healthy, 0.0 GB free". Kib is now told that it has no size.

- **Labels of deleted files**: a file you deleted stayed in its colour's list, and the count in the sidebar
  kept it. The label now goes into the Recycle Bin with the file, comes back when you restore it, and is
  forgotten once the bin lets the file go.

- **Redfish reports a failing drive**: on the Redfish monitoring API every drive read as healthy and 0 bytes
  in size, a failing one too, so a monitoring tool watching it would never have raised an alarm. Drives now
  report their real health (and the array its worst drive), their size, and whether they are an SSD.

- **Redfish tells one NAS from another, and names the machine it runs on**: every Kiboto answered with the same
  system ID, said it was made by Zettlab whatever the hardware, and called the D6 Ultra a rack-mount. Each
  install now has its own ID, the maker and model come from the machine itself, and the chassis reports its
  worst drive's health.

- **The top bar on a phone or tablet**: the account button, the jobs button, the language list and the settings
  button nearly filled the bar from edge to edge, each with its own shape. They are now the same height with
  the same corners and a margin above and below; the area that answers a finger is as large as before.

- **On a phone: the File Explorer's buttons stay on one row**. The last button ("…") sat alone on a line of
  its own on some phones. The buttons now share the row.

- **On a phone: Alerts opens the history right away**, with what is new and unread on top. It used to open a
  page with one more button to tap. What needs attention is on Home.

- **On a phone: the bottom bar shows where you are**. Every icon was in the accent colour, so the current tab
  stood out by its word alone, and while a page was loading the bar jumped back to Home. Now only the current
  tab is coloured, with a line above it, from the moment you tap it.

- **On a phone: the File Explorer's path sits next to its title**. The path had a row of its own under the
  search box. It is now in the title row, where the folder's name used to be repeated, so the file list starts
  one row higher. Tapping a part of the path still goes there.

- Apps on a phone: each app is a short card with its name, its state, one button (Open, Start or Resume) and the menu. With the Docker details there is one more line for the load and the ports. The list no longer runs off the side of the screen, and the Docker details switch stays in view.

- Replacing the install's secret key (Security) no longer ends the pairing of two NAS boxes: the link's key is sealed again with the new one.

- The card for a second NAS showed the word "null" where a part of it was not drawn.

- A label on a file that was deleted over the network, outside the File Explorer, stayed for good. It now goes the next time its folder is opened.

- On a phone, an app's card showed dark bands behind its name after it was touched.

- A first NAS that holds its name back for a second NAS said "Starting" under Find this NAS by name; it now says that the name is held back.

- On a phone, the buttons of a shared folder ran into each other, and the Security check squeezed each finding's text into a column one word wide. Both now use the full width.

- On a phone, the forms for a new virtual machine and a new shared folder show one field per row; in two columns their choices were cut off.

- On a tablet held upright, windows opened a little wider than the screen, so the close button was cut off, and the top bar's last button was cut in half. Both fit now. The count on the chosen Apps filter is easier to read.

- **A second NAS fetches large folders in one go.** The first NAS allowed the second one 240 requests a minute, and a folder fetch is one request for every file, so the first fetch of a folder with more than a few hundred files was refused part-way and caught up only over the following nights. Messages from the paired box are no longer held back; only messages that cannot be read are limited (30 a minute for each address). A second NAS paired with a first one on an older version waits and asks again instead of giving up.

- **Second NAS: a first NAS whose Docker is stopped no longer wipes the list of its apps.** It now says that Docker does not answer, and the second NAS keeps the set-ups it was told before. The list of the first NAS's apps also no longer fails on a box without Docker.

- **Second NAS: folders made by a fetch can be used by the folder's people.** A folder the fetch created inside a kept shared folder belonged to the system and was writable by nobody else, so after a takeover people could open the files in it and not add, rename or delete any. Such folders now get the shared folder's own owner and rights.

- **Nightly jobs are no longer skipped now and then.** Scheduled scripts, the nightly move of old files to slower drives, and a second NAS's nightly fetch waited for the clock to read their exact minute. The scheduler looks a little later each time, so on some days that minute was never looked at and the job did not run, without a word. A job now runs when its time has come or passed by up to five minutes, once.

- **What you make in Files can be changed over the network share.** A file uploaded in the File Explorer, a folder made there, a copy and the contents of an unpacked archive belonged to the system: over the network share (SMB) the folder's people could open them and not change, rename or delete them, and could put nothing into such a folder. They now get the owner and group of the folder they land in, and the folder's right to write. Files made by earlier versions keep the owner they have; the Permissions tab in a file's or folder's details sets it, also for everything inside a folder. See the Files guide.

- **Restored files keep their owner; files copied from another NAS belong to the folder they land in.** A file or folder restored from a snapshot came back owned by the system, so over the network share its people could no longer change it; it now keeps the owner it has in the snapshot, and an earlier version put back keeps the owner of the file it replaces. Files copied from another NAS or PC, or downloaded from a cloud remote into a folder here, and the folders the film and series tidy-up makes, get the owner of the folder they land in.

- **The NAS is listed once under Network on Windows.** An install with Kiboto's own file server already has a service that lists it for Windows PCs, and the new one in Kiboto's name service could list it a second time. Kiboto's now searches first, and every five minutes, and stays out when the box is listed already.

- **Files that arrive over WebDAV or SFTP can be changed over the network share.** They were written so that only the system could change them. They now get the folder's right to write: in a shared folder that is open to its group or to everyone, as on Unraid, the same people can change them over SMB. They still belong to the system.

- **Kiboto's own file server: shared folders and private folders can be written to over the network.** On an install where Kiboto runs the file server itself (not on Unraid), a shared folder Kiboto created belonged to the system, so every attempt to save, rename or delete over the network share was refused; a person's private folder could not be opened at all. Both now belong to the file server's own user. Tried from start to finish with the real file server and a client: saving, making a folder, renaming a file made in Files, and the private folder all work, and another person is refused.

- **Linux install: Windows PCs are told the right workgroup.** The file server's own service that lists the NAS under Network on Windows announced the workgroup "MYGROUP", a default of its image. It now announces the workgroup Kiboto set. The change is in `docker-compose.linux.yml`: an existing install takes it by replacing that file.

- **Files that arrive over WebDAV or SFTP also get the shared folders' group.** With the right to write alone they still belonged to the system and its group; on an install with Kiboto's own file server they could then not be changed over the network share. They now carry the group the shared folders have.

- **Kiboto's own file server is no longer restarted for every change.** Changing who may open a shared folder, adding a person, or an address being blocked after wrong passwords restarted the whole file server: everyone's open folders and running copies were cut. The new settings are now loaded in place. Only the shared folder that changed is closed, so its clients connect again under the new settings, and a newly blocked address is disconnected; everything else stays connected. Tried with the real file server: a person removed from a folder loses it at once, while another folder being copied to is not interrupted. Only on installs where Kiboto runs the file server itself.

- Kiboto's own file server: when its settings were written twice before they were loaded once, only the second change closed its shared folder. Both now do.

- **Files a two-way sync brings from the cloud can be changed over the network share.** They were written so that only the system could change them. They now get the group and the right to write of the folder they are synced into.

- Kiboto's own file server: adding a person, or letting someone write who could only read, no longer closes anyone's open shared folder. A folder is closed only when someone loses access to it or loses the right to write. A file moved in Files from one drive to another keeps its owner, as it does on one drive.

- **The settings backup works while Kiboto's own file server runs.** On an install where Kiboto runs the file server itself, the settings backup failed as soon as that file server was running: it tried to pack the file server's live connections, which are not files. The same failure stopped a second NAS from fetching the first one's people and settings. The backup now packs ordinary files only. Tried from start to finish with two boxes and the real file server: after a takeover a person signs in to the second NAS's file server with the password she had and writes to the folder that was kept in step.

- Kiboto's own file server: after a settings restore or a takeover it is started again, so the people who came with it can sign in over the network and those who are no longer there cannot. Loading the settings in place is not enough for that: the running file server keeps the list of accounts it had.

- Files: the nine tick boxes on a file's Permissions tab are named for screen readers ("Owner: may read" and so on), and the letters R, W and X say what they stand for when pointed at.

- Files on a phone: on a file's Permissions tab the letters beside the mode number (for example drwxr-xr-x) were cut off at the edge. They are shown whole.

- **The Getting started card fits the window.** On a laptop screen 768 or 800 pixels high its last steps ran past the bottom and could not be reached; it now scrolls inside the window. On a tablet and on narrower windows it lay over the first widgets; it now stops where they begin.

- **Keyboard and screen readers: the closed side drawer is skipped.** With the drawer for the front panel closed, its buttons were off the screen and still took the Tab key's focus one after the other: on the desktop most of the first sixty Tab presses went to something that could not be seen. A screen reader read them as well. Closed, the drawer is now left out; opened, it works as before.

- Keyboard: the notice for the front panel's copy button took the Tab key's focus on three buttons while it was not shown. It is skipped until a copy runs.

- On a laptop screen the Getting started card lay over the last one or two desktop icons (Drive Health and the Kiboto front panel) on a new install. It now sits beside them.

- The sign-in screen could jump back to the list of people, or to the person it had picked, while you were typing a name or a password. It now stays as you left it.

- On a laptop screen the Drive Health icon could sit partly over the Recycle Bin on a new install. It now takes a free place.

- Apps such as Radarr, Sonarr, qBittorrent and Mylar3 could not write to their own downloads, TV or comics folder when it was not on a shared folder. Kiboto now hands those folders to the user the app runs as when it installs it.

- Files no longer lets anyone delete, rename or move the system's own folders (appdata, system, domains, isos), a drive's folder or the folder that holds Kiboto's data. Renaming appdata by mistake would have stopped every app and Kiboto itself.

- "Send me files" links: when two people sent a file with the same name at the same moment, one could replace the other. The second now gets its own name. Files sent side by side also count against the link's size limit as they arrive, so the limit can no longer be passed by sending several at once.

- Share links with "at most N downloads" could be downloaded more often than that when several downloads started at once. The limit now holds.

- An invite link for one person stopped working when they first chose a username Kiboto could not take (one letter long, say). They can now choose another and carry on.

- Files and the Inbox: two uploads with the same name finishing at the same moment could leave only one of them. Each now keeps its own name.

- Tidying films moves them only out of and into shared folders. Run on a drive's top folder, it could have taken an app's own video files (recordings, trailers) away from it.

#### Changes

- **Ask Kib about the NAS in your language**: questions about free space, drives, fans, apps, the network and
  electricity now reach the NAS's own readings when asked in German, Spanish, French or Chinese. Before, only
  English wording did, and other languages depended on the model's guess.

- **Kib without a model says them too**: when no AI model is running, Kib writes its answers about the NAS
  itself; those now include the electricity used and any damaged files.

- **Electricity on the metrics page**: for a Grafana or Home Assistant dashboard of your own, `/api/metrics`
  now carries the power drawn through the UPS and the electricity totals of the Power page (today, 7 days,
  30 days, the average).

- **Kib knows the NAS by name, and how long it has been up**: asked how long the NAS has been running, Kib
  could only say how long Kiboto itself had (it restarts with every update). It now reads the NAS's own
  uptime, and its name on the network.

- **Ask Kib whether your drives are healthy**: Kib was told each drive's state and temperature but not its
  health. It now knows which drives are good, which show wear and which are failing, and says so.

- Kib can say how much space each app uses, from the last time it was measured under Apps, and says when that was. It no longer has to leave the question unanswered.

- On a phone, a row of buttons that continues beyond the edge of the screen now shows an arrow on the side where more is hidden (Apps: the buttons and the filters).

- On a phone: the row of tabs inside Settings and wide tables show an arrow where more is hidden; a History entry's buttons sit under its text instead of squeezing it into a narrow column; lines that open something ("Advanced", "Technical details") are easier to hit.

- The scheduler looks at its jobs once a minute, just after the minute begins, instead of 60 seconds after its last look: timed jobs start within the first second of their minute.

#### New

- **The NAS in Home Assistant's Energy dashboard**: with Home Assistant connected and a UPS that is measured,
  Kiboto now sends the UPS's power and an electricity meter that only grows. Add it under Energy → Add
  consumption. The same meter is on the metrics page as `kiboto_energy_total_kwh`.

- **How full the NAS is, in your own dashboard**: the metrics page and Home Assistant now carry storage, which
  neither did: how full each pool is, its free space and whether it needs a look, and all pools together. An
  automation can warn you when a pool passes 90 %. No drive is woken to read it.

- **Drive health in your own dashboard**: the metrics page has `kiboto_disk_health` for each drive (0 good,
  1 showing wear, 2 failing) and whether it sleeps; Home Assistant gets a "needs a look" sensor per drive and
  one for all of them, so an automation can tell you the day a drive starts to fail.

- **Your own scripts on a timer** (Settings → Security): the main administrator can add scripts that run every
  hour, every day, on chosen weekdays, or when you press Run. Off until you turn it on. A script can be limited
  to one folder: it can then change files only there, and cannot reach Kiboto's settings, the drives or your
  apps. Every run is written to the security log with how it ended, and a scheduled run that fails raises an
  alert. Guide: docs/SCRIPTS.md.

- **Check a new drive before you trust it** (Drive Health): for a drive that is not in use yet, Kiboto reads the
  whole surface once, shows how far it is and how long is left, and compares what the drive reports about
  itself before and after. It then says "good to use", "do not trust it with data", or "the cable or the bay".
  It only reads, you start it by hand, it can be stopped, and it stops itself if the drive gets too hot.

- **Disks for other computers (iSCSI)** (Settings → Network): lend a virtualisation host, a PC or a backup
  program a disk over the network. On the NAS it is one file in a folder you choose, which takes no space until
  it is written to. Every disk has a user name and a password, and can be limited to one address. Off until
  you turn it on; it needs nothing loaded into the system's kernel. Guide: docs/ISCSI.md.

- **Old files move to the slower drives** (Storage → Shared folders): per shared folder, files that nobody has
  opened or changed for a number of days (90 unless you change it) move from the SSD pool to the array at
  03:00, and the folder still shows every file in one place. Kiboto watches which files are opened itself,
  without changing how any drive is mounted, and watches a folder for its full number of days before it moves
  anything. A file that has moved stays there. The move runs in a short-lived container that sees only the
  folder and has no network; a file that is open, has a second name or is already on the array is left where
  it is. For Unraid shares that stay on their pool; off for every folder until you turn it on. Guide:
  docs/TIERING.md.

- **Old files move to a slower pool on Kiboto's own pools too** (Storage → Shared folders, Linux install):
  where Kiboto manages the pools, a shared folder can become a merged folder. You choose the slower pool;
  the folder's own files move to a hidden folder beside it (one rename, nothing is copied), old files go
  to the slower pool at night, and the folder shows both as one. The merge runs in a small container of its
  own, comes back by itself if it stops, and Kiboto puts the folder back as it was if it cannot be set up.
  Snapshots of a merged folder hold the files still on the fast pool. It needs two changed lines in the
  install file (docs/TIERING.md shows them; new installs have them); until then the page says so. Tried
  with throwaway containers only: there is no machine with pools of Kiboto's own to try it on.

- **A second NAS that can take over, first step: pairing** (Backup → A second NAS that can take over): two
  Kiboto boxes at home can be paired as the first and the second NAS. The first shows a pairing key once;
  the second is given it with the first one's address. Everything the two send each other afterwards is
  encrypted with a key that never travels, also on a home network without Tailscale. Keeping folders,
  people and settings in step, and the takeover button, come next. Guide: docs/HA.md.

- **A second NAS that can take over, second step: people and settings**: once paired, the second NAS keeps a
  copy of the first one's people and settings (the same encrypted settings backup the Backup page makes). It
  fetches it right after pairing, every night at 02:30, and when you press Fetch now. The copy is kept and not
  applied: the second NAS keeps its own sign-ins and settings until the day it takes over. Unpairing removes
  it.

- **A second NAS that can take over, third step: the folders**: on the second NAS you tick which of the first
  one's shared folders it keeps. They are fetched right away, every night, and on Fetch now, into shared
  folders of the same names. Only new and changed files travel. A file deleted on the first NAS is kept on
  the second for 30 days in a hidden folder. The second NAS never touches files of its own: it only replaces
  or puts away files it fetched itself.

- A second NAS that can take over, fourth step: the takeover. **Take over now** on the second NAS takes the first one's people (their sign-in and two-factor), who may open the folders kept in step, and the name the family types; it keeps its own network address, apps and backups. It is refused while the first NAS still answers, unless you say so. A first NAS that comes back holds its name until you press **Take the name back** on it. Going back is by hand: files and people changed on the second NAS meanwhile are not copied back. See docs/HA.md.

- A second NAS that takes over can bring the first one's backups along. Tick **Also bring the first NAS's backups, switched off** under Take over now. A backup comes along when its folder is one of the folders kept in step, with its password and its cloud sign-in; you turn each one on under Backup after a look. A backup onto a drive of the first NAS stays behind. See docs/HA.md.

- After a second NAS has taken over, it lists the **apps of the first NAS**, and **Add here** sets one up with this NAS's copy of its folders. An app can be added when the folders it keeps its files in are among the folders kept in step (keep `appdata` in step if you want apps to follow); otherwise the card names the folder that is missing. If a part of the app does not come up, everything is taken back. See docs/HA.md.

- A pair of NAS boxes warns once a day when the second NAS has not been able to fetch for three days, on both boxes.

- Windows PCs list the NAS under **Network** in File Explorer, where Kiboto serves the files itself and **Find this NAS by name** is on. On Unraid, Unraid's own service does that and nothing changes.

- **Give a folder's files back to its people.** In Files, a folder's details have a new button on the Permissions tab: **Give to this folder's people**. Files and folders in it that still belong to the system (made by an earlier version of Kiboto, or left by a tool) get the folder's owner, so they can be changed over the network share. Nothing that belongs to someone else is changed, and app folders are left out. It runs only when you press it.

- Six more apps in Get apps, each tried on a real install: Ghostfolio (savings and investments), Mattermost (team chat), Etherpad (writing together), Photoview (a gallery for a photo folder), Flowise (AI workflows) and WeKan (boards). 159 apps in all.

- Seven more apps in Get apps, each tried on a real install: Grist and NocoDB (spreadsheets that are databases), Backrest and Kopia (backups), Healthchecks (alerts when a scheduled job did not run), HedgeDoc (notes written together) and LanguageTool (spelling and grammar checks on your own server). 166 apps in all.

- Ten more apps in Get apps, each tried on a real install: Redmine, openHAB, Music Assistant, Mumble, Mylar3, LazyLibrarian, ErsatzTV, Threadfin, FileFlows and RomM. 176 apps in all.

#### Security

- **App logos**: Kiboto fetches a logo only when an app in the catalog names that exact address. Before, any
  image file on the two logo hosts could be asked for through Kiboto by a signed-in user.
- **New-drive check**: the drive to check is taken from the system's own list of drives, not from the request.

- A ready-made disk image that Kiboto unpacks for a virtual machine is readable by Kiboto alone; it was readable by every account on the box. The Redfish pages take a drive's name from the kernel's own list.

- **The listing for Windows PCs cannot be stopped by one odd message.** The part that lists the NAS under "Network" on Windows read messages in any text encoding; one message from the home network in an encoding the reader does not know ended it until the next restart, and a message in UTF-16 got past the check that refuses document types. It now reads plain UTF-8 only, and a caller that connects and sends nothing is dropped after ten seconds.

- **A shared folder always names who may open it.** Where everyone had the right to write, Kiboto left it to the file server's default: anyone with an account there. An account that stayed in the file server's own list after its person was removed or switched off in Kiboto could then still open the folder. The people are now always written out. Only on installs where Kiboto runs the file server itself.

- Files: "Give to this folder's people" works only on a shared folder or a folder inside one. Pressed on a drive's top folder it could have reached the system's own folders (app settings, Docker and virtual machine disks).

- Files, Permissions: a change no longer passes through a shortcut (symbolic link) to whatever it points at, and "Also to everything inside it" works only on a shared folder or a folder inside one.

- Cloud sync: a sync from the cloud, a move to it and a two-way sync only work on a shared folder or a folder inside one here. Pointed at a drive's top folder, a sync could have deleted every other shared folder and the apps' folders there. Kiboto's own data is always left out.

- Second NAS: keeping the appdata folder in step no longer copies Kiboto's own data (its keys and database) from the first NAS into the second one's. People and settings still come over in the sealed copy.

- Files: unpacking a zip into a folder that holds a shortcut (symbolic link) to another place could put files in that other place. Such a zip is now refused before anything is written.

- Files: copying or moving a folder onto a shortcut (symbolic link) of the same name put its files wherever the shortcut pointed. The folder now goes beside it under a new name.

## v2.0.4 (2026-11-19)
### 🏡 Apps that go back on their own, a way to move in, and Kiboto in your language everywhere

Apps are one row each: an update keeps the app running or goes back, a whole app can be backed up,
restored and removed in one step, catalog apps update to tested versions, and the catalog has 153
apps, each started once on a real engine. Virtual machines start from a preset in three steps
(Windows 11 and Home Assistant included) or from a disk made by VMware, Hyper-V or VirtualBox.
Power is rebuilt around one shutdown rule, can prove the NAS comes back by itself, switches off at
night or when too hot if you ask, and adds up the electricity used. Activity opens on a History
you can read by day, filter and save as a file. Files has coloured labels and "Bring your files
over", a guided, checked copy from another NAS or a PC. Storage names the damaged files a check
finds. Kib has its own window, settings that read top to bottom, and answers about the NAS from
its real readings. Security gains a firewall,
HTTPS at home, an alert for a sign-in from a new device and three optional checks that use the
internet. Every page, refusal and alert reads in five languages, and there is a guide for every
household page.

#### Before you upgrade

- **Nothing to do.** Everything that reaches outside your home or changes how the NAS behaves is off
  until you turn it on: the firewall, Dynamic DNS, HTTPS at home, SNMP, "Switch off at night",
  "Switch off when too hot", "Quieter at night", and the three checks that use the internet (leaked
  passwords, the internet speed test, apps with a weakness under attack).
- **Kib's settings are for administrators only** now; everyone keeps Ask Kib and their own
  favourites and recent searches.


#### Security

- **Code-scanning fixes**: a virtual machine id or an uploaded file name from a request can no longer name a path
  outside its own folder; "give the files to" uses the recipient's account name; unexpected error text (paths,
  internals) stays in the server log instead of reaching the page; the logo proxy fetches only image files from its
  two hosts.

- **Sign-in from a new device**: the first time an account signs in from a kind of device it has not used before,
  Kiboto records it, alerts the administrators and sends a notification to that person's own devices.

- **Leaked-password check** (Settings → Security → Checks that use the internet, off until you turn it on):
  a new password that appears in known data leaks is refused. Only 5 characters of a fingerprint leave the NAS,
  never the password.

- **Apps with a weakness under attack** (off until you turn it on under Settings → Security → Checks that use
  the internet): once a day Kiboto compares your apps with the public list of weaknesses attackers are using
  and tells you which to update. Nothing about your NAS is sent.

- **Last sign-in shown**: after signing in, Kiboto says when and from which device the account was last signed
  in, so a sign-in that wasn't yours stands out.

#### New

- **Drive replacement guide**: a drive Drive Health says to replace now or soon gets "Replace this drive", and an
  empty bay gets "Add a drive here". Each opens the steps for your system (Unraid, TrueNAS, or other Linux pools):
  which drive and bay, what to buy, how to swap, and what to click after. A guide only; Kiboto changes nothing on
  your pools.

- **Dynamic DNS**: Away from home has "A name for your home address": keep a DuckDNS or Cloudflare name pointing at
  your home's internet address, checked every 5 minutes. Off by default; the token is stored encrypted and never
  shown again; nothing is sent while it is off (see the privacy guide).

- **Firewall** on the Security page, off by default: choose who can connect (home only, or any address) and which
  services stay reachable; this page always stays reachable from home. Kiboto loads the rules only where it manages
  the NAS's network (its own system images); in a container on Unraid or TrueNAS the card says the NAS's own
  firewall applies.

- **Switch off at night** on the Power page, off by default: choose when the NAS switches off, when it wakes and on
  which nights. It sets its wake-up clock first and never switches off without one; a running backup or virtual
  machine makes it wait up to two hours.

- **MiniDLNA in Get apps**: smart TVs, consoles and older players on your home network can find and play films,
  music and photos from a share. It runs on the host's network so TVs discover it by themselves.

- **HTTPS at home**: Away from home can get a Let's Encrypt certificate for your Dynamic DNS name, proved with a DNS
  record (no open port needed), and serves https://<name>:8443 with it; it renews by itself when 30 days are left.
  Off by default. Port 8443 has to be mapped in the container settings.

- **SNMP v3 for monitoring tools** (off by default): Settings → Connections → Monitoring tools. LibreNMS, Zabbix,
  PRTG and other tools can read uptime, memory, the storage pool, processor load, network traffic (64-bit counters)
  and the load average. Version 3 only, always with SHA-256 authentication and AES encryption; v1 and v2c get no
  answer, and nothing can be changed over SNMP. UDP 161 by default; map it when Kiboto runs in its own network. See
  docs/SNMP.md.

- **Add your own app**: in Apps → Get apps, paste a Docker Compose file and give it a name. Kiboto shows what it will
  create and asks first; if a part does not come up, everything it started is removed again.

- **Switch off when too hot** (Power, off by default): if a hard drive stays at 60 °C (NVMe 80 °C) for three minutes,
  Kiboto warns you, stops the virtual machines and apps, saves what is in memory and switches the NAS off. Where it
  can't switch the NAS off itself, it stops what it can and asks you to.

- **Quieter at night** (Hardware, off by default): in Automatic, the drive fans turn a little slower between two
  times; warm drives get the normal curve and the safety limits still run the fans at full speed.

- **Speed test** (Settings → Network): measures the link between the device you are using and the NAS, both
  directions and the answer time, and says in a sentence what it is good for. Nothing leaves your connection.

- **Save History as a file**: Activity → History can save the list on screen, and the whole security log for
  people who may read it, as a file any spreadsheet opens.

- **Space each app uses** (Apps → Docker cleanup): each app's data and program size, biggest first. Its folders
  are measured when you ask, and a sleeping drive is never woken for it.

- **Bring your files over** (Settings → Shared folders): copy folders from another NAS or a PC on your network
  into a shared folder, see first what would be copied, and have Kiboto check afterwards that every file arrived.

- **Internet speed test** (off until you turn it on under Settings → Security → Checks that use the internet):
  a button on the Network page measures your internet line from the NAS, both directions.

- **23 more apps in the catalog** (108 in all), each tested on a real engine: Homebox, Baikal, Readeck, PrivateBin,
  Pinchflat, PiGallery2, OpenSpeedTest, MySpeed, draw.io, CyberChef, ConvertX, DocuSeal, Z-Wave JS UI,
  DDNS Updater, KitchenOwl, go2rtc, Prometheus, Opengist, flatnotes, Owncast, Heimdall, Baby Buddy, Whoogle.

- **Damaged files are named**: when a check of a ZFS pool finds damage it cannot repair, the alert and the
  Overview say which files, and to restore them from a backup or a snapshot.

- **Electricity used** (Settings → Power): with a UPS that reports its power, Kiboto adds up the kWh for today,
  the last 7 and 30 days, and with your price per kWh what a month costs.
- **Bring a virtual machine over**: a new machine can start from a disk made by VMware (.vmdk), Hyper-V (.vhdx,
  .vhd) or VirtualBox (.vdi). The original file stays as it is.

- **Labels in Files**: give a file or folder one of six colours and say what the colour means to you. The sidebar
  lists your colours; one click shows everything that carries it. Labels are your own and change nothing on disk.

- **36 more apps in the catalog** (144 in all), each tested on a real engine: MakeMKV, MKVToolNix, Czkawka,
  QDirStat, Firefox, ioBroker, evcc, Homebridge, Domoticz, Netdata, Glances, InfluxDB, LubeLogger, Spoolman,
  OctoPrint, Kanboard, An Otter Wiki, Radicale, Shiori, RSS-Bridge, CommaFeed, Crafty Controller, SmokePing,
  Mailpit, Apprise, pyLoad, AriaNg, slskd, TubeSync, Stump, Podgrab, Adminer, Dashy, Maintainerr, Wizarr, Unmanic.

- **A guide to Network** (docs/NETWORK.md): the two speed tests and which one answers which complaint. The
  Power, Storage, Apps and Privacy guides cover electricity, damaged files, space per app and the checks that
  use the internet.

- **Tandoor Recipes, Jellystat and Kimai** in the catalog (147 apps in all), each installed with its database.

- **BookStack, Linkwarden, Joplin Server, Planka, Docmost and wallabag** in the catalog (153 apps in all), each
  with its database. They are set up for the address you install them from; the Apps guide says what to do if
  that address changes.

#### Changes

- **The Security check says it in words**: "Everything is fine" or "2 things need a look", with what needs a
  look first, instead of "Score: 65/100 (grade C)". Plain HTTP costs nothing on your home network; it counts
  only when something on the NAS is reachable from outside. The Overview shows the same number.

- **Connections**, a new Advanced page: Home Assistant, API tokens, single sign-on and LDAP in one place,
  plus a switch for Redfish (for server-monitoring tools), which had no screen before. My account links to
  it for API keys, and the Security check's "unused tokens" row opens it. In the Security check,
  suggestions are no longer drawn in red.

- **Storage opens with one Drives tab**: a sentence from the Overview's own status ("All drives are fine." or
  what needs a look, with Open), then the bays, then the pools on the same page. The cloud tab is "Cloud drives".

- **Storage is about drives**: Shared folders is a page of its own (no Storage tabs above it), and card copies
  sit with the Copy button on Hardware. Storage keeps Drives and Cloud drives and is called "Storage".
  Old links and desktop shortcuts open the new places.

- **The File Explorer remembers your view on every device**: list, compact or icons, the sort, and whether
  hidden files show follow your account. Hidden files (names starting with a dot) are hidden by default;
  an eye button by the view buttons shows them, and a line under the list says how many are hidden.

- **A calmer Apps window**: each app shows its name, its state, an Open button for its page, and one "⋯" menu
  (Restart, Stop or Start, Resume, Update, Back up now, Show the log, Details, Remove). "Show Docker details"
  brings back the columns, filters, search, row boxes, stacks and network map; it is saved with your account.
  With no apps yet the window says so and offers Get apps.

- **The Apps list shows your apps, not Kiboto's parts**: Kiboto itself and its name responder are left out
  (they still show with "Show Docker details").

- **Activity opens on History**: the event log moved from Settings into Activity, for everyone. The hardware
  charts are its second tab, "Right now", shown with Advanced on. Old links to the event log open History.

- **History reads by day**: Today, Yesterday, then dates; "All" and "Needs a look" and a search box; each entry
  has an Open button to the page that deals with it, and its technical details fold open in place with Copy.

- **Right now says what the server is doing**: "Quiet." or "The processor is busy: Jellyfin is using most of it.",
  whether the drives are awake, and the five apps using the processor most, with their memory. It updates live
  while the tab is open.

- **The front light and screen on General**: on machines that have them, General has "Front panel" with an
  On/Off switch for each, and a link to Hardware for colours, brightness and night times.

- **Kiboto tells you when an update is ready**: it checks once a day, marks General in Settings and sends one
  alert per new version. "Check for updates every day" on General turns it off; the privacy guide says so.

- **Sign-ins in History**: for administrators, a "Sign-ins" chip shows who signed in, failed sign-ins and blocked
  addresses, two-step sign-in changes and changes to people, as sentences by day.

- **Each bay shows Drive Health's verdict**: "Healthy", "Keep an eye on it", "Replace soon" or "Replace now", in its
  colour, from the last check (no drive is woken to show it).

- **Get apps starts with search**: a full-width "Search apps" box, the categories on one row, and an installed
  app's card offers Open for its page. The image and port show with "Show Docker details".

- **Problems you haven't seen stay on top of History** under "Not seen yet", until you mark them as seen there or
  in the bell.

- **File activity in History**: for administrators, a "Files" chip shows who opened, changed or deleted which
  file, with its own search, beside Sign-ins.

- **Apps that belong together sit together**: the apps of one stack are listed side by side and say "In immich"
  (or their stack's name) under their own name.

- **Storage keeps its expert tools under Advanced**: "Which drive is in which bay" and "Create pool" show with
  "Show advanced tools" on.

- **Guessed bays say so**: a drive Kiboto placed in a bay by guess shows "Position not confirmed" until you set it
  in "Which drive is in which bay".

- **Virtual machines summary shows real numbers**: memory left for machines, processor threads in use, whether
  vhost-net is there and which network bridges exist come from this NAS. Before, the boxes read fields the server
  never sent and always said "Dynamic", "Optimal", "8 Threads", "Supported" and "br0 / virbr0".

- **Virtual machine names say the rule**: the create form says "Letters, numbers, - and _ only, 2 to 64 characters",
  and a name like "My PC" is stopped with that sentence instead of the server's pattern. Snapshot names the same.
- **Deleting a virtual machine says what goes**: "Its disks and snapshots are erased. Backups are kept."

- **Right now shows the jobs running**: Activity → Right now lists backups, drive tests, copies and other jobs
  with their progress, and opens the Jobs list.

- **WebDAV is on Shared folders**: the WebDAV server card moved from Cloud drives to Shared folders → Other ways to
  connect, beside SFTP. Cloud drives now shows only the cloud accounts you connect, and no longer draws a second
  SFTP card.

- **Replication is part of Backup**: pool replication moved from a hidden Storage tab to Backup → More. It shows
  where this NAS can replicate its pools or already keeps jobs; old links to the Replication tab open Backup.

- **The bell says where everything else is**: with nothing to look at it says "Nothing needs a look. Everything that
  happened is in Activity", and its footer reads "See all activity" (it named the old Event Log).

- **Apps in household words**: "Remove app" instead of "Destroy Container"; removing says the folders you gave the app
  stay; "Keep a copy of its folders and settings under Backup"; "Install a second copy" and "Replace and start"
  instead of "Deploy New Instance" and "Stop, Replace & Launch"; "Details", "Show the log", "Terminal", "Limits",
  "Search apps" and "Remove leftovers from old updates". Five languages.

- **Editing a running virtual machine says what it can't change**: processors and memory are locked with "Shut it
  down to change its processors or memory", instead of promising they apply at the next restart (the server refuses
  them while the machine runs).

- **Apps grouped by stack**: in the simple Apps view a header row names each stack above its apps, and apps without
  one follow under "Other apps".

- **Virtual machines that can't be loaded say so**: when the server fails or refuses, Settings → Virtual machines
  says "The virtual machines could not be loaded" with Try again, instead of "No Virtual Machines Found" and a red
  "Software Emulation".

- **New virtual machine uses this NAS's numbers**: opened from Settings, the dialog no longer offers "Safe max: 28 GB"
  and 8 threads on every NAS; it reads them first, and says the limit is not known if the server does not answer.

- **Virtual machine labels that did nothing are gone**: "GPU accelerated" (shown for every adapter) and the
  "Graphical desktop (display :0)" box (never read by the server) are removed, and the security-chip badge says
  "Security chip (vTPM) available" instead of "Windows 11 Ready".

- **USB for virtual machines leaves out root hubs**: the device list no longer offers the NAS's own USB root hubs.

- **Storage names the drives Drive Health is watching**: instead of "All drives are fine." beside a drive marked
  "Keep an eye on it", the summary says "All drives work. Drive Health keeps an eye on 1 drive." and names it.

- **Virtual machines say when they run in slow mode**: on a NAS without hardware virtualization, machines still
  start, and now each running card says "Slow: no hardware virtualization", Start warns that it fell back to slow
  mode, and Settings shows "Slow mode" with the fix (for example, enable VT-x in the BIOS).

- **A smaller first load**: the invite sign-up form now loads only when an invite link is opened (about 1 kB less
  for everyone else).

- **Virtual machines no longer wake sleeping drives to list installers**: an installer folder on a sleeping drive
  is left out of the list until the drive is awake; Kiboto's own data folder is always listed.

- **Virtual machine connection details that work**: the VNC addresses are gone (the screen only listens on the NAS
  itself; Console opens it in the browser), each card shows the machine's network address with Copy, and the SSH
  command no longer assumes the "root" user.

- **A calmer File Explorer toolbar**: Back, Forward, Up, the path, Refresh, Search, Upload and New folder, then two
  menus: View (List, Compact list, Icons, Show hidden files) and More (New window, Tidy films and series, Transfers,
  Details, AI search). Quick locations leaves the toolbar on a computer, where the sidebar lists the same places.

- **Virtual machine dialogs work with the keyboard and screen readers**: they announce themselves as dialogs, start
  on their first field, close with Escape, and Escape on a changed New machine or Edit form asks before throwing it
  away.

- **The virtual machine console no longer shows a made-up screen**: while connecting it says "Connecting to the screen
  of …", and when the screen or serial console can't be opened it says so, with a hint, instead of drawing a fake
  desktop or a pretend shell with invented boot lines.

- **Virtual machines on a phone**: the button rows wrap instead of running off the screen, VM buttons are big enough
  to tap, the screen's key sheet has the arrow keys and Enter that text installers need, and missing numbers show a
  dash instead of "undefined".

- **USB for virtual machines warns about devices the NAS uses**: a USB drive (which may be the boot drive) or the UPS
  cable is marked in the device list, and adding it to a machine asks first.

- **Virtual machine downloads that work**: the Windows Server trial is gone from the download list (Microsoft no longer
  serves it at a fixed address), and the VirtIO driver disc has its real size. Every other entry was checked to answer.

- **PCI/GPU passthrough is hidden for now**: it led to a dead end because Kiboto can't yet prepare the device. A
  machine that already has a device passed through still shows it, so it can be removed.

- **Settings → Virtual machines shows status only**: one line per machine with its state, and a button that opens the
  virtual machines window. Starting, stopping and changing machines happen in that window, so there is one set of
  buttons and words instead of two.

- **Kib's settings are for administrators only**: every settings route now asks for one right, "manage Kib", which
  the administrator holds. A storage administrator or a role with only "change settings" no longer changes some of
  Kib's settings and not others. Using Kib (chat and search) is unchanged.

- **Kib's favourites and recent searches are each person's own**: a star no longer shows for everyone, and the next
  person to sign in on the same browser no longer sees what the last one searched for. The old shared favourites go
  to the first administrator who opens Kib after the update.

- **Kib's reading hours cover everything Kib reads**: photo search by meaning and the start after adding a folder now
  wait for the hours too, and the page names the time zone they are in.

- **Changing the model that reads your files, or the index size, is one step**: Kib asks first, rebuilds its index
  with the new setting and switches when it is done. Search keeps working as before in the meantime, instead of
  quietly falling back to exact words.

- **Kib's settings start with one status line**: "Kib is ready. Kib can read 3 folders. It knows 12,480 files.", or
  reading, paused, outside the reading hours, waiting for a drive, off, or what needs a look, with the one button
  that fits. It replaces the row of hardware, model and "Standby Guard" pills.
- **"Kib can read these folders" is an always-open list**: a tick box per folder, its state in words ("Up to date",
  "Reading", "Waiting for a drive to wake"), a menu with "Read now", "Stop reading" and "Stop reading and forget this
  folder", "Add a folder…", and a "Never read" list with Remove. No device names, no "RAG Checked".

- **Kib's settings read top to bottom**: the status line, "Kib can read these folders", "Who can use Kib", "Privacy",
  then everything else folded under "Advanced". Privacy starts with "Kib runs on this NAS. Your files and questions
  stay here." and lists web lookups and every server address that is not this NAS, with what it gets.

- **"Kib answers with": Automatic (recommended), Fast, Balanced or Best**: the model's name is shown small under each,
  with how it runs here once "Test speed" has measured it. The choice is kept, so a later speed test moves it to the
  model that now fits; a model picked by name stays put.

- **Kib has its own window**: Ask Kib and AI search open in a Kib window from the dock, from search, from "Ask Kib
  about this" and from every old link; Settings → Kib holds only Kib's settings, with an "Open Kib" button. Someone who
  may use Kib but not change its settings gets the window instead of a page that is not theirs.

- **A new virtual machine starts from a preset**: "Linux or another system" (2 cores, 4 GB, 32 GB) or "Windows 11"
  (4 cores, 8 GB, 64 GB, UEFI and TPM, with a note about the driver disc). Sizes stay inside what this NAS can give,
  and every field can still be changed.

- **"Ask Kib" on the phone home screen for everyone**: it opens the Kib window. Someone whose role has Kib switched
  off reads "Kib is turned off for you" before typing, and the question box is disabled.

- **Kib's settings lose the row of seven buttons**: Pause, Continue and "Cancel reading" are on the status line,
  "See why" opens the files Kib could not read, "Read now" stays with the folders, and "Forget everything and start
  over…" has its own place under Advanced, with a dialog in the same words.

- **Kib's Privacy section says whether chats and the index are encrypted on this NAS**, being encrypted, locked
  because the key is missing, or not encrypted (with how to turn it on).

- **Kib's reading progress has a total**: "Kib is reading your files: 1,234 of about 5,000", from what Kib knew of
  those folders last time. No drive is read to count; when more is found, it says "so far".

- **Windows 11 can be set up in a virtual machine**: a new machine with UEFI gets the chipset Windows 11 and
  secure-boot firmware need, and a "Driver disc" can sit beside the installer (virtio-win from the ISO catalog), so
  Windows Setup sees its disk. Machines made before keep the chipset they were installed on. Not yet tried with a full
  Windows 11 installation on real hardware.

- **Settings → Kib is called "Kib" in its title**, as in the sidebar, and on a phone each folder's state sits on its
  own line under the folder.

- **An app's details show three tabs to everyone**: Overview, Folders and Log. Ports, Environment, Compose, Terminal and
  Edit come with "Show Docker details" (a menu item that asks for one of them still opens it), and the tabs wrap
  instead of running off the dialog. On a phone, "Get apps" is first in the row of actions.

- **A new virtual machine in three steps**: "What to install" (preset, name, installer, driver disc, disk), "How big"
  (memory, cores, extra disks) and "More" (start-up order, firmware, network, display, shared folders, USB), with Back
  and Next. Next checks the name first and says what is wrong next to the field.

- **On a phone each app is a card of two lines**: its name and state, then Open and the menu (about 90 px, was about
  325). The filters, ports and usage stay with "Show Docker details".

- **Home Assistant as a virtual machine**: the ISO catalog offers Home Assistant OS 18.4 as a ready-made disk
  (checked against GitHub's checksum and unpacked), and a new machine's "Home Assistant" preset starts from it: UEFI,
  2 cores, 4 GB, the disk copied for that machine and grown to the size chosen. Any other ready-made .qcow2 disk in
  the installer folders can be chosen too. Not yet tried with a full Home Assistant start on real hardware.
- The ISO catalog no longer lists the Windows Server trial, whose download no longer exists.

- **Sharing a folder takes two steps**: pick the folder with "Choose…" (Kiboto asks before it wakes a sleeping drive,
  and names the share after the folder), then choose who may open it, in the same window a share's card opens.

- **"Backups from a Mac" on Shared folders**: the folders Macs back up to with their size limits, "Change the size"
  and "Stop Mac backups" (the backups already there stay), "Make a folder for Mac backups", and the three steps on the
  Mac. Where Unraid or TrueNAS runs the shares, it says the host makes these folders and keeps the steps.

- **"Use this disk for backups?"**: plugging in a large empty USB disk (64 GB or more, no backups, no camera folder)
  offers to keep a copy of this NAS on it; "Set it up" opens "Protect this NAS" with that disk already chosen.

- **Backup shows which folders have no copy**: "Your folders and their copies" lists each shared folder with the
  backups outside this NAS that hold it, all or part of it, or "No copy outside this NAS". A scratch or download folder
  can be marked "Leave out on purpose".

- **Apply a Compose file**: the stack editor has "Apply". It first says what will happen, service by service (new,
  replaced and why, kept, removed) and any access to the host the file asks for; then it downloads the images, sets
  aside each container that changes, starts the new ones and checks they run (and are healthy). If anything fails,
  everything goes back as it was, the old file too. A stack Kib writes can now be started. Settings Kiboto does not
  apply yet (such as building an image) are named and refused, never skipped.

- **One row per app**: in Apps without the Docker details, an app made of several containers (such as Immich) is one
  row with one state, one Open and one menu. Its menu starts, stops, restarts, updates, backs up and removes the whole
  app, and lists its parts. With the Docker details, the containers sit under a header with their app's name.
- **Whole-app backup, update and removal**: one archive holds an app's Compose file and the folders of all its parts;
  restoring it stops and starts every part, and brings the app back if it was removed. Update replaces each part that
  has a newer version, one after the other. Removing an app keeps a backup of it first; if that backup fails, nothing
  is removed.

- **One access list for shared folders**: the table on Users (Who can open the shared folders) now decides alone, for
  the network and Files alike. Lists a shared folder carried of its own are written into the table person by person
  at the next start, so everyone keeps what they could do; the old lists are copied aside first. Lists that name a
  group are left as they are. People chosen when a shared folder is made go into the table too.

- **Power, first screen rebuilt** (SET-31, first step of the rebuild): one status word and sentence for every state
  (No battery backup, Protected, Needs a look and why, The power is out since when and what happens next, Shutting
  down, Shut the NAS down by hand, UPS not answering), up to three numbers, "When the power goes out" as numbered
  steps that name who switches the NAS off (in red when nothing can), and "Will it start again by itself?" with its
  honest answer. Everything comes from one answer of the server, so the page cannot contradict itself.

- **Power history in sentences**: "The power was out for 2 minutes. The battery went from 100 % to 85 %." instead of a
  table of event codes; the last five first, "Show all" opens the rest.

- **Power: "Check that it works"**: the battery test and the practice run sit together, each with when it was last
  done and what came of it; the battery test is greyed with the reason where the UPS cannot take it.

- **Restart and Shut down on Power**: two buttons, each confirmed. Kiboto now checks that a command really reaches the
  host and reads its answer; where none can, the button is greyed with the reason and nothing is stopped first. The
  emergency kernel power-off that cut the power without stopping anything is gone. The UPS safe shutdown uses the
  same checked path.

- **"Will it start again by itself?" can now be proven**: after Kiboto shuts the NAS down for a power cut, Power asks
  once at the next start whether it switched on by itself; the answer ("Yes, proven on …" or "No") stays on the page.

- **Power reads top to bottom**: the answers first, then Check that it works, History and Restart or shut down; the
  gauges and the connection settings are under a closed "Advanced".

- **Power: one shutdown rule, shown as it works**: minutes left and battery left both apply, the first one reached
  wins (or the UPS's own low-battery signal); "after a set time on battery" can be added. The page used to show three
  exclusive choices while the server applied all of them.
- **Restart or shut down from the top bar**: in the menu under your name, for people who may do it.

- **Power for people who may only look**: they see every answer; the battery test, practice run, Restart and Shut
  down are not offered to them, instead of buttons that only said "no permission".

- **The Activity chart for screen readers**: it is read out as each line's lowest, highest and average value over the
  chosen time.

- **The bell by keyboard**: its entries can be reached with Tab and opened with Enter or Space, and a screen reader
  hears their level.

- **Files follows this server's folders**: the first folder, Quick Locations, the Recycle Bin and Organize Media start
  where this NAS keeps its files, not at Unraid's /mnt/user (nothing changes on Unraid).

- **The Activity chart shows when the NAS was off**: the lines break there and the axis says "NAS off", instead of
  joining the hours before and after.

- **Faster first load**: the menu behind your name in the top bar now loads when you first open it, so the
  desktop has a little less to fetch at start.

- **Catalog apps update to tested versions**: an app from Kiboto's catalog now offers an update when a Kiboto
  release ships a newer version that was tested with it, not whenever its maker publishes something new. Apps you
  added yourself are checked against their own source, as before.

- **A guide to Apps** (docs/APPS.md): getting apps, how updates work and go back, changing an app's Compose file,
  backups and removal.

- **A guide to Power** (docs/POWER.md): what happens when the power goes out, how the NAS comes back by itself,
  Restart and Shut down, and switching off at night.

- **A guide to shared folders** (docs/SHARED_FOLDERS.md): sharing a folder, who can open it, connecting from
  Windows and Mac, and Time Machine backups.

- **A guide to the Backup page** (docs/BACKUP.md): whether your files are safe, adding a copy, and getting a file
  back.

- **A guide to People** (docs/PEOPLE.md): adding family members, roles, a lost phone, and removing someone.

- **A guide to Storage** (docs/STORAGE.md): your drives at a glance, sleeping drives, the bays, and replacing a
  drive step by step.

- **A guide to Files** (docs/FILES.md): the Recycle Bin, earlier versions, share links and send-me-files links.

- **A guide to virtual machines** (docs/VMS.md): Linux, Windows 11 and Home Assistant in three steps, and why a
  machine may run slowly.

- **A guide to Kib** (docs/KIB.md): which folders it reads, who can use it, how it answers, and privacy.

- **A guide to notifications** (docs/NOTIFICATIONS.md): where alerts go, what you are told about, and your own
  alerts.

- **Weather asks where you are**: until you choose a place (or pick "Find it for me"), the weather card asks for one
  instead of showing another city's weather.

- **Hardware facts where you look for them**: processor, mainboard, BIOS and graphics are under Settings → About; the
  array and parity under Storage → Pools; the AI chip under Kib → Advanced; the load under Activity → Right now. The
  Hardware page keeps the cooling choice and points to each.

- **"Too hot" says what**: the Overview names the drive or the processor that is too hot and its temperature, and
  what to check. A sleeping drive is never woken for it.

- **Guides**: "Switch off when too hot" in the Power guide, and a new Hardware guide (cooling, quieter at night, where
  the facts about your NAS are). The desktop loads a little less code at start.

- **Device lists** (your own page, People) name the device ("Safari on iPhone") instead of a technical line.

- **Electricity with a UPS that reports only a percentage**: enter the UPS's rated power in watts (Settings →
  Power → Electricity) and Kiboto works out the electricity from its load.

- **Apps with a weakness under attack** are announced: an app flagged for the first time goes out as an alert,
  once, instead of waiting on the Security page.

- **A label stays with a file you move**: moving a file or folder in Files keeps its colour, and so do the
  labelled things inside a moved folder. After a rename or a move the colours on screen follow at once.

- **Ask Kib about electricity and damaged files**: "how much electricity does the NAS use" answers from the
  UPS measurement (today, 7 and 30 days, average watts), and questions about storage mention files the last
  check found damaged.

#### Fixes

- **The File Explorer's details panel no longer hides file names**: it lies over the list instead of
  squeezing it, so names keep their width (at some window sizes they shrank to nothing).

- **Quick look's Copy matches the file**: "Copy text" for text and CSV, "Copy image" for pictures, "Copy path"
  for everything else (it fetched a whole video or archive to try it as a picture). A ZIP or other archive
  says what it is and points to Extract instead of opening as a hex dump.

- **Kib's "Re-index" says what happened**: it reports that rebuilding started, that it is already running, or why it
  did not start, instead of nothing.
- **"Learning Results" shows the real numbers**: waiting files, the name of each file Kib could not read and why, and
  how many "Try again" recovered.
- **Kib reads one set of folders at a time**: a second "read now" while it reads says "Kib is already reading"
  instead of reading the same folders beside it, and "Index Path Now" runs in the background with progress and Stop.
- **Emptying Kib's index is confirmed on the server**, as forgetting one folder already was.
- **"Add to list" (was "Pull from Hugging Face") only adds the model to the list**; it no longer makes it Kib's model,
  or Kib's reader model, without asking.

- **A missed off-site backup is caught up**: a NAS that was off at its backup hour now backs up once it is on again,
  instead of skipping the day. A backup that fails is tried again once an hour, no longer every minute of its hour.

- **Restoring the backup of a removed app brings the app back**: its saved Compose file is started through the safe
  apply, which takes everything back if the app does not come up. A file that asks for access to the host is not
  started by itself; the message says so and where the file is kept.

- **The UPS sockets come back on when the power returns**: after a safe shutdown Kiboto asked the UPS to switch its
  sockets off and leave them off, so the NAS could not start again by itself. It now asks for "off, and back on when
  the power returns", reads the answer, and Power says whether your UPS can do it.

- **Every alert in your household's language**: alerts about drive checks, syncs, cloud copies, copies to another NAS,
  card imports, off-site backups, updates, malware and the ransomware guard were sent in English. They now follow the
  language set for alerts, like the rest.

- **Applying a Compose file goes back when a part stops right after its start**: the check looked once and took a
  container that exited a moment later for a working one. A part must now keep running for a few seconds (or be
  healthy, where it has a health check). Found by trying the apply on a real Docker engine.

- **App backups keep the app's command**: a restored app whose container runs its own command (not its image's
  default) came back running the default instead. Backups now keep the command and entrypoint. Found by restoring
  a backup on a real Docker engine.

- **Updates go back when the new version does not run**: an app whose new version crashed or stopped right
  after starting stayed broken. Now an app must keep running on its new version, or its old version comes back.
  Updating an app of several parts never leaves it half updated: if one part fails, the others go back too.

- **Kib in your language**: a new chat's title, the number of chats and a few Advanced texts in the Kib window
  were always English; screen readers heard the rename button in English. Settings → Kib no longer shows a bar
  with a single tab.

- **More of Kiboto in your language**: the SFTP card, read and write labels, "Ask Kib" in the dock and the main
  storage pool's name were English in other languages. Found by opening every Settings page in all five languages.

- **Virtual machines: the speed check in your language**: the dialog that explains why virtual machines run slow,
  and what to do about it, was always English.

- **App updates speak your language**: the Jobs centre and Activity now say in your language why an app update
  failed and whether its parts went back to their old versions.

- **Activity in your language**: the night switch-off, applying an app's Compose file and files received through a
  link now show in your language too.

- **Add your own app**: when a name cannot be used, the reason now shows in your language.

- **Power**: when Restart or Shut down cannot work from Kiboto, the reason now shows in your language.

- **Apps**: when backing up, updating or removing an app is refused, the reason now shows in your language.

- **SNMP, switch off at night and Dynamic DNS**: when a setting can't be saved, the reason now shows in your
  language.

- **Shared folders**: when a folder can't be shared (outside the storage folders, Kiboto's own data, a reserved
  name), the reason now shows in your language.

- **Backup**: a wrong passphrase, a folder outside the storage pool and the settings-backup checks now say what is
  wrong in your language.

- **Kib Search**: a search that fails now says so; before, the page showed nothing.

- **Setup on a phone**: the setup wizard's step names no longer run past the screen; the current step is named
  and the others show as bars.

- **Sign-in page**: its title said "Kiboto Toolkit" in German, Spanish, French and Chinese; now "Kiboto" like in
  English. The setup welcome likewise.

- **A new install's activity log**: it no longer starts with two "security update" warnings about sign-outs and
  revoked tokens that never happened on that install.

- **Applying a Compose file**: when it goes back, the Jobs centre now says why in your language.

- **Files**: when a new name can't be used (already taken, or not a valid name), the reason now shows in your
  language.

- **Calendar, Recycle Bin and new cloud drives**: the Calendar's filters and add row no longer run out of the
  window; the Recycle Bin's title says Recycle Bin instead of ".RecycleBin"; adding a cloud drive explains its three
  steps in your language.

- **Drive Health and Spotlight**: drive roles and the kind of each Spotlight result now show in your language, and
  values a drive could not report no longer say "Unknown".

- **Kib's model advice in your language**: the hardware summary, each model's fit badge, why it suits your NAS (or why
  not), what it is for and where it would run were always in English; they now follow your language, with sizes
  written your way.

- **Updates in your language**: when an update is rolled back or not applied, the reason (for example "the new
  version did not start") now shows in your language in Settings and the activity log, and the update progress
  lines no longer switch to English.

- **Security fixes in your language**: a one-click fix in Settings → Security now says what it changed in your
  language, in the message and in the activity log.

- **Safely eject in your language**: ejecting a pool now confirms it in your language instead of in English.

- **Desktop widgets in your language**: the network card says "All ports" instead of "combined", the weather card
  without a place says "Here" in your language, and the AI accelerator's state no longer runs past the card.

- **The desktop in your language**: the storage card says Running, Stopped or Online instead of Unraid's code words,
  the copy progress starts in your language, and widget titles fit without being cut off.

- **Phone home screen in your language**: the system status labels and the weather card no longer stay in English
  when the page opens.

- **AI chips card fits**: its title and the line under the gauges no longer run past the card ("AI Chips",
  "NPU and GPU ready").

- **Card copy settings**: every setting saves as you change it; choosing "Replace it with the card's copy" says that
  files with the same name are replaced (and that it happens without asking when copying starts by itself); the
  button that did nothing is gone.

- **Appearance and Power in your language**: the slider scales under Appearance, the UPS state ("On mains power", "On
  battery") and the "in use" badges no longer stay in English.

- **Windows in your language after a reload**: a window that reopens after a reload no longer shows in English, and
  button names for screen readers (Close, Delete, Edit and others) follow your language.

- **Accessibility**: switches on cards say their state to screen readers, drive cards no longer hold a button inside a
  button, small buttons and choices are easier to hit, the cloud drive form and calendar fields are labelled, and a few
  badges and counts are readable in every theme.

- **Slow connections**: when the language arrives late, Getting started and the desktop's tooltips still switch to it.

- **Screen readers**: the card copy settings, the widget switches and the theme badge in light mode are named and
  readable; the Kib access switches are easier to hit.

- **Card copy**: with card copy off, its settings are inactive (skipped by the keyboard and screen readers)
  instead of only faded.

- **Remote storage**: listing the folders of a remote failed every time; it works now.

- **Apps with a weakness under attack**: an app whose image merely shares a common word with a listed product
  (such as "backup") is no longer taken for that product.

- **Kib answers about the NAS with its real numbers**: asked about storage, Kib was told every pool had
  "0.0 GB", and its notes on disks and fans carried no names or settings. It now reads each pool's size and
  free space, every disk by name with its temperature, the fan profile and the NAS's address.

- **Kib knows the network**: asked for the gateway, the DNS servers or the link speed, Kib had nothing to read
  and said so. It now reads the ports that are connected, their speed, the main connection, the gateway and DNS.

## v2.0.3 (2026-11-16)
### 🏡 People, Backup and Notifications rebuilt, a home screen on phones, and Storage in plain words

People is one row per person with their own page, Add a person in three steps, household rules,
invites that carry folders and sign-in hours, and a choice of what happens to someone's files when
they leave. Everyone has My account. Backup opens with "Are your files safe?", has one place to get
something back and one way to add a copy. Shared folders say who can open them and how to connect.
Notifications reads top to bottom and says where alerts go. On a phone, Home is a home screen with
your widgets and the sections sit under Settings. Storage, Backup and the General page say what they
mean in five languages, Search settings finds pages, tabs and everyday tasks, and the last ZettNAS
names are gone.

#### Before you upgrade

- **zettnas.local no longer answers.** Use kiboto.local (or the name you gave the NAS in Settings) in
  bookmarks, mapped drives and saved shares that still point at zettnas.local.
- **The self-hosted hardware test runner** (tools/hardware-runner) registers as kiboto-hw-1 with the
  label kiboto-hardware. Re-register it if you run one. The fan watchdog reads the new heartbeat file;
  the old one is still written until 2.2, so an older watchdog image keeps working.
- **The backup job dialog backs up Kiboto's settings only.** Existing jobs keep running; new copies of
  your files are made with Add a copy on Backup.


#### Changes

- **Search settings finds the pages.** Spotlight (and "Search settings" in the sidebar) now lists
  every Settings page, found by its name or everyday words: "tailscale" finds Away from home,
  "battery" finds Power, "kids" finds People, in your language and in English. Pages your account
  can't open are left out.

#### Changes

- **Search settings finds tabs too**: "time zone" opens Time, Language & Region, "fan curve" opens
  Fans, "dropbox" opens Remote & Cloud Storage, and so on for the Event Log, drive bays, replication,
  the desktop, Ask Kib and the sharing services.

#### Fixes

- **Ports & Listeners shows the NAS's ports.** In the usual install it listed only the ports inside
  Kiboto's own container; it now reads the NAS's own list.

#### Fixes

- **Away from home says when it can't read the state.** The "Use from anywhere" card disappeared when
  its state could not be read; it now says so, with the reason and Try again.

#### Fixes

- **The Network page says when it can't read the layout**, on every part, with Try again. Before,
  the tiles showed "--" and the switch and Docker parts said "Loading…" for ever.

#### Fixes

- **People who may only look see Away from home without buttons that would be refused.** The
  connection stays visible; the connect form, Disconnect and Turn on HTTPS are replaced by a note.

#### Fixes

- **The Funnel checklist stops asking when you close its window.** The share-links and apps cards
  asked Tailscale every 5 seconds for 15 minutes, even with the window closed.

#### Fixes

- **Opening the Network page reads each thing once.** It read the layout and the Tailscale details
  twice, and Refresh on the Tailscale details did everything twice with two messages.

#### Fixes

- **Plain names on the Network page**: its title is "Network" (it was "Visual Network & Virtual Switch
  Inspector"), and the bond dialog lists "Ports in this bond".

#### Fixes

- **The NAS's address is read, not guessed.** Without an address line in the host's network file,
  Kiboto took the first address it found there, which could be the DNS server or the router; it now
  asks the host's own network instead. A new address from the router also shows within 10 minutes
  instead of after a restart of Kiboto.

#### Fixes

- **The Network dialogs work with a keyboard**: focus goes into a dialog when it opens, Tab stays
  inside, Escape closes it, and focus returns to the button that opened it.

#### Fixes

- **Away from home's connect choices are easy to tap on a phone**: each is a full row.

#### Changes

- **Search settings answers everyday tasks**: "add a person", "dark mode", "fan noise", "get a file
  back", "power cut" and about a dozen more, in five languages, each with the page it opens.

#### Changes

- **On a phone, Appearance, Calendar and Hardware have tiles**, so every Settings page is within two
  taps. Hardware shows with "Show advanced tools", like Power and Network.

#### Changes

- **A shorter Overview.** Settings opens on the status, then three tiles (Storage, Apps, Backup),
  each with one line in words ("73 GB of 97 GB used · 5 drives, all healthy", "4 apps, 4 running",
  "Newest copy outside: yesterday"), then Getting started while steps are open. The ten cards of
  links are gone; every page is in the sidebar. The Storage tile never says "healthy" while the
  status shows a drive warning.

#### Changes

- **My account, for everyone.** Your password, two-step sign-in and passkeys, where you're signed in,
  your data and (for administrators) API keys are now on one page: Settings → My account, also under
  your name in the top bar. They were split between Security and People.

#### Fixes

- **Ejecting a memory card no longer waits on every disk**: it flushes only the card itself. Before, one
  disk that stopped answering could leave the eject waiting for ever.

#### Changes

- **Away from home holds everything that reaches outside**: share links, apps and family access from
  anywhere moved there from Network's Advanced tabs. The three fixed Samba, NFS and SFTP cards are gone
  (Shared folders shows their real state).

#### Changes

- **Your other Kiboto boxes are on Backups, Home Assistant is on Notifications**: both moved from
  Network's Advanced tabs to the page that is about what they do.

#### Changes

- **Docker networks are in Apps**: under the installed apps, folded as "For experts: Docker networks".
  Network no longer has a Docker tab.

#### Changes

- **Network is one page**: This NAS at home, Network ports, Wiring and What answers on this NAS, one
  under the other, with no tabs. **Away from home** is a page of its own in the sidebar.

#### Changes

- **Network says where the NAS answers at home** in one sentence, with Copy, and shows one row per
  network port (Connected or Not connected, and the speed) instead of a drawn switch and a wide table.

#### Changes

- **Tailscale options are on Network**: "Reach other things at home" and "Use your home internet when
  away" moved there from Away from home.

#### Changes

- **Lost phone or tablet?** An administrator can sign someone out on every device and turn off their
  two-step code, so they can set it up on a new phone. It needs the administrator's own password, and
  the person is told.

#### Changes

- **An invite can carry shared folders and sign-in hours**: choose what the person may open or change
  and when they may be signed in; they get it when they accept the invite.

#### Changes

- **Deleting a person asks what happens to their files**: keep them in a renamed folder, give them to
  someone else, or delete them. A name used again starts with an empty folder.

#### Changes

- **A new person chooses their own password** when they first sign in (ticked by default in Add a
  person). Only someone who can set up the NAS sees the setup wizard after signing in.

#### Changes

- **One sign-in for the family's apps keeps up by itself**: adding, renaming or removing a person, or
  a new role, reaches it within seconds; "Update people now" is no longer needed for that.

#### Changes

- **People keeps itself up to date**: someone accepting an invite, a change to a person, or a sign-in
  or sign-out shows up on its own while the page is open.

#### Changes

- **People shows one row per person**: role, where they are signed in, two-step sign-in and storage
  limit at a glance; people you invited show up as rows too, with Cancel invite.

#### Changes

- **Each person has their own page**: open someone in People to change their name, role, limit and
  hours, see where they are signed in, reset their password, handle a lost phone, download their data,
  or turn them off or remove them, all in one place.

#### Changes

- **Add a person in three steps**: who they are, what they can use, and how they get in (an account
  now, or an invite link with a message to copy). "Add another like Mia" keeps the same role, folders
  and limits.

#### Changes

- **Household rules on People**: "Adults must use two-step sign-in" is one choice (it says how many
  adults still need to set it up), and what kids and guests may do with Kib sits next to it.

#### Changes

- **People is calmer**: one button in the header (Add a person), the family set-ups together under
  "For the family", and the all-folders grid, per-role two-step sign-in and company sign-in under a
  closed Advanced.

#### Changes

- **Backup opens with "Are your files safe?"**: one word with an icon (Fine, Needs a look, Failed),
  when the newest copy outside this Kiboto was made, and only what needs a look, each with one button
  (Back up now, Save the recovery kit, Open).

#### Changes

- **Get something back**: one place on Backup to restore. The Recycle Bin first, then a file or folder
  (pick the folder and the day), a whole folder as it was, or everything from an off-site backup.

#### Changes

- **Sign-in hours for school days and weekends**: two rows, each with its own times or off. Hours set
  before keep working as they were.
- **Roles say what they can reach**: administrators and storage admins can open every private folder,
  app managers can give apps most data folders, backup managers can bring back anyone's files.
- **The family set-ups are in Apps** (For the family): the device filter, calendar and contacts, and
  one sign-in for apps. People shows each one's state with Open in Apps.

#### Changes

- **Add a copy** on Backup opens the same guide as "Protect this Kiboto", which can now back up to
  another Kiboto you paired, and has More options (the time, versions kept, somewhere else).
- **Paused backup jobs** say Paused and can be switched back on.

#### Changes

- **The backup job dialog backs up Kiboto's settings** on a schedule, nothing else; copies of your
  files are made with Add a copy. Existing jobs keep running.

#### Changes

- **Backup reads top to bottom**: are your files safe, get something back, copies outside this
  Kiboto, earlier versions on this Kiboto, phones and computers; the rest is folded under More.

#### Changes

- **Shared folders say who can open them**: "Anna and Ben can change it. Mia can view it.",
  administrators included. On Unraid and TrueNAS it says the host decides over the network.

#### Changes

- **Who can open it**, per shared folder: every person with No access, Can view or Can view and
  change; administrators shown as they are, guests can view at most.

#### Changes

- **How to connect**, per shared folder: the address for Windows and for a Mac with Copy, which name
  and password to use, and the separate password for people with two-step sign-in, made in place.

#### Changes

- **Shared folders** is the page's name; the folders come first, and SFTP with each service's state
  is folded at the end under "Other ways to connect".

#### Changes

- **Backup's buttons follow your rights**: a backup manager no longer sees controls that only answer
  "not allowed" (bring back everything, the recovery-kit connect, the USB ticks, the settings file,
  the monthly disk check).

#### Fixes

- **Spotlight's App Catalog** and the HTTPS guide's apps button open the Apps window's catalog; they
  opened a hidden page.

#### Changes

- **The hidden Settings page for apps is gone**, with about 1,700 lines that still drew and refreshed
  it. Apps live in the Apps window, which reloads its list after an install or a clean-up.

#### Changes

- **The old Add and Edit person dialogs are gone**; Add a person and the person's page replaced them,
  and the first load is a little smaller.

#### Changes

- **Backup opens with fewer requests**: what is folded (More, and the list of every earlier version,
  which reads the pool's folders) loads only when you open it.

#### Changes

- **Files asks for nothing before you open it**, and reads the folder and the drive list once when you
  do (it read them twice), so sleeping drives are left alone.

#### Changes

- **General starts with Software update**; the server's technical details are folded under This server.
- **Backup in plain words**: "Copies outside this Kiboto", "Folders that keep earlier versions", Browse,
  Check the backup, Remove from Kiboto, App backups; in five languages.

#### Changes

- **Send alerts says where alerts go** ("Alerts go to e-mail and Telegram."), and says in amber when
  nobody would be told that something broke.

#### Changes

- **Help improve Kiboto** is at the end of General, next to the report for support.

#### Changes

- **This server** on General is titled with the server's own name.

#### Fixes

- **The monthly disk check** no longer reads "Off off: a scrub spins up…"; it says once that turning it on
  wakes the disks once a month.

#### Changes

- **The last ZettNAS names at run time are gone**: the hardware runner and the fan watchdog's heartbeat
  use Kiboto's names (the old heartbeat name is still written until 2.2 for older watchdogs).

#### Changes

- **zettnas.local no longer answers**: the NAS is found as kiboto.local, or by the name you chose in
  the settings (names you used before that still answer). A name saved before the rebrand becomes kiboto.

#### Changes

- **Notifications reads top to bottom**: Send alerts with its test, this device, where alerts go as rows
  (e-mail, Telegram, Discord, ntfy; the webhook and Apprise folded under More services unless in use),
  what to tell you about in household words, and How often with the limits folded under Fine-tune and
  named for what they do. The Cameras card shows only when Frigate runs here.

#### Changes

- **Storage speaks your language**: bays, pools, drive health, cloud drives and WebDAV no longer show
  English capitals (BAY, VACANT, LOCATE, HEALTHY, "used / total", Mounted at, Start Server). A pool says
  "9.1 TB of 16 TB used", a drive is Healthy, Asleep, Failing or Needs a look, and Locate is "Find this drive".

#### Changes

- **A home screen on phones**: Home shows how the server is doing and your desktop widgets (clock,
  weather, system, network, storage and the rest you chose), one per row. Every section as a tile now
  lives under the Settings tab, and a page opened from there keeps Settings lit.

#### Changes

- **Storage labels stop shouting**: "Which drive is in which bay", "Kind of case", "Number of bays",
  "Drives in this pool", "Check for errors" (was "Scrub pool") and "Asleep" (was STANDBY), in five languages.

#### Fixes

- **Organize Media never replaces a film or episode already in the target folder**: the one that is
  there stays and you are told how many were kept. Asking for links (to keep seeding) no longer turns
  into a move when a link is not possible; those files stay where they are and you are told why.

#### Fixes

- **Files says what happened**: a search with no hit says "Nothing here matches …" with a way to clear it
  (it said "This folder is empty" or showed a bare list), and a folder that can't be opened says why in
  the list, with Try again and Back, instead of leaving the old folder on screen under a pop-up.

#### Fixes

- **The File Explorer opens at a usable size** the first time (up to 1000 × 640, inside the screen), with
  the whole toolbar and every column showing. It opened at the smallest size, 480 × 320.

## v2.0.2 (2026-11-12)
### 🧭 A new Settings sidebar, five themes, honest pages, and remote access cut down to what works

The second half of the Settings review. Pages no longer show sample values or say "Everything is fine"
when they don't know; the event log keeps what happened and opens the page that deals with it; Apps,
Shares, Virtual machines, Power and Kib say only what is true. Appearance has five themes in dark and
light, saved with your account. Settings has a new sidebar with search. The Network page shows what
the host really has. Away from home is one card for Tailscale or NetBird, under a line that says what
reaches the NAS from outside, and the Tailscale options you keep survive restarts. Where Kiboto manages the host, a pool can be deleted with its drives erased.

#### Before you upgrade

- **Kids and guests keep only the folders shared with them.** On an install where they could still
  open every shared folder, the first start of 2.0.2 applies the security check's fix once, as new
  installs have had since 2.0.1, and an alert names who changed. Share a folder with someone again in
  Shared folders if they need it.
- **WireGuard, Tailscale SSH, Taildrop, Ping and the old Serve and Funnel switches are gone.** Their API
  calls answer 410 with what replaced them. Tailscale itself, "Reach other things at home", "Use your
  home internet when away", share links, apps and family access from anywhere stay.
- **Network settings Kiboto cannot apply are refused.** On Unraid and other hosts that manage their own
  network, changing an address, bond, bridge, VLAN, speed or packet size answers 409 with where to
  change it (in Unraid: Settings → Network Settings). Addresses saved but never applied are cleared.
  New Docker networks are bridge networks.
- **Settings pages have new names and places.** Old links and bookmarks still open the right page.
- **"Clear all" in the bell and the "Clear Event Log" button are gone**; entries leave by themselves
  after 90 days. `DELETE /api/events/clear` still works and records who cleared the log.


#### Fixes

- **No sample values on the pages.** Seventy-four places in Settings and on the desktop were shipped
  with a believable reading written in: "Score: 100/100", "v1.9.1 • Stable", "Online", a board, a
  processor, a graphics chip, a UPS. The real value was meant to replace each one; where its load
  failed, or before it arrived, the sample stood there as if it had been measured. They now show a
  dash until the real value is known, and a test keeps new ones out.

#### Fixes

- **A kid who signs in outside their hours reads why in their own language.** The sign-in page
  showed an English sentence from the server ("This account can be signed in every day
  09:00-20:00 (server time)"). It now says it in the person's language, with the days written out.

#### Changes

- **One way to say "loading", "could not load", "nothing here" and "you can look but not
  change".** Pages had their own way for each, or none. There is one block for the four now, in
  five languages; the Storage page uses it first, and the other pages take it as they are worked
  on.
- **Texts from the server can be shown in your language.** The server can now say how a sentence
  was made (which text, with which values) beside its English form, and every error message on
  screen uses that when it is there.

#### Fixes

- **The Overview no longer says "Everything is fine" when it does not know.** A check that failed
  on the server was dropped without a word and the rest was drawn as green; a request that failed
  removed the box, which reads as "nothing wrong". The box now has a state for "checking" and one
  for "Kiboto could not check how things are", with the reason and "Try again", and it says when
  some checks did not run. While an account still has to change its password, the box says so
  instead of staying empty.
- **One status box instead of two that could disagree.** A green "Everything is fine" sat above an
  amber "No copy of your files outside this NAS yet". A missing or old copy is now one of the
  things to look at, in the same list.
- **Status rows say "Problem" or "Needs a look" in words, with an icon.** A failing drive and a
  late backup differed only by the colour of a thin border, and the headline was amber for both.
- **"Protect this NAS" is offered only to someone who can set a backup up.** A family member got
  the button and then "Permission denied"; they are now told to tell the person who manages
  Kiboto.
- **"The server is too hot" opens Hardware**, not the Event Log. The addresses `#/hardware`,
  `#/appearance` and `#/overview` open their pages, `#/activity` opens Activity, and the Event Log
  is `#/events`.
- **The status is read again once a minute while the Overview is open**, and the page no longer
  jumps when the answer arrives.

#### Fixes

- **Switching "Advanced" on no longer shows a family member the pages their role hides.** The
  switch and the role filter wrote over each other. The Overview's cards now follow the role as
  the sidebar does, a heading with nothing under it is hidden, and a page a person may not open
  is not opened by a link, an alert or the page remembered from before a reload either.
- **On a phone, the browser's Back closes Settings.** It did nothing there: Settings counted as
  a question on top of itself.
- **The Advanced switch stays in reach.** With it on, the switch itself was below the fold. It now
  sticks to the bottom of the sidebar, and in a narrow sidebar it is an icon like the entries
  above it instead of a bare checkbox. Switching it off while on one of its pages goes back to
  the Overview, and a choice that could not be saved to the account is said.
- **Between phone and desktop width, Settings shows its pages again.** Every entry of the strip
  kept the desktop's full width, so only "Overview" was visible.
- **Signing out closes every window**, and the windows that reopen after a reload are remembered
  per person. The next person to sign in on a shared computer got the last person's pages.
- **Smaller repairs in Settings.** A link to the old Apps section opened the Apps window and
  Settings together; Enter on an Overview card opened its page twice; clicking the Users or
  Backup tab left "Settings" highlighted; the Virtual Machines desktop icon ignored the
  Advanced switch and the role; and after a change of language the Advanced caption, the phone's
  tiles and Spotlight stayed in the old one.

#### Fixes

- **The event log keeps what happened.** It held the 100 newest entries, so a busy day pushed a
  failed backup out of the list. Entries are now kept for 90 days, like File activity. What the
  log held before the update is carried over.
- **Two things that happen within a minute are both recorded.** A second entry with the same
  title within a minute was dropped: a second blocked address, a second failed copy. An
  unchanged report within the hour is now counted on its entry ("3 times") instead of dropped,
  and a fault that continues is written again right after the log was cleared.

#### Changes

- Every event has an id, the name of its kind and the place that deals with it. The bell, read
  marks and links to an entry build on these in the next steps.

#### Fixes

- **What reaches your phone is also in the event log.** A failed backup, a backup that is
  overdue, a pool that lost a disk, a sync that stopped, a failed drive test: these went out as
  alerts and left no entry on the NAS, and with no alert channel set up they left no trace at
  all. Every alert now writes an entry at the moment it is raised, whether or not a channel is
  set up, and the entry knows the page that deals with it.
- **"Did last night's backup run?" has an answer in the log.** A finished backup, off-site
  backup, replication, cloud sync and two-way sync each write an entry, also when the job's own
  notifications are turned off. Runs of the same job within an hour are counted on one entry.
- **The shared log names the threat, not the file, when the malware scan moves a file to
  quarantine.** Camera alerts from Frigate and sign-in alerts stay out of the log that everyone
  with the view right reads.

#### Changes

- **The live stream sends only the log entries that are new.** One new entry sent the whole event
  log again, up to 100 entries, to every open page. For API users of `/api/stats/stream`: between
  the full messages (every five minutes) new and changed entries arrive as `events_new`, a list
  to merge into `events` by `id`; `events` itself is still sent in full with every keyframe and
  when the log was cleared. `/api/stats` is unchanged.

#### Fixes

- **The bell and the entry window speak your language.** The Event Log showed an entry in the
  reader's language while the bell, its preview in the dock and the window that opens for an
  entry showed the server's English ("Power is back" in the log, "Utility Power Restored" in
  the bell). All four now draw an entry the same way, and follow a change of language at once.
  "10m ago" is "10 minutes ago" in the person's language.
- **An entry opens the page that deals with it.** The entry window guessed the page from English
  words in the text, the first of fourteen patterns winning: a backup that "could not copy" was
  filed under the card slots, with a button to the card settings. The page now comes from the
  entry itself.
- **An entry that is reported again says so**: "3 times, the last at 14:02", and it counts as
  unread again.

#### Changes

- **The bell shows what needs a look.** It listed every entry, so a made zip and an emptied
  Recycle Bin counted as unread. It now lists problems and things to look at; everything else is
  one click away in the Event Log, from a link under the list. The "Info" filter is gone.
- **Read marks follow the person.** They belonged to the browser: read on the laptop was unread
  on the phone, and the next person on the same browser inherited them. "Mark all read" is saved
  with the account.
- **"Clear all" and "Clear Event Log" are gone.** "Clear all" in the bell hid entries on that
  device only while the log kept them. "Clear Event Log" deleted the log for everyone, with no
  undo and no record of who did it. Entries leave by themselves after 90 days. For scripts,
  `DELETE /api/events/clear` still works and now leaves an entry that says who cleared the log.
- The Event Log is called "Event Log" (it was "System Event & Audit Log"), and its description
  no longer promises drive wake-ups and sign-ins, which it never recorded.

#### Fixes

- **The history chart says when it has nothing to show.** While loading, with no history yet and
  after a failed load it showed five buttons and a blank area; the error went to the browser
  console only. It now says which of the three it is, with "Try again", and is read again every
  five minutes while it is on screen. It was read once, when the page opened.
- **The chart no longer draws values nobody measured.** A sleeping drive is stored with the
  temperature it had when it fell asleep, so it got a flat line and a number; it now has a gap,
  and the row of values says "Asleep". On 7 and 30 days, drive temperatures and fan speeds were
  one arbitrary sample per period next to averaged processor values; they are averages now, a
  drive's over the time it was awake. The drive axis was fixed at 15 to 65 °C and the fan axis at
  0 to 3,500 RPM, so anything beyond left the chart; both fit their values now.
- **The row of values above the chart says what it is**: "Stored reading from 14:05", or the
  average of the last 30 or 120 minutes on the longer ranges. It looked like a live reading and
  mixed live network numbers into stored ones.
- **Fans are "Fan 1", "Fan 2"…, as many as the machine reports.** The chart named three fans
  after one machine's layout, with different names in the row of values and in the chart.
- **The chart can be read in light mode**: its text takes its colours from the theme (the legend
  had a contrast of 1.4:1), and its words and times follow the language.
- **The mouse wheel scrolls the page over a chart**; Ctrl + wheel zooms. The wheel always
  zoomed, so the page could not be scrolled there.
- A zip being made is listed as "Make an archive from 2 items" in Jobs (it read "Transfer 2
  items to /folder"), and the Activity card on the Overview no longer promises live readings and
  card copies, which that page does not have.

#### Changes

- **"Export my data" includes the event-log entries that name you**, and erasing an account
  replaces its name in them with a pseudonym, as it does in the security log and in File
  activity. `docs/PRIVACY.md` describes the event log: what it holds, for how long, who reads it
  and what is kept out of it.

#### Fixes

- **The list of apps shows how each app really is.** It had two looks: green for "running" and
  grey for everything else. An app whose health check fails was green; an app that had crashed,
  or was caught in a restart loop, was the same quiet grey as one somebody had stopped. Each row
  now says Running, Needs a look, Keeps restarting, Stopped unexpectedly, Stopped or Paused, with
  an icon and, where the server knows it, why ("It ended by itself with error 1", "It was ended
  for using more memory than it may"). Kiboto remembers its own stops, so an app you stopped is
  not reported as crashed.
- **The line above the list is true.** It read "Docker Socket Active • Live Sync" as fixed text,
  whatever Docker did. It now says "All 7 apps are running", "1 app needs a look", "1 app stopped
  unexpectedly", that Docker was not found, or that Docker stopped answering and the list is
  from an earlier time. A list that could not be read says so; it was drawn as "no containers".
- **A paused app can be resumed and an app in a restart loop can be stopped** from its row. Both
  were offered "Start" only.
- **Messages about an app are sentences in every language**: "jellyfin is stopped." It was
  'Container "jellyfin" successfully stoped.' in English and "jellyfin: stop erledigt" in German,
  with the raw action word pasted in; the same for actions on a selection.

#### Changes

- For API users: each entry of `GET /api/docker/containers` gains `condition`, `needs_look`,
  `health`, `exit_code`, `restart_count` and `reason`, and `GET /api/docker/status` says whether
  Docker is there and answering and how old the list is. The live stream carries the same as
  `docker_state`.

#### Fixes

- **"Check for updates" says "up to date" only when it found out.** It answered "All containers
  are up to date!" when Docker did not answer, and also when the place an image comes from could
  not be reached. It now says that the check could not run, or names the apps it could not check.
- **"Update all" says what was updated and what was not.** It always answered "All container
  updates dispatched.", whatever failed.

#### Fixes

- **Removing an app: a copy that cannot be made stops the removal.** The dialog offers to keep a
  copy of the app's set-up and data folders first. When that copy failed, the app was removed all
  the same and nobody was told. The app now stays, with the reason, and can be removed without a
  copy by unticking it. For API users: `DELETE /api/docker/containers/{id}` answers 409 in that
  case.
- **"Stop the container first" stops it.** It ended the app at once, with no time to finish what
  it was writing; it now gets the usual ten seconds.
- **The message after removing an app is true.** Every removal read "permanently destroyed", also
  when a copy had been kept; it now says where the copy is, and when the app's image was kept.

#### Fixes

- **The stack editor says what its buttons do.** "Redeploy" and "Save and redeploy" promised to
  apply the Compose file; the server restarts the stack's apps as they are and never applies a
  file (a deliberate security choice). The hint now says that saving changes the file only,
  "Redeploy" is gone because it was "Restart" under another name, and "Save and redeploy" is
  "Save and restart". A Compose file written by Kib is shown with the truth: Kiboto can save it
  but cannot start a new stack from a file yet.
- A stack's Start, Stop and Restart answer in sentences ("The apps of this stack are stopped.")
  instead of 'Stack action 'stop' completed!'.

#### Fixes

- **Words in the app list and the catalog that were English in every language are translated**:
  "Standalone", the "UPDATE" badge, "Built-in", and the catalog's ratings "Safe", "Review" and
  "Elevated" (now "Safe", "Read first" and "Wide access", with a sentence that says what "Safe"
  means). "Network Map" was a network adapter in German and French; the Spanish column title
  "Estado y Tiempo" is "Estado y tiempo en marcha".

#### Fixes

- **Restoring an app backup says what became of the app.** It said "successfully restored (0
  paths restored)" every time, and the server reported the app as recreated when nothing had
  started. A running app is now stopped while its folders are written back and started again
  afterwards (the archive was unpacked over the folders of a running app). The message says how
  many folders came back and whether the app runs again, stays stopped, or is not installed any
  more, in which case its Compose file is kept for installing it again. The question before it no
  longer promises a ".pre_restore" copy that was never made.

#### Fixes

- **Smaller repairs in Apps.** The clean-up figures stayed on "Loading…" for ever when they could
  not be read; they say "Not known" now, and their words are translated. A stack's "Web UI" links
  pointed at the literal address "[HOST]". The message after backing up an app always named the
  file "archive.tar.gz"; it names the real file and its size.

#### Fixes

- **A virtual machine that would take the memory the NAS needs does not start.** Memory was
  checked once, when a machine was created, against the machines running then; starting it later
  checked nothing, so a second large machine could take what the NAS itself needs. A start now
  says how much is left and what to do, unless the machine was set to allow more memory than is
  safe. A start, and a new disk, are also refused when Kiboto's data folder, where machine disks
  are kept, has too little free space.
- **A machine set to "Start with the NAS" that does not start leaves an entry in the event log**,
  with the reason; it was in the server log only. When a restart fails, the reason is shown
  instead of a general error.

#### Fixes

- **Shares no longer says things that are not true.** The SFTP card named a program and a
  "chroot jail" that do not serve SFTP; it showed "Stopped" when its status could not be read; its
  sample commands used "admin" when no SFTP user existed. Every share card carried WebDAV and SFTP
  tags, although only administrators without two-step sign-in reach shares that way. Three cards
  on the Network page said "ACTIVE" as fixed text, and the "Sharing services" button led there.
  The people list in the dialog for a new share called an address the server does not have and
  never loaded; it is replaced by a note that people are set under Users.
- **"Stop sharing" says that the folder and its files stay.** The question only asked 'Remove the
  share "x"?' and made you type the name.

#### Fixes

- **Alert settings are saved as you change them.** The master switch, the kinds of alert, the
  limits, the daily summary and the language waited for "Save Settings" at the top of the page,
  and leaving the page lost the change without a word. Each change is now saved at once and says
  "Saved."; a save that fails says so. The "Container crashes" box is gone: no code sends that
  kind of alert.

#### Fixes

- **The Overview and the security check agree.** The Overview said "Everything is fine" while the
  security check, a few clicks away, showed red rows. Serious findings of the security check
  (critical or high) are now one row on the Overview that opens Settings.

#### Fixes

- **Every row of the security check leads somewhere.** Ten kinds of row did nothing when clicked.
  A row with a one-click fix now offers it (Kiboto asks first); the others open the place where
  they are dealt with.

#### Changes

- **The last traces of the old name's short form are gone.** Names inside Kiboto that still began
  with "zn" (from ZettNAS) begin with "kb": the page's style names, temporary files while an
  upload or a photo import runs (".kb-upload-…", ".kb-import"), the sign-in cookie used during
  single sign-on, and the names in logs and test containers. Nothing to do on upgrade: passwords
  stored in the old wrapped form keep working and are rewritten at the next sign-in, and a
  staging folder an interrupted import left under the old name is still tidied up. A sign-in
  through single sign-on that is in progress during the upgrade has to be started again.

#### Fixes

- **The security check is one list.** Two scripts drew it from two addresses with different checks
  and colours, and whichever answered last won. The two rows only the older one had (the default
  "admin" account, a second administrator) are now in the one list as suggestions, without points.
  Each row says Passed, Suggestion or Needs action in your language.

#### Fixes

- **The security check speaks your language.** Its rows were English in every language. Each row's
  name, and the sentence under it where Kiboto knows what goes into it, now come in English,
  German, Spanish, French and Chinese.

#### Fixes

- **No fixed English left on the four Settings tabs.** The two-step sign-in button, the uptime
  heading and its "3d 4h" figure, the update channel's name, and a few update and support messages
  were English in every language.

#### Fixes

- **An app's live log shows that app only.** With "Follow live" on, the next app's lines were added
  under the previous one's, and on a stopped app the last lines came again every few seconds. The
  log now starts fresh for each app and says when it has ended.

#### Fixes

- **An app's hidden settings show and copy their real value.** On the Environment tab, the eye and
  the copy button used the dots of the mask. They now fetch the value, for people who manage apps;
  others are told they may not see it, and nothing is copied.

#### Fixes

- **The Compose tab says where its file comes from.** With secrets hidden it showed a file rebuilt
  from the running app under a "Read from Disk" badge. The badge now follows what is on screen.

#### Fixes

- **Editing an app keeps its Docker volumes.** The Edit form showed a volume as Docker's internal
  folder for it, and saving turned the volume into that plain folder. Volumes now show and save by
  their name.

#### Fixes

- **Shared folder cards show access the right way round.** "PRIVATE" (the safe state) was amber and
  "PUBLIC" (no password) green, in English capitals. They now read "Private" with a lock in green and
  "No password" with a warning sign in amber, in your language. "Create Share" no longer opens its
  dialog twice per click.

#### Fixes

- **A shared folder's usage bar is its own.** On systems Kiboto manages, every card showed the whole
  pool's "used", so a folder made a minute ago looked as full as the others. A card now draws a bar
  only where the figure is the folder's own (Unraid reports it per share), and otherwise shows the
  free space on its pool.

#### Fixes

- **Virtual machine cards show only real figures.** Every running machine said "vCPU load 0 %" and
  "Memory used 0.0 / N GB", values Kiboto never measured, and the phone menu always said "2048 MB".
  The meters now appear only when measured figures exist, and the menu shows the machine's memory.

#### Fixes

- **More installer downloads finish.** TrueNAS, Fedora and the Windows driver disc carried checksums
  that matched no file, so they downloaded in full and were then deleted; Ubuntu 24.04.1 and
  Fedora 40 had moved to their vendors' archives. The addresses and checksums now come from the
  vendors' own lists, and the driver disc is a fixed release (0.1.262). The Windows Server trial is
  still unavailable from Microsoft's old address.

#### Fixes

- **Installer images can be deleted, and the drives stay asleep for the machine list.** Images
  downloaded or uploaded to the default installer folder could not be deleted. And opening the
  virtual machines window, Refresh and every finished action read the installer folders, a pool
  folder too, which can wake sleeping drives; they are now read only when a dialog that lists
  installers opens.

#### Fixes

- **Restoring a virtual machine backup is safe.** It read each file, the whole disk image included,
  into memory at once, ran over a running machine, and the server never asked. The disk is now
  copied in pieces and put in place only when complete, a running or paused machine is refused
  with "shut it down first", and the server asks for confirmation.

#### Fixes

- **Apprise can be switched off.** Its dialog's "Enable this channel" was ignored, and the addresses
  always sent. The switch is now kept and obeyed; addresses saved before stay on.

#### Fixes

- **More shared folders show their own size.** Where a folder is its own ZFS dataset, or a Btrfs
  subvolume with quotas on, its card now shows a real usage bar (against its quota when it has one),
  read from the filesystem's own figures without opening any files, so sleeping drives stay asleep.

#### Fixes

- **Turning protection off asks first.** Switching off the ransomware guard, its guard files or the
  malware scan now asks, and requiring two-step sign-in for a role says first how many people in it
  will only be able to set it up. "Lift the freeze" uses Kiboto's own dialog, "Unblock" says whether
  it worked, and "Turn off admin" says that it signs you out when you are "admin".

#### Fixes

- **About & Updates fits a phone.** The update channel buttons and "Check for Updates" stood in one
  row wider than the screen, which pushed the cards past its left edge. They now wrap.

#### Fixes

- **The Compose safety check and the app terminal speak your language.** The twelve warnings about
  settings that give an app power over the NAS, and the terminal's own lines, were English in every
  language.

#### Fixes

- **Installing an app speaks your language.** The progress lines while an app installs (preparing
  folders, downloading the image, ports in use, done) were English in every language. Lines that
  pass on Docker's own message stay as Docker wrote them.

#### Fixes

- **A failed virtual machine action says what failed.** Backups, restores, uploads, deleting an
  image, resizing a disk and the screen picture answered one generic sentence. They now say what
  failed and, when the reason is a plain one (no space left, permission denied, read-only), why.

#### Fixes

- **The security check works with a keyboard and a screen reader.** Each row was a button with
  buttons inside, which screen readers cannot reach. "Review" and "Configure" are now real buttons,
  named after their row, beside the one-click fix.

#### Fixes

- **The Power page shows only what the UPS reports.** With no reading it showed "120.0 V", a full
  green battery ring and "120V / 60Hz Nominal"; the watt figure assumed a 900 W UPS; the top bar and
  the widget said "100 %" for an unknown charge. Unknown values now say so.

#### Fixes

- **The battery test says whether it was sent.** With no UPS that takes the command it answered
  "Done" and wrote a test into the history. It now says the test was not sent and why; when the UPS
  accepts it, the history says "sent", because the result is shown on the UPS itself.

#### Fixes

- **The power-cut practice run no longer writes a power cut into the history.** After the run, the
  history said "Mains power restored" for a cut that never happened. A real cut during a practice
  run is still recorded.

#### Fixes

- **Refresh on the Power page says one true thing.** It showed two messages, one of them "UPS
  settings saved" though nothing was saved; a failed refresh said nothing. And the sidebar badge no
  longer stays red after a USB access problem has gone.

#### Changes

- **The Power page says where things stand in one sentence.** No battery backup (a neutral look,
  not a warning), on mains power, the UPS needs a look, a power cut with the minutes left, or a UPS
  Kiboto cannot read. Under it, always: who switches the NAS off when the battery runs out, in red
  when nothing can.

#### Changes

- **Power shows when it matters.** With Advanced off, the Power page was hidden even during a power
  cut. It now appears in Settings, on the phone and on the desktop whenever a UPS is found or the
  power is out.

#### Fixes

- **A power cut is said, not only coloured.** The top bar, the Power badge in Settings and the
  Overview card showed "64 %" with an amber dot. They now show a lightning sign and say "Power cut"
  to screen readers and on hover; a home without a UPS reads "No UPS" instead of "Offline".

#### Fixes

- **Two Power switches say what they do.** "Gracefully terminate Docker database containers" only
  chose how long apps get to close (they are always stopped); it now says so. "Turn the UPS sockets
  off" is greyed, with the reason, where it cannot work. The page also says honestly that starting
  again by itself after a power cut is not proven yet.

#### Changes

- **A home without a UPS sees a plain Power page.** Instead of a full green battery ring and live
  shutdown settings, it says "No battery backup" and offers "Set up a UPS"; the rest of the page
  opens from there.

#### Changes

- **The Overview says more about power.** Besides a power cut, it now says when a UPS is found but
  cannot be read, when the UPS stopped answering during a power cut, and when nothing can switch the
  NAS off once the battery runs out.

#### Changes

- **Light mode picks up more of its own colours.** Some teal accents, grey text and panel shades
  that stayed dark-mode colours in light mode now use the light palette. Dark mode looks the same.

#### Changes

- **Five themes, each in dark and light.** Appearance → Desktop Theme now offers Lagoon, Fjord
  (cool blue and slate), Moss (soft green and pine), Heather (soft violet and plum) and Canyon
  (terracotta and sand). Every theme comes in Dark, Light and Auto (which follows your device), and
  True black is an option for dark mode. A Tint slider sets how strongly the theme colours the
  panels, from Subtle to Strong. Status colours stay the same in every theme.
- **Your look follows you.** Mode, theme, tint, True black and your own accent are saved with your
  account, so they appear on every device you sign in on. A theme chosen before this update is
  carried over: Sapphire becomes Fjord, Emerald becomes Moss, Amethyst becomes Heather, Amber and
  Crimson become Canyon, Daylight becomes Light mode and Pure OLED Black becomes True black.
- Light mode's page behind the desktop is light again (it showed a dark page under the windows).

#### Changes

- **One name: Power.** The Power page, its widget, the Mission Control tile, the event button and the
  history now all say "Power" (before: "UPS & Power", "Power & Battery Cockpit", "Power Integrity &
  Outage Ledger" and others). The page says what it is for: what happens when the power goes out,
  and whether your NAS starts again by itself.
- **The practice run says what it does.** Its dialog no longer promises a diagram, banner and log
  that do not react; it says that nothing is switched off and no app is closed. Its answer (who would
  switch the NAS off in a real power cut) stays on the page with the date of the last run, in your
  language, instead of a pop-up that vanished after a few seconds.

#### Changes

- **The two fan choosers agree.** A cooling mode chosen on the Host tab now shows on the Fans tab
  too, and the Host tab no longer highlights a mode the fans are not in.
- **Fan modes say what they do.** Quiet, Balanced, Performance and Full are fixed speeds; they are now
  labelled with the real speed (37, 66, 85 and 100 %) and ask before they are used, because a fixed
  speed does not follow the temperature. The speed slider starts at 32 %, the slowest the fans run,
  and applies when you let go.
- **The cooling mode leaves the light alone.** Choosing Quiet no longer dims the light to 20 %.
- A refused cooling change says so and shows the mode the fans really have.

#### Changes

- **Kib's switch says what it does: "Kib reads my files".** Switched off, Kib stops reading your files
  and describing your photos; chat and search keep working with what it already knows.
- **The AI page and the guides say only what is true.** No more "0 wakeups", "Zero Disk Wakeups" or
  "100 % Standby-Safe" (nothing counted them); the drive line shows how many drives are awake and
  asleep. The privacy page now says that the index and chats are encrypted only with a data key,
  that the Web switch is remembered in your browser, and it lists the optional servers you can set
  (Immich, a reranker, speech to text, photo search, a separate model for reading files) and what
  each receives.

#### Changes

- **The AI page in German, French, Spanish and Chinese.** No more "RAG" tab or technical leftovers
  (index file names, "Matryoshka truncation", "LLM", "NVMe-SQLite", "embedding model"); the
  texts now say what English says. Spanish speaks to you as "tú" on this page throughout.
- **"Who asked Kib" writes what happened.** A chat is written once the answer is done, with the
  model that answered and whether it worked; calls from AI clients over MCP no longer all show as
  "Failed"; old entries are removed on time also when nobody uses Kib. The page says that Kids and
  Guests start switched off on a new install (not after an upgrade).

#### Changes

- **Appearance has two tabs: Look and Desktop.** Look holds the theme, mode, wallpaper and glass
  effects on one page; Desktop holds the dock, widgets and screen saver. Each has its own reset
  ("Reset look", "Reset desktop"), both with Undo. Links that opened one of the old tabs open the
  tab it is on now.

#### Changes

- **Time, Language & Region is in Settings now**, beside Notifications and About. The clock widget,
  the top bar and every other way in open it there.
- **Calendar has its own place** in Mission Control's sidebar, under Appearance; the calendar widget
  opens it.
- A link into a section now starts at its top, or at the part it names.

#### Changes

- **Appearance in plain words and on the phone.** Its parts are called Theme, Wallpaper, Effects,
  Dock, Widgets and Screen saver, each with one sentence on what it changes. On a phone the theme
  cards stack, the mode buttons fill the width, the colour swatches are easy to tap and no row runs
  off the screen.

#### Fixes

- **Theme cards and the accent picker read correctly to screen readers.** The theme cards say which
  one is chosen the way a radio button does, and the colour picker is named by its label.

#### Changes

- **Spanish speaks to you one way throughout.** The last formal "usted" sentences (confirmations,
  hints, error advice) now use "tú", like the rest of the Spanish app.

#### Changes

- **Widgets can be reordered without dragging.** Each widget in Desktop → Widgets has up and down
  buttons, named for the widget, so the order can be changed with a keyboard, a screen reader or a
  phone, where dragging did not work.

#### Changes

- **Effects in three choices.** Windows are Glass, Soft or Solid, each with a small picture in your
  theme's colours; Solid is the old Eco mode (no blur, smoothest on a slow computer). Corners are
  Square, Rounded or Extra round. The blur and opacity sliders and the edge glow are folded under
  Fine-tune, and moving them shows "Your own mix".

#### Fixes

- **Escape closes the window on top again, and only when nothing else needs the key.** A menu, a
  picker or a question closes first and leaves its window open; the next Escape closes the window.
  Escape had stopped closing windows at all.

#### Changes

- **Network changes Kiboto could not make are refused with where to make them.** Changing the
  address, a bond, a bridge, a VLAN, a port's packet size, speed or Wake-on-LAN never took effect
  on Unraid (Unraid's own settings own the wiring) but reported success. Kiboto now says where to
  change it ("Unraid: Settings, Network Settings"). Port nicknames are still saved. The same
  routes will make the changes on Kiboto's own OS images.

#### Changes

- **The network dialogs show what Kiboto may change.** On Unraid and other hosts whose own settings
  own the network, the address, port, bond and bridge dialogs show their values read-only with one
  line at the top saying where to change them; the Apply and VLAN buttons are hidden. A port's
  nickname can still be saved.

#### Changes

- **Remote access is one card and a short list of details.** Under "Use from anywhere", the
  Tailscale details show this NAS on your tailnet, "Sign in again", two switches in plain words
  ("Reach other things at home", "Use your home internet when away") and your devices.
- **Removed: WireGuard, Tailscale SSH, the Serve and Funnel switches, Taildrop, Ping and the old
  connect form.** WireGuard never produced a working connection, Tailscale SSH opened the Tailscale
  container instead of the NAS, and the old switches could put Kiboto's own page on the internet.
  Connecting and HTTPS addresses stay in the "Use from anywhere" card. Old API routes answer 410
  with what replaced them.

#### Changes

- **The network page shows what the host has, nothing saved on the side.** An address "trial" or a
  VLAN that an older version saved but never applied is forgotten once (a VLAN's nickname is kept),
  and the 60-second trial dialog is gone. The tab is called "Remote access", and the cards that need
  Tailscale have a "Connect Tailscale" button. New Docker networks are bridge networks only.

#### Fixes

- **Three hard-to-read labels.** The security check's red badges, the File Explorer's current folder
  in light mode and its "More actions" button on narrow windows now have enough contrast.

#### Changes

- **A new Settings sidebar.** Search settings, Overview, Activity and Calendar at the top, then Files &
  backups (Storage, Shared folders, Backup), People & access (People, Away from home, Notifications),
  This NAS (Kib, Appearance, Security, General), and an Advanced group (Network, Power, Hardware,
  Virtual machines, Connections) that is always there and opens with a click. Files and Apps open as
  their own windows. It fits the default window in all five languages; family members see only what
  they may open.
- **"Show advanced tools" replaces the Advanced switch.** It shows expert details and tools on the
  desktop, dock and phone; it no longer hides pages from the sidebar.
- **Links to the new names** (#/people, #/folders, #/kib, #/away, #/notifications, #/security,
  #/general, #/connections, #/calendar); every older link still works. German uses "Sicherung" for
  backups.

#### Changes

- **Kids and guests open only the folders shared with them, on upgraded installs too.** At the first
  start of 2.0.2, an install where kids and guests could still open every shared folder gets the
  security check's fix applied once, and an alert names who changed.
- **Immich's family sign-in follows Immich when it moves.** When share links move Immich to a port of
  its own, Kiboto connects Immich's sign-in again at the new address by itself and leaves an alert
  with the addresses to add in your sign-in provider.

#### Fixes

- **True black is black.** It only darkened the tab strip; now windows, their title bars, the top bar,
  the dock and the desktop widgets are solid black with no glass, and cards inside sit just off black,
  in every theme.

#### Changes

- **Delete a pool and erase its drives.** On a host Kiboto manages, a ZFS, Btrfs or mdadm pool has
  "Delete and erase drives": it first lists exactly which drives would be erased and which shared
  folders stop working, then asks for the pool's name and your password. Only drives the pool's own
  tool lists and whose on-disk label carries the pool's id are erased; one drive that cannot be
  confirmed refuses the whole erase. Unraid's pools are still deleted in Unraid.

#### Fixes

- **Tailscale's two options survive restarts.** "Reach other things at home" and "Use your home
  internet when away" turned themselves off after every restart, sign-in or reconnect; Kiboto now
  keeps them and applies them again.
- **Disconnect no longer wipes the HTTPS addresses** of Kiboto, Immich and the apps; they are back
  when Tailscale reconnects.

#### New

- **NetBird as a second way in from away.** Settings → Away from home now offers NetBird next to
  Tailscale: paste a setup key (and your own NetBird server's address if you run one) and Kiboto
  installs and connects the NetBird container. Disconnect stops it; the setup key isn't kept.

#### Fixes

- **Opening the Network pages changes nothing and asks Tailscale less.** Reading Tailscale's status
  could switch a route setting off; that check now runs on its own every 10 minutes. The status is
  read at most once every few seconds, and at once after a change.
- **The sign-in wait stops when you close the window**, instead of asking every 3 seconds for up to
  five minutes.
- **NetBird's status no longer fails without Docker**; it says NetBird isn't installed, and
  Connect says Docker can't be reached.

#### Changes

- **One place decides which Tailscale port belongs to what** (Kiboto, share links, a public app,
  each app in your tailnet), and one function lists what Funnel puts on the internet. Nothing
  changes for you today; the coming "Away from home" page uses it to say what is public.

#### New

- **Away from home says what reaches this NAS from outside**, in one line at the top: "Closed",
  "Private" (only devices in your Tailscale or NetBird network) or "Public" (share links, apps).
  It is read from Tailscale's live settings. It turns amber when Tailscale needs a sign-in or its
  sign-in runs out within 14 days, and red when something is on the internet that Kiboto didn't put
  there. It also says what Kiboto can't see: ports opened on your router, a reverse proxy, IPv6.

#### Changes

- **A share link that works only at home says how to change that.** The share dialog in Files now
  has "Make links work away from home", which opens the share-links settings.

#### Changes

- **Getting started has a step for using Kiboto away from home.** It is ticked once Tailscale or
  NetBird connects this NAS, and Open goes to Away from home.

#### Changes

- **Shared folders leads to Away from home**, for opening your folders from your phone or laptop
  anywhere without opening your router.

#### Changes

- **People leads to family access from anywhere**, and `#/sharing` opens the card for share links,
  apps and family access from anywhere.

## v2.0.1 (2026-11-11)
### 🛡️ A safety pass over every Settings page, passkeys, and the family's apps from anywhere

Every page of Settings was reviewed, and this release carries what the reviews found that could lose
data, show something to the wrong person, or put something on the internet without being asked: in
Shares, Network, Kib, Files, Backup, Apps, Virtual machines, Power, Storage and Users. It also brings
what has landed since 2.0.0: passkeys, two-step sign-in required by role, one sign-in for the family's
apps, "Family from anywhere" and "Apps from anywhere" through Tailscale, pairing two Kiboto boxes for
buddy backups, bringing a whole box back from its recovery kit, a malware scan for incoming files,
Home Assistant sensors, and a map of where a share's space goes.

Read **Before you upgrade**: several defaults are stricter, and a few API calls changed.

#### Before you upgrade

- **Run the security check once after updating** (Settings → Security). On an install upgraded from an
  earlier version, kids and guests who could still change every shared folder stay as they are until
  you press the fix there; the fix now also reaches the network shares.
- **If you run virtual machines**: "Shut down" now asks the system inside and never ends a machine;
  only "Turn off now" does. Before an update or a restart Kiboto shuts the machines down and starts
  them again afterwards. When the container is stopped from outside, Kiboto waits for them: the
  Compose files now set `stop_grace_period: 150s`; with another kind of install, raise the stop time
  yourself (`docker stop -t 150`, or your template's stop time). No port of the NAS leads into a
  machine any more, so `ssh -p 222x` to the NAS stops working: use the machine's own address.
  Snapshots are made, restored and deleted only while the machine is off. A folder you marked
  read-only in Edit is read-only from the machine's next start.
- **Shared links**: a link that never ends needs a password, and a link made without choosing an end
  lasts one day.
- **Redfish is off until you turn it on, and the SNMP routes are gone.** A monitoring tool that used
  either needs Redfish turned on through the API, or another source.
- **An administrator's set-up is read by administrators only**: the security check, the alert set-up,
  device addresses and sign-in links. A tool that read these with another role's token needs an
  administrator's token. Virtual machines are read by the owner only.
- **Kib reads only the folders you chose.** An empty list means nothing is read, and a new install
  reads no folder until you choose one. A key made for an app works on the address for apps only
  (`/api/ai/openai/`).
- **Backup**: the settings file is always encrypted, and its plain download
  (`GET /api/system/backup`) is removed: a script must send a passphrase. A backup job fails when no
  snapshot could be made, so a job of the kind "Snapshots on this server only" turns red where the
  storage cannot take snapshots (for example on Unraid, which keeps its own). "Go back" on a snapshot
  row is removed; use "Files" on the row, then "Roll the whole share back".
- **Power cuts**: the safe shutdown starts at the first limit reached: the UPS's own low-battery
  signal, the minutes of runtime left, or the charge. Until now only the one you had chosen counted.
  A UPS that reports neither runtime nor charge shuts the NAS down after the set time on battery
  (five minutes unless changed). Check the three numbers in Power.
- **Drive temperatures**: Drive Health calls a hard drive "too hot" at 55 °C and an NVMe drive at
  75 °C, the limits the alerts and the fans already use (it was 60 and 80 °C).
- **For scripts that use the API**: an upload onto a taken name keeps both files unless `on_conflict`
  says otherwise; `prune_containers` is `false` unless sent; `delete` has left
  `POST /api/docker/containers/bulk-action` (use `DELETE /api/docker/containers/{id}`); a virtual
  machine's `stop` answers `stopped` or `shutting_down`; `POST /api/fans` refuses an empty value;
  `POST /api/security` changes the caller's own password; a wrong code on
  `POST /api/auth/mfa/disable` answers 403; `GET /api/storage/pools/discover` finds nothing in a
  container install.

#### Kiboto

- **The project lives at github.com/fr0styx/kiboto**: the repository was renamed after 2.0.0; the old
  address redirects. Links in the app (release notes, update checks, the docs and the security advice),
  the README's quick start and the image's labels point to the new address.
- **The rest of the names**: the dev and install docs, the reverse-proxy, MCP, fan-watchdog and
  model-server examples, Kib's own words and actions ("Ask Kib about this"), the calendar export, the MCP
  server's name, the UPS server's driver name and a new Tailscale node say Kiboto or Kib. What still says
  ZettNAS on purpose is what data or other systems already hold: setting and file names restores and
  snapshots depend on, the hardware runner's label, and the old names Kiboto keeps accepting until 2.2.
  A test now keeps the old names from spreading.

#### Security

- **Require two-step sign-in by role**: Mission Control → Security has a "Require two-step sign-in" list
  of roles. Someone in a ticked role who hasn't turned it on can still sign in, but Kiboto opens the setup
  straight away and answers nothing else until it is on. The list shows how many people in each role are
  still without it. An administrator can't require it of their own role before turning it on themselves,
  so nobody locks themselves out, and accounts that sign in through OpenID Connect are left to their
  identity provider's own second step.

#### Storage

- **Where a share's space goes**: a share's card in Storage has a Space button. Analysing adds up the
  share's folders, its biggest files and the kinds of files (videos, photos, backups…), drawn as a
  map you can click into folder by folder, with a link to the Duplicates window. It reads the folder
  listing, never the files, and only when you start it (its disks wake up if they sleep); it runs as a
  job you can cancel, and the last result is kept, so opening it again reads nothing.

#### Home Assistant

- **Kiboto's health in Home Assistant**: Network → File Sharing Services has a Home Assistant card. With the
  broker Home Assistant uses (Mosquitto), Kiboto sends CPU, memory, disk temperatures, the UPS and the
  ransomware guard as sensors once a minute; they appear on their own as one MQTT device (discovery), and
  go unavailable if updates stop rather than showing an old value. The broker password is stored
  encrypted. How to set it up: docs/HOME_ASSISTANT.md.

#### Backup

- **Bring a whole box back from its recovery kit**: each off-site backup run now also stores a copy of
  Kiboto's settings (people, passwords, shares, apps, VM definitions, the backups and their keys),
  encrypted with the backup's recovery key. On new hardware the kit alone is enough: the setup wizard's
  first step has "Restore from a recovery kit" (choose a password for now, then paste the kit), and
  Backup → Off-site has "Connect from a recovery kit". Kiboto reads the backup without writing to it,
  brings the settings back and restarts to apply them; then "Bring back everything" puts every folder
  back where it was, leaving files that are already there as they are, so it can run again if it stops.
- **Settings backups leave out thumbnails and caches**: a settings backup used to include the
  thumbnail and video-preview caches, which on a box with many photos made it larger than a restore
  accepts (256 MB). They rebuild by themselves and are now left out, as is restic's cache.

#### Look

- **The badge beside KIBOTO says Beta**: the top bar and the side drawer said "Toolkit"; 2.0 is a beta
  until the weekly release train makes it stable.

#### Fixes

- **Connecting Tailscale could take the NAS off its own network**: Kiboto accepted every subnet route the
  tailnet offered, and its Tailscale runs on the host's network. When another device advertised the
  network the NAS sits on (a router or a second server as subnet router), the NAS sent its home traffic
  into the tailnet and dropped off the network until Tailscale was stopped. Accept Routes is now off
  unless you tick it, the "Use from anywhere" sign-in no longer turns it on, and a route that covers the
  NAS's own network is never accepted: Kiboto turns Accept Routes off, records it in Events and says
  which device offers which route beside the box.

#### Security

- **Restoring a file version could write outside the shares**: when the file was a symlink pointing
  outside the shared folders, restoring an earlier version "over the original" followed it. The file is
  now checked where it really leads, and such a restore is refused.
- Hardening from code scanning: the Home Assistant connection asks for TLS 1.2 at least, the space
  analyzer's result files are checked to stay in their folder, settings-file names in the log can't add
  lines, and the catalog's logo download checks the host itself.

#### Apps

- **Apps from Unraid, CasaOS and Umbrel templates**: Docker → Sideload takes an Unraid template (the XML
  Community Applications uses), a CasaOS app's compose file or an Umbrel app, pasted or by address, and a
  GitHub folder of the Umbrel or CasaOS app store (…/tree/master/<app>). Kiboto turns it into one app:
  the image, the web port, the folders the container uses (Kiboto chooses where they live, never
  /mnt/user/appdata, /DATA or the other system's own paths), the settings it asks for, a name, a picture
  and a description. Such apps are marked "Community, untested" and the check lists what deserves a look:
  host devices, host networking, privileged mode, a Docker socket (always left out) and companion
  containers that are not imported.

#### Fixes

- **"Retry failed files" retried nothing, and the AI page counted no learned files**: both asked the
  search index without saying who was asking, which (since a security fix in 1.x) finds nothing. Retry
  now goes over every failed file, and the AI page counts the files the person looking at it may see.

#### Remote access

- **Apps from anywhere**: Network → File Sharing Services has an "Apps from anywhere" card that puts an
  app you choose on the internet through Tailscale Funnel, on a port of its own (10000, or 443 when
  remote access doesn't use it), at its own https address with Tailscale's certificate. Kiboto's own page
  is never offered, nor its helpers or anything on its port; apps that control the server are marked
  and warned about. Turning one on is confirmed and written to the security log, like taking it off.
  When Funnel isn't allowed on the tailnet yet, the card shows Tailscale's "allow Funnel" link instead
  of saying the Tailscale container is stopped.

#### Security

- **Passkeys**: sign in with your phone, your laptop's fingerprint or face, or a security key. Add them in
  Users → Two-step sign-in → Passkeys. On the sign-in page, "Sign in with a passkey" needs no name or
  password; after a password, a passkey works as the second step, and it counts for roles that require
  two-step sign-in. Passkeys work on Kiboto's address with a name over https (such as its Tailscale
  address), not at an IP address; the card says so when they can't. A passkey counts wherever Kiboto
  reports who still lacks two-step sign-in (the role list, the Security Advisor), and an administrator can
  remove someone's passkeys from their edit dialog when they lose their devices. How it works:
  docs/PASSKEYS.md.

#### AI search

- **A tidier AI search**: the document kinds and years, the photo years and places and the Duplicates
  button fold into one "Filters" line under the search row, closed until you open it, which says how
  many filters are on ("Filters · 2") and stays open or closed as you left it in this browser. History
  shows your five newest searches.

#### Remote access

- **A tidier "Use from anywhere" card**: Kiboto's and Immich's addresses are links at the top, beside the
  QR code; the other apps fold into one line ("15 apps on your tailnet") that opens a compact grid of app
  names with their ports, each a link. The card remembers in this browser whether you left it open.

#### Remote access

- **Funnel tells you what to switch on**: putting share links or apps on the internet needs two switches in
  Tailscale that only the tailnet's owner can turn on, HTTPS certificates and Funnel for this device. Both
  cards now show them as a checklist with a link for each that ticks itself within seconds of each click,
  and a request made before that is finished by itself once both are on. With your own Headscale server
  the cards say Funnel isn't available.

#### AI

- **Qwen3-4B is the default chat model**: new installs and the model suggestions use Qwen3-4B (Apache-2.0)
  instead of Qwen2.5-3B, whose licence is for research only. On the five-language test it answered 94.9% of
  questions right (Phi-4-mini 87.8%), backed 85.7% of its answers with your files and said "not in your
  files" for 70% of the questions they can't answer (Phi-4-mini 30%). Kiboto pins the q4_K_M build with
  thinking off; Ollama's plain qwen3:4b always thinks first and is much slower. An install that chose a
  model keeps it.

#### Security

- **A hardware helper, so Kiboto needn't open /dev/mem**: on Zettlab boxes Kiboto sets the fans and reads
  the COPY button through raw hardware access, which can read and change any of the computer's memory.
  Hardware → Fans → Hardware helper (off until you turn it on, confirmed) moves that access into kiboto-hw,
  a small container with no network that answers four questions only: read the fans, set a fan, read the
  button, are you there. The next update then recreates Kiboto without that access; turning the helper
  off keeps it running until an update gives Kiboto its access back. How it works: docs/HARDWARE_HELPER.md.

#### Added

- **Family from anywhere**: Network → File Sharing Services → Family from anywhere invites each Kiboto user
  to reach this NAS from outside through their own free Tailscale account; they see only the NAS, nothing
  else on your network, and still sign in to Kiboto. Kiboto gives you a link or QR code to a guided page
  that knows their phone or computer: get the Tailscale app, sign in with Google, Apple or Microsoft,
  accept, then open Kiboto. You see who is invited, who joined and who is online, and can withdraw an
  invite. Needs a Tailscale API access key once (Kiboto keeps it sealed and warns before it runs out) and,
  for the page to open from anywhere, Share links from anywhere. How it works: docs/REMOTE_ACCESS.md.

#### Added

- **Your Kiboto boxes: pairing and buddy backups**: Network → File Sharing Services → Your Kiboto boxes pairs
  two Kiboto boxes on your tailnet with a one-time code. Each then shows the other at a glance: version,
  free space, how long it has been up and how its off-site backups went (nothing else is shared). Tick
  "Let it back up here" on the box with space (it needs the Backup target app) and choose "Back up to
  this box" on the other: it gets an off-site backup there, encrypted with its own key and append-only,
  so ransomware on it can't wipe the copies. How it works: docs/BACKUP_GUIDE.md.

#### Changed

- **Kiboto's own icon and logo**: the app icon on phones and computers (home screen, installed app,
  notifications), the browser tab's icon, the mark in the top bar and the icon Unraid shows for the
  container are Kiboto's new logo instead of the old placeholder.

#### Added

- **One sign-in for the family's apps**: Users → One sign-in for the family's apps runs Pocket ID for you
  (a passkey instead of a password per app). Kiboto gives every Kiboto user an account there and keeps
  them in step, sends each person a one-time link to add a passkey, and connects Immich, Nextcloud,
  Paperless-ngx, Audiobookshelf and Jellyfin: it makes the client with the right callback addresses and
  shows what to paste into the app. Needs HTTPS in Use from anywhere. How it works: docs/FAMILY_SIGNIN.md.

#### Changed

- **The README and the guides speak Kiboto throughout**: a new README with the logo, the Lagoon colours and
  Kib; docs/BRAND.md with the logo files, colours and Kib's faces; leftover old names in the guides are gone.

#### Added

- **A malware scan for incoming files**: Settings → Security → Malware scan (off until you turn it on)
  runs ClamAV for files that arrive from outside: "send me files" links and phone shares into an Inbox,
  and if you choose, every upload. A flagged file moves to quarantine, the alerts say so, and you
  restore or delete it from the card. ClamAV needs about 1.5 GB of memory (briefly 3 GB). How it works:
  docs/MALWARE_SCAN.md.

#### Fixes

- **Hidden buttons no longer show on a phone**: the phone layout showed buttons, tabs and tiles that a
  page had hidden: Settings tiles a person may not open, "Create Pool" where another system manages the
  storage, "Pause" and "Stop" while nothing runs, "Disconnect" while Tailscale is not installed. What a
  page hides now stays hidden at every width.

#### Fixes

- **Dangerous questions are red in every language**: "Destroy pool", "Forget this backup", going back
  to a snapshot and restoring an app or a virtual machine were asked with a red button and the focus
  on Cancel only when the words matched an English, German, French or Spanish list. In Chinese, and
  for "destroy" and "forget" in every language but English, Enter confirmed at once. These questions
  are now marked as dangerous where they are asked.

#### Fixes

- **Search commands that did nothing are gone**: "Spin down idle drives" showed a message and did
  nothing; the fan commands and "Isolate a container" called addresses Kiboto never had; the three
  theme commands replaced every style of the page. The search box no longer advertises `>reboot`,
  `@container` and `#file`, which never existed. Fans are set in Settings → Hardware, apps are
  stopped in Apps.
- **A failed save of a virtual machine no longer says "configuration updated"**: when the machine
  was gone, the edit dialog tried a second address, ignored its error and reported success.

#### Fixes

- **"My alerts" loads again**: the card in Settings where each person chooses their own alerts asked
  an address the server does not have, so it showed a heading and no form, for everyone.

#### Security

- **Deleting an SFTP user no longer damages the passwords of the others**: after one SFTP user was
  deleted, the stored password of every other SFTP user was replaced by a placeholder, and that
  placeholder then signed in over SFTP and WebDAV. A delete now keeps every other password. A list
  that was damaged this way is repaired at the next read: the affected users lose their password
  (the security log names them) and need a new one, by deleting and adding the user again. The
  placeholder is refused as a password in every case. The list of SFTP sign-in names is now only
  shown to people who manage shares. If you have deleted an SFTP user in the past, set new SFTP
  passwords.

#### Security

- **Shared folders over the network follow the people as they are now**: on an install upgraded from
  an earlier version, a newly added kid or guest could open every shared folder from a computer
  although the access table said "none", until some other change rewrote the settings. They are now
  rewritten when a person is added or removed, after the Security Advisor's fix "Give kids and guests
  only the folders I choose", and each time Kiboto starts.
- **A newly shared folder is no longer off for its owner**: on a new install a folder shared from
  Kiboto was switched off over the network for everyone, administrators included. Administrators and
  storage administrators now always open every shared folder from a computer, as they do in Files.

#### Fixes

- **Creating a shared folder says what is wrong**: a folder outside the storage, a reserved name or a
  bad list of NFS clients came back as "Something went wrong on the server". The dialog now shows the
  reason.
- **A Time Machine folder keeps its people and gets a size limit**: ticking "Time Machine" sent a
  second request that replaced the new folder's settings (the people chosen for it were dropped),
  set no size limit, so a Mac could fill the storage, and hid its own failure. It is one request now.
  A Time Machine folder needs a size limit; the dialog asks for one.

#### Security

- **A shared link to a folder no longer hands out its Recycle Bin**: the download behind a link to a
  folder, and a download of several files at once, also packed the folder's Recycle Bin (files
  deleted from it) and uploads that were not finished. Both are left out now.
- **A link that never ends needs a password**: "Always" without a password is refused. When nothing
  is chosen a link ends after one day.
- **Whoever makes a link can see and stop it**: family members and kids could make links but were
  refused the list and the stop. Everyone now reaches their own links; administrators reach all of
  them. Links that ended more than a week ago are removed from the list.

#### Files

- **Links I shared**: every link you made is now in one list, with what it opens, how long it works,
  whether it has a password and how often it was used, and a "Stop sharing" button. Open it from the
  File Explorer's sidebar or from "See my links" in the share dialog. Administrators find everyone's
  links in Settings → Shares → "Links shared from this NAS". Until now a link could be made and never
  be seen or stopped again. The share dialog says at once when "Always" needs a password.

#### Security

- **Redfish is off until you turn it on**: the Redfish interface for monitoring tools answered on
  every install: its first page to anyone without sign-in, and the hardware inventory and readings
  to every signed-in account. It is now off by default, and when on every page needs a signed-in
  account that may read the system. An administrator turns it on with `PUT /api/v1/system/redfish`
  (`{"enabled": true}`); a switch in Settings follows. If a monitoring tool of yours reads Redfish,
  turn it on after this update.

#### Removed

- **The SNMP routes**: `/api/v1/snmp/status`, `/snmp/config`, `/snmp/oids` and `/snmp/mib` are gone.
  No SNMP agent ever existed behind them: nothing listened on the port, while the status answered
  "engine active". A real SNMP agent is planned as its own feature.

#### Security

- **Share links from anywhere no longer put anything else on the internet**: share links and Immich's
  HTTPS address used the same port, and Tailscale Funnel opens a whole port, never one path. Turning
  share links on could therefore put all of Immich on the internet, and turning them off left it
  there while the card said "Off". Share links are now refused while their port serves anything
  else, "Turn on HTTPS" no longer puts an app on a port that is on the internet, the card says "off"
  only once Tailscale shows it, and it turns red with a "Take off the internet" button when the port
  carries more than the share links. To check a NAS that used both: on the machine that runs
  Tailscale, `tailscale funnel status` lists everything that is public.
- **Reading the share links card publishes nothing**: a request to publish that waited for the
  tailnet owner's approval was carried out by whoever next opened the card, also someone who may
  only look. Only a person who may change settings finishes it now.

#### Security

- **Kiboto's own page can no longer be put on the internet**: an older checkbox in Network →
  WireGuard & Tailscale, "Enable Public Internet Funnel", published Kiboto's own sign-in page, with
  no question on the server and no entry in the security log, and switching it off also wiped the
  share links and the apps you had chosen for the internet. The checkbox is gone and the server
  refuses the request. If it is still on, the "Share links from anywhere" card shows a red alert
  with a "Take off the internet" button.

#### Remote access

- **Share links and Immich no longer share a port**: where Immich has a secure address on the port
  that share links need, turning on "Share links from anywhere" now asks first and shows Immich's
  new address (its own port); with your yes Immich moves and the share links are published alone.
  Phones and browsers that open Immich at the old address need the new one, and an Immich that the
  family signs in to with one account must be connected again in Users. Until someone turns share
  links on, nothing changes.

#### Security

- **Tailscale sign-in links, family invite links and device addresses are for administrators**:
  everyone who may look at the system, family members included, could read the pending Tailscale
  sign-in link (opened with another account, it joins the NAS to that account's network), the open
  family invite links, every device with the address it connects from, and the names of files
  received over Tailscale. They now get the counts only; the links, addresses and names are for
  people who may change settings.

#### Fixes

- **"Turn on HTTPS for new apps" no longer breaks Kiboto's address away from home**: pressed while
  Kiboto was open at its secure address, the button saved that page's port (443) as Kiboto's own, and
  the address away from home pointed at the wrong local port from then on.

#### Fixes

- **The first "Connect" to Tailscale works**: on a NAS that had no Tailscale yet, "Use from anywhere →
  Connect" was refused by Kiboto's own safety check for containers that use the NAS's network. Kiboto
  now asks first, and then starts Tailscale.

#### Security

- **An app that is removed leaves the internet**: an app put on the internet with "Apps from
  anywhere" kept its public address after it was removed or its port was changed, so the next app
  to use that port was on the internet without anyone choosing it. Kiboto now checks once a minute
  and takes the address off when the app is gone. A stopped app keeps its address; an update that
  recreates the app does too.

#### Security

- **Two answers no longer carry a secret**: adding a person answered the browser with that person's
  stored password record (a one-way hash, not the password), which the other people routes already
  left out. And the list of cloud drives returned the second password of an encrypted cloud drive,
  in a form that can be turned back into the password, to every account that may look at storage.
  Both are left out now.

#### Security

- **Virtual machines are read with the virtual machine right**: the list of machines with their disk
  paths, a picture of any machine's screen, the NAS's USB and built-in devices and the machines' error
  logs were answered to every account that may look at the system, family members included. They
  now need the right to manage virtual machines, and a storage administrator can no longer open a
  machine's screen and keyboard.

#### Fixes

- **A virtual machine keeps its own screen**: after one machine was deleted, the window of another
  machine could show the screen of a different machine and send it the keyboard and mouse, and a
  machine started afterwards could fail to start. Each machine now keeps the screen port it was
  given.

#### Security

- **File names no longer go to everyone in the event log**: every upload, delete, move, restore and
  archive was written to the event log with the file's name, and that log reaches everyone who may
  look at the system, family members included, also for files in private and encrypted folders.
  File actions are now only in File activity (Settings → Security), which is for administrators,
  hides what is inside other people's home folders and leaves out encrypted folders. Making and
  unpacking an archive and restoring an earlier version of a file are now recorded there too.

#### Fixes

- **The most serious events look serious**: a drive losing sectors, the ransomware guard pausing all
  changes, and a UPS battery that is critically low or shutting the NAS down were shown in the event
  log, the bell and the event dialog with the plain "i" of an information line, and the bell's
  "Errors" filter left them out. They are drawn as errors now.

#### Security

- **The Apps window reads only Compose files in the storage folders**: the Compose tab of an app's
  details read whatever file the app's own label named. It now reads a Compose file only where a
  stack's file may live. And **an app's terminal needs the right to run commands**, the same right
  the "run a command" route asks for; opening a terminal is written to the security log.

#### Security

- **An administrator's set-up is for administrators**: a family member, and the Viewer role, could
  read the security check, the blocked addresses, who has no two-step sign-in, the malware
  quarantine, the whole alert set-up and the diagnostics summary. These now need the right to change
  settings, and Settings no longer draws those cards for anyone else: a family member sees their own
  things there (their data, alerts on this device, "My alerts"). Tokens made for a monitoring tool
  with a look-only role no longer read these either; give such a tool an administrator's token if it
  needs them.

#### Fixes

- **Kib reads only the folders you chose, and none means none**: when the last folder in Kib's
  list was unticked, Kib quietly went on to read the whole storage. An empty list now means Kib
  reads nothing, and "Sync" says "Kib has no folder to read. Choose a folder first."
- **On a new install Kib reads no folder until you choose one**: it used to start reading every
  shared folder on its own, an hour or more after the first start. An install that already has
  files in Kib's index keeps the folders it was reading; they are now written down in its
  settings, so you can see and change them. Until a folder is chosen, the content search in Files
  (the `?` prefix) finds nothing.

#### Fixes

- **Kib no longer wakes sleeping drives without asking**: unticking "Standby-Safe Auto-Learn" and
  pressing "Sync" made Kib read folders on sleeping drives, with no question, and a family member
  could do it too. With the tick off, photo captions also stopped looking at whether a drive
  sleeps. Reading with the sleep check off is now treated like waking a drive on purpose: it needs
  an administrator and a confirmation, once when the setting is turned off or each time for a
  single reading. Photo captions and the reading of scanned PDFs never wake a drive, whatever the
  setting says. A switch the server refused goes back to where it was.

#### Security

- **A key made for an app works for that and nothing else**: "AI for apps" says a key "can do
  nothing else", but the routes that only ask for a sign-in accepted it. Such a key is now refused
  everywhere except the address for apps. If you use one of these keys for anything else, make an
  API token with the rights it needs instead.

#### Security

- **Kib shows a person only what their pages show them**: when a message named apps, drives,
  storage or the network, Kib looked the answer up without asking whether that person may see it,
  and without writing it to the security log. It mattered once Kib was turned on for kids or
  guests. Every lookup now passes the same rights as the matching page and is logged. Processor,
  memory, temperature and fan readings need the right to see the system, as on the desktop.

#### Fixes

- **Web in Ask Kib is chosen for one chat and never remembered**: the "Web" tick was kept in the
  browser, so it stayed on for every later chat and for the next person who signed in on that
  browser. It now starts off, and goes off again with a new chat, another chat, a cleared chat
  and at sign-out. Signing out also clears the chat from the window.

#### Fixes

- **Kib's Configuration tab is shown only to people who can change it**: a family member who
  opened the Kib page from search or from "Ask Kib about this" saw every setting, live, and each
  change answered with an error. They now see Ask Kib and AI search. **"Connect my Immich" moved
  to the AI search tab**, where everyone finds it: each person connects their own Immich.

#### Security

- **Kib's status tells each person only what they may see, and starts nothing**: everyone who
  could open the Kib page, guests included, received the names of all folders Kib reads, the
  drives' names, the memory size, the whole AI settings and the household's shared favourites.
  People who do not manage Kib now get whether it is on and busy, the model that answers, and
  counts. Opening the page could also start a reading job; it no longer does. The page's status
  timer stops when Settings is closed or shows another section.

#### Security

- **The folders you chose for Kib are a limit, and "Forget" holds**: anyone who may write to a
  shared folder could have Kib read any folder they can open, whether it was on Kib's list or
  not, and even one Kib had been told to forget. Only an administrator can now have Kib read a
  folder outside the list. A forgotten folder is refused for everyone until it is added again,
  and adding it again takes it off the forgotten list, so the two never disagree. Folder lists
  sent to the settings are checked like a folder added on the page.

#### Fixes

- **A chat with Kib is saved even when you did not press "+ New Chat" first**: such a chat was
  never kept. The list said "No conversations yet" beside the exchange, and "Clear Chat" removed
  the only copy. The first message now starts a conversation by itself.
- **The Kib page says when it cannot load its status**: it showed stand-in values as if they were
  measured, among them a hardware tier, a model that is not installed and "Standby Guard:
  Active". It now shows an alert with the reason and "Try again", and a dash where no value is
  known.

#### Fixes

- **Rename works in the File Explorer**: the pencil, F2 and the menu all answered "Invalid body:
  Field required" and the file kept its name.
- **One delete, one question**: "Delete permanently" in the menu said "deleted for good. This
  can't be undone", then moved the file to the Recycle Bin and offered Undo. It is gone, with the
  "Shift+Delete" printed beside it that was never a shortcut. A delete outside the Recycle Bin
  always goes to the bin and asks "Move … to the Recycle Bin?", from the row, the bar, the key and
  the menu alike. Inside the bin the question is red, says "Delete for good" and shows the name
  the file had, not the stored name with a number in front.
- **The right-click menu opens on empty space while one item is selected**: it threw an error
  and nothing opened.

#### Fixes

- **The File Explorer keeps your sort**: after a click on "Modified" the list was sorted by date,
  the arrow stayed on "Name", and the next refresh, which follows every file operation, put the
  list back in name order. A refresh now sorts the way the header does, and the arrow sits on the
  column that sorts, in every language.
- **In the Recycle Bin the column of old locations is headed "From"** again, in your language. It
  was overwritten by the English word "Type" on every load.
- **Escape closes "Organize Media"**, like every other dialog. "No earlier versions" now points
  to Backup → Snapshots, where the Snapshots card is.

#### Fixes

- **An upload no longer replaces a file of the same name**: the old content was gone, with no
  question and no copy in the Recycle Bin, for small and large files alike. The server now keeps
  both unless it is told otherwise: the new file is saved as "name (2)". When you choose
  "Replace", the old file goes to the Recycle Bin first. For scripts: `POST /api/fs/upload` and
  `/api/fs/upload/init` take `on_conflict` (`keep_both`, the default; `ask`, which answers 409
  `name_taken` before anything is stored; `replace`), and the answer carries the name the file
  got.

#### Fixes

- **Uploading onto a name that is taken asks what to do**: "Replace", "Keep Both" or "Skip", each
  time, with a tick "Do the same for the rest of this upload". "Replace" puts the file that is
  there in the Recycle Bin.
- **Dropping files from a computer shows progress, can be cancelled, and says what failed**: a
  drop took a second upload path with none of that, where a failed file showed nothing. The
  Upload button, the phone's "+" and a drop of files or folders now go the same way.
- **The File Explorer has an Upload button on a computer**: the file picker was reachable only
  from the phone's "+".

#### Fixes

- **The Recycle Bin no longer removes what was just deleted**: a bin that holds more than a tenth
  of its drive lets its oldest items go. A deleted folder larger than that was removed for good
  at the bin's next check, which could be the delete itself or the moment the bin was opened to
  restore it, while the screen said "Moved to the Recycle Bin · Undo". The size rule now never
  takes an item that was deleted within the last day, and deleting something larger than the bin
  keeps asks first.
- **"Replace current" in Previous versions keeps the file as it was**: it goes to the Recycle Bin
  before the earlier version takes its place. It was overwritten with no copy.

#### Fixes

- **A deleted file comes back with one click or tap**: in the Recycle Bin every row has a
  "Restore" button, the selection bar has "Restore", and the phone's "···" sheet starts with it.
  Restore was reachable only by right-click, while the rows offered Download, Share and Rename,
  which do not apply to a deleted item. The right-click menu in the bin is down to "Restore",
  "Get info" and "Delete for good".
- **The Recycle Bin says both of its rules, and what goes soon**: "Items stay here for 30 days"
  left out that a bin larger than a tenth of its drive lets its oldest items go sooner. The bar
  now says both, counts the items that go in the next 7 days, and each of those carries the date
  it goes.
- **"Empty all Recycle Bins" is shown to the storage administrator**, who could always do it.

#### Fixes

- **The questions of the restore windows can be answered**: "Bring back the files", "Bring back
  the settings", "Replace current" and "Roll the whole share back" asked "are you sure?" on a
  card that was drawn under the window, dimmed and dead. The only way on was to close the
  window. The question now appears inside the window it belongs to. The same window is what
  first-run setup opens for "Had a Kiboto before?".
- **The snapshot browser, the restore window and a backup's versions open in the middle of the
  screen**, not in its top-left corner.

#### Fixes

- **Closing the recovery-kit window no longer marks the kit as saved**: Escape, the ×, "Cancel"
  and a click outside all copied the kit to the clipboard and recorded it as saved, so the
  reminder stopped. "Copy the kit" is now its own button; closing the window does nothing, and
  the reminder stays until you download or copy the kit.
- **The list of app backups survives a look**: opening the Backup page while the storage was not
  mounted dropped every backup whose file was not there at that moment, for good. Such a backup
  now stays in the list, marked "The file is not there right now". The table also shows each
  backup's real file name, size and date, and a download keeps its name.
- **Changing a snapshot schedule keeps what you did not change**: a new share keeps one snapshot
  a day for 30 days besides its hourly ones. The form did not show that or send it, so any save
  set it to 0 days and reset the lock. The form now shows the share's schedule, has a field for
  the daily tier, and the list names it.

#### Fixes

- **A backup to a second Kiboto counts as a copy outside**: a household that backs up to a backup
  buddy was told "No copy" on the Overview and in "Getting started", because a buddy counted as
  a place on this NAS. The two screens now use one rule.
- **"Add a backup job" opens on a choice that works**: its default, a folder with "Snapshots
  here, plus a copy in a cloud", was always refused with a long message. A folder job now offers
  snapshots on this server, with a line that says where a copy to a cloud is made (an off-site
  backup).
- **Deleting a backup job asks about it by name**, not by its id. The "Take a snapshot" button in
  the empty snapshot list is gone: it pressed a button of the pool's window, which did nothing,
  or snapshotted whichever pool that window had last been opened for.

#### Changes

- **A backup job that makes no snapshot now fails.** A job of the kind "Snapshots on this server
  only" ended "Done" although no snapshot was made: with a mistyped folder, with a share that is
  a plain folder, without the snapshot tools, and on a system that keeps its own snapshots, such
  as Unraid. **Such jobs turn red at their next run.** They were never backups; the reason is in
  the job's last error. A job that also copies to a cloud keeps running and notes that the
  snapshot was skipped. "Take a snapshot" and deleting a snapshot now also say when they did not
  work.
- **"Go back" on a snapshot row is removed**, on the Backup page and in the pool's Snapshots
  window, which is removed as well (snapshots are on the Backup page). "Go back" did not roll
  back what it named: the target was guessed from the snapshot's name, so a scheduled snapshot
  became a new folder, and a snapshot of one share could land on another. The safe way stays:
  "Files" on a snapshot row, then "Roll the whole share back", which first keeps the share as it
  is now.
- **Snapshots made by a backup job or by hand are named after their folder** (`photos@backup-…`,
  `photos@manual-…`), so "Roll the whole share back" and "Restore a copy" find the right share.
  A job now removes only its own old snapshots; it used to remove hand-made ones and those of
  other shares whose names began the same way.

#### Changes

- **An uploaded settings backup shows that it is waiting.** Uploading one said "Restore
  successful! Reloading…" and applied nothing: the backup was only checked and kept for the next
  restart of Kiboto, with no sign of it and no way to cancel. At that restart, possibly weeks
  later, it replaced people, passwords, shares and cloud keys, and every change made since was
  lost. Settings now shows "A settings backup is ready" with **"Restart now"** and **"Discard"**,
  and the question before the upload names what is replaced.
- **The settings backup is always encrypted.** The download asked for a passphrase "or leave it
  empty"; the plain file holds the keys of every off-site backup and your cloud accounts. A
  passphrase of at least 8 characters is now required, and the plain download
  (`GET /api/system/backup`) is removed. Backups you downloaded before can still be restored.

#### Fixes

- **A pool's buttons act on that pool.** On Kiboto's own storage, "Scrub pool" checked the main
  pool whichever pool's button was pressed, and said "Scrub initiated" also when nothing had
  started. "Destroy" unmounted nothing for most pools and answered "destroyed", and a rename that
  failed said "renamed". Scrub, eject, rename, remove and the monthly check now find the pool
  that was named, with its real folder and kind, and say what happened. A pool whose file system
  has no check of its own says so.
- **"Scrub pool" asks first**: a check spins the pool's drives up and keeps them busy for hours.
  The button is shown only where the system can run a check.

#### Fixes

- **Saving a stack no longer rewrites its Compose file wrongly.** The editor shows dots where a
  line may hold a password. On save, each such line was filled in again from the first line of
  the old file with the same key, cut at its first space: a second service could receive the
  first one's image and password, and a command lost everything after its first word. Hidden
  lines are now put back exactly where they were. If you change a hidden line while it is
  hidden, the save is refused and nothing is written. The editor has a **"Show secrets"**
  button for editing them, and a password inside an address is now hidden too.
- **"Save and recreate" on an app no longer writes dots into it**: the Edit form was filled from
  the view where passwords are dots, so a password inside an address (a database URL, for
  example) went into the new app as `••••••••`. The form now always starts from the real
  values, and a value that still holds the dots is refused before anything is touched.

#### Changes

- **"Clean up" no longer removes stopped apps unless you ask it to.** "Remove stopped containers"
  was ticked by default, and the dialog's one button removed every app that was not running,
  without naming them: an app you had stopped on purpose, and the copy an edit keeps for going
  back. The option is now off, it names the apps it would remove, and removing them is asked
  once more. For scripts: `prune_containers` is `false` unless it is sent.

#### Fixes

- **The list of apps can no longer stop, restart or pause Kiboto itself.** Delete and update
  always refused it; the other three did not, also for a selection ("select all" includes Kiboto)
  and for a stack. A paused Kiboto could not be resumed from its own page. A stack that holds
  Kiboto now acts on its other apps and passes over Kiboto.
- **Deleting several apps asks once, by name, and treats each like a single delete.** The question
  named a count only, and the selection was then removed in one forced call that kept no copy of
  the apps' set-up. Each app now goes through the single delete: a copy is kept under Backup, its
  folders stay, and the result says which app could not be removed. For scripts: `delete` has left
  `POST /api/docker/containers/bulk-action`; use `DELETE /api/docker/containers/{id}`.
- **A selection of apps ends when the filter or the search changes.** Ticked rows that were no
  longer on screen stayed selected, so "Stop" or "Delete" also acted on apps you could not see. On
  the Apps page, "select all" now takes the rows on screen instead of every app.

#### Fixes

- **"Replace" on install no longer takes the old app away before the new one is there.** The old
  app was stopped and deleted first; when the download or the start then failed, no app was left.
  The new app is downloaded first. The old one is then set aside, and comes back by itself when
  the new one cannot be created or started, stops at once, or the window is closed in between. It
  is removed only once the new one runs.

#### Fixes

- **"Shut down" on a virtual machine asks the system inside and never ends it.** It sent the
  power-button signal, waited two seconds and then ended the machine, and ended it at once when
  the signal was not acknowledged. The machine now shows "shutting down" until the system inside
  has finished. Only "Turn off now" ends a machine. For scripts: `stop` answers `stopped` or
  `shutting_down`, and 409 when the machine did not take the request.
- **A virtual machine is counted as running only if its process really is that machine.** After a
  restart of Kiboto a process number left in a file was trusted when any process had it: a
  machine could show "running" with nothing behind it and was left out of the automatic start,
  and Stop or Delete signalled an unrelated process.
- **Snapshots of a virtual machine only while it is off.** On a running machine a failed save or
  restore was reported as done, and one that took longer than ten seconds as failed; on a paused
  one the disk was changed while the machine still held it. A snapshot that cannot be made,
  restored or deleted is now said, with the reason.
- **No port of the NAS leads into a virtual machine any more.** For each machine that was not on
  the home network, a remote-login port was opened on every network of the NAS without saying so.
- **Read-only folders of a virtual machine are read-only.** The choice made when creating a
  machine was saved under one name and the one made in Edit under another, and only the first was
  read: a read-only folder became writable at the first edit. After this update a folder you
  marked read-only in Edit is read-only at the machine's next start.
- **Virtual machines, smaller repairs:** "Start" on a paused machine resumes it instead of marking
  it running while it stays frozen; a paused machine cannot be deleted; an extra disk left without
  a name gets its own file instead of the system disk's; "None" removes the installer image; a new
  name follows the rule for names; a change made while a machine starts or shuts down is no longer
  written over.

#### Fixes

- **Updating or restarting Kiboto no longer kills running virtual machines.** Nothing asked them
  to shut down: they were ended with Kiboto, and only those set to "Start with the NAS" came back.
  Before an update, going back to an earlier version, applying a settings backup, and the Restart
  and Shut down buttons of the NAS, each running machine is now asked to shut down and waited for,
  up to two minutes. One that has not finished by then is turned off, and Activity says so.
  Machines that ran before an update or a restart are started again afterwards.
- **When the Kiboto container is stopped from outside**, running machines are asked to shut down
  and Kiboto waits for them. Docker gives a container ten seconds unless told otherwise: the
  Compose files now set `stop_grace_period: 150s`. If you start Kiboto another way, raise the stop
  time there (`docker stop -t 150`, or the stop time of your template).

#### Fixes

- **Virtual machines: "Shut down", "Turn off now" and "Restart" ask first.** "Shut down" says that
  the system inside is asked and nothing is ended; "Turn off now" (was "Force stop") and "Restart"
  are red questions that say what is lost. While a machine shuts down its card shows "Shutting
  down" and updates by itself; if the machine has not finished after two minutes, the card offers
  "Turn off now".
- **The list of a virtual machine's snapshots shows them.** The window read the server's answer
  under a name the server never sent, so it said "No snapshots yet" after every snapshot, and
  nothing could be restored or deleted. While a machine is not off, the window says why its
  buttons are closed.
- **Virtual machines on the Settings page:** a paused machine shows "Resume", and "Shut down" asks
  like in the window. The forms no longer offer the disk types "sata" and "nvme", which stopped a
  machine from starting; a disk saved with one is shown as needing a change. No `ssh` command
  through a port of the NAS is shown any more.

#### Fixes

- **A UPS that answers with an error is "not readable", never "online".** A network UPS that was
  mis-set, or fell silent, was shown as online at 100 %. During a power cut Kiboto then recorded
  "power restored", sent an all-clear and started the apps again while the power was still out.
  The connection test now fails for such a UPS and says to check its name and sign-in. If a UPS
  stops answering during a power cut, an alert says so.
- **The safe shutdown has one rule: the first limit reached wins.** The limits are the UPS's own
  low-battery signal, the minutes of runtime left and the charge. Until now only the one you had
  chosen counted, and a UPS that reports neither runtime nor charge could never reach it: for
  such a UPS the shutdown now starts after the set time on battery (five minutes unless changed).
- **A low battery alone no longer starts the shutdown while the NAS is on mains.** After a long
  power cut a UPS reports "on mains, charging, battery low"; where Kiboto switches the NAS off, it
  did so again five seconds after every start until the battery had recharged. A UPS whose
  battery is unplugged is no longer taken for "on battery" either.
- **No single step can cancel the safe shutdown.** An error while warning the other computers,
  pausing a copy or stopping the apps ended the whole sequence without switching the NAS off.
  Each step is now guarded, and a failure is logged as an error. Virtual machines are asked to
  shut down as part of the sequence. When mains returns after the NAS has begun to switch off,
  the apps are no longer started again into the shutdown.
- **Every shutdown says that it starts.** With "after a set time on battery" nobody was told.
- **Overview reports a power cut on every kind of UPS connection**, not on one spelling only.

#### Fixes

- **One empty fan setting can no longer stop Kiboto's two-second loop.** An empty value sent
  through the API was saved; the loop that drives the fans then failed on every pass, and with it
  the live values, the alerts and the power-cut handling. Empty values are now refused, and
  stored settings that cannot be used fall back to their defaults.
- **The Fans tab changes only what you change.** Every switch or drag sent the tab's whole
  picture: the mode it had last drawn, the whole curve and two fixed temperatures. That silently
  undid a mode chosen elsewhere. A change the server refuses is now said, and the controls go
  back to what is really set.

#### Fixes

- **Drive Health no longer says "Automatic self-tests are off" when they are on.** The page asked
  an address no route answers and read the long test under a name the server does not send. It now
  shows the real schedule, and says so when the schedule cannot be read.
- **An open Drive Health window no longer reads every awake drive once a minute.** The window asks
  every minute, and a reading counted as current for only 30 seconds, so each time started a new
  read of every awake drive, also from a browser tab in the background. The list is now answered
  from the readings Kiboto takes every 30 minutes, the window stops asking while its tab is in the
  background, and "Refresh" still reads at once.

#### Changes

- **No more beeps on the Storage page.** Nineteen places played a sound, with no setting to turn
  it off.

#### Fixes

- **"Find this drive" speaks after it has tried, and says which light moves.** It beeped, marked
  the tile and announced "pulsing… for 5s" before asking the server, and threw the answer away.
  It now says "the light of the bay blinks" or "the activity light of the drive flickers", or that
  no light could be blinked and why. Drive Health has the button too.
- **The activity light really flickers.** The reads that make it flicker went through the
  system's cache, so on a drive in use nothing reached the drive. They now go straight to it.
- **The light bar is left alone when you look for a drive.** It flashed the same for every drive,
  which finds none, and stayed white afterwards instead of going back to your setting.

#### Fixes

- **The Storage page no longer draws a guess when it cannot read.** When the call for the drive
  bays failed, a picture was drawn from live statistics and named after the number of drives.
  When the call for the pools failed, a tree was drawn that labelled the system drive as parity
  and every NVMe as cache, under a green "online". Both now say that they could not be read, with
  "Try again"; a server with no pool says "No storage pool was found here".
- **Opening the Pools tab no longer looks at every drive.** Each opening and each Refresh looked
  for pools on other drives, which reads every drive's label. That is a button now ("Look for
  pools on other drives"), offered only where it can work: not in a container install, where no
  drive can be seen and an import cannot succeed. The found-pool notes no longer pile up.
- **"Refresh" on the Storage page speaks after the answer.** Drive bays, pools and cloud drives
  said "refreshed" at once, whatever came back; a refresh that failed now says so.

#### Fixes

- **The password form changes your own password.** The form in Settings acted on the built-in
  administrator's account, whoever was signed in. A second administrator who entered their own
  current password changed the built-in account's password and signed everyone out, while their
  own stayed as it was; family members and kids were refused. The form now changes the password
  of the person who is signed in, for every role, and keeps this browser signed in. "Admin
  username" (which renamed nothing) and "Email for notifications" (which sent nothing) are gone.
- **Sign-in hours hold for a session that is already open.** A session started after the hours
  were saved was never checked again and worked past their end, for up to 30 days. It now pauses
  at the end of the hours and resumes by itself when they start again.
- **A wrong code when turning off two-step sign-in no longer signs you out.** The answer was read
  as "your session ended": the sign-in screen appeared, and after signing in the same wrong
  request was sent again.

#### Fixes

- **A kid or a guest can be edited.** The Edit dialog listed six roles, without Kid and Guest. For
  a kid the Role field was blank and "Save changes" sent an empty role: the server answered
  "Something went wrong" and saved nothing, so neither the name nor the limit nor the sign-in
  hours could be changed. Both role lists now offer all eight roles, the role is sent only when
  you change it, and an unknown role is refused in plain words.

#### Fixes

- **A person who is turned off loses their network folders at once.** Turning off ended the web
  session only: the person's private folder and every open share stayed reachable over the
  network, and their sign-in to other apps stayed valid until someone pressed "Update people
  now". Both now follow at once, and come back with the same password when the person is turned
  on again.

#### Fixes

- **The Language menu in Settings works.** It did nothing, while the same menu in the top bar
  changed the language.
- **A failed update check says so.** Without internet, or when the release list refused to answer,
  the page read "Kiboto is up to date". It now says that the check got no answer and which
  version is running.
- **"Revert to previous version" can be reached.** The button sat inside the box that is hidden
  while Kiboto is up to date, which is exactly when it is needed after an update.

#### Fixes

- **The invite page is in the invited person's language.** It was drawn before the texts were
  loaded, so it was English whatever the language, and it called the role "ShareUser". It now
  waits for the language and says "Family member", "Kid" or "Guest".

#### Fixes

- **The main pool's kind is measured, not assumed.** It was always shown as btrfs, and with two or
  more drives as "RAID1" and parity protected whenever btrfs gave no answer. The level is now what
  btrfs reports, and empty when it reports none; a pool on another file system is named as that.
- **Listing the pools no longer looks at every drive.** Where the pool folder is not btrfs, a
  command that reads every drive ran with each listing, which the statistics collector asks for
  every 30 seconds.

#### Fixes

- **One rule for "warm" and "too hot".** The picture of the drive bays turned amber at 46 °C and
  red at 53 °C for every drive, Drive Health used 50 and 60 °C for hard drives and 70 and 80 °C
  for NVMe, and the alerts and the fans act at 50 and 55, 70 and 75. The same drive could be
  amber in one place and fine in the next. Every place now uses the limits of the alerts and the
  fans, by the drive's kind. A hard drive at 56 °C is "too hot" in Drive Health, as it is for the
  fans.
- **Drive Health uses three colours.** "Replace soon" was orange, a fourth colour; it is amber
  like "watch", with its own words.

## v2.0.0 (2026-11-10)
### 🏷️ ZettNAS is now Kiboto: Kib, answers that name their page, share links from anywhere, and safer sign-in

ZettNAS is now **Kiboto** and its assistant is **Kib**, at [kiboto.net](https://kiboto.net). Installs made before
keep working through the rename: the old setting names, the sign-in cookie, containers, networks, labels, metric
names and the old image name are all still accepted until Kiboto 2.2. Nothing to do before upgrading, but update to
this version before any later one: later versions are signed under the repository's new name, which 2.0.0 is the
first to accept.

#### Kiboto

ZettNAS is becoming **Kiboto**, and its assistant Zetty becomes **Kib**. The rename lands in steps;
installs made before keep working through it.

- **Kiboto and Kib on screen**: the interface says Kiboto and the assistant is Kib ("Ask Kib") in all
  five languages, including the desktop, Mission Control, the setup wizard, the front screen's brand
  and the web app's name; so do alerts, notifications, emails and the activity log. The ransomware
  guard's file in each share is renamed to `!Kiboto-guard-file.docx` the next time it is checked.
  The README and every doc say Kiboto too, with kiboto.net as the website. Zettlab and ZettOS, the
  hardware maker's names, stay.
- **The container is called kiboto**: a new install uses `unraid/kiboto.xml` (appdata in
  `/mnt/user/appdata/kiboto`) or the compose files, which now name the container `kiboto`. They pull
  `:latest` under the old image name until this release reaches stable, then `ghcr.io/fr0styx/kiboto`. An existing `zettnas-toolkit` container keeps its name and keeps updating: Kiboto finds
  itself under either name, the old Unraid templates stay until 2.2, and apps set up before still reach
  Kiboto by its old name on their networks.
- **Metrics, MIB and API names**: Prometheus metrics are `kiboto_*` and, until Kiboto 2.2, also under their
  `zettnas_*` names, so dashboards and alerts keep working. The SNMP MIB's objects are `kiboto*` (same
  OIDs). API responses carry `kiboto_app` and `addresses.kiboto` beside the old fields until 2.2. The MCP
  setup snippets name the server `kiboto`.
- **Files Kiboto writes get Kiboto names**: the log file is `logs/kiboto.log` (the old `zettnas.log` and
  its rotations are renamed to it once, so nothing earlier is lost), half-copied files are `.kiboto-part`
  (ones a transfer left before the update are still cleaned up), and downloads are named kiboto-…: the
  support bundle, recovery kits and keys, a person's data export, a VPN client's file and a theme
  (`.kiboto-theme.json`; theme files saved before still import). A new SNMP setup's v3 user is
  `kiboto_admin`; a saved one keeps its user.
- **Docker objects get Kiboto names**: what Kiboto creates from now on is called kiboto-*: the AI pack
  (`kiboto-ai`, serving `kiboto-chat` and `kiboto-embed`), the SFTP sidecar, the updater's helper and an
  app's own network (`kiboto-app-<app>`), labelled `com.kiboto.managed`. What an install made before
  keeps working until Kiboto 2.2: an existing `zettnas-ai` pack keeps its name, its downloaded models and
  its model names; an app keeps its `zettnas-app-` network; containers labelled `com.zettnas.managed`
  still count as Kiboto's (new ones carry both labels, so a rollback still knows them); the old SFTP
  sidecar is replaced by the new one; and "AI for apps" still answers to `zettnas-chat` and
  `zettnas-embed`, so apps set up with those don't need changing.
- **The image is ghcr.io/fr0styx/kiboto**: every build is published and signed under the new name and,
  until Kiboto 2.2, under `ghcr.io/fr0styx/zettnas-toolkit` too, so installs made before keep finding
  their updates, including through Unraid's own update button. In-app updates use the new name once it
  has the version (the old one otherwise) and accept a signature from the project's CI under either
  repository name, so renaming the GitHub repository to fr0styx/kiboto doesn't stop updates. Update
  to this version before that rename: older versions only trust the old repository's signatures.
- **Settings are named KIBOTO_\***: every `ZETTNAS_*` environment variable is now `KIBOTO_*`
  (`KIBOTO_DATA_KEY`, `KIBOTO_PLATFORM`, ...). The old names still work until Kiboto 2.2, and a new
  name set beside an old one wins. The compose files fall back to a `.env` that still uses the old
  names; the data key's systemd credential is read as `kiboto-data-key` or `zettnas-data-key`.
  Encrypted databases need nothing: the key derivation is unchanged.
- **Saved browser settings move over**: on the first load after the update, every setting the browser
  kept under a `zettnas…` name (dock, wallpaper, windows, language, …) moves to its `kiboto…` name
  before anything reads it, and a preferences backup made before restores under the new names. The
  session cookie is now `kiboto_session`; a browser signed in before keeps its `zettnas_session`
  and stays signed in, and signing out clears both.
- **kiboto.local**: with "Find this NAS by name" on, the NAS answers to `kiboto.local` and shows as
  Kiboto in Finder and Windows; `zettnas.local` keeps answering, so bookmarks and saved shares still
  work. A NAS that kept the default name moves to the new one; a name the family chose stays. The
  name service's container is now `kiboto-name` and replaces the old `zettnas-name`.

#### Security

- **Dependencies updated**: websockets 17.4, sqlcipher3 0.6.5 and pypdfium2 5.15.0 (the PDF page reader) in the app; the Node build image
  at its latest 26.13.0 digest; vitest 5.1, vite 8.3.6, lucide-static 1.70, globals and parse5
  for the frontend build and tests (jsdom stays on 30: version 31 writes some CSS differently in
  tests, and turns min-width and min-height into a property that doesn't exist); ruff 0.17.4, pytest-asyncio 1.4.1.post1 and
  diff-cover 11.0.1 for checks; and four GitHub Actions (docker/login-action 4.8.0,
  action-gh-release 3.0.4, CodeQL 4.39.3), each pinned by commit. The lock files carry the new
  versions with their hashes.

- **CI tools updated**: the image scan uses Trivy 0.76.2 (a security release) and image signing
  uses cosign-installer 4.1.3, both pinned by version and commit.

- **oauthlib 4.0.1** (CVE-2026-49272): the dependency behind requests-oauthlib moves to the fixed release.

- **A ZFS share rolled back inside Docker no longer loses its files** (NREL-7): ZFS shows a
  snapshot at `.zfs/snapshot/<name>` by mounting it on first access, which the kernel doesn't do
  inside a container, so there the snapshot read as empty and a rollback removed the share's
  files (the snapshot of the state before the rollback still held them). Kiboto now mounts such
  a snapshot read-only to read it, for rollbacks, browsing and restores, and unmounts it before
  the snapshot is deleted. A rollback from a snapshot that reads as empty while the share has
  files is refused. Found by the new round trip on real pools (`scripts/hardware_snapshots.py`).

- **btrfs shares roll back by the quick swap again** (NREL-7): `os.path.ismount` says yes for
  every btrfs subvolume, so the swap was never used and every rollback copied the files back.
  Mount points are now read from the mount table.

- **TrueNAS snapshots are deleted only when TrueNAS lists them** (CodeQL 471): deleting a snapshot
  looks it up first and uses the id TrueNAS gave, so the request never carries a dataset name as
  typed (one with "../" or a snapshot that isn't there is refused before anything is sent).

- **Stopping SFTP right after it starts also stops its file server** (SEC-34): the SFTP front now
  listens for a stop before it opens its port, so a stop in that first moment no longer ends it
  abruptly and leaves rclone running.

- **Only a person signed in can reset someone else's password** (SEC-26): an API token or a
  ticket with users:write can no longer change another account's password; resetting your own
  still asks for the current one.

- **Unsafe sign-in setups are refused now** (SEC-29; warned in 1.11, D11). Single sign-on
  needs an `https://` provider, and a sign-in finishes only in the browser that started it.
  Directory sign-in needs `ldaps://` or StartTLS, so no password crosses the network in the
  clear. A sign-in proxy reaches only the accounts it created; other accounts, admins
  included, sign in with their own password. The Security Advisor names what still needs
  changing. If sign-in stops working after the update, that is why: sign in with the
  account's password and change the address in Settings.

- **The shared folders follow share access over the network too** (SEC-28; warned in 1.11,
  D11). Where Kiboto runs Samba itself (generic Linux), smb.conf now lists who may open
  each share and who may only read, from the same settings the file manager follows; a
  share nobody may open is switched off. Lists set on a share by hand still win. Changing
  share access, a role or an account's status rewrites them.

- **Two-step accounts get their own shared folders password** (SEC-28). SMB can't ask for
  a code, so an account with two-step sign-in no longer opens the shared folders with its
  account password; under People, *Shared folders password* makes a separate one, shown
  once. Accounts that already had two-step sign-in are switched on the first start of this
  version.

#### Private AI

- **Phi-4-mini measured beside Qwen3-4B**: the nightly answer test now also runs Phi-4-mini (MIT
  licence) on the same 108 questions in five languages, recorded for choosing the default chat model
  (the catalog still falls back to Qwen2.5-3B, whose licence allows research use only).

- **The search checks hold tighter**: the nightly's hard set (files with names that say nothing,
  beside near-topic files) now fails the run when it gets worse; it had only been recorded. The
  nightly baselines carry their held-out figures, and the nightly's search sets allow a 0.01 drop
  instead of 0.02, since they score the same every night. The per-commit check on cross-language
  and paraphrase questions now guards each language and split, not only the question kinds.

- **Kib says "not in your files" instead of borrowing a related fact** (AI-28): with a
  reranker set up, the documents a question found are scored against it once more before Kib
  answers. When none of them looks like an answer, Kib says so in the question's language and
  the model isn't asked: it had given the washing machine's warranty date when asked about the
  TV's. A line in the prompt saying the documents looked unrelated didn't stop the model.

- **A multilingual reranker that runs on an Intel iGPU** (AI-12): `contrib/openvino-crossencoder`
  serves `bge-reranker-v2-m3` from its ONNX export with OpenVINO, at the `/v3/rerank` address the
  AI settings already take. The reranker now reads each result's whole chunk instead of the short
  excerpt, and its share of the ranking can be set (`rerank_weight`, default 0.2). The eval can
  run with it (`--rerank`, `--rerank-weight`).

- **Asking about a PDF, a Word file or a photo is tested end to end** (AI-22), and PDFs printed
  by Chrome are in the PDF tests beside the macOS ones (AI-21).

- **The nightly answer check guards the shipped model again, and scores it fairly** (NAI-10, NAI-18):
  the citation numbers in an answer ("… three bananas [1]") no longer count as a wrong second fact,
  and "… is not in the indexed files" counts as the right reply to a question the files can't
  answer. The baseline now comes from the first nightly with the answer model Kiboto ships
  (Qwen3-4B, q4_K_M, thinking off): 95% of answers right and 70% of unanswerable questions
  declined, so a drop fails the nightly instead of being skipped as "another model".

- **Sources from PDFs name the page** (AI-21): a search or chat source from a PDF shows "p. 4"
  next to its section, and Kib is told the page too. PDFs get their pages when they are next
  indexed (a changed file, or Re-index Knowledge Base in AI settings); empty pages now count, so the numbers
  match the reader's.

- **Summaries of long files cover the whole file** (AI-22): asking Kib to summarise, or what is
  in, a file too long to read at once makes it read the file in parts (up to six, spread over
  very long files), take notes on each, and answer from the notes, with a source per part.
  Before, only the first part was read. "Summarise" and "what's in it" now also work in German,
  French, Spanish and Chinese. Without a model running, the first part is read as before.

- **Drive Health no longer lists a drive that is still in the box as taken out** (DRV-9): SATA drives
  seen from the container came without their serial number, so the data drive that had once been
  read awake looked removed, and a sleeping drive was never recorded. The serial now comes from
  the drive's ID link or the serial number the kernel read at boot, and the model gets its full name
  (ST22000DM000-3Y6103, not ST22000DM000-3Y6); neither wakes a sleeping drive.

- **Docker cleanup says what it is doing after the last image** (NDOCK-1): it used to sit at 99% on
  "Removing image 10 of 10" with "0 B freed" while Docker swept the layers those images left (where
  the space is actually freed) and the space freed was measured. Both now show as their own steps
  in the progress bar, and the space Docker reports for the sweep shows as soon as it is known.

- **The background thumbnail pass shows in Jobs while it works** (NJOB-1): it used to appear only
  after finishing a batch of 200 files, which rarely happens while someone browses large photos, so
  only the opened folder's thumbnails were listed. It now shows from its first thumbnail and says
  when it is paused because the NAS is busy.

- **More background work in the Jobs centre** (NJOB-2): Docker clean-up, AI model downloads, app
  installs (and the AI pack), virtual machine installer downloads, drive self-tests, Unraid parity
  checks and the mover, scrubs on other platforms, replication runs, and the idle-time photo
  descriptions and photo search vectors now show there with their progress; the downloads and the
  Docker clean-up can be cancelled from it. Background passes show as paused while they wait for
  an idle NAS or a sleeping disk. Job titles now reach the page in the reader's language (the API
  had left out their message keys), and restores and snapshot jobs have a name in the list.

- **A file name can't add lines to the log** (CodeQL alert 472): the "Not a media file" note
  wrote the file's name and the decoder's error as they were, so a name with a line break could
  start a log entry of its own; both now go through one_line().

- **Background thumbnails make more of the time a disk is awake** (NPERF-10): the pass that fills
  in missing photo and video thumbnails only reads disks that are already spinning, so on a NAS
  whose disks sleep it works in short windows. It now shares each batch among three workers, and
  the queue of opened folders is kept in the data folder, so what was still waiting at a restart is
  made once its disk is awake instead of being forgotten. Nothing wakes a sleeping disk.

- **TrueNAS 27 and 28** (COMP-08): Kiboto no longer sends the TrueNAS API key to an `http://`
  address. Since 25.04 TrueNAS revokes a key that arrives without encryption, so it is refused
  before anything is sent, with a message to use `https://` (`TRUENAS_VERIFY_TLS=0` still accepts
  the self-signed certificate). New `TRUENAS_USER`: with the key's user set, Kiboto signs in with
  `auth.login_ex`, which TrueNAS 28 requires; without it the older sign-in, which 27 still has,
  stays. The calls Kiboto makes were checked against the TrueNAS 27 API reference.

- **Ask Kib answers what was asked, or says it isn't there** (NAI-19): the rules for answers from
  your files now say to give the value for that very case (a refill target, not the normal range;
  one person's entry, not another's), to check a fact is about the same person, thing and kind of
  event (an inspection date is not an insurance date), and not to offer a related fact when the
  files don't have the answer. The answer test was fixed where it was wrong: two questions labelled
  "not in the files" had their answer in the test documents (one now asks something they really
  don't say, the other is scored as a cross-language question, and a new gym question keeps ten
  that can't be answered), and a next step with its own number no longer counts against an answer.

- **The answer test hears more ways of saying "the files don't say"** (NAI-20): "is not provided in
  the given documents", "the documents do not mention …" and the Chinese "没有在…中提及" were scored
  as guesses although they decline correctly. A sentence that declines and still gives a number or
  a date of its own remains a guess.

- **A smaller image to download**: Python packages are installed without their precompiled
  bytecode (about 40 MB), which Python writes on first import instead, once per container. The
  iCloud sign-in's libraries had taken the image just over its 700 MB download budget.

#### Performance

- **The wallpaper gallery loads when it's opened** (NUX-15): the gallery, upload, rename, delete
  and the readability and glass sliders moved to `wallpaper-pane.js`, loaded when Mission Control's
  wallpaper pane opens or an image is dropped on the desktop. The first page load is about 1.7 kB
  smaller, room for the inline styles still left in the desktop's own modules.

- **The UPS settings are kept in one place** (NARC-8): they were written to four (a file, the
  database, a backup file and a copy on the pool, which could wake a disk on every save) and read
  back through six fallbacks. Now only the file holds them; a copy an older version kept is read
  once, moved into the file and removed. The copy on the pool is no longer read, so a stale one
  can't come back.

- **The fan watchdog rests where Kiboto drives no fan** (NPERF-6): on a host without fan
  control (no PWM in hwmon, no fan registers) it looked every 5 seconds; after its first minute
  it now looks once a minute and no longer reports a fan release there.

- **Converted videos play smoothly** (NVID-1): a video the browser can't play as it is is now
  converted once and kept, so it plays, seeks and replays like any file (clips up to two minutes
  are converted on the spot, longer ones in the background while the first viewing streams). When
  only the audio is the problem (an iPhone clip with PCM sound, an MKV), the video is kept exactly
  as it is and only the audio is converted. Also fixed: with Intel Quick Sync the live conversion
  stopped after the first frame, so a converted video showed a frozen picture. The kept copies
  take at most ZETTNAS_VIDEO_CACHE_MB (default 4096).
- **The Jobs centre shows the background work** (NJOB-1): the AI index learning new files (which
  you can stop there), the thumbnail pass with its progress, a folder's thumbnails being made and
  videos being converted. A thumbnail pass that made thumbnails stays in the history.
  Thumbnails made ahead of time now wait for the ones on your screen, so a folder you are looking at
  fills in first, and a folder's queue is worked by two threads instead of one.

- **RAW photos in DNG show their picture** (NPERF-9): iPhone ProRAW and other DNG files get a
  thumbnail and open in the viewer, from the JPEG preview stored inside the file (the RAW data is
  never read); they were plain file icons and opened as a hex dump.
  The AI index takes DNG photos too, so photo search finds them and their thumbnails are made in
  the background like other photos'.
- **The photo viewer always closes** (NUX-25): opening a second photo while a big folder was still
  loading left a second viewer behind whose close button did nothing.

- **Photo and video thumbnails are ready before you scroll to them** (NPERF-8): opening a folder
  makes thumbnails for everything in it, not just what is on screen, and while the NAS is idle a
  background pass fills in the missing ones for every indexed photo and video, only on disks that
  are already awake. Thumbnails now stay in the browser for a year (an edited file gets a new one),
  and the cache is trimmed without re-reading itself every few hundred thumbnails, so a cache of
  hundreds of thousands stays cheap. A large library can raise ZETTNAS_THUMB_CACHE_MB (about
  13 kB per thumbnail).

- **The card reader is asked about its cards only when something changes** (PERF-18): Kiboto
  now listens for the kernel's own notice that a card went in or out, and reads the slots' size
  then (and every half minute, in case a notice was missed), instead of on every two-second
  pass. Where those notices can't be heard, the slots are read as before.

#### Usability

- **No alert storm from a CPU at 80 °C**: a CPU hovering around 80 °C under load switched the fans'
  full-speed override on and off every few seconds, and each switch raised a "Critical Temperature"
  alert. Once forced to full speed, fans now stay there until the CPU is 5 °C
  under 80 and every disk 3 °C under its limit, and a return within 15 minutes of the last alert is
  logged without a new notification. Fans still go to full speed every time.

- **CPU and fan alerts once per crossing, like drives**: a CPU at its warning or critical
  temperature added an event on every stats tick, and a stalled fan did too, so a long spell of load
  could push everything else out of the 100-entry event log. Each now alerts when it starts (and
  again when the CPU goes from warning to critical), re-arming after the CPU has cooled 5 °C or the
  fan spins again.

- **Dock styles in the stylesheet**: the dock's hover previews (desktop, search, notifications,
  copy progress), the search button and the notification badge take their look from classes
  instead of inline styles; only an alert's colour and the progress width stay inline. They look
  the same in both themes.

- **Alert count in the reader's language**: the dock's notification preview said "12 total" in
  English in every language; it now reads "12 insgesamt", "12 au total", "12 en total" or "共 12 条".

- **The dock's previews say it right**: the desktop preview said "1 Active Windows"; it now counts
  with the language's plural ("1 active window", "2 aktive Fenster"). An alert without a title and
  the copy preview's placeholder words are translated too.

- **Load average in the reader's number format**: Mission Control showed "0.52, 0.48, 0.41" in every
  language; German now reads "0,52 · 0,48 · 0,41".

- **Home button leaves closed windows closed**: with nothing showing, the dock's Home button
  brought back every window it had ever tracked, so an empty Stack Inspector or container window
  could pop up; it now brings back only windows that are open, and closing the Stack Inspector
  closes it rather than minimizing it.

- **The desktop preview under Home does the same**: clicking the preview card that shows when you
  hover the Home button could still bring back an empty Stack Inspector or container window; it
  now uses the Home button's own rule and brings back only open windows.

- **Dock badge stays on**: opening or closing a window redrew the dock with an empty notification
  badge, so the unread count vanished for a couple of seconds until the next update; the dock now
  puts the count back as it redraws.

- **Job progress to one decimal**: the Jobs centre showed a parity check at 66.7 % as 67 %; it now
  shows progress as the source gives it, to one decimal, in the reader's number format.

- **Finished jobs can be cleared**: the Jobs centre's Recent list has a Clear button. It removes the
  finished jobs you can see (an administrator's clears everyone's); running jobs stay, and a cleared
  job doesn't come back after a restart.

- **A parity check no longer reports an error it didn't find**: the Jobs centre showed Unraid's
  "correct parity" switch (on = 1) as the number of errors, so a correcting check that had found
  nothing said "1 errors found so far". It now shows Unraid's own count and says corrected or found
  to match the check, in the reader's language.

- **index.html has no static inline styles left** (NUX-15): the last 72 (setup wizard, top bar pills,
  desktop widgets, the diagnostics, event, fan-preset, sideload and media-organizer dialogs, the
  notification centre and the copy toast) moved into `65-index-markup.css`. What stays inline are
  display switches that code toggles. Every element computes the same style as before, signed in and
  out, in both themes; the first load is a little smaller.

- **The sign-in and lock screens use classes** (NUX-15): 17 inline styles in index.html moved into
  the lock screen's sheet; a display the sign-in code switches stays inline. Both overlays keep their
  position, stacking, colours and blur, checked in the browser.

- **The frosted-glass blur shows in Chrome and Firefox again**: the CSS minifier keeps only the last
  of `backdrop-filter` and `-webkit-backdrop-filter` in a rule, and 66 rules wrote the standard one
  first, so menus, flyouts, toasts and panels had their blur only in Safari. They write it last now.
  Eco mode and the system's reduce-transparency setting take the blur away everywhere, not only
  from the main windows, dock and widgets.

- **The Add-a-shortcut dialog uses classes** (NUX-15): 24 inline styles became 23 classes; the
  same look, checked in both themes. The two tab panes keep only their display inline, which the
  dialog switches.

- **Toasts and the confirm and prompt dialogs use classes** (NUX-15): 25 inline styles became 19
  classes beside the toasts' own rules; the same look, checked in both themes, and the first load
  is a little smaller.

- **The dock's and the desktop's right-click menus use classes** (NUX-15): 35 inline styles became
  12 classes beside the menus' own rules; the same look, checked in both themes.

- **The user menu uses classes** (NUX-15): its 19 inline styles became 13 classes beside the menu's
  own rules; the same look, checked in both themes, and the first load stays at its size.

- **Mission Control's time zone list, calendar agenda and feeds use classes** (NUX-15): 41 inline
  styles that widgets.js wrote into them moved into `77-mc-lists.css`, which loads with Mission
  Control; each class computes the same style as the one it replaced, checked in both themes.

- **Time Machine finds Kiboto's own Time Machine shares** (FEAT-09): with Find the NAS by name on,
  a share with Time Machine turned on is announced to Macs as a backup disk, so it shows up in
  Time Machine's disk list. Only while Kiboto's own Samba serves it; a host's Samba (Unraid,
  TrueNAS) announces its shares itself. The name service no longer shows the app's health check.

- **The name service listens only where it has to** (CodeQL alert 473): it listened on port 5353
  of every interface; it now listens on the mDNS group's address only and answers from the NAS's
  own address.

- **The share access dialog uses classes** (NUX-15): its 17 inline styles moved into 16 classes in
  76-share-access.css, which loads with the people dialogs; each checked in a browser to compute the
  same style in both themes.

- **"Send me files" links** (NFEAT-2): sharing a folder can make a link that lets anyone with it
  drop files in, without an account and without seeing what is in the folder. Files stream
  straight into the folder, never overwrite one that is there, and get plain names; the link has a
  total size (5 GB unless set), keeps its password and expiry like any share link, stops when its
  maker can no longer write there, and each file that arrives is noted in the activity log. With
  public links on, it works from anywhere.

- **Share links from anywhere** (NFEAT-2): a switch in Network → File Sharing Services publishes
  the share links, and only them, through Tailscale Funnel on port 8443, so a link works for
  someone outside the home without router changes. The rest of Kiboto stays private. New links
  then carry the internet address, and the share dialog says where a link works. Turning it on is
  confirmed in the app; the first time, Tailscale may ask the tailnet's owner to allow Funnel (the
  card shows the link). The address carries the NAS's Tailscale name: give the device the family's
  own name, not the product's, so links already sent survive a rename.

- **Download from iCloud Photos with an Apple ID** (NFEAT-3): right-click a folder in the File
  Explorer and choose "Download from iCloud Photos…". Sign in with the Apple ID and the code Apple
  sends; the password is used for that sign-in only and never kept, only Apple's session is (in a
  private folder for each NAS user). Every photo's original is streamed into the folder, filed by
  year and month with its real date like the export import, and a photo brought home once isn't
  downloaded again. It runs in the Jobs centre. Through the iCloud web interface (pyicloud), which
  Apple doesn't promise to keep; with Advanced Data Protection on, "Access iCloud Data on the Web"
  has to be turned on first. Apple asks for a new sign-in every few weeks to months.

- **Find the NAS by name** (NFEAT-8): computers and phones on the home network reach it as
  `zettnas.local`: `http://zettnas.local:<port>` in a browser, `\\zettnas.local` in Windows, and in
  Finder's sidebar when the NAS shares files over SMB. Turned on (and confirmed) with the switch in
  Network → File Sharing Services, where the name is set too; a renamed NAS keeps answering to its old name too, so bookmarks
  and saved shares keep working. A small container on the host's network does the answering (the
  app's own container can't reach the network's multicast); it shares the port with a responder the
  host may already run, such as Unraid's, and steps aside to `<name>-2` if another device has the name.

- **Bring photos home from Google Photos and iCloud** (NFEAT-3): right-click a Google Takeout or an
  iCloud Photos export in the File Explorer (its .zip parts, or the folder they were unpacked into)
  and choose "Bring photos home…". Kiboto says what the export holds, files every photo and video
  under a folder per year and month by when it was taken (from Google's sidecar files, iCloud's
  "Photo Details" list, else the photo's EXIF) and sets each file's date to that moment. Album
  copies and photos already there are skipped, photos deleted in iCloud are left out, and the
  export is only read. The import runs in the Jobs centre and can be cancelled. Kiboto never signs
  in to Google or Apple: it reads the files you download from them.

- **The file viewer's markup uses classes** (NUX-15): 16 inline styles in the viewer's loading,
  details, audio, PDF and error views and the video bars moved into 14 classes in its own lazy
  sheet (74-viewer-markup.css), each checked in a browser to compute the same style in both
  themes. The 11 left inline are shown and hidden by the code or animated.

- **The Apps window scrolls sideways from its bottom edge**: the horizontal scrollbar is the
  window's bottom edge, like the vertical one on the right, instead of floating above the last
  rows.

- **Twenty-six more panes are built from stylesheet classes** (NUX-15): Backups,
  Notifications, About, Desktop widgets, Tailscale & WireGuard, Calendar, Language, Theme,
  Glass, Screensaver, Security, AI index, Power, Dock, Network services, Unraid, Wallpaper,
  AI chat, AI knowledge, Apps, Network, Ports, Virtual machines, Replication, Shares and
  People, plus Mission Control's 18 dialogs (pools, shares, snapshots, backup jobs, network
  settings and more); 1,230 inline styles became classes, pixel-for-pixel the same in both
  themes.

- **The container details window and the Docker dialogs are built from stylesheet classes**
  (NUX-15): the details window's tabs and delete dialog, and the install-an-app, clean-up and
  app-sources dialogs, use 177 classes instead of 304 inline styles, in sheets that load with
  that code rather than on first paint; pixel-for-pixel the same in both themes.

- **The storage panes are built from stylesheet classes** (NUX-15): the chassis, pools, shares
  and remote storage panes and their dialogs (drive slots, cloud drive, SFTP users, new share,
  snapshots) use 81 classes instead of 108 inline styles; pixel-for-pixel the same in both
  themes.

- **Kib's answers are built from stylesheet classes** (NUX-15): chat replies, their markdown
  and the knowledge-search answer use 60 classes instead of 70 inline styles; pixel-for-pixel
  the same in both themes.

- **The toolkit drawer is built from stylesheet classes** (NUX-15): its panels use 64 classes
  instead of 105 inline styles, in a sheet that loads with the drawer rather than on first paint;
  pixel-for-pixel the same in both themes.

- **The VM dialogs are built from stylesheet classes** (NUX-15): creating and editing a VM, Connect,
  the KVM check, snapshots and backups, the ISO library and the QEMU error use 209 classes instead
  of 338 inline styles, in the sheet that loads with the VM windows; pixel-for-pixel the same in
  both themes.

- **The Virtual Machines window is built from stylesheet classes** (NUX-15): its title bar, the
  memory and vCPU strip and the VM cards use 46 classes instead of 70 inline styles, loaded with
  the window; pixel-for-pixel the same in both themes.

- **The stack inspector is built from stylesheet classes** (NUX-15): the Compose stack window and
  the stack picker use 46 classes instead of 58 inline styles, in a sheet that loads with them;
  pixel-for-pixel the same in both themes.

- **The network panes are built from stylesheet classes** (NUX-15): the network map, replication
  and copy history, the Tailscale peers and the bond and bridge dialogs use 42 classes instead of
  80 inline styles; pixel-for-pixel the same in both themes.

- **The rest of the AI panes are built from stylesheet classes** (NUX-15): model picks, learning
  results, folders, the index summary, photo search with its preview panel, the search history
  and a chat reply while it streams use 58 classes instead of 60 inline styles; pixel-for-pixel
  the same in both themes.

- **The Docker panel's messages are built from stylesheet classes** (NUX-15): the empty, no-match
  and error rows, the catalog error and the sideload check use 14 classes instead of 13 inline
  styles; pixel-for-pixel the same in both themes.

- **The file explorer is built from stylesheet classes** (NUX-15): its windows, the collision,
  share-link and media-organizer dialogs use 52 classes instead of 76 inline styles, in the sheet
  that loads with the explorer; pixel-for-pixel the same in both themes.

- **The file explorer's sidebar and inspector are built from stylesheet classes** (NUX-15): the
  favorites list and the inspector's folder, file and permissions views use 30 classes instead of
  48 inline styles; pixel-for-pixel the same in both themes.

- **The media organizer and sideload dialogs are built from stylesheet classes** (NUX-15): their
  30 inline styles in the start page move into the sheets that load with the file explorer and the
  Docker panel, so the first page gets smaller; pixel-for-pixel the same in both themes.

- **The people dialogs are built from stylesheet classes** (NUX-15): adding and editing a person,
  resetting a password and setting up two-factor sign-in use 25 classes instead of 66 inline
  styles, in a sheet that loads with the people code; pixel-for-pixel the same in both themes.

- **The diagnostics preview is built from stylesheet classes** (NUX-15): its 10 inline styles in
  the start page move into the Mission Control sheet; pixel-for-pixel the same in both themes.

- **The notification channel dialog and the diagnostics preview's contents are built from
  stylesheet classes** (NUX-15): 70 inline styles become 20 classes; pixel-for-pixel the same in
  both themes.

- **Mission Control's hardware and VM cards are built from stylesheet classes** (NUX-15): the
  graphics and AI-accelerator cards and the VM summary and KVM check use 20 classes instead of 32
  inline styles; pixel-for-pixel the same in both themes.

- **The Containers window is built from stylesheet classes** (NUX-15): its toolbar, table and
  catalog use 23 classes instead of 28 inline styles, loaded with the window; pixel-for-pixel the
  same in both themes.

- **The start page is built from stylesheet classes** (NUX-15): the desktop widgets, the login and
  lock screens, the setup wizard and the always-loaded dialogs and menus use 193 classes instead of
  251 inline styles; pixel-for-pixel the same in both themes. The first-load budget goes from 220 to
  221 kB to make room (the page now loads 0.9 kB more).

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
