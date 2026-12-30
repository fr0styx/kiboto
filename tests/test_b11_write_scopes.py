"""B11 (SEC-33): every API write needs a write scope. The exceptions are listed with their
reason: a person's own things, sign-in, links, and POSTs that only read. A new write that a
read-only scope can reach fails this test until it gets a write scope or a line here."""

from fastapi.routing import APIRoute

# no scope at all: the route acts on the signed-in person's own account, or is a sign-in step
OWN_OR_SIGN_IN = {
    "/api/v1/auth/login": "signing in",
    "/api/v1/snapshots/mine/{name}/restore": "a file back into their own private folder, checked in the route (E3)",
    "/api/v1/auth/logout": "signing out",
    "/api/v1/auth/lock": "locking their own session (the lock screen)",
    "/api/v1/auth/unlock": "unlocking their own session with their password",
    "/api/v1/auth/mfa/challenge": "signing in",
    "/api/v1/auth/passkey/login": "signing in",
    "/api/v1/auth/passkey/login/options": "signing in",
    "/api/v1/auth/passkeys": "their own passkeys",
    "/api/v1/auth/passkeys/options": "their own passkeys",
    "/api/v1/auth/passkeys/{pk_id}": "their own passkeys",
    "/api/v1/auth/mfa/setup": "their own two-factor",
    "/api/v1/auth/mfa/enable": "their own two-factor",
    "/api/v1/auth/mfa/disable": "their own two-factor (password and code)",
    "/api/v1/auth/me/smb-password": "their own shared folders password (current password)",
    "/api/v1/auth/me/avatar": "their own picture (guests refused in the route)",
    "/api/v1/auth/me/profile": "their own name and e-mail address (current password for the e-mail; guests refused)",
    "/api/v1/auth/sessions": "their own sessions",
    "/api/v1/auth/sessions/{session_id_hash}": "their own sessions",
    "/api/v1/auth/ticket": "a ticket for their own session",
    "/api/v1/confirmations": "a confirm token for their own request",
    "/api/v1/auth/me/preferences": "their own settings (Advanced)",
    "/api/v1/sso-provider/me/apps/{client_id}": "signs them out of an app they signed in to with Kiboto (sso-2)",
    "/api/v1/sso-provider/me/email/send": "a code to their own e-mail address (sso-2)",
    "/api/v1/sso-provider/me/email/confirm": "confirms their own e-mail address with that code (sso-2)",
    "/api/v1/contacts/export-selected": "exports the caller's own readable contacts as vCard; changes no data",
    "/api/v1/contacts/{book}/{name}/favorite": "their own favourite flag in SQLite (kids may star readable household contacts); changes no vCard",
    "/api/v1/papers/export.zip": "streams a ZIP archive of the caller's readable papers; changes no files",
    "/api/v1/users/{user_id}": "their own profile; others need users:write (checked in the route)",
    "/api/v1/users/{user_id}/password": "their own password; others need users:write (checked in the route)",
    "/api/v1/users/{user_id}/erase-data": "their own data; others need users:delete and a confirmation",
    "/api/v1/fs/shared/{token}": "a public link; the token (and password) is the credential",
    "/api/v1/docker/git-hook/{token}": "a Git webhook (off by default); the secret in the address is the credential, home network only (ADR 0011)",
    "/api/v1/shared/{token}": "a public link; the token (and password) is the credential",
    "/api/v1/fs/shared/{token}/upload": "a send-me-files link; the token (and password) is the credential",
    "/api/v1/shared/{token}/upload": "a send-me-files link; the token (and password) is the credential",
    "/api/v1/invite/{token}/accept": "an invite; the token is the credential",
    "/api/v1/fleet/peer/pair": "a paired Kiboto box pairing (RES-9); the one-time code is the credential",
    "/api/v1/network/host/keep": "keeping a trial of network settings from the new address; the trial's key is the credential",
    "/api/v1/fleet/peer/buddy": "a paired Kiboto box asking for space; its peer token is the credential",
    "/api/v1/fleet/peer/unpair": "a paired Kiboto box unpairing; its peer token is the credential",
    "/api/v1/fleet/peer/link": "a paired Kiboto box offering a sealed link (ADR 0028); its peer token is the credential",
    "/api/v1/fleet/peer/call": "a linked Kiboto box's sealed message (ADR 0028); the key the two boxes share is the credential",
    "/api/v1/boxes/pairing/answer": "another box of the household taking this box's invite (ADR 0030 M6); the invite's proof is the credential, home network and tailnet only",
    "/api/v1/ha/peer/pair": "the second NAS pairing (high availability); the one-time pairing key is the credential",
    "/api/v1/ha/peer/call": "the paired NAS's sealed message; the key the two boxes share is the credential",
    "/api/v1/remotes/oauth/mobile-exchange": "cloud sign-in on a phone; the state is the credential",
    "/api/v1/immich/me": "their own Immich link",
    "/api/v1/immich/phone": "their own phone backup",
    "/api/v1/jobs/history/clear": "their own finished jobs (admins: everyone's; checked in the route)",
    "/api/v1/jobs/{job_id}/cancel": "their own job (checked in the route)",
    "/api/v1/jobs/{job_id}/dismiss": "their own finished job (admins: anyone's; checked in the route)",
    "/api/v1/jobs/{job_id}/start-now": "the scopes of the job's own Run now (checked in the route)",
    "/api/v1/jobs/{job_id}/pause": "their own job, or the scopes of the job's own app (checked in the route)",
    "/api/v1/jobs/{job_id}/resume": "their own job, or the scopes of the job's own app (checked in the route)",
    "/api/v1/jobs/{job_id}/retry-skipped": "the scopes of the job's own run again (checked in the route)",
    "/api/v1/mcp": "MCP calls; each tool checks the caller's scopes",
    "/api/v1/notifications/notifications/me": "their own alert route",
    "/api/v1/notifications/notifications/me/test": "a test to their own phone and e-mail",
    "/api/v1/notifications/notifications/me/news/read": "marks their own bell lines read",
    "/api/v1/notifications/notifications/me/silenced/{group}": "silences an alert for themselves alone",
    "/api/v1/network/speedtest/upload": "the speed of their own link to the NAS (the bytes are thrown away)",
    "/api/v1/push/subscribe": "their own phone",
    "/api/v1/push/unsubscribe": "their own phone",
    "/api/v1/push/devices/{device_id}": "their own devices (a lost phone)",
    "/api/v1/push/check-in": "what waits for their own phone",
    "/api/v1/push/kids/{username}/devices/{device_id}": "a kid's phone an adult adds (adults only, checked in the route)",
    "/api/v1/network/headscale/devices/add": "a device of their own on the own private network (adults; a kid's by an administrator); another person's need system:config (checked in the route)",
    "/api/v1/network/headscale/devices/close": "closes their own Add a device window; another person's need system:config (checked in the route)",
    "/api/v1/network/headscale/devices/register": "a device of their own that signed in on a web page; another person's need system:config (checked in the route)",
    "/api/v1/network/headscale/devices/remove": "their own devices on the own private network; another person's need system:config (checked in the route)",
    "/api/v1/apps/{name}/restart": "an app they look after (ADR 0010), checked in the route",
    "/api/v1/apps/{name}/update": "an app they look after (ADR 0010), checked in the route",
    "/api/v1/notes/locked/{notebook_id}/open": "opens their own locked notebook for their own session with its passphrase; changes no note (later-notes)",
    "/api/v1/notes/locked/{notebook_id}/close": "locks their own notebook again for their own session; changes no note (later-notes)",
    "/api/v1/{unmatched_path:path}": "answers 404",
}

