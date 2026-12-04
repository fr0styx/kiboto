# ADR 0011: Apps whose Compose file comes from a Git repository

- **Status:** Accepted, built (owner's answers 3 Dec 2026: A11 dulwich; A12 tell + Apply, with an
  opt-in "apply by itself if healthy"; A13 webhook offered, off, private network only)
- **Date:** 2026-12-03
- **Decides:** how an app's Compose file can follow a Git repository, how changes are checked
  and applied, and what stays off by default

## Problem

People who keep their Compose files in Git (GitHub, Gitea on the NAS, GitLab) copy them into the
stack editor by hand and lose track of which version runs. Kiboto already applies a Compose file
safely: a plan first, images pulled before anything stops, and everything put back if a service
does not start or become healthy (`services/compose_apply.py`). What is missing is a source of the
file other than the editor.

## What others do

- **Portainer:** "GitOps" stacks: repo, branch, path, credentials; polling (interval) or a
  webhook; optional force redeploy.
- **Komodo, Arcane:** stacks from Git with polling or webhooks.
- **Dockge, CasaOS, umbrelOS, TrueNAS, Unraid:** no Git source.

## Proposed design

### Data

One record per Git-backed app in `data/git_stacks.json`:

`app`, `url` (https or ssh), `ref` (branch, tag or commit), `path` (the Compose file in the repo),
`also` (optional extra files or one folder next to it, e.g. `config/`), `credential` (a read-only
token or a deploy key, sealed with `secret_box`), `poll` (`off` by default; when on, every 15 min
to 24 h, default 1 h), `policy` (`tell` by default, or `apply_safe`), `last_commit`, `last_check`,
`last_error`.

The repository copy lives in Kiboto's data folder (`git/<app>/`, shallow, depth 1, size cap
50 MB), **never in the app's folder on the pool**: a check that finds nothing new writes nothing
to the pool and wakes no drive. Only an applied change writes the Compose file (and `also`) into
the app's folder, through `docker_stacks.save_stack_config` (which keeps a `.bak`).

The app's `.env` stays local and is never taken from the repo (secrets don't belong in Git); a
`.env.example` in the repo is offered once as a starting point. Masked secrets in the editor work
as today.

### Flow

1. **Connect** (app inspector → Source → "Follow a Git repository"): URL, branch, path; Kiboto
   fetches once and shows the file and the plan (`compose_apply.plan`). Nothing runs until
   **Apply**.
2. **Check now**: fetch; when the commit changed, show the commit message, a diff of the Compose
   file, and the plan (new, replaced and why, removed).
3. **Apply** takes the commit id the person saw; if the branch moved in between, it asks again.
4. **Polling** (off by default): the same check on a timer. With `tell`, a notification says
   "Paperless: a new version of its Compose file (commit abc123)". With `apply_safe`, Kiboto applies
   by itself **only** when the plan adds no host-level access, removes no service or named
   volume, and changes no folder; anything else falls back to `tell`. A failed apply goes back
   (as `compose_apply` does) and notifies.
5. **Disconnect** keeps the app and its current file; the editor works again.

While an app follows Git, the stack editor shows the file read-only with "Edit in the repository"
(or "Disconnect to edit here"), so the two never drift.

### APIs (new)

`POST /api/apps/{app}/git` (connect, returns file and plan), `POST /api/apps/{app}/git/check`,
`POST /api/apps/{app}/git/apply` `{commit}` (a job, followed like other applies),
`PUT /api/apps/{app}/git` (poll, policy, ref), `DELETE /api/apps/{app}/git`.

### Getting the files without a shell

Neither Kiboto's image (`Dockerfile`) nor Kiboto OS's tool list (`packaging/install.sh`) has
`git`. Two ways: add the `git` package (a known tool, about 20 to 30 MB with its libraries), or a
pure-Python Git client (`dulwich`, a new hash-locked dependency). Either way Kiboto never runs
anything from the repository: no hooks, no submodules, no `build:` (refused by `compose_apply`
already, which applies images only), no LFS.

## Safety and privacy

- Off by default: no app follows Git until connected; polling is off until switched on per app;
  `apply_safe` must be chosen per app.
- Host-level access from a new commit always waits for a person; on Kiboto OS the admin's password
  (`services/elevation_password.py`, ADR 0006).
- URLs pass the SSRF guard (`services/ssrf_guard.py`): a private address (a Gitea on the NAS) is
  allowed after a confirmation. SSH host keys are pinned at first connect, as replication does
  (`replication_engine.forget_host` to reset).
- Credentials are sealed, shown never again, and only read-only scopes are asked for.
- Polling uses the network and the data folder only; never wakes drives. Checks of a sleeping
  Companion data folder wait (`sleep_wait`).
