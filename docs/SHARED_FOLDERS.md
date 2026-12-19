# Shared folders

A shared folder is a folder your computers and phones open over the network: SMB for
Windows and Mac, NFS for Linux. **Settings → Shared folders** lists them, says who can open
each one, and how to connect.

## Sharing a folder

Sharing takes two steps: pick the folder, then choose who may open it. The folder must be
inside the storage folders; Kiboto refuses its own data folder and says why.

## Who can open it

Each person, or a whole group of people (made under People), gets one of three levels per folder:

- **Can view and change**
- **Can view**
- **No access**

Administrators always open every folder, and everyone always has their own folder. On a NAS
where Kiboto runs the file sharing itself, this is **one list for Files and the network**:
what you choose here is what someone gets in Files and from their computer.

On Unraid or TrueNAS the host runs the network sharing. The page then says so: the list
applies to Files, and over the network the host decides.

The **Who can open it** window shows which rule supplies each person's access. An individual
rule wins, even **No access**. Otherwise Kiboto uses the highest level from their groups,
then the SMB list, the folder default, the role default or the general default, in that order.
Choose **Inherited** to remove an individual rule. Check the level shown beside it before
saving. Unchanged people keep following their groups. Guests can only view files.
The choices respect each role's maximum access. Helpers have no access to shared folders
and do not appear in the list.

## How to connect

Each folder's **How to connect** shows the address with a Copy button:

- **Windows**: map a network drive to `\\name.local\folder`. Where Kiboto serves the files itself
  (its own OS, or an install that runs Kiboto's file server) and **Find this NAS by name** is on,
  Windows PCs also list the NAS under **Network** in File Explorer. One service answers for
  that: the file server's own where it runs one, otherwise Kiboto's name service, which searches
  first and stays out when the box is listed already. On Unraid, Unraid's own service does that.
- **Mac**: in Finder, press ⌘K and enter `smb://name.local/folder`.

Where Kiboto serves the files itself, a shared folder belongs to the file server's own user, and
everyone who may open the folder reads and writes as that user. A private folder belongs to its
person: each person has a system account of their own with a number that never changes, signs
in as it, and what they save there is theirs. Who
may open it is what the folder's card says: the file server is told those names and lets nobody
else in. A change to who may open a folder counts at once: connections to that folder are closed
and connect again under the new settings, while other folders stay connected and a copy that is
running there goes on.

**NFS** (for Linux computers) has no sign-in: an export says which computers may reach it. A new
export lets those computers write as the file server's user too, so what they save can be
changed over SMB and the other way round. A client can never act as root or as a system
account there. The choice of how NFS maps users stays on the
folder's NFS settings for those who need another (a database in a container, for example).

You sign in with your Kiboto user name and password. Someone with two-step sign-in uses a
separate password for network folders; they make it right there, on the folder's card.

## Backups from a Mac

A folder can take Time Machine backups from Macs (**Backups from a Mac**). It needs a size
limit, so the backups cannot fill the storage, and it is reached over SMB, so SMB stays on
for it. The page shows the steps on the Mac.

## Other ways to connect

Under **Other ways to connect**: WebDAV (for apps and phones that speak it) and SFTP (for
FileZilla, Cyberduck or a terminal), each with its own address and what it may open.

## Who changed what

Changes made in Files are always in the file activity log (the History app).
Changes made over the network are recorded only for the folders you choose: **Activity** on a
folder's card. With it on, new files, saves, renames, moves, deletes, new folders and permission
changes made over SMB and WebDAV are recorded with the person, the address and the computer's
name; opened files are a tick of their own (at most one entry per file, person and minute; it
costs some speed on a busy folder), and chosen people can be left out. Nobody is disconnected
when you turn it on, so computers already connected over SMB are recorded only after they connect
again: an idle one is disconnected after 15 minutes and recorded from its next connection, one
that keeps a file open stays unrecorded until it reconnects.

- Private folders are never recorded, by any way in.
- SMB is recorded where Kiboto runs the file server (Kiboto OS, and Kiboto on plain Linux with its
  Samba container). Beside Unraid and other NAS systems their own file server shares the folders
  and Kiboto leaves its settings alone, so only WebDAV is recorded there. It needs Samba 4.14 or
  later (Kiboto OS has it): with an older Samba, or one whose version Kiboto can't tell, SMB is
  not recorded, because a Samba that does not know the names Kiboto records by refuses every
  connection to the folder. The Activity dialog says so.
- A save through a temporary file (Word, Excel, LibreOffice, a Mac app) is one entry for the file
  saved. A delete says "to Trash" only when the bin keeps it: never for a folder or for
  the names the bin leaves out (`*.tmp`, `~$*`, `.~lock.*`).
- SFTP and NFS are not recorded: Kiboto's SFTP server does not say who changed which file, and NFS
  does not say which person made a change.
- Entries are kept 90 days on the disk with Kiboto's own data, never on a storage drive, and are
  written in batches, so recording never makes a file operation wait or wakes a sleeping drive.

## Bring your files over from another NAS or a PC

Settings → Shared folders → **Copy from another NAS or PC**.

1. Say where the files are: another NAS or a PC (a Windows share), or a machine you reach with
   SSH. Give its address and an account there that can read the files.
2. Choose the folder there and the shared folder here. The folder arrives inside the shared
   folder under its own name.
3. **See what would be copied** compares both sides and writes nothing. Files that are already
   here with the same size and date are skipped.
4. **Copy now**. When it finishes, Kiboto compares both sides again; "Copied and checked" means
   nothing was left over. If files are missing, it says how many; **Copy again** fetches them.
5. **Forget the connection** removes the connection and its password from this NAS.

Nothing is changed or deleted on the other machine. A copy that stops (a cable, a sleeping PC)
keeps what it already copied; copying again goes on from there.