# a read scope is enough: the request reads, or changes only the person's own things
READ_LIKE = {
    "/api/v1/activity/unlock": "the reader's own password to read the household's activity (audit:read reads it)",
    "/api/v1/screen/seen": "someone looked at the warnings; the front screen lets go of one it held (frontcv-a)",
    "/api/v1/push/test": "a test message to their own devices",
    "/api/v1/apps/requests": "an adult's own request for an app; installs nothing, kids, guests and tokens refused in the route",
    "/api/v1/apps/install": "an adult installs a plain app of Kiboto's catalog only while an administrator lets adults "
    "install (app_self_install.may_install); kids, guests and tokens refused",
    "/api/v1/docker/updates/check": "looks up newer images; changes nothing",
    "/api/v1/cameras/live/{camera}/webrtc": "ephemeral WebRTC SDP signaling for an authorized camera; changes no server state",
    "/api/v1/cameras/snooze": "per-user alert snooze preference for the signed-in person's own camera notifications",
    "/api/v1/fs/checksum": "reads a file",
    "/api/v1/fs/duplicates/scan": "looks for identical files where they may read; keeps only their own result (D3)",
    "/api/v1/fs/folder-size": "reads a folder (asks before waking a drive)",
    "/api/v1/fs/folder-sizes": "reads folders' sizes (never wakes a drive)",
    "/api/v1/fs/download-zip": "a zip of what they may read, for a selection too long for an address",
    "/api/v1/fs/recent": "notes a file they opened in their own recent list (in memory)",
    "/api/v1/fs/live/watch": "follows a folder they may list for their own window (an inotify watch; no file changes)",
    "/api/v1/fs/live/unwatch": "stops following a folder for their own window",
    "/api/v1/fs/thumbs/prefetch": "makes previews of a folder it may read; changes no file",
    "/api/v1/fs/favorites": "their own favourites",
    "/api/v1/fs/labels": "their own coloured labels (kept with the account; no file changes)",
    "/api/v1/fs/labels/names": "the names they give their own label colours",
    "/api/v1/network/mesh-vpn/tailscale/ping": "a ping; changes nothing",
    "/api/v1/media/organize/preview": "a preview; changes nothing",
    "/api/v1/fs/hls": "converted playback of a video they may read; changes no file",
    "/api/v1/fs/hls/{session}": "ends their own playback session",
    "/api/v1/fs/subtitles/search": "asks OpenSubtitles about a video they may read, with their own key",
    "/api/v1/cloud/folders/open": "connects a cloud folder shared with them to read it; changes no file (ADR 0021)",
    "/api/v1/fs/subtitles/download": "keeps a subtitle for a video they may read in Kiboto's own cache; nothing is written next to the video",
    "/api/v1/videos/subtitles/search": "asks OpenSubtitles about a video they may read; nothing is written",
    "/api/v1/videos/subtitles/download": "keeps a subtitle for a video they may read in Kiboto's own cache; nothing is written next to the video",
    "/api/v1/media/progress": "where they stopped in a video (their own)",
    "/api/v1/videos/captions": "captions Kib makes for a video they may read: saved next to it only where they may write, else in their own data",
    "/api/v1/videos/offline": "a phone-sized copy of a video they may play, kept in their own folder in Kiboto's data, never in a media folder",
    "/api/v1/videos/marks": "their own watched marks, kept by path; no file is touched",
    "/api/v1/videos/tv/me": "turns Jellyfin on the TV on or off for themselves (adults, role checked); no file is touched",
    "/api/v1/videos/tv/me/password": "their own Jellyfin password, passed to Jellyfin and not kept; no file is touched",
    "/api/v1/videos/tv/kids/{username}": "an adult turns Jellyfin on the TV on or off for a kid (role checked); no file is touched",
    "/api/v1/videos/tv/me/quick": "signs a TV in to the person's own Jellyfin account with its Quick Connect code (wrong codes limited); no file is touched",
    "/api/v1/videos/tv/me/quick/codes": "gives the person's own Jellyfin account a password only Kiboto keeps, for TV codes; no file is touched",
    "/api/v1/music/phone/me": "turns Music on your phone on or off for themselves (adults, role checked); no file is touched",
    "/api/v1/music/phone/me/password": "their own Navidrome password, passed to Navidrome and not kept; no file is touched",
    "/api/v1/music/own/passwords": "their own music phone password for Kiboto's music server (guests and helpers refused); no file is touched",
    "/api/v1/music/own/passwords/{token_id}": "removes one of their own music phone passwords; no file is touched",
    "/api/v1/music/own/format": "their own format for converted songs (guests and helpers refused); no file is touched",
    "/api/v1/music/own/keys": "their own music key for Kiboto's music server (guests and helpers refused); no file is touched",
    "/api/v1/music/own/keys/{token_id}": "removes one of their own music keys; no file is touched",
    "/api/v1/music/own/home": "their own Music folder in their own music library, or not (guests and helpers refused); no file is touched",
    "/api/v1/music/own/playlists/{playlist_id}": "shares their own playlist with the household or stops (administrators may only stop another's share); no file is touched",
    "/api/v1/music/own/extras": "their own online extras for their players (kids, guests and helpers refused); no file is touched",
    "/api/v1/music/playlists": "creates their own SQLite music playlist (guests and helpers refused); no file is touched",
    "/api/v1/music/playlists/{playlist_id}": "updates or deletes their own SQLite music playlist (owner checked); no file is touched",
    "/api/v1/music/track/{track_id}/star": "stars or unstars a readable track in SQLite (guests and helpers refused); no file is touched",
    "/api/v1/music/track/{track_id}/scrobble": "records their own play count or now-playing state in SQLite; no file is touched",
    "/api/v1/music/track/{track_id}/cast": "sends a readable track to a Cast speaker or TV on the home network (casting is an admin's switch); no file is touched",
    "/api/v1/videos/intro": "the household's Skip intro mark for a video they may watch, kept in Kiboto's data; no file is touched",
    "/api/v1/videos/lists": "their own My list; family lists only for adults (role checked); no file is touched",
    "/api/v1/videos/lists/{list_id}": "renames or deletes a family list: adults only (role checked); no file is touched",
    "/api/v1/videos/lists/{list_id}/items": "videos they may open in My list or, for adults, a family list; no file is touched",
    "/api/v1/media/online": "their own switches and keys for TMDb and OpenSubtitles",
    "/api/v1/photos/settings/me": "their own Photos settings (look, memories, map, link defaults)",
    "/api/v1/photos/look-alikes/hide": "their own list of hidden Look-alikes sets; no photo is touched",
    "/api/v1/media/online/lookup": "looks a video they may read up on TMDb, with their own key",
    "/api/v1/ai/actions/{action_id}/confirm": "their own proposed action; the tool checks its own scope",
    "/api/v1/docker/apps/layout": "their own arrangement of the Apps page (folders, pinned, order)",
    "/api/v1/cast/link": "a short-lived link of a film they may open, for the browser's own cast picker (casting is an admin's switch)",
    "/api/v1/cast/sessions": "sends a film they may open to a TV on the home network (casting is an admin's switch)",
    "/api/v1/cast/sessions/{sid}": "stops their own cast",
    "/api/v1/cast/sessions/{sid}/control": "plays, pauses, seeks or sets the volume of their own cast",
    "/api/v1/cast/slideshows": "shows photos they may open on a TV on the home network (casting is an admin's switch)",
    "/api/v1/cast/slideshows/{sid}": "stops their own slideshow",
    "/api/v1/cast/slideshows/{sid}/control": "next, previous, pause or play on their own slideshow",
    "/api/v1/docs/export-csv": "formats spreadsheet rows into CSV text in memory; no file is touched",
    "/api/v1/docs/recent": "removes an entry from their own Docs recent list; changes no share file",
    "/api/v1/fs/editor/check": "stateless syntax validation and formatting in memory; changes no file",
}
# several boxes (ADR 0030, M3): a person acting on another box as their own linked account there
READ_LIKE.update(
    {
        "/api/v1/boxes/{box_id}/actions": "asks another box as the person's linked account there; the action's own scope is checked in the route and again on that box",
        "/api/v1/boxes/{box_id}/link": "links or unlinks the person's own account on another box (kids, guests and helpers refused)",
        "/api/v1/boxes/link-info": "only reads who asks to link with the signed-in person; changes nothing",
        "/api/v1/boxes/link-accept": "links the signed-in person's own account with their own password (kids, guests and helpers refused)",
        "/api/v1/boxes/managers/{box_id}/accounts/{uid}": "unlinks the person's own linked account; others need system:config (checked in the route)",
    }
)
# several boxes (ADR 0030, M4): Open Box B
OWN_OR_SIGN_IN.update(
    {
        "/api/v1/auth/box-pass": "signing in with a single-use pass another household box got for the person; the pass is the credential, home network and tailnet only",
        "/api/v1/auth/box-session/confirm": "the signed-in person's own password, for their own session opened from another box",
    }
)
READ_LIKE["/api/v1/boxes/{box_id}/open"] = (
    "opens the person's own linked account on another box (kids, guests and helpers refused); that box checks the link again"
)
# several boxes (ADR 0030, M5): waking a box and Update all boxes
READ_LIKE.update(
    {
        "/api/v1/boxes/{box_id}/wake": "sends a Wake-on-LAN packet to a household box; system:power here is checked in the route",
        "/api/v1/boxes/all/update": "asks the household's other boxes to update as the person's linked accounts; system:power or system:manage here is checked in the route and again on each box",
    }
)
for _p in (
    "favorites",
    "search",
    "ask",
    "folder/audit",
    "chat",
    "chat/stream",
    "conversations",
    "conversations/{conv_id}",
    "conversations/{conv_id}/messages",
):
    for _base in ("/api/v1/ai/", "/api/v1/media/"):
        READ_LIKE[_base + _p] = "their own search, chats and favourites (AI access is checked per role)"
