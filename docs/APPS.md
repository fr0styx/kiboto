# Apps

Apps are programs that run beside Kiboto on your NAS: a media server, a photo library, a
password manager. Each runs in its own container. Kiboto installs them, keeps them up to
date, backs them up and removes them, and it never leaves an app half changed.

Open **Apps** from the dock. The list shows one row per app, with its state in words and
an **Open** button when the app has a web page. **⋯** holds everything else. To see the
containers, ports and Compose files behind each app, switch on **Show Docker details**
(remembered per person).

## Getting apps

**Get apps** lists the catalog that ships with Kiboto. Search first, then **Install**.
Catalog apps install at the exact version this Kiboto release was tested with (the image is
pinned to its digest), so two installs of the same Kiboto get the same app. **Community
apps** (about 800, not reviewed by Kiboto) join the list only when you switch them on.

To run something that is not in the catalog, use **Add your own app** and paste a
Docker Compose file. Kiboto shows what it will create before anything starts. The name
must be lower-case letters, digits, `-` or `_`; the app's files live in
`appdata/<name>`. You can also paste a `docker run` command: Kiboto turns it into a Compose
file (it never runs the command) and names options that need a closer look.

If the installer cannot confirm startup, it says so even when installation completed.
After a catalog install, **Check app health** reads the installed container's current state.
An app can run without providing a health check. Open it and try a real task before sharing it.
If the check fails, open **Apps → Installed**, choose the app and read **Logs**.

When moving an app, keep a backup of its data. Importing Compose describes the app and where
to find its files. Transfer its data separately, check the folder paths in the preview, and
confirm that your files open on the new system before removing the old copy.

## Updates

- **Catalog apps** offer an update when a Kiboto release ships a newer version that was
  tested with it. A new upload by the app's maker alone is not an update.
- **Apps you added yourself** follow their own image tag.

Once a day Kiboto looks for new versions. Each app tells you once (the default), installs
it by itself, or is left alone, as you choose.

An update never leaves an app broken. Its folders are kept first (a snapshot when they are on
btrfs or ZFS, else an app backup). The old version stays until the new one has kept running for
15 seconds, and the new one must then hold up: healthy by its own health check, or running for a
minute without a restart when it has none. If it crashes, stops or
reports itself unhealthy, the old version and the folders come back, and Kiboto tells you, with
the last lines of the new version's log. After a good update the old version stays for 7 days
so the app can go back.

An app made of several parts (for example a web app and its database) is updated part by
part, in the order they start. If one part fails, the parts already updated go back to
their old versions as well, so the app never runs half updated. Each part's old container
stays (stopped) until every part runs on its new version.

## Changing an app's Compose file

With **Show Docker details** on, **Apply** a changed Compose file to an app. Kiboto
shows what will change, keeps the old file, and replaces only the parts whose settings
changed. A part counts as started when it keeps running for 5 seconds (or reports
healthy); a part that exits or keeps restarting sends the whole app back to how it was.

## Back up, restore, remove

- **Back up** makes one archive of the whole app: every part's settings, the Compose file
  Kiboto rebuilt from them (including each part's command), and the app's folders.
  Archives are kept in `appdata/.backups/<app>`.
- **Remove** takes a backup first and then removes every part, the last started first.
  If the backup fails, nothing is removed.
- **Restore** brings an app back from its backup: files first, then the app is started
  again with the same apply as above. What its folders held before is kept beside them, and a
  damaged backup changes nothing.

## What Kiboto will not do

- Change its own container from inside the app (update Kiboto from **Settings → System → Updates**).
- Remove a stopped app during clean-up unless you tick it; the clean-up names each app.
- Give an app new access to the host (devices, host network, privileged mode) when it
  applies a Compose file or changes an app, without asking you first.

## What takes the space

Apps → Docker cleanup lists **Space each app uses**: each app's data (what it wrote inside its
container, its Docker volumes and its own folders) and the size of the program, biggest first.

Docker's own numbers appear at once. An app's folders on the NAS are measured only when you
press **Measure the folders too**: a folder on a sleeping drive is left alone and the line says
so, shared media folders are not counted because they are not the app's data, and the measuring
stops after 20 seconds (a folder cut short is counted in part and says so).

## Apps that must know their address

A few apps build their links and check sign-ins against the address they are told: BookStack,
Linkwarden, Joplin Server, Planka, Docmost, wallabag, Mattermost, WeKan, Healthchecks, HedgeDoc,
Monica and Lychee.
Kiboto gives them the address in your browser at the moment you install them, so install them
from the address the household uses (the NAS's name, or the address you use away from home, not a one-off one). If
that address changes later, install the app again over its data ("Stop & replace"): its files
and database stay, and it learns the new address.

## Who can reach an app

**⋯ → Who can open it** sets who reaches each app: **Home only** (every app starts here),
**Your private network** (also your devices in Tailscale or NetBird), or a **Public link**, which
puts Kiboto's own sign-in in front of the app and is off until you choose and confirm it.

## Starter packs

At the top of **Get apps**, **Starter packs for your home** (**Replace Google photos**, **Home
cinema**, **Private drive**, **Protect every home PC**): **Set up all** makes the pack's folder
and installs its apps one after another into it.

## One sign-in for the family's apps

**Apps → For the family → Turn on family sign-in** runs Pocket ID for you, with an account for
everyone who has one in Kiboto. **Connect** makes **Immich**, **Nextcloud**, **Paperless**,
**Audiobookshelf** or **Jellyfin** a client of it and shows the issuer, client ID and secret to
paste into the app's sign-in settings. Passkeys need HTTPS first.
