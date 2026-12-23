# Open a backup without Kiboto

Your copies outside Kiboto (Settings › Backup › **Copies outside this Kiboto**) are not locked into
Kiboto. Each one is a **restic repository**: an encrypted folder of versions that the free program
[restic](https://restic.net) reads on any Windows, Mac or Linux computer. If the NAS is broken, stolen
or gone, your files still come back, as long as you have two things:

1. **The copy itself**: the USB disk, the network folder, the backup server or the cloud bucket.
2. **Its key**: the recovery key Kiboto made for that copy. Without it nobody can read the copy, not
   you and not Kiboto.

In Settings › Backup each copy has **Open without Kiboto**. It shows these steps with that copy's own
address already in the commands, says where its key is kept, and saves a **recovery sheet** to print.

## Where the key is kept

Kiboto keeps each copy's key on the NAS, and gives it to you in the copy's **recovery kit** (a text
file: the key, where the copy is, any cloud or server sign-in it needs and the commands). Backup shows
"Recovery kit not saved" until you have downloaded or copied the kit at least once. Keep the kit
**outside** the NAS: in a password manager, on a USB stick in a drawer, or printed.

The **recovery sheet** is a page to print or keep as a PDF. It says where the copy is, which folders
it holds, where you keep the kit (a line to write it down), and these steps for all three systems.
It does **not** hold the key, unless you tick *Put the recovery key on the sheet*: then anyone who
finds the sheet can read the whole backup, so keep it locked away. A cloud copy's settings and a
backup server's password are never on the sheet; they are in the kit.

## What you need on the other computer

- **restic 0.14 or newer** (check with `restic version`). Older Linux releases ship an older restic
  that cannot read the copy: download the current one from restic.net instead.
- For a cloud copy (its address starts with `rclone:`): [rclone](https://rclone.org) as well, and the
  cloud settings from the kit.
- For a backup server that asks for a sign-in (`rest:` addresses with a user name): restic 0.17 or
  newer, and the user name and password from the kit.
- Space for what you bring back. Restore into a **new, empty folder**; nothing is written to the copy.

The commands below list versions and restore files only: they never change or delete anything in the
copy. When restic asks `enter password for repository:`, paste the recovery key from the kit. It does
not show while you paste it.

The examples use a USB disk named `BACKUP1` with the copy in its `kiboto` folder (on the NAS:
`/mnt/disks/BACKUP1/kiboto`). Use your copy's own address: **Open without Kiboto** fills it in.

## Windows

1. Open **PowerShell** and install restic (and rclone for a cloud copy):
   ```powershell
   winget install --exact --id restic.restic
   winget install --exact --id Rclone.Rclone   # cloud copies only
   ```
   Without winget, download restic for Windows from restic.net and unzip it.
2. Plug in the backup disk. Windows gives it a drive letter (here `D:`). Windows cannot read a disk
   formatted for Linux (ext4, btrfs, XFS): then use a Mac with a reader for it or a Linux computer,
   or start any computer from a Linux live USB stick.
3. List the versions:
   ```powershell
   restic -r 'D:\kiboto' snapshots --tag kiboto
   ```
4. Bring back the newest version:
   ```powershell
   restic -r 'D:\kiboto' restore latest --tag kiboto --target "$HOME\Restored"
   ```
   Only one folder: add `--include '/mnt/user/Documents'` (the folder's path on the NAS).

## Mac

1. Open **Terminal** and install restic with [Homebrew](https://brew.sh):
   ```bash
   brew install restic          # add rclone for a cloud copy: brew install restic rclone
   ```
   Without Homebrew, download restic for macOS from restic.net (`darwin_arm64` for Apple silicon,
   `darwin_amd64` for Intel), unpack it with `bunzip2` and make it runnable with `chmod +x`.
2. Plug in the backup disk. It shows up under `/Volumes/<its name>`. macOS reads exFAT and FAT disks
   on its own; a disk formatted for Linux needs a Linux computer.
3. List the versions:
   ```bash
   restic -r '/Volumes/BACKUP1/kiboto' snapshots --tag kiboto
   ```
4. Bring back the newest version:
   ```bash
   restic -r '/Volumes/BACKUP1/kiboto' restore latest --tag kiboto --target ~/Restored
   ```

## Linux

1. Install restic (and rclone for a cloud copy):
   ```bash
   sudo apt install restic      # Debian, Ubuntu
   sudo dnf install restic      # Fedora
   ```
2. Plug in the backup disk. The desktop mounts it under `/media/<you>/<its name>`.
3. List the versions:
   ```bash
   restic -r "/media/$USER/BACKUP1/kiboto" snapshots --tag kiboto
   ```
4. Bring back the newest version:
   ```bash
   restic -r "/media/$USER/BACKUP1/kiboto" restore latest --tag kiboto --target ~/Restored
   ```
   restic can also show the copy as a folder to browse: `mkdir ~/backup && restic -r "…" mount ~/backup`
   (Linux with FUSE; stop it with Ctrl+C).

## Copies that are not on a USB disk

- **A network folder** (`/mnt/remotes/<name>/…` on the NAS): connect that network folder on the
  computer and use the place where it shows up.
- **A backup server** (`rest:http://…` or `rest:https://…`): the address stays the same. If the
  server asks for a sign-in, set it first, with the user name and password from the kit:
  ```bash
  export RESTIC_REST_USERNAME='sam'
  export RESTIC_REST_PASSWORD='<from the kit>'
  ```
  In PowerShell: `$env:RESTIC_REST_USERNAME = 'sam'` and `$env:RESTIC_REST_PASSWORD = '<from the kit>'`.
- **The cloud** (`rclone:<remote>:<path>`): save the kit's `rclone.conf` part as a file, then point
  rclone to it before the restic commands. The address stays the same.
  ```bash
  export RCLONE_CONFIG=~/Downloads/rclone.conf
  ```
  In PowerShell: `$env:RCLONE_CONFIG = "$HOME\Downloads\rclone.conf"`. The cloud settings are a key too:
  delete the file when you are done.

## What comes back

Restored files keep their folders from the NAS inside the target folder, for example
`Restored/mnt/user/Documents/…`. To bring back an earlier version instead of the newest one, pick its
ID from the `snapshots` list and use it in place of `latest`. To find one file first:
`restic -r '…' ls latest --tag kiboto` lists what the newest version holds.

Each copy also holds copies of Kiboto's own settings (tagged `kiboto-settings`): `--tag kiboto` leaves
them out. They are only useful to a new Kiboto: install Kiboto and choose **Restore from a recovery
kit** in the setup wizard (see "Recover on new hardware" in [BACKUP_GUIDE.md](BACKUP_GUIDE.md)).

A **settings backup** file (`.kibak`) is different: it holds Kiboto's settings, not your files, and
only Kiboto opens it (Restore from a settings backup). Plain copies made by a backup job to a folder
are ordinary folders: open them as they are.

## Practise once

Try it before you need it: on another computer, bring back one folder you know into a new empty folder
and open a file from it. Then you know the kit is complete, the key works and restic reads the copy.
Practise again after you change where a copy goes or the sign-in of its server.
