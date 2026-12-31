# Privacy and data flow

Kiboto runs on your hardware. This page lists everything it sends off the NAS, and when.
If something here is wrong, please open an issue.

## Stays on the NAS

- The built-in HTTPS certificate and the certificate authority that makes it. Both are made on the
  NAS at the first start; nothing is asked of any outside service, and the authority's key never
  leaves the NAS. Only its certificate (no key) is offered for download, to trust on your devices.
- Your files, the search index (`rag_index.db`) and AI conversations. The index and the
  conversations are encrypted when the install has a data key (`KIBOTO_DATA_KEY`, see
  [Installation](INSTALLATION.md)); without one they are plain files on the NAS.
- Questions you ask Ask Kib and the answers, when the chat model runs on this NAS
  (Ollama or OpenVINO Model Server). Kiboto looks for AI runtimes by the names `ollama` and
  `ovms` on this machine or its Docker network, or uses the chat address set for Kib; it never
  tries your router or other machines by address. A machine on your network that answers to the
  name `ollama` or `ovms` would be used.
- Photos sent for captions and text reading. They go to the vision model on this NAS,
  at most 896 pixels on the long side (scanned PDF pages up to 1600), and nowhere else unless
  you set a server for photo search (below).
- People in photos (faces grouped by person in Photos). It is off until an administrator turns
  it on. Faces are read on this NAS from the small pictures in the search index, and the faces,
  the groups and the names given to people are stored in that index (encrypted with it when the
  install has a data key). Nothing about a face is sent anywhere. Kids' photos are left out unless
  an administrator allows them per kid; **Forget everything** deletes every face, group and name
  and turns it off. The face model is not in Kiboto's image: when an administrator turns People on
  and agrees, Kiboto downloads it once (see the table below) into `models/faces` in its data folder.
  Turning People off keeps it; Forget everything deletes it too when ticked.
- Shared albums in Photos, kept on the NAS (`photo_albums.json`: the album's name, who is invited
  and which photos are in it). A link for outsiders shows screen-size copies of the album's photos
  that the link's maker may open, without the photos' details (camera, place); it expires and is
  listed in Files under **Shared by me**.
- Hardware readings, logs and settings, and the file activity log (who changed which file,
  kept 90 days). Changes made over SMB and WebDAV are in it only for the shared folders an
  administrator turned that on for. What happens inside the private home folders is never in it.
- Contacts that phones and computers sync with Kiboto (CardDAV; off until an administrator turns
  on "Let phones sync contacts"): in `contacts.db` in Kiboto's data folder on the NAS, as each phone
  or computer sent them, photos included, and in the settings backup like the rest of that folder.
  A person's My contacts are read only by that person's own phones and computers, with that
  person's phone passwords; administrators can't read them. The Household address book is read by
  everyone at home who is not a guest and changed by the adults. A deleted contact is kept 30 days
  out of every device's view, then removed. **Download data** (My account → My data) includes a
  person's own contacts and the Household contacts they added; deleting an account deletes their
  own contacts. Phones reach them only over HTTPS, at home or through Tailscale.
- Where each person stopped in videos and songs (`media_progress.db`, for Continue watching), the
  seek previews and converted copies of videos, and subtitles read from videos: all in Kiboto's
  data folder on the NAS.
- The music server's one-time import from Navidrome: Kiboto copies the installed Navidrome app's
  database into its own data folder, reads the copy and deletes it; Navidrome is never changed or
  stopped. The last import's result (per person, how many playlists, stars, play counts and ratings
  came over, and up to 50 songs not found, without saying whose) is kept in `music_import.json` and
  shown to administrators only.
- Watch together: the names people type, the chat and who is watching are held in memory only
  while the session runs and are gone when it ends (or when Kiboto restarts); none of it is written
  to disk. The security log keeps each start, join (with the address and browser), refusal,
  removal, change of the outside switch, new link and end.
- The event log: alerts, finished and failed backups, power, app and hardware events, kept 90
  days. Everyone who may view the system reads it, so it holds no file names, no camera alerts
  and no sign-ins; when the malware scan moves a file to quarantine it names the threat, not
  the file. Which entries you have seen is saved with your account. **Download data** (My account
  → My data) includes the entries that name you, and erasing an account replaces its name in them
  with a pseudonym.

