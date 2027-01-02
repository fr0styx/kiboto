# Kiboto REST API Reference

All routes are mounted at `/api` (with the versioned alias `/api/v1`). The daemon exposes a comprehensive RESTful interface, Server-Sent Events (SSE) live streaming, and interactive WebSocket endpoints for hardware orchestration, storage topology, multi-user identity, Docker stacks, and remote cloud storage.

---

## Versions, errors and deprecation

- **Use `/api/v1/…`.** It is the documented API (`/openapi.json`, `/docs` when enabled) for API tokens, Home Assistant and MCP clients. The same routes are also served under the bare `/api/…` for the web UI; that prefix is not documented. Requests with an API token to the bare `/api/…` get `Deprecation: true`, `Sunset: Wed, 30 Jun 2027` and a `Link` to the `/api/v1` route; after that date token clients must use `/api/v1`.
- **Errors** always have the shape `{"error": "<slug>", "detail": "<message>", "code": <status>}`; validation errors add `errors: [{field, message}]`. Branch on `error`, show `detail`.
- **500 errors** never carry internal error text. They add a `reference`; the full error is in the server log under that reference (include it when reporting a problem). A few failures that are meant for you, such as why a VM didn't start, keep their message and have their own `error` slug (e.g. `vm_start_failed`).

## Authentication & Authorization

Every operation that is not marked `public` needs one of these (they are the `bearerAuth` and
`cookieAuth` security schemes in `/openapi.json`):

1. **`Authorization: Bearer <token>`** — an API token (`zat_…`, made under Settings › API tokens,
   limited to the scopes you give it) or the session token that `POST /api/v1/auth/login` returns.
2. **The `kiboto_session` cookie** — the HttpOnly cookie the web UI gets at sign-in. Requests
   with the cookie that change something must come from the same site (otherwise 403
   `csrf_blocked`).

Long-lived tokens are never read from a URL, because URLs end up in logs and browser history. For
a live stream (SSE) or WebSocket a browser opens by URL, get a single-use, 60-second ticket from `POST
/api/v1/auth/ticket` and pass it as `?ticket=zst_…`.

Each operation lists the scopes it needs under **Access** below (and as `x-required-scopes` in
`/openapi.json`); having any one of them is enough. A token with too few scopes gets 403.

---

## Endpoint Catalog

Generated from `/openapi.json`, so it lists every documented operation with the access it really
needs. The same document, at `/openapi.json` (and `/docs` when enabled), has each operation's
request and response schemas.

<!-- BEGIN generated endpoints: python scripts/api_reference.py --update -->

1910 operations. **Access** is what the session or token needs: `public` needs nothing, `signed in` any valid session or token, otherwise one of the listed scopes. ⏱ marks operations that can answer 429.

### AI

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/ai/paperwork` | signed in | The bills, receipts, contracts and statements Kib found in the files this person may read, with dates, totals and totals per month; empty… |

### AI Conversation History

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `DELETE` | `/api/v1/ai/conversations` | any of `shares:read`, `storage:read`, `system:read` | Deletes all conversations belonging to the authenticated user |
| `GET` | `/api/v1/ai/conversations` | any of `shares:read`, `storage:read`, `system:read` | Lists conversations for the authenticated user |
| `POST` | `/api/v1/ai/conversations` | any of `shares:read`, `storage:read`, `system:read` | Creates a new conversation thread |
| `DELETE` | `/api/v1/ai/conversations/{conv_id}` | any of `shares:read`, `storage:read`, `system:read` | Deletes a conversation thread and its message stream permanently |
| `GET` | `/api/v1/ai/conversations/{conv_id}` | any of `shares:read`, `storage:read`, `system:read` | Retrieves full conversation with ordered message stream |
| `PATCH` | `/api/v1/ai/conversations/{conv_id}` | any of `shares:read`, `storage:read`, `system:read` | Updates editable metadata on a conversation thread (title, pin, archive, an answer's mark) |
| `POST` | `/api/v1/ai/conversations/{conv_id}/messages` | any of `shares:read`, `storage:read`, `system:read` | Appends an explicit message turn to a conversation thread |
| `DELETE` | `/api/v1/media/conversations` | any of `shares:read`, `storage:read`, `system:read` | Deletes all conversations belonging to the authenticated user |
| `GET` | `/api/v1/media/conversations` | any of `shares:read`, `storage:read`, `system:read` | Lists conversations for the authenticated user |
| `POST` | `/api/v1/media/conversations` | any of `shares:read`, `storage:read`, `system:read` | Creates a new conversation thread |
| `DELETE` | `/api/v1/media/conversations/{conv_id}` | any of `shares:read`, `storage:read`, `system:read` | Deletes a conversation thread and its message stream permanently |
| `GET` | `/api/v1/media/conversations/{conv_id}` | any of `shares:read`, `storage:read`, `system:read` | Retrieves full conversation with ordered message stream |
| `PATCH` | `/api/v1/media/conversations/{conv_id}` | any of `shares:read`, `storage:read`, `system:read` | Updates editable metadata on a conversation thread (title, pin, archive, an answer's mark) |

### AI for apps

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/ai/apps` | `ai:manage` | The apps that can be set up, and the keys made for them (masked) |
| `POST` | `/api/v1/ai/apps/keys` | `ai:manage` | A key for one app, and that app's settings filled in |
| `DELETE` | `/api/v1/ai/apps/keys/{token_id}` | `ai:manage` | Delete App Key |
| `POST` | `/api/v1/ai/openai/chat/completions` | `ai:apps` ⏱ | Openai Chat |
| `POST` | `/api/v1/ai/openai/embeddings` | `ai:apps` ⏱ | Openai Embeddings |
| `GET` | `/api/v1/ai/openai/models` | `ai:apps` | Openai Models |

### AI pack

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/ai/pack` | `ai:manage` | The box, the recommended preset, and the pack's state (absent, warming, ready, stopped) |
| `POST` | `/api/v1/ai/pack/install` | `ai:manage` | Pack Install |
| `POST` | `/api/v1/ai/pack/use` | `ai:manage` | Chat through the pack; the answer says how to move the embeddings |

### ARGB Lighting

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/led` | any of `hardware:read`, `system:view` | Get Led |
| `POST` | `/api/v1/led` | `hardware:rgb` | Post Led |

### Activity

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/activity` | any of `audit:read`, `activity:files` | Everything Kiboto recorded, newest first: changes, sign-ins and security events, file activity and the event log, filtered and paged on t… |
| `PUT` | `/api/v1/activity/alerts` | `system:config` | Which kinds of activity send an alert through the notification channels |
| `GET` | `/api/v1/activity/export` | any of `audit:read`, `activity:files` | Exactly what the filters leave, as CSV or JSON, up to audit_export.MAX_ROWS of the newest; when more match, the file and the X-Kiboto-Tru… |
| `GET` | `/api/v1/activity/groups` | any of `audit:read`, `activity:files` | How many entries each person or address has under the same filters (by person only for a Storage admin, who reads no addresses) |
| `GET` | `/api/v1/activity/mine` | signed in | The signed-in person's own sign-ins, devices and changes; never anyone else's, whatever is asked: the account comes from the session, not… |
| `GET` | `/api/v1/activity/mine/attention` | signed in | What in the person's own record needs a look: sign-ins from a new device (14 days) and repeated wrong passwords (7 days) |
| `GET` | `/api/v1/activity/mine/export` | signed in | Download mine: the signed-in person's own entries under the same filters as their list, never anyone else's (the account comes from the s… |
| `GET` | `/api/v1/activity/mine/summary` | signed in | The person's own "This week" counts (kids see these above their list) |
| `GET` | `/api/v1/activity/options` | any of `audit:read`, `activity:files` | The household's keep times and whether system events show under Everything, with the roles that read the household's activity |
| `PUT` | `/api/v1/activity/options` | `system:config` | Saves the keep times (chosen from the lists), the System events switch and Ask for my password first |
| `GET` | `/api/v1/activity/settings` | `system:config` | Syslog forwarding and activity alerts, with how sending is going, and the household's keep times |
| `GET` | `/api/v1/activity/summary` | any of `audit:read`, `activity:files` | Counts for the household's "This week" card (the last 7 days unless `since` is given): entries by kind, failed sign-ins and sign-ins from… |
| `PUT` | `/api/v1/activity/syslog` | `system:config` | Saves where the copy of the activity goes |
| `POST` | `/api/v1/activity/syslog/test` | `system:config` | Sends one test entry with the settings given (saved or not) and says how it went |
| `POST` | `/api/v1/activity/unlock` | any of `audit:read`, `activity:files` ⏱ | The reader's own password, for the household list while "Ask for my password first" is on: it shows in this browser session for activity_… |

### Authentication

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/auth/passkey/login` | public ⏱ | Signs in with the signed challenge (counts as both steps: the device checked who you are) |
| `POST` | `/api/v1/auth/passkey/login/options` | public ⏱ | A challenge to sign in with a passkey: any passkey on this address, or, with the token the password step gave, one of that person's own |
| `GET` | `/api/v1/auth/passkeys` | signed in | Your passkeys, and the name passkeys made on this address belong to |
| `POST` | `/api/v1/auth/passkeys` | signed in | Saves the passkey the browser made |
| `POST` | `/api/v1/auth/passkeys/options` | signed in ⏱ | What the browser needs to make a passkey for you on this address, after your password (and code) |
| `DELETE` | `/api/v1/auth/passkeys/{pk_id}` | signed in ⏱ | Removes one of your passkeys, after your password (and code) |
| `PATCH` | `/api/v1/auth/passkeys/{pk_id}` | signed in | Passkey Rename |
| `DELETE` | `/api/v1/users/{user_id}/passkeys` | `users:write` | Removes every passkey of a person who lost their devices (an administrator, for an account whose role they could give) |

### Authentication & Security

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/auth/audit` | `audit:read` | Get Security Audit Logs |
| `GET` | `/api/v1/auth/audit/export` | `audit:read` | The security log as a CSV file, to keep a record outside the NAS |
| `GET` | `/api/v1/auth/avatar-presets` | signed in | The ready-made pictures, in the order the picker shows them |
| `GET` | `/api/v1/auth/avatar-presets/{preset_id}` | signed in | One ready-made picture (SVG) |
| `GET` | `/api/v1/auth/avatar/{user_id}` | signed in | A person's picture for anyone signed in (404: none, the page shows the initial) |
| `GET` | `/api/v1/auth/first-run` | public | Whether the first sign-in is still waiting, and where its password is found: so the sign-in page can say it |
| `POST` | `/api/v1/auth/lock` | signed in | Locks the calling session: everything but the lock screen's own requests is refused until it is unlocked |
| `POST` | `/api/v1/auth/login` | public ⏱ | Login |
| `POST` | `/api/v1/auth/logout` | signed in | Logout |
| `GET` | `/api/v1/auth/me` | signed in | Get Current User Profile |
| `DELETE` | `/api/v1/auth/me/avatar` | signed in | Back to the coloured initial |
| `POST` | `/api/v1/auth/me/avatar` | signed in | The signed-in person's picture: an upload, one of their own photos, or a ready-made picture |
| `PUT` | `/api/v1/auth/me/preferences` | signed in | The signed-in person's own settings (B11, UX-23); only the keys sent change |
| `PUT` | `/api/v1/auth/me/profile` | signed in ⏱ | The signed-in person's own display name and e-mail address (the e-mail with their current password) |
| `POST` | `/api/v1/auth/me/smb-password` | signed in ⏱ | A password for the network shares only, shown once (B11, SEC-28): with two-factor sign-in on, the account password no longer opens SMB, w… |
| `GET` | `/api/v1/auth/me/ways-in` | signed in | What else signs in as this person besides the password, for "This wasn't me": their passkeys, their access tokens, and whether the shared… |
| `POST` | `/api/v1/auth/mfa/challenge` | public ⏱ | Mfa Challenge |
| `POST` | `/api/v1/auth/mfa/disable` | signed in ⏱ | Disable Mfa |
| `POST` | `/api/v1/auth/mfa/enable` | signed in ⏱ | Enable Mfa |
| `POST` | `/api/v1/auth/mfa/setup` | signed in | Setup Mfa |
| `GET` | `/api/v1/auth/mfa/status` | signed in | Get Mfa Status |
| `POST` | `/api/v1/auth/private-folder-pass` | any of `superadmin`, `storage:admin`, `shares:manage` ⏱ | An administrator opens another person's private folder with their own password (FM-25a): it stays open for that person's folder in this b… |
| `DELETE` | `/api/v1/auth/sessions` | signed in | Revoke All Other Sessions |
| `GET` | `/api/v1/auth/sessions` | signed in | Get My Active Sessions |
| `DELETE` | `/api/v1/auth/sessions/{session_id_hash}` | signed in | Revoke Specific Session |
| `POST` | `/api/v1/auth/ticket` | signed in | Generate a single-use, 60-second ticket for SSE or WebSocket connections |
| `POST` | `/api/v1/auth/unlock` | signed in ⏱ | Unlocks the calling session with the person's password and, if the account has one, second step |
| `GET` | `/api/v1/auth/users-list` | public | User tiles for the login screen, only when the admin turned them on (SEC-19) |
| `POST` | `/api/v1/confirmations` | signed in | Issues a single-use token for one destructive action (see backend/confirmations.py) |
| `GET` | `/api/v1/family-filter` | `users:read` | The AdGuard Home connection (never its password), each filtered account's devices and blocked services, the family accounts that can be f… |
| `POST` | `/api/v1/family-filter/check` | `users:write` | Whether AdGuard Home answers with the saved user and password, and its version |
| `PUT` | `/api/v1/family-filter/connection` | `users:write` | Put Family Filter Connection |
| `GET` | `/api/v1/family-filter/devices` | `users:write` | The devices AdGuard Home has seen, to pick a child's from (NUX-12) |
| `PUT` | `/api/v1/family-filter/people/{username}` | `users:write` | Filters this account's devices in AdGuard Home; no devices stops filtering them |
| `GET` | `/api/v1/groups` | `users:read` | Groups of people (E6), with their members |
| `DELETE` | `/api/v1/groups/{name}` | `users:write` | Removes a group; the shared folders it had a level on no longer list it |
| `PUT` | `/api/v1/groups/{name}` | `users:write` | Makes or changes a group: its members, by sign-in name |
| `GET` | `/api/v1/roles` | `users:read` | Kiboto's own roles, then the household's custom ones (id, name, description, scopes) |
| `GET` | `/api/v1/security` | any of `system:view`, `users:read`, `system:config` | Get Security |
| `POST` | `/api/v1/security` | any of `users:manage`, `system:config` ⏱ | Post Security |
| `GET` | `/api/v1/security/advisor` | `system:config` | Runs automated zero-wake security checks across identity, passwords, and sessions |
| `GET` | `/api/v1/users` | `users:read` | Get Users List |
| `POST` | `/api/v1/users` | `users:write` | Create New User |
| `POST` | `/api/v1/users/admin/disable` | any of `users:manage`, `users:write` | 1-click action to disable the default admin account |
| `DELETE` | `/api/v1/users/{user_id}` | `users:delete` | Deletes the account; their files are kept in a renamed folder, given to someone or deleted (Users decision 7) |
| `GET` | `/api/v1/users/{user_id}` | signed in | Get User Detail |
| `PUT` | `/api/v1/users/{user_id}` | signed in | Update User Endpoint |
| `DELETE` | `/api/v1/users/{user_id}/avatar` | `users:write` | An administrator takes a kid's picture away (Users & roles); the kid sees their initial again |
| `POST` | `/api/v1/users/{user_id}/lost-device` | `users:write` ⏱ | A lost phone or tablet (Users decision 8): sign the person out everywhere and, if asked, turn off their two-step code |
| `POST` | `/api/v1/users/{user_id}/password` | signed in ⏱ | Change User Password |
| `GET` | `/api/v1/users/{user_id}/sessions` | `users:write` | Where someone is signed in (Users decision 8): a short id per session, never its hash |

### Backup

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/backup/app-restore/{app}` | `containers:manage` | Restores the app from one backup as a job: a new stopped copy, or in its place (today's folders kept) |
| `GET` | `/api/v1/backup/app-restore/{app}/check` | `containers:manage` | What restoring one backup takes before anything is written: its size, the room needed and free, the copy's name; refused when the backup… |
| `GET` | `/api/v1/backup/app-restore/{app}/sources` | `containers:manage` | Every backup that holds this app (its archives, the off-site versions of its folder), newest first |
| `GET` | `/api/v1/backup/apps` | any of `backup:read`, `backup:manage`, `containers:read` | Lists saved app data & configuration archives, optionally filtered by app name |
| `DELETE` | `/api/v1/backup/apps/{backup_id}` | any of `containers:manage`, `backup:write`, `backup:manage` | Deletes an application backup archive from disk and registry |
| `GET` | `/api/v1/backup/apps/{backup_id}/download` | any of `backup:read`, `backup:manage` | Downloads an application backup archive (.tar.gz) |
| `POST` | `/api/v1/backup/apps/{backup_id}/restore` | any of `containers:manage`, `backup:write`, `backup:manage` | Restores application configuration and appdata from a backup archive |
| `GET` | `/api/v1/backup/computers` | `system:config` | Lists the computers the UrBackup app backs up, with their last backups and state |
| `POST` | `/api/v1/backup/computers/connect` | `system:config` | Makes Kiboto's own read-only account in UrBackup (and UrBackup's first administrator while it has none) |
| `PUT` | `/api/v1/backup/computers/settings` | `system:config` | Sets the days without a backup after which a computer is late |
| `GET` | `/api/v1/backup/history` | any of `backup:read`, `backup:manage`, `system:config` | Retrieves recent execution history for backup pipelines |
| `GET` | `/api/v1/backup/schedule` | any of `backup:read`, `backup:manage`, `system:config` | Lists all scheduled backup jobs |
| `POST` | `/api/v1/backup/schedule` | any of `backup:write`, `backup:manage`, `system:config` | Creates or updates a scheduled backup job |
| `DELETE` | `/api/v1/backup/schedule/{job_id}` | any of `backup:write`, `backup:manage`, `system:config` | Deletes a scheduled backup job |
| `POST` | `/api/v1/backup/schedule/{job_id}/migrate` | any of `backup:write`, `backup:manage`, `system:config` | Moves a copy job to an off-site (restic) backup: versioned and encrypted (REL-9) |
| `POST` | `/api/v1/backup/schedule/{job_id}/run` | any of `backup:write`, `backup:manage`, `system:config` | Starts a backup job in the background |
| `GET` | `/api/v1/backup/snapshots` | any of `backup:read`, `backup:manage`, `system:config`, `storage:read` | Lists filesystem snapshots for a storage pool |
| `POST` | `/api/v1/backup/snapshots` | any of `backup:write`, `backup:manage`, `system:config`, `storage:admin` | Creates an atomic filesystem snapshot on the storage platform |
| `DELETE` | `/api/v1/backup/snapshots/{pool_id}/{snapshot_name}` | any of `backup:write`, `backup:manage`, `system:config`, `storage:admin` | Deletes an atomic filesystem snapshot |
| `POST` | `/api/v1/docker/containers/{container_id}/backup` | any of `containers:manage`, `backup:write`, `backup:manage` | Takes an on-demand backup of an installed container app's data and synthesized compose config |
| `POST` | `/api/v1/system/backup` | `*` | The settings backup, always encrypted with the given passphrase (AES-256-GCM, scrypt) |
| `GET` | `/api/v1/system/client-preferences` | signed in | Returns persistent client UI preferences (themes, widgets, window layouts) from DATA_DIR |
| `POST` | `/api/v1/system/client-preferences` | `system:config` | Persists client UI preferences into DATA_DIR so they are preserved in backups and cross-device sync |
| `POST` | `/api/v1/system/restore` | `*` | Restores configuration from a zip archive |
| `POST` | `/api/v1/system/restore/apply` | `*` | Restarts Kiboto so the waiting settings backup is applied, where Docker starts it again by itself; otherwise says that someone has to res… |
| `DELETE` | `/api/v1/system/restore/staged` | `*` | Discards the waiting settings backup: the settings stay as they are, and the root service forgets that an administrator allowed it to rep… |
| `GET` | `/api/v1/system/restore/staged` | `*` | Whether an uploaded settings backup is waiting for the next restart |