- Every apply, automatic or not, is in the activity log with the commit id.

## Editions

Same on Kiboto OS and Companion; on Companion only apps Kiboto manages can follow Git.

## Effort

**M** (fetcher and records M, diff and plan view S, polling with policy S).

## Risks

- A compromised repository is a way to run images on the NAS. Mitigation: `tell` by default,
  `apply_safe` never grants host-level access, signed commits as a later option.
- Compose features Kiboto does not apply (`build:`, `extends`, profiles) make some repos
  unusable. Mitigation: the connect step names them, as `compose_apply` does today.
- Files referenced by bind mounts from the repo (`./config/nginx.conf`). Mitigation: the `also`
  field, size-capped; data folders are never taken from Git.

## What to test on a VM

- Connect to a public repo; apply; push a commit changing an image tag; Check now shows the diff;
  Apply updates the app.
- Polling with `apply_safe`: a tag change applies by itself; a commit adding `privileged: true`
  only notifies.
- A broken commit (bad image): the apply goes back and notifies; the app keeps running.
- A Gitea app on the same NAS as the source (private address confirmation, SSH deploy key).
- Drives asleep during a poll with no change: they stay asleep.

## Owner's answers (3 Dec 2026)

1. dulwich (A11).
2. Tell + Apply by default; "apply by itself if healthy" offered per app, off (A12).
3. A webhook is offered, off, and answers the private network only (A13).

## As built

- `services/git_source.py`: dulwich, loaded only when used. A light look (`ls_remote`) names the
  branch or tag's commit; only when it moved is a bare, depth-1 copy made in
  `<data>/git/clones/`, capped at 50 MB, its files read straight from the commit's tree (regular
  files only: links and submodules refused or left out; paths of single parts, no `..`, no
  `.git`), and the copy removed. No working tree, so no hooks, filters or LFS ever run.
- Addresses: https; http only for a home-network address. Userinfo, `?` and `#` are refused (the
  token has its own field). Loopback, link-local and cloud metadata addresses are refused; a
  private address needs a yes (409 `git_url_private`, then `private_ok`). The same rule holds on
  every connection dulwich makes: Kiboto hands dulwich its own urllib3 pool whose connections are
  refused when the address they reached is not allowed (a name that answers differently after the
  check), and which follows no redirect (a 30x is an error). dulwich's client is used directly, with
  no Git settings file and no proxy variables (4 Dec re-audit, SE-10). **SSH addresses are
  refused**: neither the image nor Kiboto OS's tool list has an `ssh` program, which dulwich needs;
  a read-only token over https covers GitHub, GitLab and Gitea.
- `services/git_stacks.py`: records in `<data>/git_stacks.json`, the fetched and the applied files
  in `<data>/git/apps/<app>/` (`pending.json`, `applied.json`). A look that finds nothing new
  touches only that record: no download, no read of the app's folder, so no drive wakes. Apply takes
  the commit the person saw (409 `git_moved` otherwise), writes `also` files into the app's folder
  (never through a link; put back when the apply fails) and runs `docker_stacks.start_stack_apply`
  (same job, same go-back, same host-access confirmation and Kiboto OS password).
- Apply by itself (`policy: apply_safe`): only when the plan adds no host-level access, removes no
  part or named volume, changes no folder and adds no part with folders. The app's folders are kept
  first (`app_data_guard.guard_data`, as a safe update does), the apply goes back by itself when a
  part fails, then every part must hold up (`safe_update.wait_healthy`); when it does not, the file
  applied before comes back, the folders are put back and the household is told
  (`safe_update.tell_rolled_back`); that commit is never applied by itself again. Anything else is
  told (`alert.git_stack_waits`, with the reason).
- Looking on a timer: off by default; 15 minutes to 24 hours per app (daemon `GitApps`, one look a
  minute for apps that are due). Each new commit is told once.
- Webhook: off by default; turning it on makes a sealed secret and returns its address once
  (`/api/v1/docker/git-hook/<secret>`, public path, the secret is the credential). It answers only a
  private, loopback or tailnet (100.64.0.0/10) caller, refuses requests that carry tunnel or
  forwarding headers from an untrusted peer, and looks at most every 30 seconds.
- The token is sealed with `secret_box` and never returned. The app's `.env` stays on the NAS; an
  `.env.example` next to the file is shown at connect.
- While an app follows a repository, the stack editor shows the Compose file read-only, and a save
  or apply from the editor keeps the file and changes only the `.env`.
- APIs: `GET/POST/PUT/DELETE /api/docker/apps/{app}/git`, `POST .../git/check`,
  `POST .../git/apply {commit}`, `POST /api/docker/git-hook/{secret}`.
- Menu: an app's "···" menu → "Follow a Git repository".