Kiboto has no personal analytics or tracking. The one project signal is the anonymous weekly
health report below: its basic level is on by default and turned off in one click (turning it off
forgets the random install id); its usage details are off until you turn them on.

## Leaves the NAS only when you use the feature

| Feature | Goes to | What is sent | When |
|---|---|---|---|
| Ask Kib web search | DuckDuckGo (duckduckgo.com, html.duckduckgo.com, api.duckduckgo.com), Wikipedia (en.wikipedia.org), and a page whose link you typed (found pages are not opened) | at most the first 200 characters of your question (or search words from it) | while **Web** is ticked in that chat; the tick is never remembered. A search that would carry words from an earlier answer from your files shows its exact text first and waits for you. The Kid and Guest roles never use the web. The answer lists the services used |
| Ask Kib weather | wttr.in | a place name you typed | same as above |
| Immich connection | the Immich server you connect | your search text and your Immich key | when you search with Immich connected |
| Second check of search results (reranker) | the address you set | your search text and excerpts of the matching files | on each search, if you set one |
| Speech to text | the speech server you set | what you dictate | when you dictate, if you set one. Captions for films never use a server outside this NAS: the sound of a film goes only to a speech server on this machine |
| Find photos by what is in them | the photo server you set | a small copy of every photo | when photos are read, if you set one |
| Model that reads your files, on another machine | the address you set for it | text from your files, and your searches | when files are read and searched, if you set one |
| Desktop weather widget | api.open-meteo.com and geocoding-api.open-meteo.com (from your browser) | city name, then its coordinates | while the widget is on the desktop |
| Calendar holidays | date.nager.at (from your browser) | year and country code | when the calendar shows public holidays |
| Calendar subscription links | the server of each link a person adds to Calendar | a request for the calendar; that server sees your home's internet address | when the link is added, then again every 6 hours while it is on |
| Calendar invitations by e-mail | your outgoing mail server, then the mailbox of each person invited from outside the household | the event's title, time, place and description, and the organizer's name and e-mail address; each message names only the organizer and that one person | each time an event with people invited by e-mail is saved, changed or called off |
| Papers: take in from e-mail | the mail server (IMAP) a person adds under Papers › From e-mail; never this NAS itself or a cloud metadata address | the mailbox's user name and app password, over TLS or STARTTLS only; the server sees your home's internet address. Kiboto reads the watched folder's unread mail, then marks it read or moves it to a folder named Kiboto; it never deletes mail | when a person adds or changes a mailbox or presses Check now, then every 5, 15, 30 or 60 minutes (15 unless they choose) while the mailbox is there. Off until a person adds one; kids and guests can't |
| Update check | api.github.com, ghcr.io | your IP address and the version request | once a day, unless you turn off "Check for updates every day" in Settings → System → Updates; and when you open that page |
| Leaked-password check | api.pwnedpasswords.com (Have I Been Pwned) | the first 5 of the 40 characters of a fingerprint (SHA-1) of the new password; never the password, and the answer is compared on the NAS | each time someone sets a password, only after an administrator turns on "Refuse passwords found in known data leaks" in Settings → Security (off by default) |
| Internet speed test | speed.cloudflare.com | test bytes; Cloudflare sees your home's internet address | each time you press "Test the internet line" in Settings → Network, only after an administrator turns it on in Settings → Security → Checks that use the internet (off by default) |
| Known-weakness list for apps | www.cisa.gov | nothing about your NAS; the site sees your home's internet address. The comparison with your apps happens on the NAS | once a day, only after an administrator turns on "Warn about apps with a weakness that is being attacked" in Settings → Security (off by default) |
| Known weaknesses in app images (Trivy) | Docker Hub (registry-1.docker.io) for Trivy's image (aquasec/trivy, at the version this Kiboto release recorded), once; then Trivy's weakness database from mirror.gcr.io (Google's public mirror), or from ghcr.io when that doesn't answer, and Trivy's Java database from the same places when that switch is on | nothing about your NAS or your apps: the database is downloaded whole, and your apps' images are read and compared on the NAS with no network; the registries see your home's internet address. Trivy's own version check and usage report are turned off | when an administrator turns on the scan under "Known weaknesses in app images" in Settings → Security (off by default; the Java database is a second switch, off), then once a day at the hour chosen, and when "Scan now" is pressed |
| Dynamic DNS | www.duckdns.org, or api.cloudflare.com and 1.1.1.1 | your IP address, the name you chose and its token | every 5 minutes, only after you turn on Dynamic DNS on the Away from home page |
| HTTPS certificate | acme-v02.api.letsencrypt.org (acme-staging-v02.api.letsencrypt.org when the test certificate is chosen), and your Dynamic DNS provider | the Dynamic DNS name and a temporary DNS record | when you press "Get a certificate" on Away from home, then about every 60 days to renew, only while HTTPS is on |
| Container image updates | the registries your containers come from (e.g. Docker Hub at index.docker.io, ghcr.io) | image names | when you check for or apply container updates |
| App catalog signature check | the registry the app's image comes from (e.g. ghcr.io), and Sigstore's public log (rekor.sigstore.dev) for an older-style signature | the image name and digest, and the log entry number to read; nothing about your NAS | only when an administrator presses "Check the signature" on an app in the catalog or before an install; never in the background |
| App catalog | github.com / raw.githubusercontent.com and the catalog sources you add (an administrator types their https:// address; its signature file `<address>.sigstore.json` is read beside it) | template requests | when you open or refresh the catalog, and when an administrator looks at or adds a source |
| App logos in the catalog | raw.githubusercontent.com (the dashboard-icons set) or cdn.jsdelivr.net, asked by Kiboto, never by your browser | the logo's address | once per logo; Kiboto keeps a copy, and logos from any other host aren't shown |
| Model search and install | huggingface.co, the Ollama registry | model names you search for or install | when you search for or install a model |
| Face model for People in photos | media.githubusercontent.com (YuNet and SFace from OpenCV Zoo) and files.pythonhosted.org (OpenCV and NumPy from PyPI) | the download requests for four fixed files; nothing about your photos or faces. The sites see your home's internet address | once, when an administrator turns on People in photos and agrees to the download (off by default); again only if the files are deleted or fail their check |
| VM installer images | the OS vendor download servers: releases.ubuntu.com, old-releases.ubuntu.com, cloud-images.ubuntu.com, cdimage.debian.org, cloud.debian.org, download.fedoraproject.org (and the Fedora mirror it sends you to), dl.fedoraproject.org, archives.fedoraproject.org, downloads.openwrt.org, fedorapeople.org (Windows drivers), dl-cdn.alpinelinux.org, download.sys.truenas.net, software-download.microsoft.com, github.com and its download host release-assets.githubusercontent.com (Home Assistant OS), cdimage.ubuntu.com (Kubuntu, Xubuntu), pub.linuxmint.io and mirror.csclub.uwaterloo.ca (Linux Mint), iso.pop-os.org, distro.ibiblio.org, ftp.halifax.rwth-aachen.de and mirror.clarkson.edu (Zorin OS), download.manjaro.org, mirror.alpix.eu and mirrors.gigenet.com (EndeavourOS), iso.cachyos.org and mirror.accum.se (CachyOS), iso.omarchy.org, releases.nixos.org, cdimage.kali.org and old.kali.org, download.opensuse.org (which sends you to a mirror) and downloadcontent.opensuse.org, geo.mirror.pkgbuild.com and archive.archlinux.org (Arch Linux), dl.rockylinux.org, repo.almalinux.org and vault.almalinux.org, download.freebsd.org and ftp-archive.freebsd.org, cdn.openbsd.org, pkg.opnsense.org (OPNsense), haiku-release.cdn.haiku-os.org and ftp.osuosl.org (Haiku) | the download request | when you download an ISO or a ready-made disk from the VM catalog |
| Light machines (LXC containers) | images.linuxcontainers.org (the Linux Containers project's image server), and keyserver.ubuntu.com for the image server's signing key | the download requests for the signed image list, the chosen image and its signed sums; for the key, its fixed fingerprint. Nothing about your NAS. The sites see your home's internet address | when an administrator opens "New light machine" (the list is kept an hour) and when one is made; the key once. Only after "Light machines" is turned on in Virtual Machines › Settings (off by default) |
| NVIDIA's own graphics driver (Kiboto OS) | Debian's package servers (deb.debian.org and security.debian.org) and NVIDIA's container toolkit repository (nvidia.github.io, signing key pinned by fingerprint) | the package and signing-key requests apt makes | when an administrator turns on "Use NVIDIA's own driver" (Settings → Hardware & power → Graphics), and with Debian's own updates while it is on |
| Install on a PC over the network (Kiboto OS) | Debian's servers: deb.debian.org (the network installer's signed release file, its list of files and four files: kernel, installer, signed shim and GRUB; the non-free-firmware section's package and file lists and four of its packages, Debian's firmware for wired network cards; and the dnsmasq-base and ipxe packages), and github.com (Kiboto's install script of this release, with its signed checksum list) | the download requests for those fixed files and packages; nothing about your NAS or the PCs | when an administrator turns on Install on a PC, when Debian's installer list changes and it is turned on again, and once per Kiboto release when a PC is first readied. The PCs you install fetch Debian's packages from deb.debian.org themselves while they install |
| Install on a PC: checking a catalog system's disc | The distribution's own server for its signed checksum list or the disc's signature: releases.ubuntu.com (Ubuntu), dl.fedoraproject.org, download.fedoraproject.org and the Fedora mirror it sends Kiboto to (Fedora), dl-cdn.alpinelinux.org (Alpine), geo.mirror.pkgbuild.com (Arch); and keyserver.ubuntu.com for that distribution's signing key, kept after its fingerprint matched | the download requests for those fixed small files; nothing about your NAS, the disc or the PCs | when an administrator presses Check the disc for a system in Install on a PC (the key only the first time). The disc itself is the one Disc images downloaded; a PC installing Debian or Alpine may fetch packages from the distribution's servers itself |
| VM cloud images and their ready-made roles | the OS vendor download servers: download.fedoraproject.org, dl.rockylinux.org, repo.almalinux.org and vault.almalinux.org, dl-cdn.alpinelinux.org, geo.mirror.pkgbuild.com (Arch Linux), download.opensuse.org and downloadcontent.opensuse.org; asked by the new machine itself at its first start, never by Kiboto: its system's own package servers, download.docker.com (Docker on Rocky Linux and AlmaLinux), raw.githubusercontent.com and github.com (k3s's install script and k3s) | the download requests; a k3s agent's join token goes only to the k3s server you named | when you download a cloud image from the VM catalog; the machine's own requests only when you chose a ready-made role for it |
| Notifications | the services you set up (ntfy.sh, Slack, Discord, email, Telegram), or an address on your own network such as Home Assistant or Gotify (never this NAS itself or a cloud metadata address) | the alert text | when an alert fires |
| Phone notifications (Web Push) | the push service of the phone's browser maker (Google, Mozilla, Apple or Microsoft) | the alert, encrypted for that phone: the push service sees only ciphertext and when it was sent | when an alert fires, to phones where you turned notifications on |
| Cloud remotes and backups | the providers you connect (S3, B2, OneDrive, Google Drive, …) | the files you choose to sync | as you configure |
| Locked cloud copy check | Backblaze (api.backblazeb2.com and the API address it returns), or the S3 service of the backup's bucket (Amazon at s3.<region>.amazonaws.com, Wasabi at s3.<region>.wasabisys.com, or the endpoint you set) | the cloud drive's key, to read the bucket's lock settings; nothing is written | when you press **Check the lock** on an off-site backup |
| Remote access | Tailscale (login.tailscale.com) | what Tailscale needs to connect your devices | if you turn it on |
| Friends' Kiboto (preview) | other Kiboto boxes linked with this one, over your tailnet only; never a public address | when pairing by an invite: this box's name, its box key and its tailnet address to the box that made the invite; then sealed messages that only the two boxes can read: this box's name and version, and, to boxes paired with a code as before, its storage sizes and backup results; the calendars a person or an administrator shares with a friend's box: with busy only, just the times of the events; with full details, their titles, places and notes too (never their people, files or reminders); and the events and the name of a person who adds or changes one in a calendar a friend's box shares; the albums an album's maker shares with a friend's box: small pictures and screen-size copies of its photos written again without places, camera details, dates or people's names (never the originals, file names or folders), and the photos a person adds to an album a friend's box shares, with their name | only after an administrator turns on Friends' Kiboto (off by default), and only to boxes linked with this one or whose invite you took |
| Family from anywhere | Tailscale's API (api.tailscale.com) | the Tailscale API key you paste, to make a share invite of this NAS, read whether it was accepted, read the key's expiry, or withdraw it | when you save the key, invite or withdraw someone, and while the card or an open invite page checks for acceptance (at most every 5 seconds) |
| Malware scan | ClamAV's signature mirrors (database.clamav.net, through Cloudflare) | nothing about your files: ClamAV only downloads its signatures; files are scanned on the NAS | when you turn on the malware scan, then a few times a day |
| Remote access | the Headscale server you name instead of Tailscale | the same, sent to your own server | if you choose Headscale |
| This NAS's own remote access server (Headscale) | ghcr.io for its image (juanfont/headscale, at the version this Kiboto release pinned), once; Let's Encrypt and your Dynamic DNS provider for its certificate, as for HTTPS; Tailscale's list of public relays (controlplane.tailscale.com/derpmap/default) | the Dynamic DNS name and a temporary DNS record for the certificate; Tailscale sees your home's internet address when the relay list is fetched, nothing else. Headscale's own update check and log upload are turned off. The setup's router checks read the home router's internet address over UPnP (on the home network only, never a port mapping) and, where Tailscale runs on this NAS, run Tailscale's own network check, which asks Tailscale's relays as Tailscale does; the phone test asks no outside service | only after an administrator turns the server on (off by default): the image once, the certificate then and every 60 days or so, the relay list every 3 hours; the router checks when an administrator presses Check |
| Remote access | NetBird (api.netbird.io, or the NetBird server you name), and Docker Hub for the netbirdio/netbird image | the setup key you paste and what NetBird needs to connect your devices | if you choose NetBird |
| Anonymous health report | kiboto.net (the Kiboto project's receiver, which keeps no IP addresses) | basic: app version and build channel, platform, edition, processor type, image variant, install age and drive-count ranges, a random id; usage details (off unless turned on): features, ranges for memory, cores, storage, apps and people, GPU maker, sharing protocols, catalog app ids, AI server kind, language ([details](HEALTH_SIGNAL.md)) | weekly, the first after a day of running; basic on by default; both switched under **Help improve Kiboto** |
| Diagnostics file's connection check | ghcr.io, github.com, api.github.com, registry-1.docker.io, kiboto.net | a name lookup and an opened connection to each, nothing else | only when you make a diagnostics file (Settings → System → About and name → Diagnostics for support) |
| Video player art and plots (TMDb) | api.themoviedb.org, image.tmdb.org | the title and year read from the video's file name (for an episode the show's name and the season and episode numbers) and your own TMDb key; never the path or the file. The site sees your home's internet address | when you open a video, only after you turn on TMDb in My account with your own key (off by default; not for kids and guests). Answers and pictures are kept on the NAS, so a film is asked about once |
| Watch together | the people you send a session's link to; with "Let people outside join", through Tailscale Funnel's relays on the share links' port (Tailscale carries the HTTPS connection to your NAS) | the film you play in that session (as it is, or converted by the NAS), its subtitles, the names people chose, the chat and who is watching; nothing else of the NAS. The link's token is in the address's #fragment, which browsers never send to the server or to other sites | only while a session you started from the player runs (24 hours at most); to people outside only while its "Let people outside join" switch is on (off by default, an administrator's choice, confirmed) |
| Casting to a TV or speaker | devices on your home network only: Chromecast and Google TV, DLNA/UPnP TVs and speakers, AirPlay receivers; never the internet | questions on the home network asking which of these devices are there (multicast DNS and SSDP); to the device you pick, the film's name and an address on this NAS that works only from the home network and only while that cast lasts, from which the device fetches the film; then play, pause, seek, volume and stop; to a newer Apple TV an administrator pairs, the pairing request and the four digits the TV showed, and Kiboto's name for the TV's list of paired devices (the pairing Kiboto gets back is kept encrypted on this NAS until **Forget this device**) | only after an administrator turns on "Find TVs and speakers on the home network" in Settings → Network (off by default): the network is asked when someone opens Cast in the player or presses **Look now**, never on a timer, and a film is sent only when someone picks a device |
| Video player subtitle search (OpenSubtitles) | api.opensubtitles.com and its download host (dl.opensubtitles.com) | the video's OpenSubtitles hash (made from its size and its first and last 64 KB), the words of its file name, the language you chose and your own OpenSubtitles key; your OpenSubtitles account name and password if you gave them; the chosen subtitle's id | when you search for or download subtitles, only after you turn on OpenSubtitles in My account with your own key (off by default; not for kids and guests) |
| Cinema online details (TMDb, the household key) | api.themoviedb.org, image.tmdb.org | the titles and years Kiboto reads from the names of the films' files and folders, and the show names of TV episodes, with the household's TMDb key; never a path, a file or anything about a person. The site sees your home's internet address | in the background, a few titles at a time, only after an administrator sets the household's TMDb key in Cinema → Settings → Online details and artwork (off until then; a switch stops it). Answers and small pictures are kept on the NAS, so a title is asked about once (again after two months, or a week for one TMDb didn't know) |
| Cinema TV show details (TVmaze) | api.tvmaze.com, static.tvmaze.com | the show names of TV episodes in Kib's index (and poster image paths on static.tvmaze.com when no TMDb key is set); no key | only when "TV show details from TVmaze" is turned on in Cinema → Settings → Online details and artwork (off by default; works with or without a TMDb key) |
| Cinema subtitle search with the household's account (OpenSubtitles) | api.opensubtitles.com and dl.opensubtitles.com | the same as the player's subtitle search, with the household's key and account instead of a person's; while the video's drive sleeps, the words of its file name instead of its hash | when someone searches from a film's page or the player and has no OpenSubtitles account of their own on, only after an administrator sets the household's account (off until then). Found subtitles are kept in Kiboto's data folder, never next to the video |
| Music online extras (your own players) | MusicBrainz (musicbrainz.org), the Cover Art Archive (coverartarchive.org, which hands its pictures over from archive.org) and LRCLIB (lrclib.net); no keys or accounts | only artist, album and song names, or the MusicBrainz id read from a song's own tags; never a path, a file, a song's length, your name or anything about the household. Kiboto names itself and its project page as the User-Agent. Nothing is asked about songs that are only in someone's own private Music folder. The services see your home's internet address | when one of your players opens an artist, an album with no cover of its own or a song's lyrics, only after you turn on Online extras in Settings › Apps › Music (off by default; never for kids, guests and helpers). MusicBrainz is asked at most once a second. Answers and covers are kept on the NAS (`cache/music-extras`, shared by everyone, since they say nothing about who asked), so each is asked about once, and they are deleted when the music server is turned off |

Your browser also loads Kiboto itself from the NAS; the desktop does not load fonts,
scripts or images from outside services (app logos come through Kiboto, see above). Links
you click, such as a photo's place on OpenStreetMap, open in a new tab.

`tests/test_sec38_privacy.py` lists every outside address in the code and fails when one is
missing from this page.

## Checks that use the internet

Three checks ask a service outside your home. Each is off until an administrator turns it on in
Settings → Security → Checks that use the internet, each line there says what is sent, and
turning one on or off is written to the security log.

- **Refuse passwords found in known data leaks**: the first 5 of the 40 characters of a
  fingerprint of a new password go to Have I Been Pwned; the password never leaves the NAS, and
  if the service cannot be reached the password is accepted.
- **Test the internet line**: test data to and from Cloudflare's speed test, only when someone
  presses the button on the Network page.
- **Warn about apps with a weakness that is being attacked**: once a day Kiboto downloads the
  public list from CISA and compares it with your apps on the NAS. Nothing about the NAS is sent.
  An app flagged for the first time is announced once, through your alerts.

## Your controls

- The **Web** tick in the chat, off until you tick it, for that chat only.
- **Help improve Kiboto** (Settings, under General), on by default; it shows the exact report
  that is sent, and turning it off immediately stops reports and forgets the random id.
- The folders you tick decide what Kib reads. **Stop reading and forget this folder** deletes what
  Kib learned from a folder and takes it off the list; Kib's regular passes skip it until you tick it again.
- **Delete chats not used for** sets conversation retention.
- The security check (Settings → Security) warns if Kib's model servers can be reached from
  your network without a password.
