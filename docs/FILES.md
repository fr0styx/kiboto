# Files

**Files** opens the folders you may use: your own folder and
the shared folders you have been given. Opening it doesn't wake sleeping drives.

## Home

A new Files window opens at **Home**: the folders you pinned, the files you opened lately, the
folders shared with you, and the storage places with their free space. Nothing on Home wakes a
drive: a place on a sleeping drive is marked **Asleep**, and opening it wakes the drive. **My
files** is your own folder. The side panel groups the places (Home, Pinned, Views, Storage, then
Trash), and the path at the top says the place's name, such as "My files › Holidays".
The folder you were in and your open tabs come back in any browser you sign in to.

## Searching

One search box looks in the folder you are in. Its chips narrow the results by kind, when a
file changed, its size, whose files (yours in My files, or others') and a label. **In:** says where
it looks: **This folder** or **Everywhere**; Everywhere asks only the index, so no drive wakes.
**Inside files: off · Turn on** looks at the words inside files too. To ask Kib by meaning, use the
✨ AI button in the search box.

## Seeing your files

List, Icon or Compact view, and the sort order, are remembered for you. Hidden files are
hidden by default; **Show hidden files** shows them (with a count of how many there are).
**Quick look** previews a file without opening it; its Copy button copies the text, the
image or the path, whichever fits the file.

Videos and songs play in Files. What the browser can't play, the NAS converts as it plays; every
audio and subtitle track can be picked, and where you stopped is kept for you (**Continue
watching**). Posters from TMDb and subtitles from OpenSubtitles stay off until you turn them on
with your own key in **My account**. Photos open in the picture viewer, including HEIC, AVIF,
TIFF and camera RAW files, at full size; turning a photo doesn't lose quality, and its marks go
into an XMP file beside it.

## Who owns what you make here

A file you upload, a folder you make, a copy and what comes out of an archive belong to the
folder they land in: they get that folder's owner and group. Where the folder lets its group or
everyone write, they may change the new file too. So what you put into a shared folder here can
be changed, renamed and deleted over the network share by the same people as everything else in
it. A file that only its owner may read keeps that when it is copied. The same goes for files
copied from another NAS or PC and for the folders the film and series tidy-up makes.

Files that arrive over **WebDAV or SFTP**, and files a **two-way sync** brings from the cloud,
stay the system's and get the shared folders' group and right to write. The people who may use
the folder can change them over the network share too.

A file you **move** keeps its owner, also when it goes to another drive.

What is **restored** is put back as it was: a file or folder from a snapshot keeps the owner it
has there, and an earlier version put back keeps the owner of the file it replaces.

Kiboto only does this for what it has just made. A file that was there before keeps its owner,
also one made here by an earlier version: those belong to the system, and can be read over the
network and not changed there. For those, open the folder's details, go to **Permissions** and
press **Give to this folder's people**: everything in the folder that still belongs to the system
gets the folder's owner. What belongs to someone else is not changed, and app folders are left
out. It works on a shared folder or a folder inside one, not above them (a drive's or pool's
top folder holds appdata and system, which stay the system's). It reads the whole folder, so on a large one it takes a while and wakes the drives it is on.

## Deleting and Trash

Deleting moves a file to **Trash** in its shared folder, where you can put it
back; it stays there for 30 days. A file larger than the bin keeps (a tenth of its drive) stays in the bin for one day,
then goes for good; Files says so before you delete it. **Empty Trash** deletes for
good. Your private folder has its own Trash. A bin on a sleeping drive is not
shown, so the drive stays asleep; it appears once the drive is awake.

When an upload has the same name as a file already there, **Replace** puts the old one in
Trash and **Keep both** keeps both.

## Copies, moves and uploads

On a phone, **Add photos** shows how many files Kiboto confirmed, including those already
there. Open the folder to check them before deleting originals. Reopen **Add photos** in
the same Files window to see the last count again. Select missing files again with the
same destination and date sorting. Keep the page open while sending. This count cannot
confirm a second backup. If your personal folder is unavailable, Kiboto waits for a folder
choice unless you previously chose **This folder** on this device.

Copies, moves, uploads and deletes show in **Tasks**, the ⇅ button in the top bar, with the
other work running in the background: under **Now** while they run, with pause, resume and
cancel, and under **Finished** after. Files' **Transfers** button opens it on your own.
A copy that takes more than a moment makes the ⇅ button pulse. **Transfers** was an entry in the
Start menu; the Start menu's search still finds it by that name and opens Tasks.

## Earlier versions

Right-click a file or folder and choose **Earlier versions…** (on a phone, it is in the item's
**···** menu) to list the earlier versions the NAS kept; the panel shows only what you may do there.
**Restore a copy** puts the old version next to the current one under a free name; nothing is
overwritten. Anyone who may write in that folder can do it, and a folder comes back whole.
**Replace current** puts the old version in its place and the current one in Trash: in
a shared folder only an administrator does that; in your own private folder, you do. A whole shared
folder comes back from **Backup → Get something back**. Your private folder keeps earlier versions of its own, which you open and get files back from
yourself.

**Earlier versions** was an entry of the Start menu; the Start menu's search still finds it by that
name and opens Files at your private folder with its earlier versions open.

## Links

- **Share link**: a link to a file or folder for someone without an account, working for
  the time you choose or until you stop it.
- **Send me files**: a link others use to upload into one of your folders. The activity log
  notes each file that arrives.

**Shared by me** in Files' side panel lists every link you made, with what it opens
and how long it works, and stops one. It was **Links I shared** in the Start menu; the Start
menu's search still finds it by that name and opens it here.

## Cinema

**Cinema** (in the dock, and in Files' sidebar) shows Continue watching, Recently
added and your folders with videos, and searches your videos by name. It reads Kib's file index
and where you stopped, so opening it doesn't wake sleeping drives; Recently added stays empty
until Kib has looked through your folders. A video you open, there or in Files,
plays in a window of its own, and several can be open at once. For a film without subtitles,
**Make captions with Kib** in the subtitles menu has Kib write them from the film's speech (when
the NAS has a speech model and you may use Kib). It runs in the background, shows in Tasks, and saves `name.<language>.srt` next to the film, or in your own data folder when the
film's folder is read-only.

## Tidying films and series

**Organize media** sorts downloaded films and series into the folder layout Plex, Jellyfin
and Emby expect. It shows what it will do first.

## Labels

Right-click a file or folder and choose **Label…** to give it one of six colours. You can say what
a colour means to you ("Taxes", "To sort"); the name shows wherever the colour does. A coloured
dot marks the file in every view, and the sidebar lists the colours in use: click one to see
everything that carries it and jump to its folder.

Labels are your own: they are kept with your account, not in the files, so nothing on disk
changes and other people do not see them. Renaming or moving a file or folder in Files keeps its
label, and so do the labelled things inside a folder you move. A copy starts without one, and so
does anything that lands on a name already taken (merged into a folder that was there, or kept
under a second name). A label goes into Trash with its file and comes back with it
when you restore it; once the bin has let the file go, the label is forgotten too.