### Boxes

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/auth/box-pass` | public ⏱ | Signs in with a pass another box of the household got for the person's linked account here (ADR 0030, Open Box B): the same answer and co… |
| `POST` | `/api/v1/auth/box-session/confirm` | signed in | A session opened from another box: the person's own password here, once, opens this box's sensitive pages for the rest of the session (40… |
| `GET` | `/api/v1/boxes` | `system:view` | The Boxes window: whether Manage several boxes is on here, this box's own card, and each linked box of the household's own as last seen (… |
| `GET` | `/api/v1/boxes/all/update` | `system:view` | Update all boxes: the last run (running, each box's step and why one stopped it) and the boxes a run would take now for this person (`rea… |
| `POST` | `/api/v1/boxes/all/update` | `system:view` | Updates Kiboto on every box this one may manage that waits for an update, one at a time: the next only after the one before is back on it… |
| `POST` | `/api/v1/boxes/link-accept` | `system:view` | Lets that person on that box act here as the signed-in person (with this box's own rights, checked at every action) |
| `POST` | `/api/v1/boxes/link-info` | `system:view` | Who asks to act as the signed-in person here: that box's name and fingerprint, the person's name there and this account's |
| `GET` | `/api/v1/boxes/managers` | `system:config` | Manage several boxes: whether it is on, this box's fingerprint, and each linked box of the household with what it may do here (watch, man… |
| `POST` | `/api/v1/boxes/managers/{box_id}` | `system:config` | What that household box may do here |
| `DELETE` | `/api/v1/boxes/managers/{box_id}/accounts/{uid}` | `system:view` | Unlinks a person of that box from their account here: an administrator (system:config) any, a person their own |
| `GET` | `/api/v1/boxes/pairing` | `system:config` | Pairing another box of the household: whether Manage several boxes is on, this box's fingerprint, the open invites (id, expiry, home or t… |
| `POST` | `/api/v1/boxes/pairing/answer` | public ⏱ | Another box of the household takes this box's invite (no sign-in: the invite's proof is the credential) |
| `DELETE` | `/api/v1/boxes/pairing/boxes/{peer}` | `system:config` | Unpairs a box paired here as a box of the household; it is told when it can be reached ("told") |
| `POST` | `/api/v1/boxes/pairing/invites` | `system:config` | An invite for another box of the household (a SuperAdmin's own password: 409 until it comes): its text, to copy or show as a QR code; it… |
| `DELETE` | `/api/v1/boxes/pairing/invites/{invite_id}` | `system:config` | Withdraws an open household invite |
| `POST` | `/api/v1/boxes/pairing/join` | `system:config` | Takes another box's household invite (a SuperAdmin's own password: 409 until it comes): asks that box, and answers its name, fingerprint… |
| `POST` | `/api/v1/boxes/pairing/waiting/{peer}` | `system:config` | A SuperAdmin compared the check numbers on both screens: they match (paired once both boxes said so; the other box may neither watch nor… |
| `POST` | `/api/v1/boxes/switch` | `system:config` | Turns Manage several boxes on (with the administrator's own password: 409 until it comes) or off (at once: every watch and manage call is… |
| `GET` | `/api/v1/boxes/{box_id}` | `system:view` | One box, asked again when its answer is older than 30 seconds (read-only: nothing changes there) |
| `POST` | `/api/v1/boxes/{box_id}/actions` | `system:view` | Asks that box to do one action (start, stop, restart or update an app; check for app updates; start, shut down, restart or turn off a mac… |
| `GET` | `/api/v1/boxes/{box_id}/jobs/{job_id}` | `system:view` | How an action asked of that box went: {state (running, done, failed), error, text, result} |
| `DELETE` | `/api/v1/boxes/{box_id}/link` | `system:view` | Unlinks the person's own account on that box (forgotten here even when that box does not answer) |
| `POST` | `/api/v1/boxes/{box_id}/link` | `system:view` | Starts linking the person's own account to their account on that box: {url} of that box's own page with a single-use request in the fragm… |
| `POST` | `/api/v1/boxes/{box_id}/open` | `system:view` | Open that box: {url} of that box's own page with a single-use pass (a minute) in the fragment, which signs the person in there as their l… |
| `POST` | `/api/v1/boxes/{box_id}/wake` | `system:view` ⏱ | Wakes that box with Wake-on-LAN: a UDP broadcast on the home network both boxes share, to the address that box gave while it was on |

### Calendar & Notes

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/calendar/calendars` | any of `system:config`, `shares:user_write` | Makes another calendar of the person's own (Work, say): only they see it |
| `DELETE` | `/api/v1/calendar/calendars/{cal_id}` | any of `system:config`, `shares:user_write` | Deletes one of the person's own calendars (not My calendar); its events go to Recently deleted |
| `PATCH` | `/api/v1/calendar/calendars/{cal_id}` | any of `system:config`, `shares:user_write` | Renames or recolours one of the person's own calendars |
| `POST` | `/api/v1/calendar/day-notes` | any of `system:config`, `shares:user_write` | Adds a note to a day of one of the person's calendars |
| `DELETE` | `/api/v1/calendar/day-notes/{note_id}` | any of `system:config`, `shares:user_write` | Deletes a day note (kept 30 days in Recently deleted) |
| `PATCH` | `/api/v1/calendar/day-notes/{note_id}` | any of `system:config`, `shares:user_write` | Changes a day note's text |
| `GET` | `/api/v1/calendar/deleted` | signed in | What was deleted from the person's calendars in the last 30 days, newest first |
| `POST` | `/api/v1/calendar/deleted/{item_id}/restore` | any of `system:config`, `shares:user_write` | Puts a deleted event, task or note back |
| `GET` | `/api/v1/calendar/events` | signed in | The desktop widget's list: every date of the caller's events, tasks with a due day and day notes (their own calendars and the shared ones… |
| `POST` | `/api/v1/calendar/events` | any of `system:config`, `shares:user_write` | Adds an event to one of the person's calendars (My calendar when none is named) |
| `DELETE` | `/api/v1/calendar/events/{event_id}` | any of `system:config`, `shares:user_write` | Deletes this date, this and later ones, or the whole event (kept 30 days in Recently deleted; an event of a friend's calendar, on the fri… |
| `GET` | `/api/v1/calendar/events/{event_id}` | signed in | One event for the editor: its fields, its repeat as the editor shows it, reminders, people, and its files: with their folders and whether… |
| `PATCH` | `/api/v1/calendar/events/{event_id}` | any of `system:config`, `shares:user_write` | Changes an event |
| `POST` | `/api/v1/calendar/events/{event_id}/answer` | any of `system:config`, `shares:user_write` | An invited person's answer: going, maybe or can't come |
| `GET` | `/api/v1/calendar/export` | signed in | Exports events and tasks as an RFC 5545 .ics file: by default the caller's personal calendars, or `calendar_id="all"` for all readable ca… |
| `GET` | `/api/v1/calendar/feeds` | signed in | Lists the caller's external calendar feeds and their sync status |
| `POST` | `/api/v1/calendar/feeds` | any of `system:config`, `shares:user_write` | Adds a new calendar provider feed (e.g |
| `DELETE` | `/api/v1/calendar/feeds/{feed_id}` | any of `system:config`, `shares:user_write` | Removes one of the caller's calendar feeds and cleans up its cached events |
| `PATCH` | `/api/v1/calendar/feeds/{feed_id}` | any of `system:config`, `shares:user_write` | Renames, recolours, or toggles one of the caller's subscribed calendar feeds in place |
| `GET` | `/api/v1/calendar/files/{file_id}` | any of `shares:read`, `storage:read`, `system:view` | Opens a file attached to an event the person sees: their own rights to it are checked now, on the server (403 calendar_file_no_access: th… |
| `GET` | `/api/v1/calendar/friends` | signed in | Whether Friends' Kiboto is on, the friends' boxes, the calendars the person may share and how they are shared; for administrators also th… |
| `PATCH` | `/api/v1/calendar/friends/incoming/{cal_id}` | `system:config` | Who here sees a friend's calendar (some people or everyone at home; kids look only, guests never), whether they may change it (the lower… |
| `POST` | `/api/v1/calendar/friends/shares` | any of `system:config`, `shares:user_write` | Shares a calendar with a friend's box: full details or busy only (busy only is read only), to read or to read and change |
| `DELETE` | `/api/v1/calendar/friends/shares/{share_id}` | any of `system:config`, `shares:user_write` | Stops sharing a calendar; the friend's box drops its copy |
| `PATCH` | `/api/v1/calendar/friends/shares/{share_id}` | any of `system:config`, `shares:user_write` | Changes how a calendar is shared; the friend's box takes it at its next look |
| `POST` | `/api/v1/calendar/friends/sync` | `system:config` | Reads the friends' calendars again now (otherwise every 15 minutes, and soon after they change) |
| `GET` | `/api/v1/calendar/household` | `system:config` | The shared calendars with their people, for administrators (no events), and the people |
| `POST` | `/api/v1/calendar/import` | any of `system:config`, `shares:user_write` | Imports events and tasks from an RFC 5545 `.ics` document into a changeable calendar |
| `POST` | `/api/v1/calendar/import-file` | any of `system:config`, `shares:user_write` | Imports an existing readable `.ics` file from the NAS into a changeable calendar |
| `POST` | `/api/v1/calendar/office-copy` | `system:config` | Copies the office suite's family calendar into Kiboto's Family calendar once (administrators; ADR 0026 step 5) |
| `GET` | `/api/v1/calendar/overview` | signed in | What the window draws for the days start..end (at most 62): the person's calendars (their own, the shared ones they are in), every date o… |
| `GET` | `/api/v1/calendar/people` | signed in | The people at home one may invite or add to a shared calendar: names and adult or kid; and whether the person may invite by e-mail (mail) |
| `GET` | `/api/v1/calendar/phones` | signed in | Whether phones may sync, the user name a phone signs in with, the address, and the person's own phone passwords (names, when and from whi… |
| `POST` | `/api/v1/calendar/phones` | any of `system:config`, `shares:user_write` | A phone password for one phone: it opens the person's calendars and tasks, and their contacts while phones sync them, at /dav/ and nothin… |
| `PATCH` | `/api/v1/calendar/phones/contacts` | `system:config` | Turns "Let phones sync contacts" on or off for the household (CardDAV: each person's My contacts and the shared Household address book) |
| `PATCH` | `/api/v1/calendar/phones/household` | `system:config` | Turns "Let phones sync calendars" on or off for the household |
| `GET` | `/api/v1/calendar/phones/profile` | signed in | The iPhone set-up file (.mobileconfig): a CalDAV account, and a CardDAV one while phones sync contacts, at this server's address as the b… |
| `DELETE` | `/api/v1/calendar/phones/{token_id}` | any of `system:config`, `shares:user_write` | Removes one of the person's phone passwords: that phone stops syncing at its next try |
| `GET` | `/api/v1/calendar/prefs` | signed in | The person's own Calendar settings |
| `PATCH` | `/api/v1/calendar/prefs` | any of `system:config`, `shares:user_write` | Changes the person's own settings: week start, day start, holidays, week numbers, the reminder new events get, Also notify me from Kiboto… |
| `GET` | `/api/v1/calendar/search` | signed in | Events and tasks of the person's calendars whose title, place or notes hold the words; a repeating event once, at its next date |
| `POST` | `/api/v1/calendar/shared` | `system:config` | Makes a shared calendar with its own people (decision 2); they can all change it, kids look |
| `DELETE` | `/api/v1/calendar/shared/{cal_id}` | `system:config` | Deletes a shared calendar (not Family); its people find its events in Recently deleted for 30 days, and one put back lands in their own M… |
| `PATCH` | `/api/v1/calendar/shared/{cal_id}` | `system:config` | Renames, recolours or changes the people of a shared calendar |
| `POST` | `/api/v1/calendar/sync` | any of `system:config`, `shares:user_write` | Syncs the caller's enabled calendar feeds and updates their cached events |
| `POST` | `/api/v1/calendar/tasks` | any of `system:config`, `shares:user_write` | Adds a task (a due day or none) to one of the person's calendars |
| `DELETE` | `/api/v1/calendar/tasks/{task_id}` | any of `system:config`, `shares:user_write` | Deletes a task (kept 30 days in Recently deleted) |
| `PATCH` | `/api/v1/calendar/tasks/{task_id}` | any of `system:config`, `shares:user_write` | Changes a task, or ticks it done (or not) |

### Cameras

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/cameras` | any of `shares:read`, `storage:read`, `system:view` | Whether Frigate is installed and running, and its cameras |
| `GET` | `/api/v1/cameras/events` | any of `shares:read`, `storage:read`, `system:view` | What Frigate saw lately (or on a selected UTC day YYYY-MM-DD), newest first |
| `GET` | `/api/v1/cameras/events/{event_id}/clip.mp4` | any of `shares:read`, `storage:read`, `system:view` | Stream an event's MP4 clip (with byte-range support), verified against per-camera access rules |
| `GET` | `/api/v1/cameras/events/{event_id}/snapshot.jpg` | any of `shares:read`, `storage:read`, `system:view` | An event's HD snapshot, verified against per-camera access rules |
| `GET` | `/api/v1/cameras/events/{event_id}/thumbnail` | any of `shares:read`, `storage:read`, `system:view` | An event's immutable small picture, cached privately for 24h with ETag / 304 support |
| `GET` | `/api/v1/cameras/live/{camera}` | any of `shares:read`, `storage:read`, `system:view` | The camera's newest picture, for the live view (the window asks again every few seconds) |
| `POST` | `/api/v1/cameras/live/{camera}/webrtc` | any of `shares:read`, `storage:read`, `system:view` | RBAC-checked WebRTC SDP offer/answer exchange proxied to Frigate's internal go2rtc |
| `GET` | `/api/v1/cameras/snooze` | any of `shares:read`, `storage:read`, `system:view` | Active per-camera alert snoozes for the signed-in person |
| `PUT` | `/api/v1/cameras/snooze` | any of `shares:read`, `storage:read`, `system:view` | Snooze or resume camera alerts for one authorized camera for the signed-in person |
| `GET` | `/api/v1/cameras/viewers` | `system:config` | Who sees each camera: the household's accounts and the cameras each was picked for (administrators see all) |
| `PUT` | `/api/v1/cameras/viewers` | `system:config` | Picks, camera by camera, who sees it besides the administrators (nobody by default) |

### Casting

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/cast/devices` | any of `shares:read`, `storage:read`, `system:view` | {enabled, devices: [{id, name, kind, model, video, volume, password, paired, pairable}], looked_at}: the TVs and speakers on the home net… |
| `POST` | `/api/v1/cast/link` | any of `shares:read`, `storage:read`, `system:view` | A short-lived address of a film the person may open, for the browser's own picker (picker: airplay in Safari, remote for Remote Playback)… |
| `GET` | `/api/v1/cast/paired` | `system:config` | {available, paired: [{id, name, model, paired_at}]}: the Apple TVs paired with Kiboto (never their credentials), and whether pairing can… |
| `DELETE` | `/api/v1/cast/paired/{device_id}` | `system:config` | Forget this device: removes an Apple TV's pairing |
| `POST` | `/api/v1/cast/pairing` | `system:config` | Asks an Apple TV on the list to show a PIN: {pairing, name, expires_in} |
| `DELETE` | `/api/v1/cast/pairing/{pairing}` | `system:config` | Cancels a pairing still waiting for its PIN |
| `POST` | `/api/v1/cast/pairing/{pairing}` | `system:config` | The four digits the TV shows: {paired, id, name} |
| `GET` | `/api/v1/cast/sessions` | any of `shares:read`, `storage:read`, `system:view` | {sessions}: the casts this person started (an administrator: every one), as last seen, so a player opened again on the same film shows it… |
| `POST` | `/api/v1/cast/sessions` | any of `shares:read`, `storage:read`, `system:view` | Sends a film or song the person may open to a device, from `start` seconds |
| `DELETE` | `/api/v1/cast/sessions/{sid}` | any of `shares:read`, `storage:read`, `system:view` | Stops the film on the device and ends its address; says where it was, to carry on here |
| `GET` | `/api/v1/cast/sessions/{sid}` | any of `shares:read`, `storage:read`, `system:view` | Where the film is on the device: state (playing, paused, buffering, stopped, ended, lost), position and duration in seconds of the film,… |
| `POST` | `/api/v1/cast/sessions/{sid}/control` | any of `shares:read`, `storage:read`, `system:view` | play, pause, seek (value: seconds into the film), volume (value 0 to 1), mute (true/false) |
| `GET` | `/api/v1/cast/settings` | `system:view` | Whether Kiboto looks for TVs and speakers, and how (itself, or a helper on the host's network) |
| `PUT` | `/api/v1/cast/settings` | `system:config` | Turns casting on or off |
| `GET` | `/api/v1/cast/slideshows` | any of `shares:read`, `storage:read`, `system:view` | {slideshows}: the slideshows this person started (an administrator: every one), so Photos opened again shows their controls |
| `POST` | `/api/v1/cast/slideshows` | any of `shares:read`, `storage:read`, `system:view` | Shows photos on a TV, one every `interval` seconds (5, 10, 20, 30 or 60), in order or shuffled: only those of `paths` that are photos the… |
| `DELETE` | `/api/v1/cast/slideshows/{sid}` | any of `shares:read`, `storage:read`, `system:view` | Stops the slideshow; the TV goes back to what it showed before |
| `GET` | `/api/v1/cast/slideshows/{sid}` | any of `shares:read`, `storage:read`, `system:view` | state (starting, showing, paused, ended, lost), the photo's place (position of total), the interval, how many photos were skipped, the de… |
| `POST` | `/api/v1/cast/slideshows/{sid}/control` | any of `shares:read`, `storage:read`, `system:view` | next, previous, pause, play, interval (value: seconds) |

### Chassis Visualizer & Layout

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/chassis/bay_map` | any of `storage:admin`, `system:config` | Saves user-customized chassis profile, total bays, and drag-and-drop bay slot assignments |
| `GET` | `/api/v1/chassis/bridges` | any of `hardware:read`, `storage:read`, `system:view` | Returns detected hardware platform bridges (Zettlab, Aoostar, Ugreen, CWWK) |
| `GET` | `/api/v1/chassis/config` | any of `hardware:read`, `storage:read`, `system:view` | Returns dynamic chassis layout configuration, detected bays, populated disks, and motherboard M.2 NVMe slots; each drive carries Drive He… |

### Cloud folders

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/cloud/discover` | any of `storage:admin`, `shares:manage` | Discover |
| `GET` | `/api/v1/cloud/folders` | any of `shares:read`, `storage:read`, `storage:admin` | List Folders |
| `POST` | `/api/v1/cloud/folders/open` | any of `shares:read`, `storage:read`, `storage:admin` | Open Folder |
| `GET` | `/api/v1/cloud/folders/{name}/access` | any of `storage:admin`, `shares:manage` | Get Access |
| `PUT` | `/api/v1/cloud/folders/{name}/access` | any of `storage:admin`, `shares:manage` | Put Access |
| `GET` | `/api/v1/cloud/kids` | any of `storage:admin`, `shares:manage` | Get Kids |
| `PUT` | `/api/v1/cloud/kids` | any of `storage:admin`, `shares:manage` | Put Kids |
| `POST` | `/api/v1/cloud/mine` | any of `shares:user_write`, `storage:admin`, `shares:manage` | Connect Mine |
| `POST` | `/api/v1/cloud/mine/oauth/exchange` | any of `shares:user_write`, `storage:admin`, `shares:manage` | Oauth Exchange |
| `POST` | `/api/v1/cloud/mine/oauth/start` | any of `shares:user_write`, `storage:admin`, `shares:manage` ⏱ | A sign-in of this person's own: it ends only their own earlier one, and waits (409) while someone else's is running (rclone's sign-in has… |
| `GET` | `/api/v1/cloud/mine/oauth/status/{session_id}` | any of `shares:user_write`, `storage:admin`, `shares:manage` | Oauth Status |
| `DELETE` | `/api/v1/cloud/mine/oauth/{session_id}` | any of `shares:user_write`, `storage:admin`, `shares:manage` | Ends a sign-in of this person's own that they gave up on (the dialog was closed) |
| `DELETE` | `/api/v1/cloud/mine/{name}` | any of `shares:user_write`, `storage:admin`, `shares:manage` | Remove Mine |
| `POST` | `/api/v1/cloud/servers` | any of `storage:admin`, `shares:manage` | Add Server |
| `GET` | `/api/v1/cloud/servers/exports` | any of `storage:admin`, `shares:manage` | Server Exports |
| `DELETE` | `/api/v1/cloud/servers/{name}` | any of `storage:admin`, `shares:manage` | Remove Server |

### Contacts

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/contacts/bulk` | any of `system:config`, `shares:user_write` | Runs a bulk action (delete, add_group, remove_group, copy_to_book, move_to_book) across selected contacts |
| `POST` | `/api/v1/contacts/export-selected` | signed in | Exports full raw vCards for the selected contacts in caller-authorized address books |
| `POST` | `/api/v1/contacts/groups/delete` | any of `system:config`, `shares:user_write` | Removes a group from contacts across editable address books, losslessly updating CATEGORIES |
| `POST` | `/api/v1/contacts/groups/rename` | any of `system:config`, `shares:user_write` | Renames a group across editable address books, losslessly updating CATEGORIES |
| `GET` | `/api/v1/contacts/overview` | signed in | Returns address books, filtered contacts, groups, upcoming birthdays, and CardDAV sync status |
| `GET` | `/api/v1/contacts/photo-people` | signed in | The people in Photos' People this person may open photos of ("Use a photo from Photos"): none while people grouping is off, none they or… |
| `GET` | `/api/v1/contacts/photo-people/{person_id}` | signed in | One person's faces to pick a contact photo from: {file_id, box}, in photos this person may open |
| `POST` | `/api/v1/contacts/photo-people/{person_id}/photo` | any of `system:config`, `shares:user_write` | A square contact photo cut around the person's face in one photo (from the small picture Kib's index keeps: no drive is woken), as a data… |
| `POST` | `/api/v1/contacts/{book}` | any of `system:config`, `shares:user_write` | Creates a new contact in My Contacts (`contacts`) or shared `household` book |
| `DELETE` | `/api/v1/contacts/{book}/deleted` | any of `system:config`, `shares:user_write` | Permanently empties Recently Deleted for `book` |
| `GET` | `/api/v1/contacts/{book}/deleted` | signed in | Lists 30-day Recently Deleted contacts for an editable address book |
| `DELETE` | `/api/v1/contacts/{book}/deleted/{deleted_id}` | any of `system:config`, `shares:user_write` | Permanently deletes one contact from Recently Deleted |
| `POST` | `/api/v1/contacts/{book}/deleted/{deleted_id}/restore` | any of `system:config`, `shares:user_write` | Restores a contact from Recently Deleted back into the active address book |
| `GET` | `/api/v1/contacts/{book}/duplicates` | signed in | Returns likely duplicate contact clusters in `book` for safe review and merging |
| `GET` | `/api/v1/contacts/{book}/export.csv` | signed in | Exports all contacts in `book` as a UTF-8 `.csv` file with formula-injection protection |
| `GET` | `/api/v1/contacts/{book}/export.vcf` | signed in | Exports all contacts in `book` as a standard `.vcf` vCard file |
| `POST` | `/api/v1/contacts/{book}/import` | any of `system:config`, `shares:user_write` | Imports one or more vCards from `.vcf` text into `book` |
| `POST` | `/api/v1/contacts/{book}/import-csv` | any of `system:config`, `shares:user_write` | Imports contacts from Google Contacts, Outlook, or Generic `.csv` text into `book` |
| `POST` | `/api/v1/contacts/{book}/import-file` | any of `system:config`, `shares:user_write` | Imports contacts from an existing readable `.vcf` or `.csv` file on the NAS |
| `POST` | `/api/v1/contacts/{book}/merge` | any of `system:config`, `shares:user_write` | Merges `secondary_name` into `primary_name` and moves secondary to Recently Deleted |
| `DELETE` | `/api/v1/contacts/{book}/{name}` | any of `system:config`, `shares:user_write` | Soft-deletes a contact into 30-day Recently Deleted |
| `PUT` | `/api/v1/contacts/{book}/{name}` | any of `system:config`, `shares:user_write` | Updates an existing contact while preserving unknown phone/CardDAV vCard properties |
| `PUT` | `/api/v1/contacts/{book}/{name}/favorite` | signed in | Toggles a per-user favorite star on any readable contact (including read-only Household for kids) |
| `GET` | `/api/v1/contacts/{book}/{name}/photo` | signed in | Serves a contact's embedded photo as resized binary WebP (96 or 256 px) with ETag/304 caching |

### DLNA media server

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/dlna` | `system:config` | Says whether the server is on, which folders it shows and how it stands |
| `PUT` | `/api/v1/dlna` | `system:config` | Turns the server on or off and sets the folders it shows |

### Docker App Catalog

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/docker/catalog` | any of `containers:read`, `containers:manage` | Every catalog app, each with `trust` (where it comes from, what it may do) and `wires` (the apps it needs or works with); both from what… |
| `GET` | `/api/v1/docker/catalog/bundles` | `docker:read` | Curated 1-click consumer outcome bundles with live install & family sign-in readiness |
| `POST` | `/api/v1/docker/catalog/bundles/{bundle_id}/prepare` | `containers:manage` | Prepare a multi-app starter pack: create the recommended folder and return the full app queue |
| `GET` | `/api/v1/docker/catalog/defaults` | any of `containers:read`, `containers:manage` | What the install dialog starts with on this host: where a new app keeps its data (NUX-12; the pool an administrator picked for new apps,… |
| `GET` | `/api/v1/docker/catalog/logo` | any of `containers:read`, `containers:manage` | An app's logo, fetched once by Kiboto so the browser doesn't ask a third party (SEC-38) |
| `GET` | `/api/v1/docker/catalog/office-suite/family` | any of `users:read`, `containers:read` | The family calendar and address book (NFEAT-7): whether the office suite is installed and the address phones use, with this server's name… |
| `POST` | `/api/v1/docker/catalog/office-suite/family` | `containers:manage` | Adds Calendar and Contacts to an office suite installed before they were part of it |
| `GET` | `/api/v1/docker/catalog/office-suite/family/profile` | any of `users:read`, `containers:read` | The family calendar and contacts as a profile an iPhone or iPad installs (NFEAT-7), for the office suite's encrypted address only |
| `POST` | `/api/v1/docker/catalog/sideload` | `containers:manage` | Sideloads an application from a URL (e.g |
| `DELETE` | `/api/v1/docker/catalog/sideload/{app_id}` | `containers:manage` | Takes an app added from a link out of the catalog; an installed copy keeps running (E7) |
| `GET` | `/api/v1/docker/catalog/sources` | any of `containers:read`, `containers:manage` | Get Docker Catalog Sources |
| `POST` | `/api/v1/docker/catalog/sources` | `system:config` | Adds another app catalog by its HTTPS address (administrators), read and checked again |
| `POST` | `/api/v1/docker/catalog/sources/preview` | `system:config` | What the catalog at an HTTPS address is, before it is added (administrators): its title, how many apps it lists and a few names, and whet… |
| `DELETE` | `/api/v1/docker/catalog/sources/{source_id}` | `system:config` | Delete Docker Catalog Source |
| `POST` | `/api/v1/docker/catalog/sources/{source_id}/sync` | `containers:manage` | Post Docker Catalog Source Sync |
| `POST` | `/api/v1/docker/catalog/sources/{source_id}/toggle` | `containers:manage` | Post Docker Catalog Source Toggle |
| `POST` | `/api/v1/docker/catalog/{app_id}/compose` | `containers:manage` | Post Docker Catalog Compose |
| `POST` | `/api/v1/docker/catalog/{app_id}/deploy` | `containers:manage` | Post Docker Catalog Deploy |
| `GET` | `/api/v1/docker/catalog/{app_id}/resolve` | any of `containers:read`, `containers:manage` | Get Docker Catalog Resolve |
| `GET` | `/api/v1/docker/catalog/{app_id}/share-folders` | any of `containers:read`, `containers:manage` | The app's folders that can live on a share (FEAT-06), and the shares to choose from |
| `GET` | `/api/v1/docker/check_container_name` | any of `containers:read`, `containers:manage` | Get Check Container Name |

### Docker Containers & Stacks

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/app-widgets` | signed in | The widgets the signed-in person may add to the desktop (each with its frame's address, good for some hours), and for administrators ever… |
| `PUT` | `/api/v1/app-widgets/allowed/{name}` | `system:config` | Allows an app's widgets on the household's desktops, or takes them away (off for every app until allowed) |
| `POST` | `/api/v1/apps/install` | `system:view` | An adult installs an app of Kiboto's catalog themself, while the household lets adults install (App Center → Settings → Who may install) |
| `GET` | `/api/v1/apps/mine` | signed in | The apps shared with the signed-in person (every app for an administrator): name, state, the address to open, their level ("open", "look_… |
| `GET` | `/api/v1/apps/requests` | `containers:manage` | Requests for apps that wait for an answer, oldest first |
| `POST` | `/api/v1/apps/requests` | `system:view` | Asks for an app: the household's App managers and administrators are told and approve or decline it |
| `GET` | `/api/v1/apps/requests/catalog` | `system:view` | The catalog's apps to ask for: name, a line about each and its category, and whether an adult may install it themself while adults instal… |
| `GET` | `/api/v1/apps/requests/mine` | `system:view` | The signed-in adult's own requests (open ones, and answered ones of the last days), and whether they ask at all (someone who installs app… |
| `POST` | `/api/v1/apps/requests/{request_id}/approve` | `containers:manage` | Approves a request and tells the person who asked |
| `POST` | `/api/v1/apps/requests/{request_id}/decline` | `containers:manage` | Declines a request and tells the person who asked |
| `GET` | `/api/v1/apps/{name}/logo` | signed in | The logo of an app in the person's list (the "logo" address /apps/mine gives) |
| `GET` | `/api/v1/apps/{name}/logs` | signed in | The last log lines of an app the person looks after |
| `POST` | `/api/v1/apps/{name}/restart` | signed in | Restarts an app the person looks after (all its containers) |
| `POST` | `/api/v1/apps/{name}/update` | signed in | Starts the safe update of an app the person looks after: {"status": "started" \| "up_to_date" \| "already_updating", "job_id"} |
| `GET` | `/api/v1/apps/{name}/update/{job_id}` | signed in | How that update goes: the job's line for this app |
| `GET` | `/api/v1/docker/app-center/access` | `system:config` | Every app's reach, who may open it and who looks after it, in one answer (read from what each app's own access setting saved); apps not l… |
| `GET` | `/api/v1/docker/app-center/backup-stop` | any of `containers:read`, `containers:manage` | The apps there are and those stopped while they are backed up (off for every app until set) |
| `PUT` | `/api/v1/docker/app-center/backup-stop/{name}` | `containers:manage` | Whether an app is stopped before its data is backed up and started after (as on the Backup page) |
| `PUT` | `/api/v1/docker/app-center/new-place` | `containers:manage` | Apps installed from now on keep their data on the pool picked (empty: Kiboto's own place) |
| `PUT` | `/api/v1/docker/app-center/offered` | `containers:manage` | The shared folders an install offers new apps, each read only or read and write |
| `GET` | `/api/v1/docker/app-center/places` | `containers:manage` | What an administrator picks from: the pools new apps may keep their data on (as the storage lists them), Kiboto's own place, the folder p… |
| `PUT` | `/api/v1/docker/app-center/registries` | `containers:manage` | Saves a sign-in to an image registry, used when Kiboto looks for and fetches new versions |
| `DELETE` | `/api/v1/docker/app-center/registries/{registry}` | `containers:manage` | Forgets the sign-in to a registry |
| `GET` | `/api/v1/docker/app-center/settings` | any of `containers:read`, `containers:manage` | The household's App Center settings: the default for new versions, the hour of the daily look, the days an update can be undone, where ap… |
| `PUT` | `/api/v1/docker/app-center/settings` | `containers:manage` | Changes the fields sent; the others stay as they are |
| `GET` | `/api/v1/docker/app-center/space` | any of `containers:read`, `containers:manage` | What Free up space could give back now, from Docker's own records of its images and build cache (no folder is read); nothing is asked whi… |
| `GET` | `/api/v1/docker/apps/layout` | any of `containers:read`, `containers:manage` | How this person arranges the Apps page: {folders: [{name, apps}], pinned, order} |
| `PUT` | `/api/v1/docker/apps/layout` | any of `containers:read`, `containers:manage` | Put Apps Layout |
| `GET` | `/api/v1/docker/apps/space` | any of `containers:read`, `containers:manage` | How much space each app uses: Docker's own numbers, and with `folders` the app's folders on the NAS, measured now (never on a sleeping dr… |
| `GET` | `/api/v1/docker/apps/way-back` | any of `containers:read`, `containers:manage` | The apps whose last update can be undone, and until when (E3); keep_days says how long a kept copy no way back remembers stays (the daily… |
| `POST` | `/api/v1/docker/apps/{app_name}/go-back` | `containers:manage` | Puts an app back on the version it ran before its last update; it is then set to tell about new versions instead of installing them (E3) |
| `GET` | `/api/v1/docker/apps/{app_name}/notes` | any of `containers:read`, `containers:manage` | The household's note on an app: {app, text, updated_at, by} |
| `PUT` | `/api/v1/docker/apps/{app_name}/notes` | `containers:manage` | Keeps a plain-text note (at most 4 KB; empty removes it) |
| `POST` | `/api/v1/docker/apps/{app_name}/wire` | `containers:manage` | Connects an app to another as far as Kiboto can (a network for the two, the address, the other app's API key from its own settings file);… |
| `POST` | `/api/v1/docker/apps/{app_name}/wire/plan` | `containers:manage` | What "Connect" would write into which app (P2-6), the API key masked; changes nothing |
| `POST` | `/api/v1/docker/apps/{app_name}/wire/write` | `containers:manage` | Writes the confirmed plan into the receiving app through its own API; a failed write changes nothing and says why (409 when the plan chan… |
| `DELETE` | `/api/v1/docker/apps/{app}/git` | `containers:manage` | Stops following: the app and its current file stay, and the editor works again |
| `GET` | `/api/v1/docker/apps/{app}/git` | any of `containers:read`, `containers:manage` | Whether the app follows a repository, and how ({git: null} when it does not); `diff`: what a commit that waits changes in the file |
| `POST` | `/api/v1/docker/apps/{app}/git` | `containers:manage` | Follows a repository: fetched once and shown with what applying it would do; nothing runs until Apply |
| `PUT` | `/api/v1/docker/apps/{app}/git` | `containers:manage` | How the app follows: look on a timer (minutes, 0 = off), tell or apply by itself when healthy, another branch or tag, a new token, the we… |
| `POST` | `/api/v1/docker/apps/{app}/git/apply` | `containers:manage` | Applies the commit the person saw, as a job (followed like other applies) |
| `POST` | `/api/v1/docker/apps/{app}/git/check` | `containers:manage` | Looks whether the branch or tag moved; when it did: the commit, the difference and the plan |
| `GET` | `/api/v1/docker/apps/{name}/access` | any of `containers:read`, `containers:manage` | Who can reach the app now (home, private, public), its address for that, whether Kiboto's sign-in stands in front of it, who may open it… |
| `PUT` | `/api/v1/docker/apps/{name}/access` | `system:config` | Sets who can reach the app, who may open it and look after it, and whether only Kiboto's sign-in lets people in |
| `GET` | `/api/v1/docker/apps/{name}/address` | `system:config` | The app's own name (per-app HTTPS names): whether it is on and the addresses it answers at, always behind Kiboto's sign-in and reachable… |
| `PUT` | `/api/v1/docker/apps/{name}/address` | `system:config` | Turns the app's own name on or off, or changes it |
| `PUT` | `/api/v1/docker/apps/{name}/start` | `system:config` | Shows or hides the app in the household's Start menus |
| `PUT` | `/api/v1/docker/apps/{name}/start/group` | `system:config` | Moves the app to another group of the household's Start menus (Installed apps unless moved) |
| `POST` | `/api/v1/docker/catalog/{app_id}/precheck` | `containers:manage` | What would stop the install, before anything is pulled: {ok, problems: [{kind, text_key, params}]} with kind port_in_use, arch, disk, mem… |
| `POST` | `/api/v1/docker/catalog/{app_id}/signature` | `containers:manage` | Whether the image this catalog app installs is signed by the maker its entry names (P2-4): {state, signed, digest, identity, reason}; sta… |
| `GET` | `/api/v1/docker/check_port` | any of `containers:read`, `containers:manage` | Get Check Port |
| `GET` | `/api/v1/docker/containers` | any of `containers:read`, `containers:manage` | Get Docker Containers |
| `POST` | `/api/v1/docker/containers/bulk-action` | any of `containers:write`, `containers:manage` | Post Docker Bulk Action |
| `DELETE` | `/api/v1/docker/containers/{container_id}` | `containers:manage` | Delete Docker Container |
| `POST` | `/api/v1/docker/containers/{container_id}/action` | any of `containers:write`, `containers:manage` | Post Docker Container Action |
| `GET` | `/api/v1/docker/containers/{container_id}/compose` | `containers:manage` | The container as a Compose file, its secrets hidden |
| `POST` | `/api/v1/docker/containers/{container_id}/compose/shown` | `containers:manage` | The container's Compose file with its passwords (the file on disk when there is one), after an administrator's password (409 asks for it) |
| `POST` | `/api/v1/docker/containers/{container_id}/condition/dismiss` | `containers:manage` | This stop needs no warning any more (kept by name and image, so a recreate keeps it); the app warns again when it stops again later |
| `POST` | `/api/v1/docker/containers/{container_id}/condition/undismiss` | `containers:manage` | Post Condition Undismiss |
| `GET` | `/api/v1/docker/containers/{container_id}/details` | any of `containers:read`, `containers:manage` | What the app page shows of one container, its secrets hidden: the hidden values come from POST .../details/shown, after an administrator'… |
| `POST` | `/api/v1/docker/containers/{container_id}/details/shown` | `containers:manage` | The container's environment and command with their passwords ({env, command}), after an administrator's password (409 asks for it) |
| `POST` | `/api/v1/docker/containers/{container_id}/exec` | any of `containers:exec`, `containers:manage` | Post Docker Container Exec |
| `GET` | `/api/v1/docker/containers/{container_id}/logs` | any of `containers:read`, `containers:manage` | Get Docker Container Logs |
| `GET` | `/api/v1/docker/containers/{container_id}/logs/stream` | any of `containers:read`, `containers:manage` | Streams multiplexed stdout/stderr container logs via Server-Sent Events (SSE) |
| `POST` | `/api/v1/docker/containers/{container_id}/ports` | `containers:manage` | Post Docker Container Ports |
| `POST` | `/api/v1/docker/containers/{container_id}/recreate` | `containers:manage` | Post Docker Container Recreate |
| `POST` | `/api/v1/docker/containers/{container_id}/resources` | `containers:manage` | Post Docker Container Resources |
| `POST` | `/api/v1/docker/containers/{container_id}/terminal/permit` | any of `containers:exec`, `containers:manage` | A permit for one terminal into this container ({"permit"}, used within a minute by the WebSocket) |
| `POST` | `/api/v1/docker/containers/{container_id}/update-image` | `containers:manage` | Updates one container to its newest image |
| `POST` | `/api/v1/docker/convert/link` | `containers:manage` | A link's Compose file, for review before it is added: {compose, name, kind, warnings} |
| `POST` | `/api/v1/docker/convert/run` | `containers:manage` | A `docker run ...` command as a Compose file: {compose, warnings, service} |
| `POST` | `/api/v1/docker/git-hook/{token}` | public | A push says the repository changed: Kiboto looks (at most every 30 seconds) and does what the app's choice says |
| `GET` | `/api/v1/docker/hygiene` | `containers:manage` | Read-only inspection of reclaimable Docker images, orphaned volumes, and build cache |
| `POST` | `/api/v1/docker/hygiene/prune` | `containers:manage` | Selectively removes validated unused images, orphaned volumes, and/or build cache |
| `GET` | `/api/v1/docker/networks/topology` | any of `containers:read`, `containers:manage` | Docker networks with their attached containers and IPs, for the Network Map |
| `GET` | `/api/v1/docker/scan` | any of `containers:read`, `containers:manage` | Whether the scan is on, its hour, the Java switch, the database's age, and one row per app: counts per severity, how many have a fix, and… |
| `POST` | `/api/v1/docker/scan/now` | `system:config` | Updates the database, reads the images not read yet, and matches every app again, as a job |
| `PUT` | `/api/v1/docker/scan/settings` | `system:config` | Turns the scan on (confirmed first: 428 until then; it downloads Trivy and its database, then reads every app's image as one job) or off,… |
| `GET` | `/api/v1/docker/scan/{image_id}` | any of `containers:read`, `containers:manage` | One image's counts and its first 50 findings, the fixable serious ones first |
| `GET` | `/api/v1/docker/stacks` | any of `containers:read`, `containers:manage` | Get Docker Stacks |
| `DELETE` | `/api/v1/docker/stacks/{stack_name}` | `containers:manage` | Removes every part of an app; one archive of it is kept first unless asked not to |
| `GET` | `/api/v1/docker/stacks/{stack_name}` | any of `containers:read`, `containers:manage` | A stack, its containers and, for administrators and app managers, its Compose file and .env with the secrets hidden (owner 14 Dec: the Co… |
| `POST` | `/api/v1/docker/stacks/{stack_name}/action` | any of `containers:write`, `containers:manage` | Post Docker Stack Action |
| `POST` | `/api/v1/docker/stacks/{stack_name}/apply` | `containers:manage` | Applies the file as a job; host-level access needs a confirmation (Apps decision 4b) |
| `POST` | `/api/v1/docker/stacks/{stack_name}/backup` | any of `containers:manage`, `backup:write`, `backup:manage` | One archive of a whole app: its Compose file and the folders of all its parts (Apps decision 2) |
| `POST` | `/api/v1/docker/stacks/{stack_name}/create` | `containers:manage` | Adds your own app from a Compose file: refused when the name is taken, then applied like a stack (Apps decision 3 with 4b) |
| `POST` | `/api/v1/docker/stacks/{stack_name}/preview` | `containers:manage` | What applying the file would do (Apps decision 4b); nothing changes |
| `POST` | `/api/v1/docker/stacks/{stack_name}/save` | `containers:manage` | Post Docker Stack Save |
| `POST` | `/api/v1/docker/stacks/{stack_name}/shown` | `containers:manage` | The stack's Compose file and .env as they are on disk, passwords included ({compose_yaml, env_content, secrets_shown}), after an administ… |
| `POST` | `/api/v1/docker/stacks/{stack_name}/update` | `containers:manage` | Updates every part of an app that has a newer image, as a job (Apps decision 2) |
| `GET` | `/api/v1/docker/status` | any of `containers:read`, `containers:manage`, `system:view` | Whether the list of apps can be trusted: {available, answering, as_of, stale, error} |
| `GET` | `/api/v1/docker/summary` | any of `containers:read`, `containers:manage`, `system:view` | How many apps there are and how many run, for widgets and for people who may not see the apps themselves: counts only, never a name, an i… |
| `GET` | `/api/v1/docker/system/df` | any of `containers:read`, `containers:manage` | Get System Df |
| `POST` | `/api/v1/docker/system/prune` | `containers:manage` | Post System Prune |
| `POST` | `/api/v1/docker/system/prune/jobs` | `containers:manage` | Starts the cleanup in the background; poll the job for progress |
| `GET` | `/api/v1/docker/system/prune/jobs/current` | `containers:manage` | Get Current Prune Job |
| `GET` | `/api/v1/docker/system/prune/jobs/{job_id}` | `containers:manage` | Get Prune Job Status |
| `POST` | `/api/v1/docker/system/prune/jobs/{job_id}/cancel` | `containers:manage` | Cancel Prune Job Route |
| `POST` | `/api/v1/docker/updates/apply-all` | `containers:manage` | Updates every app with a new version as one job, app after app, each with the safe update (its folders kept first, back when it does not… |
| `POST` | `/api/v1/docker/updates/check` | `containers:manage` | Looks for new versions, and only that: apps set to update by themselves are updated by the daily look, as jobs with the safe update (upda… |
| `GET` | `/api/v1/docker/updates/jobs/{job_id}` | any of `containers:read`, `containers:manage` | The lines of an update job (Update all, one app's button, the daily automatic ones): {job_id, kind, finished, apps: [{app, status, reason… |
| `GET` | `/api/v1/docker/updates/policies` | `containers:read` | Get Docker Update Policies |
| `POST` | `/api/v1/docker/updates/policies` | `containers:manage` | Post Docker Update Policies |
| `GET` | `/api/v1/docker/updates/status` | `containers:read` | Get Docker Updates Status |
| `GET` | `/api/v1/start-order` | any of `containers:read`, `containers:manage`, `vms:read` | The whole list in order, with the apps and machines that could be added |
| `PUT` | `/api/v1/start-order` | `containers:manage` | Keeps the list |

### Docs

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/docs/create` | any of `system:config`, `shares:user_write`, `shares:manage`, `storage:write`, `storage:admin` | Creates a new native Document, Spreadsheet, or Presentation inside a user share |
| `GET` | `/api/v1/docs/engine` | signed in | Checks whether an optional heavy office engine (Collabora/OnlyOffice) is installed or running |
| `POST` | `/api/v1/docs/export-csv` | any of `shares:read`, `storage:read`, `system:view`, `system:config`, `shares:user_write`, `shares:manage`, `storage:write`, `storage:admin` | Exports a spreadsheet grid to RFC 4180 CSV or TSV text |
| `POST` | `/api/v1/docs/import` | any of `system:config`, `shares:user_write`, `shares:manage`, `storage:write`, `storage:admin` | Streams an uploaded Office file (.docx/.xlsx/.pptx/.odt/.ods/.odp) and converts it into a native Docs file |
| `POST` | `/api/v1/docs/import-path` | any of `system:config`, `shares:user_write`, `shares:manage`, `storage:write`, `storage:admin` | Imports an existing Office file from a share into a native Docs file beside it without altering the original |
| `GET` | `/api/v1/docs/open` | signed in | Opens a native Document, Spreadsheet, or Presentation from a user share |
| `DELETE` | `/api/v1/docs/recent` | any of `shares:read`, `storage:read`, `system:view`, `system:config`, `shares:user_write`, `shares:manage`, `storage:write`, `storage:admin` | Removes an entry from the signed-in user's recent list without waking storage drives |
| `GET` | `/api/v1/docs/recent` | signed in | Returns the signed-in user's recent documents from system disk without waking storage drives |
| `POST` | `/api/v1/docs/rename` | any of `system:config`, `shares:user_write`, `shares:manage`, `storage:write`, `storage:admin` | Renames a native Docs file in place and updates the user's recent list |
| `PUT` | `/api/v1/docs/save` | any of `system:config`, `shares:user_write`, `shares:manage`, `storage:write`, `storage:admin` | Atomically saves a native Document, Spreadsheet, or Presentation with ETag conflict checks |
| `POST` | `/api/v1/docs/save-as` | any of `system:config`, `shares:user_write`, `shares:manage`, `storage:write`, `storage:admin` | Saves a copy of a document to a new path with 409 collision protection |
| `GET` | `/api/v1/docs/status` | signed in | Returns native Docs capabilities, recent count, and optional office engine state |
| `GET` | `/api/v1/docs/templates` | signed in | Returns the static starter template registry without touching storage drives |

### Drive Health

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/drives/acks` | any of `storage:write`, `storage:admin` | Marks a finding as known: it stops setting the drive's verdict (and its alerts) until its numbers change |
| `POST` | `/api/v1/drives/acks/forget` | any of `storage:write`, `storage:admin` | Shows an acknowledged finding again, and lets it set the verdict |
| `GET` | `/api/v1/drives/arrivals` | any of `storage:read`, `system:view` | The drives that came in after `since` (the replacement guide's checked_at), each with its model, serial, size and Drive Health verdict |
| `GET` | `/api/v1/drives/attributes` | any of `storage:read`, `system:view` | Every S.M.A.R.T |
| `POST` | `/api/v1/drives/burn-in/discard` | `storage:admin` | Forgets a paused check, also one of a drive that is no longer connected |
| `GET` | `/api/v1/drives/check` | any of `storage:read`, `system:view` | Every drive with whether it may be checked, the check that is going, its last result, its full new-drive check and certificates, and whet… |
| `POST` | `/api/v1/drives/copy-to-spare` | `storage:admin` | Starts copying the failing drive onto the spare |
| `GET` | `/api/v1/drives/health` | any of `storage:read`, `system:view` | Every drive with its verdict, reason and what to do; worst first |
| `GET` | `/api/v1/drives/history` | any of `storage:read`, `system:view` | A drive's temperature and error counters over time, and its age and wear outlook, from the stored readings: a sleeping drive is not touch… |
| `GET` | `/api/v1/drives/notes` | any of `storage:read`, `system:view` | When each drive was bought, until when its warranty runs and a note, by serial number |
| `PUT` | `/api/v1/drives/notes` | any of `storage:write`, `storage:admin` | Stores a drive's purchase date, warranty end and note; all empty removes them |
| `GET` | `/api/v1/drives/report-example` | any of `system:config`, `storage:admin` | The monthly drive report as it would be sent now, to look at before turning it on |
| `GET` | `/api/v1/drives/retired` | any of `storage:read`, `system:view` | Drives seen before that aren't in the box now: model, size, last verdict, when last seen |
| `POST` | `/api/v1/drives/retired/forget` | any of `storage:write`, `storage:admin` | Drops the record of a drive that was taken out |
| `GET` | `/api/v1/drives/spare-copy/settings` | any of `storage:read`, `system:view` | Whether Kiboto copies a failing drive to a checked spare by itself, and whether this person may change that (administrators only) |
| `PUT` | `/api/v1/drives/spare-copy/settings` | `*` | Turns copying to a checked spare by itself on or off |
| `GET` | `/api/v1/drives/ssd-limits` | any of `storage:read`, `system:view` | The SSD limits Drive Health warns at, for the whole machine: life left (%) and data written (TB, off unless set) |
| `PUT` | `/api/v1/drives/ssd-limits` | `storage:admin` | Sets the SSD limits |
| `GET` | `/api/v1/drives/strictness` | any of `storage:read`, `system:view` | How strict Drive Health is for the whole machine: "home" (the usual thresholds) or "careful" (earlier warnings; docs/STORAGE.md says what… |
| `PUT` | `/api/v1/drives/strictness` | `storage:admin` | Sets how strict Drive Health is |
| `GET` | `/api/v1/drives/temp-limits` | any of `storage:read`, `system:view` | The temperature limits per kind of drive (warning and too hot) and their usual values |
| `PUT` | `/api/v1/drives/temp-limits` | `storage:admin` | Sets one kind's pair (both null: back to the usual pair) |
| `POST` | `/api/v1/drives/{dev}/back-in-use` | `*` | Puts a drive taken out of use back in its pool, while it is still in the machine (ZFS online; an mdadm array takes it back, refilling it… |
| `POST` | `/api/v1/drives/{dev}/burn-in` | `storage:admin` | Starts the full check of a drive that is not in use: SMART, long self-test, full read, long self-test, SMART again, then a result and a c… |
| `POST` | `/api/v1/drives/{dev}/burn-in/erase` | `storage:admin` | The full check with a write pass that erases the drive: Kiboto OS only, a drive in no pool with nothing on it, and only with its serial n… |
| `POST` | `/api/v1/drives/{dev}/burn-in/resume` | `storage:admin` | Goes on with a paused check from its step and place; when erasing is still ahead, only with the serial number typed again |
| `POST` | `/api/v1/drives/{dev}/burn-in/stop` | `storage:admin` | Pauses the full check of this drive where it is (a running self-test is broken off) |
| `POST` | `/api/v1/drives/{dev}/check` | `storage:admin` | Starts reading the whole surface of a drive that is not in use |
| `POST` | `/api/v1/drives/{dev}/check/stop` | `storage:admin` | Stops a check that is going |
| `GET` | `/api/v1/drives/{dev}/copy-to-spare` | any of `storage:read`, `system:view` | Whether "Copy to the spare now" is offered for this drive and why not, its pool and what the pool's copies mean now, the spares (checked… |
| `POST` | `/api/v1/drives/{dev}/out-of-use` | `*` | Takes a pool's drive out of use before it is pulled; the pool keeps working from its other drives |
| `GET` | `/api/v1/drives/{dev}/replace-guide` | any of `storage:read`, `system:view` | What "Replace this drive" shows: its bay, its pool and what the pool's copies mean now, an empty drive to take its place, and a replaceme… |
| `GET` | `/api/v1/drives/{key}/timeline` | any of `storage:read`, `system:view` | A drive's story, newest first: verdict changes, first errors, self-tests, firmware and device-name changes, hot days and the owner's dates |

### Editor

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/editor/search` | any of `shares:read`, `storage:read`, `system:view` | Bounded plain-substring text search across files in a folder (symlink-safe, no_wake-safe) |
| `POST` | `/api/v1/fs/editor/check` | any of `shares:read`, `storage:read`, `system:view` | Stateless syntax validation and optional formatting for JSON, YAML, TOML, XML, and INI |
| `GET` | `/api/v1/fs/editor/read` | any of `shares:read`, `storage:read`, `system:view` | Reads a bounded text file for the built-in Editor app |
| `PUT` | `/api/v1/fs/editor/save` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Atomically saves a text file with ETag conflict detection and encoding preservation |

### Federation

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/federation` | `system:view` | Whether Friends' Kiboto is on, this box's fingerprint, the listener on port 8095, each linked box (name, origin, what it may do here, its… |
| `PUT` | `/api/v1/federation` | `system:config` | Turns Friends' Kiboto on or off |
| `GET` | `/api/v1/federation/backups` | `system:view` | The friends' boxes, the space given to each, this box's backups on theirs, the pools a space may go on and the USB disks plugged in (for… |
| `DELETE` | `/api/v1/federation/backups/given/{peer}` | `system:config` | Stops giving that box space: its backup is kept 30 days, read only, then deleted |
| `PUT` | `/api/v1/federation/backups/given/{peer}` | `system:config` | Gives a friend's box space here, or changes its size, hours, speed and tidying |
| `POST` | `/api/v1/federation/backups/given/{peer}/copy-out` | `system:config` | Copies that box's backup (still encrypted) to a USB disk, to hand over, in a job |
| `POST` | `/api/v1/federation/backups/given/{peer}/delete` | `system:config` | Deletes a friend's kept backup now (only after its space ended) |
| `POST` | `/api/v1/federation/backups/given/{peer}/pause` | `system:config` | Pauses (the server stops) or resumes a friend's space |
| `POST` | `/api/v1/federation/backups/given/{peer}/put-back` | `system:config` | Puts that box's backup back as it was in one of its snapshots, in a job |
| `GET` | `/api/v1/federation/backups/given/{peer}/snapshots` | `system:view` | The snapshots of that box's folder this box keeps (taken before each tidy, kept 30 days) |
| `POST` | `/api/v1/federation/backups/given/{peer}/take-in` | `system:config` | Takes in the first copy the friend made on a USB disk (only before its first backup), in a job |
| `DELETE` | `/api/v1/federation/backups/to/{peer}` | `system:config` | Stops backing up to that box (what it keeps stays until its owner ends the space) |
| `PUT` | `/api/v1/federation/backups/to/{peer}` | `system:config` | Starts (or changes) this box's backup on a friend's box; with seed_disk the first copy goes to that USB disk |
| `POST` | `/api/v1/federation/backups/to/{peer}/now` | `system:config` | Starts a backup to that box now (outside its hours it stops at once and goes on in the next) |
| `POST` | `/api/v1/federation/backups/to/{peer}/seeded` | `system:config` | The friend's box took in the first copy: the backup moves there and sends only changes |
| `POST` | `/api/v1/federation/backups/to/{peer}/tidy` | `system:config` | Asks the friend's box for its tidy window and drops old versions there by this backup's rules |
| `POST` | `/api/v1/federation/box-key` | `system:config` ⏱ | Makes a new box key (a superadmin's password): every linked box is told, signed by the old key; those away are told when they are back (t… |
| `POST` | `/api/v1/federation/code` | `system:config` | Makes this box's friend backup code (a superadmin's password), or a new one that replaces it: the code is in this answer only, to print o… |
| `POST` | `/api/v1/federation/code/written` | `system:config` | The code was written down or printed: no more reminders |
| `GET` | `/api/v1/federation/folders` | `system:view` | The friends' boxes (and whether this box allows them Sharing), the shared folders that may be shared, how they are shared (with the last… |
| `DELETE` | `/api/v1/federation/folders/in/{share_id}/sync` | `system:config` | No longer keeps it in step (a run in progress ends); the copy here stays |
| `PUT` | `/api/v1/federation/folders/in/{share_id}/sync` | `system:config` | Keeps a friend's folder in step with a folder here (made when not there): two-way when the friend's box lets this one change it, else a o… |
| `POST` | `/api/v1/federation/folders/in/{share_id}/sync/preview` | `system:config` | The dry run: what the next run would copy each way, delete here and there, and keep twice (each file changed on both boxes, with the name… |
| `POST` | `/api/v1/federation/folders/in/{share_id}/sync/run` | `system:config` | Runs it now, as a job in Jobs (otherwise every few hours) |
| `POST` | `/api/v1/federation/folders/in/{share_id}/sync/start` | `system:config` | Starts keeping it in step after its dry run (of the last day) was seen |
| `POST` | `/api/v1/federation/folders/shares` | `system:config` | Shares a shared folder with a friend's box, to read or to read and change (the same folder and box again changes its level) |
| `DELETE` | `/api/v1/federation/folders/shares/{share_id}` | `system:config` | Stops sharing a folder: refused from the next request, its connections closed; the friend's box lets go of it |
| `PATCH` | `/api/v1/federation/folders/shares/{share_id}` | `system:config` | Changes how a folder is shared; to read only closes the friend's open connections at once |
| `POST` | `/api/v1/federation/folders/sync` | `system:config` | Reads what friends' boxes share with this one again now (otherwise every 15 minutes, and soon after they change it) |
| `DELETE` | `/api/v1/federation/friends/{peer}` | `system:config` | Unpairs a friend's box; it is told when it can be reached ("told": false when it could not) |
| `POST` | `/api/v1/federation/friends/{peer}/block` | `system:config` | Blocks a friend's box (stolen or misbehaving): unpaired at once, not told, and its box key can never pair with this box again |
| `POST` | `/api/v1/federation/friends/{peer}/renew` | `system:config` | A new link key with that friend's box, over the link it has |
| `PUT` | `/api/v1/federation/friends/{peer}/trust` | `system:config` ⏱ | What a friend's box may do here: backups, sharing, household |
| `POST` | `/api/v1/federation/friends/{peer}/tunnel/restart` | `system:config` | Starts the tunnel to that friend's network again |
| `POST` | `/api/v1/federation/invites` | `system:config` ⏱ | A new invite for a friend's box (a superadmin's password): its text, to send privately or show as a QR code; it works once, for 24 hours |
| `DELETE` | `/api/v1/federation/invites/{invite_id}` | `system:config` | Withdraws an open invite |
| `POST` | `/api/v1/federation/join` | `system:config` | Takes a friend's invite: asks their box, and answers the check numbers to read on a call |
| `GET` | `/api/v1/federation/restore` | `system:view` | The friend backup code (made, written down, set up at which friends' boxes: never the code itself), whether each friend's box given space… |
| `POST` | `/api/v1/federation/restore/invites/{peer}` | `system:config` | A restore invite for the new box of a friend whose backup is kept here (a superadmin's password): like any invite it works once, for 24 h… |
| `POST` | `/api/v1/federation/restore/join` | `system:config` | Takes a friend's restore invite: the check numbers to read on a call, then the code |
| `GET` | `/api/v1/federation/restore/{peer}` | `system:view` | What the backup on that friend's box holds: versions with their folders, and settings copies |
| `POST` | `/api/v1/federation/restore/{peer}/claim` | `system:config` | Proves the friend backup code to that friend's box and connects the backup it keeps: its versions, settings copies and the shared folders… |
| `POST` | `/api/v1/federation/restore/{peer}/files` | `system:config` | Brings back folders of a version as one job: into a new folder (by default), or back where they were (only folders that are there; files… |
| `GET` | `/api/v1/federation/tunnels` | `system:view` | Friends on another network: whether this box can host them on its own Headscale (and why not), each friend's node on it, and each tunnel… |
| `POST` | `/api/v1/federation/waiting/{peer}` | `system:config` | The owner compared the check numbers on a call: they match (the boxes are paired once both owners said so) or they don't (the pairing is… |

### File System & Shares

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/browse` | any of `shares:read`, `storage:read`, `system:view` | A folder's entries |
| `GET` | `/api/v1/fs/activity` | `audit:read` | Who deleted, moved, renamed, restored or uploaded what, newest first (90 days are kept) |
| `POST` | `/api/v1/fs/archive/create` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Fs Archive Create |
| `POST` | `/api/v1/fs/archive/extract` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` ⏱ | Fs Archive Extract |
| `POST` | `/api/v1/fs/checksum` | any of `shares:read`, `storage:read`, `system:view` | Fs Checksum |
| `POST` | `/api/v1/fs/conflict-check` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Fs Conflict Check |
| `DELETE` | `/api/v1/fs/content-index` | `ai:manage` | Takes a folder off the folders the text index reads (Files' Settings › Choose folders, filescv-c); Kib's own folder settings change the s… |
| `GET` | `/api/v1/fs/content-index` | any of `shares:read`, `storage:read`, `system:view` | Whether text search covers `path` (no path: whether it covers any folder), whether this person may add folders, and the "index everyone's… |
| `POST` | `/api/v1/fs/content-index` | `ai:manage` | Adds a folder to the text index (Kib's folders) |
| `PUT` | `/api/v1/fs/content-index/settings` | `ai:manage` | The option "index everyone's home folder": adds the folder that holds every person's home to the text index, or takes it off |
| `POST` | `/api/v1/fs/delete` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Fs Delete |
| `GET` | `/api/v1/fs/download` | any of `shares:read`, `storage:read`, `system:view` | Fs Download |
| `GET` | `/api/v1/fs/download-zip` | any of `shares:read`, `storage:read`, `system:view` ⏱ | Streams a zip archive containing multiple selected files or folders without staging on disk |
| `POST` | `/api/v1/fs/download-zip` | any of `shares:read`, `storage:read`, `system:view` | The same zip for a selection too long for an address (FM-1): a JSON body {"paths": [...]}, or a form with one `paths` field per item (a b… |
| `GET` | `/api/v1/fs/duplicates` | any of `shares:read`, `storage:read`, `system:view` | The person's last search (result null before the first), a page of its sets, and the job while one runs |
| `POST` | `/api/v1/fs/duplicates/bin` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Moves the chosen extra copies to the Recycle Bin, never the copy kept, so a set always keeps one |
| `POST` | `/api/v1/fs/duplicates/scan` | any of `shares:read`, `storage:read`, `system:view` | Starts looking for identical files in every folder the person may read |
| `DELETE` | `/api/v1/fs/favorites` | any of `shares:read`, `storage:read`, `system:view` | Fs Remove Favorite |
| `GET` | `/api/v1/fs/favorites` | any of `shares:read`, `storage:read`, `system:view` | The signed-in user's favorite folders; ones that are gone or no longer allowed are marked |
| `POST` | `/api/v1/fs/favorites` | any of `shares:read`, `storage:read`, `system:view` | Fs Add Favorite |
| `POST` | `/api/v1/fs/folder-size` | any of `shares:read`, `storage:read`, `system:view` | Fs Folder Size |
| `POST` | `/api/v1/fs/folder-sizes` | any of `shares:read`, `storage:read`, `system:view` | Sizes of up to 200 folders, for the rows in view (FM-1) |
| `GET` | `/api/v1/fs/formats` | any of `shares:read`, `storage:read`, `system:view` | The picture formats the viewer knows and how each is shown: as it is, through a copy the server makes, or a RAW file's embedded preview (… |
| `POST` | `/api/v1/fs/hls` | any of `shares:read`, `storage:read`, `system:view` | Starts converted playback as HLS: returns the session and its playlist's address |
| `DELETE` | `/api/v1/fs/hls/{session}` | any of `shares:read`, `storage:read`, `system:view` | Ends the session now (the player closed); its segments are removed |
| `GET` | `/api/v1/fs/hls/{session}/index.m3u8` | any of `shares:read`, `storage:read`, `system:view` | The session's playlist: every six-second segment of the film, or with all audio tracks in one stream the master playlist naming the pictu… |
| `GET` | `/api/v1/fs/hls/{session}/{segment}` | any of `shares:read`, `storage:read`, `system:view` | One segment (MPEG-TS), converted when it is first asked for |
| `GET` | `/api/v1/fs/image` | any of `shares:read`, `storage:read`, `system:view` | The picture for the viewer |
| `GET` | `/api/v1/fs/image/browse` | any of `shares:read`, `storage:read`, `system:view` | One folder inside the image |
| `POST` | `/api/v1/fs/image/extract` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Copies entries out of the image into a folder the person may write to, as a transfer task |
| `GET` | `/api/v1/fs/image/file` | any of `shares:read`, `storage:read`, `system:view` | A file inside the image, as bytes of the image itself; a Range asks for part of it (video seeking, previews) |
| `POST` | `/api/v1/fs/image/rotate` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Turns or mirrors the photo without losing quality: the EXIF orientation tag for JPEG and TIFF, lossless re-writing for PNG, lossless WebP… |
| `POST` | `/api/v1/fs/image/rotate/undo` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Puts back the photo as it was before a turn (a RAW file's sidecar, and a pair's RAW with its JPEG), within 10 minutes, if it hasn't chang… |
| `GET` | `/api/v1/fs/image/tiles` | any of `shares:read`, `storage:read`, `system:view` | Deep zoom for a picture over 50 megapixels: the DZI descriptor (JSON) and where its tiles are (/fs/image/tiles/{level}/{col}_{row}.jpg?pa… |
| `GET` | `/api/v1/fs/image/tiles/{level}/{name}` | any of `shares:read`, `storage:read`, `system:view` | One deep-zoom tile (JPEG) |
| `GET` | `/api/v1/fs/inbox` | any of `shares:user_write`, `storage:write`, `storage:admin` | Fs Inbox |
| `POST` | `/api/v1/fs/inbox` | any of `shares:user_write`, `storage:write`, `storage:admin` | Saves one shared file, sent whole, into the person's Phone uploads under a name that doesn't overwrite anything (M1) |
| `GET` | `/api/v1/fs/kinds` | any of `shares:read`, `storage:read`, `system:view` | How many photos, videos and documents the person may open (filescv-f: the kind tiles of Files' Home on a phone), from Kib's index only, w… |
| `GET` | `/api/v1/fs/labels` | any of `shares:read`, `storage:read`, `system:view` | The signed-in person's labels: the colours, the names they gave them, and path -> colour |
| `PUT` | `/api/v1/fs/labels` | any of `shares:read`, `storage:read`, `system:view` | Puts a colour on a file or folder; no colour takes the label off |
| `PUT` | `/api/v1/fs/labels/names` | any of `shares:read`, `storage:read`, `system:view` | Gives a colour a name of the person's own; an empty name goes back to the colour's own word |
| `GET` | `/api/v1/fs/live` | any of `shares:read`, `storage:read`, `system:view` | Whether this machine can follow folders, how many it follows and the caps |
| `POST` | `/api/v1/fs/live/unwatch` | any of `shares:read`, `storage:read`, `system:view` | The window closed, or the person turned live folders off |
| `POST` | `/api/v1/fs/live/watch` | any of `shares:read`, `storage:read`, `system:view` | Follows a folder for one window, in place of the one it followed; ask again within `lease` seconds to keep it |
| `GET` | `/api/v1/fs/media/art` | any of `shares:read`, `storage:read`, `system:view` | A video's or song's poster or backdrop as WebP: a picture next to it, the cover inside it, TMDb's when the person turned that on, else (p… |
| `GET` | `/api/v1/fs/media/info` | any of `shares:read`, `storage:read`, `system:view` | Duration, resolution, codecs, frame rate and rotation of a video or audio file; every audio and subtitle track, subtitle files next to it… |
| `POST` | `/api/v1/fs/new-file` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | An empty file in a folder (FM-1), refused when the name is taken |
| `GET` | `/api/v1/fs/permissions` | any of `shares:read`, `storage:read`, `system:view` | Fs Get Permissions |
| `PUT` | `/api/v1/fs/permissions` | any of `shares:manage`, `storage:admin` | Fs Update Permissions |
| `POST` | `/api/v1/fs/permissions/like-folder` | any of `shares:manage`, `storage:admin` | Hands what still belongs to the system inside a folder to the folder's people: each such file and folder gets the owner and group of the… |
| `GET` | `/api/v1/fs/phone-uploads` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | The person's own "Phone uploads" folder in their home, made on first use: where photos chosen on a phone go unless the person picks anoth… |
| `PUT` | `/api/v1/fs/photo/edit` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Saves a non-destructive edit in the photo's sidecar (kiboto: namespace): quarter turns, then straightening, then the crop (x, y, w, h as… |
| `GET` | `/api/v1/fs/photo/insights` | any of `shares:read`, `storage:read`, `system:view` | What Kib's photo index knows about the photo (caption, tags, text in it, place, date, look-alikes, copies, colours), read without waking… |
| `GET` | `/api/v1/fs/photo/lookalikes` | any of `shares:read`, `storage:read`, `system:view` | Photos in the folder that are the same picture (same file, or a look-alike by perceptual hash), each group with a suggested keeper: the l… |
| `GET` | `/api/v1/fs/photo/marks` | any of `shares:read`, `storage:read`, `system:view` | The Photos viewer's marks of a photo: GET /fs/photo/meta's, its title (dc:title), whether the person keeps their edits in a file beside e… |
| `PUT` | `/api/v1/fs/photo/marks` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Changes the fields sent as PUT /fs/photo/meta does, the title too |
| `GET` | `/api/v1/fs/photo/meta` | any of `shares:read`, `storage:read`, `system:view` | The photo's favourite, stars (0-5), colour label, tags, caption and saved edit, from its XMP sidecar (<file>.xmp, as darktable and digiKa… |
| `PUT` | `/api/v1/fs/photo/meta` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Changes the fields sent (a null label, empty tags or caption remove them) in the photo's sidecar <file>.xmp, made beside it when missing;… |
| `GET` | `/api/v1/fs/photo/motion` | any of `shares:read`, `storage:read`, `system:view` | The clip of a Live Photo (the MOV/MP4 beside it) or of a Motion Photo (inside it), with range requests |
| `GET` | `/api/v1/fs/photo/pairs` | any of `shares:read`, `storage:read`, `system:view` | The folder's photos that go together: RAW+JPEG, Live Photos, Motion Photos and bursts, as [{primary, members, kind}] |
| `DELETE` | `/api/v1/fs/photo/raw-adjust` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Reset: takes the adjustments' crs: fields out of the RAW file's sidecar (the rest stays) |
| `GET` | `/api/v1/fs/photo/raw-adjust` | any of `shares:read`, `storage:read`, `system:view` | A RAW file's exposure, white balance and crop, as its XMP sidecar keeps them (Camera Raw crs: fields; the crop as parts of the picture sh… |
| `PUT` | `/api/v1/fs/photo/raw-adjust` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Saves a RAW file's exposure, white balance and crop ONLY in its XMP sidecar, as the Camera Raw fields Lightroom reads (crs:Exposure2012,… |
| `GET` | `/api/v1/fs/photo/raw-adjust/draft` | any of `shares:read`, `storage:read`, `system:view` | The adjust panel's picture: the RAW file developed with the exposure and white balance asked (nothing saved), upright, uncropped (the pan… |
| `POST` | `/api/v1/fs/photo/raw-adjust/undo` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Puts the RAW file's sidecar back as it was before an adjustment or a reset, within 10 minutes, if it hasn't changed since |
| `GET` | `/api/v1/fs/photo/timeline` | any of `shares:read`, `storage:read`, `system:view` | The folder's photos by the day they were taken (EXIF date, else the file's date), newest first, a page at a time |
| `GET` | `/api/v1/fs/preview` | any of `shares:read`, `storage:read`, `system:view` | Universal Quick Look preview generator |
| `GET` | `/api/v1/fs/preview/image` | any of `shares:read`, `storage:read`, `system:view` | Thumbnails and screen-sized previews as WebP: photos (including Apple HEIC/HEIF) and video frames, cached on disk (backend/services/thumb… |
| `GET` | `/api/v1/fs/recent` | any of `shares:read`, `storage:read`, `system:view` | The person's own recent files, newest first: opened, uploaded, changed, moved or created |
| `POST` | `/api/v1/fs/recent` | any of `shares:read`, `storage:read`, `system:view` | The page says a file was opened (in a viewer, the player or an editor), for the recent list |
| `POST` | `/api/v1/fs/rename` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Fs Rename |
| `POST` | `/api/v1/fs/rename-batch` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Renames up to 1,000 items at once, all or none (FM-1) |
| `POST` | `/api/v1/fs/rename-batch/undo` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Gives a batch rename's items their names back, last first (FM-1) |
| `GET` | `/api/v1/fs/roots` | any of `shares:read`, `storage:read`, `system:view` | The places Files lists: the main pool, other pools and disks, cloud folders, the person's own folder (`home`), the shared folders opened… |
| `GET` | `/api/v1/fs/search` | any of `shares:read`, `storage:read`, `system:view` | Streaming bounded filesystem search using os.scandir with path containment |
| `GET` | `/api/v1/fs/settings` | any of `shares:read`, `storage:read`, `system:view` | Files' household settings: the bin rule, new links' rules, the upload limits |
| `PUT` | `/api/v1/fs/settings` | any of `shares:manage`, `storage:admin` | Changes the values named; the others stay |
| `GET` | `/api/v1/fs/settings/bin-leaving` | any of `shares:manage`, `storage:admin` | What leaves the bins for good at their next look if the bin rule were these values: Files' Settings asks first before a lower one is save… |
| `GET` | `/api/v1/fs/share-links` | any of `files:read`, `shares:user_write`, `storage:read`, `storage:admin` | Lists active public share links created by the current user or all if admin |
| `POST` | `/api/v1/fs/share-links` | any of `files:write`, `shares:user_write`, `storage:admin` ⏱ | Generates a secure, temporary or password-protected public share link for a file or folder |
| `DELETE` | `/api/v1/fs/share-links/{token}` | any of `files:write`, `shares:user_write`, `storage:admin` | Revokes and deletes an existing share link |
| `PATCH` | `/api/v1/fs/share-links/{token}` | any of `files:write`, `shares:user_write`, `storage:admin` ⏱ | Changes when a link stops working and whether it asks for a password |
| `GET` | `/api/v1/fs/shared-by-me` | any of `files:read`, `shares:user_write`, `storage:read`, `storage:admin` | The shared folders opened to people by name or by group, with who and what they can do |
| `GET` | `/api/v1/fs/shared/{token}` | public ⏱ | Public access endpoint for shared files and folders (no session needed) |
| `POST` | `/api/v1/fs/shared/{token}` | public ⏱ | Same as the GET route, with the password in a form or JSON body instead of the URL (SEC-21) |
| `POST` | `/api/v1/fs/shared/{token}/upload` | public ⏱ | A file sent through a send-me-files link (NFEAT-2): the body is the file, X-File-Name its name (URL-encoded), X-Share-Password the link's… |
| `GET` | `/api/v1/fs/stream` | any of `shares:read`, `storage:read`, `system:view` | HTTP 206 Partial Content Range streaming for video and audio playback: suffix ranges, ETag and If-Range (a range of a file that changed s… |
| `GET` | `/api/v1/fs/stream/compat` | any of `shares:read`, `storage:read`, `system:view` | The video converted in fragmented MP4 while it plays, from `start` seconds: H.264/AAC (mode=full), or the video as it is with AAC audio (… |
| `GET` | `/api/v1/fs/stream/compat/start` | any of `shares:read`, `storage:read`, `system:view` | {start}: the second of the file where /fs/stream/compat with the same path, start and mode really begins (copy mode lands on the keyframe… |
| `GET` | `/api/v1/fs/subtitles` | any of `shares:read`, `storage:read`, `system:view` | Subtitles as WebVTT: a text track inside the video (stream=N), a subtitle file next to it (path=the file) or one saved from OpenSubtitles… |
| `POST` | `/api/v1/fs/subtitles/download` | any of `shares:read`, `storage:read`, `system:view` ⏱ | Saves a found subtitle as name.<language>.srt in Kiboto's data folder, kept by the video's path for everyone who may open it (nothing is… |
| `GET` | `/api/v1/fs/subtitles/font` | any of `shares:read`, `storage:read`, `system:view` | A font the video carries as an attachment (index = its stream), for drawing its styled ASS/SSA subtitles in the page |
| `GET` | `/api/v1/fs/subtitles/picture` | any of `shares:read`, `storage:read`, `system:view` | A picture subtitle file beside the video `path` (file = its path, as /fs/media/info lists it) as Blu-ray PGS, for the page to draw: a .su… |
| `POST` | `/api/v1/fs/subtitles/search` | any of `shares:read`, `storage:read`, `system:view` ⏱ | Subtitles OpenSubtitles has for this video in a language (by the file's hash and name) |
| `POST` | `/api/v1/fs/thumbs/prefetch` | any of `shares:read`, `storage:read`, `system:view` | Queues a folder's photo and video thumbnails, so they are ready before they scroll into view (NPERF-8) |
| `POST` | `/api/v1/fs/transfer` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Fs Transfer |
| `POST` | `/api/v1/fs/transfer/async` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Fs Transfer Async |
| `GET` | `/api/v1/fs/transfers` | any of `shares:read`, `storage:read`, `system:view` | Fs List Transfers |
| `DELETE` | `/api/v1/fs/transfers/completed` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Fs Clear Completed Transfers |
| `GET` | `/api/v1/fs/transfers/stream` | any of `shares:read`, `storage:read`, `system:view` | Fs Transfers Stream |
| `POST` | `/api/v1/fs/transfers/{task_id}/cancel` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Fs Cancel Transfer |
| `POST` | `/api/v1/fs/transfers/{task_id}/dismiss` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Forgets a transfer a restart interrupted, after clearing its unfinished files |
| `POST` | `/api/v1/fs/transfers/{task_id}/pause` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Fs Pause Transfer |
| `POST` | `/api/v1/fs/transfers/{task_id}/resume` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Fs Resume Transfer |
| `GET` | `/api/v1/fs/transfers/{task_id}/skipped` | any of `shares:read`, `storage:read`, `system:view` | Every item a finished copy or move left out, with where each was going: Jobs lists the first 100, and "Retry skipped" sends all of them a… |
| `POST` | `/api/v1/fs/transfers/{task_id}/undo` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Undoes a transfer a restart interrupted: copies to the Recycle Bin, moved items back |
| `GET` | `/api/v1/fs/trash` | any of `shares:read`, `storage:read`, `system:view` | What the Recycle Bins hold, newest first; each person sees what they may open |
| `DELETE` | `/api/v1/fs/trash/empty` | any of `shares:manage`, `storage:admin` | Permanently deletes everything in every Recycle Bin |
| `POST` | `/api/v1/fs/trash/purge` | any of `shares:manage`, `storage:admin` | Deletes chosen bin items for good (administrators only; the page always asks first) |
| `POST` | `/api/v1/fs/trash/restore` | any of `shares:user_write`, `storage:write`, `storage:admin` | Restores an item where it was (or into target_path), never over an existing one |
| `GET` | `/api/v1/fs/trickplay` | any of `shares:read`, `storage:read`, `system:view` | {vtt_url} of the video's seek previews; 404 while they are being made (asking starts that) |
| `GET` | `/api/v1/fs/trickplay/sheet` | any of `shares:read`, `storage:read`, `system:view` | One sheet of seek previews (WebP or JPEG) |
| `GET` | `/api/v1/fs/trickplay/vtt` | any of `shares:read`, `storage:read`, `system:view` | The seek previews' WebVTT index: each cue names a tile of a sheet (#xywh=) |
| `POST` | `/api/v1/fs/upload` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Fs Upload |
| `POST` | `/api/v1/fs/upload/chunk` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | One piece |
| `POST` | `/api/v1/fs/upload/complete` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Fs Upload Complete |
| `POST` | `/api/v1/fs/upload/find` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | The person's own unfinished upload of a file chosen again (after the page was closed), known by its folder, name, size and fingerprint |
| `POST` | `/api/v1/fs/upload/init` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Starts a chunked upload |
| `DELETE` | `/api/v1/fs/upload/{upload_id}` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Cancels an upload: its pieces are removed and its quota hold is let go |
| `GET` | `/api/v1/fs/upload/{upload_id}` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Which pieces of the upload arrived, from the upload database only: asking never wakes the destination's disk |
| `GET` | `/api/v1/fs/video/converted` | any of `shares:read`, `storage:read`, `system:view` | The video converted once and kept, as a plain MP4 the browser buffers and seeks (NVID-1) |
| `POST` | `/api/v1/mkdir` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Mkdir |
| `GET` | `/api/v1/preview/archive-list` | any of `shares:read`, `storage:read`, `system:view` | Zero-extract listing of a .zip, .tar, .tar.gz, or .tgz archive (capped at 500 entries) |
| `GET` | `/api/v1/share-links` | any of `files:read`, `shares:user_write`, `storage:read`, `storage:admin` | Lists active public share links created by the current user or all if admin |
| `POST` | `/api/v1/share-links` | any of `files:write`, `shares:user_write`, `storage:admin` ⏱ | Generates a secure, temporary or password-protected public share link for a file or folder |
| `DELETE` | `/api/v1/share-links/{token}` | any of `files:write`, `shares:user_write`, `storage:admin` | Revokes and deletes an existing share link |
| `GET` | `/api/v1/shared/{token}` | public ⏱ | Public access endpoint for shared files and folders (no session needed) |
| `POST` | `/api/v1/shared/{token}` | public ⏱ | Same as the GET route, with the password in a form or JSON body instead of the URL (SEC-21) |
| `POST` | `/api/v1/shared/{token}/upload` | public ⏱ | A file sent through a send-me-files link (NFEAT-2): the body is the file, X-File-Name its name (URL-encoded), X-Share-Password the link's… |

### Files

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/desktop-sync` | any of `shares:read`, `storage:read`, `system:view` | Syncthing on this NAS: whether it is installed and connected, the reader's folders and computers |
| `POST` | `/api/v1/desktop-sync/computers` | any of `shares:user_write`, `files:write`, `storage:admin` | Adds the reader's computer and shares the folders they picked (only folders they may change) |
| `DELETE` | `/api/v1/desktop-sync/computers/{device_id}` | any of `shares:user_write`, `files:write`, `storage:admin` | Takes the reader's computer out of Syncthing; the files on both sides stay |
| `PUT` | `/api/v1/desktop-sync/computers/{device_id}/folders` | any of `shares:user_write`, `files:write`, `storage:admin` | Sets which of the reader's folders their computer syncs; a folder left out stops syncing to it (its files stay) |
| `POST` | `/api/v1/desktop-sync/connect` | `system:config` | Reads Syncthing's API key from its own settings and keeps it sealed |
| `POST` | `/api/v1/desktop-sync/disconnect` | `system:config` | Forgets Syncthing's key; its computers and folders stay |
| `GET` | `/api/v1/fs/versions` | any of `shares:read`, `shares:user_write`, `storage:read`, `storage:write`, `storage:admin` | The item's earlier versions, and what this person may do with them |
| `GET` | `/api/v1/fs/versions/available` | any of `shares:read`, `shares:user_write`, `storage:read`, `storage:write`, `storage:admin` | Whether the file or folder has earlier versions, and how many (FM-1), for "Earlier versions" in the menu; a folder's only for someone who… |
| `GET` | `/api/v1/fs/versions/download` | any of `shares:read`, `shares:user_write`, `storage:read`, `storage:write`, `storage:admin` | Download Version |
| `POST` | `/api/v1/fs/versions/restore` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Restores a copy beside the item (anyone who may write there), or replaces it (administrators, and each person in their own private folder… |
| `GET` | `/api/v1/watch/sessions` | any of `shares:read`, `storage:read`, `system:view` | The sessions this person hosts |
| `POST` | `/api/v1/watch/sessions` | any of `files:write`, `shares:user_write`, `storage:admin` | Starts watching a film together: the answer has the link to send (`link`, `/watch/#zwt_…`) |
| `DELETE` | `/api/v1/watch/sessions/{sid}` | any of `files:write`, `shares:user_write`, `storage:admin` | Ends the session for everyone; its link stops working |
| `GET` | `/api/v1/watch/sessions/{sid}` | any of `shares:read`, `storage:read`, `system:view` | One session the person hosts: people, chat, play state, the link and the outside switch |
| `PUT` | `/api/v1/watch/sessions/{sid}` | any of `files:write`, `shares:user_write`, `storage:admin` | Lets people outside join, through Tailscale Funnel (admins only, confirmed first: 428 until then) |
| `POST` | `/api/v1/watch/sessions/{sid}/chat` | any of `files:write`, `shares:user_write`, `storage:admin` | Says something in the session's chat (kept in memory while the session runs) |
| `POST` | `/api/v1/watch/sessions/{sid}/control` | any of `files:write`, `shares:user_write`, `storage:admin` | The host's play, pause and seek, and `tick` (where the host's player is) every few seconds |
| `GET` | `/api/v1/watch/sessions/{sid}/events` | any of `shares:read`, `storage:read`, `system:view` | The session's channel (Server-Sent Events): play state, people, chat, settings, the end |
| `POST` | `/api/v1/watch/sessions/{sid}/link` | any of `files:write`, `shares:user_write`, `storage:admin` | A new link: the old one stops working; people already watching stay |
| `DELETE` | `/api/v1/watch/sessions/{sid}/people/{pid}` | any of `files:write`, `shares:user_write`, `storage:admin` | Removes someone: their page stops at once and their browser can't join again with the link |

### Fleet

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/fleet` | `system:view` | This box, a waiting pairing code, and each paired box with its summary (asked at most once a minute) |
| `POST` | `/api/v1/fleet/pairing` | `system:config` | A pairing code (10 minutes, single use) for another box to type in, with this box's address |
| `POST` | `/api/v1/fleet/peer/buddy` | public ⏱ | A paired box asks for backup space; given only when this box's owner allowed it |
| `POST` | `/api/v1/fleet/peer/call` | public | A sealed message from a linked box; the answer is sealed too |
| `POST` | `/api/v1/fleet/peer/link` | public ⏱ | A paired box (its token) offers a sealed link; this box answers with its half |
| `POST` | `/api/v1/fleet/peer/pair` | public ⏱ | Another box pairs with this one, using the pairing code shown here |
| `GET` | `/api/v1/fleet/peer/summary` | public ⏱ | This box's summary for a paired box: name, version, storage, backups |
| `POST` | `/api/v1/fleet/peer/unpair` | public ⏱ | A paired box unpaired: this one forgets it too |
| `POST` | `/api/v1/fleet/peers` | `system:config` | Pairs with the box at that address using its code (confirmed first: 428 until then) |
| `DELETE` | `/api/v1/fleet/peers/{box_id}` | `system:config` | Unpairs; the other box is told and forgets this one too |
| `POST` | `/api/v1/fleet/peers/{box_id}/backup` | `system:config` | Asks that box for backup space and sets up an off-site backup of these folders there |
| `PUT` | `/api/v1/fleet/peers/{box_id}/offer` | `system:config` | Lets that box back up here (confirmed first when turned on) or stops new space being given |

### Hardware

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/hardware/helper` | `system:view` | Whether the helper runs and answers, and whether this box has the registers it serves |
| `PUT` | `/api/v1/hardware/helper` | `system:config` | Turns the helper on (confirmed first: 428 until then) or off |

### Helpers

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/helpers` | `users:read` | The helper accounts, the ones still running first |
| `POST` | `/api/v1/helpers` | `users:write` | Adds a helper: a sign-in name and a password made here, shown once; it stops working at the end |
| `POST` | `/api/v1/helpers/{user_id}/end` | `users:write` | Ends the helper's sign-in now; every session it has ends with it |
| `POST` | `/api/v1/helpers/{user_id}/more-time` | `users:write` | Gives more time: the helper's sign-in now ends `length` from now (at most 7 days) |

### High availability

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `DELETE` | `/api/v1/ha` | `system:config` | Forgets the other box and the copy kept of it, and tells it to forget this one when it can be reached |
| `GET` | `/api/v1/ha` | `system:config` | This box's part (first, second or none), the other box, how the last contact went, and the copy of the first NAS's people and settings th… |
| `GET` | `/api/v1/ha/apps` | `system:config` | The first NAS's apps as the second one was told: each with whether it can be added here (its folders are kept here) and how adding it went |
| `POST` | `/api/v1/ha/apps/{name}/add` | `system:config` | After a takeover: sets one of the first NAS's apps up on this box, with this box's copy of its folders, in the background |
| `POST` | `/api/v1/ha/check` | `system:config` | Asks the other box whether it is there |
| `POST` | `/api/v1/ha/code` | `system:config` | On the first NAS: a pairing key to type into the second one |
| `POST` | `/api/v1/ha/fetch` | `system:config` | On the second NAS: fetches the first one's people and settings now (it also does every night) |
| `GET` | `/api/v1/ha/folders` | `system:config` | On the second NAS: the first one's shared folders (asked now), and the ones chosen to be kept |
| `PUT` | `/api/v1/ha/folders` | `system:config` | On the second NAS: which of the first one's folders are kept in step |
| `POST` | `/api/v1/ha/pair` | `system:config` | On the second NAS: pairs with the first one, using the pairing key shown there |
| `POST` | `/api/v1/ha/peer/call` | public ⏱ | A sealed message from the paired box; the answer is sealed too |
| `POST` | `/api/v1/ha/peer/pair` | public ⏱ | The second NAS pairs with this one: it proves that it has the pairing key shown here |
| `POST` | `/api/v1/ha/take-back` | `system:config` | On a first NAS that holds its name back: it answers to it again, and the second one stops |
| `POST` | `/api/v1/ha/takeover` | `system:config` | On the second NAS: it takes the first one's people, their access to the kept folders, and its name, and restarts |

### Immich

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/immich` | signed in | Get Status |
| `DELETE` | `/api/v1/immich/me` | signed in | Disconnect Me |
| `PUT` | `/api/v1/immich/me` | signed in | Connect Me |
| `PUT` | `/api/v1/immich/phone` | signed in | Marks this person's phone as backing up to Immich (Getting started, B8) |
| `GET` | `/api/v1/immich/thumbnail/{asset_id}` | any of `shares:read`, `system:read` | Get Thumbnail |
| `PUT` | `/api/v1/immich/url` | any of `system:config`, `ai:manage` | Put Url |

### Install on a PC

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/netboot` | `system:config` | On or off, the edition, the home ports, Debian's files, the named PCs and their jobs; with service=1 also what the network starter saw (L… |
| `POST` | `/api/v1/netboot/disable` | `system:config` | Turns it off: every job stops and the network starter ends |
| `POST` | `/api/v1/netboot/enable` | `system:config` | Turns it on for one home port: Debian's dnsmasq-base and ipxe are installed and Debian's netboot files (about 55 MB) downloaded and check… |
| `POST` | `/api/v1/netboot/look` | `system:config` | Look for PCs for five minutes (on), or stop looking |
| `POST` | `/api/v1/netboot/machines` | `system:config` | Names a PC by its network card address (never this box's own, at most 32 PCs) |
| `DELETE` | `/api/v1/netboot/machines/{mid}` | `system:config` | Removes a PC that has no job running |
| `PATCH` | `/api/v1/netboot/machines/{mid}` | `system:config` | Renames a PC |
| `POST` | `/api/v1/netboot/machines/{mid}/arm` | `system:config` | Readies this PC for one start from the network (30 minutes) |
| `POST` | `/api/v1/netboot/machines/{mid}/stop` | `system:config` | Stops this PC's job at once |
| `GET` | `/api/v1/netboot/systems` | `system:config` | The catalog systems a PC can install over the network: whether each disc is in the ISO folder and passed its distribution's signature che… |
| `POST` | `/api/v1/netboot/systems/{cid}/check` | `system:config` | Checks a system's disc along its distribution's signed chain, in the background (one at a time): the signature by the distribution's own… |

### Integrations

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/integrations/home-assistant` | `system:config` | The broker settings (the password only as has_password) and how the last send went |
| `PUT` | `/api/v1/integrations/home-assistant` | `system:config` | Changes the settings; a password left out keeps the saved one, an empty one clears it |
| `POST` | `/api/v1/integrations/home-assistant/test` | `system:config` | Announces the sensors and sends their values now, to check the broker settings |

### Invites

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/invite/{token}` | public ⏱ | Public: whether an invite link is still valid, and for which role |
| `POST` | `/api/v1/invite/{token}/accept` | public ⏱ | Public: creates the account an invite allows, and the person's private folder |
| `GET` | `/api/v1/invites` | any of `users:read`, `users:write` | Get Invites |
| `POST` | `/api/v1/invites` | `users:write` | New Invite |
| `DELETE` | `/api/v1/invites/{invite_id}` | `users:write` | Revoke |

### Jobs

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/jobs` | signed in | Your running jobs and recent history; administrators see everyone's and system jobs (the main administrator's own scripts only they see) |
| `GET` | `/api/v1/jobs/coming-up` | signed in | The household's scheduled work with its next run: backups, snapshots, drive tests, the storage check and Kib's reading, and the main admi… |
| `POST` | `/api/v1/jobs/history/clear` | signed in | Clears your finished jobs from the Recent list; administrators clear everyone's |
| `POST` | `/api/v1/jobs/{job_id}/cancel` | signed in | Cancel Job |
| `POST` | `/api/v1/jobs/{job_id}/dismiss` | signed in | Removes one finished job (a failed one after a look) from your list; administrators any |
| `POST` | `/api/v1/jobs/{job_id}/pause` | signed in | Holds a running job where it is: backups, the thumbnail and face passes, and a scrub where its file system keeps the place |
| `POST` | `/api/v1/jobs/{job_id}/resume` | signed in | Lets a paused job go on from where it was |
| `POST` | `/api/v1/jobs/{job_id}/retry-skipped` | signed in | Starts a job for only what a partly done backup or app update left out (Files' copies and moves are sent again through Files' own transfe… |
| `POST` | `/api/v1/jobs/{job_id}/start-now` | signed in | Starts a run that waits for sleeping drives at once: its drives wake for it |

### LDAP

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/auth/ldap/settings` | any of `users:write`, `system:config` | Ldap Settings |
| `PUT` | `/api/v1/auth/ldap/settings` | `system:config` | Ldap Save Settings |
| `POST` | `/api/v1/auth/ldap/test` | any of `users:write`, `system:config` | Ldap Test |

### MCP

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/mcp` | signed in | Mcp No Stream |
| `POST` | `/api/v1/mcp` | signed in | Mcp Endpoint |

### Media

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `DELETE` | `/api/v1/media/icloud` | `storage:write` | Forgets the Apple session; the photos already downloaded stay |
| `GET` | `/api/v1/media/icloud` | `storage:read` | Whether this NAS user is signed in to iCloud, waits for a code, or is downloading |
| `POST` | `/api/v1/media/icloud/code` | `storage:write` | The code Apple sent to the person's devices |
| `POST` | `/api/v1/media/icloud/download` | `storage:write` | Downloads every photo not brought home before into the folder, as a job (see /api/jobs) |
| `POST` | `/api/v1/media/icloud/sign-in` | `storage:write` | Signs in with an Apple ID; the password is used for this sign-in only and never kept |
| `POST` | `/api/v1/media/photo-import` | `storage:write` | Starts the import as a job (see /api/jobs); the export is only read |
| `GET` | `/api/v1/media/photo-import/inspect` | `storage:read` | Which export this is (Google Takeout, iCloud or plain folder), how many photos and videos it holds and where they would go |

### Media player

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/media/continue` | any of `shares:read`, `storage:read`, `system:view` | What this person started and has not finished, newest first, only files they can still open (checked by the share rules, without touching… |
| `GET` | `/api/v1/media/next` | any of `shares:read`, `storage:read`, `system:view` | The next episode (SxxEyy, across season folders), else the next video in the folder; {"next": null} at the end |
| `GET` | `/api/v1/media/online` | any of `shares:read`, `storage:read`, `system:view` | This person's TMDb and OpenSubtitles switches; keys are only said to be set |
| `PUT` | `/api/v1/media/online` | any of `shares:read`, `storage:read`, `system:view` | Turns TMDb or OpenSubtitles on or off for this person and keeps their key (sealed) |
| `POST` | `/api/v1/media/online/lookup` | any of `shares:read`, `storage:read`, `system:view` | Looks the video up on TMDb now (for a person with TMDb on) and returns what was found |
| `GET` | `/api/v1/media/progress` | any of `shares:read`, `storage:read`, `system:view` | Where this person stopped in the file ({position: 0} when never played); a renamed or moved file keeps its place (it is known by its cont… |
| `PUT` | `/api/v1/media/progress` | any of `shares:read`, `storage:read`, `system:view` | Keeps where this person is in the file; past 92% of the length it counts as finished |
| `GET` | `/api/v1/media/progress/folder` | any of `shares:read`, `storage:read`, `system:view` | This person's places in the files directly inside a folder, for the marks on video thumbnails ({items: [{path, position, duration, finish… |

### Media pools

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/storage/media-pools` | any of `storage:read`, `system:view` | The media pools, each with its drives, when the safety copy last matched the files, how many files are not protected yet, the scrub's age… |
| `POST` | `/api/v1/storage/media-pools` | `storage:admin` | Makes a media pool: erases the drives, so the name is typed again and the password asked |
| `POST` | `/api/v1/storage/media-pools/plan` | `storage:admin` | What the sheet says before anything is made: the space the drives give and what is wrong |
| `POST` | `/api/v1/storage/media-pools/{name}/hold` | `storage:admin` | A held sync: "Look first" lists what would be removed (the sync stays held); "Sync anyway" asks the password and runs the sync whatever i… |
| `POST` | `/api/v1/storage/media-pools/{name}/remove` | `storage:admin` | Remove pool, files kept: the pool's name is typed again and the password asked |
| `POST` | `/api/v1/storage/media-pools/{name}/replace` | `storage:admin` | Replace a failed drive: the new drive is erased and mounted in its place, then its files are rebuilt from the safety copy and checked, sh… |
| `POST` | `/api/v1/storage/media-pools/{name}/run` | `storage:admin` | Protect now (a sync, held like the nightly one when too much would be removed), look for changed files (diff), or check a share of the sa… |
| `PUT` | `/api/v1/storage/media-pools/{name}/schedule` | `storage:admin` | When the nightly sync runs (the household's time) and on which day the weekly scrub follows it |

### Metrics

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/metrics` | `system:view` | Prometheus exposition format for Kiboto telemetry |
| `GET` | `/api/v1/metrics/memory` | `system:view` | The backend's resident memory every 10 minutes, and its growth per run between restarts |
| `GET` | `/api/v1/metrics/memory/breakdown` | `system:config` | What the backend holds now: Python objects by type and, while tracing, the lines that allocated most |
| `POST` | `/api/v1/metrics/memory/tracing` | `system:config` | Turns allocation tracing on or off (it costs memory and time while on) |
| `GET` | `/api/v1/metrics/network-topology` | `system:view` | Network topology metrics and switch status |
| `GET` | `/api/v1/metrics/requests` | `system:view` | The busiest API routes: requests, errors and latency (ARCH-10) |

### Monitor

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/monitor/alert-levels` | `system:view` | Each reading's own alert levels (later-monitor): its switch, warning and critical levels, the minutes it must stay past one, and Kiboto's… |
| `PUT` | `/api/v1/monitor/alert-levels` | `system:config` | Keeps an administrator's alert levels; `reset` turns every reading off with Kiboto's levels |
| `GET` | `/api/v1/monitor/drive-wakes` | `system:view` | Returns passively observed drive standby-to-active wake history without waking any drive |
| `GET` | `/api/v1/monitor/network` | `system:view` | Returns zero-wake per-interface network rates/link states and kernel TCP/UDP socket health |
| `GET` | `/api/v1/monitor/storage-io` | `system:view` | Samples `/proc/diskstats` and ZFS ARC without waking sleeping drives |
| `GET` | `/api/v1/monitor/summary` | `system:view` | Returns live Monitor summary: capabilities, stats snapshot, CPU breakdown, PSI pressure, disk I/O, and ZFS ARC |

### Music

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/music/albums` | any of `shares:read`, `storage:read`, `system:view` | Paginated albums list from SQLite View |
| `GET` | `/api/v1/music/albums/{album_id}` | any of `shares:read`, `storage:read`, `system:view` | Single album details and ordered tracks |
| `GET` | `/api/v1/music/artists` | any of `shares:read`, `storage:read`, `system:view` | Paginated visible artists list |
| `GET` | `/api/v1/music/artists/{artist_id}` | any of `shares:read`, `storage:read`, `system:view` | Single artist details with albums, top tracks, and similar tracks |
| `GET` | `/api/v1/music/browse` | any of `shares:read`, `storage:read`, `system:view` | Home overview: recently added, recently played, most played, starred tracks, genres, counts |
| `GET` | `/api/v1/music/cover/{cover_id}` | any of `shares:read`, `storage:read`, `system:view` | RBAC-checked cached album art with ETag/304 and zero-wake cache hits |
| `GET` | `/api/v1/music/own` | any of `shares:read`, `storage:read`, `system:view` | Kiboto's own music server: whether it is on, what a player is given, and the person's own music phone passwords (names, when and from whe… |
| `PUT` | `/api/v1/music/own` | `system:config` | Turns the household's own music server on (it then looks through the Music folders) or off (/rest/ answers 404; the phone passwords stay… |
| `PUT` | `/api/v1/music/own/conversions` | `system:config` | How much of the converted songs Kiboto keeps on the system disk (2 GB unless an administrator chooses less); the least recently played go… |
| `PUT` | `/api/v1/music/own/extras` | any of `shares:read`, `storage:read`, `system:view` | The person's own online extras: artist and album notes from MusicBrainz, missing album covers from the Cover Art Archive and lyrics from… |
| `POST` | `/api/v1/music/own/folders` | `system:config` | Adds a shared folder, or a folder inside one, to the library (never a private folder, a link, the system's folders or one already in it),… |
| `PUT` | `/api/v1/music/own/format` | any of `shares:read`, `storage:read`, `system:view` | The person's own format for converted songs, used when a player asks for a lower bit rate but names no format: MP3 (empty, every player p… |
| `PUT` | `/api/v1/music/own/home` | any of `shares:read`, `storage:read`, `system:view` | The person's own Music folder (a folder named Music in their private folder) in their library, or not (off for everyone until they turn i… |
| `GET` | `/api/v1/music/own/import` | `system:config` | Where Navidrome's data is (or why it is not there), whether an import runs, and the last result |
| `POST` | `/api/v1/music/own/import` | `system:config` | Brings over what the installed Navidrome kept for each person of the same name: playlists, stars, play counts and ratings, songs matched… |
| `POST` | `/api/v1/music/own/keys` | any of `shares:read`, `storage:read`, `system:view` | A music key for one player that signs in with an API key (OpenSubsonic): the key alone opens the songs the person may hear, at /rest/ and… |
| `DELETE` | `/api/v1/music/own/keys/{token_id}` | any of `shares:read`, `storage:read`, `system:view` | Removes one of the person's music keys: that player stops at its next try |
| `GET` | `/api/v1/music/own/kids` | `users:write` | Which kids hear no song tagged explicit (off for each kid until an adult turns it on) |
| `PUT` | `/api/v1/music/own/kids/{user_id}` | `users:write` | Turns a kid's Hide explicit on or off: on, their library, search, lists and players' answers leave out every song tagged explicit, and su… |
| `POST` | `/api/v1/music/own/passwords` | any of `shares:read`, `storage:read`, `system:view` | A music phone password for one player: it opens the songs of the Music folders the person may open, at /rest/ and nothing else |
| `DELETE` | `/api/v1/music/own/passwords/{token_id}` | any of `shares:read`, `storage:read`, `system:view` | Removes one of the person's music phone passwords: that player stops at its next try |
| `PUT` | `/api/v1/music/own/playlists/{playlist_id}` | any of `shares:read`, `storage:read`, `system:view` | Shares one of the person's own playlists with the household, or stops sharing it (each playlist is off until its owner shares it) |
| `POST` | `/api/v1/music/own/scan` | `system:config` | Looks through the Music folders now (those on sleeping drives wait for a later scan) |
| `GET` | `/api/v1/music/phone` | any of `shares:read`, `storage:read`, `system:view` | Music on your phone: whether Navidrome is installed and connected, its address at home, and (for administrators) which adults use it |
| `POST` | `/api/v1/music/phone/connect` | `system:config` | Makes Kiboto's own Navidrome account with an administrator's one-time sign-in (that administrator is made first while Navidrome has none)… |
| `POST` | `/api/v1/music/phone/disconnect` | `system:config` | Forgets Kiboto's Navidrome account; people's Navidrome accounts stay as they are |
| `GET` | `/api/v1/music/phone/me` | any of `shares:read`, `storage:read`, `system:view` | My account › Music: whether you use Music on your phone, your name there and its address at home |
| `PUT` | `/api/v1/music/phone/me` | any of `shares:read`, `storage:read`, `system:view` | Turns Music on your phone on or off for yourself (adults) |
| `POST` | `/api/v1/music/phone/me/password` | any of `shares:read`, `storage:read`, `system:view` | Sets your own Navidrome password for phone players; Kiboto neither keeps nor shows it |
| `GET` | `/api/v1/music/playlists` | any of `shares:read`, `storage:read`, `system:view` | List the user's playlists and household shared playlists (RBAC-filtered) |
| `POST` | `/api/v1/music/playlists` | any of `shares:read`, `storage:read`, `system:view` | Create a new playlist owned by the signed-in user |
| `DELETE` | `/api/v1/music/playlists/{playlist_id}` | any of `shares:read`, `storage:read`, `system:view` | Delete a playlist owned by the signed-in user |
| `GET` | `/api/v1/music/playlists/{playlist_id}` | any of `shares:read`, `storage:read`, `system:view` | Get a single playlist and its visible tracks |
| `PUT` | `/api/v1/music/playlists/{playlist_id}` | any of `shares:read`, `storage:read`, `system:view` | Update a playlist owned by the signed-in user (name, comment, tracks, sharing) |
| `GET` | `/api/v1/music/search` | any of `shares:read`, `storage:read`, `system:view` | FTS5-backed zero-wake search across artists, albums, and tracks |
| `GET` | `/api/v1/music/status` | any of `shares:read`, `storage:read`, `system:view` | Zero-wake status of the Music library for the signed-in user (SQLite & config only) |
| `POST` | `/api/v1/music/track/{track_id}/cast` | any of `shares:read`, `storage:read`, `system:view` | Send a readable track to a discovered Cast speaker or TV via cast_session.start |
| `GET` | `/api/v1/music/track/{track_id}/lyrics` | any of `shares:read`, `storage:read`, `system:view` | Synced LRC and plain lyrics from LRCLIB (when online extras are enabled for this user) |
| `POST` | `/api/v1/music/track/{track_id}/scrobble` | any of `shares:read`, `storage:read`, `system:view` | Record a track play or now-playing state |
| `POST` | `/api/v1/music/track/{track_id}/star` | any of `shares:read`, `storage:read`, `system:view` | Star or unstar a track (or toggle when body.starred is omitted) |
| `GET` | `/api/v1/music/track/{track_id}/stream` | any of `shares:read`, `storage:read`, `system:view` ⏱ | RBAC-checked audio stream with HTTP Range/206 support and optional transcoding |
| `GET` | `/api/v1/music/tracks` | any of `shares:read`, `storage:read`, `system:view` | Paginated tracks by filter (all, starred, recent, genre, random) |

### Network

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/fs/shared/join/{token}` | public ⏱ | The invite page a family member opens: get the Tailscale app, sign in, accept (public; the token is the credential) |
| `GET` | `/api/v1/fs/shared/join/{token}/state` | public ⏱ | Whether the invite was accepted yet (the page asks every few seconds) |
| `GET` | `/api/v1/network/family-access` | `system:config` | Who was invited, who joined and who is online; whether a Tailscale API key is kept and how long it lasts |
| `POST` | `/api/v1/network/family-access/invites` | `system:config` | A single-use invite to reach this NAS (and nothing else) from anywhere (confirmed first: 428 until then) |
| `DELETE` | `/api/v1/network/family-access/invites/{user_id}` | `system:config` | Withdraws the person's invite; for one already accepted, says where to remove the share in Tailscale |
| `DELETE` | `/api/v1/network/family-access/key` | `system:config` | Forgets the Tailscale API key; invites already made keep working |
| `PUT` | `/api/v1/network/family-access/key` | `system:config` | Checks a Tailscale API access key against this machine, then keeps it sealed |
| `GET` | `/api/v1/network/family-portal` | `system:view` | Get Portal |
| `PUT` | `/api/v1/network/family-portal` | `system:config` | On (confirmed first: 428 until then) publishes /portal through Funnel; off takes it down |
| `PUT` | `/api/v1/network/family-portal/people/{user_id}` | `system:config` | Put Person |
| `DELETE` | `/api/v1/network/family-portal/people/{user_id}/invite` | `system:config` | Delete Invite |
| `POST` | `/api/v1/network/family-portal/people/{user_id}/invite` | `system:config` | A single-use join link (7 days) |
| `GET` | `/api/v1/network/nas-name` | `system:view` | Whether the NAS answers to <name>.local, the name, the older names that still answer and the web address |
| `PUT` | `/api/v1/network/nas-name` | `system:config` | Turns the name on or off or changes it; the previous name keeps answering |
| `GET` | `/api/v1/network/public-apps` | `system:view` | The apps on the internet (each behind Kiboto's sign-in), the Funnel ports still free and the apps that could go (RES-6) |
| `POST` | `/api/v1/network/public-apps` | `system:config` | Puts one app on the internet behind Kiboto's sign-in (confirmed first: 428 until then): the sign-in gate first, then Funnel to the gate |
| `DELETE` | `/api/v1/network/public-apps/{funnel_port}` | `system:config` | Takes the app on that Funnel port off the internet; it goes back to what it was before |
| `GET` | `/api/v1/network/public-links` | `system:view` | Whether share links work from the internet, their address, and a Tailscale approval to open |
| `PUT` | `/api/v1/network/public-links` | `system:config` | Turns public share links on (confirmed first: 428 until then) or off |
| `POST` | `/api/v1/network/public-links/close-port` | `system:config` | Takes the share links' port off the internet with everything it carries there, or a port that publishes Kiboto's own page |
| `PUT` | `/api/v1/network/short-address` | `system:config` | Kiboto OS: this machine's name opens Kiboto without a number behind it, on or off, from the home network and the tailnet only |

### Network & Switching

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `DELETE` | `/api/v1/network/bond/{bond_name}` | `system:config` | Take a bond apart: only on a host Kiboto manages (409 not_on_this_host elsewhere) |
| `GET` | `/api/v1/network/bond/{bond_name}` | any of `system:view`, `system:config` | Retrieve configuration, operational mode, active slave, and candidates for a bonding group |
| `POST` | `/api/v1/network/bond/{bond_name}` | `system:config` | Change a bond: only on a host Kiboto manages (409 not_on_this_host elsewhere) |
| `GET` | `/api/v1/network/bridge/{br_name}` | any of `system:view`, `system:config` | Retrieve configuration, STP state, forward delay, and members for a virtual bridge |
| `POST` | `/api/v1/network/bridge/{br_name}` | `system:config` | Change a bridge: only on a host Kiboto manages (409 not_on_this_host elsewhere) |
| `GET` | `/api/v1/network/capabilities` | any of `system:view`, `system:config` | What Kiboto may change on this host's network, and where the host's own settings are |
| `GET` | `/api/v1/network/ddns` | `system:view` | Get Ddns |
| `PUT` | `/api/v1/network/ddns` | `system:config` | Put Ddns |
| `POST` | `/api/v1/network/ddns/update` | `system:config` | Update Ddns Now |
| `GET` | `/api/v1/network/diagnostics/bonds` | any of `system:view`, `system:config` | Returns read-only NIC bond slave health, Linux bridges, and 802.1Q VLAN configuration |
| `POST` | `/api/v1/network/diagnostics/dns` | `system:config` | Resolves a hostname to IPv4/IPv6 addresses and measures DNS lookup latency |
| `GET` | `/api/v1/network/diagnostics/ethtool` | any of `system:view`, `system:config` | Returns read-only NIC driver firmware, offload flags (TSO/GSO/GRO), and RX/TX ring buffers |
| `GET` | `/api/v1/network/diagnostics/interfaces` | any of `system:view`, `system:config` | Returns per-NIC link state, speed, MTU, traffic totals, and error/drop counters |
| `GET` | `/api/v1/network/diagnostics/listening-ports` | `system:config` | Returns open listening TCP/UDP ports, bind addresses, exposure level, and owning processes |
| `GET` | `/api/v1/network/diagnostics/neighbors` | any of `system:view`, `system:config` | Returns kernel IPv4/IPv6 routing table (`ip -j route`) and ARP/NDP LAN neighbors (`ip -j neigh`) |
| `POST` | `/api/v1/network/diagnostics/ping` | `system:config` | Runs a bounded 1-5 packet ICMP ping probe against a validated hostname or IP |
| `GET` | `/api/v1/network/diagnostics/sockets` | any of `system:view`, `system:config` | Returns kernel TCP/UDP socket state counts and connection health advisories from `/proc/net` |
| `GET` | `/api/v1/network/diagnostics/softnet` | any of `system:view`, `system:config` | Returns per-CPU SoftIRQ network drop stats and Netfilter conntrack table utilization |
| `POST` | `/api/v1/network/docker/create` | `containers:manage` | Create a new Docker bridge or custom network |
| `DELETE` | `/api/v1/network/docker/{net_id_or_name}` | `containers:manage` | Delete a custom Docker network |
| `GET` | `/api/v1/network/exposure` | `system:view` | What reaches this NAS from outside, read from the live settings: off, private (Tailscale or NetBird) or public (what Funnel publishes), w… |
| `GET` | `/api/v1/network/headscale` | `system:view` | Kiboto's own remote access server (Headscale), off by default; its name, certificate and errors only for someone who may change settings |
| `POST` | `/api/v1/network/headscale/back` | `system:config` ⏱ | Back to the Tailscale sign-in kept when this NAS joined its own server (one tap, seconds) |
| `GET` | `/api/v1/network/headscale/checks` | `system:config` ⏱ | Each check this NAS makes by itself for the router step, with a verdict (ok, warn, fail, skip): the server answers here, the firewall, ot… |
| `GET` | `/api/v1/network/headscale/devices` | signed in | Your devices on this NAS's own private network (while its server is on), each with when it was last seen, and whether you may add one you… |
| `POST` | `/api/v1/network/headscale/devices/add` | signed in ⏱ | Opens Add a device for 15 minutes: the server's address and a single-use key for one device, shown only in this answer |
| `POST` | `/api/v1/network/headscale/devices/close` | signed in | Closes Add a device: its key, if unused, stops working at once |
| `GET` | `/api/v1/network/headscale/devices/people/{user_id}` | `system:config` | A person's devices, for an administrator (People), with why the server refused the last access rules Kiboto wrote, if it did |
| `POST` | `/api/v1/network/headscale/devices/register` | signed in ⏱ | A device that signs in on a web page (iPhone, Apple TV) joins as this person's: paste the link it showed while Add a device is open |
| `POST` | `/api/v1/network/headscale/devices/remove` | signed in ⏱ | Removes one device, or every device of the person (all): it must be added again to come back |
| `GET` | `/api/v1/network/headscale/join` | `system:config` | Whether this NAS is on its own server's network, how Tailscale runs here, the Tailscale sign-in it can go back to, and what stops while i… |
| `POST` | `/api/v1/network/headscale/join` | `system:config` ⏱ | Puts this NAS on its own server's network as a tagged device |
| `POST` | `/api/v1/network/headscale/off` | `system:config` | Closes the firewall to the server, then stops it; its devices and keys are kept for next time |
| `GET` | `/api/v1/network/headscale/offer` | `system:config` | The names devices have on the private network (MagicDNS), and the two switches for administrators: the home network through this NAS and… |
| `POST` | `/api/v1/network/headscale/offer` | `system:config` ⏱ | Turns the home network and/or the home internet on or off, for administrators' devices only |
| `POST` | `/api/v1/network/headscale/on` | `system:config` | Turns the server on: a certificate for the Dynamic DNS name, then its container |
| `POST` | `/api/v1/network/headscale/outside` | `system:config` | Lets the internet reach the server's two ports in Kiboto's firewall (or stops it) |
| `GET` | `/api/v1/network/headscale/port-test` | `system:config` | What the phone test needs (the server's name and ports) and its last result, kept a day |
| `POST` | `/api/v1/network/headscale/port-test` | `system:config` ⏱ | The phone test's result, sent by the phone once it is home again |
| `POST` | `/api/v1/network/headscale/upgrade` | `system:config` ⏱ | Moves the server to the Headscale version this Kiboto pins |
| `POST` | `/api/v1/network/host/apply` | `system:config` | Change the host's address: only on a host Kiboto manages (409 not_on_this_host elsewhere) |
| `POST` | `/api/v1/network/host/bridge` | `system:config` | On a machine set up for Kiboto: puts the main port into the bridge virtual machines join, or takes it away |
| `GET` | `/api/v1/network/host/config` | any of `system:view`, `system:config` | Retrieve host IP assignment mode, primary interface, netmask, gateway, and DNS servers |
| `POST` | `/api/v1/network/host/confirm` | `system:config` | Keep a trial address: only on a host Kiboto manages (409 not_on_this_host elsewhere) |
| `POST` | `/api/v1/network/host/keep` | public | Keeps a trial address from the machine's new address, where nobody is signed in yet: the trial's own key, which only the link shown to th… |
| `POST` | `/api/v1/network/host/revert` | `system:config` | Go back from a trial address: only on a host Kiboto manages (409 not_on_this_host elsewhere) |
| `GET` | `/api/v1/network/https` | `system:view` | Get Https |
| `PUT` | `/api/v1/network/https` | `system:config` | On or off |
| `PUT` | `/api/v1/network/https/builtin` | `system:config` | Whether plain requests from other machines are sent on to https:// (HTTPS itself stays on) |
| `GET` | `/api/v1/network/https/ca` | signed in | This machine's certificate authority, to trust on a device ("Trust this NAS on your devices") |
| `POST` | `/api/v1/network/https/certificate` | `system:config` | Asks Let's Encrypt now (about a minute: the DNS record needs time to spread) |
| `GET` | `/api/v1/network/mesh-vpn` | `system:view` | Retrieves Zero-Trust Mesh VPN telemetry and status for Tailscale and WireGuard |
| `POST` | `/api/v1/network/mesh-vpn/tailscale/reauth` | `system:config` | Forces node re-authentication before node key expiration |
| `POST` | `/api/v1/network/mesh-vpn/tailscale/set-exit-node` | `system:config` | Enables or disables advertising this NAS as a Tailscale Exit Node |
| `POST` | `/api/v1/network/mesh-vpn/tailscale/set-routes` | `system:config` | Advertises or withdraws subnet routes on the Tailscale network |
| `GET` | `/api/v1/network/port/{iface_name}` | any of `system:view`, `system:config` | Retrieve configuration, live capabilities, and alias for a specific interface |
| `POST` | `/api/v1/network/port/{iface_name}` | `system:config` | A port's nickname (always), or its packet size, speed or Wake-on-LAN (only on a host Kiboto manages; 409 not_on_this_host elsewhere) |
| `GET` | `/api/v1/network/ports/listening` | any of `system:config`, `system:read` | Returns active listening TCP and UDP ports and mapped container services |
| `GET` | `/api/v1/network/remote-access` | `system:view` | Use from anywhere (COMP-01): tailnet state, sign-in link, and the addresses to open |
| `POST` | `/api/v1/network/remote-access/connect` | `system:config` | Joins Tailscale, or a Headscale server; answers with the sign-in link when one is needed |
| `POST` | `/api/v1/network/remote-access/disconnect` | `system:config` | Post Remote Access Disconnect |
| `GET` | `/api/v1/network/remote-access/netbird` | `system:view` | NetBird's state (SET-16N); the address and devices only for someone who may change settings |
| `POST` | `/api/v1/network/remote-access/netbird/connect` | `system:config` | Joins NetBird with a setup key; asks first before its container is put on the host's network |
| `POST` | `/api/v1/network/remote-access/netbird/disconnect` | `system:config` | Leaves NetBird; the container and its sign-in stay for next time |
| `POST` | `/api/v1/network/remote-access/publish` | `system:config` | HTTPS addresses in the tailnet for Kiboto and Immich |
| `GET` | `/api/v1/network/snmp` | `system:view` | Get Snmp |
| `PUT` | `/api/v1/network/snmp` | `system:config` | Saves the settings; turning the agent on is confirmed first (428 until then): it opens a port on the home network |
| `GET` | `/api/v1/network/speedtest/download` | signed in | `mb` megabytes of random bytes; the browser times how fast they arrive and may stop early |
| `GET` | `/api/v1/network/speedtest/internet` | `system:config` | Whether the internet speed test is turned on (Security -> Checks that use the internet), and the last result |
| `POST` | `/api/v1/network/speedtest/internet` | `system:config` | Measures the home's internet line against Cloudflare's speed test |
| `GET` | `/api/v1/network/speedtest/ping` | signed in | A small answer to time (the delay to the NAS and back) |
| `POST` | `/api/v1/network/speedtest/upload` | signed in | Reads what the browser sends and throws it away (the usual body limit applies) |
| `GET` | `/api/v1/network/topology` | any of `system:view`, `system:config` | Retrieve full host network topology, physical NICs, bridges, bonds, and Docker networks |
| `POST` | `/api/v1/network/vlan/create` | `system:config` | Add a VLAN: only on a host Kiboto manages (409 not_on_this_host elsewhere) |
| `DELETE` | `/api/v1/network/vlan/{vlan_iface}` | `system:config` | Remove a VLAN: only on a host Kiboto manages (409 not_on_this_host elsewhere) |
| `GET` | `/api/v1/network/vlans` | any of `system:view`, `system:config` | list all active and configured 802.1Q VLAN sub-interfaces |
| `GET` | `/api/v1/network/zero-vpn/plan` | `system:view` | Guided preflight plan for zero-VPN family remote access (Tailscale Funnel & Cloudflare Tunnel) |

### Notes

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/notes` | any of `system:config`, `shares:user_write` | Creates a new note in a personal or shared Household notebook |
| `DELETE` | `/api/v1/notes/deleted` | any of `system:config`, `shares:user_write` | Permanently empties Recently Deleted for the caller's editable notes |
| `GET` | `/api/v1/notes/deleted` | signed in | Lists 30-day Recently Deleted notes recoverable by the signed-in person |
| `DELETE` | `/api/v1/notes/deleted/{note_id}` | any of `system:config`, `shares:user_write` | Permanently purges one note from Recently Deleted |
| `POST` | `/api/v1/notes/deleted/{note_id}/restore` | any of `system:config`, `shares:user_write` | Restores a soft-deleted note from Recently Deleted |
| `GET` | `/api/v1/notes/export.zip` | signed in | Exports all active readable notes as a structured `.zip` archive of `.md` files |
| `GET` | `/api/v1/notes/images/{asset_id}` | signed in | Serves a sanitized WebP inline note image (ACL-checked, ETag/304, nosniff, CSP none) |
| `POST` | `/api/v1/notes/import` | any of `system:config`, `shares:user_write` | Imports up to 50 `.md`/`.markdown`/`.txt` files via multipart/form-data into a writable notebook |
| `POST` | `/api/v1/notes/locked/{notebook_id}/close` | signed in | Locks an open notebook again now |
| `GET` | `/api/v1/notes/locked/{notebook_id}/export.zip` | signed in | The open notebook's notes as .md files in a .zip, readable without the passphrase |
| `GET` | `/api/v1/notes/locked/{notebook_id}/images/{asset_id}` | signed in | Decrypts and serves an inline image of an open locked notebook (never cached) |
| `POST` | `/api/v1/notes/locked/{notebook_id}/lock` | any of `system:config`, `shares:user_write` ⏱ | Locks one of your own notebooks with a passphrase |
| `GET` | `/api/v1/notes/locked/{notebook_id}/notes` | signed in | The notes of an open locked notebook (423 while it is locked) |
| `POST` | `/api/v1/notes/locked/{notebook_id}/notes` | any of `system:config`, `shares:user_write` | Writes a new note into an open locked notebook |
| `DELETE` | `/api/v1/notes/locked/{notebook_id}/notes/{note_id}` | any of `system:config`, `shares:user_write` | Deletes a note of an open locked notebook for good (it does not go to Recently Deleted) |
| `GET` | `/api/v1/notes/locked/{notebook_id}/notes/{note_id}` | signed in | One note of an open locked notebook |
| `PUT` | `/api/v1/notes/locked/{notebook_id}/notes/{note_id}` | any of `system:config`, `shares:user_write` | Saves a note of an open locked notebook |
| `POST` | `/api/v1/notes/locked/{notebook_id}/notes/{note_id}/checklist` | any of `system:config`, `shares:user_write` | Ticks or clears one checklist line of a locked note |
| `POST` | `/api/v1/notes/locked/{notebook_id}/notes/{note_id}/checklist/bulk` | any of `system:config`, `shares:user_write` | Ticks, clears or removes the done lines of a locked note's checklist |
| `GET` | `/api/v1/notes/locked/{notebook_id}/notes/{note_id}/export.md` | signed in | One note of an open locked notebook as a Markdown file |
| `GET` | `/api/v1/notes/locked/{notebook_id}/notes/{note_id}/images` | signed in | Lists inline images attached to a note in an open locked notebook |
| `POST` | `/api/v1/notes/locked/{notebook_id}/notes/{note_id}/images` | any of `system:config`, `shares:user_write` | Uploads, sanitizes, and AES-GCM-encrypts an inline image for a note in an open locked notebook |
| `DELETE` | `/api/v1/notes/locked/{notebook_id}/notes/{note_id}/images/{asset_id}` | any of `system:config`, `shares:user_write` | Permanently deletes an encrypted inline image from a note in an open locked notebook |
| `POST` | `/api/v1/notes/locked/{notebook_id}/open` | signed in ⏱ | Opens a locked notebook for 15 minutes in this sign-in |
| `POST` | `/api/v1/notes/locked/{notebook_id}/remove` | any of `system:config`, `shares:user_write` ⏱ | Takes the lock off with the passphrase: the notes become plain notes again |
| `POST` | `/api/v1/notes/notebooks` | any of `system:config`, `shares:user_write` | Creates a personal (`My Notes`) or shared (`Household`) notebook |
| `DELETE` | `/api/v1/notes/notebooks/{notebook_id}` | any of `system:config`, `shares:user_write` | Deletes a notebook and moves its notes to 30-day Recently Deleted |
| `PUT` | `/api/v1/notes/notebooks/{notebook_id}` | any of `system:config`, `shares:user_write` | Renames an existing notebook |
| `GET` | `/api/v1/notes/notebooks/{notebook_id}/export.zip` | signed in | Exports all active notes in a readable notebook as a `.zip` archive of `.md` files |
| `PUT` | `/api/v1/notes/notebooks/{notebook_id}/mirror` | any of `system:config`, `shares:user_write` | Configures optional `.md` folder mirroring for a notebook (validated share subfolder) |
| `POST` | `/api/v1/notes/notebooks/{notebook_id}/mirror/sync` | any of `system:config`, `shares:user_write` | Explicitly mirrors all active notes in a notebook as `.md` files into its configured folder |
| `GET` | `/api/v1/notes/overview` | signed in | Returns notebooks, filtered/searched notes, tag counts, trash counts, and role capabilities |
| `GET` | `/api/v1/notes/templates` | signed in | Lists personal and shared Household note templates readable by the signed-in person |
| `POST` | `/api/v1/notes/templates` | any of `system:config`, `shares:user_write` | Creates a reusable personal or Household note template (kids 403 on Household) |
| `DELETE` | `/api/v1/notes/templates/{template_id}` | any of `system:config`, `shares:user_write` | Deletes a reusable note template |
| `DELETE` | `/api/v1/notes/{note_id}` | any of `system:config`, `shares:user_write` | Soft-deletes a note into 30-day Recently Deleted |
| `GET` | `/api/v1/notes/{note_id}` | signed in | Fetches a single active note if the caller is permitted to read it |
| `PUT` | `/api/v1/notes/{note_id}` | any of `system:config`, `shares:user_write` | Updates a note, recording a revision snapshot on meaningful changes |
| `POST` | `/api/v1/notes/{note_id}/checklist` | any of `system:config`, `shares:user_write` | Toggles a Markdown checklist line (`- [ ]` <-> `- [x]`) directly |
| `POST` | `/api/v1/notes/{note_id}/checklist/bulk` | any of `system:config`, `shares:user_write` | Applies a fence-safe bulk checklist transform (saving a revision snapshot first) |
| `POST` | `/api/v1/notes/{note_id}/duplicate` | any of `system:config`, `shares:user_write` | Duplicates a readable note (read-only Household notes copy into the caller's personal notebook) |
| `GET` | `/api/v1/notes/{note_id}/export.md` | signed in | Exports a single note as a Markdown `.md` file download |
| `GET` | `/api/v1/notes/{note_id}/images` | signed in | Lists inline image assets attached to a readable note |
| `POST` | `/api/v1/notes/{note_id}/images` | any of `system:config`, `shares:user_write` | Uploads, sanitizes (EXIF-stripped WebP), and attaches an inline image to a note |
| `DELETE` | `/api/v1/notes/{note_id}/images/{asset_id}` | any of `system:config`, `shares:user_write` | Deletes an inline image attached to an editable note |
| `GET` | `/api/v1/notes/{note_id}/links` | signed in | Returns outgoing `[[links]]` and privacy-filtered incoming backlinks for a note |
| `GET` | `/api/v1/notes/{note_id}/revisions` | signed in | Lists automatic revision snapshots (up to 20) for a note |
| `GET` | `/api/v1/notes/{note_id}/revisions/{rev_id}/diff` | signed in | Returns a line-by-line diff comparing a saved revision snapshot against the current note |
| `POST` | `/api/v1/notes/{note_id}/revisions/{rev_id}/restore` | any of `system:config`, `shares:user_write` | Restores a saved revision snapshot with one click (saving current content first) |

### Notifications & Alerts

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/notifications/alerts` | `system:config` | Kiboto's alerts with the household's choices, the ones that always tell, the household's own alerts, and how often each told somebody in… |
| `POST` | `/api/v1/notifications/alerts/own` | `system:config` | Makes an own alert on one of the Monitor's readings |
| `DELETE` | `/api/v1/notifications/alerts/own/{own_id}` | `system:config` | Delete Own Alert |
| `PUT` | `/api/v1/notifications/alerts/own/{own_id}` | `system:config` | Change Own Alert |
| `POST` | `/api/v1/notifications/alerts/would-tell` | `system:config` | How often such levels would have told somebody, by the readings kept every five minutes |
| `PUT` | `/api/v1/notifications/alerts/{alert_id}` | `system:config` | Changes one of Kiboto's alerts |
| `GET` | `/api/v1/notifications/config` | `system:config` | Retrieve current notification settings with sensitive credentials masked |
| `POST` | `/api/v1/notifications/config` | `system:config` | Save notification settings, preserving existing secrets when masked |
| `GET` | `/api/v1/notifications/frigate` | `system:config` | Frigate's detections as camera alerts (COMP-11): on or off, which objects and cameras |
| `PUT` | `/api/v1/notifications/frigate` | `system:config` | Put Frigate Events |
| `POST` | `/api/v1/notifications/frigate/test` | `system:config` | Whether Frigate answers at the given or saved address, its version and its cameras |
| `GET` | `/api/v1/notifications/notifications/me` | signed in | This person's own alerts: where they go and which kinds (Batch 6) |
| `PUT` | `/api/v1/notifications/notifications/me` | signed in | Put My Alerts |
| `GET` | `/api/v1/notifications/notifications/me/news` | signed in | The person's own news in their bell (notifcv-d): a folder shared with them, files that came in through their upload link; what they marke… |
| `POST` | `/api/v1/notifications/notifications/me/news/read` | signed in | Marks the person's own news read: the lines named, or all (Mark all read) |
| `GET` | `/api/v1/notifications/notifications/me/silenced` | signed in | What the person silenced in their bell (Settings › For me › Silenced for me) |
| `DELETE` | `/api/v1/notifications/notifications/me/silenced/{group}` | signed in | Ends one of the person's silences: the alert counts and is sent to them again |
| `PUT` | `/api/v1/notifications/notifications/me/silenced/{group}` | signed in | Silences what a card in the person's bell is about, for them alone: not counted, no push, no e-mail; it stays in History, and comes throu… |
| `POST` | `/api/v1/notifications/notifications/me/test` | signed in | Notification Center › Settings › Send me a test: a test to the person's own phones with the Kiboto app, their ntfy topic and their e-mail… |
| `POST` | `/api/v1/notifications/test` | `system:config` | Dispatch an immediate test alert across all configured channels, in the language of who sent it (else the household's) |
| `POST` | `/api/v1/notifications/test-channel` | `system:config` | Test a specific notification channel with latency telemetry and detailed diagnostic feedback |

### Offsite backup

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/offsite` | any of `backup:read`, `backup:manage`, `system:config` | Overview |
| `PUT` | `/api/v1/offsite/apps/{name}/stop` | any of `backup:manage`, `system:config` | Whether an app is stopped while it is backed up (off for every app until set; ADR 0008) |
| `POST` | `/api/v1/offsite/connect-kit` | `*` | Adds the backup a recovery kit describes, without a schedule, and lists its versions and settings copies (RES-7) |
| `GET` | `/api/v1/offsite/destinations` | any of `backup:manage`, `system:config` | Where a new backup could go: USB disks, other NASes mounted here, cloud remotes (FEAT-01) |
| `GET` | `/api/v1/offsite/lock-presets` | any of `backup:read`, `backup:manage`, `system:config` | Cloud services that can lock a copy, with the steps to set a bucket up (FEAT-03) |
| `GET` | `/api/v1/offsite/presets` | `storage:admin` | Ready-made places for a new off-site backup (mkt-e): what each asks for, its regions and a dated price table, with what each shared folde… |
| `POST` | `/api/v1/offsite/presets/{preset_id}/connect` | `storage:admin` | Tries the place again, then makes it (a new cloud remote, saved as Remote storage saves one) and says where the backup goes |
| `POST` | `/api/v1/offsite/presets/{preset_id}/test` | `storage:admin` | Tries the place with the account fields before anything is saved |
| `PUT` | `/api/v1/offsite/repos` | any of `backup:manage`, `system:config` | Put Repo |
| `DELETE` | `/api/v1/offsite/repos/{repo_id}` | any of `backup:manage`, `system:config` | Delete Repo |
| `POST` | `/api/v1/offsite/repos/{repo_id}/apps` | any of `backup:manage`, `system:config` | Adds "Apps and their data" to a backup, or answers the offer with no (ADR 0008) |
| `POST` | `/api/v1/offsite/repos/{repo_id}/backup` | any of `backup:manage`, `system:config` | Starts the backup as a job (REL-16); its progress and result show in Jobs |
| `POST` | `/api/v1/offsite/repos/{repo_id}/check` | any of `backup:manage`, `system:config` | Run Check |
| `POST` | `/api/v1/offsite/repos/{repo_id}/init` | any of `backup:manage`, `system:config` | Init Repo |
| `GET` | `/api/v1/offsite/repos/{repo_id}/key` | any of `backup:manage`, `system:config` | The repository key: without it nobody, including you, can read the backup |
| `GET` | `/api/v1/offsite/repos/{repo_id}/kit` | any of `backup:manage`, `system:config` | The full recovery kit (REL-17): key, location, cloud settings and restore commands |
| `POST` | `/api/v1/offsite/repos/{repo_id}/kit-saved` | any of `backup:manage`, `system:config` | Kit Saved |
| `POST` | `/api/v1/offsite/repos/{repo_id}/lock-check` | any of `backup:manage`, `system:config` | Reads the bucket's Object Lock settings from the provider; nothing is written there |
| `POST` | `/api/v1/offsite/repos/{repo_id}/restore-all` | `*` | Puts every folder of a backup version back where it was, as a job; files already there stay as they are (RES-7) |
| `POST` | `/api/v1/offsite/repos/{repo_id}/restore-apps` | `*` | Starts the ticked apps of a backup version again, as a job (ADR 0008) |
| `POST` | `/api/v1/offsite/repos/{repo_id}/restore-settings` | `*` | Brings back a settings copy from this backup; Kiboto restarts to apply it when Docker starts it again by itself (RES-7) |
| `GET` | `/api/v1/offsite/repos/{repo_id}/settings-copies` | any of `backup:read`, `backup:manage`, `system:config` | The copies of Kiboto's settings stored with this backup, newest first (RES-7) |
| `GET` | `/api/v1/offsite/repos/{repo_id}/snapshots` | any of `backup:read`, `backup:manage`, `system:config` | List Versions |
| `GET` | `/api/v1/offsite/repos/{repo_id}/snapshots/{snapshot_id}/apps` | any of `backup:read`, `backup:manage`, `system:config` | The apps of a backup version, from the list stored with its settings copy (ADR 0008) |
| `GET` | `/api/v1/offsite/repos/{repo_id}/snapshots/{snapshot_id}/browse` | any of `backup:read`, `backup:manage`, `system:config` | Browse |
| `POST` | `/api/v1/offsite/repos/{repo_id}/snapshots/{snapshot_id}/restore` | any of `backup:manage`, `system:config` | Starts the restore as a job (REL-16); never over the live files |
| `DELETE` | `/api/v1/offsite/restore-state` | `*` | Closes a whole-box restore; apps no longer wait for it |
| `GET` | `/api/v1/offsite/restore-state` | any of `backup:read`, `backup:manage`, `system:config` | Where a whole-box restore stands: none, files_pending, apps_pending, apps_running or done |

### Other

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/system/disk` | `system:config` | How full the system disk is, what a clean-up would remove now and how much that frees, and what the last one did |
| `GET` | `/api/v1/system/disk/apps` | `system:config` | What apps of before a reset still keep and no app of today uses |
| `PUT` | `/api/v1/system/disk/by-itself` | `system:config` | Turns the clean-up that runs by itself on or off |
| `POST` | `/api/v1/system/disk/clean` | `system:config` | Removes update packages that are installed already, old system logs and old versions |
| `GET` | `/api/v1/system/disk/pair` | `system:config` | The disk or disks that hold Kiboto and how they are, the work on them that runs or was not finished, and every other disk: what is on it,… |
| `POST` | `/api/v1/system/disk/pair/add` | `system:config` | Erases this disk and makes it the second system disk, or puts it in the place of one that failed |
| `POST` | `/api/v1/system/disk/pair/leave` | `system:config` | Goes on with the system disk that works, after the other one failed or adding one was not finished |
| `GET` | `/api/v1/system/disk/pair/measure` | `system:config` | How many bytes moving Kiboto OS would copy, excluding saved versions of the system |
| `POST` | `/api/v1/system/disk/pair/move` | `system:config` | Erases this disk, copies Kiboto to it and restarts the machine from it by itself |
| `POST` | `/api/v1/system/disk/pair/remove` | `system:config` | Takes one of two system disks away and empties it; Kiboto goes on with the other one |
| `POST` | `/api/v1/system/disk/pair/stop` | `system:config` | Stops a move before restart |
| `GET` | `/api/v1/system/reset` | `system:config` | What "Settings to new" would remove, what stays, what is kept closed for root only, names nobody knows, and what earlier resets kept |
| `POST` | `/api/v1/system/reset` | `system:config` | Sets the settings to new and restarts the machine |
| `POST` | `/api/v1/system/reset/cancel` | `system:config` | Takes back a reset that waits for the restart: everything stays as it is |
| `POST` | `/api/v1/system/reset/copy` | `system:config` | Copies the settings to every storage pool that is awake and reads each copy back |

### Papers

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/papers` | signed in | Lists and searches papers from the system-disk SQLite/FTS5 index without waking drives |
| `POST` | `/api/v1/papers/bulk` | any of `system:config`, `shares:user_write` | Applies a bulk action (file, update, tag_add, tag_remove, delete) to up to 100 papers |
| `GET` | `/api/v1/papers/export.csv` | signed in | Exports filtered papers metadata as a spreadsheet-safe CSV directly from SQLite (zero HDD wakes) |
| `POST` | `/api/v1/papers/export.zip` | signed in | Exports up to 100 readable papers (max 200 MB) as a ZIP with index.csv and YYYY/Category/ layout |
| `POST` | `/api/v1/papers/import-file` | any of `system:config`, `shares:user_write` | Imports an existing readable file from the NAS into Papers without round-tripping through the browser |
| `GET` | `/api/v1/papers/mail/accounts` | signed in | The caller's own mailboxes (never a password), and the choices a mailbox takes |
| `POST` | `/api/v1/papers/mail/accounts` | any of `system:config`, `shares:user_write` ⏱ | Adds a mailbox once a sign-in opens its folder; it is looked at from then on |
| `DELETE` | `/api/v1/papers/mail/accounts/{mailbox_id}` | any of `system:config`, `shares:user_write` | Forgets a mailbox and its password |
| `PUT` | `/api/v1/papers/mail/accounts/{mailbox_id}` | any of `system:config`, `shares:user_write` | Changes a mailbox; a new server, user name, password or folder signs in again first |
| `POST` | `/api/v1/papers/mail/accounts/{mailbox_id}/check` | any of `system:config`, `shares:user_write` ⏱ | Looks at the mailbox now, and resumes it when it was paused |
| `POST` | `/api/v1/papers/mail/folders` | any of `system:config`, `shares:user_write` ⏱ | Signs in with what was typed (or a saved mailbox's password) and lists its folders |
| `POST` | `/api/v1/papers/merge` | any of `system:config`, `shares:user_write` | Merges two or more PDF papers into a new PDF in the inbox |
| `GET` | `/api/v1/papers/rules` | signed in | Lists the signed-in person's auto-matching filing rules |
| `POST` | `/api/v1/papers/rules` | any of `system:config`, `shares:user_write` | Creates an auto-matching filing rule |
| `POST` | `/api/v1/papers/rules/apply` | any of `system:config`, `shares:user_write` | Runs enabled auto-matching rules against writable inbox papers |
| `DELETE` | `/api/v1/papers/rules/{rule_id}` | any of `system:config`, `shares:user_write` | Deletes an auto-matching filing rule |
| `PUT` | `/api/v1/papers/rules/{rule_id}` | any of `system:config`, `shares:user_write` | Updates an existing auto-matching filing rule |
| `GET` | `/api/v1/papers/settings` | signed in | Returns the signed-in person's Papers preferences and capabilities |
| `PUT` | `/api/v1/papers/settings` | any of `system:config`, `shares:user_write` | Updates Papers settings such as auto-file high-confidence toggle |
| `GET` | `/api/v1/papers/summary` | signed in | Returns per-currency spending & tax summary directly from SQLite without waking drives |
| `POST` | `/api/v1/papers/upload` | any of `system:config`, `shares:user_write` | Uploads a document (multipart/form-data or raw body, up to 25 MB), checks SHA-256 duplicates, extracts metadata, runs rules, and optional… |
| `GET` | `/api/v1/papers/views` | signed in | Lists the signed-in person's saved smart views |
| `POST` | `/api/v1/papers/views` | any of `system:config`, `shares:user_write` | Creates a saved smart view capturing active filters and sort order |
| `DELETE` | `/api/v1/papers/views/{view_id}` | any of `system:config`, `shares:user_write` | Deletes a saved smart view |
| `DELETE` | `/api/v1/papers/{paper_id}` | any of `system:config`, `shares:user_write` | Deletes a paper record and its stored file |
| `GET` | `/api/v1/papers/{paper_id}` | signed in | Returns full metadata, OCR text, custom fields, ASN, and duplicate matches for one paper |
| `PUT` | `/api/v1/papers/{paper_id}` | any of `system:config`, `shares:user_write` | Updates metadata, ASN, custom fields, or OCR text on an inbox or filed paper |
| `POST` | `/api/v1/papers/{paper_id}/assign-asn` | any of `system:config`, `shares:user_write` | Atomically assigns the next Archive Serial Number (MAX(asn)+1) within the paper's scope |
| `GET` | `/api/v1/papers/{paper_id}/download` | signed in | Streams the stored document binary with safe Content-Disposition, nosniff, and sha256 ETag/304 |
| `POST` | `/api/v1/papers/{paper_id}/file` | any of `system:config`, `shares:user_write` | 1-click Accept & File: applies optional edits and archives the file into Papers/<YYYY>/<Category>/ |
| `POST` | `/api/v1/papers/{paper_id}/ocr` | any of `system:config`, `shares:user_write` | Runs local Vision OCR on a PDF or image paper, updates FTS5, and fills missing metadata |
| `GET` | `/api/v1/papers/{paper_id}/page/{page_no}` | signed in | Serves a system-disk cached WebP preview for a single document page (400px or 1200px) without waking drives |
| `POST` | `/api/v1/papers/{paper_id}/reprocess` | any of `system:config`, `shares:user_write` | Re-runs metadata extraction and enabled rules (default reread_file=False avoids waking storage pools) |
| `POST` | `/api/v1/papers/{paper_id}/rotate` | any of `system:config`, `shares:user_write` | Rotates all pages of a PDF paper clockwise by 90, 180, or 270 degrees |
| `POST` | `/api/v1/papers/{paper_id}/split` | any of `system:config`, `shares:user_write` | Extracts a 1-based page range (e.g |

### Photos

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/fs/shared/{token}/photo/{n}` | public ⏱ | One photo of an album's share link (no account needed): a screen-size copy, or the index's small one for the page's grid |
| `GET` | `/api/v1/photos/album` | any of `shares:read`, `storage:read`, `system:view` | The photos of one smart album: kind place, thing, cell (a map square, of the person's level of detail unless `cell` says) or year; `folde… |
| `GET` | `/api/v1/photos/albums` | any of `shares:read`, `storage:read`, `system:view` | Smart albums: the places and the things the person's photos show (from Kib's index) |
| `GET` | `/api/v1/photos/bursts/{key}` | any of `shares:read`, `storage:read`, `system:view` | {key, items}: the photos of one burst (photo_bursts.py) in the order they were taken, as the Library's stacked tile names it; only photos… |
| `GET` | `/api/v1/photos/faces` | any of `shares:read`, `storage:read`, `system:view` | Whether people grouping is on and which face model reads faces; for an administrator also the kids allowed and how far it got |
| `PUT` | `/api/v1/photos/faces` | `system:config` | An administrator turns people grouping on or off and chooses the kids whose photos may be read |
| `POST` | `/api/v1/photos/faces/forget` | `system:config` | Deletes every face, person and name found in photos, and turns people grouping off; with delete_model also the downloaded face model |
| `DELETE` | `/api/v1/photos/faces/model` | `system:config` | Deletes the downloaded face model files (faces already found stay until Forget everything); 409 face_model_busy while a download is still… |
| `POST` | `/api/v1/photos/faces/model` | `system:config` | Starts the one-time download of the face model (YuNet and SFace with OpenCV and NumPy, from fixed addresses, checked against fixed SHA-25… |
| `POST` | `/api/v1/photos/faces/model/cancel` | `system:config` | Stops the face model download; the part fetched so far is deleted |
| `GET` | `/api/v1/photos/favourites` | any of `shares:read`, `storage:read`, `system:view` | The person's favourite photos (the viewer's star), by day, a page at a time: only photos in the index that their library shows, so no dri… |
| `GET` | `/api/v1/photos/folders` | any of `shares:read`, `storage:read`, `system:view` | The Folders view: the folders Photos reads (no path), or one of them with the folders below it and its own photos, from Kib's index alone… |
| `GET` | `/api/v1/photos/friends` | any of `shares:read`, `storage:read`, `system:view` | Whether Friends' Kiboto is on and whether this person may share albums with a friend's box |
| `GET` | `/api/v1/photos/friends/albums` | any of `shares:read`, `storage:read`, `system:view` | The albums friends' boxes share with this one that this person sees; administrators every one (its name and people; its photos only when… |
| `GET` | `/api/v1/photos/friends/albums/{album_id}` | any of `shares:read`, `storage:read`, `system:view` | One friend's album: its photos by opaque id, newest added first, and what this person may do |
| `PATCH` | `/api/v1/photos/friends/albums/{album_id}` | `system:config` | Who here sees a friend's album (people, or everyone at home; guests only when named) and whether they may add (the lower of both boxes' l… |
| `POST` | `/api/v1/photos/friends/albums/{album_id}/add` | any of `shares:user_write`, `files:write`, `storage:admin` | Sends photos of this box to a friend's album shared to view and add: a job in Tasks |
| `GET` | `/api/v1/photos/friends/albums/{album_id}/photo/{item}` | any of `shares:read`, `storage:read`, `system:view` | A screen-size copy without metadata, asked for over the link now |
| `POST` | `/api/v1/photos/friends/albums/{album_id}/remove` | any of `shares:user_write`, `files:write`, `storage:admin` | Takes out photos this box added (they go to the friend's box's Recycle Bin) |
| `GET` | `/api/v1/photos/friends/albums/{album_id}/thumb/{item}` | any of `shares:read`, `storage:read`, `system:view` | A photo's small picture, kept on this box (asks nothing of the friend's box) |
| `GET` | `/api/v1/photos/friends/shares` | any of `shares:read`, `storage:read`, `system:view` | How one album is shared with friends' boxes, for its maker: the boxes, the shares, the rooms |
| `POST` | `/api/v1/photos/friends/shares` | any of `shares:user_write`, `files:write`, `storage:admin` | Shares an album with a friend's box: to view, or to view and add (into `folder`, within `room`) |
| `DELETE` | `/api/v1/photos/friends/shares/{share_id}` | any of `shares:user_write`, `files:write`, `storage:admin` | Stops sharing an album; the friend's box drops its copy |
| `PATCH` | `/api/v1/photos/friends/shares/{share_id}` | any of `shares:user_write`, `files:write`, `storage:admin` | Changes how an album is shared; the friend's box takes it at its next look |
| `POST` | `/api/v1/photos/friends/sync` | `system:config` | Reads the friends' albums again now (otherwise every 15 minutes, and soon after they change) |
| `GET` | `/api/v1/photos/in-albums` | any of `shares:read`, `storage:read`, `system:view` | The albums that hold one photo (the viewer's Details), of those this person sees in Albums: the ones they made or are invited to |
| `GET` | `/api/v1/photos/invitees` | any of `shares:user_write`, `files:write`, `storage:admin` | The people and groups an album can be shared with (names only), for those who make and change albums: guests and read-only tokens don't g… |
| `POST` | `/api/v1/photos/look-alikes/hide` | any of `shares:read`, `storage:read`, `system:view` | Not look-alikes: hides one set from this person's Look-alikes for good, or shows it again |
| `GET` | `/api/v1/photos/map` | any of `shares:read`, `storage:read`, `system:view` | Where the photos were taken, in squares of `cell` degrees (the person's level of detail unless given), for the app's offline map; `folder… |
| `GET` | `/api/v1/photos/memories` | any of `shares:read`, `storage:read`, `system:view` | Memories beside On this day and trips: a month with many photos at one place, a named person's birthday (only when the household set it i… |
| `GET` | `/api/v1/photos/memories/photos` | any of `shares:read`, `storage:read`, `system:view` | A memory's photos by day (its key from GET /photos/memories), read again as the person |
| `GET` | `/api/v1/photos/on-this-day` | any of `shares:read`, `storage:read`, `system:view` | Photos taken on this day (YYYY-MM-DD, today when left out) in earlier years, by year; with `year`, only that year, with every photo of th… |
| `GET` | `/api/v1/photos/overview` | any of `shares:read`, `storage:read`, `system:view` | What the app starts from: whether Kib's index is there and how many photos it holds for this person, how many of them are their favourite… |
| `GET` | `/api/v1/photos/people` | any of `shares:read`, `storage:read`, `system:view` | The people in photos this person may open (hidden=true: the people someone hid) |
| `GET` | `/api/v1/photos/people/{person_id}` | any of `shares:read`, `storage:read`, `system:view` | The photos this person may open that show one person, by day |
| `PUT` | `/api/v1/photos/people/{person_id}` | any of `shares:user_write`, `files:write`, `storage:admin` | Names a person for the whole household, or hides them from People |
| `GET` | `/api/v1/photos/photo-people` | any of `shares:read`, `storage:read`, `system:view` | The people found in one photo this person may open, for the viewer's details (Photos' by `file_id`, the Files picture viewer's by `path`)… |
| `GET` | `/api/v1/photos/rules` | any of `shares:read`, `storage:read`, `system:view` | The person's photo rules (Photo settings › Bursts and rules), each with how many photos it matched |
| `POST` | `/api/v1/photos/rules` | any of `shares:user_write`, `files:write`, `storage:admin` | Makes a rule for the person's own new photos: when it is a screenshot, in a folder, from a person's phone, or shows a person, then add it… |
| `DELETE` | `/api/v1/photos/rules/{rule_id}` | any of `shares:user_write`, `files:write`, `storage:admin` | Deletes one of the person's rules; photos it hid show in the Library again |
| `GET` | `/api/v1/photos/search` | any of `shares:read`, `storage:read`, `system:view` | Photos whose caption, tags, place, file name or text read in them hold every word; with the household's Immich switch on, also the person… |
| `GET` | `/api/v1/photos/settings` | any of `shares:read`, `storage:read`, `system:view` | Photo settings: the person's own ("For me"), and for an administrator the household's |
| `PUT` | `/api/v1/photos/settings/household` | `system:config` | An administrator changes the household's photo settings: RAW and JPEG XL photos read, RAW photos developed on this NAS and how much of th… |
| `PUT` | `/api/v1/photos/settings/me` | any of `shares:read`, `storage:read`, `system:view` | Changes the person's own photo settings (values Photos doesn't know are left as they were) |
| `POST` | `/api/v1/photos/settings/scan` | `system:config` | Scan now: Kib reads Photos' folders on drives that are awake; the others wait for their drive to wake (no drive is woken for it) |
| `GET` | `/api/v1/photos/shared-albums` | any of `shares:read`, `storage:read`, `system:view` | The albums this person made or is invited to, each with its live link for outsiders (makers) |
| `POST` | `/api/v1/photos/shared-albums` | any of `shares:user_write`, `files:write`, `storage:admin` | Makes an album and invites people and groups; everyone invited can add photos to it |
| `DELETE` | `/api/v1/photos/shared-albums/{album_id}` | any of `shares:user_write`, `files:write`, `storage:admin` | Deletes the album (never the photos in it) and its share links: its maker or an administrator |
| `GET` | `/api/v1/photos/shared-albums/{album_id}` | any of `shares:read`, `storage:read`, `system:view` | An album with the photos this person may open, by day; `hidden` counts the others |
| `PUT` | `/api/v1/photos/shared-albums/{album_id}` | any of `shares:user_write`, `files:write`, `storage:admin` | Renames the album or changes who is invited (its maker or an administrator) |
| `POST` | `/api/v1/photos/shared-albums/{album_id}/link` | any of `files:write`, `shares:user_write`, `storage:admin` ⏱ | A share link for outsiders (today's share links, listed and stopped with the others): it shows the album's photos its maker may open, as… |
| `POST` | `/api/v1/photos/shared-albums/{album_id}/photos` | any of `shares:user_write`, `files:write`, `storage:admin` | Adds photos the person may open; `skipped` says why the others were not added |
| `POST` | `/api/v1/photos/shared-albums/{album_id}/photos/remove` | any of `shares:user_write`, `files:write`, `storage:admin` | Takes photos out of the album (the files stay): your own, or any in an album you made |
| `GET` | `/api/v1/photos/smart-albums` | any of `shares:read`, `storage:read`, `system:view` | The smart albums this person made or is invited to, each read as them (only photos they may open count); `bare`: their names and people o… |
| `POST` | `/api/v1/photos/smart-albums` | any of `shares:user_write`, `files:write`, `storage:admin` | Makes a smart album: a name, rules (match all or any) and the people and groups invited |
| `GET` | `/api/v1/photos/smart-albums/choices` | any of `shares:read`, `storage:read`, `system:view` | What a rule can name, from this person's own library: people (named, when people in photos is on), places, things, cameras and folders, m… |
| `DELETE` | `/api/v1/photos/smart-albums/{album_id}` | any of `shares:user_write`, `files:write`, `storage:admin` | Deletes the smart album (its maker or an administrator): no photo is touched |
| `GET` | `/api/v1/photos/smart-albums/{album_id}` | any of `shares:read`, `storage:read`, `system:view` | A page of the photos the album's rules take that this person may open, by day |
| `PUT` | `/api/v1/photos/smart-albums/{album_id}` | any of `shares:user_write`, `files:write`, `storage:admin` | Renames the album, changes its rules or who is invited (its maker or an administrator) |
| `GET` | `/api/v1/photos/timeline` | any of `shares:read`, `storage:read`, `system:view` | Every photo of the person's by the day (month or year, as they chose, or as `group` asks: the app's Days zoom asks for days) it was taken… |
| `GET` | `/api/v1/photos/timeline/months` | any of `shares:read`, `storage:read`, `system:view` | The timeline's months in its order, each with its count, its places and up to five covers with a thumbnail Kib keeps: what the app's Year… |
| `GET` | `/api/v1/shared/{token}/photo/{n}` | public ⏱ | One photo of an album's share link (no account needed): a screen-size copy, or the index's small one for the page's grid |

### Push notifications

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/push/check-in` | signed in | The Kiboto app on a phone checks in (when it opens, and after a push): what waited for this device comes now and waits no more |
| `GET` | `/api/v1/push/devices` | signed in | Your devices with the Kiboto app's pushes: paused or not, how many pushes wait for the app to check in, and (a kid's phone) which adult a… |
| `DELETE` | `/api/v1/push/devices/{device_id}` | signed in | Stops notifications to one of your devices (a lost phone, an old browser) |
| `PUT` | `/api/v1/push/devices/{device_id}` | signed in | Pauses one of your devices, or lets it get pushes again (Notification Center › Where you get them) |
| `GET` | `/api/v1/push/kids` | signed in | The kids' phones with the Kiboto app, for an adult: which ones an adult added (they get pushes for Calendar and for folders shared with t… |
| `PUT` | `/api/v1/push/kids/{username}/devices/{device_id}` | signed in | An adult adds a kid's phone (Calendar and folders shared with the kid reach it), or takes it off |
| `POST` | `/api/v1/push/subscribe` | signed in | Subscribe |
| `POST` | `/api/v1/push/test` | any of `system:config`, `users:read`, `system:view` | Test Push |
| `POST` | `/api/v1/push/unsubscribe` | signed in | Unsubscribe |
| `GET` | `/api/v1/push/vapid-public-key` | signed in | Vapid Public Key |

### Redfish

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/redfish` | any of `system:view`, `storage:read` | Redfish Service Root (/redfish/v1/) |
| `GET` | `/redfish/` | any of `system:view`, `storage:read` | Redfish Service Root (/redfish/v1/) |
| `GET` | `/redfish/Chassis` | any of `system:view`, `storage:read` | Redfish Chassis Collection |
| `GET` | `/redfish/Chassis/` | any of `system:view`, `storage:read` | Redfish Chassis Collection |
| `GET` | `/redfish/Chassis/1` | any of `system:view`, `storage:read` | Redfish Chassis/1 Detail |
| `GET` | `/redfish/Chassis/1/` | any of `system:view`, `storage:read` | Redfish Chassis/1 Detail |
| `GET` | `/redfish/Chassis/1/Thermal` | any of `system:view`, `storage:read` | Redfish Chassis/1/Thermal: Fan RPMs and Temperature Sensors |
| `GET` | `/redfish/Chassis/1/Thermal/` | any of `system:view`, `storage:read` | Redfish Chassis/1/Thermal: Fan RPMs and Temperature Sensors |
| `GET` | `/redfish/Storage` | any of `system:view`, `storage:read` | Redfish Storage Collection |
| `GET` | `/redfish/Storage/` | any of `system:view`, `storage:read` | Redfish Storage Collection |
| `GET` | `/redfish/Storage/1` | any of `system:view`, `storage:read` | Redfish Storage/1 Detail: Drives & Volumes |
| `GET` | `/redfish/Storage/1/` | any of `system:view`, `storage:read` | Redfish Storage/1 Detail: Drives & Volumes |
| `GET` | `/redfish/Storage/1/Drives/{drive_id}` | any of `system:view`, `storage:read` | Redfish Storage/1/Drives/{drive_id}: Individual Drive Telemetry |
| `GET` | `/redfish/Systems` | any of `system:view`, `storage:read` | Redfish Systems Collection |
| `GET` | `/redfish/Systems/` | any of `system:view`, `storage:read` | Redfish Systems Collection |
| `GET` | `/redfish/Systems/1` | any of `system:view`, `storage:read` | Redfish Systems/1 Detail: Compute & Memory Telemetry |
| `GET` | `/redfish/Systems/1/` | any of `system:view`, `storage:read` | Redfish Systems/1 Detail: Compute & Memory Telemetry |
| `GET` | `/redfish/v1` | any of `system:view`, `storage:read` | Redfish Service Root (/redfish/v1/) |
| `GET` | `/redfish/v1/` | any of `system:view`, `storage:read` | Redfish Service Root (/redfish/v1/) |
| `GET` | `/redfish/v1/Chassis` | any of `system:view`, `storage:read` | Redfish Chassis Collection |
| `GET` | `/redfish/v1/Chassis/` | any of `system:view`, `storage:read` | Redfish Chassis Collection |
| `GET` | `/redfish/v1/Chassis/1` | any of `system:view`, `storage:read` | Redfish Chassis/1 Detail |
| `GET` | `/redfish/v1/Chassis/1/` | any of `system:view`, `storage:read` | Redfish Chassis/1 Detail |
| `GET` | `/redfish/v1/Chassis/1/Thermal` | any of `system:view`, `storage:read` | Redfish Chassis/1/Thermal: Fan RPMs and Temperature Sensors |
| `GET` | `/redfish/v1/Chassis/1/Thermal/` | any of `system:view`, `storage:read` | Redfish Chassis/1/Thermal: Fan RPMs and Temperature Sensors |
| `GET` | `/redfish/v1/Storage` | any of `system:view`, `storage:read` | Redfish Storage Collection |
| `GET` | `/redfish/v1/Storage/` | any of `system:view`, `storage:read` | Redfish Storage Collection |
| `GET` | `/redfish/v1/Storage/1` | any of `system:view`, `storage:read` | Redfish Storage/1 Detail: Drives & Volumes |
| `GET` | `/redfish/v1/Storage/1/` | any of `system:view`, `storage:read` | Redfish Storage/1 Detail: Drives & Volumes |
| `GET` | `/redfish/v1/Storage/1/Drives/{drive_id}` | any of `system:view`, `storage:read` | Redfish Storage/1/Drives/{drive_id}: Individual Drive Telemetry |
| `GET` | `/redfish/v1/Systems` | any of `system:view`, `storage:read` | Redfish Systems Collection |
| `GET` | `/redfish/v1/Systems/` | any of `system:view`, `storage:read` | Redfish Systems Collection |
| `GET` | `/redfish/v1/Systems/1` | any of `system:view`, `storage:read` | Redfish Systems/1 Detail: Compute & Memory Telemetry |
| `GET` | `/redfish/v1/Systems/1/` | any of `system:view`, `storage:read` | Redfish Systems/1 Detail: Compute & Memory Telemetry |

### Remote Storage

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/remotes` | any of `storage:read`, `storage:admin` | Lists all configured cloud and network storage remotes |
| `POST` | `/api/v1/remotes` | `storage:admin` | Creates or updates a remote cloud storage backend |
| `POST` | `/api/v1/remotes/oauth/exchange` | any of `storage:admin`, `storage:write` | Receives redirected URL or code, forwards it to rclone's loopback listener, and returns JSON token |
| `POST` | `/api/v1/remotes/oauth/mobile-exchange` | signed in | Allows a mobile phone scanning the QR code to submit authorization code to the active session |
| `GET` | `/api/v1/remotes/oauth/mobile-page` | signed in | Serves a mobile-optimized authorization companion page when scanning the QR code |
| `POST` | `/api/v1/remotes/oauth/start` | any of `storage:admin`, `storage:write` | Initiates an OAuth authorization session via rclone authorize, capturing the cloud login URL |
| `GET` | `/api/v1/remotes/oauth/status/{session_id}` | any of `storage:admin`, `storage:write` | Get Oauth Session Status |
| `DELETE` | `/api/v1/remotes/oauth/{session_id}` | any of `storage:admin`, `storage:write` | Cancel Oauth Session |
| `GET` | `/api/v1/remotes/providers` | any of `storage:read`, `storage:admin` | Returns curated list of cloud and network storage providers |
| `POST` | `/api/v1/remotes/sync` | any of `backup:write`, `storage:write`, `storage:admin` | Triggers an asynchronous cloud sync/copy/move operation |
| `GET` | `/api/v1/remotes/sync/jobs` | any of `storage:read`, `storage:admin` | Lists recent and active cloud sync jobs |
| `GET` | `/api/v1/remotes/sync/jobs/{job_id}` | any of `storage:read`, `storage:admin` | Returns detailed real-time telemetry for a specific sync job |
| `POST` | `/api/v1/remotes/test` | any of `storage:admin`, `storage:write` | Tests connectivity and credentials of a remote configuration candidate before saving |
| `DELETE` | `/api/v1/remotes/{name}` | `storage:admin` | Deletes a remote cloud storage backend |
| `GET` | `/api/v1/remotes/{name}/files` | any of `storage:read`, `storage:admin` | Lists files and folders inside a remote storage location |
| `POST` | `/api/v1/remotes/{name}/mount` | any of `storage:admin`, `storage:write` | Mounts remote cloud storage into /mnt/remotes/{name} via FUSE |
| `POST` | `/api/v1/remotes/{name}/test` | any of `storage:admin`, `storage:write` | Tests connectivity and credentials of an existing configured remote |
| `POST` | `/api/v1/remotes/{name}/unmount` | any of `storage:admin`, `storage:write` | Unmounts /mnt/remotes/{name} |
| `GET` | `/api/v1/sync/pairs` | any of `backup:read`, `storage:read`, `storage:admin` | Two-way syncs between a folder here and a cloud folder (FEAT-06) |
| `PUT` | `/api/v1/sync/pairs` | any of `backup:write`, `storage:write`, `storage:admin` | Adds or changes a two-way sync; it does nothing until its dry run was seen and approved |
| `DELETE` | `/api/v1/sync/pairs/{pair_id}` | any of `backup:write`, `storage:write`, `storage:admin` | Delete Sync Pair |
| `POST` | `/api/v1/sync/pairs/{pair_id}/approve` | any of `backup:write`, `storage:write`, `storage:admin` | Approve Sync Pair |
| `POST` | `/api/v1/sync/pairs/{pair_id}/preview` | any of `backup:write`, `storage:write`, `storage:admin` | The dry run: what would be copied each way, deleted, and kept twice as a conflict |
| `POST` | `/api/v1/sync/pairs/{pair_id}/run` | any of `backup:write`, `storage:write`, `storage:admin` | Run Sync Pair |

### SFTP File Sharing

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/sftp/config` | any of `shares:manage`, `storage:admin` | The port and the ways to sign in |
| `POST` | `/api/v1/sftp/config` | any of `shares:manage`, `storage:admin` | Saves the port and the ways to sign in |
| `GET` | `/api/v1/sftp/status` | any of `shares:manage`, `storage:read`, `system:view` | Returns operational status, port, sidecar state, and quick-connect info for SFTP |
| `POST` | `/api/v1/sftp/toggle` | any of `shares:manage`, `storage:admin` | Enables or disables the inbound SFTP service |
| `GET` | `/api/v1/sftp/users` | any of `shares:manage`, `storage:admin` | Lists configured SFTP users, authorized shares, and access levels |
| `POST` | `/api/v1/sftp/users` | any of `shares:manage`, `storage:admin` | Creates a new dedicated SFTP user with designated share access |
| `DELETE` | `/api/v1/sftp/users/{username}` | any of `shares:manage`, `storage:admin` | Deletes an SFTP user and revokes their file transfer credentials |

### Samba File Sharing

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/samba/config` | any of `shares:manage`, `storage:admin` | Returns current smb.conf text |
| `POST` | `/api/v1/samba/reload` | `shares:manage` | Reloads Samba service configuration |
| `GET` | `/api/v1/samba/sessions` | any of `shares:manage`, `storage:read` | Returns active SMB client sessions, connected shares, protocol/encryption, and open files |
| `POST` | `/api/v1/samba/sessions/{pid}/disconnect` | `shares:manage` | Disconnects an active SMB client session by verified smbd PID |
| `GET` | `/api/v1/samba/shares` | any of `shares:manage`, `storage:read` | Returns all configured Samba shares |
| `POST` | `/api/v1/samba/shares` | `shares:manage` | Creates or updates a Samba share |
| `DELETE` | `/api/v1/samba/shares/{name}` | `shares:manage` | Deletes a configured Samba share |
| `GET` | `/api/v1/samba/status` | any of `shares:manage`, `storage:read`, `system:view` | Returns current runtime status of Samba service and sidecar; after settings came back on Kiboto OS, who can't use the shares from other c… |

### Scripts

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/scripts` | `*` | Whether this system can limit a script to a folder, and the scripts |
| `POST` | `/api/v1/scripts` | `*` | Adds a script, with the administrator's password (409 until it comes, 403 when wrong) |
| `DELETE` | `/api/v1/scripts/{script_id}` | `*` | Takes a script away, with the record of its runs |
| `PUT` | `/api/v1/scripts/{script_id}` | `*` | Changes a script: its text, its schedule, its folder limit or its time limit |
| `PUT` | `/api/v1/scripts/{script_id}/paused` | `*` | Pauses a script (it no longer runs on its schedule; Run now still works) or lets it run again |
| `POST` | `/api/v1/scripts/{script_id}/run` | `*` | Starts a script now |
| `GET` | `/api/v1/scripts/{script_id}/runs` | `*` | The last runs of a script, newest first, each with the end of what it printed |
| `POST` | `/api/v1/scripts/{script_id}/stop` | `*` | Stops a run that is going, with everything the script started |

### Security

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/security-hub/app-fixes` | `system:config` | Every app with findings, worst severity first: what a newer image can fix (and whether the update check found one), what the scanner mark… |
| `POST` | `/api/v1/security-hub/app-fixes/dismiss` | `system:config` | Sets one finding of one app aside for 90 days; the reason is required |
| `POST` | `/api/v1/security-hub/app-fixes/restore` | `system:config` | Shows a dismissed finding again |
| `GET` | `/api/v1/security-hub/badge` | `system:config` | Lightweight posture summary for the admin topbar Security alert badge |
| `DELETE` | `/api/v1/security-hub/checks/{check_id}/snooze` | `system:config` | Resume a previously snoozed / risk-accepted check |
| `POST` | `/api/v1/security-hub/checks/{check_id}/snooze` | `system:config` | Snooze or accept risk for a non-critical advisor check (never allows default_password) |
| `GET` | `/api/v1/security-hub/exposure-map` | `system:config` | Returns the 3-zone 'Who Can Reach What?' exposure map (Internet / Tailnet / Home LAN) without waking disks |
| `PUT` | `/api/v1/security-hub/policy` | `system:config` | Switch the Security Advisor baseline profile ('home' vs 'strict') |
| `GET` | `/api/v1/security-hub/report` | `system:config` | Export a share-safe Security Audit Report in JSON or Markdown format |
| `POST` | `/api/v1/security-hub/scan` | `system:config` | Run an on-demand posture check and append a snapshot to posture history |
| `PUT` | `/api/v1/security-hub/schedule` | `system:config` | Configure periodic background posture checks and score-drop notifications |
| `POST` | `/api/v1/security-hub/sessions/revoke-others` | `system:config` | Sign out all other sessions belonging to the signed-in admin (interactive person session only) |
| `DELETE` | `/api/v1/security-hub/sessions/{session_id}` | `system:config` | Sign out another active session by its masked 12-char id prefix |
| `GET` | `/api/v1/security-hub/summary` | `system:config` | Full 5-tab Security Hub summary (Overview, Ransomware, Malware, Network, Hardware) |
| `GET` | `/api/v1/security/firewall` | `system:view` | Get Firewall |
| `PUT` | `/api/v1/security/firewall` | `system:config` | Put Firewall |
| `POST` | `/api/v1/security/firewall/back` | `system:config` | Turns the firewall off again before the trial's time is up |
| `GET` | `/api/v1/security/firewall/home` | `system:view` | The networks beyond the private ranges that are home now (`home`; the private ranges are not listed), and whether to ask or warn about a… |
| `PUT` | `/api/v1/security/firewall/home` | `system:config` | Sets the networks beyond the private ranges that are home (empty: none); answers what GET says afterwards |
| `POST` | `/api/v1/security/firewall/keep` | `system:config` | Keeps the firewall on after the trial of turning it on: this page still reaches the NAS |
| `GET` | `/api/v1/security/ip-allowlist` | `system:config` | Get Ip Allowlist |
| `POST` | `/api/v1/security/ip-allowlist` | `system:config` | Post Ip Allowlist |
| `DELETE` | `/api/v1/security/ip-allowlist/{cidr}` | signed in | Delete Ip Allowlist |
| `GET` | `/api/v1/security/ip-block-policy` | `system:config` | Get Ip Block Policy |
| `PUT` | `/api/v1/security/ip-block-policy` | `system:config` | Put Ip Block Policy |
| `GET` | `/api/v1/security/ip-blocks` | `system:config` | List Ip Blocks |
| `POST` | `/api/v1/security/ip-blocks` | `system:config` | Add Ip Block |
| `DELETE` | `/api/v1/security/ip-blocks/{ip}` | `system:config` | Remove Ip Block |
| `GET` | `/api/v1/security/login-chooser` | `system:config` | Whether the sign-in page lists the people (D10) |
| `PUT` | `/api/v1/security/login-chooser` | `system:config` | The switch under Security: off by default, since the list shows every account's name to anyone who can open the sign-in page (D10) |
| `GET` | `/api/v1/security/malware-scan` | `system:config` | Whether ClamAV runs and answers, its signatures, what it scans, counts and the quarantine |
| `PUT` | `/api/v1/security/malware-scan` | `system:config` | Turns the scan on (confirmed first: 428 until then; starts ClamAV) or off, and chooses what it scans |
| `DELETE` | `/api/v1/security/malware-scan/quarantine/{qid}` | `system:config` | Deletes a quarantined file for good (confirmed first) |
| `POST` | `/api/v1/security/malware-scan/quarantine/{qid}/restore` | `system:config` | Puts a quarantined file back where it came from (confirmed first: ClamAV flagged it) |
| `GET` | `/api/v1/security/mfa-policy` | `system:config` | Which roles must use two-step sign-in; per role, how many people still have to set it up |
| `PUT` | `/api/v1/security/mfa-policy` | `system:config` | Put Mfa Policy |
| `GET` | `/api/v1/security/outside-checks` | `system:config` | The checks that ask a service outside the home, and whether each is on (all off by default) |
| `PUT` | `/api/v1/security/outside-checks` | `system:config` | Put Outside Check |
| `GET` | `/api/v1/security/ransomware` | `system:config` | Ransomware Status |
| `PUT` | `/api/v1/security/ransomware` | `system:config` | Ransomware Settings |
| `POST` | `/api/v1/security/ransomware/test-alert` | `system:config` | Send a non-destructive Ransomware Guard test alert (never freezes shares or touches disks) |
| `POST` | `/api/v1/security/ransomware/unfreeze` | `system:config` | Ransomware Unfreeze |
| `POST` | `/api/v1/security/rotate-secret-key` | `*` | Replaces the install's secret key and re-encrypts two-factor secrets and backup passphrases |

### Setup

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/setup/checklist` | signed in | Get Checklist |

### Sign in to apps

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/sso-provider` | `system:config` | Whether Kiboto's sign-in for apps is on, the issuers it can use and its signing keys |
| `PUT` | `/api/v1/sso-provider` | `system:config` | Turns the provider on or off, the household switch "Skip it for adults", and the issuer new apps get |
| `GET` | `/api/v1/sso-provider/catalog/{app_id}` | `system:config` | Whether the install sheet offers "Sign in with Kiboto" for this catalog app (ticked when it does) |
| `GET` | `/api/v1/sso-provider/clients` | `system:config` | The apps that sign in with Kiboto: names, addresses and issuer; never a secret |
| `POST` | `/api/v1/sso-provider/clients` | `system:config` | Add an app by hand: its secret is in this answer only (Kiboto keeps its hash) |
| `DELETE` | `/api/v1/sso-provider/clients/{client_id}` | `system:config` | Disconnect: the app is forgotten and every sign-in it was given ends |
| `POST` | `/api/v1/sso-provider/clients/{client_id}/secret` | `system:config` | New secret: the old one stops at once; the new one is in this answer only |
| `GET` | `/api/v1/sso-provider/installed/{name}` | `system:config` | Whether an installed app can sign in with Kiboto, and whether it does |
| `POST` | `/api/v1/sso-provider/installed/{name}/off` | `system:config` | Turns it off: the app's settings are put back as they were (it restarts) and its sign-ins end |
| `POST` | `/api/v1/sso-provider/installed/{name}/on` | `system:config` | Sign in with Kiboto on an installed app: it restarts with the settings, then is connected (pressed again while something did not finish:… |
| `POST` | `/api/v1/sso-provider/keys/rotate` | `system:config` | Rotate now: a new signing key at once; the old ones are dropped (apps fetch the keys again) |
| `GET` | `/api/v1/sso-provider/me` | signed in | My account: the apps the reader signed in to with Kiboto and whether apps are told their e-mail |
| `DELETE` | `/api/v1/sso-provider/me/apps/{client_id}` | signed in | Sign out of this app: it can no longer renew the reader's sign-in (its own session may stay open) |
| `POST` | `/api/v1/sso-provider/me/email/confirm` | signed in | The code from the e-mail: the address is confirmed and apps may be told it |
| `POST` | `/api/v1/sso-provider/me/email/send` | signed in ⏱ | Sends a code to the account's e-mail address, so apps may be told it |

### Single sign-on

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/auth/oidc/apps/immich` | any of `users:write`, `system:config` | Turns on sign-in with Kiboto's provider in a freshly installed Immich (M3) |
| `GET` | `/api/v1/auth/oidc/callback` | signed in | Sso Callback |
| `GET` | `/api/v1/auth/oidc/config` | signed in | Whether to show the single sign-on button, and its label (public) |
| `GET` | `/api/v1/auth/oidc/login` | signed in | Sso Login |
| `GET` | `/api/v1/auth/oidc/settings` | any of `users:write`, `system:config` | Sso Settings |
| `PUT` | `/api/v1/auth/oidc/settings` | `system:config` | Sso Save Settings |

### Smart Media & AI RAG Engine

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/ai/access` | `ai:manage` | Who may ask Kib, per role (B8) and person by person (kibcv-a) |
| `PUT` | `/api/v1/ai/access` | `ai:manage` | Put Ai Access |
| `GET` | `/api/v1/ai/access/me` | signed in | Get My Ai Access |
| `GET` | `/api/v1/ai/actions/{action_id}` | signed in | Get Pending Ai Action |
| `POST` | `/api/v1/ai/actions/{action_id}/confirm` | any of `shares:read`, `storage:read`, `system:read` | Runs an action Kib proposed, after the user clicked Confirm (AI-01) |
| `POST` | `/api/v1/ai/ask` | any of `shares:read`, `storage:read`, `system:read` | Grounded Conversational RAG & Structured Recipe/Document Synthesis |
| `POST` | `/api/v1/ai/benchmark` | `ai:manage` | Executes a zero-disk synthetic embedding benchmark over 3 in-memory reference strings |
| `POST` | `/api/v1/ai/chat` | any of `shares:read`, `storage:read`, `system:read` ⏱ | Ask Kib: answers about your files and your server, with web search and the server tools |
| `POST` | `/api/v1/ai/chat/stream` | any of `shares:read`, `storage:read`, `system:read` ⏱ | Streams real-time Server-Sent Events (SSE) tokens, tool activity traces, and thought chains from Kib |
| `GET` | `/api/v1/ai/chat/tools` | any of `system:read`, `shares:read`, `storage:read` | The server and web search tools Ask Kib can use |
| `GET` | `/api/v1/ai/config` | any of `system:read`, `storage:read` | Get Rag Config |
| `POST` | `/api/v1/ai/config` | `ai:manage` | Update Rag Config |
| `PUT` | `/api/v1/ai/config` | `ai:manage` | Update Rag Config |
| `POST` | `/api/v1/ai/favorites` | any of `shares:read`, `storage:read`, `system:read` | Adds or removes a file path from Kib favorites |
| `POST` | `/api/v1/ai/folder/audit` | any of `shares:read`, `storage:read`, `system:read` | Executes hierarchical folder context aggregation (Mode A: targeted fact retrieval; Mode B: comprehensive folder audit with MMR diversific… |
| `GET` | `/api/v1/ai/folder/manifest` | any of `shares:read`, `storage:read`, `system:read` | Retrieves the recursive structure outline and topic inventory for a folder from NVMe SQLite WAL |
| `GET` | `/api/v1/ai/folders` | `ai:manage` | Returns configured watched/excluded RAG folders and discovered NAS shares with live disk standby state |
| `POST` | `/api/v1/ai/folders` | `ai:manage` | Adds, removes, or sets watched or excluded folders/shares for Kib RAG |
| `POST` | `/api/v1/ai/index` | `ai:manage` | Runs incremental, spindown-safe multi-modal indexing on the requested directory or watched folders |
| `POST` | `/api/v1/ai/index/control` | `ai:manage` | Pause, resume, stop, query, or flush the active RAG & Visual Search indexing sync job |
| `POST` | `/api/v1/ai/index/flush` | `ai:manage` | Flushes all indexed files, vector embeddings, chunks, and manifests from rag_index.db to start fresh |
| `POST` | `/api/v1/ai/index/forget` | `ai:manage` | Deletes what the index learned from a folder and stops learning it (AI-20) |
| `POST` | `/api/v1/ai/index/sync` | `ai:manage` | Runs incremental, spindown-safe multi-modal indexing on the requested directory or watched folders |
| `POST` | `/api/v1/ai/learning/relearn-failed` | `ai:manage` | Retries indexing failed files without waking sleeping drives |
| `GET` | `/api/v1/ai/learning/results` | `ai:manage` | Returns Kib 6-state learning status, succeeded/failed counts, and failed file list |
| `GET` | `/api/v1/ai/manifests` | any of `shares:read`, `storage:read`, `system:read` | Lists all indexed folder manifests and tree summaries across watched storage shares |
| `GET` | `/api/v1/ai/models/benchmark` | `ai:manage` | Last benchmark results, the recommended tiers and a running job (D2) |
| `POST` | `/api/v1/ai/models/benchmark` | `ai:manage` | Start Model Benchmark |
| `POST` | `/api/v1/ai/models/benchmark/apply` | `ai:manage` | AI decision 6: Kib answers with Automatic (recommended), Fast, Balanced or Best |
| `POST` | `/api/v1/ai/models/huggingface/pull` | `ai:manage` | Pulls/registers a release model from https://huggingface.co and flags hardware fit warnings |
| `GET` | `/api/v1/ai/models/huggingface/search` | `ai:manage` | Searches https://huggingface.co release models and evaluates hardware fit against NAS NPU/GPU/RAM |
| `POST` | `/api/v1/ai/models/install` | `ai:manage` | Downloads a model into Ollama in the background; poll the job for progress (AI-03) |
| `GET` | `/api/v1/ai/models/install/{job_id}` | `ai:manage` | Get Install Job |
| `POST` | `/api/v1/ai/models/install/{job_id}/cancel` | `ai:manage` | Cancel Install Job |
| `GET` | `/api/v1/ai/models/installed` | `ai:manage` | Models the Ollama runtime has installed, and copies of one model under another name (AI-16) |
| `GET` | `/api/v1/ai/models/recommendations` | `ai:manage` | Returns hardware-aware LLM & Multi-Modal model recommendations based on onboard NPU, GPU, and RAM |
| `DELETE` | `/api/v1/ai/models/remove` | `ai:manage` | Removes a model from the Kib catalog and local storage via DELETE /remove |
| `POST` | `/api/v1/ai/models/remove` | `ai:manage` | Removes a model from the Kib catalog and local storage |
| `POST` | `/api/v1/ai/models/select` | `ai:manage` | Selects and applies an LLM / multi-modal model for Kib, returning any hardware fit warnings |
| `DELETE` | `/api/v1/ai/models/{model_id}` | signed in | Removes a model from the Kib catalog and local storage |
| `GET` | `/api/v1/ai/photo-facets` | any of `shares:read`, `storage:read`, `system:read` | The photo filters: the years and places of the photos this person may see (AI-24) |
| `GET` | `/api/v1/ai/photo-vectors/status` | any of `system:read`, `storage:read` | How many photos can be found by meaning (B14) |
| `POST` | `/api/v1/ai/reindex` | `ai:manage` | Triggers background in-place re-embedding without waking sleeping hard drives |
| `GET` | `/api/v1/ai/reindex/status` | any of `system:read`, `storage:read` | Get Ai Reindex Status |
| `GET` | `/api/v1/ai/requests` | `ai:manage` | The assistant's request log: who asked when, the model, web search, the outcome; no text |
| `GET` | `/api/v1/ai/search` | any of `shares:read`, `storage:read`, `system:read` | Zero-Disk-Touch Cross-Modal Visual & Document Search (GET) |
| `POST` | `/api/v1/ai/search` | any of `shares:read`, `storage:read`, `system:read` | Zero-Disk-Touch Cross-Modal Visual & Document Search (POST) |
| `GET` | `/api/v1/ai/sees` | signed in | What Kib can see for the signed-in person, read from the index alone (no drive wakes) |
| `GET` | `/api/v1/ai/status` | any of `system:read`, `shares:read`, `storage:read` | Get Media Status |
| `GET` | `/api/v1/ai/tags` | any of `shares:read`, `storage:read`, `system:read` | The document filters: each auto-tag with how many files this person may see carry it (B8) |
| `GET` | `/api/v1/ai/thumbnail/{file_id}` | any of `shares:read`, `storage:read`, `system:read` | Streams the NVMe-cached WebP micro-thumbnail from rag_index.db with zero array disk I/O |
| `GET` | `/api/v1/ai/vision/status` | any of `system:read`, `storage:read` | Photo captioning progress (AI-14) |
| `POST` | `/api/v1/media/ai/benchmark` | `ai:manage` | Executes a zero-disk synthetic embedding benchmark over 3 in-memory reference strings |
| `POST` | `/api/v1/media/ai/reindex` | `ai:manage` | Triggers background in-place re-embedding without waking sleeping hard drives |
| `GET` | `/api/v1/media/ai/reindex/status` | any of `system:read`, `storage:read` | Get Ai Reindex Status |
| `POST` | `/api/v1/media/ask` | any of `shares:read`, `storage:read`, `system:read` | Grounded Conversational RAG & Structured Recipe/Document Synthesis |
| `POST` | `/api/v1/media/chat` | any of `shares:read`, `storage:read`, `system:read` ⏱ | Ask Kib: answers about your files and your server, with web search and the server tools |
| `POST` | `/api/v1/media/chat/stream` | any of `shares:read`, `storage:read`, `system:read` ⏱ | Streams real-time Server-Sent Events (SSE) tokens, tool activity traces, and thought chains from Kib |
| `GET` | `/api/v1/media/chat/tools` | any of `system:read`, `shares:read`, `storage:read` | The server and web search tools Ask Kib can use |
| `GET` | `/api/v1/media/config` | any of `system:read`, `storage:read` | Get Rag Config |
| `PUT` | `/api/v1/media/config` | `ai:manage` | Update Rag Config |
| `GET` | `/api/v1/media/duplicates` | any of `shares:read`, `storage:read`, `system:read` | Files kept more than once, photos that look the same included, that this person may open (AI-35) |
| `POST` | `/api/v1/media/favorites` | any of `shares:read`, `storage:read`, `system:read` | Adds or removes a file path from Kib favorites |
| `POST` | `/api/v1/media/folder/audit` | any of `shares:read`, `storage:read`, `system:read` | Executes hierarchical folder context aggregation (Mode A: targeted fact retrieval; Mode B: comprehensive folder audit with MMR diversific… |
| `GET` | `/api/v1/media/folder/manifest` | any of `shares:read`, `storage:read`, `system:read` | Retrieves the recursive structure outline and topic inventory for a folder from NVMe SQLite WAL |
| `GET` | `/api/v1/media/folders` | `ai:manage` | Returns configured watched/excluded RAG folders and discovered NAS shares with live disk standby state |
| `POST` | `/api/v1/media/folders` | `ai:manage` | Adds, removes, or sets watched or excluded folders/shares for Kib RAG |
| `POST` | `/api/v1/media/index` | `ai:manage` | Runs incremental, spindown-safe multi-modal indexing on the requested directory or watched folders |
| `POST` | `/api/v1/media/index/control` | `ai:manage` | Pause, resume, stop, query, or flush the active RAG & Visual Search indexing sync job |
| `POST` | `/api/v1/media/index/flush` | `ai:manage` | Flushes all indexed files, vector embeddings, chunks, and manifests from rag_index.db to start fresh |
| `POST` | `/api/v1/media/learning/relearn-failed` | `ai:manage` | Retries indexing failed files without waking sleeping drives |
| `GET` | `/api/v1/media/learning/results` | `ai:manage` | Returns Kib 6-state learning status, succeeded/failed counts, and failed file list |
| `GET` | `/api/v1/media/manifests` | any of `shares:read`, `storage:read`, `system:read` | Lists all indexed folder manifests and tree summaries across watched storage shares |
| `POST` | `/api/v1/media/models/huggingface/pull` | `ai:manage` | Pulls/registers a release model from https://huggingface.co and flags hardware fit warnings |
| `GET` | `/api/v1/media/models/huggingface/search` | `ai:manage` | Searches https://huggingface.co release models and evaluates hardware fit against NAS NPU/GPU/RAM |
| `GET` | `/api/v1/media/models/recommendations` | `ai:manage` | Returns hardware-aware LLM & Multi-Modal model recommendations based on onboard NPU, GPU, and RAM |
| `DELETE` | `/api/v1/media/models/remove` | `ai:manage` | Removes a model from the Kib catalog and local storage via DELETE /remove |
| `POST` | `/api/v1/media/models/remove` | `ai:manage` | Removes a model from the Kib catalog and local storage |
| `POST` | `/api/v1/media/models/select` | `ai:manage` | Selects and applies an LLM / multi-modal model for Kib, returning any hardware fit warnings |
| `DELETE` | `/api/v1/media/models/{model_id}` | signed in | Removes a model from the Kib catalog and local storage |
| `POST` | `/api/v1/media/organize/apply` | any of `storage:write`, `storage:admin` | Applies media renames and folder restructuring (move, copy, or hardlink) |
| `POST` | `/api/v1/media/organize/preview` | any of `storage:read`, `storage:admin` | Analyzes source media files and calculates dry-run proposed Plex/Jellyfin renames |
| `POST` | `/api/v1/media/scan` | `system:config` | Trigger Media Scan |
| `GET` | `/api/v1/media/search` | any of `shares:read`, `storage:read`, `system:read` | Zero-Disk-Touch Cross-Modal Visual & Document Search (GET) |
| `POST` | `/api/v1/media/search` | any of `shares:read`, `storage:read`, `system:read` | Zero-Disk-Touch Cross-Modal Visual & Document Search (POST) |
| `GET` | `/api/v1/media/status` | any of `system:read`, `shares:read`, `storage:read` | Get Media Status |
| `GET` | `/api/v1/media/thumbnail/{file_id}` | any of `shares:read`, `storage:read`, `system:read` | Streams the NVMe-cached WebP micro-thumbnail from rag_index.db with zero array disk I/O |

### Snapshots

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/kept-copies` | any of `backup:read`, `storage:read` | Lists the folders restores, rollbacks and conversions kept aside, with their size and age |
| `DELETE` | `/api/v1/kept-copies/{copy_id}` | any of `backup:manage`, `storage:admin` | Deletes one kept copy for good, as a job; only a folder with a kept copy's name on the storage |
| `GET` | `/api/v1/snapshots/locks` | any of `backup:read`, `storage:read` | Each pool's "Lock new snapshots for" and what its time-locked snapshots hold (as last measured, when the drives were awake: this reads no… |
| `PUT` | `/api/v1/snapshots/locks` | `storage:admin` | Sets how long new snapshots of a pool's folders are locked |
| `GET` | `/api/v1/snapshots/mine` | signed in | Mine |
| `GET` | `/api/v1/snapshots/mine/{name}/browse` | signed in | Mine Browse |
| `POST` | `/api/v1/snapshots/mine/{name}/restore` | signed in | Mine Restore |
| `GET` | `/api/v1/snapshots/schedules` | any of `backup:read`, `storage:read` | Get Schedules |
| `PUT` | `/api/v1/snapshots/schedules` | any of `backup:manage`, `storage:admin` | Put Schedule |
| `DELETE` | `/api/v1/snapshots/schedules/{share}` | any of `backup:manage`, `storage:admin` | Remove Schedule |
| `POST` | `/api/v1/snapshots/schedules/{share}/run` | any of `backup:manage`, `storage:admin` | Run Now |
| `POST` | `/api/v1/snapshots/shares/{share}/convert` | any of `backup:manage`, `storage:admin` | Makes a share that is a plain folder a btrfs subvolume so its snapshots work (NREL-5); the answer carries the job's id |
| `GET` | `/api/v1/snapshots/{name}/browse` | any of `backup:read`, `storage:read` | Browse |
| `POST` | `/api/v1/snapshots/{name}/restore` | any of `backup:manage`, `storage:admin` | Restore |
| `POST` | `/api/v1/snapshots/{name}/rollback` | any of `backup:manage`, `storage:admin` | Puts the whole share back as it was in this snapshot; the current state is kept as a snapshot first |

### Start menu

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/start/defaults` | signed in | The default Start pins of the signed-in person's role ("pins": null while the household keeps Kiboto's own) |
| `DELETE` | `/api/v1/start/defaults/{role_id}` | `system:config` | The role gets Kiboto's own default pins again |
| `PUT` | `/api/v1/start/defaults/{role_id}` | `system:config` | Sets the apps Start pins for people of this role who have not changed their own pins |

### Storage

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/encrypted-folders` | any of `files:read`, `shares:read`, `shares:user_write`, `storage:read`, `storage:admin` | The encrypted folders in the shares this person can open, and whether this server can |
| `POST` | `/api/v1/encrypted-folders` | `shares:manage` | Makes one and opens it; the answer carries its recovery key, shown this once |
| `POST` | `/api/v1/encrypted-folders/adopt` | `shares:manage` | Adds back one whose encrypted files are already in the share |
| `DELETE` | `/api/v1/encrypted-folders/{name}` | `shares:manage` | Takes a locked folder off Kiboto; its encrypted files stay in the share |
| `POST` | `/api/v1/encrypted-folders/{name}/lock` | any of `files:write`, `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Post Lock |
| `PUT` | `/api/v1/encrypted-folders/{name}/password` | `shares:manage` ⏱ | A new password, given the old one or the recovery key (`with_key`) |
| `PUT` | `/api/v1/encrypted-folders/{name}/people` | `shares:manage` | Who may open and lock it: these accounts, or (null) everyone who may use its share |
| `POST` | `/api/v1/encrypted-folders/{name}/unlock` | any of `files:write`, `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` ⏱ | Post Unlock |
| `PUT` | `/api/v1/encrypted-folders/{name}/unlock-at-start` | `shares:manage` | Put Unlock At Start |
| `POST` | `/api/v1/encrypted-folders/{name}/unlock-with-key` | `shares:manage` ⏱ | Opens it with its recovery key, for a forgotten password; wrong keys count toward the folder's guess limit |
| `GET` | `/api/v1/storage/encrypted-shares` | any of `shares:read`, `storage:read`, `system:view` | The encrypted shared folders this person is on the list of (every one, for an administrator who manages shares): open or locked, and whet… |
| `GET` | `/api/v1/storage/shares/{name}/activity` | `shares:manage` | Whether this shared folder's changes are recorded, and over which protocols they can be here |
| `PUT` | `/api/v1/storage/shares/{name}/activity` | `shares:manage` | Turns recording on or off for this shared folder, with the reads tick and the people left out |
| `DELETE` | `/api/v1/storage/shares/{name}/encrypt-copy` | `shares:manage` | Puts away a check or a finished switch-over; a copy not switched to is never put away so |
| `GET` | `/api/v1/storage/shares/{name}/encrypt-copy` | `shares:manage` | Where encrypting this shared folder by copying stands; {"state": ""} when it was never started |
| `POST` | `/api/v1/storage/shares/{name}/encrypt-copy/cancel` | `shares:manage` | Stops what is running; the copy goes on later from where it stopped |
| `POST` | `/api/v1/storage/shares/{name}/encrypt-copy/check` | `shares:manage` | Refuses what can't be encrypted, then counts the files and checks the pool has room for a copy (a job) |
| `POST` | `/api/v1/storage/shares/{name}/encrypt-copy/continue` | `shares:manage` ⏱ | Goes on with a stopped or failed copy, unlocking the copy first when it is locked |
| `POST` | `/api/v1/storage/shares/{name}/encrypt-copy/keep` | `shares:manage` | Keeps a copy that was not switched to as a shared folder of its own; nothing is deleted |
| `POST` | `/api/v1/storage/shares/{name}/encrypt-copy/start` | `shares:manage` ⏱ | Makes the encrypted folder with this password and starts copying into it |
| `POST` | `/api/v1/storage/shares/{name}/encrypt-copy/switch` | `shares:manage` | Switches the shared folder over to its checked encrypted copy (a job) |
| `POST` | `/api/v1/storage/shares/{name}/encryption-password` | any of `files:write`, `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` ⏱ | A new password, given the old one or the recovery key |
| `PUT` | `/api/v1/storage/shares/{name}/encryption-people` | any of `files:write`, `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` ⏱ | A new list of who may open the folder, with its password or recovery key |
| `POST` | `/api/v1/storage/shares/{name}/lock` | any of `files:write`, `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Locks it: SMB (and NFS, on ZFS) stop serving it, then it is closed (refused while a file in it is open) |
| `POST` | `/api/v1/storage/shares/{name}/open-at-start` | `shares:manage` ⏱ | Open at start on or off (administrators only): on, the folder's key is sealed to this machine's security chip (TPM) and it unlocks by its… |
| `DELETE` | `/api/v1/storage/shares/{name}/own-password` | any of `files:write`, `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | One's own password for the folder taken away; its password and recovery key still open it |
| `PUT` | `/api/v1/storage/shares/{name}/own-password` | any of `files:write`, `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` ⏱ | A password of one's own for the folder, given its password or recovery key once (to change it, one's own password as it is now does too) |
| `POST` | `/api/v1/storage/shares/{name}/recovery-key` | any of `files:write`, `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` ⏱ | A new recovery key, given the password or the current recovery key: shown this once, and the old one no longer opens the folder (copies o… |
| `POST` | `/api/v1/storage/shares/{name}/unlock` | any of `files:write`, `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` ⏱ | Opens it with its password or its recovery key |

### Storage Replication

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/storage/replication/history` | `storage:read` | Get Replication History |
| `GET` | `/api/v1/storage/replication/jobs` | `storage:read` | List Replication Jobs |
| `POST` | `/api/v1/storage/replication/jobs` | `storage:admin` | Create Replication Job |
| `DELETE` | `/api/v1/storage/replication/jobs/{job_id}` | `storage:admin` | Delete Replication Job |
| `GET` | `/api/v1/storage/replication/jobs/{job_id}` | `storage:read` | Get Replication Job |
| `POST` | `/api/v1/storage/replication/jobs/{job_id}/bring-back` | `storage:admin` | One copy back on this machine, as a new folder beside the source: the source and the replica stay as they are (B11) |
| `GET` | `/api/v1/storage/replication/jobs/{job_id}/copies` | `storage:admin` | The job's copies on its replica, newest first, to bring one back (B11) |
| `POST` | `/api/v1/storage/replication/jobs/{job_id}/forget-host-key` | `storage:admin` | The other machine was reinstalled: the identity Kiboto remembered for it is forgotten, and the next run trusts the one it shows then |
| `POST` | `/api/v1/storage/replication/jobs/{job_id}/run` | `storage:admin` | Run Replication Job |
| `GET` | `/api/v1/storage/replication/key` | `storage:admin` | The public key a copy to another machine signs in with: added to that machine's user |

### Storage Subsystem & PAL

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/storage/analysis` | `storage:admin` | Starts adding up where a share's space goes (a job; it reads the share's folder listing) |
| `GET` | `/api/v1/storage/analysis/{share}` | `storage:admin` | The last analysis of a share (none yet: result is null), and whether one is running |
| `GET` | `/api/v1/storage/connect` | signed in | The address a computer at home opens the shared folders with (SET-22, Shares 3): the NAS's own address on the home network, not the one t… |
| `GET` | `/api/v1/storage/damaged-files` | any of `storage:read`, `system:view` | The files the last check (scrub) found damaged, per pool, as ZFS names them |
| `POST` | `/api/v1/storage/damaged-files/handled` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Marks a damaged file as handled (or not) |
| `GET` | `/api/v1/storage/damaged-files/list` | any of `shares:read`, `shares:user_write`, `storage:read`, `storage:write`, `storage:admin` | The damaged files the last checks found that this person may see, each with what they may do; `handled` also lists those marked as handled |
| `POST` | `/api/v1/storage/damaged-files/put-back` | any of `shares:manage`, `shares:user_write`, `storage:write`, `storage:admin` | Puts the newest good copy back, as a job: beside the file as "<name> (restored)", or over it (`how` "replace"; the damaged file goes to t… |
| `GET` | `/api/v1/storage/disks` | any of `storage:read`, `system:view` | Returns detected physical disks discovered via DiskDiscoveryHAL |
| `GET` | `/api/v1/storage/disks/io` | `storage:read` | Samples `/proc/diskstats` for live per-drive throughput, IOPS, queue depth, and % busy without waking sleeping drives |
| `GET` | `/api/v1/storage/disks/nvme-health` | `storage:read` | Returns NVMe controller wear, spare capacity, media errors, TBW, and PCIe link speed |
| `GET` | `/api/v1/storage/disks/queues` | `storage:read` | Returns read-only block device I/O scheduler, read-ahead, sector size, write cache, and TRIM support |
| `GET` | `/api/v1/storage/disks/raid-dm` | `storage:read` | Returns read-only Linux MDADM software RAID arrays and Device-Mapper/LUKS/LVM volumes |
| `POST` | `/api/v1/storage/disks/rescan` | `storage:admin` | Triggers a zero-wake SCSI/SATA/SAS bus rescan for newly inserted hot-swap drives |
| `GET` | `/api/v1/storage/disks/topology` | `storage:read` | Returns read-only Linux block device, partition table, filesystem, and mountpoint tree (`lsblk -J`) |
| `POST` | `/api/v1/storage/disks/{dev}/detach` | `storage:admin` | Flushes buffers, spins down a rotational drive, and unregisters it via sysfs device/delete |
| `POST` | `/api/v1/storage/drives/erase` | `storage:admin` | Erases a used drive so it can replace one of a pool's drives |
| `GET` | `/api/v1/storage/nfs/sessions` | any of `shares:manage`, `storage:read` | Returns live kernel NFS exports (`exportfs -v`) and connected NFSv4/v3 clients |
| `GET` | `/api/v1/storage/overview` | any of `storage:read`, `system:view` | Returns unified storage overview: pools, shares, platform info, and physical disk inventories |
| `GET` | `/api/v1/storage/platform` | any of `storage:read`, `shares:read`, `system:view` | Returns platform classification (Unraid, TrueNAS, Generic Linux), capabilities (observer mode vs active provisioner), and storage busy state |
| `GET` | `/api/v1/storage/pools` | any of `storage:read`, `system:view` | Returns hierarchical storage pool and array topology, including parity protection, data disks, SSD cache tiers, capacity gauges, and heal… |
| `POST` | `/api/v1/storage/pools` | `storage:admin` | Creates a new storage pool |
| `GET` | `/api/v1/storage/pools/discover` | any of `storage:admin`, `storage:read` | Discovers unimported or detachable external storage pools (e.g |
| `POST` | `/api/v1/storage/pools/import` | `storage:admin` | Imports an external storage pool into the platform |
| `DELETE` | `/api/v1/storage/pools/{pool_id}` | `storage:admin` | Destroys/unmounts a storage pool |
| `POST` | `/api/v1/storage/pools/{pool_id}/allow-changes` | `storage:admin` | Opens for writing a pool that was imported read-only; it is then one of this system's pools |
| `PUT` | `/api/v1/storage/pools/{pool_id}/auto-unlock` | `storage:admin` | Enables or disables machine/TPM auto-unlock for an encrypted ZFS pool |
| `GET` | `/api/v1/storage/pools/{pool_id}/aux-vdevs` | `storage:read` | Lists ZFS cache (L2ARC), write log (SLOG), and hot spare drives plus eligible empty drives |
| `POST` | `/api/v1/storage/pools/{pool_id}/aux-vdevs` | `storage:admin` | Adds empty drive(s) as a ZFS read cache (L2ARC), sync write log (SLOG), or hot spare |
| `POST` | `/api/v1/storage/pools/{pool_id}/aux-vdevs/remove` | `storage:admin` | Removes a ZFS read cache (L2ARC), sync write log (SLOG), or hot spare device from a pool |
| `POST` | `/api/v1/storage/pools/{pool_id}/btrfs-balance` | `storage:admin` | Starts a background Btrfs balance (filtered by chunk usage % or full) on a managed pool |
| `POST` | `/api/v1/storage/pools/{pool_id}/btrfs-balance/cancel` | `storage:admin` | Cancels an active background Btrfs balance on a managed pool |
| `GET` | `/api/v1/storage/pools/{pool_id}/btrfs-maintenance` | `storage:read` | Returns Btrfs space allocation breakdown, per-device I/O error counters, and balance progress |
| `GET` | `/api/v1/storage/pools/{pool_id}/btrfs-subvolumes` | `storage:read` | Returns Btrfs subvolumes, snapshots, read-only flags, and optional qgroup space usage |
| `GET` | `/api/v1/storage/pools/{pool_id}/compress-savings` | any of `storage:read`, `system:view` | A Btrfs pool's kept measurement of what compression saves, one under way, and whether it can be measured here |
| `POST` | `/api/v1/storage/pools/{pool_id}/compress-savings/cancel` | `storage:admin` | Ends the measurement under way on a Btrfs pool; the measurement kept before stays |
| `POST` | `/api/v1/storage/pools/{pool_id}/compress-savings/measure` | `storage:admin` | Starts measuring what compression saves on a Btrfs pool: reads every file (wakes sleeping drives) |
| `GET` | `/api/v1/storage/pools/{pool_id}/datasets` | `storage:read` | Lists ZFS datasets in a pool with data vs |
| `PUT` | `/api/v1/storage/pools/{pool_id}/datasets/quota` | `storage:admin` | Sets or clears (0 = unlimited) a ZFS dataset quota on a managed pool |
| `POST` | `/api/v1/storage/pools/{pool_id}/erase` | `storage:admin` | Deletes the pool and erases its drives: only drives its own tool lists and whose labels carry its id; one that cannot be confirmed refuse… |
| `GET` | `/api/v1/storage/pools/{pool_id}/erase-plan` | `storage:admin` | Which drives "Delete pool and erase its drives" would erase, each confirmed on disk (S29) |
| `POST` | `/api/v1/storage/pools/{pool_id}/export` | `storage:admin` | Flushes the write cache and exports/unmounts a storage pool for safe physical detachment |
| `GET` | `/api/v1/storage/pools/{pool_id}/grow` | `storage:admin` | The ways the pool can take another drive, the empty drives, and copying that runs now |
| `POST` | `/api/v1/storage/pools/{pool_id}/grow` | `storage:admin` | Adds empty drives to the pool with its own tool |
| `POST` | `/api/v1/storage/pools/{pool_id}/lock` | `storage:admin` | Unmounts an encrypted ZFS storage pool and unloads its encryption key |
| `POST` | `/api/v1/storage/pools/{pool_id}/rename` | `storage:admin` | Renames an existing storage pool (OpenZFS or Btrfs) and creates an atomic backwards-compatibility symlink to preserve Docker container vo… |
| `GET` | `/api/v1/storage/pools/{pool_id}/replace` | `storage:admin` | Whether the pool can rebuild onto a new drive, its drives, the empty drives that fit, and a rebuild that is running now |
| `POST` | `/api/v1/storage/pools/{pool_id}/replace` | `storage:admin` | Starts rebuilding one of the pool's drives onto an empty one |
| `POST` | `/api/v1/storage/pools/{pool_id}/rotate-key` | `storage:admin` | Step 1 of a key rotation: a new recovery key for an unlocked encrypted pool, returned once |
| `POST` | `/api/v1/storage/pools/{pool_id}/rotate-key/cancel` | `storage:admin` | Drops a new key that waits to be confirmed; the old key stays the pool's key |
| `POST` | `/api/v1/storage/pools/{pool_id}/rotate-key/confirm` | `storage:admin` | Step 2: the new key typed back; only then does the old key stop working |
| `GET` | `/api/v1/storage/pools/{pool_id}/snapshots` | any of `storage:read`, `storage:admin` | Lists filesystem subvolume snapshots for a storage pool |
| `POST` | `/api/v1/storage/pools/{pool_id}/snapshots` | `storage:admin` | Creates an atomic Btrfs subvolume snapshot |
| `POST` | `/api/v1/storage/pools/{pool_id}/snapshots/break-glass-delete` | `storage:admin` | Overrides Governance-mode WORM lock to delete a snapshot with mandatory audit logging |
| `DELETE` | `/api/v1/storage/pools/{pool_id}/snapshots/{snapshot_name}` | `storage:admin` | Deletes a Btrfs subvolume snapshot |
| `POST` | `/api/v1/storage/pools/{pool_id}/trim` | `storage:admin` | Starts or cancels an on-demand SSD TRIM sweep on a managed ZFS pool |
| `POST` | `/api/v1/storage/pools/{pool_id}/unlock` | `storage:admin` | Unlocks an encrypted ZFS storage pool using its recovery key or saved TPM credential |
| `GET` | `/api/v1/storage/pools/{pool_id}/zfs-features` | `storage:read` | Returns OpenZFS pool feature flags, compatibility profile, and core pool properties |
| `GET` | `/api/v1/storage/pools/{pool_id}/zfs-history` | `storage:read` | Returns recent OpenZFS command history (`zpool history`) and kernel events (`zpool events`) |
| `GET` | `/api/v1/storage/pools/{pool_id}/zfs-iostat` | `storage:read` | Returns 1-second live per-vdev and per-drive ZFS IOPS & throughput (`zpool iostat -vHp`) |
| `GET` | `/api/v1/storage/pools/{pool_id}/zfs-properties` | `storage:read` | Reads ZFS pool/root-dataset properties (autotrim, autoexpand, compression, atime, recordsize) and TRIM status |
| `PUT` | `/api/v1/storage/pools/{pool_id}/zfs-properties` | `storage:admin` | Updates validated ZFS pool and root-dataset properties on a managed host |
| `GET` | `/api/v1/storage/pools/{pool_id}/zfs-snapshots` | `storage:read` | Lists ZFS snapshots across all datasets in a pool with reclaimable bytes and hold state |
| `POST` | `/api/v1/storage/pools/{pool_id}/zfs-snapshots/delete` | `storage:admin` | Deletes an unheld ZFS snapshot in a managed pool to reclaim space |
| `POST` | `/api/v1/storage/pools/{pool_id}/zfs-snapshots/hold` | `storage:admin` | Places or releases a ZFS hold (`kiboto-keep`) to protect a snapshot from accidental pruning |
| `GET` | `/api/v1/storage/schedule` | `storage:read` | Retrieves current automated SMART self-test and storage scrub schedule |
| `PUT` | `/api/v1/storage/schedule` | `storage:admin` | Updates automated SMART self-test and storage scrub schedule |
| `POST` | `/api/v1/storage/scrub` | `storage:admin` | Initiates or monitors non-destructive array parity check or filesystem scrub |
| `GET` | `/api/v1/storage/share-access` | `shares:manage` | Who can use which share in the file manager (SEC-10) |
| `PUT` | `/api/v1/storage/share-access` | `shares:manage` | Put Share Access |
| `GET` | `/api/v1/storage/share-access/who` | `shares:manage` | Who can really open each shared folder: administrators and role defaults included (SET-22) |
| `GET` | `/api/v1/storage/shares` | any of `storage:read`, `shares:read`, `system:view` | Returns network shares (Samba, NFS, WebDAV) with comment, security level, cache tiering settings, and live disk usage statistics |
| `POST` | `/api/v1/storage/shares` | `shares:manage` | Creates a new network share |
| `DELETE` | `/api/v1/storage/shares/{name}` | `shares:manage` | Deletes a network share configuration |
| `GET` | `/api/v1/storage/shares/{name}/compression` | any of `storage:read`, `shares:manage` | What compression a share's data uses now, the ratio where the filesystem reports one, and what can be chosen (FEAT-15) |
| `PUT` | `/api/v1/storage/shares/{name}/compression` | any of `shares:manage`, `storage:admin` | Change a share's compression; it applies to data written from now on (FEAT-15) |
| `GET` | `/api/v1/storage/shares/{name}/limit` | any of `storage:read`, `shares:manage` | A shared folder's size limit as chosen (B14) |
| `PUT` | `/api/v1/storage/shares/{name}/limit` | any of `shares:manage`, `storage:admin` | Changes a shared folder's size limit (B14): set in its filesystem where it can hold one, else kept for Kiboto's own uploads; the answer s… |
| `POST` | `/api/v1/storage/shares/{name}/private-fix` | `shares:manage` | Fixes a share made before the rule that opens people's private folders (FM-25a): point it at a folder inside its own that holds none, or… |
| `PUT` | `/api/v1/storage/shares/{name}/time-machine` | `shares:manage` | Shares R3: changes a folder's Mac-backup size limit, or stops Mac backups to it, keeping every other setting of the share (the share rout… |
| `GET` | `/api/v1/storage/smart/failure-predictions` | any of `storage:read`, `system:view` | Every drive's failure outlook, from its Drive Health verdict and how drives with the same counters fared in Backblaze's fleet (the separa… |
| `GET` | `/api/v1/storage/smart/schedule` | any of `storage:read`, `system:view` | Returns current SMART test schedule, intervals, and last execution timestamps, plus short_test_when / extended_test_when: {every, day, da… |
| `POST` | `/api/v1/storage/smart/schedule` | `storage:admin` | Configures automated Short and Extended SMART test schedules |
| `GET` | `/api/v1/storage/system-disk/move/{pool_name}` | `storage:admin` | What would move from the system disk to this pool (APPSVM-4): each thing, the room it needs, the pool's free space, and whether it fits |
| `POST` | `/api/v1/storage/system-disk/move/{pool_name}` | `storage:admin` | Moves what stayed on the system disk to this pool, as a job: machines (all off), installer images and apps, one at a time; each copied an… |
| `GET` | `/api/v1/storage/time-machine` | `shares:manage` | Shares R3: the folders Macs back up to, with their size limits, where Kiboto runs the shares |
| `GET` | `/api/v1/storage/unraid-api/status` | any of `storage:read`, `system:view` | Array, disks, shares and parity check from the Unraid API (the API link, D5) |
| `GET` | `/api/v1/storage/zfs` | any of `storage:read`, `system:view` | Kiboto OS: whether ZFS is on this machine, or being added (`state`: ready, adding, restart, failed, absent; the step and how far), and wh… |
| `POST` | `/api/v1/storage/zfs` | any of `storage:admin`, `system:config` | Kiboto OS: adds ZFS (Debian's zfs-dkms, built for the running kernel, and its tools) in a job of its own through the host door's `package… |
| `GET` | `/api/v1/storage/zfs/arc` | `storage:read` | Returns live OpenZFS ARC and L2ARC cache telemetry and current memory cap |
| `PUT` | `/api/v1/storage/zfs/arc` | `storage:admin` | Sets the ZFS ARC memory cap live (0 = automatic default) and persists it for boot |

### Sync

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/sync-hub/badge` | any of `shares:manage`, `shares:user_write`, `system:config` | Return lightweight, spindown-safe topbar badge counts (syncing state and conflict count) |
| `POST` | `/api/v1/sync-hub/conflicts/resolve` | any of `system:config`, `shares:manage`, `shares:user_write` | Resolve a pending sync conflict by keeping NAS, Device/Cloud, or both copies |
| `GET` | `/api/v1/sync-hub/history` | any of `shares:manage`, `shares:user_write`, `system:config` | Return bounded sync run history filtered by readable share paths (zero pool disk touches) |
| `GET` | `/api/v1/sync-hub/overview` | any of `shares:manage`, `shares:user_write`, `system:config` | Return unified, spindown-safe overview across cloud sync, devices, and conflicts |
| `PUT` | `/api/v1/sync-hub/pairs/pause-all` | any of `system:config`, `storage:admin`, `storage:write`, `backup:write` | Pause or resume all configured cloud sync pairs |
| `POST` | `/api/v1/sync-hub/pairs/retry-failed` | any of `system:config`, `storage:admin`, `storage:write`, `backup:write` | Trigger an on-demand retry for all active, unpaused pairs whose last run failed |
| `POST` | `/api/v1/sync-hub/pairs/test-remote` | any of `system:config`, `storage:admin`, `storage:write`, `backup:write` | Verify a configured cloud remote and target folder before saving a sync pair |
| `DELETE` | `/api/v1/sync-hub/pairs/{pair_id}` | any of `system:config`, `storage:admin`, `storage:write`, `backup:write` | Forget a cloud sync pair and clean its Sync Hub metadata (files on both sides stay) |
| `POST` | `/api/v1/sync-hub/pairs/{pair_id}/approve` | any of `system:config`, `storage:admin`, `storage:write`, `backup:write` | Approve a previewed cloud sync pair so scheduled and manual runs are enabled |
| `PUT` | `/api/v1/sync-hub/pairs/{pair_id}/pause` | any of `system:config`, `storage:admin`, `storage:write`, `backup:write` | Pause or resume a sync pair |
| `POST` | `/api/v1/sync-hub/pairs/{pair_id}/preview` | any of `system:config`, `storage:admin`, `storage:write`, `backup:write` | Run an in-app dry-run preview for a cloud sync pair |
| `POST` | `/api/v1/sync-hub/pairs/{pair_id}/run` | any of `system:config`, `storage:admin`, `storage:write`, `backup:write` | Trigger an on-demand sync run for an approved, unpaused cloud sync pair |
| `PUT` | `/api/v1/sync-hub/settings/bandwidth` | any of `system:config`, `storage:admin`, `storage:write`, `backup:write` | Save global cloud sync speed limit and quiet-hours schedule |

### System

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/system/drive-sleep` | `system:view` | Get Drive Sleep |
| `PUT` | `/api/v1/system/drive-sleep` | `system:power` | Put Drive Sleep |
| `GET` | `/api/v1/system/heat-shutdown` | `system:view` | Get Heat Shutdown |
| `PUT` | `/api/v1/system/heat-shutdown` | `system:power` | Put Heat Shutdown |
| `GET` | `/api/v1/system/host-integration` | `system:config` | Companion host adapter and last successful telemetry check, without paths or device identifiers |
| `GET` | `/api/v1/system/host-set` | `system:config` | The held packages: installed, offered by Debian and tested with this release; which can move now and which wait for a tested release |
| `POST` | `/api/v1/system/host-set/apply` | `system:config` | Brings the held packages to the versions this release was tested with |
| `POST` | `/api/v1/system/host-set/check` | `system:config` | Asks Debian what it offers now, then answers as GET does |
| `POST` | `/api/v1/system/host-set/debian` | `system:config` | Installs Debian's point releases that are waiting (A10): a copy of the system first, the held packages stay held, no restart |
| `PUT` | `/api/v1/system/host-set/security` | `system:config` | Debian's security fixes by themselves, on or off (B6d) |
| `GET` | `/api/v1/system/machine` | `system:config` | On a machine set up for Kiboto: its name and time zone, whether its clock is set from the internet and whether SSH takes sign-ins |
| `PUT` | `/api/v1/system/machine` | `system:config` | Turns SSH or setting the clock from the internet on or off |
| `GET` | `/api/v1/system/machine/acpi-wakeup` | any of `system:view`, `system:config` | Returns supported kernel sleep states and armed `/proc/acpi/wakeup` devices |
| `GET` | `/api/v1/system/machine/boot-environments` | any of `system:view`, `system:config` | Return OS root resilience status (mirror/LUKS/filesystem) and pre-upgrade boot snapshots |
| `POST` | `/api/v1/system/machine/boot-environments/bring-back` | `system:config` | The private folders a copy of the system still holds go back into the running system, each into its empty place, without rolling the syst… |
| `POST` | `/api/v1/system/machine/boot-environments/delete` | `system:config` | Deletes a copy of the system kept before an update: on a full system disk, what it holds on to comes free |
| `POST` | `/api/v1/system/machine/boot-environments/promote` | `system:config` | This copy becomes the main system at the next start; the current system is kept as a copy |
| `GET` | `/api/v1/system/machine/boot-environments/promote-preview` | `system:config` | What making this copy the main system would put back (accounts made, deleted or changed since) and what it keeps from today (passwords ch… |
| `DELETE` | `/api/v1/system/machine/boot-environments/start-once` | `system:config` | The next start is the usual system after all (A4) |
| `POST` | `/api/v1/system/machine/boot-environments/start-once` | `system:config` | The next start runs this copy kept before an update, the one after it the usual system (A4) |
| `GET` | `/api/v1/system/machine/boot-profile` | any of `system:view`, `system:config` | Returns systemd boot timing stages and slowest startup units (`systemd-analyze`) |
| `GET` | `/api/v1/system/machine/clocksource` | any of `system:view`, `system:config` | Returns active kernel clocksource and core kernel hardening sysctl posture |
| `GET` | `/api/v1/system/machine/cpu-mitigations` | any of `system:view`, `system:config` | Returns CPU microcode revision, SMT status, and Linux kernel vulnerability mitigations |
| `GET` | `/api/v1/system/machine/cron` | any of `system:view`, `system:config` | Returns system crontab entries (`/etc/crontab`, `/etc/cron.d/*`) and periodic cron scripts |
| `GET` | `/api/v1/system/machine/failed-units` | any of `system:view`, `system:config` ⏱ | Returns failed systemd units and recent current-boot error journal lines |
| `GET` | `/api/v1/system/machine/fd-limits` | any of `system:view`, `system:config` | Returns kernel open file descriptor totals (`fs/file-nr`) and top per-process FD holders |
| `GET` | `/api/v1/system/machine/hardware-inventory` | any of `system:view`, `system:config` | Returns attached PCIe and USB hardware devices with kernel driver and IOMMU group info |
| `GET` | `/api/v1/system/machine/hardware-security` | any of `system:view`, `system:config` | Returns TPM 2.0 presence, EFI Secure Boot state, kernel entropy, and CPU crypto offload flags |
| `GET` | `/api/v1/system/machine/hugepages` | any of `system:view`, `system:config` | Returns Transparent HugePages policy, static HugePages allocation, and NUMA topology |
| `GET` | `/api/v1/system/machine/inotify` | any of `system:view`, `system:config` | Returns kernel inotify/AIO limits and top processes holding inotify watches |
| `GET` | `/api/v1/system/machine/interrupts` | any of `system:view`, `system:config` | Returns top hardware IRQ interrupt sources and CPU affinity balance from `/proc/interrupts` |
| `GET` | `/api/v1/system/machine/kernel-diagnostics` | `system:config` | Returns kernel/BIOS/UEFI metadata and recent dmesg hardware/kernel error entries |
| `GET` | `/api/v1/system/machine/key` | `system:config` | Whether this machine keeps its data key sealed to itself, to what (its security chip or its system disk), whether it could open it, and w… |
| `POST` | `/api/v1/system/machine/key/new-recovery-key` | `system:config` | Makes a new recovery key; the one before stops working |
| `POST` | `/api/v1/system/machine/key/recovery-key` | `system:config` | The recovery key, while it is waiting to be written down (409 afterwards: Kiboto no longer has it) |
| `POST` | `/api/v1/system/machine/key/replace` | `system:config` | Replaces the data key everywhere (E1): a new data key and a new recovery key; the encrypted pools' key boxes take it at once, and Kiboto… |
| `POST` | `/api/v1/system/machine/key/unlock` | `system:config` | Opens the data key with the recovery key after a new board or a restored system, seals it to the machine as it is now, and starts Kiboto… |
| `POST` | `/api/v1/system/machine/key/written-down` | `system:config` | The person has the recovery key: Kiboto forgets it |
| `GET` | `/api/v1/system/machine/log` | `system:config` ⏱ | One look at the log of Kiboto's parts, the newest first: up to 200 rows, about three seconds long |
| `GET` | `/api/v1/system/machine/log/file` | `system:config` | The same as a text file: at most 50,000 lines or 10 MB |
| `GET` | `/api/v1/system/machine/logins` | `system:config` | Returns active host login sessions (`who`) and recent accepted/failed SSH auth events |
| `GET` | `/api/v1/system/machine/modules` | any of `system:view`, `system:config` | Returns loaded Linux kernel modules and hardware drivers from `/proc/modules` |
| `GET` | `/api/v1/system/machine/mounts` | any of `system:view`, `system:config` | Returns mounted local filesystems with byte usage, inode utilization, and read-only mount alerts |
| `GET` | `/api/v1/system/machine/ntp` | `system:config` | Returns this machine's time and, on Kiboto OS, live NTP synchronization telemetry and the configured servers |
| `PUT` | `/api/v1/system/machine/ntp` | `system:config` | Configures custom NTP time servers (or clears to system defaults) on Kiboto OS |
| `GET` | `/api/v1/system/machine/nvidia` | `system:config` | Settings › Hardware & power › Graphics: the NVIDIA cards found, whether NVIDIA's own driver is installed and in use, whether it is being… |
| `PUT` | `/api/v1/system/machine/nvidia` | `system:config` | Installs (on) or removes (off) NVIDIA's own driver on Kiboto OS, in a unit of its own through the host door's `packages.nvidia` (only on/… |
| `GET` | `/api/v1/system/machine/pcie-links` | any of `system:view`, `system:config` | Returns PCIe endpoint link speed/width negotiation and flags downgraded links |
| `GET` | `/api/v1/system/machine/power-profile` | any of `system:view`, `system:config` | Returns live CPU frequency scaling governor, EPP, clock speeds, and active power profile |
| `PUT` | `/api/v1/system/machine/power-profile` | `system:config` | Switches CPU power profile (powersave, balanced, performance) on Kiboto OS and persists across reboots |
| `GET` | `/api/v1/system/machine/pressure` | any of `system:view`, `system:config` | Returns Linux PSI (CPU/memory/I/O contention), detailed RAM breakdown, and swap/ZRAM usage |
| `GET` | `/api/v1/system/machine/processes` | any of `system:view`, `system:config` | Returns top Linux processes sorted by resident memory (RSS) or cumulative CPU time |
| `DELETE` | `/api/v1/system/machine/restored-settings` | `system:config` | The settings from the other machine are not wanted here (A2) |
| `GET` | `/api/v1/system/machine/restored-settings` | `system:config` | The machine's settings a restore brought from another machine, and what they would change here (A2); `offer` is null when there are none |
| `POST` | `/api/v1/system/machine/restored-settings` | `system:config` | Puts the chosen ones back: the network files as a trial with the usual way back (A2) |
| `GET` | `/api/v1/system/machine/services` | `system:config` | How each service of Kiboto OS is, and what else on the system has failed |
| `POST` | `/api/v1/system/machine/services/{service_id}/restart` | `system:config` | Starts a service from the fixed list again, through the host door |
| `GET` | `/api/v1/system/machine/ssh-admin` | `system:config` | The administrator account for SSH keys (A9): whether it is there, and its keys' fingerprints |
| `PUT` | `/api/v1/system/machine/ssh-admin` | `system:config` ⏱ | Sets the keys that sign in over SSH as the administrator account (A9) |
| `GET` | `/api/v1/system/machine/sysctl` | any of `system:view`, `system:config` | Returns curated Linux kernel sysctl parameters (memory, network, inotify, kernel) with NAS advisories |
| `GET` | `/api/v1/system/machine/thermal-zones` | any of `system:view`, `system:config` | Returns Linux sysfs thermal zones, trip points, and cooling device throttling state |
| `GET` | `/api/v1/system/machine/timers` | any of `system:view`, `system:config` | Returns scheduled systemd maintenance timers (next/last run times and activated units) |
| `GET` | `/api/v1/system/machine/vmstat` | any of `system:view`, `system:config` | Returns kernel VM OOM kill counters, reclaim stalls, swap activity, and `/proc/sys/vm` settings |
| `GET` | `/api/v1/system/night-restart` | `system:config` | Whether an update waits for a restart, and how it stands with doing that at 03:00: `phase` is "offer", "planned", "waiting", "called_off"… |
| `POST` | `/api/v1/system/night-restart` | `system:power` | Plans the restart for the next 03:00, or calls it off for that night |
| `PUT` | `/api/v1/system/night-restart` | `system:power` | "Restart when an update needs it": plans the next 03:00 by itself whenever an update waits for one |
| `GET` | `/api/v1/system/power-schedule` | `system:view` | Get Power Schedule |
| `PUT` | `/api/v1/system/power-schedule` | `system:power` | Put Power Schedule |
| `GET` | `/api/v1/system/settings-copy` | `system:config` | Per pool, when the copy of Kiboto's settings on it was last written and whether the last try failed |
| `GET` | `/api/v1/system/settings-copy/found` | `system:config` | The settings of other installs that the last look found on the drives |
| `POST` | `/api/v1/system/settings-copy/look` | `system:config` | Looks on every pool, in use or not, for the settings an earlier Kiboto left there |
| `POST` | `/api/v1/system/settings-copy/now` | `system:config` | Writes the copy now to every pool whose drives are awake; a sleeping pool is left asleep and keeps the copy it has |
| `POST` | `/api/v1/system/settings-copy/restore` | `system:config` | Brings back the settings of a found copy with the recovery key of the install that wrote it, and starts Kiboto again |
| `GET` | `/api/v1/system/start-page` | `system:view` | Whether browsers keep Kiboto's start page (off unless turned on) |
| `PUT` | `/api/v1/system/start-page` | `system:config` | Turns keeping the start page on or off; off makes every browser drop its copy at its next visit |
| `GET` | `/api/v1/system/update-watch` | `system:view` | Get Update Watch |
| `PUT` | `/api/v1/system/update-watch` | `system:config` | Put Update Watch |

### System & Storage

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/buttons` | any of `hardware:read`, `system:view` | Get Buttons |
| `POST` | `/api/v1/buttons` | `system:config` | Post Buttons |
| `POST` | `/api/v1/copy/cancel` | any of `storage:write`, `shares:user_write`, `storage:admin` | Copy Cancel |
| `POST` | `/api/v1/copy/confirm` | any of `storage:write`, `shares:user_write`, `storage:admin` | Copy Confirm |
| `POST` | `/api/v1/copy/dismiss-ingest` | any of `storage:write`, `shares:user_write`, `storage:admin` | Dismiss Pending Ingest |
| `POST` | `/api/v1/copy/eject` | any of `storage:write`, `storage:admin` | Eject Media |
| `GET` | `/api/v1/copy/history` | any of `system:view`, `storage:read` | Get Copy History |
| `POST` | `/api/v1/copy/pause` | any of `storage:write`, `shares:user_write`, `storage:admin` | Pause Copy |
| `POST` | `/api/v1/copy/rescan` | any of `storage:write`, `shares:user_write`, `storage:admin` | Rescan Media |
| `POST` | `/api/v1/copy/resume` | any of `storage:write`, `shares:user_write`, `storage:admin` | Resume Copy |
| `POST` | `/api/v1/copy/start` | any of `storage:write`, `shares:user_write`, `storage:admin` | Start Copy |
| `POST` | `/api/v1/disk/locate` | any of `storage:write`, `storage:admin` | Disk Locate Endpoint |
| `POST` | `/api/v1/disk/smart_test` | `storage:admin` | Disk Smart Test |
| `GET` | `/api/v1/disk/smart_tests` | any of `storage:read`, `hardware:read`, `system:view` | Returns persistent historical self-test runs and latest diagnostic report |
| `GET` | `/api/v1/disk_detail` | any of `storage:read`, `system:view` | Disk Detail |
| `POST` | `/api/v1/disk_wake` | any of `storage:write`, `storage:admin` | Disk Wake |
| `DELETE` | `/api/v1/events/clear` | `system:config` | Empties the event log for everyone |
| `GET` | `/api/v1/health` | public | Public health probe (no secrets) for Docker HEALTHCHECK, the updater and monitoring |
| `GET` | `/api/v1/layout` | signed in | Get Layout |
| `POST` | `/api/v1/layout` | any of `system:config`, `shares:user_write` | Post Layout |
| `POST` | `/api/v1/lcd/cycle` | any of `system:config`, `hardware:fans` | Post Lcd Cycle |
| `GET` | `/api/v1/lcd/page` | any of `hardware:read`, `system:view` | Get Lcd Page |
| `POST` | `/api/v1/lcd/page` | any of `system:config`, `hardware:fans` | Post Lcd Page |
| `GET` | `/api/v1/lcd/preview.png` | any of `hardware:read`, `system:view` | The LCD as the built-in (no-browser) renderer draws it, as a 640x172 PNG: the page now on the screen, or the one asked for |
| `GET` | `/api/v1/lcd/splash` | any of `hardware:read`, `system:view` | The front screen's start-up and shutdown animation: each choice and any own animation |
| `PUT` | `/api/v1/lcd/splash` | `system:config` | Put Lcd Splash |
| `DELETE` | `/api/v1/lcd/splash/{which}/own` | `system:config` | Delete Lcd Splash Own |
| `POST` | `/api/v1/lcd/splash/{which}/own` | `system:config` | Stores an own animation from the uploaded GIF, animated PNG or WebP (the request body) |
| `POST` | `/api/v1/lcd/splash/{which}/play` | `system:config` | Plays a choice on the front screen now, to see it there; the dashboard comes back after |
| `GET` | `/api/v1/lcd/splash/{which}/preview.gif` | any of `hardware:read`, `system:view` | What would play, as a GIF for the page (made from the frames that play) |
| `GET` | `/api/v1/screen` | any of `hardware:read`, `system:view` | Screen State |
| `POST` | `/api/v1/screen` | `system:config` | Post Screen State |
| `POST` | `/api/v1/screen/seen` | any of `hardware:read`, `system:view` | Someone opened the warnings in Kiboto: a warning the front screen held lets go of it |
| `POST` | `/api/v1/state` | any of `system:config`, `shares:user_write` | Post State |
| `GET` | `/api/v1/system/about` | signed in | Returns high-level system information, current version, chassis twin, and runtime stats |
| `GET` | `/api/v1/system/disks` | any of `storage:read`, `system:view` | Compatibility endpoint returning physical disks discovered via HAL |
| `GET` | `/api/v1/system/health-signal` | `system:view` | The anonymous weekly report (enabled by default, opt out any time): whether it is on, and exactly what it sends |
| `PUT` | `/api/v1/system/health-signal` | `system:config` | The weekly report's two switches: the basic report, and the usage details beside it |
| `GET` | `/api/v1/system/identity` | signed in | The server's name and time zone (UX-17) |
| `PUT` | `/api/v1/system/identity` | `system:config` | Put Server Identity |
| `POST` | `/api/v1/system/identity/detected-timezone` | `system:config` | An administrator's browser zone, used only while the server has none |
| `GET` | `/api/v1/system/network-topology` | any of `system:view`, `system:config` | Expose complete host networking topology, physical NIC carrier states, link negotiation speeds (10GbE / 2.5GbE / 1GbE / 100M), duplex, MT… |
| `GET` | `/api/v1/system/power-actions` | `system:view` | Whether Restart and Shut down can work here, and why not (SET-31, Power stage 4); how many virtual machines run, which are closed first;… |
| `POST` | `/api/v1/system/profile` | `system:config` | The Host tab's cooling mode |
| `GET` | `/api/v1/system/protection` | `system:view` | The copies outside this NAS, for the Overview (FEAT-01) |
| `GET` | `/api/v1/system/protection/folders` | any of `backup:read`, `backup:manage` | Backup 5: each shared folder, the copies outside this NAS that hold it, and the folders left out on purpose |
| `PUT` | `/api/v1/system/protection/folders/left-out` | `backup:manage` | Backup 5: marks a folder as left out of backups on purpose, or takes the mark away |
| `GET` | `/api/v1/system/protection/verdict` | `system:view` | Are your files safe? One answer for the top of Backup, with what needs a look (SET-21) |
| `POST` | `/api/v1/system/reboot` | `system:power` | Restart the machine (requires system:power scope) |
| `GET` | `/api/v1/system/redfish` | `system:config` | Whether the Redfish interface for monitoring tools answers (off by default, SET-01) |
| `PUT` | `/api/v1/system/redfish` | `system:config` | Put Redfish Switch |
| `POST` | `/api/v1/system/restart-kiboto` | `system:power` | Kiboto OS: restarts Kiboto and not the machine |
| `GET` | `/api/v1/system/security-posture` | any of `system:view`, `system:config`, `users:read` | Evaluates real-time security posture across authentication, MFA, HTTPS, guest network shares, and API credential hygiene |
| `POST` | `/api/v1/system/security-posture/fix/{fix_id}` | `system:config` | Applies one Security Advisor fix (B11): tightens a setting an upgraded install kept |
| `POST` | `/api/v1/system/shutdown` | `system:power` | Turn the machine off (requires system:power scope) |
| `GET` | `/api/v1/system/status-summary` | `system:view` | What needs attention, for the Overview (UX-1), as this person can act on it (NUX-5) |
| `GET` | `/api/v1/system/sun` | signed in | Today's and tomorrow's sunrise and sunset where the NAS is, from its time zone: the look's "By sunset" mode (APP-D) |
| `GET` | `/api/v1/system/updates` | `system:view` | Release/commit check, then a registry digest check (OPS-18) |
| `POST` | `/api/v1/system/updates/apply` | any of `system:power`, `system:manage` | Pulls the latest Kiboto image and initiates a graceful self-update |
| `GET` | `/api/v1/system/updates/last-result` | any of `system:view`, `system:manage` | How the last in-app update or revert ended (OPS-7) |
| `GET` | `/api/v1/system/updates/previous` | any of `system:power`, `system:manage` | Versions this install can go back to: a pre-update snapshot whose image is still on the host |
| `POST` | `/api/v1/system/updates/revert` | any of `system:power`, `system:manage` | Goes back to the version before the last update and restores the data as it was then (OPS-01) |
| `GET` | `/api/v1/tokens` | any of `users:read`, `system:config` | List Tokens |
| `POST` | `/api/v1/tokens` | any of `users:write`, `system:config` | Create Token |
| `DELETE` | `/api/v1/tokens/{token_id}` | any of `users:write`, `system:config` | Delete Token |
| `GET` | `/api/v1/unraid` | any of `system:view`, `storage:read` | Get Unraid Telemetry |
| `POST` | `/api/v1/usb/backup` | any of `backup:manage`, `system:config` | Backs the NAS up to this USB disk now: every off-site backup that lives on it (FEAT-07) |
| `GET` | `/api/v1/usb/disks` | any of `storage:read`, `system:view` | USB disks mounted under /mnt/disks: space, the backups that go to each, camera media (FEAT-07) |
| `POST` | `/api/v1/usb/dismiss` | any of `storage:write`, `storage:admin`, `backup:manage` | Usb Dismiss |
| `POST` | `/api/v1/usb/eject` | `storage:admin` | Unmounts a USB disk Kiboto opened, so it can be unplugged |
| `POST` | `/api/v1/usb/import` | any of `storage:write`, `storage:admin` | Copies a USB disk's photos and videos (its DCIM folder, else the whole disk) into dated folders, verified file by file like the card read… |
| `POST` | `/api/v1/usb/open` | `storage:admin` | Mounts a plugged-in USB disk under /mnt/disks, on a machine set up for Kiboto |
| `PUT` | `/api/v1/usb/settings` | `system:config` | Usb Settings |

### System Diagnostics

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/system/diagnostics-bundle` | `system:config` | Generates server-only diagnostics bundle via GET |
| `POST` | `/api/v1/system/diagnostics-bundle` | `system:config` | Generates an in-memory zip archive containing complete sanitized system & client diagnostics: - system_summary.json (platform, kernel, ch… |
| `GET` | `/api/v1/system/diagnostics-summary` | `system:config` | Returns a fast diagnostic summary for in-browser inspection and support markdown generation |

### Telemetry & Stats

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/history` | any of `hardware:read`, `system:view` | Get History |
| `GET` | `/api/v1/lcd_status` | any of `hardware:read`, `system:view` | Get Lcd Status |
| `GET` | `/api/v1/stats` | signed in | Get Stats |
| `GET` | `/api/v1/stats/stream` | signed in ⏱ | Stats Stream |

### Terminal

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/terminal/host/permit` | `system:config` | Verifies an administrator's password (+ MFA) and issues a 60-second host shell permit |
| `GET` | `/api/v1/terminal/light/settings` | `system:config` | Whether a light machine's terminal, Add or Remove the desktop and Screen ask the administrator's password (on by default) |
| `PUT` | `/api/v1/terminal/light/settings` | `system:config` | Turns the password before a light machine terminal, desktop and Screen on or off |
| `POST` | `/api/v1/terminal/light/{name}/permit` | `system:config` | One administrator, one light machine, one connection |
| `GET` | `/api/v1/terminal/sessions` | `system:config` | The administrator's kept sessions, what of theirs ended today and why, and other administrators' sessions (owner, kind, started, screens… |
| `DELETE` | `/api/v1/terminal/sessions/{session_id}` | `system:config` | Ends a kept session: the owner's own, or any administrator's (logged as ended by that administrator) |
| `PATCH` | `/api/v1/terminal/sessions/{session_id}` | `system:config` | Renames one of the administrator's own kept sessions |
| `PUT` | `/api/v1/terminal/settings` | `system:config` | Updates opt-in host shell availability, idle timeout and kept sessions (turning the host shell or keeping on requires admin re-auth; turn… |
| `GET` | `/api/v1/terminal/snippets` | `system:config` | Lists the signed-in administrator's saved command snippets |
| `POST` | `/api/v1/terminal/snippets` | `system:config` | Creates a saved command snippet for the signed-in administrator (never executes it) |
| `DELETE` | `/api/v1/terminal/snippets/{snippet_id}` | `system:config` | Deletes a saved command snippet for the signed-in administrator |
| `PUT` | `/api/v1/terminal/snippets/{snippet_id}` | `system:config` | Updates an existing saved command snippet for the signed-in administrator |
| `GET` | `/api/v1/terminal/targets` | `system:config` | Lists available shell targets (host shell + running containers) for the Terminal app |

### Thermal & Fan Control

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/fans` | any of `hardware:read`, `system:view` | Get Fans |
| `POST` | `/api/v1/fans` | `hardware:fans` | Post Fans |
| `GET` | `/api/v1/fans/board` | any of `hardware:read`, `system:view` | Fan control on PCs Kiboto doesn't know (STORAGE-4): there it only reads the fans until an administrator turns control on and says which f… |
| `PUT` | `/api/v1/fans/board` | `hardware:fans` | Put Fan Board |
| `GET` | `/api/v1/fans/calibrate/acoustic` | any of `hardware:read`, `system:view` | Returns the live progress, state, and stability results of the acoustic sweep |
| `POST` | `/api/v1/fans/calibrate/acoustic` | any of `hardware:fans`, `hardware:*`, `system:config` | Initiates an automated acoustic fan calibration sweep from 58 to 183 PWM at 5-second intervals to map RPM stability and chassis harmonic… |
| `POST` | `/api/v1/fans/calibrate/acoustic/stop` | any of `hardware:fans`, `hardware:*`, `system:config` | Aborts the acoustic calibration sweep and immediately restores normal fan curves |
| `GET` | `/api/v1/fans/presets` | any of `hardware:read`, `system:view` | Lists all saved custom fan curve presets |
| `POST` | `/api/v1/fans/presets` | `hardware:fans` | Saves or updates a custom named fan curve preset |
| `DELETE` | `/api/v1/fans/presets/{preset_name}` | `hardware:fans` | Deletes a custom named fan curve preset |
| `POST` | `/api/v1/fans/presets/{preset_name}/apply` | `hardware:fans` | Applies a custom named preset to the active fan curve |
| `GET` | `/api/v1/fans/quiet-night` | any of `hardware:read`, `system:view` | Quieter at night (hardware extra, off by default): backend/services/quiet_night.py |
| `PUT` | `/api/v1/fans/quiet-night` | `hardware:fans` | Put Quiet Night |

### Tiering

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/tiering` | `storage:admin` | Each shared folder: whether tiering fits it, whether it is on, and how its last run went; and what the feature table says of merged folde… |
| `PUT` | `/api/v1/tiering/folders/{name}` | `storage:admin` | Turns tiering on for a shared folder (confirmed), changes its days, or turns it off |
| `POST` | `/api/v1/tiering/folders/{name}/run` | `storage:admin` | Moves the folder's old files now |

### UPS & Power Integrity

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/power` | any of `hardware:read`, `system:view` | The whole answer of the Power page from one reading (SET-31, Power stage 3): state and reason, numbers, checks, who switches the NAS off,… |
| `POST` | `/api/v1/power/comes-back` | `system:config` | The answer to Power's one question after a power cut: did the NAS switch on by itself? |
| `GET` | `/api/v1/ups` | any of `hardware:read`, `system:view` | Returns real-time UPS telemetry enriched with power flow metrics and voltage data |
| `GET` | `/api/v1/ups/config` | `system:view` | Returns persistent UPS configuration with secret passwords masked |
| `POST` | `/api/v1/ups/config` | `system:config` | Saves persistent UPS configuration and reloads power watchdog parameters |
| `POST` | `/api/v1/ups/discover` | `system:config` | Auto-discovers connected USB HID power devices and active LAN power daemons |
| `GET` | `/api/v1/ups/energy` | any of `hardware:read`, `system:view` | The electricity the UPS fed today, in the last 7 and 30 days, and the cost of a month |
| `PUT` | `/api/v1/ups/energy/price` | `system:config` | Put Energy Price |
| `PUT` | `/api/v1/ups/energy/rated-power` | `system:config` | The UPS's rated power in watts, as its label says: with it, a load in percent becomes watts |
| `GET` | `/api/v1/ups/events` | any of `hardware:read`, `system:view` | Returns historical power events, outages, brownouts, and diagnostic logs from SQLite |
| `GET` | `/api/v1/ups/nut-server` | `system:view` | The NUT server for the family's PCs: on or off, port, monitor user, PCs watching (FEAT-11) |
| `PUT` | `/api/v1/ups/nut-server` | `system:config` | Put Nut Server |
| `GET` | `/api/v1/ups/nut-server/client` | `system:config` | The monitor password and the upsmon.conf line for a PC (admins only) |
| `GET` | `/api/v1/ups/practice` | any of `hardware:read`, `system:view` | The last practice run and its answer, for the page (SET-15, Power B4) |
| `POST` | `/api/v1/ups/self-test` | `system:config` | Issues 10-second battery self-test diagnostic command to the configured UPS |
| `GET` | `/api/v1/ups/shutdown-path` | any of `hardware:read`, `system:view` | Who switches the NAS off when the battery runs out, for the Power page's permanent line (SET-15) |
| `POST` | `/api/v1/ups/simulate` | `system:config` | Triggers simulated power outage drill for desktop UI testing |
| `POST` | `/api/v1/ups/test-connection` | `system:config` | Validates connection to a UPS daemon without altering persistent configuration |

### Users

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/family-signin` | `users:read` | Whether Pocket ID runs, its address, how many people it knows and which apps can sign in with it (`moved`: the apps moved to Kiboto's own… |
| `PUT` | `/api/v1/family-signin` | `users:write` | Starts Pocket ID (confirmed first: 428 until then) or stops it; its data and passkeys stay |
| `DELETE` | `/api/v1/family-signin/apps/{app}` | `users:write` | Removes the app's client from Pocket ID; the app's own sign-in settings stay until changed there |
| `POST` | `/api/v1/family-signin/apps/{app}` | `users:write` | Lets the family sign in to that app with Pocket ID (confirmed first): the issuer, client ID and the secret, shown this once, to paste int… |
| `GET` | `/api/v1/family-signin/apps/{app}/move` | `system:config` | What moving the app from Pocket ID to Kiboto's own sign-in would change: who writes its settings, the issuer and return addresses, who ma… |
| `POST` | `/api/v1/family-signin/apps/{app}/move` | `system:config` | Moves the app as the look showed it (409 `changed` otherwise) |
| `POST` | `/api/v1/family-signin/apps/{app}/move-back` | `system:config` | Back to Pocket ID: Kiboto's client and its sign-ins end, and an app Kiboto set up gets its own sign-in settings back as they were |
| `POST` | `/api/v1/family-signin/sync` | `users:write` | Brings Pocket ID's people in step with Kiboto's users now (it also happens on turning it on) |
| `POST` | `/api/v1/family-signin/users/{user_id}/link` | `users:write` | A link that signs this person in to Pocket ID once (24 hours), so they can add a passkey |

### Videos

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/videos/art` | any of `shares:read`, `storage:read`, `system:view` | A poster (342 px wide) or backdrop (780 px) TMDb gave for a film or show, from Kiboto's cache; nothing is fetched now |
| `DELETE` | `/api/v1/videos/captions` | any of `shares:read`, `storage:read`, `system:view` | Stops the person's captions job for this film |
| `GET` | `/api/v1/videos/captions` | any of `shares:read`, `storage:read`, `system:view` | Whether Kib can make captions for this film for this person ({available, why}) and the film's captions job, if they asked for one ({job:… |
| `POST` | `/api/v1/videos/captions` | any of `shares:read`, `storage:read`, `system:view` | Asks Kib to make captions for a film now, as a background job (Jobs centre); when done they are saved as name.<language>.srt next to it,… |
| `GET` | `/api/v1/videos/folder` | any of `shares:read`, `storage:read`, `system:view` | A folder's videos and the folders inside it that hold videos ({path, name, items, folders, kind, can_manage}); without a path, the top fo… |
| `GET` | `/api/v1/videos/gpu` | `system:config` | Whether conversions use the graphics chip, what its last test found and whether one is passed in |
| `PUT` | `/api/v1/videos/gpu` | `system:config` | Turns the graphics chip off, or on after a 5-second test clip passes on it (as H.264 or HEVC: decoded, made smaller and converted there) |
| `GET` | `/api/v1/videos/home` | any of `shares:read`, `storage:read`, `system:view` | Home's rows ({up_next, new_shows, new_films, new_home, lists, counts, status, indexed, why, can_manage, limited}): `up_next` has one card… |
| `DELETE` | `/api/v1/videos/intro` | any of `shares:read`, `storage:read`, `system:view` | Removes the video's mark; `intro` is what is left (one found by comparing episodes) or null |
| `PUT` | `/api/v1/videos/intro` | any of `shares:read`, `storage:read`, `system:view` | Marks where the video's intro starts and ends (seconds), for everyone who may watch it; a mark wins over an intro that was found |
| `PUT` | `/api/v1/videos/intros` | `system:config` | Turns finding intros on or off for the household: each season's episodes are compared at night (01:00 to 06:00) while their drives are aw… |
| `GET` | `/api/v1/videos/item` | any of `shares:read`, `storage:read`, `system:view` | A film's or episode's detail page ({item, folder, lists, asleep, details}): what the index and the person's records hold, and whether its… |
| `GET` | `/api/v1/videos/library` | any of `shares:read`, `storage:read`, `system:view` | Where the videos come from: the folders Kib reads (for Videos, Photos and search together) with each one's number of videos, state (readi… |
| `PUT` | `/api/v1/videos/library/kind` | `ai:manage` | What a folder holds, when Kiboto's guess from the names is wrong: films, TV shows, home videos, or auto (guess again) |
| `GET` | `/api/v1/videos/lists` | any of `shares:read`, `storage:read`, `system:view` | My list and the family lists ({lists: [{id, name, family, count, can_edit, items}], can_make}); each list holds only the videos this pers… |
| `POST` | `/api/v1/videos/lists` | any of `shares:read`, `storage:read`, `system:view` | A new family list everyone in the household sees (made by an adult) |
| `DELETE` | `/api/v1/videos/lists/{list_id}` | any of `shares:read`, `storage:read`, `system:view` | Deletes a family list (adults); the videos in it stay where they are |
| `PATCH` | `/api/v1/videos/lists/{list_id}` | any of `shares:read`, `storage:read`, `system:view` | Renames a family list (adults) |
| `POST` | `/api/v1/videos/lists/{list_id}/items` | any of `shares:read`, `storage:read`, `system:view` | Adds videos to, or removes them from, My list ("mine") or a family list (adults) |
| `POST` | `/api/v1/videos/marks` | any of `shares:read`, `storage:read`, `system:view` | Marks videos watched or not watched, or takes them off Up next (hide: the place is kept, so Play still offers Resume; unhide puts them ba… |
| `DELETE` | `/api/v1/videos/offline` | any of `shares:read`, `storage:read`, `system:view` | Stops the film's copy job, or deletes the person's finished copy |
| `GET` | `/api/v1/videos/offline` | any of `shares:read`, `storage:read`, `system:view` | Whether offline copies are on, the household's cap and what all copies use, and the person's own copies and jobs ({enabled, cap_bytes, us… |
| `POST` | `/api/v1/videos/offline` | any of `shares:read`, `storage:read`, `system:view` | Makes a phone-sized copy (720p H.264/AAC MP4) of a film as a background job in the Jobs centre; it waits while the film's drive sleeps |
| `GET` | `/api/v1/videos/offline/file` | any of `shares:read`, `storage:read`, `system:view` | The person's copy of a film, as a download named after it ("Film (phone).mp4") |
| `GET` | `/api/v1/videos/offline/item` | any of `shares:read`, `storage:read`, `system:view` | The person's copy of a film and its job ({copy, job}, each or null); a copy whose film changed or went is removed first |
| `PUT` | `/api/v1/videos/offline/settings` | `system:config` | Sets the household's room for offline copies (one of choices_mb, in MB); 0 turns them off, which stops every job and removes every copy |
| `GET` | `/api/v1/videos/online` | `system:config` | The household's TMDb and OpenSubtitles settings ({tmdb: {key_set, fetch, tvmaze, country}, opensubtitles: {key_set, username, password_se… |
| `PUT` | `/api/v1/videos/online` | `system:config` | Sets the household's TMDb key, its switches (fetch in the background, episode names from TVmaze, the ratings' country) and the OpenSubtit… |
| `POST` | `/api/v1/videos/online/fetch` | `system:config` | Fetches details soon instead of at the next turn (every few hours) |
| `GET` | `/api/v1/videos/poster` | any of `shares:read`, `storage:read`, `system:view` | A video's poster or local backdrop as WebP |
| `GET` | `/api/v1/videos/ratings` | `users:write` | Each person's age limit ({people: [{username, display_name, role, color, limit}], choices: {country: [{rating, age}]}, details_on}); `lim… |
| `PUT` | `/api/v1/videos/ratings/{username}` | `users:write` | Sets a person's age limit (a country's rating system and the highest age, and whether videos without a rating are allowed); country or ma… |
| `GET` | `/api/v1/videos/search` | any of `shares:read`, `storage:read`, `system:view` | The person's videos whose title, show name or file name hold the words, grouped ({groups: {shows, films, episodes, home}, items, spoken})… |
| `GET` | `/api/v1/videos/section` | any of `shares:read`, `storage:read`, `system:view` | One section: films ({items}), TV shows ({shows}) or home videos ({items}, newest month first); `limited` says an age limit hides some vid… |
| `GET` | `/api/v1/videos/show` | any of `shares:read`, `storage:read`, `system:view` | One TV show: its seasons with their episodes and what to play next ({key, name, seasons: [{season, episodes}], next, next_how}) |
| `POST` | `/api/v1/videos/subtitles/download` | any of `shares:read`, `storage:read`, `system:view` | Keeps a found subtitle in Kiboto's data folder by the video's path (never next to it), for everyone who may open the video; the player li… |
| `POST` | `/api/v1/videos/subtitles/search` | any of `shares:read`, `storage:read`, `system:view` | Subtitles OpenSubtitles has for a video in a language ({results, by_name}), with the person's own account or the household's |
| `GET` | `/api/v1/videos/tv` | any of `shares:read`, `storage:read`, `system:view` | Jellyfin on the TV: whether it is installed and connected, its address at home, and who uses it (administrators see everyone and the conn… |
| `POST` | `/api/v1/videos/tv/connect` | `system:config` | Makes Kiboto's own API key in Jellyfin with an administrator's one-time sign-in (the password is not kept) |
| `POST` | `/api/v1/videos/tv/disconnect` | `system:config` | Forgets Kiboto's key for Jellyfin; Jellyfin's accounts stay as they are |
| `PUT` | `/api/v1/videos/tv/kids/{username}` | any of `shares:read`, `storage:read`, `system:view` | An adult turns Jellyfin on the TV on or off for a kid of the household |
| `GET` | `/api/v1/videos/tv/me` | any of `shares:read`, `storage:read`, `system:view` | My account › TV: whether you use Jellyfin on the TV, and its address at home |
| `PUT` | `/api/v1/videos/tv/me` | any of `shares:read`, `storage:read`, `system:view` | Turns Use on the TV on or off for yourself (adults; a kid's is turned on by an adult) |
| `POST` | `/api/v1/videos/tv/me/password` | any of `shares:read`, `storage:read`, `system:view` | Sets your own Jellyfin password; Kiboto neither keeps nor shows it |
| `POST` | `/api/v1/videos/tv/me/quick` | any of `shares:read`, `storage:read`, `system:view` ⏱ | Signs the TV showing this Quick Connect code in to your own Jellyfin account (wrong codes are limited) |
| `POST` | `/api/v1/videos/tv/me/quick/codes` | any of `shares:read`, `storage:read`, `system:view` | Use codes for TVs: your Jellyfin password becomes one only Kiboto knows and keeps sealed |
| `PUT` | `/api/v1/videos/tv/quick` | `system:config` | Sign in on TVs with Kiboto: Jellyfin's Quick Connect on, and an account Kiboto keeps for each person who may watch; off leaves the accounts |
| `POST` | `/api/v1/videos/tv/quick/remove` | `system:config` | With Sign in on TVs with Kiboto off: removes the Jellyfin accounts Kiboto made only for it |
| `POST` | `/api/v1/videos/tv/signin` | `system:config` | Sets Kiboto's sign-in up in Jellyfin's SSO plugin, when that plugin is already installed |
| `POST` | `/api/v1/videos/tv/signin/plugin` | `system:config` | Jellyfin installs its SSO plugin from its official plugin repository (only on this click); it starts when Jellyfin restarts |
| `POST` | `/api/v1/videos/tv/sync` | `system:config` | Keeps watched and where each person stopped the same in Kiboto and Jellyfin now |

### Virtual Machines

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/console-share/settings` | any of `vms:manage`, `vms:console`, `system:config` | Whether console share links are allowed, the longest a link lives and how many are live |
| `PUT` | `/api/v1/console-share/settings` | `system:config` | Allows console share links (confirmed first: 428 until then) or stops them all |
| `GET` | `/api/v1/containers` | `system:config` | The light machines, and whether they can run here (here, why) and are turned on (on) |
| `POST` | `/api/v1/containers` | `system:config` | Starts making a light machine from the signed image list; the list says "creating" until done |
| `GET` | `/api/v1/containers/choices` | `system:config` | What a new light machine may get: the signed list's images, pools (each with its free space from the last reading, or null; a sleeping po… |
| `DELETE` | `/api/v1/containers/{name}` | `system:config` | Deletes a stopped light machine; with keep_disk its disk stays on the pool |
| `PATCH` | `/api/v1/containers/{name}` | `system:config` | New settings, used from the next start (a disk's size and new extra disks at once) |
| `DELETE` | `/api/v1/containers/{name}/desktop` | `system:config` | Remove the desktop: its services stopped and its packages uninstalled inside the machine (the user stays) |
| `POST` | `/api/v1/containers/{name}/desktop` | `system:config` | Add a desktop: Xfce, a screen (TigerVNC) and Remote Desktop (xrdp) installed inside the running Debian or Ubuntu machine from its own pac… |
| `POST` | `/api/v1/containers/{name}/restart` | `system:config` | Restart Container |
| `POST` | `/api/v1/containers/{name}/screen/token` | `system:config` | A single-use ticket (a minute) that opens this machine's Screen for this administrator, and only this one |
| `POST` | `/api/v1/containers/{name}/start` | `system:config` | Start Container |
| `POST` | `/api/v1/containers/{name}/stop` | `system:config` | Shuts the light machine down (a minute), or turns it off at once with force |
| `GET` | `/api/v1/vm-desktop` | any of `vms:read`, `system:config` | Whether Remote desktop (guacd) is on and running |
| `PUT` | `/api/v1/vm-desktop` | `system:config` | Starts guacd (confirmed first: 428 until then) or removes its container |
| `GET` | `/api/v1/vms` | any of `vms:read`, `system:config` | Lists configured virtual machines with live states and resource allocations |
| `POST` | `/api/v1/vms` | any of `vms:manage`, `system:config` | Provisions a new virtual machine with dynamic headroom validation and volume mappings |
| `GET` | `/api/v1/vms/backup-plans` | any of `vms:read`, `system:config` | Every plan with its machines' last copies and test, where plans can copy to, and whether they can run here |
| `POST` | `/api/v1/vms/backup-plans` | any of `vms:manage`, `system:config` | A new plan: machines, target, schedule, copies kept (7 daily, 4 weekly, 3 monthly by default) and monthly test starts (on by default) |
| `DELETE` | `/api/v1/vms/backup-plans/{plan_id}` | any of `vms:manage`, `system:config` | The plan goes; the copies it made stay on the target |
| `PUT` | `/api/v1/vms/backup-plans/{plan_id}` | any of `vms:manage`, `system:config` | Changes a plan; a new target starts new copies there (the old ones stay where they are) |
| `GET` | `/api/v1/vms/backup-plans/{plan_id}/copies` | any of `vms:manage`, `system:config` | A machine's copies on the plan's target, newest first, to restore one |
| `POST` | `/api/v1/vms/backup-plans/{plan_id}/restore` | any of `vms:manage`, `system:config` | A copy back as a new machine, or over its machine while it is off (its disks kept until the next good backup); as a job |
| `POST` | `/api/v1/vms/backup-plans/{plan_id}/run` | any of `vms:manage`, `system:config` | Backs up the plan's machines now, as a job |
| `POST` | `/api/v1/vms/backup-plans/{plan_id}/test` | any of `vms:manage`, `system:config` | Tests one machine's newest copy now (a hidden start here, a check on another NAS), as a job |
| `GET` | `/api/v1/vms/backup-plans/{plan_id}/test-shot` | any of `vms:read`, `system:config` | The screen of the last test start that passed, as proof |
| `GET` | `/api/v1/vms/backups` | any of `vms:read`, `system:config` | Lists every VM backup, also those of machines deleted since (vm_exists false): they can be restored as they were or as a new machine |
| `DELETE` | `/api/v1/vms/backups/{backup_id}` | any of `vms:manage`, `system:config` | Deletes a VM backup archive from disk and updates registry |
| `POST` | `/api/v1/vms/backups/{backup_id}/restore` | any of `vms:manage`, `system:config` | Restores a machine from a backup (a folder or an older archive), over the machine or, with as_new, as a new machine of its own (new id, n… |
| `GET` | `/api/v1/vms/bridges` | any of `vms:read`, `system:config` | Lists available host network bridges |
| `GET` | `/api/v1/vms/catalog` | any of `vms:read`, `system:config` | Lists curated official distribution images with local cache detection |
| `GET` | `/api/v1/vms/catalog/tasks` | any of `vms:read`, `system:config` | Returns status and telemetry of active and recent ISO download tasks |
| `DELETE` | `/api/v1/vms/catalog/tasks/{task_id}` | any of `vms:manage`, `system:config` | Cancels an in-flight ISO download task or removes a finished/failed task record |
| `POST` | `/api/v1/vms/catalog/{catalog_id}/download` | any of `vms:manage`, `system:config` | Initiates a background download of a verified official distribution ISO |
| `POST` | `/api/v1/vms/devices/iommu` | `system:config` | Turns the IOMMU on (or off) for the next start: fixed kernel flags and vfio-pci at boot |
| `GET` | `/api/v1/vms/devices/pci` | any of `vms:read`, `system:config` | The PCI devices as the hardware groups them, with names, what each is used for, why one can't go to a machine, warnings, the checklist of… |
| `POST` | `/api/v1/vms/devices/pci/{slot}/reserve` | `system:config` | "Keep this card for machines from the start" (off by default): vfio-pci claims the card and the rest of its group before their own driver… |
| `GET` | `/api/v1/vms/disk-images` | any of `vms:read`, `system:config` | Ready-made disks a new machine can start from (VMs decision 5) |
| `GET` | `/api/v1/vms/household` | any of `vms:read`, `system:config` | The Virtual Machines Settings page: the household's settings and what the page shows |
| `PUT` | `/api/v1/vms/household` | `system:config` | Changes the household's settings for every machine (administrators only) |
| `GET` | `/api/v1/vms/household/moves` | `system:config` | The machines and whether each can move its disks to `to` now (the move dialog's list) |
| `POST` | `/api/v1/vms/household/moves` | `system:config` | Moves the chosen machines' disks to a new place, as one Jobs entry (each machine only while it is off; its old disks stay until it has st… |
| `POST` | `/api/v1/vms/import` | any of `vms:manage`, `system:config` | A new machine from a file in the ISO folders: OVA or OVF (VMware, VirtualBox), or a disk (vmdk, vdi, vhdx, qcow2, raw), its format read f… |
| `GET` | `/api/v1/vms/iommu-groups` | any of `vms:read`, `system:config` | Scans Linux host sysfs /sys/kernel/iommu_groups to report IOMMU isolation groups and PCI devices |
| `DELETE` | `/api/v1/vms/isos` | any of `vms:manage`, `system:config` | Delete Iso Image |
| `GET` | `/api/v1/vms/isos` | any of `vms:read`, `system:config` | Lists available ISO and OS installation images |
| `POST` | `/api/v1/vms/isos/upload` | any of `vms:manage`, `system:config` | Streams an uploaded ISO file into the installer folder (VM_ISO_DIR, or <pool>/vms/isos on a managed host: telemetry's iso_dir) |
| `GET` | `/api/v1/vms/jobs/{job_id}` | any of `vms:read`, `system:config` | A backup, clone, export or import job: status, percent, detail, error |
| `GET` | `/api/v1/vms/kvm/diagnose` | any of `vms:read`, `system:config` | Returns detailed multi-tier KVM diagnostic report including host hardware and cgroup analysis |
| `POST` | `/api/v1/vms/machines-folder/dataset` | any of `vms:manage`, `system:config` | On ZFS: the machines' folder, a plain folder, moved into a dataset of its own while every machine is off (a person's confirmed yes), as a… |
| `GET` | `/api/v1/vms/networks` | any of `vms:read`, `system:config` | The networks a machine can join: "nat" (private, reaches out only) and each real bridge, the home bridge first (kind "home") |
| `GET` | `/api/v1/vms/share-folders` | any of `vms:read`, `system:config` | The NAS's shared folders a machine can be given, and how a machine made now by this person shares them (method: virtiofs, or virtio 9p),… |
| `GET` | `/api/v1/vms/telemetry` | any of `vms:read`, `system:config` | Returns KVM hypervisor acceleration state, dynamic memory headroom budget, and CPU capacity |
| `GET` | `/api/v1/vms/usb-devices` | any of `vms:read`, `system:config` | Lists physical and virtual USB devices connected to the host |
| `GET` | `/api/v1/vms/usb-picker` | any of `vms:read`, `system:config` | USB devices a machine can be given, with their names; Zigbee and Z-Wave sticks marked by their known ids ("radio"), others that may be on… |
| `DELETE` | `/api/v1/vms/{vm_id}` | any of `vms:manage`, `system:config` | Deletes a virtual machine definition and cleans up its virtual disk directory |
| `GET` | `/api/v1/vms/{vm_id}` | any of `vms:read`, `system:config` | Retrieves detailed virtual machine configuration, attachments, and runtime state |
| `PATCH` | `/api/v1/vms/{vm_id}` | any of `vms:manage`, `system:config` | Updates virtual machine configuration (RAM, vCPUs, name, description, ISO path, boot order, autostart) |
| `PUT` | `/api/v1/vms/{vm_id}` | any of `vms:manage`, `system:config` | Updates virtual machine configuration (RAM, vCPUs, name, description, ISO path, boot order, autostart) |
| `POST` | `/api/v1/vms/{vm_id}/action` | any of `vms:manage`, `system:config` | Executes lifecycle action on target VM: start, stop, restart, reboot, acpi_shutdown, pause, resume, force_off |
| `GET` | `/api/v1/vms/{vm_id}/agent/clipboard` | any of `vms:write`, `vms:manage`, `system:config` | The guest's clipboard cannot be read on demand: QEMU's agent has no such command, and its vdagent channel sends the clipboard to the cons… |
| `POST` | `/api/v1/vms/{vm_id}/agent/clipboard` | any of `vms:write`, `vms:manage`, `system:config` | Puts text on the guest's clipboard through the machine's clipboard channel (spice-vdagent in the guest) |
| `POST` | `/api/v1/vms/{vm_id}/backup` | any of `vms:manage`, `system:config` | Starts a backup of the machine as a job ({"job_id"}; progress in the Jobs centre and at /vms/jobs/{job_id}) |
| `GET` | `/api/v1/vms/{vm_id}/backups` | any of `vms:read`, `system:config` | Lists saved backup archives for target VM |
| `POST` | `/api/v1/vms/{vm_id}/clean-restart` | any of `vms:manage`, `system:config` | Restarts the machine cleanly, as a person restarts a computer: through the guest tools when they run inside, else with its power button a… |
| `POST` | `/api/v1/vms/{vm_id}/clone` | any of `vms:manage`, `system:config` | A copy of the machine with its own name and network address ({"vm_id", "job_id"}) |
| `GET` | `/api/v1/vms/{vm_id}/connection-info` | any of `vms:read`, `system:config` | Returns multi-protocol access credentials (SSH, VNC, Web Console) for a target VM |
| `GET` | `/api/v1/vms/{vm_id}/console-shares` | any of `vms:manage`, `vms:console`, `system:config` | The machine's links still in force: who made them, until when, opened or not, from where |
| `POST` | `/api/v1/vms/{vm_id}/console-shares` | any of `vms:manage`, `vms:console`, `system:config` ⏱ | A new link to this machine's screen; the token is in the answer once and never again |
| `DELETE` | `/api/v1/vms/{vm_id}/console-shares/{share_id}` | any of `vms:manage`, `vms:console`, `system:config` | Stop sharing: the link stops at once and its open screen closes within a second |
| `POST` | `/api/v1/vms/{vm_id}/console/token` | any of `vms:write`, `vms:manage`, `system:config` | Issues single-use ephemeral ticket for noVNC / serial console WebSocket streaming |
| `GET` | `/api/v1/vms/{vm_id}/copy-out` | any of `vms:manage`, `system:config` | Whether files can be copied out of the machine now: it must run with its guest tools, and those must allow reading files |
| `POST` | `/api/v1/vms/{vm_id}/copy-out` | any of `vms:manage`, `system:config` | Copies a file (or, in a Linux machine, a folder) out of the running machine into a NAS folder the person may write to, as a job of the Jo… |
| `GET` | `/api/v1/vms/{vm_id}/desktop` | any of `vms:read`, `system:config` | The machine's desktop settings: RDP port, sound, the SPICE app with its USB slots and screens (`screen_layout` says how its display shows… |
| `PUT` | `/api/v1/vms/{vm_id}/desktop` | any of `vms:manage`, `system:config` | Changes them; SPICE, its USB slots (0, 2 or 4) and its screens (1 to 4) are used from the machine's next start |
| `POST` | `/api/v1/vms/{vm_id}/desktop/ticket` | any of `vms:write`, `vms:manage`, `vms:console`, `system:config` | A single-use ticket (60 seconds) for one remote desktop session with this machine |
| `POST` | `/api/v1/vms/{vm_id}/disk/resize` | any of `vms:manage`, `system:config` | Grows a machine's disk (qcow2/raw): with qemu-img while it is off, through QEMU (QMP block_resize) while it runs |
| `POST` | `/api/v1/vms/{vm_id}/eject` | any of `vms:manage`, `system:config` | Takes the installer disc out and boots from the disk: at once in a running machine (the monitor's eject), and for every start after |
| `GET` | `/api/v1/vms/{vm_id}/error` | any of `vms:read`, `system:config` | Returns the last recorded QEMU error or startup failure log for a virtual machine |
| `POST` | `/api/v1/vms/{vm_id}/export` | any of `vms:manage`, `system:config` | Writes the machine into the ISO folder's exports as an OVA (for VMware, VirtualBox, Proxmox) or qcow2 disks, as a job ({"job_id", "path"}) |
| `GET` | `/api/v1/vms/{vm_id}/free-space` | any of `vms:manage`, `system:config` | Whether the machine's disk can be made smaller now and about how much comes back (reads the disk: the confirm asks for it) |
| `POST` | `/api/v1/vms/{vm_id}/free-space` | any of `vms:manage`, `system:config` | Makes the machine's disk smaller, as a Jobs entry; only while it is off, and the disk as it was stays beside it until the machine has sta… |
| `POST` | `/api/v1/vms/{vm_id}/free-space/kept/go-back` | `system:config` | The disk as it was before it was made smaller becomes the machine's disk again; the smaller disk, and everything the machine wrote to it… |
| `POST` | `/api/v1/vms/{vm_id}/free-space/kept/remove` | any of `vms:manage`, `system:config` | Deletes the disk as it was before it was made smaller, once the machine has started from the smaller one |
| `GET` | `/api/v1/vms/{vm_id}/guest-tools` | any of `vms:manage`, `system:config` | How to put the guest tools in: the line to paste into a Linux machine's terminal for its family of systems (apt, dnf, zypper, apk, pacman… |
| `POST` | `/api/v1/vms/{vm_id}/guest-tools/disc` | any of `vms:manage`, `system:config` | Puts the guest tools disc (virtio-win, from the catalog) into a Windows machine's second CD drive: at once when the running machine has a… |
| `POST` | `/api/v1/vms/{vm_id}/old-copies/remove` | `system:config` | Deletes the old copies of a machine's disks once it has started from its new place |
| `DELETE` | `/api/v1/vms/{vm_id}/pci/{slot}/rom` | `system:config` | The machine starts with the card's own ROM again, from its next start |
| `POST` | `/api/v1/vms/{vm_id}/pci/{slot}/rom` | `system:config` | A .rom file for the card (the request's body, at most 4 MB): its size, the 55 AA signature, the PCI data structure and the card's maker a… |
| `POST` | `/api/v1/vms/{vm_id}/pci/{slot}/rom/read` | `system:config` | Kiboto OS reads the card's vBIOS (the machine off, the card on vfio-pci) into the machine's folder; the machine gets it from its next start |
| `GET` | `/api/v1/vms/{vm_id}/place` | any of `vms:read`, `system:config` | Whether the machine has a dataset or subvolume of its own, and whether it can be moved into one |
| `POST` | `/api/v1/vms/{vm_id}/place/move` | any of `vms:manage`, `system:config` | Moves a machine that is off into a dataset or subvolume of its own (a person's yes), as a job |
| `POST` | `/api/v1/vms/{vm_id}/resize-disk` | any of `vms:manage`, `system:config` | Grows a machine's disk (qcow2/raw): with qemu-img while it is off, through QEMU (QMP block_resize) while it runs |
| `POST` | `/api/v1/vms/{vm_id}/restart` | any of `vms:manage`, `system:config` | Restarts the target virtual machine |
| `POST` | `/api/v1/vms/{vm_id}/save-note/dismiss` | any of `vms:manage`, `system:config` | Takes away the note that the machine could not be saved at the last NAS shutdown |
| `GET` | `/api/v1/vms/{vm_id}/screenshot` | any of `vms:read`, `system:config` | A picture of the machine's screen, for its card (asked every few seconds while shown) |
| `DELETE` | `/api/v1/vms/{vm_id}/snapshot-schedule` | any of `vms:manage`, `system:config` | Remove the scheduled snapshot policy for a VM |
| `GET` | `/api/v1/vms/{vm_id}/snapshot-schedule` | any of `vms:read`, `system:config` | Return the scheduled snapshot retention policy for a VM |
| `PUT` | `/api/v1/vms/{vm_id}/snapshot-schedule` | any of `vms:manage`, `system:config` | Create or update a scheduled snapshot retention policy for a VM |
| `GET` | `/api/v1/vms/{vm_id}/snapshots` | any of `vms:read`, `system:config` | Lists snapshots for target virtual machine with QCOW2 internal and saved metadata |
| `POST` | `/api/v1/vms/{vm_id}/snapshots` | any of `vms:manage`, `system:config` | Creates a live snapshot (savevm via QMP if running, qemu-img if stopped) |
| `DELETE` | `/api/v1/vms/{vm_id}/snapshots/{snapshot_name}` | any of `vms:manage`, `system:config` | Deletes a named snapshot |
| `POST` | `/api/v1/vms/{vm_id}/snapshots/{snapshot_name}/revert` | any of `vms:manage`, `system:config` | Puts the machine back to a snapshot |
| `POST` | `/api/v1/vms/{vm_id}/spice/file` | any of `vms:write`, `vms:manage`, `vms:console`, `system:config` ⏱ | A .vv file for Remote Viewer with a password that works for one minute (home network only) |
| `POST` | `/api/v1/vms/{vm_id}/spice/ticket` | any of `vms:write`, `vms:manage`, `vms:console`, `system:config` ⏱ | A ticket for one "Screen with sound" session in the browser (ADR 0031): its channels open within 60 seconds, from this address only, and… |
| `POST` | `/api/v1/vms/{vm_id}/start` | any of `vms:manage`, `system:config` | Starts the target virtual machine |
| `GET` | `/api/v1/vms/{vm_id}/status` | any of `vms:read`, `system:config` | Queries live QMP monitor socket for hypervisor execution state and vCPU threads |
| `POST` | `/api/v1/vms/{vm_id}/stop` | any of `vms:manage`, `system:config` | Stops the target virtual machine |
| `POST` | `/api/v1/vms/{vm_id}/template` | any of `vms:manage`, `system:config` | Makes a stopped machine a template ({"vm_id": the template, "job_id"}): a full copy named `name` while the machine stays as it was (keep_… |
| `GET` | `/api/v1/vms/{vm_id}/type` | any of `vms:write`, `vms:manage`, `system:config` | How far the text being typed into the machine has got: presses sent of how many |
| `POST` | `/api/v1/vms/{vm_id}/type` | any of `vms:write`, `vms:manage`, `system:config` | Types the text on the machine's keyboard as key presses, for the keyboard layout the guest uses (en-us, de, fr, es) |
| `POST` | `/api/v1/vms/{vm_id}/type/stop` | any of `vms:write`, `vms:manage`, `system:config` | Stops the text being typed into the machine after the key press under way |
| `POST` | `/api/v1/vms/{vm_id}/undo-changes` | any of `vms:manage`, `system:config` | Puts back the settings changed while the machine runs, as it started with them |
| `GET` | `/api/v1/vms/{vm_id}/usage` | any of `vms:read`, `system:config` | A machine's processor, memory, disk and network over the last hour, day or week |
| `GET` | `/api/v1/vms/{vm_id}/usb` | any of `vms:read`, `system:config` | The machine's USB devices: how each is found, whether it is plugged in and attached, and the notes (converted entries, devices unplugged… |
| `POST` | `/api/v1/vms/{vm_id}/usb/attach` | any of `vms:manage`, `system:config` | Hands one of the machine's USB devices to it while it runs |
| `POST` | `/api/v1/vms/{vm_id}/usb/detach` | any of `vms:manage`, `system:config` | Takes one of the machine's USB devices from it while it runs |
| `POST` | `/api/v1/vms/{vm_id}/usb/rematch` | any of `vms:manage`, `system:config` | The entry follows the only device of its model plugged in now ("plugged in elsewhere?") |

### Wallpapers

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/wallpaper_url` | signed in | The picture the asking person's desktop shows: their own choice, else the household default |
| `GET` | `/api/v1/wallpapers` | signed in | The shared set and the household default, and the asking person's own pictures and choice |
| `GET` | `/api/v1/wallpapers/download/{filename}` | public | A picture of the shared set (public: the sign-in page shows the household default) |
| `GET` | `/api/v1/wallpapers/mine/thumb/{filename}` | signed in | Get Own Wallpaper Thumbnail |
| `GET` | `/api/v1/wallpapers/mine/{filename}` | signed in | One of the asking person's own pictures: only ever from their own folder |
| `POST` | `/api/v1/wallpapers/rename` | any of `system:config`, `shares:user_write` | Renames a picture of the shared set (admins) or one of the person's own (own=true) |
| `POST` | `/api/v1/wallpapers/select` | `system:config` | The household default: what everyone sees who has not picked their own (admins only) |
| `GET` | `/api/v1/wallpapers/thumb/{filename}` | signed in | Get Wallpaper Thumbnail |
| `POST` | `/api/v1/wallpapers/upload` | any of `system:config`, `shares:user_write` | Adds a picture: to the person's own pictures, or (an admin, with own=false) to the shared set |
| `DELETE` | `/api/v1/wallpapers/{filename}` | any of `system:config`, `shares:user_write` | Deletes a picture of the shared set (admins) or one of the person's own (?own=true) |

### WebDAV Storage

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/webdav/config` | `*` | Updates WebDAV configuration and restarts the daemon if running |
| `POST` | `/api/v1/webdav/restart` | any of `shares:manage`, `storage:admin` | Restarts the WebDAV daemon |
| `GET` | `/api/v1/webdav/status` | any of `shares:manage`, `storage:read`, `system:view` | Returns WebDAV daemon operational status, port, URLs, and quick-connect commands |
| `POST` | `/api/v1/webdav/toggle` | any of `shares:manage`, `storage:admin` | Enables or disables the WebDAV service |

### backup

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/protection/jobs` | any of `backup:read`, `storage:read`, `system:view` | List Protection Jobs |
| `PUT` | `/api/v1/protection/scrub-schedule` | `storage:admin` | When every pool's monthly check runs: no drive is touched until then |
| `PUT` | `/api/v1/protection/scrub/{pool_id}` | `storage:admin` | Set Monthly Scrub |

### iSCSI

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/iscsi` | `storage:admin` | Whether the service is on and running, and the disks (never their passwords), and what the feature table says of iSCSI on this edition |
| `POST` | `/api/v1/iscsi/disks` | `storage:admin` | Adds a disk: makes its file in the folder (it takes no space until it is written to) |
| `DELETE` | `/api/v1/iscsi/disks/{disk_id}` | `storage:admin` | Takes a disk off the list |
| `PUT` | `/api/v1/iscsi/disks/{disk_id}` | `storage:admin` | Changes a disk: a larger size, another user name or password, another allowed address |
| `PUT` | `/api/v1/iscsi/enabled` | `storage:admin` | Turns the service on or off |

### users

| Method | Path | Access | What it does |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/users/{user_id}/erase-data` | signed in | Erase User Data |
| `GET` | `/api/v1/users/{user_id}/export` | signed in | Export User Data |

<!-- END generated endpoints -->

---

## Response Formats & Error Handling

Responses are `application/json`. Every error has the same body (the `Error` schema in
`/openapi.json`):

```json
{"error": "not_found", "detail": "Share link not found or revoked", "code": 404}
```

Validation errors (422) add `errors: [{"field": "...", "message": "..."}]`; 500s add a `reference`.

* `400 Bad Request` — the request makes no sense for this resource (e.g. an out-of-range fan curve).
* `401 Unauthorized` — no session or token, or it has expired or been revoked.
* `403 Forbidden` — the token or role lacks the scope, the password must be changed first, the address is blocked, or a browser request came from another site.
* `404 Not Found` — nothing with that id or name.
* `409 Conflict` — a copy job, update or SMART test is already running, or the target is older than what runs.
* `413 Payload Too Large` — the body is over the limit for that route.
* `422 Unprocessable Entity` — the body, query or path failed validation; `errors` names each field.
* `423 Locked` — file writes are frozen by the ransomware guard.
* `429 Too Many Requests` — wait as long as `Retry-After` says. Operations marked ⏱ above can answer it.
* `500 Internal Server Error` — the details are in the server log under `reference`.