READ_LIKE.pop("/api/v1/media/conversations/{conv_id}/messages")  # only under /ai/


def _scope_args(fn):
    """The scopes a require_scope(...) dependency asks for."""
    if "require_scope" not in getattr(fn, "__qualname__", "") or not fn.__closure__:
        return []
    found = []
    for cell in fn.__closure__:
        if isinstance(cell.cell_contents, tuple):
            found.extend(cell.cell_contents)
    return found


def _scopes(dependant, out):
    for d in dependant.dependencies:
        out.extend(_scope_args(d.call))
        _scopes(d, out)
    return out


def _routes(routes, prefix="", extra=()):
    for r in routes:
        if isinstance(r, APIRoute):
            yield prefix + r.path, r, list(extra)
        elif hasattr(r, "include_context") and hasattr(r, "original_router"):
            ctx = r.include_context
            more = [s for d in (ctx.dependencies or []) for s in _scope_args(d.dependency)]
            yield from _routes(r.original_router.routes, prefix + (ctx.prefix or ""), (*extra, *more))


def _writes():
    from app import app

    out: dict[str, list[str]] = {}
    for path, route, extra in _routes(app.routes):
        if path.startswith("/api/v1/") and "/_test/" not in path and route.methods - {"GET", "HEAD", "OPTIONS"}:
            out.setdefault(path, []).extend(_scopes(route.dependant, []) + extra)
    return out


def _read_only(scopes):
    return any(s.endswith((":read", ":view")) or s == "*:read" for s in scopes)


def test_every_write_needs_a_write_scope_or_has_a_reason():
    writes = _writes()
    assert len(writes) > 200  # the walk found the app's routes
    unscoped = sorted(p for p, s in writes.items() if not s and p not in OWN_OR_SIGN_IN)
    assert not unscoped, "writes with no scope:\n" + "\n".join(unscoped)
    weak = sorted(p for p, s in writes.items() if s and _read_only(s) and p not in READ_LIKE)
    assert not weak, "writes a read-only scope reaches (give them a write scope, or a reason):\n" + "\n".join(weak)


def test_the_lists_hold_no_stale_routes():
    writes = _writes()
    assert not [p for p in {**OWN_OR_SIGN_IN, **READ_LIKE} if p not in writes]
